import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.database import Database
from ui.lore_dialog import LoreDialog


class _Signal:
    def connect(self, callback):
        self.callback = callback


class _FakeDraftWorker:
    instances = []

    def __init__(self, *args):
        self.done = _Signal()
        self.failed = _Signal()
        self.finished = _Signal()
        self.running = False
        self.start_count = 0
        self.instances.append(self)

    def start(self):
        self.running = True
        self.start_count += 1

    def isRunning(self):
        return self.running


class LoreDialogWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.db.save_model_config({
            "display_name": "测试模型", "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:9931/v1", "model_id": "test-model",
            "enabled": True, "is_default": True, "temperature": 0.7,
            "max_output_tokens": 1024, "context_window": 4096,
        })
        _FakeDraftWorker.instances = []

    def test_lore_assist_restores_button_when_worker_start_fails(self):
        class _FailingWorker(_FakeDraftWorker):
            def start(self):
                raise RuntimeError("thread unavailable")

        dialog = LoreDialog(self.db, self.world_id)
        self.addCleanup(dialog.close)
        with patch("ui.lore_dialog.QInputDialog.getText", return_value=("主题", True)), \
             patch("ui.lore_dialog.SecretStore.get_secret", return_value=""), \
             patch("ui.lore_dialog.LoreDraftWorker", _FailingWorker), \
             patch("ui.lore_dialog.QMessageBox.warning"):
            dialog.ai_assist()

        self.assertTrue(dialog.assist_button.isEnabled())
        self.assertEqual(dialog.assist_button.text(), "AI 辅助创作")
        self.assertIsNone(dialog.worker)

    def test_lore_assist_prevents_multiple_concurrent_workers(self):
        dialog = LoreDialog(self.db, self.world_id)
        self.addCleanup(dialog.close)
        with patch("ui.lore_dialog.QInputDialog.getText", return_value=("主题", True)), \
             patch("ui.lore_dialog.SecretStore.get_secret", return_value=""), \
             patch("ui.lore_dialog.LoreDraftWorker", _FakeDraftWorker):
            dialog.ai_assist()
            dialog.ai_assist()
        self.assertEqual(len(_FakeDraftWorker.instances), 1)
        self.assertEqual(_FakeDraftWorker.instances[0].start_count, 1)
        self.assertFalse(dialog.assist_button.isEnabled())
        _FakeDraftWorker.instances[0].running = False
        dialog.on_assist_done("生成的世界观内容")
        self.assertFalse(dialog.assist_button.isEnabled())
        _FakeDraftWorker.instances[0].finished.callback()
        self.assertTrue(dialog.assist_button.isEnabled())
        self.assertEqual(dialog.content.toPlainText(), "生成的世界观内容")


if __name__ == "__main__":
    unittest.main()
