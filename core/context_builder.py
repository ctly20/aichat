"""统一构建当前世界上下文。所有读取入口都必须带 world_id。"""
import json
from core.context_estimator import usage_report
from ai.prompt_manager import SYSTEM_PROMPT
from core.world_manager import WorldStateManager
from characters.character_manager import CharacterManager
from characters.npc_director import NPCDirector

class ContextBuilder:
    def __init__(self, db): self.db=db

    def build(self, world_id: str, context_window: int, output_reserve: int = 2048, recent_limit: int = 24, model_prompt: str = "", memory_query: str = ""):
        # 近期原文：默认 12 轮（24 条消息），始终只查询当前世界。
        messages=self.db.get_messages(world_id,limit=recent_limit)
        with self.db.connect() as c:
            world_row=c.execute("SELECT name FROM worlds WHERE world_id=?",(world_id,)).fetchone()
        if not world_row: raise ValueError("上下文构建失败：世界不存在")
        recent=[{"role":"user" if m["role"]=="user" else "assistant","content":m["content"]} for m in messages]
        state=WorldStateManager(self.db).get_state(world_id)
        with self.db.connect() as c:
            lore_rows=c.execute("SELECT title,content,rule_type FROM world_lore WHERE world_id=? AND learning_status='learned' ORDER BY priority DESC,created_at",(world_id,)).fetchall()
            summary_rows=c.execute("SELECT summary_json FROM memory_summaries WHERE world_id=? ORDER BY created_at DESC LIMIT 30",(world_id,)).fetchall()
            event_rows=c.execute("SELECT event_json FROM world_events WHERE world_id=? AND compressed=0 ORDER BY created_at DESC LIMIT 20",(world_id,)).fetchall()
            plugin_rows=c.execute("""SELECT p.name,p.definition_json,wpi.active_profile,wpi.character_id,wc.dynamic_json,wc.core_json
                FROM world_plugin_instances wpi JOIN plugins p ON p.plugin_id=wpi.plugin_id
                JOIN world_characters wc ON wc.world_id=wpi.world_id AND wc.character_id=wpi.character_id
                WHERE wpi.world_id=? AND p.enabled=1""",(world_id,)).fetchall()
        lore={"hard":[],"soft":[]}
        for row in lore_rows: lore[row["rule_type"]].append({"title":row["title"],"content":row["content"]})
        characters=[]
        for char in CharacterManager(self.db).list_world(world_id):
            characters.append({"name":char["canonical_name"],"core":char["core"],"dynamic":char["dynamic"]})
        summaries=[json.loads(r["summary_json"]) for r in reversed(summary_rows)]
        from memory.long_term_memory import LongTermMemory
        recalled_memories = LongTermMemory(self.db).retrieve(
            world_id, memory_query, limit=12, max_chars=min(6000, max(400, int(context_window * 0.35)))
        )
        recent_events=[json.loads(r["event_json"]) for r in reversed(event_rows)]
        npc_context=NPCDirector(self.db).build_context(world_id)
        from core.world_simulation import WorldSimulation
        simulation_context = WorldSimulation(self.db).context(world_id)
        plugin_personality=[]
        for row in plugin_rows:
            definition=json.loads(row["definition_json"]); dynamic=json.loads(row["dynamic_json"])
            stage=dynamic.get("current_personality_stage") or row["active_profile"]
            plugin_personality.append({"character_id":row["character_id"],"character_name":row["name"],
                "active_profile":stage,"profile_definition":definition.get("profile_definitions",{}).get(stage,{}),
                "core_source_priority":json.loads(row["core_json"]).get("source_priority","auto"),
                "card_definition":definition})
        sections={
            "system_prompt":SYSTEM_PROMPT+(("\n\n【模型补充指令】\n"+model_prompt) if model_prompt else ""),
            "world_identity":f"WORLD_ID={world_id}; WORLD_NAME={world_row['name']}",
            "hard_rules":json.dumps(lore["hard"],ensure_ascii=False),
            "soft_lore":json.dumps(lore["soft"],ensure_ascii=False),
            "world_state":json.dumps(state,ensure_ascii=False),
            "character_state":json.dumps(characters,ensure_ascii=False),
            "npc_agency":json.dumps(npc_context,ensure_ascii=False),
            "world_simulation":json.dumps(simulation_context,ensure_ascii=False),
            "plugin_personality":json.dumps(plugin_personality,ensure_ascii=False),
            "long_term_memory":json.dumps(summaries,ensure_ascii=False),
            "recalled_memories":json.dumps(recalled_memories,ensure_ascii=False),
            "recent_events":json.dumps(recent_events,ensure_ascii=False),
            "recent_dialogue":json.dumps(recent,ensure_ascii=False),
        }
        report=usage_report(sections,context_window,output_reserve)
        return {"world_id":world_id,"sections":sections,"recent_messages":recent,"usage":report}
