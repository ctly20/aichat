import json
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.backup_manager import BackupManager
from memory.long_term_memory import LongTermMemory

class LongTermMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.other_world = self.db.create_world("另一个世界", activate=False)
        self.memory = LongTermMemory(self.db)

    def test_add_deduplicates_and_keeps_highest_importance(self):
        first = self.memory.add(self.world_id, "地下室约定", "父亲承诺不再独自进入地下室。", "promise", 7)
        second = self.memory.add(self.world_id, "地下室约定", "父亲承诺不再独自进入地下室。", "promise", 9, pinned=True)
        self.assertEqual(first, second)
        item = self.memory.list(self.world_id)[0]
        self.assertEqual(item["importance"], 9)
        self.assertTrue(item["pinned"])

    def test_deduplication_merges_new_tags_and_source_provenance(self):
        first = self.memory.add(
            self.world_id, "同一事件", "主角发现旧钥匙。",
            tags=["地下室"], source_message_ids=["message-1"], source_event_ids=["event-1"],
        )
        second = self.memory.add(
            self.world_id, "同一事件", "主角发现旧钥匙。",
            tags=["钥匙"], source_message_ids=["message-2"], source_event_ids=["event-2"],
        )
        self.assertEqual(first, second)
        item = self.memory.list(self.world_id)[0]
        self.assertEqual(item["tags"], ["地下室", "钥匙"])
        self.assertEqual(item["source_message_ids"], ["message-1", "message-2"])
        self.assertEqual(item["source_event_ids"], ["event-1", "event-2"])

    def test_memory_list_fields_reject_non_arrays(self):
        with self.assertRaisesRegex(ValueError, "记忆标签"):
            self.memory.add(self.world_id, "错误标签", "内容", tags="父亲")
        with self.assertRaisesRegex(ValueError, "来源消息"):
            self.memory.add(self.world_id, "错误来源", "内容", source_message_ids="message-id")

    def test_malformed_persisted_memory_lists_do_not_crash_listing(self):
        memory_id = self.memory.add(self.world_id, "损坏标签", "仍可读取正文")
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE memory_entries SET tags_json=?,source_message_ids=? "
                "WHERE world_id=? AND memory_id=?",
                ("{broken", "{}", self.world_id, memory_id),
            )
        item = self.memory.list(self.world_id)[0]
        self.assertEqual(item["tags"], [])
        self.assertEqual(item["source_message_ids"], [])

    def test_retrieval_keeps_newer_items_first_when_scores_tie(self):
        older = self.memory.add(
            self.world_id, "较早记录", "同等重要的普通记录。", importance=5
        )
        newer = self.memory.add(
            self.world_id, "较新记录", "另一条同等重要的普通记录。", importance=5
        )
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE memory_entries SET updated_at=? WHERE world_id=? AND memory_id=?",
                ("2024-01-01T00:00:00+00:00", self.world_id, older),
            )
            connection.execute(
                "UPDATE memory_entries SET updated_at=? WHERE world_id=? AND memory_id=?",
                ("2025-01-01T00:00:00+00:00", self.world_id, newer),
            )

        result = self.memory.retrieve(self.world_id, query="", limit=2)
        self.assertIn("较新记录", result[0])
        self.assertIn("较早记录", result[1])

    def test_world_isolation(self):
        self.memory.add(self.world_id, "秘密", "阁楼藏着一封信。", "secret", 8)
        self.assertEqual(self.memory.list(self.other_world), [])

    def test_update_archive_pin_and_delete(self):
        mid = self.memory.add(self.world_id, "旧线索", "花园里有脚印。", "clue")
        self.assertTrue(self.memory.update(self.world_id, mid, pinned=True, active=False))
        self.assertEqual(self.memory.list(self.world_id), [])
        archived = self.memory.list(self.world_id, include_archived=True)[0]
        self.assertTrue(archived["pinned"])
        self.assertFalse(archived["active"])
        self.assertTrue(self.memory.delete(self.world_id, mid))
        self.assertEqual(self.memory.list(self.world_id, include_archived=True), [])

    def test_retrieval_prioritizes_pinned_and_relevant_memories(self):
        self.memory.add(self.world_id, "厨房日常", "主角在厨房喝茶。", "event", 4)
        self.memory.add(self.world_id, "父亲的秘密", "父亲曾在地下室进行召唤仪式。", "secret", 7)
        self.memory.add(self.world_id, "永久约定", "主角答应守护母亲。", "promise", 2, pinned=True)
        result = self.memory.retrieve(self.world_id, "父亲 地下室", limit=3)
        self.assertIn("永久约定", result[0])
        self.assertIn("父亲的秘密", result[1])

    def test_extraction_validates_and_saves_structured_memories(self):
        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps({"memories": [
                    {"category":"promise","title":"保护承诺","content":"父亲答应保护主角。","importance":9,"tags":["父亲"],"pinned":True}
                ]}, ensure_ascii=False)
        saved = self.memory.extract_from_turn(FakeAPI(), {"model_id":"fake","max_output_tokens":2048},
                                              self.world_id, "主角与父亲达成约定")
        self.assertEqual(len(saved), 1)
        self.assertEqual(self.memory.list(self.world_id)[0]["title"], "保护承诺")

    def test_extraction_ignores_malformed_tag_and_pin_types(self):
        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps({"memories": [{
                    "category": {"invalid": "category"}, "title": "异常标签",
                    "content": "本轮发生了值得记住的事情。",
                    "importance": 5, "tags": "not-an-array", "pinned": "false",
                }]}, ensure_ascii=False)

        saved = self.memory.extract_from_turn(
            FakeAPI(), {"model_id": "fake", "max_output_tokens": 2048},
            self.world_id, "主角经历了一件事。",
        )
        self.assertEqual(len(saved), 1)
        item = self.memory.list(self.world_id)[0]
        self.assertEqual(item["tags"], [])
        self.assertEqual(item["category"], "event")
        self.assertFalse(item["pinned"])

    def test_extracted_memories_keep_source_event_links(self):
        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps({"memories": [{
                    "category": "event", "title": "地下室发现",
                    "content": "主角在地下室发现了旧钥匙。",
                    "importance": 8, "tags": ["地下室", "钥匙"]
                }]}, ensure_ascii=False)

        event_ids = ["event_turn_001", "event_turn_002"]
        saved = self.memory.extract_from_turn(
            FakeAPI(),
            {"model_id": "fake", "max_output_tokens": 2048},
            self.world_id,
            "主角在地下室发现旧钥匙。",
            source_event_ids=event_ids,
        )
        self.assertEqual(len(saved), 1)
        item = self.memory.list(self.world_id)[0]
        self.assertEqual(item["source_event_ids"], event_ids)

    def test_export_import_preserves_memories(self):
        self.memory.add(self.world_id, "关键线索", "钢琴房的乐谱夹着钥匙。", "clue", 8, True, ["钢琴房"])
        path = Path(self.temp.name) / "world.json"
        backup = BackupManager(self.db)
        backup.export_world(self.world_id, path)
        imported = backup.import_world(path, "记忆导入测试")
        items = self.memory.list(imported)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "关键线索")
        self.assertTrue(items[0]["pinned"])

if __name__ == "__main__":
    unittest.main()
