import json
import tempfile
import unittest
from pathlib import Path

from characters.character_manager import CharacterManager
from core.backup_manager import BackupManager
from core.database import Database
from core.world_manager import WorldStateManager


class CharacterCognitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)
        self.a = self.manager.create(self.world_id, "角色A")
        self.b = self.manager.create(self.world_id, "角色B")
        self.c = self.manager.create(self.world_id, "角色C")

    def test_new_characters_appear_as_unknown_without_creating_shared_knowledge(self):
        a_view = self.manager.list_character_cognitions(self.world_id, self.a)
        self.assertEqual({row["target_name"] for row in a_view}, {"角色B", "角色C"})
        self.assertTrue(all(row["awareness"] == "unknown" for row in a_view))
        self.assertTrue(all(not row["has_record"] for row in a_view))

    def test_knowledge_is_directional_and_tracks_source(self):
        event_id = WorldStateManager(self.db).create_event(
            self.world_id, {"summary": "玩家向角色C介绍角色A", "participants": [self.c]}
        )
        self.manager.update_character_cognition(
            self.world_id, self.c, self.a,
            awareness="heard_of",
            impression="听说角色A熟悉庄园旧事",
            known_facts=[{
                "content": "角色A住在庄园内",
                "source": "player_told",
                "confidence": 0.95,
            }],
            beliefs=[{
                "content": "角色A可能知道地下室的秘密",
                "source": "inference",
                "confidence": 0.35,
            }],
            source="auto",
            confidence=0.95,
            source_event_ids=[event_id],
        )
        c_view = {row["target_character_id"]: row
                  for row in self.manager.list_character_cognitions(self.world_id, self.c)}
        a_view = {row["target_character_id"]: row
                  for row in self.manager.list_character_cognitions(self.world_id, self.a)}
        self.assertEqual(c_view[self.a]["awareness"], "heard_of")
        self.assertEqual(c_view[self.a]["known_facts"][0]["source"], "player_told")
        self.assertEqual(c_view[self.a]["beliefs"][0]["source"], "inference")
        self.assertEqual(c_view[self.a]["source_event_ids"], [event_id])
        self.assertEqual(a_view[self.c]["awareness"], "unknown")
        self.assertFalse(a_view[self.c]["has_record"])

    def test_manual_cognition_is_not_overwritten_by_auto_analysis(self):
        self.manager.update_character_cognition(
            self.world_id, self.a, self.b,
            awareness="acquainted", impression="玩家确认两人相识",
            source="manual", confidence=1.0,
        )
        changed = self.manager.update_character_cognition(
            self.world_id, self.a, self.b,
            awareness="heard_of", impression="AI猜测",
            source="auto", confidence=0.4,
        )
        self.assertFalse(changed)
        item = next(row for row in self.manager.list_character_cognitions(self.world_id, self.a)
                    if row["target_character_id"] == self.b)
        self.assertEqual(item["awareness"], "acquainted")
        self.assertEqual(item["impression"], "玩家确认两人相识")

    def test_explicitly_corrected_belief_is_retained_as_corrected(self):
        self.manager.update_character_cognition(
            self.world_id, self.a, self.b, awareness="acquainted",
            beliefs=[{"content": "角色B是城堡的主人", "source": "rumor",
                      "confidence": 0.9, "status": "current"}],
            source="auto", confidence=0.8,
        )
        self.manager.update_character_cognition(
            self.world_id, self.a, self.b,
            beliefs=[{"content": "角色B是城堡的主人", "source": "direct_observation",
                      "confidence": 0.1, "status": "corrected"}],
            source="auto", confidence=0.8,
        )
        record = next(row for row in self.manager.list_character_cognitions(self.world_id, self.a)
                      if row["target_character_id"] == self.b)
        belief = record["beliefs"][0]
        self.assertEqual(belief["content"], "角色B是城堡的主人")
        self.assertEqual(belief["status"], "corrected")

    def test_analyzer_updates_only_observer_direction_and_corrects_old_beliefs(self):
        old_belief = "角色A是地下室仪式的主持者"
        self.manager.update_character_cognition(
            self.world_id, self.c, self.a, awareness="heard_of",
            beliefs=[{"content": old_belief, "source": "rumor",
                      "confidence": 0.9, "status": "current"}],
            source="auto", confidence=0.8,
        )

        class FakeAPI:
            known_cognition = None

            def chat(self, *args, **kwargs):
                self.known_cognition = json.loads(args[1][-1]["content"]).get("known_cognition")
                return json.dumps({
                    "characters": [],
                    "relationships": [],
                    "world_state_patch": {},
                    "events": [{
                        "time": "第1日", "location": "未知",
                        "participants": ["角色C"],
                        "summary": "玩家通过信件向角色C介绍角色A",
                        "result": "角色C听说角色A",
                        "state_changes": [], "unresolved_hooks": [],
                    }],
                    "character_updates": [],
                    "cognition_updates": [{
                        "observer": "角色C", "target": "角色A",
                        "awareness": "heard_of",
                        "impression": "角色C从玩家的信件中听说角色A",
                        "known_facts": [{
                            "content": "角色A居住在庄园",
                            "source": "player_told", "confidence": 0.95,
                        }],
                        "beliefs": [{
                            "content": old_belief, "source": "rumor",
                            "confidence": 0.1, "status": "corrected",
                        }],
                        "confidence": 0.95,
                    }],
                }, ensure_ascii=False)
        from ai.world_analyzer import WorldAnalyzer
        api = FakeAPI()
        WorldAnalyzer(self.db, api, {"model_id": "fake"}).analyze(
            self.world_id, "玩家写信告诉角色C有关角色A的事情，并澄清旧传闻不正确"
        )
        self.assertTrue(api.known_cognition)
        self.assertEqual(api.known_cognition[0]["observer"], "角色C")
        self.assertEqual(api.known_cognition[0]["beliefs"][0]["content"], old_belief)
        c_view = {
            row["target_character_id"]: row
            for row in self.manager.list_character_cognitions(self.world_id, self.c)
        }
        a_view = {
            row["target_character_id"]: row
            for row in self.manager.list_character_cognitions(self.world_id, self.a)
        }
        self.assertEqual(c_view[self.a]["awareness"], "heard_of")
        self.assertEqual(c_view[self.a]["beliefs"][0]["status"], "corrected")
        self.assertEqual(a_view[self.c]["awareness"], "unknown")

    def test_cognition_is_world_scoped_and_duplicate_merge_preserves_direction(self):
        self.manager.update_character_cognition(
            self.world_id, self.c, self.a, awareness="met",
            known_facts=["曾在温室见过角色A"], source="auto", confidence=0.8,
        )
        other_world = self.db.create_world("另一个世界", activate=False)
        with self.assertRaises(ValueError):
            self.manager.list_character_cognitions(other_world, self.c)
        duplicate = self.manager.create(self.world_id, "角色C（重复）")
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "大厅",
            "scene_location": "大厅",
            "scene_participant_ids": [duplicate, self.b],
        })
        self.manager.update_character_cognition(
            self.world_id, duplicate, self.b, awareness="heard_of",
            known_facts=["听说角色B是管家"], source="auto", confidence=0.7,
        )
        self.manager.merge(self.world_id, self.c, duplicate)
        merged = {row["target_character_id"]: row
                  for row in self.manager.list_character_cognitions(self.world_id, self.c)}
        self.assertEqual(merged[self.b]["awareness"], "heard_of")
        merged_state = WorldStateManager(self.db).get_state(self.world_id)
        self.assertIn(self.c, merged_state["scene_participant_ids"])
        self.assertNotIn(duplicate, merged_state["scene_participant_ids"])

    def test_world_export_import_preserves_cognition_and_relationship_history(self):
        event_id = WorldStateManager(self.db).create_event(
            self.world_id, {"time": "第1日", "location": "大厅",
                            "summary": "角色A与角色B交换情报", "participants": [self.a, self.b]}
        )
        self.manager.set_relationship(
            self.world_id, self.a, self.b, "盟友", "共同保守秘密", 40,
            source="auto", source_event_ids=[event_id],
        )
        self.manager.update_character_cognition(
            self.world_id, self.b, self.a, awareness="acquainted",
            known_facts=[{"content": "角色A曾帮助自己", "source": "direct_observation",
                          "confidence": 1.0}],
            source="auto", confidence=1.0, source_event_ids=[event_id],
        )
        WorldStateManager(self.db).save_state(self.world_id, {
            "current_location": "大厅",
            "scene_location": "大厅",
            "scene_participant_ids": [self.a, self.b],
        })
        export_path = Path(self.temp.name) / "world.json"
        backup = BackupManager(self.db)
        backup.export_world(self.world_id, export_path)
        imported_world = backup.import_world(export_path, "认知导入测试")
        imported = {item["canonical_name"]: item["character_id"]
                    for item in self.manager.list_world(imported_world)}
        imported_state = WorldStateManager(self.db).get_state(imported_world)
        self.assertEqual(
            set(imported_state["scene_participant_ids"]),
            {imported["角色A"], imported["角色B"]},
        )
        cognition = {
            row["target_character_id"]: row
            for row in self.manager.list_character_cognitions(imported_world, imported["角色B"])
        }[imported["角色A"]]
        self.assertEqual(cognition["awareness"], "acquainted")
        self.assertEqual(cognition["known_facts"][0]["content"], "角色A曾帮助自己")
        self.assertTrue(cognition["source_event_ids"])
        with self.db.connect() as connection:
            self.assertTrue(connection.execute(
                "SELECT 1 FROM world_events WHERE world_id=? AND event_id=?",
                (imported_world, cognition["source_event_ids"][0]),
            ).fetchone())
        history = self.manager.list_relationship_history(imported_world, imported["角色A"])
        self.assertTrue(history)
        self.assertTrue(all(item["source_event_ids"] for item in history))


if __name__ == "__main__":
    unittest.main()
