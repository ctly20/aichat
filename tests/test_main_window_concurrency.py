import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.database import Database
from ui.main_window import MainWindow


class _Signal:
    def connect(self, callback):
        self.callback = callback


class _IdleWorker:
    def __init__(self, *args):
        self.succeeded = _Signal()
        self.analysis_finished = _Signal()
        self.analysis_warning = _Signal()
        self.failed = _Signal()

    def start(self):
        pass

    def isRunning(self):
        return False


class MainWindowConcurrencyTests(unittest.TestCase):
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
            "base_url": "http://127.0.0.1:9999/v1", "model_id": "test-model",
            "enabled": True, "is_default": True, "temperature": 0.8,
            "max_output_tokens": 512, "context_window": 2048,
        })

    def test_model_selector_is_locked_during_chat_and_restored_after_completion(self):
        window = MainWindow(self.db)
        self.addCleanup(window.close)
        window.message_input.setText("测试输入")
        with patch("ui.main_window.ChatWorker", _IdleWorker):
            window.send_message()
        self.assertFalse(window.model_selector.isEnabled())
        window.on_analysis_finished(self.world_id)
        self.assertTrue(window.model_selector.isEnabled())


if __name__ == "__main__":
    unittest.main()
