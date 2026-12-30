import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QTabWidget

from characters.character_manager import CharacterManager
from core.database import Database
from ui.character_editor import CharacterEditor
from ui.relationship_graph_dialog import RelationshipGraphDialog


class CharacterCognitionUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)
        self.a = self.manager.create(self.world_id, "艾琳")
        self.b = self.manager.create(self.world_id, "管家")

    def test_character_editor_has_two_tabs_and_lists_each_other(self):
        character = next(item for item in self.manager.list_world(self.world_id)
                         if item["character_id"] == self.a)
        editor = CharacterEditor(self.db, self.world_id, character)
        self.addCleanup(editor.close)
        tabs = editor.findChild(QTabWidget)
        self.assertIsNotNone(tabs)
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["角色简介", "对其他 NPC 的认知"])
        self.assertEqual(editor.cognition_list.count(), 1)
        self.assertIn("管家", editor.cognition_list.item(0).text())
        self.assertIn("陌生人", editor.cognition_status.text())

        self.manager.create(self.world_id, "新角色C")
        editor._load_cognition_list()
        self.assertEqual(editor.cognition_list.count(), 2)

    def test_character_editor_ignores_malformed_plugin_profile_data(self):
        from plugins.plugin_manager import PluginManager

        plugin_id = PluginManager(self.db).create_character_card(
            "艾琳", {"character_name": "艾琳", "personality_profiles": ["默认"]}
        )
        PluginManager(self.db).install_to_world(self.world_id, plugin_id)
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE plugins SET definition_json=? WHERE plugin_id=?",
                ('{"personality_profiles":[1,{},null]}', plugin_id),
            )
        character = next(
            item for item in self.manager.list_world(self.world_id)
            if item["character_id"] == self.a
        )
        editor = CharacterEditor(self.db, self.world_id, character)
        self.addCleanup(editor.close)
        self.assertGreater(editor.stage.count(), 0)
        self.assertEqual(editor.stage.currentText(), "默认")

    def test_relationship_graph_refreshes_automatically_while_visible(self):
        graph = RelationshipGraphDialog(self.db, self.world_id)
        self.addCleanup(graph.close)
        graph.show()
        self.app.processEvents()
        self.assertTrue(graph._refresh_timer.isActive())
        self.assertFalse(graph.isModal())
        graph.hide()
        self.app.processEvents()
        self.assertFalse(graph._refresh_timer.isActive())

    def test_relationship_graph_builds_nodes_and_edges(self):
        self.manager.set_relationship(self.world_id, self.a, self.b, "朋友", "共同守密", 55)
        self.manager.update_character_cognition(
            self.world_id, self.b, self.a, awareness="heard_of", source="auto", confidence=0.6,
        )
        graph = RelationshipGraphDialog(self.db, self.world_id)
        self.addCleanup(graph.close)
        self.assertGreaterEqual(len(graph.scene.items()), 4)
        graph.refresh()
        self.assertGreaterEqual(len(graph.scene.items()), 4)


if __name__ == "__main__":
    unittest.main()
