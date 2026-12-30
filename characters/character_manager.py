import json, uuid, math
from core.database import now_iso

class CharacterManager:
    def __init__(self, db): self.db=db

    @staticmethod
    def _decode_json_object(value):
        try:
            decoded = json.loads(value or "{}") if isinstance(value, str) else value
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return decoded if isinstance(decoded, dict) else {}

    @staticmethod
    def _decode_json_value(value, default=None):
        try:
            return json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError, json.JSONDecodeError):
            return default



    @staticmethod
    def _write_history(conn, world_id, field_name, old_value, new_value,
                       source="auto", character_id=None, relationship_id=None, related_character_id=None, source_event_ids=None):
        if old_value == new_value:
            return False
        conn.execute(
            """INSERT INTO character_relationship_history
            (history_id,world_id,character_id,relationship_id,related_character_id,field_name,
             old_value_json,new_value_json,source,created_at,source_event_ids_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("relhist_" + uuid.uuid4().hex[:12], world_id, character_id,
             relationship_id, related_character_id, field_name, json.dumps(old_value, ensure_ascii=False),
             json.dumps(new_value, ensure_ascii=False), str(source or "auto"), now_iso(),
             json.dumps(list(source_event_ids or []), ensure_ascii=False)),
        )
        return True
    def create(self, world_id, name, core=None, dynamic=None, confidence=1.0):
        if not name.strip(): raise ValueError("角色姓名不能为空")
        cid="char_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT INTO characters(character_id,canonical_name,core_json,created_at,updated_at) VALUES(?,?,?,?,?)",(cid,name.strip(),json.dumps(core or {"name":name.strip()},ensure_ascii=False),now,now))
            c.execute("INSERT INTO world_characters(world_id,character_id,core_json,dynamic_json,confidence,last_seen) VALUES(?,?,?,?,?,?)",(world_id,cid,json.dumps(core or {"name":name.strip()},ensure_ascii=False),json.dumps(dynamic or {},ensure_ascii=False),float(confidence),now))
        return cid
    def list_world(self, world_id, include_ignored=False):
        sql="SELECT c.character_id,c.canonical_name,wc.core_json,wc.dynamic_json,wc.confidence,wc.last_seen,wc.ignored,wc.active FROM world_characters wc JOIN characters c ON c.character_id=wc.character_id WHERE wc.world_id=?"
        args=[world_id]
        if not include_ignored: sql+=" AND wc.ignored=0"
        sql+=" ORDER BY wc.last_seen DESC"
        with self.db.connect() as c: rows=c.execute(sql,args).fetchall()
        result = []
        for row in rows:
            core = self._decode_json_object(row["core_json"])
            dynamic = self._decode_json_object(row["dynamic_json"])
            name = core.get("name")
            if not isinstance(name, str) or not name.strip():
                name = row["canonical_name"]
            result.append({
                **dict(row), "canonical_name": name,
                "core": core, "dynamic": dynamic,
            })
        return result
    def update_core(self, world_id, character_id, core, source="manual"):
        with self.db.connect() as c:
            valid=c.execute("SELECT 1 FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            if not valid: raise ValueError("当前世界不存在该角色")
            core=dict(core)
            current=c.execute("SELECT core_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            old_core=self._decode_json_object(current["core_json"]) if current else {}
            old_priority=old_core.get("source_priority","auto")
            if source=="manual": core["source_priority"]="manual"
            elif source=="plugin" and old_priority!="manual": core["source_priority"]="plugin"
            else: core["source_priority"]=old_priority
            c.execute("UPDATE world_characters SET core_json=? WHERE world_id=? AND character_id=?",(json.dumps(core,ensure_ascii=False),world_id,character_id))
    def sync_to_global_library(self, world_id, character_id):
        with self.db.connect() as c:
            row=c.execute("SELECT core_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            if not row: raise ValueError("当前世界不存在该角色")
            core=self._decode_json_object(row["core_json"])
            c.execute("UPDATE characters SET canonical_name=?,core_json=?,core_version=core_version+1,updated_at=? WHERE character_id=?",
                      (core.get("name") or "未命名角色",json.dumps(core,ensure_ascii=False),now_iso(),character_id))
    def update_dynamic(self, world_id, character_id, dynamic, touch_seen=True):
        with self.db.connect() as c:
            current_row = c.execute(
                "SELECT dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",
                (world_id, character_id),
            ).fetchone()
            if not current_row:
                raise ValueError("当前世界不存在该角色")
            previous = self._decode_json_object(current_row["dynamic_json"])
            for field_name in ("affection", "opinion_of_player", "relationship_progress"):
                self._write_history(
                    c, world_id, field_name, previous.get(field_name),
                    dynamic.get(field_name), source="manual", character_id=character_id,
                )
            if touch_seen:
                cur=c.execute("UPDATE world_characters SET dynamic_json=?,last_seen=? WHERE world_id=? AND character_id=?",(json.dumps(dynamic,ensure_ascii=False),now_iso(),world_id,character_id))
            else:
                cur=c.execute("UPDATE world_characters SET dynamic_json=? WHERE world_id=? AND character_id=?",(json.dumps(dynamic,ensure_ascii=False),world_id,character_id))
            if cur.rowcount!=1: raise ValueError("当前世界不存在该角色")
            stage=dynamic.get("current_personality_stage")
            if stage:
                instances=c.execute("SELECT plugin_id,state_json FROM world_plugin_instances WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchall()
                for instance in instances:
                    state=self._decode_json_object(instance["state_json"]); state["active_profile"]=stage
                    c.execute("UPDATE world_plugin_instances SET active_profile=?,state_json=?,updated_at=? WHERE world_id=? AND plugin_id=? AND character_id=?",
                              (stage,json.dumps(state,ensure_ascii=False),now_iso(),world_id,instance["plugin_id"],character_id))
    def apply_analysis_update(self, world_id, character_id, proposed=None, patch=None, source_event_ids=None):
        """Apply analyzer-derived dynamic state without overriding manually locked fields."""
        proposed = proposed if isinstance(proposed, dict) else {}
        patch = patch if isinstance(patch, dict) else {}
        list_fields = {"goals", "knowledge", "injuries", "inventory"}
        string_fields = {
            "opinion_of_player", "relationship_progress", "current_state",
            "current_location", "current_intention", "current_personality_stage",
        }
        changed = False
        with self.db.connect() as c:
            row = c.execute(
                "SELECT dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",
                (world_id, character_id),
            ).fetchone()
            if not row:
                raise ValueError("当前世界不存在该角色")
            dynamic = self._decode_json_object(row["dynamic_json"])
            previous_relationship_state = {
                key: dynamic.get(key)
                for key in ("affection", "opinion_of_player", "relationship_progress")
            }
            locked = {
                key
                for field in ("_manual_fields", "_npc_manual_fields")
                for values in [dynamic.get(field, [])]
                if isinstance(values, (list, tuple, set))
                for key in values
                if isinstance(key, str)
            }
            for key, value in proposed.items():
                if key == "affection" or key in locked or value in (None, "", "未知"):
                    continue
                if key == "schedule":
                    clean = None
                    if isinstance(value, str):
                        clean = value.strip()[:1000]
                    elif isinstance(value, list):
                        entries = []
                        for entry in value[:24]:
                            if not isinstance(entry, dict):
                                continue
                            raw_time = str(entry.get("time", "")).strip()
                            try:
                                hour_text, minute_text = raw_time.split(":", 1)
                                hour, minute = int(hour_text), int(minute_text)
                            except (ValueError, TypeError):
                                continue
                            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                                continue
                            item = {"time": f"{hour:02d}:{minute:02d}"}
                            for field in ("location", "activity", "description"):
                                text = entry.get(field)
                                if isinstance(text, str) and text.strip():
                                    item[field] = text.strip()[:300]
                            entries.append(item)
                        clean = entries
                    if clean is not None and dynamic.get(key) != clean:
                        dynamic[key] = clean
                        changed = True
                elif key in list_fields and isinstance(value, list):
                    clean = [str(item).strip()[:300] for item in value[:12] if str(item).strip()]
                    if dynamic.get(key) != clean:
                        dynamic[key] = clean
                        changed = True
                elif key in string_fields and isinstance(value, str):
                    clean = value.strip()[:1000]
                    if clean and dynamic.get(key) != clean:
                        dynamic[key] = clean
                        changed = True
                elif key == "autonomy_enabled" and isinstance(value, bool):
                    if dynamic.get(key) != value:
                        dynamic[key] = value
                        changed = True
            delta = patch.get("affection_delta")
            if (
                "affection" not in locked
                and isinstance(delta, (int, float))
                and not isinstance(delta, bool)
                and (not isinstance(delta, float) or math.isfinite(delta))
            ):
                try:
                    current = int(dynamic.get("affection", 0) or 0)
                except (TypeError, ValueError):
                    current = 0
                bounded_delta = max(-10, min(10, int(delta)))
                updated = max(-100, min(100, current + bounded_delta))
                if updated != current:
                    dynamic["affection"] = updated
                    changed = True
            for key in (
                "opinion_of_player", "relationship_progress", "current_state",
                "current_location", "injuries", "inventory",
            ):
                value = patch.get(key)
                if key in locked or value is None:
                    continue
                if key in list_fields:
                    if not isinstance(value, list):
                        continue
                    value = [str(item).strip()[:300] for item in value[:12] if str(item).strip()]
                elif not isinstance(value, str):
                    continue
                else:
                    value = value.strip()[:1000]
                if value and dynamic.get(key) != value:
                    dynamic[key] = value
                    changed = True
            if changed:
                for field_name, old_value in previous_relationship_state.items():
                    self._write_history(
                        c, world_id, field_name, old_value, dynamic.get(field_name),
                        source="auto", character_id=character_id,
                        source_event_ids=source_event_ids,
                    )
                c.execute(
                    "UPDATE world_characters SET dynamic_json=?,last_seen=? WHERE world_id=? AND character_id=?",
                    (json.dumps(dynamic, ensure_ascii=False), now_iso(), world_id, character_id),
                )
                stage = dynamic.get("current_personality_stage")
                if stage:
                    instances = c.execute(
                        "SELECT plugin_id,state_json FROM world_plugin_instances WHERE world_id=? AND character_id=?",
                        (world_id, character_id),
                    ).fetchall()
                    for instance in instances:
                        state = self._decode_json_object(instance["state_json"])
                        state["active_profile"] = stage
                        c.execute(
                            "UPDATE world_plugin_instances SET active_profile=?,state_json=?,updated_at=? "
                            "WHERE world_id=? AND plugin_id=? AND character_id=?",
                            (stage, json.dumps(state, ensure_ascii=False), now_iso(),
                             world_id, instance["plugin_id"], character_id),
                        )
        return changed

    def set_active(self, world_id, character_id, active):
        with self.db.connect() as c:
            c.execute("UPDATE world_characters SET active=? WHERE world_id=? AND character_id=?",(int(active),world_id,character_id))
    def ignore(self, world_id, character_id, ignored=True):
        with self.db.connect() as c: c.execute("UPDATE world_characters SET ignored=? WHERE world_id=? AND character_id=?",(int(ignored),world_id,character_id))
    def delete_from_world(self, world_id, character_id):
        with self.db.connect() as c:
            c.execute("DELETE FROM world_plugin_instances WHERE world_id=? AND character_id=?",(world_id,character_id))
            c.execute("DELETE FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id))
    def merge(self, world_id, keep_id, remove_id):
        if keep_id==remove_id: return
        with self.db.connect() as c:
            keep=c.execute("SELECT core_json,dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,keep_id)).fetchone()
            remove=c.execute("SELECT core_json,dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,remove_id)).fetchone()
            if not keep or not remove: raise ValueError("合并角色必须同时存在于当前世界")
            keep_core=self._decode_json_object(keep["core_json"]); remove_core=self._decode_json_object(remove["core_json"])
            for key,value in remove_core.items():
                if keep_core.get(key) in (None,"","未知",[]): keep_core[key]=value
            priority={"auto":1,"plugin":2,"manual":3}
            if priority.get(remove_core.get("source_priority","auto"),1)>priority.get(keep_core.get("source_priority","auto"),1):
                keep_core["source_priority"]=remove_core.get("source_priority","auto")
            keep_dynamic=self._decode_json_object(keep["dynamic_json"]); remove_dynamic=self._decode_json_object(remove["dynamic_json"])
            def lock_values(dynamic, field):
                values = dynamic.get(field, [])
                if not isinstance(values, (list, tuple, set)):
                    return set()
                return {value for value in values if isinstance(value, str)}
            keep_manual_locks = lock_values(keep_dynamic, "_manual_fields")
            remove_manual_locks = lock_values(remove_dynamic, "_manual_fields")
            keep_npc_locks = lock_values(keep_dynamic, "_npc_manual_fields")
            remove_npc_locks = lock_values(remove_dynamic, "_npc_manual_fields")
            keep_locks = keep_manual_locks | keep_npc_locks
            remove_locks = remove_manual_locks | remove_npc_locks
            excluded_dynamic_fields = {
                "_manual_fields", "_npc_manual_fields", "manual_experiences",
                "recent_experiences", "inventory", "injuries",
            }
            for key,value in remove_dynamic.items():
                if key in excluded_dynamic_fields:
                    continue
                if key in remove_locks and key not in keep_locks:
                    keep_dynamic[key]=value
                elif key not in keep_locks and keep_dynamic.get(key) in (None,"","未知"):
                    keep_dynamic[key]=value
            for key in ("manual_experiences","recent_experiences","inventory","injuries"):
                left=keep_dynamic.get(key,[]) or []; right=remove_dynamic.get(key,[]) or []
                if not isinstance(left,list): left=[left]
                if not isinstance(right,list): right=[right]
                keep_dynamic[key]=list(dict.fromkeys(left+right))
            keep_dynamic["_manual_fields"]=sorted(keep_manual_locks|remove_manual_locks)
            keep_dynamic["_npc_manual_fields"]=sorted(keep_npc_locks|remove_npc_locks)
            c.execute("UPDATE world_characters SET core_json=?,dynamic_json=? WHERE world_id=? AND character_id=?",
                      (json.dumps(keep_core,ensure_ascii=False),json.dumps(keep_dynamic,ensure_ascii=False),world_id,keep_id))
            c.execute("INSERT OR IGNORE INTO character_events(world_id,character_id,event_id) SELECT world_id,?,event_id FROM character_events WHERE world_id=? AND character_id=?",(keep_id,world_id,remove_id))
            c.execute("DELETE FROM world_plugin_instances WHERE world_id=? AND character_id=? AND plugin_id IN (SELECT plugin_id FROM world_plugin_instances WHERE world_id=? AND character_id=?)",(world_id,remove_id,world_id,keep_id))
            c.execute("UPDATE world_plugin_instances SET character_id=? WHERE world_id=? AND character_id=?",(keep_id,world_id,remove_id))
            # Preserve directed relationships when duplicate character records are merged.
            rels=c.execute("SELECT * FROM character_relationships WHERE world_id=? AND (from_character_id=? OR to_character_id=?)",
                           (world_id,remove_id,remove_id)).fetchall()
            for rel in rels:
                left=keep_id if rel["from_character_id"]==remove_id else rel["from_character_id"]
                right=keep_id if rel["to_character_id"]==remove_id else rel["to_character_id"]
                c.execute("DELETE FROM character_relationships WHERE relationship_id=?",(rel["relationship_id"],))
                if left!=right:
                    c.execute("""INSERT INTO character_relationships
                        (relationship_id,world_id,from_character_id,to_character_id,relation_type,description,strength,status,source,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(world_id,from_character_id,to_character_id,relation_type)
                        DO UPDATE SET
                            description=CASE
                                WHEN character_relationships.source='manual' AND excluded.source!='manual'
                                THEN character_relationships.description ELSE excluded.description END,
                            strength=CASE
                                WHEN character_relationships.source='manual' AND excluded.source!='manual'
                                THEN character_relationships.strength ELSE excluded.strength END,
                            status=CASE
                                WHEN character_relationships.source='manual' AND excluded.source!='manual'
                                THEN character_relationships.status ELSE excluded.status END,
                            source=CASE
                                WHEN excluded.source='manual' THEN 'manual'
                                ELSE character_relationships.source END,
                            updated_at=excluded.updated_at""",
                        ("rel_"+uuid.uuid4().hex[:12],world_id,left,right,rel["relation_type"],rel["description"],rel["strength"],rel["status"],rel["source"],now_iso()))
            # Preserve historical attribution when a duplicate character is merged.
            c.execute("UPDATE character_relationship_history SET character_id=? WHERE world_id=? AND character_id=?",(keep_id,world_id,remove_id))
            c.execute("UPDATE character_relationship_history SET related_character_id=? WHERE world_id=? AND related_character_id=?",(keep_id,world_id,remove_id))
            # Remap one-sided cognition records as well, merging collisions without sharing them in reverse.
            cognition_rows = c.execute(
                "SELECT * FROM character_cognition WHERE world_id=? AND (observer_character_id=? OR target_character_id=?)",
                (world_id, remove_id, remove_id),
            ).fetchall()
            awareness_rank = {"unknown": 0, "heard_of": 1, "met": 2, "acquainted": 3}
            def claim_score(claim):
                try:
                    value = float(claim.get("confidence", 0) or 0)
                    return value if math.isfinite(value) else 0.0
                except (AttributeError, TypeError, ValueError, OverflowError):
                    return 0.0

            def merge_claim_json(left_raw, right_raw):
                try: left_values = json.loads(left_raw or "[]")
                except (TypeError, ValueError): left_values = []
                try: right_values = json.loads(right_raw or "[]")
                except (TypeError, ValueError): right_values = []
                merged = {}
                for claim in list(left_values if isinstance(left_values, list) else []) + list(right_values if isinstance(right_values, list) else []):
                    if isinstance(claim, dict):
                        content = str(claim.get("content", "")).strip()
                        if content and (
                            content not in merged
                            or claim.get("status") == "corrected"
                            or claim_score(claim) >= claim_score(merged[content])
                        ):
                            merged[content] = claim
                return list(merged.values())[-12:]
            for cognition in cognition_rows:
                old_observer = cognition["observer_character_id"]
                old_target = cognition["target_character_id"]
                new_observer = keep_id if old_observer == remove_id else old_observer
                new_target = keep_id if old_target == remove_id else old_target
                if new_observer == new_target:
                    c.execute(
                        "DELETE FROM character_cognition WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                        (world_id, old_observer, old_target),
                    )
                    continue
                existing = c.execute(
                    "SELECT * FROM character_cognition WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                    (world_id, new_observer, new_target),
                ).fetchone()
                if existing:
                    old_awareness = cognition["awareness"] if isinstance(cognition["awareness"], str) and cognition["awareness"] in awareness_rank else "unknown"
                    new_awareness = existing["awareness"] if isinstance(existing["awareness"], str) and existing["awareness"] in awareness_rank else "unknown"
                    old_rank = awareness_rank.get(old_awareness, 0)
                    new_rank = awareness_rank.get(new_awareness, 0)
                    awareness = old_awareness if old_rank > new_rank else new_awareness
                    try:
                        old_events = json.loads(cognition["source_event_ids_json"] or "[]")
                    except (TypeError, ValueError): old_events = []
                    try:
                        new_events = json.loads(existing["source_event_ids_json"] or "[]")
                    except (TypeError, ValueError): new_events = []
                    if not isinstance(old_events, list): old_events = []
                    if not isinstance(new_events, list): new_events = []
                    event_ids = list(dict.fromkeys(
                        [x for x in new_events + old_events if isinstance(x, str) and x]
                    ))[-30:]
                    source = "manual" if "manual" in (cognition["source"], existing["source"]) else "auto"
                    c.execute(
                        """UPDATE character_cognition SET awareness=?,impression=?,facts_json=?,beliefs_json=?,
                           source=?,confidence=?,source_event_ids_json=?,updated_at=?
                           WHERE world_id=? AND observer_character_id=? AND target_character_id=?""",
                        (
                            awareness, existing["impression"] or cognition["impression"],
                            json.dumps(merge_claim_json(existing["facts_json"], cognition["facts_json"]), ensure_ascii=False),
                            json.dumps(merge_claim_json(existing["beliefs_json"], cognition["beliefs_json"]), ensure_ascii=False),
                            source, max(claim_score({"confidence": existing["confidence"]}),
                                        claim_score({"confidence": cognition["confidence"]})),
                            json.dumps(event_ids, ensure_ascii=False), now_iso(),
                            world_id, new_observer, new_target,
                        ),
                    )
                    c.execute(
                        "DELETE FROM character_cognition WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                        (world_id, old_observer, old_target),
                    )
                else:
                    c.execute(
                        """UPDATE character_cognition SET observer_character_id=?,target_character_id=?,updated_at=?
                           WHERE world_id=? AND observer_character_id=? AND target_character_id=?""",
                        (new_observer, new_target, now_iso(), world_id, old_observer, old_target),
                    )
            state_row = c.execute(
                "SELECT state_json FROM world_states WHERE world_id=?",
                (world_id,),
            ).fetchone()
            if state_row:
                try:
                    state_data = self._decode_json_object(state_row["state_json"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    state_data = {}
                participants = state_data.get("scene_participant_ids", [])
                if isinstance(participants, list):
                    state_data["scene_participant_ids"] = list(dict.fromkeys(
                        keep_id if item == remove_id else item
                        for item in participants
                        if isinstance(item, str)
                    ))
                    c.execute(
                        "UPDATE world_states SET state_json=?,version=version+1,updated_at=? WHERE world_id=?",
                        (json.dumps(state_data, ensure_ascii=False), now_iso(), world_id),
                    )
            c.execute("DELETE FROM world_characters WHERE world_id=? AND character_id=?",(world_id,remove_id))

    def set_relationship(self, world_id, from_character_id, to_character_id, relation_type,
                         description="", strength=0, status="active", source="manual", source_event_ids=None):
        if not isinstance(relation_type, str) or not relation_type.strip():
            raise ValueError("关系类型不能为空")
        relation_type = relation_type.strip()[:80]
        if from_character_id==to_character_id: raise ValueError("角色不能与自己建立关系")
        try:
            if isinstance(strength, bool):
                raise ValueError
            numeric_strength = float(strength)
            if not math.isfinite(numeric_strength):
                raise ValueError
            strength = max(-100, min(100, int(numeric_strength)))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("关系强度必须为 -100 到 100 的有限数值")
        description = description.strip()[:1000] if isinstance(description, str) else ""
        status = status.strip()[:40] if isinstance(status, str) and status.strip() else "active"
        if source not in ("manual", "auto", "plugin"):
            raise ValueError("关系来源无效")
        if source_event_ids is not None:
            if not isinstance(source_event_ids, (list, tuple, set)):
                raise ValueError("来源事件 ID 必须是数组")
            source_event_ids = [
                value for value in source_event_ids
                if isinstance(value, str) and value
            ][:100]
        now=now_iso()
        with self.db.connect() as c:
            valid=c.execute("""SELECT COUNT(*) n FROM world_characters
                WHERE world_id=? AND character_id IN (?,?)""",
                (world_id,from_character_id,to_character_id)).fetchone()["n"]
            if valid!=2: raise ValueError("关系双方必须都属于当前世界")
            row=c.execute("""SELECT relationship_id,source FROM character_relationships
                WHERE world_id=? AND from_character_id=? AND to_character_id=? AND relation_type=?""",
                (world_id,from_character_id,to_character_id,relation_type)).fetchone()
            if row:
                if row["source"]=="manual" and source!="manual":
                    return row["relationship_id"]
                previous = c.execute(
                    "SELECT relation_type,description,strength,status FROM character_relationships WHERE relationship_id=?",
                    (row["relationship_id"],),
                ).fetchone()
                next_values = {
                    "relation_type": relation_type,
                    "description": str(description).strip(),
                    "strength": strength,
                    "status": str(status),
                }
                c.execute("""UPDATE character_relationships SET description=?,strength=?,status=?,source=?,updated_at=?
                    WHERE relationship_id=?""",(next_values["description"],strength,next_values["status"],str(source),now,row["relationship_id"]))
                for field_name, new_value in next_values.items():
                    self._write_history(
                        c, world_id, "relationship_" + field_name,
                        previous[field_name], new_value, source=source,
                        character_id=from_character_id, relationship_id=row["relationship_id"],
                        related_character_id=to_character_id, source_event_ids=source_event_ids,
                    )
                return row["relationship_id"]
            rid="rel_"+uuid.uuid4().hex[:12]
            c.execute("""INSERT INTO character_relationships
                (relationship_id,world_id,from_character_id,to_character_id,relation_type,description,strength,status,source,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (rid,world_id,from_character_id,to_character_id,relation_type,str(description).strip(),strength,str(status),str(source),now))
            for field_name, value in {
                "relation_type": relation_type, "description": str(description).strip(),
                "strength": strength, "status": str(status),
            }.items():
                self._write_history(
                    c, world_id, "relationship_" + field_name, None, value,
                    source=source, character_id=from_character_id, relationship_id=rid,
                    related_character_id=to_character_id, source_event_ids=source_event_ids,
                )
            return rid

    def list_relationships(self, world_id, character_id=None):
        sql="""SELECT r.*,a.canonical_name AS from_name,b.canonical_name AS to_name
            FROM character_relationships r
            JOIN world_characters wa ON wa.world_id=r.world_id AND wa.character_id=r.from_character_id
            JOIN world_characters wb ON wb.world_id=r.world_id AND wb.character_id=r.to_character_id
            JOIN characters a ON a.character_id=r.from_character_id
            JOIN characters b ON b.character_id=r.to_character_id
            WHERE r.world_id=?"""
        args=[world_id]
        if character_id:
            sql+=" AND (r.from_character_id=? OR r.to_character_id=?)"; args.extend([character_id,character_id])
        sql+=" ORDER BY r.updated_at DESC"
        with self.db.connect() as c: rows=[dict(x) for x in c.execute(sql,args).fetchall()]
        names={x["character_id"]:x["canonical_name"] for x in self.list_world(world_id,include_ignored=True)}
        for row in rows:
            row["from_name"]=names.get(row["from_character_id"],row["from_name"])
            row["to_name"]=names.get(row["to_character_id"],row["to_name"])
        return rows

    def delete_relationship(self, world_id, relationship_id):
        with self.db.connect() as c:
            row = c.execute(
                "SELECT from_character_id,to_character_id,relation_type,description,strength,status FROM character_relationships WHERE world_id=? AND relationship_id=?",
                (world_id, relationship_id),
            ).fetchone()
            if not row:
                return False
            self._write_history(
                c, world_id, "relationship_deleted",
                {"type": row["relation_type"], "description": row["description"],
                 "strength": row["strength"], "status": row["status"]},
                None, source="manual", character_id=row["from_character_id"],
                relationship_id=relationship_id, related_character_id=row["to_character_id"],
            )
            cur=c.execute("DELETE FROM character_relationships WHERE world_id=? AND relationship_id=?",(world_id,relationship_id))
            return cur.rowcount==1

    def list_relationship_history(self, world_id, character_id=None, limit=100):
        sql = "SELECT * FROM character_relationship_history WHERE world_id=?"
        args = [world_id]
        if character_id:
            sql += " AND (character_id=? OR related_character_id=?)"
            args.extend([character_id, character_id])
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(max(1, min(500, int(limit))))
        with self.db.connect() as c:
            rows = [dict(row) for row in c.execute(sql, args).fetchall()]
        for row in rows:
            row["old_value"] = self._decode_json_value(row.pop("old_value_json"))
            row["new_value"] = self._decode_json_value(row.pop("new_value_json"))
            source_ids = self._decode_json_value(row.pop("source_event_ids_json") or "[]", [])
            row["source_event_ids"] = source_ids if isinstance(source_ids, list) else []
        return rows

    @staticmethod
    def _decode_json_list(value):
        try:
            decoded = json.loads(value or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
        return decoded if isinstance(decoded, list) else []

    def list_character_cognitions(self, world_id, observer_character_id):
        """List every other current-world character from this observer's one-sided point of view."""
        roster = self.list_world(world_id, include_ignored=False)
        observer = next((item for item in roster if item["character_id"] == observer_character_id), None)
        if observer is None:
            raise ValueError("当前世界不存在该观察角色")
        with self.db.connect() as c:
            rows = c.execute(
                "SELECT * FROM character_cognition WHERE world_id=? AND observer_character_id=?",
                (world_id, observer_character_id),
            ).fetchall()
        saved = {row["target_character_id"]: dict(row) for row in rows}
        labels = {
            "unknown": "陌生人（尚未听说）",
            "heard_of": "听说过",
            "met": "见过",
            "acquainted": "认识",
        }
        result = []
        for target in roster:
            target_id = target["character_id"]
            if target_id == observer_character_id:
                continue
            row = saved.get(target_id)
            if row:
                item = {
                    "awareness": row.get("awareness", "unknown"),
                    "impression": row.get("impression", ""),
                    "known_facts": self._decode_json_list(row.get("facts_json")),
                    "beliefs": self._decode_json_list(row.get("beliefs_json")),
                    "source": row.get("source", "auto"),
                    "confidence": row.get("confidence", 0.0),
                    "source_event_ids": self._decode_json_list(row.get("source_event_ids_json")),
                    "updated_at": row.get("updated_at", ""),
                    "has_record": True,
                }
            else:
                item = {
                    "awareness": "unknown", "impression": "", "known_facts": [],
                    "beliefs": [], "source": "default", "confidence": 0.0,
                    "source_event_ids": [], "updated_at": "", "has_record": False,
                }
            item.update({
                "observer_character_id": observer_character_id,
                "target_character_id": target_id,
                "target_name": target["canonical_name"],
                "awareness_label": labels.get(item["awareness"], labels["unknown"]),
            })
            result.append(item)
        return result

    def list_cognition_records(self, world_id, observer_character_ids=None):
        """Fetch persisted directed cognition rows in one query for context and graph rendering."""
        query = "SELECT * FROM character_cognition WHERE world_id=?"
        params = [world_id]
        if observer_character_ids is not None:
            ids = list(dict.fromkeys(
                value for value in observer_character_ids
                if isinstance(value, str) and value
            ))
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            query += f" AND observer_character_id IN ({placeholders})"
            params.extend(ids)
        query += " ORDER BY updated_at DESC"
        with self.db.connect() as c:
            rows = c.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["known_facts"] = self._decode_json_list(item.get("facts_json"))
            item["beliefs"] = self._decode_json_list(item.get("beliefs_json"))
            item["source_event_ids"] = self._decode_json_list(item.get("source_event_ids_json"))
            result.append(item)
        return result

    def update_character_cognition(
        self, world_id, observer_character_id, target_character_id, *,
        awareness=None, impression=None, known_facts=None, beliefs=None,
        source="auto", confidence=0.0, source_event_ids=None,
    ):
        """Update one direction only; knowledge is never copied to the reverse direction."""
        if observer_character_id == target_character_id:
            raise ValueError("角色不能记录自己对自己的认知")
        source = source if source in ("auto", "manual") else "auto"
        awareness_rank = {"unknown": 0, "heard_of": 1, "met": 2, "acquainted": 3}
        if awareness is not None and awareness not in awareness_rank:
            raise ValueError("人物认知阶段无效")
        with self.db.connect() as c:
            valid = c.execute(
                "SELECT COUNT(*) AS n FROM world_characters WHERE world_id=? AND character_id IN (?,?)",
                (world_id, observer_character_id, target_character_id),
            ).fetchone()["n"]
            if valid != 2:
                raise ValueError("认知双方必须都属于当前世界")
            row = c.execute(
                "SELECT * FROM character_cognition WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                (world_id, observer_character_id, target_character_id),
            ).fetchone()
            previous = dict(row) if row else {}
            if previous.get("source") == "manual" and source != "manual":
                return False

            old_awareness = previous.get("awareness", "unknown")
            next_awareness = awareness or old_awareness
            if source != "manual" and awareness_rank[next_awareness] < awareness_rank[old_awareness]:
                next_awareness = old_awareness

            def normalize_claims(values, default_source, max_items=12):
                output = self._decode_json_list(values) if isinstance(values, str) else []
                if not isinstance(values, (list, tuple)):
                    return output
                merged = {str(item.get("content", "")).strip(): dict(item)
                          for item in output if isinstance(item, dict) and str(item.get("content", "")).strip()}
                allowed_sources = {
                    "direct_observation", "player_told", "npc_told", "rumor",
                    "inference", "manual",
                }
                for value in values:
                    if isinstance(value, str):
                        content = value.strip()[:300]
                        item_source, item_confidence, status = default_source, 0.5, "current"
                    elif isinstance(value, dict):
                        content = str(value.get("content", "")).strip()[:300]
                        item_source = value.get("source", default_source)
                        if item_source not in allowed_sources:
                            item_source = default_source
                        try:
                            parsed_confidence = float(value.get("confidence", 0.5))
                            item_confidence = (
                                max(0.0, min(1.0, parsed_confidence))
                                if math.isfinite(parsed_confidence) else 0.5
                            )
                        except (TypeError, ValueError, OverflowError):
                            item_confidence = 0.5
                        status = value.get("status", "current")
                        if status not in ("current", "corrected", "unverified"):
                            status = "current"
                    else:
                        continue
                    if not content:
                        continue
                    existing = merged.get(content)
                    candidate = {
                        "content": content, "source": item_source,
                        "confidence": item_confidence, "status": status,
                    }
                    try:
                        existing_confidence = float(existing.get("confidence", 0.0)) if existing else 0.0
                        if not math.isfinite(existing_confidence):
                            existing_confidence = 0.0
                    except (TypeError, ValueError, OverflowError):
                        existing_confidence = 0.0
                    if existing is None or status == "corrected" or item_confidence >= existing_confidence:
                        merged[content] = candidate
                return list(merged.values())[-max_items:]

            old_facts = self._decode_json_list(previous.get("facts_json"))
            old_beliefs = self._decode_json_list(previous.get("beliefs_json"))
            facts = normalize_claims(
                old_facts + list(known_facts or []) if isinstance(known_facts, (list, tuple)) else old_facts,
                "direct_observation",
            )
            belief_values = old_beliefs + list(beliefs or []) if isinstance(beliefs, (list, tuple)) else old_beliefs
            belief_rows = normalize_claims(belief_values, "inference")
            next_impression = previous.get("impression", "") if impression is None else str(impression).strip()[:500]
            try:
                parsed_confidence = float(confidence)
                next_confidence = (
                    max(0.0, min(1.0, parsed_confidence))
                    if math.isfinite(parsed_confidence) else 0.0
                )
            except (TypeError, ValueError, OverflowError):
                next_confidence = 0.0
            event_ids = self._decode_json_list(previous.get("source_event_ids_json"))
            for event_id in (source_event_ids or []):
                if isinstance(event_id, str) and event_id and event_id not in event_ids:
                    event_ids.append(event_id)
            event_ids = event_ids[-30:]
            now = now_iso()
            c.execute(
                """INSERT INTO character_cognition(
                    world_id,observer_character_id,target_character_id,awareness,impression,
                    facts_json,beliefs_json,source,confidence,source_event_ids_json,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(world_id,observer_character_id,target_character_id) DO UPDATE SET
                    awareness=excluded.awareness,impression=excluded.impression,
                    facts_json=excluded.facts_json,beliefs_json=excluded.beliefs_json,
                    source=excluded.source,confidence=MAX(character_cognition.confidence,excluded.confidence),
                    source_event_ids_json=excluded.source_event_ids_json,updated_at=excluded.updated_at""",
                (
                    world_id, observer_character_id, target_character_id, next_awareness,
                    next_impression, json.dumps(facts, ensure_ascii=False),
                    json.dumps(belief_rows, ensure_ascii=False), source, next_confidence,
                    json.dumps(event_ids, ensure_ascii=False), now,
                ),
            )
        return True

    def update_npc_profile(self, world_id, character_id, fields, source="manual"):
        allowed={"goals","motivations","secrets","knowledge","behavior_rules","current_intention",
                 "autonomy_enabled","schedule","faction","trust_level","current_location","current_state"}
        if not isinstance(fields, dict):
            raise ValueError("NPC 动态更新必须是对象")
        with self.db.connect() as c:
            row=c.execute("SELECT core_json,dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",
                          (world_id,character_id)).fetchone()
            if not row: raise ValueError("当前世界不存在该角色")
            core=self._decode_json_object(row["core_json"]); dynamic=self._decode_json_object(row["dynamic_json"])
            dynamic_locks = set()
            for lock_field in ("_manual_fields", "_npc_manual_fields"):
                values = dynamic.get(lock_field, [])
                if isinstance(values, (list, tuple, set)):
                    dynamic_locks.update(value for value in values if isinstance(value, str))
            core_fields = {"motivations","secrets","behavior_rules","faction"}
            core_priority = core.get("source_priority", "auto")
            for key,value in fields.items():
                if key not in allowed: continue
                if key in core_fields:
                    if source == "auto" and core_priority in ("manual", "plugin"):
                        continue
                    if source == "plugin" and core_priority == "manual":
                        continue
                    core[key]=value
                    if source in ("manual", "plugin"):
                        core_priority = source
                        core["source_priority"] = source
                else:
                    if source != "manual" and key in dynamic_locks:
                        continue
                    dynamic[key]=value
            if source=="manual":
                existing_locks = dynamic.get("_npc_manual_fields", [])
                if not isinstance(existing_locks, (list, tuple, set)):
                    existing_locks = []
                locks = {value for value in existing_locks if isinstance(value, str)}
                locks.update(
                    key for key in fields
                    if key in allowed and key not in core_fields
                )
                dynamic["_npc_manual_fields"] = sorted(locks)
            c.execute("UPDATE world_characters SET core_json=?,dynamic_json=? WHERE world_id=? AND character_id=?",
                      (json.dumps(core,ensure_ascii=False),json.dumps(dynamic,ensure_ascii=False),world_id,character_id))
