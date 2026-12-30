import json, uuid
from core.database import now_iso

class PluginManager:
    TEXT_FIELDS = ("character_name", "identity", "description", "detailed_description", "call_name", "player_title", "title")

    def __init__(self, db): self.db=db

    @classmethod
    def _normalize_definition(cls, name, definition):
        if not isinstance(definition, dict):
            raise ValueError("人物卡内容必须是 JSON 对象")
        clean = dict(definition)
        for field in cls.TEXT_FIELDS:
            value = clean.get(field)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"人物卡字段 {field} 必须是文本")
            if isinstance(value, str):
                clean[field] = value.strip()[:4000]
        clean["character_name"] = clean.get("character_name") or name
        profiles = clean.get("personality_profiles", [])
        if not isinstance(profiles, list) or any(not isinstance(value, str) for value in profiles):
            raise ValueError("personality_profiles 必须是字符串数组")
        clean["personality_profiles"] = list(dict.fromkeys(
            value.strip()[:100] for value in profiles if value.strip()
        ))[:30]
        definitions = clean.get("profile_definitions", {})
        if not isinstance(definitions, dict):
            raise ValueError("profile_definitions 必须是 JSON 对象")
        normalized_definitions = {}
        for key, value in definitions.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError("人设档位详细设定必须是字符串键值")
            if key.strip():
                normalized_definitions[key.strip()[:100]] = value.strip()[:4000]
        clean["profile_definitions"] = normalized_definitions
        return clean

    def create_character_card(self, name, definition):
        name = str(name or "").strip()
        if not name:
            raise ValueError("人物卡名称不能为空")
        definition = self._normalize_definition(name, definition)
        pid="plug_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c:
            c.execute("INSERT INTO plugins(plugin_id,name,plugin_type,definition_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (pid,name,"character_card",json.dumps(definition,ensure_ascii=False),now,now))
        return pid

    def list(self):
        with self.db.connect() as c: rows=c.execute("SELECT * FROM plugins ORDER BY name").fetchall()
        result = []
        for row in rows:
            try:
                definition = json.loads(row["definition_json"])
            except (TypeError, ValueError):
                definition = {}
            try:
                definition = self._normalize_definition(row["name"], definition)
            except ValueError:
                definition = {}
            result.append({**dict(row), "definition": definition})
        return result

    def update_character_card(self, plugin_id, name, definition):
        name = str(name or "").strip()
        if not name:
            raise ValueError("人物卡名称不能为空")
        definition = self._normalize_definition(name, definition)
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
            try:
                definition = self._normalize_definition(row["name"], json.loads(row["definition_json"]))
            except (TypeError, ValueError) as exc:
                raise ValueError("人物卡数据损坏或格式无效，无法应用。") from exc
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
            try:
                definition = self._normalize_definition("", json.loads(row["definition_json"]))
            except (TypeError, ValueError) as exc:
                raise ValueError("人物卡数据损坏或格式无效。") from exc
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
