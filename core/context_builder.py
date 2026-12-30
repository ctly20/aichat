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


def _resolve_scene_scope(roster, state, event_rows):
    """Resolve the current scene roster without promoting off-screen NPCs into it."""
    by_id = {item["character_id"]: item for item in roster}
    unknown_locations = {"", "未知", "unknown", "none", "null"}

    def clean_location(value):
        return str(value or "").strip().casefold()

    location = str(state.get("current_location") or "").strip()
    if clean_location(location) in unknown_locations:
        location = str(state.get("scene_location") or "未知").strip()
    location_key = clean_location(location)
    stored_location = clean_location(state.get("scene_location"))
    stored_ids = state.get("scene_participant_ids", [])
    if not isinstance(stored_ids, list):
        stored_ids = []
    # A saved participant list is valid only for the location where it was recorded.
    if stored_location and location_key not in unknown_locations and stored_location != location_key:
        stored_ids = []

    scene_ids = {cid for cid in stored_ids if isinstance(cid, str) and cid in by_id}
    if location_key not in unknown_locations:
        for item in roster:
            candidate = clean_location(item.get("dynamic", {}).get("current_location"))
            if candidate == location_key:
                scene_ids.add(item["character_id"])

    # If location metadata is incomplete, use only the latest explicitly recorded event
    # participants. Never fall back to the entire world roster.
    if not scene_ids:
        for row in event_rows:
            try:
                event = json.loads(row["event_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(event, dict):
                continue
            participants = event.get("participants", [])
            if not isinstance(participants, list):
                continue
            valid_ids = {cid for cid in participants if isinstance(cid, str) and cid in by_id}
            if not valid_ids:
                continue
            event_location = str(event.get("location") or "未知").strip()
            event_location_key = clean_location(event_location)
            if location_key not in unknown_locations:
                if event_location_key not in unknown_locations and event_location_key != location_key:
                    continue
            else:
                if event_location_key not in unknown_locations:
                    location = event_location
                    location_key = event_location_key
            scene_ids = valid_ids
            break

    # Do not retain participants whose known location conflicts with the current scene.
    if location_key not in unknown_locations:
        scene_ids = {
            cid for cid in scene_ids
            if clean_location(by_id[cid].get("dynamic", {}).get("current_location")) in unknown_locations
            or clean_location(by_id[cid].get("dynamic", {}).get("current_location")) == location_key
        }
    return location, scene_ids


def _mentioned_character_references(roster, query, scene_ids, limit=6):
    """Expose tiny identity hints only for off-scene characters explicitly mentioned this turn."""
    text = str(query or "").casefold()
    if not text:
        return []
    matches = []
    for item in roster:
        if item["character_id"] in scene_ids:
            continue
        core = item.get("core", {})
        candidates = [item.get("canonical_name", "")]
        aliases = core.get("aliases", [])
        if isinstance(aliases, str):
            candidates.append(aliases)
        elif isinstance(aliases, (list, tuple)):
            candidates.extend(aliases)
        identity = core.get("identity", "")
        if isinstance(identity, str):
            candidates.append(identity)
        title = core.get("title", "")
        if isinstance(title, str):
            candidates.append(title)
        found = []
        for candidate in candidates:
            value = str(candidate or "").strip()
            if len(value) < 2:
                continue
            position = text.find(value.casefold())
            if position >= 0:
                found.append(position)
        if not found:
            continue
        description = str(core.get("description", "") or "").strip()
        personality = core.get("personality", [])
        if isinstance(personality, str):
            personality = [personality]
        elif not isinstance(personality, (list, tuple)):
            personality = []
        matches.append((
            min(found),
            {
                "name": item.get("canonical_name", ""),
                "identity": str(identity or "未知")[:60],
                "description": description[:100],
                "personality_hint": [str(value)[:40] for value in personality[:1]],
                "presence": "仅供身份识别；默认不在当前场景",
            },
        ))
    matches.sort(key=lambda value: value[0])
    return [item for _, item in matches[:max(0, int(limit))]]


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
            rule_type = row["rule_type"] if row["rule_type"] in lore else "soft"
            lore[rule_type].append({"title": row["title"], "content": row["content"]})
        soft_lore = _ranked_rows(
            lore["soft"], memory_query,
            lambda item: item["title"] + " " + item["content"],
            limit=10, max_chars=7000,
        )

        roster = CharacterManager(self.db).list_world(world_id)
        scene_location, scene_ids = _resolve_scene_scope(roster, state, event_rows)
        off_scene_references = _mentioned_character_references(
            roster, memory_query, scene_ids, limit=6
        )
        scene_roster = [item for item in roster if item["character_id"] in scene_ids]
        ranked_characters = sorted(
            scene_roster,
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
        # Only people physically recorded in this scene enter the narrator's character context.
        selected = ranked_characters[:12]
        characters = [_compact_character(item) for item in selected]
        selected_names = {item.get("canonical_name", "") for item in selected}
        selected_ids = {item.get("character_id") for item in selected}

        summaries = []
        for row in summary_rows:
            try:
                summary = json.loads(row["summary_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(summary, dict):
                summaries.append(summary)
        summaries = _ranked_rows(
            summaries, memory_query,
            lambda item: json.dumps(item, ensure_ascii=False),
            limit=10, max_chars=9000,
        )

        recent_events = []
        for row in event_rows:
            try:
                event = json.loads(row["event_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(event, dict):
                recent_events.append(event)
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

        npc_context = NPCDirector(self.db).build_context(world_id, character_ids=selected_ids)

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
            if not all(isinstance(value, dict) for value in (definition, dynamic, core)):
                continue
            stage = dynamic.get("current_personality_stage") or row["active_profile"]
            if not isinstance(stage, str) or not stage.strip():
                stage = "默认"
            profile_definitions = definition.get("profile_definitions", {})
            if not isinstance(profile_definitions, dict):
                profile_definitions = {}
            profile_definition = profile_definitions.get(stage, {})
            if not isinstance(profile_definition, (str, dict, list)):
                profile_definition = {}
            plugin_personality.append({
                "character_id": row["character_id"],
                "character_name": row["name"],
                "active_profile": stage,
                "profile_definition": profile_definition,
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
            "scene_presence": json.dumps({
                "location": scene_location,
                "scene": state.get("current_scene", "未知"),
                "participants": [item.get("canonical_name", "") for item in selected],
                "participant_ids": [item.get("character_id") for item in selected],
                "rule": "只有名单内人物能在当前场景发言、行动或呈现即时心理；玩家本轮明确指定在场的人物可临时加入。",
            }, ensure_ascii=False),
            "off_scene_character_references": json.dumps(off_scene_references, ensure_ascii=False),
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
            "off_scene_characters_excluded": max(0, len(roster) - len(scene_roster)),
            "scene_participants": len(scene_roster),
            "off_scene_references": len(off_scene_references),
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
