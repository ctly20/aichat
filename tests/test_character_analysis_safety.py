import tempfile
import unittest
from pathlib import Path

from core.database import Database
from characters.character_manager import CharacterManager


class CharacterAnalysisSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)

    def _character(self, dynamic):
        return self.manager.create(self.world_id, "艾琳", {"name": "艾琳"}, dynamic)

    def test_analysis_respects_both_manual_lock_sets(self):
        cid = self._character({
            "goals": ["玩家设定目标"],
            "current_location": "地下室",
            "_manual_fields": ["current_location"],
            "_npc_manual_fields": ["goals"],
        })
        self.manager.apply_analysis_update(
            self.world_id, cid,
            proposed={"goals": ["AI目标"], "current_location": "花园",
                      "current_state": "正在调查"},
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["goals"], ["玩家设定目标"])
        self.assertEqual(dynamic["current_location"], "地下室")
        self.assertEqual(dynamic["current_state"], "正在调查")

    def test_affection_delta_is_bounded_and_manual_affection_is_locked(self):
        cid = self._character({"affection": 95})
        self.manager.apply_analysis_update(self.world_id, cid, patch={"affection_delta": 99})
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["affection"], 100)
        self.manager.apply_analysis_update(self.world_id, cid, patch={"affection_delta": -99})
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["affection"], 90)

        locked = self._character({"affection": 35, "_npc_manual_fields": ["affection"]})
        self.manager.apply_analysis_update(self.world_id, locked, patch={"affection_delta": 8})
        dynamic = next(x["dynamic"] for x in self.manager.list_world(self.world_id)
                       if x["character_id"] == locked)
        self.assertEqual(dynamic["affection"], 35)

    def test_invalid_types_and_boolean_affection_delta_are_ignored(self):
        cid = self._character({"affection": 10, "goals": ["原目标"]})
        self.manager.apply_analysis_update(
            self.world_id, cid,
            proposed={"goals": "不合法列表", "current_location": ["不合法地点"]},
            patch={"affection_delta": True, "inventory": "不合法物品"},
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["affection"], 10)
        self.assertEqual(dynamic["goals"], ["原目标"])
        self.manager.apply_analysis_update(
            self.world_id, cid, patch={"affection_delta": float("inf")}
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["affection"], 10)
        self.assertNotIn("current_location", dynamic)
        self.assertNotIn("inventory", dynamic)

    def test_structured_npc_schedule_is_preserved_for_world_simulation(self):
        cid = self._character({"schedule": "日常安排"})
        self.manager.apply_analysis_update(
            self.world_id, cid,
            proposed={"schedule": [
                {"time": "08:30", "location": "餐厅", "activity": "早餐"},
                {"time": "25:90", "location": "无效地点"},
                {"time": "13:00", "location": "温室", "activity": "照料植物"},
                "invalid-entry",
            ]},
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["schedule"], [
            {"time": "08:30", "location": "餐厅", "activity": "早餐"},
            {"time": "13:00", "location": "温室", "activity": "照料植物"},
        ])

    def test_malformed_manual_lock_metadata_does_not_crash_analysis(self):
        cid = self._character({
            "current_location": "厨房",
            "_manual_fields": None,
            "_npc_manual_fields": "not-a-list",
        })
        self.manager.apply_analysis_update(
            self.world_id, cid, proposed={"current_location": "花园"}
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["current_location"], "花园")

    def test_character_listing_survives_malformed_persisted_json(self):
        cid = self._character({"current_location": "大厅"})
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE world_characters SET core_json=?,dynamic_json=? "
                "WHERE world_id=? AND character_id=?",
                ("[]", "{broken", self.world_id, cid),
            )
        item = next(
            value for value in self.manager.list_world(self.world_id)
            if value["character_id"] == cid
        )
        self.assertEqual(item["canonical_name"], "艾琳")
        self.assertEqual(item["core"], {})
        self.assertEqual(item["dynamic"], {})
        self.manager.update_core(
            self.world_id, cid, {"name": "艾琳", "description": "已恢复档案"}, source="manual"
        )
        self.manager.update_dynamic(
            self.world_id, cid, {"affection": 12}, touch_seen=False
        )
        repaired = next(
            value for value in self.manager.list_world(self.world_id)
            if value["character_id"] == cid
        )
        self.assertEqual(repaired["core"]["description"], "已恢复档案")
        self.assertEqual(repaired["dynamic"]["affection"], 12)

    def test_updates_are_world_scoped(self):
        cid = self._character({"current_location": "厨房"})
        other = self.db.create_world("隔离世界", activate=False)
        with self.assertRaises(ValueError):
            self.manager.apply_analysis_update(
                other, cid, proposed={"current_location": "花园"}
            )
        self.assertEqual(
            self.manager.list_world(self.world_id)[0]["dynamic"]["current_location"],
            "厨房",
        )


if __name__ == "__main__":
    unittest.main()
