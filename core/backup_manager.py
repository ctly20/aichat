import json, sqlite3, shutil, uuid, os, math
from pathlib import Path
from datetime import datetime
from core.database import Database

WORLD_TABLES={
    "chat_sessions":"session_id, title, created_at",
    "chat_messages":"message_id, session_id, role, content, created_at",
    "world_characters":"character_id, core_json, dynamic_json, active, ignored, confidence, last_seen",
    "character_relationships":"relationship_id, from_character_id, to_character_id, relation_type, description, strength, status, source, updated_at",
    "character_relationship_history":"history_id, character_id, relationship_id, related_character_id, field_name, old_value_json, new_value_json, source, created_at, source_event_ids_json",
    "character_cognition":"observer_character_id, target_character_id, awareness, impression, facts_json, beliefs_json, source, confidence, source_event_ids_json, updated_at",
    "world_lore":"lore_id, title, content, rule_type, learning_status, word_count, priority, created_at, updated_at",
    "world_states":"state_json, version, updated_at",
    "world_events":"event_id, event_json, compressed, created_at",
    "memory_summaries":"summary_id, summary_json, source_event_ids, version, created_at",
    "memory_entries":"memory_id, category, title, content, importance, pinned, tags_json, source_message_ids, source_event_ids, active, created_at, updated_at",
    "memory_snapshots":"snapshot_id, snapshot_json, source, created_at",
    "world_plugin_instances":"plugin_id, character_id, active_profile, state_json, created_at, updated_at",
}

