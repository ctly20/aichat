import json, uuid
from core.database import now_iso

class CharacterManager:
    def __init__(self, db): self.db=db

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
        return [{**dict(r),"canonical_name":json.loads(r["core_json"]).get("name",r["canonical_name"]),"core":json.loads(r["core_json"]),"dynamic":json.loads(r["dynamic_json"])} for r in rows]
    def update_core(self, world_id, character_id, core, source="manual"):
        with self.db.connect() as c:
            valid=c.execute("SELECT 1 FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            if not valid: raise ValueError("当前世界不存在该角色")
            core=dict(core)
            current=c.execute("SELECT core_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            old_core=json.loads(current["core_json"]) if current else {}
            old_priority=old_core.get("source_priority","auto")
            if source=="manual": core["source_priority"]="manual"
            elif source=="plugin" and old_priority!="manual": core["source_priority"]="plugin"
            else: core["source_priority"]=old_priority
            c.execute("UPDATE world_characters SET core_json=? WHERE world_id=? AND character_id=?",(json.dumps(core,ensure_ascii=False),world_id,character_id))
    def sync_to_global_library(self, world_id, character_id):
        with self.db.connect() as c:
            row=c.execute("SELECT core_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            if not row: raise ValueError("当前世界不存在该角色")
            core=json.loads(row["core_json"])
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
            previous = json.loads(current_row["dynamic_json"] or "{}")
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
                    state=json.loads(instance["state_json"]); state["active_profile"]=stage
                    c.execute("UPDATE world_plugin_instances SET active_profile=?,state_json=?,updated_at=? WHERE world_id=? AND plugin_id=? AND character_id=?",
                              (stage,json.dumps(state,ensure_ascii=False),now_iso(),world_id,instance["plugin_id"],character_id))
    def apply_analysis_update(self, world_id, character_id, proposed=None, patch=None, source_event_ids=None):
        """Apply analyzer-derived dynamic state without overriding manually locked fields."""
        proposed = proposed if isinstance(proposed, dict) else {}
        patch = patch if isinstance(patch, dict) else {}
        list_fields = {"goals", "knowledge", "injuries", "inventory"}
        string_fields = {
            "opinion_of_player", "relationship_progress", "current_state",
            "current_location", "current_intention", "schedule",
            "current_personality_stage",
        }
        changed = False
        with self.db.connect() as c:
            row = c.execute(
                "SELECT dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",
                (world_id, character_id),
            ).fetchone()
            if not row:
                raise ValueError("当前世界不存在该角色")
            dynamic = json.loads(row["dynamic_json"] or "{}")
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
                if key in list_fields and isinstance(value, list):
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
                        state = json.loads(instance["state_json"] or "{}")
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
            keep_core=json.loads(keep["core_json"]); remove_core=json.loads(remove["core_json"])
            for key,value in remove_core.items():
                if keep_core.get(key) in (None,"","未知",[]): keep_core[key]=value
            priority={"auto":1,"plugin":2,"manual":3}
            if priority.get(remove_core.get("source_priority","auto"),1)>priority.get(keep_core.get("source_priority","auto"),1):
                keep_core["source_priority"]=remove_core.get("source_priority","auto")
            keep_dynamic=json.loads(keep["dynamic_json"]); remove_dynamic=json.loads(remove["dynamic_json"])
            keep_locks=set(keep_dynamic.get("_manual_fields",[])); remove_locks=set(remove_dynamic.get("_manual_fields",[]))
            for key,value in remove_dynamic.items():
                if key not in ("_manual_fields","manual_experiences","recent_experiences","inventory","injuries") and key in remove_locks and key not in keep_locks:
                    keep_dynamic[key]=value
                elif key not in ("_manual_fields","manual_experiences","recent_experiences","inventory","injuries") and keep_dynamic.get(key) in (None,"","未知"):
                    keep_dynamic[key]=value
            for key in ("manual_experiences","recent_experiences","inventory","injuries"):
                left=keep_dynamic.get(key,[]) or []; right=remove_dynamic.get(key,[]) or []
                if not isinstance(left,list): left=[left]
                if not isinstance(right,list): right=[right]
                keep_dynamic[key]=list(dict.fromkeys(left+right))
            keep_dynamic["_manual_fields"]=sorted(keep_locks|remove_locks)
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
                        DO UPDATE SET description=excluded.description,strength=excluded.strength,status=excluded.status,updated_at=excluded.updated_at""",
                        ("rel_"+uuid.uuid4().hex[:12],world_id,left,right,rel["relation_type"],rel["description"],rel["strength"],rel["status"],rel["source"],now_iso()))
            # Preserve historical attribution when a duplicate character is merged.\n            c.execute("UPDATE character_relationship_history SET character_id=? WHERE world_id=? AND character_id=?",(keep_id,world_id,remove_id))\n            c.execute("UPDATE character_relationship_history SET related_character_id=? WHERE world_id=? AND related_character_id=?",(keep_id,world_id,remove_id))\n            c.execute("DELETE FROM world_characters WHERE world_id=? AND character_id=?",(world_id,remove_id))

    def set_relationship(self, world_id, from_character_id, to_character_id, relation_type,
                         description="", strength=0, status="active", source="manual", source_event_ids=None):
        relation_type=str(relation_type or "").strip()
        if not relation_type: raise ValueError("关系类型不能为空")
        if from_character_id==to_character_id: raise ValueError("角色不能与自己建立关系")
        try: strength=max(-100,min(100,int(strength)))
        except (TypeError,ValueError): raise ValueError("关系强度必须为 -100 到 100 的整数")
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
            row["old_value"] = json.loads(row.pop("old_value_json"))
            row["new_value"] = json.loads(row.pop("new_value_json"))
            row["source_event_ids"] = json.loads(row.pop("source_event_ids_json") or "[]")
        return rows

    def update_npc_profile(self, world_id, character_id, fields, source="manual"):
        allowed={"goals","motivations","secrets","knowledge","behavior_rules","current_intention",
                 "autonomy_enabled","schedule","faction","trust_level","current_location","current_state"}
        with self.db.connect() as c:
            row=c.execute("SELECT core_json,dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",
                          (world_id,character_id)).fetchone()
            if not row: raise ValueError("当前世界不存在该角色")
            core=json.loads(row["core_json"]); dynamic=json.loads(row["dynamic_json"])
            for key,value in fields.items():
                if key not in allowed: continue
                target=core if key in {"motivations","secrets","behavior_rules","faction"} else dynamic
                target[key]=value
            if source=="manual":
                dynamic["_npc_manual_fields"]=sorted(set(dynamic.get("_npc_manual_fields",[])) |
                    {k for k in fields if k in allowed and k not in {"motivations","secrets","behavior_rules","faction"}})
            c.execute("UPDATE world_characters SET core_json=?,dynamic_json=? WHERE world_id=? AND character_id=?",
                      (json.dumps(core,ensure_ascii=False),json.dumps(dynamic,ensure_ascii=False),world_id,character_id))
