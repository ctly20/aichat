import json, uuid
from core.database import now_iso

class CharacterManager:
    def __init__(self, db): self.db=db
    def create(self, world_id, name, core=None, dynamic=None, confidence=1.0):
        if not name.strip(): raise ValueError("角色姓名不能为空")
        cid="char_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT INTO characters(character_id,canonical_name,core_json,created_at,updated_at) VALUES(?,?,?,?,?)",(cid,name.strip(),json.dumps(core or {"name":name.strip()},ensure_ascii=False),now,now))
            c.execute("INSERT INTO world_characters(world_id,character_id,core_json,dynamic_json,confidence,last_seen) VALUES(?,?,?,?,?,?)",(world_id,cid,json.dumps(core or {"name":name.strip()},ensure_ascii=False),json.dumps(dynamic or {},ensure_ascii=False),float(confidence),now))
        return cid
    def list_world(self, world_id, include_ignored=False):
        sql="SELECT c.character_id,c.canonical_name,wc.core_json,wc.dynamic_json,wc.confidence,wc.last_seen,wc.ignored FROM world_characters wc JOIN characters c ON c.character_id=wc.character_id WHERE wc.world_id=?"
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
            c.execute("DELETE FROM world_characters WHERE world_id=? AND character_id=?",(world_id,remove_id))
