import tempfile
import unittest
from pathlib import Path

from core.database import Database
from characters.character_manager import CharacterManager


class CharacterRelationshipHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)
        self.left = self.manager.create(self.world_id, "艾琳", dynamic={"affection": 10})
        self.right = self.manager.create(self.world_id, "管家", dynamic={})

    def test_affection_and_relationship_progress_changes_are_recorded(self):
        self.manager.apply_analysis_update(
            self.world_id, self.left, patch={"affection_delta": 5},
            source_event_ids=["event_abc123"],
        )
        rows = self.manager.list_relationship_history(self.world_id, self.left)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["field_name"], "affection")
        self.assertEqual(rows[0]["old_value"], 10)
        self.assertEqual(rows[0]["new_value"], 15)
        self.assertEqual(rows[0]["source"], "auto")
        self.assertEqual(rows[0]["source_event_ids"], ["event_abc123"])

    def test_manual_dynamic_edit_is_recorded_and_noop_is_ignored(self):
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        dynamic["affection"] = 24
        dynamic["relationship_progress"] = "开始信任"
        self.manager.update_dynamic(self.world_id, self.left, dynamic)
        first = self.manager.list_relationship_history(self.world_id, self.left)
        self.assertEqual(len(first), 2)
        self.assertTrue(all(row["source"] == "manual" for row in first))
        self.manager.update_dynamic(self.world_id, self.left, dynamic)
        self.assertEqual(len(self.manager.list_relationship_history(self.world_id, self.left)), 2)

    def test_relationship_creation_update_and_deletion_are_tracked(self):
        rid = self.manager.set_relationship(
            self.world_id, self.left, self.right, "雇佣关系",
            "管家受雇于家族", 10, "active", source="auto",
        )
        self.manager.set_relationship(
            self.world_id, self.left, self.right, "雇佣关系",
            "双方开始互相信任", 25, "active", source="auto",
        )
        rows = self.manager.list_relationship_history(self.world_id, self.left)
        self.assertEqual(len(rows), 6)
        right_rows = self.manager.list_relationship_history(self.world_id, self.right)
        self.assertEqual(len(right_rows), 6)
        self.assertEqual({row["history_id"] for row in rows}, {row["history_id"] for row in right_rows})
        self.assertTrue(any(row["field_name"] == "relationship_strength"
                            and row["old_value"] == 10 and row["new_value"] == 25
                            for row in rows))
        self.assertTrue(self.manager.delete_relationship(self.world_id, rid))
        rows = self.manager.list_relationship_history(self.world_id, self.left)
        self.assertTrue(any(row["field_name"] == "relationship_deleted" for row in rows))
        deleted = self.manager.list_relationship_history(self.world_id, self.right)
        self.assertTrue(any(row["field_name"] == "relationship_deleted" for row in deleted))

    def test_manual_relationship_is_not_overwritten_by_analysis(self):
        self.manager.set_relationship(
            self.world_id, self.left, self.right, "家人", "玩家确认", 80,
            source="manual",
        )
        before = len(self.manager.list_relationship_history(self.world_id, self.left))
        self.manager.set_relationship(
            self.world_id, self.left, self.right, "家人", "AI推测", 10,
            source="auto",
        )
        rows = self.manager.list_relationship_history(self.world_id, self.left)
        self.assertEqual(len(rows), before)
        relationships = self.manager.list_relationships(self.world_id, self.left)
        self.assertEqual(relationships[0]["strength"], 80)
        self.assertEqual(relationships[0]["description"], "玩家确认")

    def test_merge_preserves_relationship_history_for_both_endpoints(self):
        duplicate = self.manager.create(self.world_id, "重复人物")
        rid = self.manager.set_relationship(self.world_id, duplicate, self.right, "旧识", "曾经相识", 20)
        self.manager.merge(self.world_id, self.left, duplicate)
        left_rows = self.manager.list_relationship_history(self.world_id, self.left)
        right_rows = self.manager.list_relationship_history(self.world_id, self.right)
        left_ids = {row["history_id"] for row in left_rows if row["relationship_id"] == rid}
        right_ids = {row["history_id"] for row in right_rows if row["relationship_id"] == rid}
        self.assertTrue(left_ids)
        self.assertEqual(left_ids, right_ids)

    def test_history_is_world_scoped(self):
        self.manager.apply_analysis_update(
            self.world_id, self.left, patch={"affection_delta": 3}
        )
        other = self.db.create_world("另一个世界", activate=False)
        self.assertEqual(self.manager.list_relationship_history(other), [])
        self.assertEqual(self.manager.list_relationship_history(other, self.left), [])


if __name__ == "__main__":
    unittest.main()
