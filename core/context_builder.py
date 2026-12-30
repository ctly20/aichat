"""Build a relevance-ranked, world-scoped context packet for the narrator."""

import json
import re

from core.context_estimator import usage_report
from ai.prompt_manager import SYSTEM_PROMPT
from core.world_manager import WorldStateManager
from characters.character_manager import CharacterManager
from characters.npc_director import NPCDirector


def _query_terms(value):
    text = str(value or "").casefold()
    words = set(re.findall(r"[a-z0-9_]+", text))
    cjk = re.findall(r"[\u3400-\u9fff]", text)
    words.update(cjk)
    words.update("".join(cjk[i:i + 2]) for i in range(max(0, len(cjk) - 1)))
    return words


def _relevance(query, value):
    terms = _query_terms(query)
    if not terms:
        return 0.0
    body = str(value or "").casefold()
    body_terms = _query_terms(body)
    overlap = len(terms & body_terms) / max(1, len(terms))
    phrase = 1.0 if str(query or "").strip().casefold() in body else 0.0
    return overlap + phrase * 2.0


def _compact_character(item):
    core = item.get("core", {})
    dynamic = item.get("dynamic", {})
    return {
        "name": item.get("canonical_name", ""),
        "active": bool(item.get("active", False)),
        "core": {
            key: core.get(key)
            for key in (
                "description", "identity", "personality", "motivations",
                "behavior_rules", "relationships", "talents", "source_priority"
            )
            if core.get(key) not in (None, "", [], {})
        },
        "dynamic": {
            key: dynamic.get(key)
            for key in (
                "affection", "opinion_of_player", "relationship_progress",
                "current_location", "current_state", "injuries", "inventory",
                "current_intention", "goals", "knowledge", "autonomy_enabled"
            )
            if dynamic.get(key) not in (None, "", [], {})
        },
    }


def _ranked_rows(rows, query, text_builder, limit, max_chars):
    ranked = []
    for row in rows:
        text = text_builder(row)
        ranked.append((_relevance(query, text), row, text))
    ranked.sort(key=lambda item: (-item[0],))
    selected, used = [], 0
    for _, row, text in ranked:
        if len(selected) >= limit or used + len(text) > max_chars:
            continue
        selected.append(row)
        used += len(text)
    return selected


