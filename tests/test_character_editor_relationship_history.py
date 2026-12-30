import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from characters.character_manager import CharacterManager
from core.database import Database
from ui.character_editor import CharacterEditor


class CharacterEditorRelationshipHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.manager = CharacterManager(self.db)
        self.character_id = self.manager.create(
            self.world_id, "艾琳", dynamic={"affection": 10}
        )

    def test_editor_shows_change_and_linked_story_event(self):
        event_id = "event_history_ui_test"
        with self.db.connect() as connection:
            connection.execute(
                "INSERT INTO world_events(event_id,world_id,event_json,created_at) VALUES(?,?,?,?)",
                (
                    event_id,
                    self.world_id,
                    json.dumps({"time": "第1天傍晚", "summary": "艾琳收到玩家赠送的信件"}, ensure_ascii=False),
                    "2026-12-30T12:00:00",
                ),
            )
        self.manager.apply_analysis_update(
            self.world_id, self.character_id,
            patch={"affection_delta": 5},
            source_event_ids=[event_id],
        )
        character = next(
            item for item in self.manager.list_world(self.world_id)
            if item["character_id"] == self.character_id
        )
        editor = CharacterEditor(self.db, self.world_id, character)
        self.addCleanup(editor.close)
        history = editor.relationship_history.toPlainText()
        self.assertIn("好感度", history)
        self.assertIn("10  →  15", history)
        self.assertIn("AI 自动更新", history)
        self.assertIn("艾琳收到玩家赠送的信件", history)


if __name__ == "__main__":
    unittest.main()