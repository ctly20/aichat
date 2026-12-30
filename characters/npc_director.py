"""Scene-scoped NPC context and safe state-update helpers."""
import math
from characters.character_manager import CharacterManager


def _brief_list(value, limit=3, max_chars=160):
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        values = []
    result = []
    for item in values:
        text = str(item).strip()
        if text and text not in result:
            result.append(text[:max_chars])
        if len(result) >= limit:
            break
    return result


def _brief_claims(values, limit=2, max_chars=110):
    if not isinstance(values, (list, tuple)):
        return []
    labels = {
        "direct_observation": "亲眼所见",
        "player_told": "玩家告知",
        "npc_told": "他人告知",
        "rumor": "传闻",
        "inference": "推测",
        "manual": "手动记录",
    }
    result = []
    for item in values:
        if isinstance(item, dict):
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            source = labels.get(item.get("source"), "来源未知")
            try:
                raw_confidence = float(item.get("confidence", 0.0))
                confidence = (
                    max(0, min(100, round(raw_confidence * 100)))
                    if math.isfinite(raw_confidence) else 0
                )
            except (TypeError, ValueError, OverflowError):
                confidence = 0
            status = "（已更正）" if item.get("status") == "corrected" else (
                "（未证实）" if item.get("status") == "unverified" else ""
            )
            result.append(f"{content[:max_chars]}（{source}，可信度{confidence}%）{status}")
        elif str(item).strip():
            result.append(str(item).strip()[:max_chars])
        if len(result) >= limit:
            break
    return result


class NPCDirector:
    """Builds compact scene-only NPC information; it never creates off-screen actions."""

    def __init__(self, db):
        self.db = db
        self.characters = CharacterManager(db)

    def build_context(self, world_id, character_ids=None):
        roster = self.characters.list_world(world_id)
        if character_ids is not None:
            allowed_ids = set(character_ids)
            roster = [item for item in roster if item["character_id"] in allowed_ids]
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
                "description": str(relation["description"] or "")[:180],
                "strength": relation["strength"],
                "status": relation["status"],
            })

        persisted_cognition = self.characters.list_cognition_records(world_id)
        cognition_by_observer = {}
        for record in persisted_cognition:
            observer_id = record["observer_character_id"]
            target_id = record["target_character_id"]
            if observer_id in by_id and target_id in by_id:
                cognition_by_observer.setdefault(observer_id, {})[target_id] = record

        npcs = []
        cognition = []
        for item in roster:
            core, dynamic = item["core"], item["dynamic"]
            npcs.append({
                "autonomy_enabled": dynamic.get("autonomy_enabled", True) is not False,
                "name": item["canonical_name"],
                "identity": str(core.get("identity", "未知"))[:120],
                "personality": _brief_list(core.get("personality", []), 3, 80),
                "motivations": _brief_list(core.get("motivations", []), 3, 120),
                "behavior_rules": _brief_list(core.get("behavior_rules", []), 3, 120),
                "faction": str(core.get("faction", "未知"))[:80],
                "goals": _brief_list(dynamic.get("goals", []), 3, 120),
                "current_intention": str(dynamic.get("current_intention", "未知"))[:160],
                "knowledge": _brief_list(dynamic.get("knowledge", []), 4, 140),
                "secrets": _brief_list(core.get("secrets", []), 2, 120),
                "location": str(dynamic.get("current_location", "未知"))[:100],
                "state": str(dynamic.get("current_state", "未知"))[:100],
                "active": bool(item.get("active", False)),
            })

            known = []
            unknown = []
            own_records = cognition_by_observer.get(item["character_id"], {})
            for target in roster:
                target_id = target["character_id"]
                if target_id == item["character_id"]:
                    continue
                record = own_records.get(target_id)
                if not record or (
                    record["awareness"] == "unknown"
                    and not record["impression"]
                    and not record["known_facts"]
                    and not record["beliefs"]
                ):
                    unknown.append(target["canonical_name"])
                    continue
                known.append({
                    "target": target["canonical_name"],
                    "awareness": record["awareness"],
                    "impression": str(record["impression"] or "")[:120],
                    "known_facts": _brief_claims(record["known_facts"], 2, 100),
                    "beliefs": _brief_claims(record["beliefs"], 1, 100),
                })
            cognition.append({
                "observer": item["canonical_name"],
                "does_not_know": unknown[:11],
                "knows_about": known[:8],
            })
        return {
            "npc_profiles": npcs,
            "character_relationships": normalized,
            "npc_cognition": cognition,
        }

    def apply_updates(self, world_id, updates, source="auto"):
        if not isinstance(updates, list):
            return 0
        by_name = {x["canonical_name"].casefold(): x for x in self.characters.list_world(world_id, include_ignored=True)}
        allowed = {"goals", "current_intention", "knowledge", "current_location", "current_state", "schedule", "faction", "autonomy_enabled"}
        changed = 0
        for item in updates:
            if not isinstance(item, dict):
                continue
            character = by_name.get(str(item.get("name", "")).strip().casefold())
            if not character or character.get("ignored"):
                continue
            dynamic = character["dynamic"]
            manual_values = []
            for lock_field in ("_npc_manual_fields", "_manual_fields"):
                values = dynamic.get(lock_field, [])
                if isinstance(values, (list, tuple, set)):
                    manual_values.extend(value for value in values if isinstance(value, str))
            manual = set(manual_values)
            fields = {}
            for key in allowed:
                value = item.get(key)
                if key in manual or value is None or value == "" or value == "未知":
                    continue
                if key in {"goals", "knowledge"}:
                    if isinstance(value, list):
                        fields[key] = [
                            str(x).strip()[:300] for x in value[:8]
                            if isinstance(x, str) and x.strip()
                        ]
                elif key == "schedule":
                    if isinstance(value, str):
                        fields[key] = value.strip()[:1000]
                    elif isinstance(value, list):
                        entries = []
                        for entry in value[:24]:
                            if not isinstance(entry, dict):
                                continue
                            try:
                                hour_text, minute_text = str(entry.get("time", "")).split(":", 1)
                                hour, minute = int(hour_text), int(minute_text)
                            except (TypeError, ValueError):
                                continue
                            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                                continue
                            clean = {"time": f"{hour:02d}:{minute:02d}"}
                            for field in ("location", "activity", "description"):
                                text = entry.get(field)
                                if isinstance(text, str) and text.strip():
                                    clean[field] = text.strip()[:300]
                            entries.append(clean)
                        fields[key] = entries
                elif key == "autonomy_enabled":
                    if isinstance(value, bool):
                        fields[key] = value
                elif isinstance(value, str):
                    fields[key] = value.strip()[:500]
            if fields:
                self.characters.update_npc_profile(world_id, character["character_id"], fields, source=source)
                changed += 1
        return changed