class ContextBuilder:
    """Keeps critical world facts, then spends remaining context on relevant details."""

    def __init__(self, db):
        self.db = db

    def build(
        self,
        world_id: str,
        context_window: int,
        output_reserve: int = 2048,
        recent_limit: int = 24,
        model_prompt: str = "",
        memory_query: str = "",
        model_id: str = "",
        token_counter=None,
    ):
        messages = self.db.get_messages(world_id, limit=recent_limit)
        with self.db.connect() as c:
            world_row = c.execute(
                "SELECT name FROM worlds WHERE world_id=?", (world_id,)
            ).fetchone()
        if not world_row:
            raise ValueError("上下文构建失败：世界不存在")

        recent = [
            {"role": "user" if m["role"] == "user" else "assistant", "content": m["content"]}
            for m in messages
        ]
        state = WorldStateManager(self.db).get_state(world_id)

        with self.db.connect() as c:
            lore_rows = c.execute(
                """SELECT title,content,rule_type FROM world_lore
                WHERE world_id=? AND learning_status='learned'
                ORDER BY priority DESC,created_at""",
                (world_id,),
            ).fetchall()
            summary_rows = c.execute(
                """SELECT summary_json FROM memory_summaries
                WHERE world_id=? ORDER BY created_at DESC LIMIT 80""",
                (world_id,),
            ).fetchall()
            event_rows = c.execute(
                """SELECT event_json FROM world_events
                WHERE world_id=? AND compressed=0 ORDER BY created_at DESC LIMIT 80""",
                (world_id,),
            ).fetchall()
            plugin_rows = c.execute(
                """SELECT p.name,p.definition_json,wpi.active_profile,wpi.character_id,
                    wc.dynamic_json,wc.core_json
                FROM world_plugin_instances wpi
                JOIN plugins p ON p.plugin_id=wpi.plugin_id
                JOIN world_characters wc
                    ON wc.world_id=wpi.world_id AND wc.character_id=wpi.character_id
                WHERE wpi.world_id=? AND p.enabled=1""",
                (world_id,),
            ).fetchall()

        # Hard rules are never relevance-pruned. Soft lore is selected by current query.
        lore = {"hard": [], "soft": []}
        for row in lore_rows:
            lore[row["rule_type"]].append({"title": row["title"], "content": row["content"]})
        soft_lore = _ranked_rows(
            lore["soft"], memory_query,
            lambda item: item["title"] + " " + item["content"],
            limit=10, max_chars=7000,
        )

        roster = CharacterManager(self.db).list_world(world_id)
        ranked_characters = sorted(
            roster,
            key=lambda item: (
                not bool(item.get("active", False)),
                -_relevance(
                    memory_query,
                    " ".join([
                        item.get("canonical_name", ""),
                        json.dumps(item.get("core", {}), ensure_ascii=False),
                        json.dumps(item.get("dynamic", {}), ensure_ascii=False),
                    ]),
                ),
                item.get("canonical_name", ""),
            ),
        )
        # Keep all characters in small worlds; in large worlds retain active and relevant NPCs.
        if len(ranked_characters) > 12:
            selected = ranked_characters[:12]
        else:
            selected = ranked_characters
        characters = [_compact_character(item) for item in selected]
        selected_names = {item.get("canonical_name", "") for item in selected}
        selected_ids = {item.get("character_id") for item in selected}

        summaries = []
        for row in summary_rows:
            try:
                summaries.append(json.loads(row["summary_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        summaries = _ranked_rows(
            summaries, memory_query,
            lambda item: json.dumps(item, ensure_ascii=False),
            limit=10, max_chars=9000,
        )

        recent_events = []
        for row in event_rows:
            try:
                recent_events.append(json.loads(row["event_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        # Always retain the newest three uncompressed events, then add relevant history.
        protected_events = recent_events[:3]
        older_events = _ranked_rows(
            recent_events[3:], memory_query,
            lambda item: json.dumps(item, ensure_ascii=False),
            limit=9, max_chars=7000,
        )
        recent_events = protected_events + older_events

        from memory.long_term_memory import LongTermMemory
        recalled_memories = LongTermMemory(self.db).retrieve(
            world_id, memory_query, limit=10,
            max_chars=min(5000, max(400, int(context_window * 0.28))),
        )

        npc_context = NPCDirector(self.db).build_context(world_id)
        npc_context["npc_profiles"] = [
            item for item in npc_context.get("npc_profiles", [])
            if item.get("name") in selected_names
        ]
        npc_context["character_relationships"] = [
            item for item in npc_context.get("character_relationships", [])
            if item.get("from") in selected_names and item.get("to") in selected_names
        ]

        from core.world_simulation import WorldSimulation
        simulation_context = WorldSimulation(self.db).context(world_id)
        simulation_context["npc_schedules"] = [
            item for item in simulation_context.get("npc_schedules", [])
            if item.get("name") in selected_names
        ]

        plugin_personality = []
        for row in plugin_rows:
            if row["character_id"] not in selected_ids:
                continue
            try:
                definition = json.loads(row["definition_json"])
                dynamic = json.loads(row["dynamic_json"])
                core = json.loads(row["core_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            stage = dynamic.get("current_personality_stage") or row["active_profile"]
            plugin_personality.append({
                "character_id": row["character_id"],
                "character_name": row["name"],
                "active_profile": stage,
                "profile_definition": definition.get("profile_definitions", {}).get(stage, {}),
                "core_source_priority": core.get("source_priority", "auto"),
                "card_definition": definition,
            })

        sections = {
            "system_prompt": SYSTEM_PROMPT + (
                ("\n\n【模型补充指令】\n" + model_prompt) if model_prompt else ""
            ),
            "world_identity": f"WORLD_ID={world_id}; WORLD_NAME={world_row['name']}",
            "hard_rules": json.dumps(lore["hard"], ensure_ascii=False),
            "soft_lore": json.dumps(soft_lore, ensure_ascii=False),
            "world_state": json.dumps(state, ensure_ascii=False),
            "character_state": json.dumps(characters, ensure_ascii=False),
            "npc_agency": json.dumps(npc_context, ensure_ascii=False),
            "world_simulation": json.dumps(simulation_context, ensure_ascii=False),
            "plugin_personality": json.dumps(plugin_personality, ensure_ascii=False),
            "long_term_memory": json.dumps(summaries, ensure_ascii=False),
            "recalled_memories": json.dumps(recalled_memories, ensure_ascii=False),
            "recent_events": json.dumps(recent_events, ensure_ascii=False),
            "recent_dialogue": json.dumps(recent, ensure_ascii=False),
        }
        report = usage_report(
            sections, context_window, output_reserve,
            model_id=model_id, token_counter=token_counter,
        )
        report["selection"] = {
            "characters_included": len(characters),
            "characters_total": len(roster),
            "soft_lore_included": len(soft_lore),
            "summaries_included": len(summaries),
            "events_included": len(recent_events),
            "memory_items_included": len(recalled_memories),
        }
        return {
            "world_id": world_id,
            "sections": sections,
            "recent_messages": recent,
            "usage": report,
        }
