import json
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.backup_manager import BackupManager
from characters.character_manager import CharacterManager
from characters.npc_director import NPCDirector
from core.context_builder import ContextBuilder
from core.world_manager import WorldStateManager


class CharacterNPCSystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "world.db")
        self.world_id = self.db.list_worlds()[0]["world_id"]
        self.manager = CharacterManager(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_directional_relationships_are_world_scoped(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        rid = self.manager.set_relationship(self.world_id, a, b, "信任", "共同守密", 65)
        self.assertEqual(self.manager.list_relationships(self.world_id, a)[0]["relationship_id"], rid)
        self.assertEqual(self.manager.list_relationships(self.world_id, a)[0]["to_name"], "诺亚")
        other = self.db.create_world("隔离世界", activate=True)
        self.assertEqual(self.manager.list_relationships(other), [])
        with self.assertRaises(ValueError):
            self.manager.set_relationship(other, a, b, "朋友")

    def test_character_merge_survives_nonfinite_cognition_confidence(self):
        keep = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        remove = self.manager.create(self.world_id, "艾琳重复", {"name": "艾琳重复"})
        target = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.update_character_cognition(
            self.world_id, keep, target, awareness="met",
            known_facts=["在大厅见过"], confidence=0.7,
        )
        self.manager.update_character_cognition(
            self.world_id, remove, target, awareness="acquainted",
            known_facts=["一起调查过"], confidence=0.8,
        )
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE character_cognition SET facts_json=? "
                "WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                ('[{"content":"异常置信度","confidence":Infinity}]',
                 self.world_id, remove, target),
            )
        self.manager.merge(self.world_id, keep, remove)
        records = self.manager.list_cognition_records(self.world_id)
        merged = next(
            row for row in records
            if row["observer_character_id"] == keep and row["target_character_id"] == target
        )
        self.assertTrue(any(item["content"] == "异常置信度" for item in merged["known_facts"]))

    def test_npc_cognition_rejects_nonfinite_confidence_values(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.update_character_cognition(
            self.world_id, a, b, awareness="met",
            known_facts=[{"content": "在大厅见过", "confidence": float("inf")}],
            confidence=float("inf"),
        )
        record = self.manager.list_cognition_records(self.world_id)[0]
        self.assertEqual(record["confidence"], 0.0)
        self.assertEqual(record["known_facts"][0]["confidence"], 0.5)

    def test_relationship_strength_rejects_nonfinite_and_boolean_values(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        for value in (float("inf"), float("nan"), True):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "关系强度"):
                    self.manager.set_relationship(self.world_id, a, b, "认识", strength=value)

    def test_auto_relationship_update_cannot_override_manual_relation(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        rid = self.manager.set_relationship(self.world_id, a, b, "朋友", "人工确认", 75, source="manual")
        same = self.manager.set_relationship(self.world_id, a, b, "朋友", "AI 推测", -80, source="auto")
        relation = self.manager.list_relationships(self.world_id, a)[0]
        self.assertEqual(rid, same)
        self.assertEqual(relation["description"], "人工确认")
        self.assertEqual(relation["strength"], 75)
        self.assertEqual(relation["source"], "manual")

    def test_npc_context_contains_goals_knowledge_and_relationships(self):
        a = self.manager.create(self.world_id, "艾琳",
            {"name": "艾琳", "motivations": ["保护家人"], "secrets": ["藏有钥匙"]},
            {"goals": ["调查地下室"], "knowledge": ["听到夜间脚步"], "current_intention": "寻找线索"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"}, {"autonomy_enabled": False})
        self.manager.set_relationship(self.world_id, a, b, "怀疑", "艾琳不完全信任诺亚", -30)
        context = NPCDirector(self.db).build_context(self.world_id)
        self.assertEqual(len(context["npc_profiles"]), 2)
        erin = next(x for x in context["npc_profiles"] if x["name"] == "艾琳")
        noah = next(x for x in context["npc_profiles"] if x["name"] == "诺亚")
        self.assertEqual(erin["goals"], ["调查地下室"])
        self.assertEqual(erin["secrets"], ["藏有钥匙"])
        self.assertFalse(noah["autonomy_enabled"])
        self.assertEqual(context["character_relationships"][0]["type"], "怀疑")
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "未知",
            "scene_location": "未知",
            "scene_participant_ids": [a, b],
        })
        packet = ContextBuilder(self.db).build(self.world_id, 8192, 1024)
        self.assertIn("npc_agency", packet["sections"])
        self.assertIn("艾琳", packet["sections"]["npc_agency"])

    def test_auto_npc_updates_can_toggle_autonomy_with_boolean_values(self):
        cid = self.manager.create(
            self.world_id, "管家", {"name": "管家"}, {"autonomy_enabled": True}
        )
        changed = NPCDirector(self.db).apply_updates(
            self.world_id, [{"name": "管家", "autonomy_enabled": False}]
        )
        self.assertEqual(changed, 1)
        item = next(
            x for x in self.manager.list_world(self.world_id)
            if x["character_id"] == cid
        )
        self.assertFalse(item["dynamic"]["autonomy_enabled"])

        # Non-boolean model output must not silently change the setting.
        changed = NPCDirector(self.db).apply_updates(
            self.world_id, [{"name": "管家", "autonomy_enabled": "false"}]
        )
        self.assertEqual(changed, 0)
        item = next(
            x for x in self.manager.list_world(self.world_id)
            if x["character_id"] == cid
        )
        self.assertFalse(item["dynamic"]["autonomy_enabled"])

    def test_manual_npc_fields_are_protected_from_auto_updates(self):
        cid = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"}, {"goals": ["手动目标"]})
        self.manager.update_npc_profile(self.world_id, cid, {"goals": ["手动目标"], "current_intention": "守门"})
        changed = NPCDirector(self.db).apply_updates(self.world_id, [
            {"name": "艾琳", "goals": ["AI 改写目标"], "current_intention": "离开"}
        ])
        self.assertEqual(changed, 0)
        item = self.manager.list_world(self.world_id)[0]
        self.assertEqual(item["dynamic"]["goals"], ["手动目标"])
        self.assertEqual(item["dynamic"]["current_intention"], "守门")

    def test_auto_npc_updates_respect_manual_core_and_dynamic_priority(self):
        cid = self.manager.create(
            self.world_id, "管家",
            {"name": "管家", "source_priority": "manual", "motivations": ["保护家庭"]},
            {"current_location": "地下室", "_manual_fields": ["current_location"]},
        )
        self.manager.update_npc_profile(
            self.world_id, cid,
            {"motivations": ["AI 改写动机"], "current_location": "花园",
             "current_intention": "检查门锁"},
            source="auto",
        )
        item = next(x for x in self.manager.list_world(self.world_id) if x["character_id"] == cid)
        self.assertEqual(item["core"]["motivations"], ["保护家庭"])
        self.assertEqual(item["dynamic"]["current_location"], "地下室")
        self.assertEqual(item["dynamic"]["current_intention"], "检查门锁")

    def test_manual_npc_update_recovers_from_malformed_lock_metadata(self):
        cid = self.manager.create(
            self.world_id, "女仆", {"name": "女仆"},
            {"_npc_manual_fields": [{"invalid": "lock"}]},
        )
        self.manager.update_npc_profile(
            self.world_id, cid, {"current_intention": "整理书房"}, source="manual"
        )
        dynamic = self.manager.list_world(self.world_id)[0]["dynamic"]
        self.assertEqual(dynamic["current_intention"], "整理书房")
        self.assertIn("current_intention", dynamic["_npc_manual_fields"])

    def test_npc_context_handles_nonfinite_cognition_claim_confidence(self):
        observer = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        target = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.update_character_cognition(
            self.world_id, observer, target, awareness="met",
            known_facts=["在大厅见过"],
        )
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE character_cognition SET facts_json=? "
                "WHERE world_id=? AND observer_character_id=? AND target_character_id=?",
                ('[{"content":"在大厅见过","confidence":Infinity}]',
                 self.world_id, observer, target),
            )
        context = NPCDirector(self.db).build_context(self.world_id)
        erin = next(item for item in context["npc_cognition"] if item["observer"] == "艾琳")
        self.assertIn("可信度0%", erin["knows_about"][0]["known_facts"][0])

    def test_npc_director_keeps_structured_schedule_as_list(self):
        self.manager.create(
            self.world_id, "管家", {"name": "管家"},
            {"schedule": "原始日程"},
        )
        changed = NPCDirector(self.db).apply_updates(self.world_id, [{
            "name": "管家",
            "schedule": [
                {"time": "07:30", "location": "厨房", "activity": "准备早餐"},
                {"time": "invalid", "location": "错误"},
            ],
        }])
        self.assertEqual(changed, 1)
        item = self.manager.list_world(self.world_id)[0]
        self.assertEqual(item["dynamic"]["schedule"], [
            {"time": "07:30", "location": "厨房", "activity": "准备早餐"}
        ])

    def test_affection_is_persisted_in_world_character_dynamic_data(self):
        cid = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"}, {"affection": 12})
        item = self.manager.list_world(self.world_id)[0]
        dynamic = dict(item["dynamic"])
        dynamic["affection"] = 76
        self.manager.update_dynamic(self.world_id, cid, dynamic, touch_seen=False)
        reloaded = self.manager.list_world(self.world_id)[0]
        self.assertEqual(reloaded["dynamic"]["affection"], 76)

    def test_merge_preserves_npc_manual_locks_and_ignores_malformed_lock_metadata(self):
        keep = self.manager.create(
            self.world_id, "艾琳",
            {"name": "艾琳"},
            {"goals": ["守护家人"], "current_location": "未知", "_npc_manual_fields": ["goals", "current_location"]},
        )
        duplicate = self.manager.create(
            self.world_id, "艾琳（重复）",
            {"name": "艾琳（重复）"},
            {
                "current_intention": "守住地下室入口",
                "current_location": "地下室",
                "_npc_manual_fields": ["current_intention"],
                "_manual_fields": [{"malformed": "metadata"}],
            },
        )

        self.manager.merge(self.world_id, keep, duplicate)
        merged = next(
            item for item in self.manager.list_world(self.world_id)
            if item["character_id"] == keep
        )
        self.assertEqual(
            merged["dynamic"]["current_intention"], "守住地下室入口"
        )
        self.assertEqual(merged["dynamic"]["current_location"], "未知")
        self.assertEqual(
            set(merged["dynamic"]["_npc_manual_fields"]),
            {"goals", "current_location", "current_intention"},
        )

        changed = NPCDirector(self.db).apply_updates(
            self.world_id,
            [{"name": "艾琳", "current_intention": "离开地下室"}],
        )
        self.assertEqual(changed, 0)
        reloaded = next(
            item for item in self.manager.list_world(self.world_id)
            if item["character_id"] == keep
        )
        self.assertEqual(
            reloaded["dynamic"]["current_intention"], "守住地下室入口"
        )

    def test_merge_does_not_overwrite_manual_relationship_with_auto_duplicate(self):
        keep = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        duplicate = self.manager.create(
            self.world_id, "艾琳（重复）", {"name": "艾琳（重复）"}
        )
        target = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.set_relationship(
            self.world_id, keep, target, "信任", "人工确认的深度信任",
            85, source="manual",
        )
        self.manager.set_relationship(
            self.world_id, duplicate, target, "信任", "AI 推测关系较差",
            -60, source="auto",
        )

        self.manager.merge(self.world_id, keep, duplicate)
        relation = next(
            item for item in self.manager.list_relationships(self.world_id, keep)
            if item["from_character_id"] == keep
            and item["to_character_id"] == target
        )
        self.assertEqual(relation["description"], "人工确认的深度信任")
        self.assertEqual(relation["strength"], 85)
        self.assertEqual(relation["source"], "manual")

    def test_merge_preserves_relationships(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        duplicate = self.manager.create(self.world_id, "艾琳（重复）", {"name": "艾琳（重复）"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.set_relationship(self.world_id, duplicate, b, "怀疑", "尚未信任", -20)
        self.manager.merge(self.world_id, a, duplicate)
        rels = self.manager.list_relationships(self.world_id, a)
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["from_character_id"], a)
        self.assertEqual(rels[0]["to_character_id"], b)

    def test_plugin_card_rejects_invalid_profile_definition_types(self):
        from plugins.plugin_manager import PluginManager
        manager = PluginManager(self.db)
        with self.assertRaisesRegex(ValueError, "字符串键值"):
            manager.create_character_card(
                "测试人物卡",
                {"character_name": "测试人物卡", "personality_profiles": ["默认"],
                 "profile_definitions": {"默认": {"not": "text"}}},
            )

    def test_malformed_legacy_plugin_card_cannot_be_installed(self):
        from plugins.plugin_manager import PluginManager
        manager = PluginManager(self.db)
        plugin_id = manager.create_character_card(
            "测试人物卡",
            {"character_name": "测试人物卡", "personality_profiles": ["默认"]},
        )
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE plugins SET definition_json=? WHERE plugin_id=?",
                ("[]", plugin_id),
            )
        with self.assertRaisesRegex(ValueError, "数据损坏"):
            manager.install_to_world(self.world_id, plugin_id)

    def test_relationship_export_import(self):
        a = self.manager.create(self.world_id, "艾琳", {"name": "艾琳"})
        b = self.manager.create(self.world_id, "诺亚", {"name": "诺亚"})
        self.manager.set_relationship(self.world_id, a, b, "朋友", "从小认识", 80)
        path = Path(self.tmp.name) / "world.json"
        backup = BackupManager(self.db)
        backup.export_world(self.world_id, path)
        imported = backup.import_world(path, "关系导入世界")
        rels = self.manager.list_relationships(imported)
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["description"], "从小认识")
        self.assertEqual(rels[0]["strength"], 80)


if __name__ == "__main__":
    unittest.main()