class BackupManager:
    def __init__(self,db): self.db=db
    def backup_database(self,destination):
        dest=Path(destination).expanduser().resolve()
        if dest == self.db.path.expanduser().resolve():
            raise ValueError("备份目标不能是当前正在使用的数据库文件")
        dest.parent.mkdir(parents=True,exist_ok=True)
        temp=dest.with_name(dest.name+f".{uuid.uuid4().hex}.tmp")
        source=sqlite3.connect(self.db.path)
        target=None
        try:
            target=sqlite3.connect(temp)
            source.backup(target)
            result=target.execute("PRAGMA integrity_check").fetchone()[0]
            if result!="ok":
                raise ValueError("数据库备份完整性检查失败")
            target.close()
            target=None
            os.replace(temp,dest)
        finally:
            if target is not None:
                target.close()
            source.close()
            temp.unlink(missing_ok=True)
        return str(dest)
    def restore_database(self,source_path):
        source=Path(source_path)
        if not source.exists(): raise FileNotFoundError(source)
        if source.resolve()==self.db.path.resolve(): raise ValueError("不能将当前数据库作为恢复来源")

        # Stage and migrate the candidate away from the live database. A failed
        # migration must never replace the user's current, working database.
        self.db.path.parent.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        temp=self.db.path.with_name(self.db.path.name+f".restore_{stamp}.tmp")
        current_backup=self.db.path.with_name(
            self.db.path.stem+f"_before_restore_{stamp}"+self.db.path.suffix
        )
        try:
            shutil.copy2(source,temp)
            check=sqlite3.connect(temp)
            try:
                result=check.execute("PRAGMA integrity_check").fetchone()[0]
                has_worlds=check.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worlds'"
                ).fetchone()
                if result!="ok" or not has_worlds:
                    raise ValueError("备份文件损坏或不是世界系统数据库")
            finally:
                check.close()

            # Database initialization applies all current schema migrations.
            candidate=Database(temp)
            check=sqlite3.connect(temp)
            try:
                result=check.execute("PRAGMA integrity_check").fetchone()[0]
                foreign_key_errors=check.execute("PRAGMA foreign_key_check").fetchall()
                if result!="ok" or foreign_key_errors:
                    raise ValueError("备份迁移后完整性检查失败，已取消恢复")
                if not check.execute("SELECT 1 FROM worlds LIMIT 1").fetchone():
                    raise ValueError("备份数据库中没有可恢复的世界")
            finally:
                check.close()

            # Make a consistent backup of the live DB immediately before swap.
            if self.db.path.exists():
                self.backup_database(current_backup)
            os.replace(temp,self.db.path)
            return str(current_backup) if current_backup.exists() else ""
        finally:
            if temp.exists():
                temp.unlink(missing_ok=True)
    def export_world(self,world_id,destination):
        dest=Path(destination).expanduser().resolve()
        if dest == self.db.path.expanduser().resolve():
            raise ValueError("世界导出目标不能是当前正在使用的数据库文件")
        with self.db.connect() as c:
            world=c.execute("SELECT * FROM worlds WHERE world_id=?",(world_id,)).fetchone()
            if not world: raise ValueError("世界不存在")
            payload={"format":"WorldSystemWorldExport","version":1,"world":dict(world),"tables":{}}
            for table,columns in WORLD_TABLES.items():
                if table in {"chat_sessions","chat_messages","world_characters","character_relationships","world_lore","world_states","world_events","memory_summaries","memory_entries","memory_snapshots","world_plugin_instances","character_relationship_history","character_cognition"}:
                    rows=c.execute(f"SELECT {columns} FROM {table} WHERE world_id=?",(world_id,)).fetchall()
                    payload["tables"][table]=[dict(r) for r in rows]
            # Include global character entities referenced by this world's local snapshots.
            ids=[r["character_id"] for r in payload["tables"]["world_characters"]]
            payload["global_characters"]=[]
            if ids:
                marks=",".join("?" for _ in ids)
                payload["global_characters"]=[dict(r) for r in c.execute(f"SELECT * FROM characters WHERE character_id IN ({marks})",ids).fetchall()]
                payload["character_events"]=[dict(r) for r in c.execute(f"SELECT character_id,event_id FROM character_events WHERE world_id=? AND character_id IN ({marks})",[world_id,*ids]).fetchall()]
            plugin_ids=[r["plugin_id"] for r in payload["tables"].get("world_plugin_instances",[])]
            payload["global_plugins"]=[]
            if plugin_ids:
                marks=",".join("?" for _ in plugin_ids)
                payload["global_plugins"]=[dict(r) for r in c.execute(f"SELECT * FROM plugins WHERE plugin_id IN ({marks})",plugin_ids).fetchall()]
        dest.parent.mkdir(parents=True,exist_ok=True)
        # Write beside the destination and atomically replace it only after the
        # complete JSON document has reached disk. An interrupted export must
        # not leave a truncated file at the user's chosen destination.
        temp=dest.with_name(dest.name+f".{uuid.uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
            os.replace(temp,dest)
        finally:
            temp.unlink(missing_ok=True)
        return str(dest)
    @staticmethod
    def _validate_import_json(tables, global_characters, global_plugins):
        """Reject malformed JSON columns before an imported world can be committed."""
        def finite_number(value):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return False
            try:
                return math.isfinite(float(value))
            except (TypeError, ValueError, OverflowError):
                return False
        def reject_constant(value):
            raise ValueError(f"非标准 JSON 数值：{value}")

        def parse_finite_float(value):
            parsed = float(value)
            if not math.isfinite(parsed):
                raise ValueError(f"超出范围的 JSON 数值：{value}")
            return parsed

        def finite_tree(value):
            if isinstance(value, float):
                return math.isfinite(value)
            if isinstance(value, dict):
                return all(finite_tree(key) and finite_tree(item) for key, item in value.items())
            if isinstance(value, list):
                return all(finite_tree(item) for item in value)
            return True

        def check(rows, fields, table_name, optional_fields=()):
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    raise ValueError(f"导入数据无效：{table_name} 第 {index + 1} 条记录不是对象")
                for field, expected in fields.items():
                    if field not in row and field in optional_fields:
                        continue
                    raw = row.get(field)
                    try:
                        value = json.loads(raw, parse_constant=reject_constant) if isinstance(raw, str) else raw
                    except (TypeError, ValueError) as exc:
                        raise ValueError(
                            f"导入数据无效：{table_name}.{field} 不是有效 JSON"
                        ) from exc
                    if not finite_tree(value):
                        raise ValueError(f"导入数据无效：{table_name}.{field} 包含超出范围的数字")
                    if not isinstance(value, expected):
                        expected_name = "对象" if expected is dict else "数组" if expected is list else "JSON 值"
                        raise ValueError(
                            f"导入数据无效：{table_name}.{field} 必须是 JSON{expected_name}"
                        )

        check(global_characters, {"core_json": dict}, "global_characters")
        check(global_plugins, {"definition_json": dict}, "global_plugins")
        specs = {
            "world_characters": {"core_json": dict, "dynamic_json": dict},
            "world_states": {"state_json": dict},
            "world_events": {"event_json": dict},
            "memory_summaries": {"summary_json": dict, "source_event_ids": list},
            "memory_entries": {
                "tags_json": list, "source_message_ids": list, "source_event_ids": list
            },
            "memory_snapshots": {"snapshot_json": dict},
            "character_relationship_history": {
                "old_value_json": object, "new_value_json": object,
                "source_event_ids_json": list
            },
            "character_cognition": {
                "facts_json": list, "beliefs_json": list,
                "source_event_ids_json": list
            },
            "world_plugin_instances": {"state_json": dict},
        }
        optional_by_table = {
            "character_relationship_history": {"source_event_ids_json"},
            "character_cognition": {"source_event_ids_json"},
            "memory_entries": {"source_message_ids", "source_event_ids"},
        }
        for table_name, fields in specs.items():
            check(
                tables.get(table_name, []), fields, table_name,
                optional_fields=optional_by_table.get(table_name, ()),
            )

        def decoded_field(row, field, default):
            raw = row.get(field, default)
            if isinstance(raw, str):
                try:
                    return json.loads(raw, parse_constant=reject_constant, parse_float=parse_finite_float)
                except (TypeError, ValueError):
                    return default
            return raw

        for index, row in enumerate(tables.get("world_events", [])):
            event = decoded_field(row, "event_json", {})
            if not isinstance(event, dict):
                raise ValueError(f"导入数据无效：world_events 第 {index + 1} 条事件必须是对象")
            participants = event.get("participants", [])
            if not isinstance(participants, list) or any(not isinstance(value, str) for value in participants):
                raise ValueError(f"导入数据无效：world_events 第 {index + 1} 条 participants 必须是字符串数组")
            state_changes = event.get("state_changes", [])
            if not isinstance(state_changes, list) or any(not isinstance(value, dict) for value in state_changes):
                raise ValueError(f"导入数据无效：world_events 第 {index + 1} 条 state_changes 必须是对象数组")
            hooks = event.get("unresolved_hooks", [])
            if hooks is None:
                event["unresolved_hooks"] = []
                row["event_json"] = json.dumps(event, ensure_ascii=False)
            elif not isinstance(hooks, list) or any(not isinstance(value, str) for value in hooks):
                raise ValueError(f"导入数据无效：world_events 第 {index + 1} 条 unresolved_hooks 必须是字符串数组")

        for index, row in enumerate(tables.get("world_states", [])):
            state = decoded_field(row, "state_json", {})
            for field in ("active_events", "scene_participant_ids", "unresolved_hooks"):
                if field in state and (
                    not isinstance(state[field], list)
                    or any(not isinstance(value, str) for value in state[field])
                ):
                    raise ValueError(f"导入数据无效：world_states 第 {index + 1} 条 {field} 必须是字符串数组")

        for table_name, fields in (
            ("memory_summaries", ("source_event_ids",)),
            ("memory_entries", ("tags_json", "source_message_ids", "source_event_ids")),
            ("character_cognition", ("source_event_ids_json",)),
        ):
            for index, row in enumerate(tables.get(table_name, [])):
                for field in fields:
                    if field not in row:
                        continue
                    values = decoded_field(row, field, [])
                    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                        raise ValueError(f"导入数据无效：{table_name} 第 {index + 1} 条 {field} 必须是字符串数组")

        for index, row in enumerate(tables.get("character_cognition", [])):
            for field in ("facts_json", "beliefs_json"):
                values = decoded_field(row, field, [])
                if not isinstance(values, list) or any(
                    not isinstance(value, str)
                    and not (isinstance(value, dict) and isinstance(value.get("content"), str))
                    for value in values
                ):
                    raise ValueError(f"导入数据无效：character_cognition 第 {index + 1} 条 {field} 格式无效")

        for index, row in enumerate(tables.get("world_plugin_instances", [])):
            if not isinstance(row.get("active_profile", ""), str):
                raise ValueError(f"导入数据无效：world_plugin_instances 第 {index + 1} 条 active_profile 必须是文本")

        # Validate nested character fields that are consumed directly by Qt widgets
        # and NPC/world simulation after import.
        for index, row in enumerate(tables.get("character_relationships", [])):
            strength = row.get("strength", 0)
            if not finite_number(strength) or not -100 <= strength <= 100:
                raise ValueError(f"导入数据无效：character_relationships 第 {index + 1} 条 strength 必须是 -100 到 100 的有限数值")
            for field in ("relation_type", "description", "status", "source"):
                if field in row and not isinstance(row[field], str):
                    raise ValueError(f"导入数据无效：character_relationships 第 {index + 1} 条 {field} 必须是文本")
        for index, row in enumerate(tables.get("character_cognition", [])):
            awareness = row.get("awareness", "unknown")
            if not isinstance(awareness, str) or awareness not in {"unknown", "heard_of", "met", "acquainted"}:
                raise ValueError(f"导入数据无效：character_cognition 第 {index + 1} 条 awareness 无效")
            confidence = row.get("confidence", 0.0)
            if not finite_number(confidence):
                raise ValueError(f"导入数据无效：character_cognition 第 {index + 1} 条 confidence 必须是有限数值")
            if "impression" in row and not isinstance(row["impression"], str):
                raise ValueError(f"导入数据无效：character_cognition 第 {index + 1} 条 impression 必须是文本")

        for index, row in enumerate(tables.get("world_characters", [])):
            core = json.loads(row["core_json"]) if isinstance(row.get("core_json"), str) else row.get("core_json", {})
            dynamic = json.loads(row["dynamic_json"]) if isinstance(row.get("dynamic_json"), str) else row.get("dynamic_json", {})
            for field in ("name", "identity", "relationships", "description", "group", "title", "other_settings"):
                if field in core and not isinstance(core[field], str):
                    raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 core.{field} 必须是文本")
            for field in ("talents", "personality", "motivations", "secrets", "behavior_rules", "aliases"):
                if field in core and (
                    not isinstance(core[field], list)
                    or any(not isinstance(value, str) for value in core[field])
                ):
                    raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 core.{field} 必须是字符串数组")
            affection = dynamic.get("affection")
            if affection is not None and (
                not isinstance(affection, (int, float)) or isinstance(affection, bool)
            ):
                raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 dynamic.affection 必须是数字")
            for field in (
                "opinion_of_player", "relationship_progress", "current_location",
                "current_state", "current_intention", "current_personality_stage",
            ):
                if field in dynamic and not isinstance(dynamic[field], str):
                    raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 dynamic.{field} 必须是文本")
            for field in ("injuries", "inventory", "goals", "knowledge"):
                if field in dynamic and (
                    not isinstance(dynamic[field], list)
                    or any(not isinstance(value, str) for value in dynamic[field])
                ):
                    raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 dynamic.{field} 必须是字符串数组")
            if "schedule" in dynamic and not isinstance(dynamic["schedule"], (str, list)):
                raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 dynamic.schedule 格式无效")
            for field in ("_manual_fields", "_npc_manual_fields"):
                if field in dynamic and (
                    not isinstance(dynamic[field], list)
                    or any(not isinstance(value, str) for value in dynamic[field])
                ):
                    raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 {field} 必须是字符串数组")
            if "autonomy_enabled" in dynamic and not isinstance(dynamic["autonomy_enabled"], bool):
                raise ValueError(f"导入数据无效：world_characters 第 {index + 1} 条 dynamic.autonomy_enabled 必须是布尔值")

    def import_world(self,source_path,new_name=None):
        payload=json.loads(Path(source_path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("format")!="WorldSystemWorldExport":
            raise ValueError("不是有效的世界系统导出文件")
        tables=payload.get("tables",{})
        if not isinstance(tables, dict):
            raise ValueError("导入数据无效：tables 必须是对象")
        for table_name, rows in tables.items():
            if not isinstance(rows, list):
                raise ValueError(f"导入数据无效：{table_name} 必须是数组")
        global_characters = payload.get("global_characters", [])
        global_plugins = payload.get("global_plugins", [])
        if not isinstance(global_characters, list) or not isinstance(global_plugins, list):
            raise ValueError("导入数据无效：全局人物卡或角色数据必须是数组")
        self._validate_import_json(tables, global_characters, global_plugins)
        import_tag=uuid.uuid4().hex[:8]
        id_map={}
        with self.db.connect() as c:
            # Create the imported world in the same transaction as its contents.
            # A malformed/incompatible export must not leave an empty world behind
            # or change which world is active.
            new_id=self.db.create_world(
                new_name or (payload["world"]["name"]+"（导入）"),
                conn=c,
                activate=True,
            )
            c.execute("DELETE FROM chat_sessions WHERE world_id=?",(new_id,))
            for char in payload.get("global_characters",[]):
                old=char["character_id"]; new="char_import_"+import_tag+"_"+old[-8:]
                id_map[old]=new
                c.execute("INSERT OR IGNORE INTO characters(character_id,canonical_name,core_json,core_version,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                          (new,char["canonical_name"],char["core_json"],char["core_version"],char["created_at"],char["updated_at"]))
            plugin_id_map={}
            for plugin in payload.get("global_plugins",[]):
                old=plugin["plugin_id"]; new="plug_import_"+import_tag+"_"+old[-8:]; plugin_id_map[old]=new
                c.execute("INSERT OR IGNORE INTO plugins(plugin_id,name,plugin_type,definition_json,enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                          (new,plugin["name"],plugin["plugin_type"],plugin["definition_json"],plugin["enabled"],plugin["created_at"],plugin["updated_at"]))
            for row in tables.get("world_characters",[]):
                c.execute("INSERT OR IGNORE INTO world_characters(world_id,character_id,core_json,dynamic_json,active,ignored,confidence,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                          (new_id,id_map[row["character_id"]],row["core_json"],row["dynamic_json"],row["active"],row["ignored"],row["confidence"],row["last_seen"]))
            session_map={}
            relationship_map={}
            for row in tables.get("character_relationships",[]):
                left=id_map.get(row["from_character_id"]); right=id_map.get(row["to_character_id"])
                if left and right:
                    new_relationship_id="rel_import_"+import_tag+"_"+row["relationship_id"][-8:]
                    relationship_map[row["relationship_id"]]=new_relationship_id
                    c.execute("""INSERT INTO character_relationships
                        (relationship_id,world_id,from_character_id,to_character_id,relation_type,description,strength,status,source,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (new_relationship_id,new_id,left,right,row["relation_type"],row["description"],
                         row["strength"],row["status"],row["source"],row["updated_at"]))
            for row in tables.get("chat_sessions",[]):
                sid="session_import_"+import_tag+"_"+row["session_id"][-8:]; session_map[row["session_id"]]=sid
                c.execute("INSERT INTO chat_sessions(session_id,world_id,title,created_at) VALUES(?,?,?,?)",(sid,new_id,row["title"],row["created_at"]))
            if not session_map:
                from core.database import now_iso
                sid="session_import_"+import_tag
                c.execute("INSERT INTO chat_sessions(session_id,world_id,title,created_at) VALUES(?,?,?,?)",(sid,new_id,"主要对话",now_iso()))
            message_map={}
            for row in tables.get("chat_messages",[]):
                new_message_id="msg_import_"+import_tag+"_"+row["message_id"][-8:]
                message_map[row["message_id"]]=new_message_id
                c.execute("INSERT INTO chat_messages(message_id,world_id,session_id,role,content,created_at) VALUES(?,?,?,?,?,?)",
                          (new_message_id,new_id,session_map[row["session_id"]],row["role"],row["content"],row["created_at"]))
            for row in tables.get("world_lore",[]):
                c.execute("INSERT INTO world_lore(lore_id,world_id,title,content,rule_type,learning_status,word_count,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          ("lore_import_"+import_tag+"_"+row["lore_id"][-8:],new_id,row["title"],row["content"],row.get("rule_type") if row.get("rule_type") in ("hard","soft") else "soft",row["learning_status"],row["word_count"],row["priority"],row["created_at"],row["updated_at"]))
            for row in tables.get("world_states",[]):
                c.execute("INSERT OR REPLACE INTO world_states(world_id,state_json,version,updated_at) VALUES(?,?,?,?)",(new_id,row["state_json"],row["version"],row["updated_at"]))
            event_map={}
            for row in tables.get("world_events",[]):
                eid="event_import_"+import_tag+"_"+row["event_id"][-8:]; event_map[row["event_id"]]=eid
                event_data=json.loads(row["event_json"])
                event_data["event_id"]=eid
                event_data["participants"]=[id_map[x] for x in event_data.get("participants",[]) if x in id_map]
                for change in event_data.get("state_changes",[]):
                    if isinstance(change,dict) and "character_id" in change:
                        if change["character_id"] in id_map:
                            change["character_id"]=id_map[change["character_id"]]
                        else:
                            change.pop("character_id",None)
                c.execute("INSERT INTO world_events(event_id,world_id,event_json,compressed,created_at) VALUES(?,?,?,?,?)",(eid,new_id,json.dumps(event_data,ensure_ascii=False),row["compressed"],row["created_at"]))
            # Restore directed relationship history and one-sided NPC cognition after event IDs are remapped.
            for row in tables.get("character_relationship_history",[]):
                character_id=id_map.get(row.get("character_id"))
                if row.get("character_id") and not character_id:
                    continue
                related_id=id_map.get(row.get("related_character_id"))
                relationship_id=relationship_map.get(row.get("relationship_id"))
                try:
                    old_event_ids=json.loads(row.get("source_event_ids_json") or "[]")
                except (TypeError, ValueError):
                    old_event_ids=[]
                event_ids=[event_map[x] for x in old_event_ids if x in event_map]
                c.execute(
                    """INSERT INTO character_relationship_history(
                        history_id,world_id,character_id,relationship_id,related_character_id,field_name,
                        old_value_json,new_value_json,source,created_at,source_event_ids_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        "relhist_import_"+import_tag+"_"+row["history_id"][-8:], new_id,
                        character_id, relationship_id, related_id, row["field_name"],
                        row["old_value_json"], row["new_value_json"], row["source"],
                        row["created_at"], json.dumps(event_ids, ensure_ascii=False),
                    ),
                )
            for row in tables.get("character_cognition",[]):
                observer_id=id_map.get(row.get("observer_character_id"))
                target_id=id_map.get(row.get("target_character_id"))
                if not observer_id or not target_id or observer_id==target_id:
                    continue
                try:
                    old_event_ids=json.loads(row.get("source_event_ids_json") or "[]")
                except (TypeError, ValueError):
                    old_event_ids=[]
                event_ids=[event_map[x] for x in old_event_ids if x in event_map]
                c.execute(
                    """INSERT INTO character_cognition(
                        world_id,observer_character_id,target_character_id,awareness,impression,
                        facts_json,beliefs_json,source,confidence,source_event_ids_json,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        new_id,observer_id,target_id,row["awareness"],row["impression"],
                        row["facts_json"],row["beliefs_json"],row["source"],row["confidence"],
                        json.dumps(event_ids, ensure_ascii=False),row["updated_at"],
                    ),
                )

            summary_map={}
            state_row=c.execute("SELECT state_json FROM world_states WHERE world_id=?",(new_id,)).fetchone()
            if state_row:
                state_data=json.loads(state_row["state_json"])
                if isinstance(state_data.get("active_events"),list):
                    state_data["active_events"]=[event_map[x] for x in state_data["active_events"] if isinstance(x,str) and x in event_map]
                if isinstance(state_data.get("scene_participant_ids"),list):
                    state_data["scene_participant_ids"]=[
                        id_map[x] for x in state_data["scene_participant_ids"] if isinstance(x,str) and x in id_map
                    ]
                c.execute("UPDATE world_states SET state_json=? WHERE world_id=?",(json.dumps(state_data,ensure_ascii=False),new_id))
            for row in tables.get("memory_summaries",[]):
                old_ids=json.loads(row["source_event_ids"] or "[]")
                new_ids=[event_map[x] for x in old_ids if x in event_map]
                new_summary_id="sum_import_"+import_tag+"_"+row["summary_id"][-8:]
                summary_map[row["summary_id"]]=new_summary_id
                c.execute("INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,?,?)",
                          (new_summary_id,new_id,row["summary_json"],json.dumps(new_ids),row["version"],row["created_at"]))
            for row in tables.get("memory_entries",[]):
                try:
                    old_message_ids=json.loads(row.get("source_message_ids") or "[]")
                except (TypeError, ValueError):
                    old_message_ids=[]
                try:
                    old_event_ids=json.loads(row.get("source_event_ids") or "[]")
                except (TypeError, ValueError):
                    old_event_ids=[]
                message_ids=[message_map[x] for x in old_message_ids if x in message_map]
                event_ids=[event_map[x] for x in old_event_ids if x in event_map]
                c.execute("""INSERT INTO memory_entries
                    (memory_id,world_id,category,title,content,importance,pinned,tags_json,
                     source_message_ids,source_event_ids,active,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("mem_import_"+import_tag+"_"+row["memory_id"][-8:],new_id,row["category"],row["title"],
                     row["content"],row["importance"],row["pinned"],row["tags_json"],
                     json.dumps(message_ids,ensure_ascii=False),json.dumps(event_ids,ensure_ascii=False),
                     row["active"],row["created_at"],row["updated_at"]))
            for row in tables.get("memory_snapshots",[]):
                snapshot=json.loads(row["snapshot_json"])
                if not isinstance(snapshot, dict):
                    raise ValueError("导入数据无效：记忆撤销快照必须是对象")
                restore_event_ids = snapshot.get("restore_compressed_event_ids", [])
                if not isinstance(restore_event_ids, list) or any(not isinstance(value, str) for value in restore_event_ids):
                    raise ValueError("导入数据无效：撤销快照事件 ID 列表无效")
                snapshot["restore_compressed_event_ids"] = [
                    event_map[value] for value in restore_event_ids if value in event_map
                ]
                delete_summary_id = snapshot.get("delete_summary_id")
                if delete_summary_id is not None and not isinstance(delete_summary_id, str):
                    raise ValueError("导入数据无效：撤销快照摘要 ID 无效")
                if delete_summary_id in summary_map:
                    snapshot["delete_summary_id"] = summary_map[delete_summary_id]
                restore_summaries = snapshot.get("restore_summaries", [])
                if not isinstance(restore_summaries, list):
                    raise ValueError("导入数据无效：撤销快照摘要列表无效")
                for old_summary in restore_summaries:
                    if not isinstance(old_summary, dict) or not {
                        "summary_id", "summary_json", "source_event_ids", "version", "created_at"
                    }.issubset(old_summary):
                        raise ValueError("导入数据无效：撤销快照包含不完整摘要")
                    old_summary_id = old_summary["summary_id"]
                    if not isinstance(old_summary_id, str) or not isinstance(old_summary["summary_json"], str):
                        raise ValueError("导入数据无效：撤销快照摘要字段类型无效")
                    if not isinstance(old_summary["source_event_ids"], str):
                        raise ValueError("导入数据无效：撤销快照来源事件字段无效")
                    try:
                        parsed_old_summary = json.loads(old_summary["summary_json"])
                    except (TypeError, ValueError) as exc:
                        raise ValueError("导入数据无效：撤销快照摘要 JSON 无效") from exc
                    if not isinstance(parsed_old_summary, dict):
                        raise ValueError("导入数据无效：撤销快照摘要必须是对象")
                    old_summary["summary_id"] = summary_map.get(
                        old_summary_id,
                        "sum_import_" + import_tag + "_" + old_summary_id[-8:],
                    )
                    try:
                        old_ids=json.loads(old_summary["source_event_ids"] or "[]")
                    except (TypeError, ValueError):
                        old_ids=[]
                    if not isinstance(old_ids, list):
                        old_ids=[]
                    old_summary["source_event_ids"]=json.dumps(
                        [event_map[value] for value in old_ids if isinstance(value, str) and value in event_map]
                    )
                saved_world_state = snapshot.get("world_state")
                if saved_world_state is not None:
                    if not isinstance(saved_world_state, dict):
                        raise ValueError("导入数据无效：撤销快照世界状态必须是对象")
                    active = saved_world_state.get("active_events", [])
                    saved_world_state["active_events"] = [
                        event_map[value] for value in active
                        if isinstance(active, list) and isinstance(value, str) and value in event_map
                    ] if isinstance(active, list) else []
                    participants = saved_world_state.get("scene_participant_ids", [])
                    saved_world_state["scene_participant_ids"] = [
                        id_map[value] for value in participants
                        if isinstance(participants, list) and isinstance(value, str) and value in id_map
                    ] if isinstance(participants, list) else []
                c.execute("INSERT INTO memory_snapshots(snapshot_id,world_id,snapshot_json,source,created_at) VALUES(?,?,?,?,?)",
                          ("snap_import_"+import_tag+"_"+row["snapshot_id"][-8:],new_id,json.dumps(snapshot,ensure_ascii=False),row["source"],row["created_at"]))
            for row in payload.get("character_events",[]):
                if row["character_id"] in id_map and row["event_id"] in event_map:
                    c.execute("INSERT OR IGNORE INTO character_events(world_id,character_id,event_id) VALUES(?,?,?)",(new_id,id_map[row["character_id"]],event_map[row["event_id"]]))
            for row in tables.get("world_plugin_instances",[]):
                if row["plugin_id"] in plugin_id_map and row["character_id"] in id_map:
                    c.execute("INSERT INTO world_plugin_instances(world_id,plugin_id,character_id,active_profile,state_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                              (new_id,plugin_id_map[row["plugin_id"]],id_map[row["character_id"]],row["active_profile"],row["state_json"],row["created_at"],row["updated_at"]))
        return new_id
