"""NPC autonomy context and safe state-update helpers."""
import json
from characters.character_manager import CharacterManager


class NPCDirector:
    """Builds grounded NPC motivations/relationships for the narrator; never invents actions."""

    def __init__(self, db):
        self.db = db
        self.characters = CharacterManager(db)

    def build_context(self, world_id):
        roster = self.characters.list_world(world_id)
        by_id = {item["character_id"]: item for item in roster}
        relations = self.characters.list_relationships(world_id)
        normalized = []
        for relation in relations:
            left = by_id.get(relation["from_character_id"])
            right = by_id.get(relation["to_character_id"])
            if not left or not right:
                continue
            normalized.append({
                "from": left["canonical_name"],
                "to": right["canonical_name"],
                "type": relation["relation_type"],
                "description": relation["description"],
                "strength": relation["strength"],
                "status": relation["status"],
            })
        npcs = []
        for item in roster:
            core, dynamic = item["core"], item["dynamic"]
            npcs.append({
                "autonomy_enabled": dynamic.get("autonomy_enabled", True) is not False,
                "name": item["canonical_name"],
                "identity": core.get("identity", "未知"),
                "personality": core.get("personality", []),
                "motivations": core.get("motivations", []),
                "behavior_rules": core.get("behavior_rules", []),
                "faction": core.get("faction", "未知"),
                "goals": dynamic.get("goals", []),
                "current_intention": dynamic.get("current_intention", "未知"),
                "knowledge": dynamic.get("knowledge", []),
                "secrets": core.get("secrets", []),
                "location": dynamic.get("current_location", "未知"),
                "state": dynamic.get("current_state", "未知"),
                "schedule": dynamic.get("schedule", "未知"),
                "active": bool(item.get("active", False)),
            })
        return {"npc_profiles": npcs, "character_relationships": normalized}

    def apply_updates(self, world_id, updates, source="auto"):
        if not isinstance(updates, list):
            return 0
        by_name = {x["canonical_name"].casefold(): x for x in self.characters.list_world(world_id, include_ignored=True)}
        allowed = {"goals", "current_intention", "knowledge", "current_location", "current_state", "schedule", "faction"}
        changed = 0
        for item in updates:
            if not isinstance(item, dict):
                continue
            character = by_name.get(str(item.get("name", "")).strip().casefold())
            if not character or character.get("ignored"):
                continue
            dynamic = character["dynamic"]
            manual = set(dynamic.get("_npc_manual_fields", [])) | set(dynamic.get("_manual_fields", []))
            fields = {}
            for key in allowed:
                value = item.get(key)
                if key not in manual and value not in (None, "", "未知"):
                    if key in {"goals", "knowledge"}:
                        if isinstance(value, list):
                            fields[key] = [str(x).strip()[:300] for x in value[:12] if str(x).strip()]
                    else:
                        fields[key] = str(value).strip()[:1000]
            if fields:
                self.characters.update_npc_profile(world_id, character["character_id"], fields, source=source)
                changed += 1
        return changed
