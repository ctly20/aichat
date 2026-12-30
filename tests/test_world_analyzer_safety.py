import json
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from characters.character_manager import CharacterManager
from ai.world_analyzer import WorldAnalyzer


class WorldAnalyzerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)

    def test_world_state_patch_rejects_wrong_types_and_unknown_fields(self):
        self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        from core.world_manager import WorldStateManager
        states = WorldStateManager(self.db)
        states.save_state(self.world_id, {
            "current_time": "清晨",
            "current_location": "大厅",
            "scene_location": "大厅",
            "current_scene": "早餐前",
            "active_factions": ["家族"],
            "active_events": [],
            "scene_participant_ids": ["existing-character"],
        })

        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps({
                    "characters": [],
                    "world_state_patch": {
                        "current_time": ["错误类型"],
                        "current_location": {"unexpected": "object"},
                        "current_scene": "餐厅",
                        "active_factions": ["家族", {"unexpected": "object"}],
                        "untrusted_extra_field": {"should": "not persist"},
                    },
                    "events": [],
                    "character_updates": [],
                }, ensure_ascii=False)

        WorldAnalyzer(self.db, FakeAPI(), {"model_id": "fake"}).analyze(
            self.world_id, "user: 你好\\nassistant: 你好"
        )
        state = states.get_state(self.world_id)
        self.assertEqual(state["current_time"], "清晨")
        self.assertEqual(state["current_location"], "大厅")
        self.assertEqual(state["current_scene"], "餐厅")
        self.assertEqual(state["active_factions"], ["家族"])
        self.assertNotIn("untrusted_extra_field", state)
        self.assertEqual(state["scene_participant_ids"], ["existing-character"])

    def test_ai_created_character_fields_are_type_sanitized(self):
        existing_id = self.manager.create(
            self.world_id, "艾琳", {"name": "艾琳"},
            {"goals": ["玩家设定的目标"], "current_state": "休息"},
        )

        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps({
                    "characters": [
                        {"name": "艾琳", "confidence": 0.95,
                         "core": {"age": {"unexpected": True}},
                         "dynamic": {"current_state": "正在调查"}},
                        {"name": "布尔好感NPC", "confidence": 0.95,
                         "core": {"name": "布尔好感NPC"},
                         "dynamic": {"affection": True}},
                        {"name": {"unexpected": "object"}, "confidence": 0.99,
                         "core": {"name": "伪造名称"}, "dynamic": {}},
                        {"name": "新NPC", "confidence": 0.95,
                         "core": {"age": {"unexpected": True}, "identity": ["not", "text"],
                                  "talents": "not-an-array"},
                         "dynamic": {"affection": "Infinity",
                                     "current_location": ["not", "text"],
                                     "injuries": "not-an-array", "goals": [{"unexpected": True}],
                                     "schedule": [{"time": "99:99", "location": "错误"}]}},
                    ],
                    "world_state_patch": {}, "events": [], "character_updates": [],
                    "relationships": [], "cognition_updates": [],
                }, ensure_ascii=False)

        WorldAnalyzer(self.db, FakeAPI(), {"model_id": "fake"}).analyze(
            self.world_id, "user: 你好\nassistant: 你好"
        )
        roster = self.manager.list_world(self.world_id, include_ignored=True)
        existing = next(item for item in roster if item["character_id"] == existing_id)
        created = next(item for item in roster if item["canonical_name"] == "新NPC")
        self.assertEqual(existing["dynamic"]["goals"], ["玩家设定的目标"])
        self.assertEqual(existing["dynamic"]["current_state"], "正在调查")
        self.assertIsInstance(created["core"].get("age", "未知"), str)
        self.assertIsInstance(created["core"]["talents"], list)
        self.assertEqual(created["dynamic"]["affection"], 0)
        self.assertIsInstance(created["dynamic"]["current_location"], str)
        self.assertIsInstance(created["dynamic"]["injuries"], list)
        self.assertIsInstance(created["dynamic"]["goals"], list)
        self.assertEqual(created["dynamic"]["schedule"], [])
        self.assertFalse(any(item["canonical_name"].startswith("{") for item in roster))
        boolean_npc = next(item for item in roster if item["canonical_name"] == "布尔好感NPC")
        self.assertEqual(boolean_npc["dynamic"]["affection"], 0)


if __name__ == "__main__":
    unittest.main()
