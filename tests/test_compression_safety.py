import unittest

from memory.memory_manager import validate_compressed_summary, SUMMARY_REQUIRED_FIELDS


def valid_summary():
    value = {key: [] for key in SUMMARY_REQUIRED_FIELDS}
    value["world_state"] = {}
    return value


class CompressionSafetyTests(unittest.TestCase):
    def test_rejects_non_object_output(self):
        with self.assertRaises(ValueError):
            validate_compressed_summary([], [])

    def test_rejects_missing_required_fields(self):
        with self.assertRaisesRegex(ValueError, "缺少必要字段"):
            validate_compressed_summary({"world_state": {}}, [])

    def test_rejects_wrong_collection_types(self):
        value = valid_summary()
        value["characters"] = {}
        with self.assertRaisesRegex(ValueError, "characters"):
            validate_compressed_summary(value, [])

    def test_rejects_non_object_character_entries(self):
        value = valid_summary()
        value["characters"] = ["角色被错误压缩成字符串"]
        with self.assertRaisesRegex(ValueError, "只能包含对象"):
            validate_compressed_summary(value, [])

    def test_restores_all_original_hard_rules(self):
        rules = [
            {"title": "身份规则", "content": "父亲是主角的养父。"},
            {"title": "世界规则", "content": "地下室仪式不能随意重复。"},
        ]
        value = valid_summary()
        value["protected_hard_rules"] = [{"title": "模型自行添加", "content": "额外内容"}]
        result = validate_compressed_summary(value, rules)
        for rule in rules:
            self.assertIn(rule, result["protected_hard_rules"])
        self.assertEqual(len(result["protected_hard_rules"]), 3)

    def test_manual_preview_rejects_wrong_nested_summary_types(self):
        import json
        import tempfile
        from pathlib import Path
        from core.database import Database
        from core.world_manager import WorldStateManager
        from memory.memory_manager import ManualCompressor

        class FakeAPI:
            def chat(self, *args, **kwargs):
                value = valid_summary()
                value["world_state"] = []
                return json.dumps(value)

        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "world.db")
            world_id = db.active_world()["world_id"]
            states = WorldStateManager(db)
            event_ids = [
                states.create_event(world_id, {"summary": f"事件{i}"})
                for i in range(4)
            ]
            compressor = ManualCompressor(
                db, FakeAPI(), {"model_id": "fake", "max_output_tokens": 2048}, states
            )
            with self.assertRaisesRegex(ValueError, "world_state"):
                compressor.preview(world_id, [event_ids[0]])

    def test_manual_preview_rejects_partial_missing_event_selection(self):
        import tempfile
        from pathlib import Path
        from core.database import Database
        from core.world_manager import WorldStateManager
        from memory.memory_manager import ManualCompressor

        class FakeAPI:
            def chat(self, *args, **kwargs):
                return "{}"

        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "world.db")
            world_id = db.active_world()["world_id"]
            states = WorldStateManager(db)
            event_ids = [
                states.create_event(world_id, {"summary": f"事件{i}"})
                for i in range(4)
            ]
            compressor = ManualCompressor(
                db, FakeAPI(), {"model_id": "fake", "max_output_tokens": 2048}, states
            )
            with self.assertRaisesRegex(ValueError, "部分事件不存在"):
                compressor.preview(world_id, [event_ids[0], "missing-event"])

    def test_manual_preview_rejects_malformed_persisted_event(self):
        import tempfile
        from pathlib import Path
        from core.database import Database
        from core.world_manager import WorldStateManager
        from memory.memory_manager import ManualCompressor

        class FakeAPI:
            def chat(self, *args, **kwargs):
                return "{}"

        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "world.db")
            world_id = db.active_world()["world_id"]
            states = WorldStateManager(db)
            event_ids = [
                states.create_event(world_id, {"summary": f"事件{i}"})
                for i in range(4)
            ]
            with db.connect() as connection:
                connection.execute(
                    "UPDATE world_events SET event_json=? WHERE world_id=? AND event_id=?",
                    ("[]", world_id, event_ids[0]),
                )
            compressor = ManualCompressor(
                db, FakeAPI(), {"model_id": "fake", "max_output_tokens": 2048}, states
            )
            with self.assertRaisesRegex(ValueError, "格式无效"):
                compressor.preview(world_id, [event_ids[0]])

    def test_failed_compression_commit_rolls_back_snapshot_and_summary(self):
        import json
        import sqlite3
        import tempfile
        from pathlib import Path
        from core.database import Database
        from core.world_manager import WorldStateManager
        from memory.memory_manager import ManualCompressor

        class FakeAPI:
            def chat(self, *args, **kwargs):
                return json.dumps(valid_summary())

        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "world.db")
            world_id = db.active_world()["world_id"]
            states = WorldStateManager(db)
            event_ids = [
                states.create_event(world_id, {"summary": f"事件{i}"})
                for i in range(4)
            ]
            compressor = ManualCompressor(
                db, FakeAPI(), {"model_id": "fake", "max_output_tokens": 2048}, states
            )
            preview = compressor.preview(world_id, [event_ids[0]])
            with db.connect() as connection:
                connection.execute(
                    "CREATE TRIGGER fail_compression_job BEFORE INSERT ON compression_jobs "
                    "BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                compressor.confirm(preview)
            with db.connect() as connection:
                snapshots = connection.execute(
                    "SELECT COUNT(*) n FROM memory_snapshots WHERE world_id=?", (world_id,)
                ).fetchone()["n"]
                summaries = connection.execute(
                    "SELECT COUNT(*) n FROM memory_summaries WHERE world_id=?", (world_id,)
                ).fetchone()["n"]
                compressed = connection.execute(
                    "SELECT compressed FROM world_events WHERE event_id=?", (event_ids[0],)
                ).fetchone()["compressed"]
            self.assertEqual(snapshots, 0)
            self.assertEqual(summaries, 0)
            self.assertEqual(compressed, 0)

    def test_does_not_mutate_original_rule_list(self):
        rules = [{"title": "固定设定", "content": "不能改写"}]
        value = valid_summary()
        result = validate_compressed_summary(value, rules)
        result["protected_hard_rules"].append({"title": "new", "content": "new"})
        self.assertEqual(len(rules), 1)


if __name__ == "__main__":
    unittest.main()
