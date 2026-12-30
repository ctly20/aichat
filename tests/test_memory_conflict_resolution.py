import tempfile
import unittest
from pathlib import Path

from core.database import Database
from memory.long_term_memory import LongTermMemory


class MemoryConflictResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.other_world = self.db.create_world("隔离世界", activate=False)
        self.memory = LongTermMemory(self.db)

    def test_related_memories_are_suggestions_only(self):
        old_id = self.memory.add(
            self.world_id, "父亲的承诺", "父亲答应保护主角。", "promise", 7
        )
        related = self.memory.find_potential_conflicts(
            self.world_id, "父亲的新承诺", "父亲再次承诺保护主角。", "promise"
        )
        self.assertTrue(related)
        self.assertEqual(related[0]["memory_id"], old_id)
        self.assertTrue(self.memory.list(self.world_id)[0]["active"])

    def test_supersede_archives_old_memory_and_adds_new_one(self):
        old_id = self.memory.add(
            self.world_id, "人物位置", "已确认：父亲在书房。", "event", 6
        )
        new_id = self.memory.supersede(
            self.world_id, [old_id], "人物位置", "已确认：父亲现在在地下室。", "event", 8
        )
        active = self.memory.list(self.world_id)
        archived = self.memory.list(self.world_id, include_archived=True)
        self.assertEqual([item["memory_id"] for item in active], [new_id])
        old = next(item for item in archived if item["memory_id"] == old_id)
        self.assertFalse(old["active"])
        self.assertIn("书房", old["content"])
        self.assertIn("地下室", active[0]["content"])

    def test_supersede_rejects_cross_world_or_missing_ids(self):
        other_id = self.memory.add(
            self.other_world, "其他世界秘密", "不能被当前世界替换。", "secret"
        )
        with self.assertRaises(ValueError):
            self.memory.supersede(
                self.world_id, [other_id], "新秘密", "新内容。", "secret"
            )
        self.assertEqual(len(self.memory.list(self.other_world)), 1)

    def test_empty_supersede_ids_can_add_without_archiving(self):
        memory_id = self.memory.supersede(
            self.world_id, [], "新线索", "钢琴房发现一把钥匙。", "clue"
        )
        self.assertEqual(self.memory.list(self.world_id)[0]["memory_id"], memory_id)


if __name__ == "__main__":
    unittest.main()
