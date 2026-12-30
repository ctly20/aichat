import json, uuid
from core.database import now_iso
from ai.prompt_manager import COMPRESSION_PROMPT
from ai.json_utils import parse_json_object


SUMMARY_REQUIRED_FIELDS = {
    "world_state", "timeline", "characters", "events", "unresolved_hooks",
    "protected_hard_rules", "recent_important_quotes", "unknowns",
}


def validate_compressed_summary(summary, hard_rules=None):
    """Reject malformed compression output and deterministically restore hard rules."""
    if not isinstance(summary, dict):
        raise ValueError("压缩结果必须是 JSON 对象")
    missing = SUMMARY_REQUIRED_FIELDS - set(summary)
    if missing:
        raise ValueError("压缩结果缺少必要字段：" + "、".join(sorted(missing)))
    if not isinstance(summary.get("world_state"), dict):
        raise ValueError("压缩结果中的 world_state 必须是对象")
    for key in SUMMARY_REQUIRED_FIELDS - {"world_state"}:
        if not isinstance(summary.get(key), list):
            raise ValueError(f"压缩结果中的 {key} 必须是数组")
    # Historical timeline entries are allowed to be concise strings; structured
    # character and event entries must remain objects for downstream consumers.
    for key in ("characters", "events"):
        if any(not isinstance(item, dict) for item in summary[key]):
            raise ValueError(f"压缩结果中的 {key} 只能包含对象")
    if any(not isinstance(item, (str, dict)) for item in summary["timeline"]):
        raise ValueError("压缩结果中的 timeline 只能包含字符串或对象")
    # The model may summarize hard rules, but it may never rewrite or omit them.
    preserved = list(hard_rules or [])
    existing = summary.get("protected_hard_rules", [])
    for rule in existing:
        if rule not in preserved:
            preserved.append(rule)
    summary["protected_hard_rules"] = preserved
    return summary

