import json, uuid
from core.database import now_iso

class PluginManager:
    def __init__(self, db): self.db=db
    def create_character_card(self, name, definition):
        if not name or not str(name).strip(): raise ValueError("人物卡名称不能为空")
        if not isinstance(definition,dict): raise ValueError("人物卡内容必须是 JSON 对象")
        profiles=definition.get("personality_profiles",[])
        if not isinstance(profiles,list): raise ValueError("personality_profiles 必须是数组")
        if not isinstance(definition.get("profile_definitions",{}),dict): raise ValueError("profile_definitions 必须是 JSON 对象")
        pid="plug_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT INTO plugins(plugin_id,name,plugin_type,definition_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (pid,name,"character_card",json.dumps(definition,ensure_ascii=False),now,now))
        return pid
    def list(self):
        with self.db.connect() as c: rows=c.execute("SELECT * FROM plugins ORDER BY name").fetchall()
        return [{**dict(r),"definition":json.loads(r["definition_json"])} for r in rows]
    def update_character_card(self, plugin_id, name, definition):
        if not name or not str(name).strip(): raise ValueError("人物卡名称不能为空")
        if not isinstance(definition,dict) or not isinstance(definition.get("personality_profiles",[]),list) or not isinstance(definition.get("profile_definitions",{}),dict):
            raise ValueError("人物卡结构无效")
        with self.db.connect() as c:
            cur=c.execute("UPDATE plugins SET name=?,definition_json=?,updated_at=? WHERE plugin_id=? AND plugin_type='character_card'",
                          (name,json.dumps(definition,ensure_ascii=False),now_iso(),plugin_id))
            if cur.rowcount!=1: raise ValueError("人物卡不存在")
    def delete(self, plugin_id):
        with self.db.connect() as c: c.execute("DELETE FROM plugins WHERE plugin_id=?",(plugin_id,))
    def add_profile(self, plugin_id, character_name, profile):
        rid="profile_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT INTO plugin_profiles(profile_id,plugin_id,character_name,profile_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (rid,plugin_id,character_name,json.dumps(profile,ensure_ascii=False),now,now))
        return rid

    def install_to_world(self, world_id, plugin_id):
        from characters.character_manager import CharacterManager
        from core.database import now_iso
        with self.db.connect() as c:
            row=c.execute("SELECT name,definition_json FROM plugins WHERE plugin_id=? AND enabled=1",(plugin_id,)).fetchone()
            if not row: raise ValueError("人物卡不存在或已禁用")
            definition=json.loads(row["definition_json"])
        name=definition.get("character_name") or row["name"]
        manager=CharacterManager(self.db)
        existing=next((x for x in manager.list_world(world_id,include_ignored=True) if x["canonical_name"].casefold()==name.casefold()),None)
        if existing:
            cid=existing["character_id"]
            core=existing["core"]
            if core.get("source_priority")!="manual":
                for src,dst in (("identity","identity"),("description","other_settings"),("detailed_description","detailed_description")):
                    if core.get(dst) in (None,"","未知") and definition.get(src): core[dst]=definition[src]
                manager.update_core(world_id,cid,core,source="plugin")
        else:
            core={"name":name,"age":"未知","talents":[],"personality":[],"identity":definition.get("identity","未知"),"relationships":"未知","other_settings":definition.get("detailed_description",definition.get("description","")),"source_priority":"plugin"}
            cid=manager.create(world_id,name,core,{"affection":0,"opinion_of_player":"尚未形成明确看法","relationship_progress":"初始","current_personality_stage":"中好感","current_state":"正常"})
        manager.set_active(world_id,cid,False)
        profiles=definition.get("personality_profiles",[])
        active="中好感" if "中好感" in profiles else (profiles[0] if profiles else "默认")
        current=next((x for x in manager.list_world(world_id,include_ignored=True) if x["character_id"]==cid),None)
        if current:
            dynamic=current["dynamic"]
            if "current_personality_stage" not in dynamic.get("_manual_fields",[]):
                dynamic["current_personality_stage"]=active
                manager.update_dynamic(world_id,cid,dynamic,touch_seen=False)
        now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT OR REPLACE INTO world_plugin_instances(world_id,plugin_id,character_id,active_profile,state_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                      (world_id,plugin_id,cid,active,json.dumps({"active_profile":active,"affection":0,"opinion_of_player":"尚未形成明确看法"},ensure_ascii=False),now,now))
        return cid

    def set_world_profile(self, world_id, plugin_id, character_id, profile_name):
        with self.db.connect() as c:
            row=c.execute("SELECT definition_json FROM plugins WHERE plugin_id=?",(plugin_id,)).fetchone()
            if not row: raise ValueError("人物卡不存在")
            definition=json.loads(row["definition_json"])
            if profile_name not in definition.get("personality_profiles",[]): raise ValueError("人物卡没有该人设档位")
            instance=c.execute("SELECT state_json FROM world_plugin_instances WHERE world_id=? AND plugin_id=? AND character_id=?",(world_id,plugin_id,character_id)).fetchone()
            if not instance: raise ValueError("当前世界尚未应用该人物卡")
            state=json.loads(instance["state_json"]); state["active_profile"]=profile_name
            c.execute("UPDATE world_plugin_instances SET active_profile=?,state_json=?,updated_at=? WHERE world_id=? AND plugin_id=? AND character_id=?",
                      (profile_name,json.dumps(state,ensure_ascii=False),now_iso(),world_id,plugin_id,character_id))
            dynamic_row=c.execute("SELECT dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",(world_id,character_id)).fetchone()
            if dynamic_row:
                dynamic=json.loads(dynamic_row["dynamic_json"]); dynamic["current_personality_stage"]=profile_name
                c.execute("UPDATE world_characters SET dynamic_json=? WHERE world_id=? AND character_id=?",(json.dumps(dynamic,ensure_ascii=False),world_id,character_id))
