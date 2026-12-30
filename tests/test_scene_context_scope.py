import tempfile
import unittest
from pathlib import Path

from characters.character_manager import CharacterManager
from core.context_builder import ContextBuilder, _resolve_scene_scope
from core.database import Database
from core.world_manager import WorldStateManager
from ai.world_analyzer import WorldAnalyzer


class SceneContextScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)
        self.a = self.manager.create(
            self.world_id, "当前在场角色", {"name": "当前在场角色", "identity": "女主角"},
            {"current_location": "大厅", "current_intention": "查看壁画"},
        )
        self.b = self.manager.create(
            self.world_id, "同场角色", {"name": "同场角色", "identity": "管家"},
            {"current_location": "大厅", "current_intention": "整理桌面"},
        )
        self.c = self.manager.create(
            self.world_id, "远处角色", {"name": "远处角色", "identity": "父亲"},
            {"current_location": "地下室", "current_intention": "整理仪式物品"},
        )

    def test_context_only_includes_current_scene_participants(self):
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "大厅",
            "scene_location": "大厅",
            "current_scene": "大厅内",
            "scene_participant_ids": [self.a, self.b, self.c],
        })
        packet = ContextBuilder(self.db).build(self.world_id, 8192, 1024, memory_query="查看大厅壁画")
        sections = packet["sections"]
        self.assertIn("当前在场角色", sections["character_state"])
        self.assertIn("同场角色", sections["character_state"])
        self.assertNotIn("远处角色", sections["character_state"])
        self.assertIn("当前在场角色", sections["scene_presence"])
        self.assertNotIn("远处角色", sections["scene_presence"])
        self.assertEqual(packet["usage"]["selection"]["off_scene_characters_excluded"], 1)

    def test_unknown_scene_does_not_fall_back_to_every_character(self):
        location, participants = _resolve_scene_scope(
            self.manager.list_world(self.world_id),
            {"current_location": "未知", "scene_location": "未知",
             "scene_participant_ids": [], "current_scene": "初始场景"},
            [],
        )
        self.assertEqual(participants, set())

    def test_mentioned_off_scene_npc_is_reference_only(self):
        packet = ContextBuilder(self.db).build(
            self.world_id, 8192, 1024, memory_query="我想起远处角色曾经说过的话"
        )
        sections = packet["sections"]
        self.assertIn("远处角色", sections["off_scene_character_references"])
        self.assertNotIn("远处角色", sections["scene_presence"])
        self.assertNotIn("远处角色", sections["character_state"])
        self.assertEqual(packet["usage"]["selection"]["off_scene_references"], 1)


    def test_context_builder_skips_non_object_event_and_plugin_records(self):
        from plugins.plugin_manager import PluginManager

        with self.db.connect() as connection:
            connection.execute(
                "INSERT INTO world_events(event_id,world_id,event_json,compressed,created_at) "
                "VALUES(?,?,?,?,?)",
                ("non-object-event", self.world_id, "[]", 0, "2026-01-01T00:00:00+00:00"),
            )
        manager = PluginManager(self.db)
        plugin_id = manager.create_character_card(
            "当前在场角色", {"character_name": "当前在场角色", "personality_profiles": ["默认"]}
        )
        manager.install_to_world(self.world_id, plugin_id)
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE plugins SET definition_json=? WHERE plugin_id=?",
                ("[]", plugin_id),
            )
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "未知", "scene_location": "未知",
            "scene_participant_ids": [],
        })
        packet = ContextBuilder(self.db).build(
            self.world_id, 8192, 1024, memory_query="无关内容"
        )
        self.assertIn("character_state", packet["sections"])
        self.assertEqual(packet["sections"]["plugin_personality"], "[]")
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE plugins SET definition_json=? WHERE plugin_id=?",
                ('{"character_name":"当前在场角色","profile_definitions":[]}', plugin_id),
            )
            connection.execute(
                "UPDATE world_characters SET dynamic_json=? WHERE world_id=? AND character_id=?",
                ('{"current_personality_stage":{"invalid":"object"}}', self.world_id, self.a),
            )
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "大厅", "scene_location": "大厅",
            "scene_participant_ids": [self.a],
        })
        packet = ContextBuilder(self.db).build(
            self.world_id, 8192, 1024, memory_query="无关内容"
        )
        self.assertIn('"profile_definition": {}', packet["sections"]["plugin_personality"])

    def test_analyzer_accumulates_participants_from_multiple_events_in_same_scene(self):
        class FakeAPI:
            def chat(self, *args, **kwargs):
                import json
                return json.dumps({
                    "characters": [],
                    "world_state_patch": {"current_location": "大厅"},
                    "events": [
                        {"location": "大厅", "participants": ["当前在场角色"],
                         "summary": "主角查看壁画", "result": "发现痕迹", "state_changes": []},
                        {"location": "大厅", "participants": ["同场角色"],
                         "summary": "管家走近", "result": "加入交谈", "state_changes": []}
                    ],
                    "character_updates": []
                }, ensure_ascii=False)

        WorldAnalyzer(self.db, FakeAPI(), {"model_id": "fake"}).analyze(
            self.world_id, "user: 我查看壁画，管家走近。"
        )
        state = WorldStateManager(self.db).get_state(self.world_id)
        self.assertEqual(set(state["scene_participant_ids"]), {self.a, self.b})
        self.assertEqual(state["scene_location"], "大厅")

    def test_scene_change_drops_stale_participants_and_uses_new_location(self):
        location, participants = _resolve_scene_scope(
            self.manager.list_world(self.world_id),
            {"current_location": "大厅", "scene_location": "地下室",
             "scene_participant_ids": [self.a, self.b, self.c]},
            [],
        )
        self.assertEqual(participants, {self.a, self.b})
        self.assertEqual(location, "大厅")


if __name__ == "__main__":
    unittest.main()