class MemoryManager:
    def __init__(self, db): self.db=db
    def create_snapshot(self, world_id, source, snapshot):
        sid="snap_"+uuid.uuid4().hex[:12]
        with self.db.connect() as c:
            c.execute("INSERT INTO memory_snapshots(snapshot_id,world_id,snapshot_json,source,created_at) VALUES(?,?,?,?,?)",
                      (sid,world_id,json.dumps(snapshot,ensure_ascii=False),source,now_iso()))
        return sid
    def list_snapshots(self, world_id):
        with self.db.connect() as c:
            return [dict(r) for r in c.execute("SELECT snapshot_id,source,created_at FROM memory_snapshots WHERE world_id=? ORDER BY created_at DESC",(world_id,)).fetchall()]
    def restore_snapshot(self, world_id, snapshot_id):
        with self.db.connect() as c:
            row=c.execute("SELECT snapshot_json FROM memory_snapshots WHERE world_id=? AND snapshot_id=?",(world_id,snapshot_id)).fetchone()
            if not row: raise ValueError("当前世界找不到该快照")
            try:
                data=json.loads(row["snapshot_json"])
            except (TypeError, ValueError) as exc:
                raise ValueError("撤销快照 JSON 已损坏") from exc
            if not isinstance(data, dict):
                raise ValueError("撤销快照格式无效")
            event_ids = data.get("restore_compressed_event_ids", [])
            if not isinstance(event_ids, list) or any(not isinstance(value, str) for value in event_ids):
                raise ValueError("撤销快照中的事件 ID 列表无效")
            delete_summary_id = data.get("delete_summary_id")
            if delete_summary_id is not None and not isinstance(delete_summary_id, str):
                raise ValueError("撤销快照中的摘要 ID 无效")
            restore_summaries = data.get("restore_summaries", [])
            if not isinstance(restore_summaries, list):
                raise ValueError("撤销快照中的摘要列表无效")
            required_summary_fields = {"summary_id", "summary_json", "source_event_ids", "version", "created_at"}
            for summary in restore_summaries:
                if not isinstance(summary, dict) or not required_summary_fields.issubset(summary):
                    raise ValueError("撤销快照包含不完整的摘要记录")
                if not isinstance(summary["summary_id"], str) or not isinstance(summary["source_event_ids"], str):
                    raise ValueError("撤销快照中的摘要索引无效")
                try:
                    parsed_summary = json.loads(summary["summary_json"])
                    parsed_ids = json.loads(summary["source_event_ids"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("撤销快照中的摘要 JSON 已损坏") from exc
                if not isinstance(parsed_summary, dict) or not isinstance(parsed_ids, list):
                    raise ValueError("撤销快照中的摘要结构无效")
            if "world_state" in data and not isinstance(data["world_state"], dict):
                raise ValueError("撤销快照中的世界状态必须是对象")

            for event_id in event_ids:
                c.execute("UPDATE world_events SET compressed=0 WHERE world_id=? AND event_id=?",(world_id,event_id))
            if delete_summary_id:
                c.execute("DELETE FROM memory_summaries WHERE world_id=? AND summary_id=?",(world_id,delete_summary_id))
            for summary in restore_summaries:
                c.execute("INSERT OR REPLACE INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,?,?)",
                          (summary["summary_id"],world_id,summary["summary_json"],summary["source_event_ids"],summary["version"],summary["created_at"]))
            if "world_state" in data:
                c.execute("INSERT INTO world_states(world_id,state_json,version,updated_at) VALUES(?,?,1,?) ON CONFLICT(world_id) DO UPDATE SET state_json=excluded.state_json,version=world_states.version+1,updated_at=excluded.updated_at",
                          (world_id,json.dumps(data["world_state"],ensure_ascii=False),now_iso()))
            c.execute("UPDATE memory_snapshots SET source=source || '_used' WHERE world_id=? AND snapshot_id=?",(world_id,snapshot_id))

    def compact_old_summaries(self, world_id, api_client, model_config, batch_size=10):
        """将最旧的一批长期摘要合并，保留来源事件索引，并创建可撤销快照。"""
        with self.db.connect() as c:
            count=c.execute("SELECT COUNT(*) n FROM memory_summaries WHERE world_id=?",(world_id,)).fetchone()["n"]
            if count<=20: return None
            rows=c.execute("SELECT summary_id,summary_json,source_event_ids,version,created_at FROM memory_summaries WHERE world_id=? ORDER BY created_at ASC LIMIT ?",(world_id,batch_size)).fetchall()
        old_rows=[dict(r) for r in rows]
        if len(old_rows)<2: return None
        from characters.character_manager import CharacterManager
        from core.world_manager import WorldStateManager
        protected_characters=CharacterManager(self.db).list_world(world_id)
        state=WorldStateManager(self.db).get_state(world_id)
        with self.db.connect() as c:
            hard_rules=[dict(r) for r in c.execute("SELECT title,content FROM world_lore WHERE world_id=? AND rule_type='hard' AND learning_status='learned'",(world_id,)).fetchall()]
        recent_messages=[{"role":m["role"],"content":m["content"]} for m in self.db.get_messages(world_id,limit=24)]
        payload=json.dumps({"world_id":world_id,"current_world_state":state,"protected_hard_rules":hard_rules,
            "protected_character_profiles":protected_characters,"protected_recent_dialogue":recent_messages,"old_structured_summaries":[json.loads(r["summary_json"]) for r in old_rows]},ensure_ascii=False)
        raw=api_client.chat(model_config["model_id"],[{"role":"system","content":COMPRESSION_PROMPT},{"role":"user","content":payload}],temperature=0,max_tokens=model_config.get("max_output_tokens",2048))
        compacted=parse_json_object(raw)
        compacted = validate_compressed_summary(compacted, hard_rules)
        summary_id="sum_"+uuid.uuid4().hex[:12]
        source_ids=[]
        for row in old_rows:
            try:
                values = json.loads(row["source_event_ids"] or "[]")
            except (TypeError, ValueError):
                values = []
            if isinstance(values, list):
                source_ids.extend(value for value in values if isinstance(value, str) and value)
        source_ids=list(dict.fromkeys(source_ids))
        rollback={"restore_summaries":old_rows,"delete_summary_id":summary_id}
        snapshot_id="snap_"+uuid.uuid4().hex[:12]
        now=now_iso()
        with self.db.connect() as c:
            c.execute(
                "INSERT INTO memory_snapshots(snapshot_id,world_id,snapshot_json,source,created_at) VALUES(?,?,?,?,?)",
                (snapshot_id,world_id,json.dumps(rollback,ensure_ascii=False),"summary_compaction_rollback",now),
            )
            for row in old_rows:
                c.execute("DELETE FROM memory_summaries WHERE world_id=? AND summary_id=?",(world_id,row["summary_id"]))
            c.execute("INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,1,?)",
                      (summary_id,world_id,json.dumps(compacted,ensure_ascii=False),json.dumps(source_ids),now))
            job_id="compact_"+uuid.uuid4().hex[:12]
            c.execute("INSERT INTO compression_jobs(job_id,world_id,status,preview_json,before_snapshot_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                      (job_id,world_id,"completed_summary_compaction",json.dumps(compacted,ensure_ascii=False),snapshot_id,now,now))
        return {"summary_id":summary_id,"rollback_snapshot_id":snapshot_id}

class ManualCompressor:
    """额外压缩采用预览-确认两阶段；预览阶段绝不改写正式数据。"""
    def __init__(self, db, api_client, model_config, world_state_manager):
        self.db=db; self.api=api_client; self.model=model_config; self.states=world_state_manager
    def preview(self, world_id, event_ids):
        if not isinstance(event_ids, (list, tuple)) or not event_ids:
            raise ValueError("请选择要压缩的旧事件")
        if len(event_ids)>8: raise ValueError("每批最多压缩 8 个事件，请分批操作")
        if any(not isinstance(event_id, str) or not event_id for event_id in event_ids):
            raise ValueError("所选事件 ID 无效")
        if len(set(event_ids)) != len(event_ids):
            raise ValueError("所选事件包含重复 ID")
        placeholders=",".join("?" for _ in event_ids)
        with self.db.connect() as c:
            rows=c.execute(f"SELECT event_id,event_json FROM world_events WHERE world_id=? AND compressed=0 AND event_id IN ({placeholders})",[world_id,*event_ids]).fetchall()
        if len(rows) != len(event_ids):
            raise ValueError("部分事件不存在、已压缩或不属于当前世界，请重新选择")
        events=[]
        for row in rows:
            try:
                event=json.loads(row["event_json"])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError("所选事件记录 JSON 已损坏，无法安全压缩") from exc
            if not isinstance(event, dict):
                raise ValueError("所选事件记录格式无效，无法安全压缩")
            events.append(event)
        with self.db.connect() as c:
            protected_rows=c.execute("SELECT event_id FROM world_events WHERE world_id=? ORDER BY created_at DESC LIMIT 3",(world_id,)).fetchall()
        protected_ids={r["event_id"] for r in protected_rows}
        if any(row["event_id"] in protected_ids or event.get("manual_protected") or event.get("scene_status")=="ongoing" for row,event in zip(rows,events)):
            raise ValueError("所选事件包含最近三条事件或当前未结束场景，已受保护，不能压缩。")
        from characters.character_manager import CharacterManager
        protected_characters=CharacterManager(self.db).list_world(world_id,include_ignored=False)
        with self.db.connect() as c:
            hard_rules=[dict(r) for r in c.execute("SELECT title,content FROM world_lore WHERE world_id=? AND rule_type='hard' AND learning_status='learned'",(world_id,)).fetchall()]
        recent_messages=[{"role":m["role"],"content":m["content"]} for m in self.db.get_messages(world_id,limit=24)]
        payload=json.dumps({"world_id":world_id,"current_world_state":self.states.get_state(world_id),
            "protected_hard_rules":hard_rules,"protected_character_profiles":protected_characters,
            "protected_recent_dialogue":recent_messages,"events":events},ensure_ascii=False)
        raw=self.api.chat(self.model["model_id"],[{"role":"system","content":COMPRESSION_PROMPT},{"role":"user","content":payload}],temperature=0,max_tokens=self.model.get("max_output_tokens",2048))
        parsed = validate_compressed_summary(parse_json_object(raw), hard_rules)
        return {"world_id":world_id,"event_ids":[r["event_id"] for r in rows],
                "summary":parsed,"source_events":events}

    def confirm(self, preview, source="manual"):
        if not isinstance(preview, dict):
            raise ValueError("压缩预览格式无效")
        world_id=preview.get("world_id")
        event_ids=preview.get("event_ids")
        if not isinstance(world_id, str) or not world_id:
            raise ValueError("压缩预览缺少有效世界 ID")
        if not isinstance(event_ids, list) or not event_ids or len(event_ids) > 8:
            raise ValueError("压缩预览必须关联 1 至 8 个事件")
        if any(not isinstance(event_id, str) or not event_id for event_id in event_ids):
            raise ValueError("压缩预览包含无效事件 ID")
        if len(set(event_ids)) != len(event_ids):
            raise ValueError("压缩预览包含重复事件 ID")
        with self.db.connect() as c:
            hard_rules=[dict(r) for r in c.execute(
                "SELECT title,content FROM world_lore WHERE world_id=? AND rule_type='hard' AND learning_status='learned'",
                (world_id,),
            ).fetchall()]
        summary = validate_compressed_summary(preview.get("summary"), hard_rules)
        placeholders=",".join("?" for _ in event_ids)
        state=self.states.get_state(world_id)
        summary_id="sum_"+uuid.uuid4().hex[:12]
        rollback={"restore_compressed_event_ids":event_ids,"delete_summary_id":summary_id,"world_state":state}
        before="snap_"+uuid.uuid4().hex[:12]
        job_id="compress_"+uuid.uuid4().hex[:12]
        now=now_iso()
        with self.db.connect() as c:
            valid=c.execute(f"SELECT COUNT(*) n FROM world_events WHERE world_id=? AND compressed=0 AND event_id IN ({placeholders})",[world_id,*event_ids]).fetchone()["n"]
            if valid!=len(event_ids):
                raise ValueError("部分事件已变化或不属于当前世界，请重新生成预览")
            c.execute(
                "INSERT INTO memory_snapshots(snapshot_id,world_id,snapshot_json,source,created_at) VALUES(?,?,?,?,?)",
                (before,world_id,json.dumps(rollback,ensure_ascii=False),f"{source}_compression_rollback",now),
            )
            c.execute("INSERT INTO compression_jobs(job_id,world_id,status,preview_json,before_snapshot_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                      (job_id,world_id,f"completed_{source}",json.dumps(summary,ensure_ascii=False),before,now,now))
            c.execute("INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,1,?)",
                      (summary_id,world_id,json.dumps(summary,ensure_ascii=False),json.dumps(event_ids),now))
            for eid in event_ids:
                c.execute("UPDATE world_events SET compressed=1 WHERE world_id=? AND event_id=?",(world_id,eid))
        return {"summary_id":summary_id,"rollback_snapshot_id":before}
