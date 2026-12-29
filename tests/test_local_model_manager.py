import tempfile
import unittest
from pathlib import Path
from core.database import Database
from ai.local_model_manager import default_model_directory, model_directory, set_model_directory, scan_gguf_models

class LocalModelLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = Database(self.root / "worldsystem.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_model_directory_is_created(self):
        from unittest.mock import patch
        with patch("ai.local_model_manager.APP_DIR", self.root):
            path = default_model_directory()
        self.assertTrue(path.is_dir())
        self.assertEqual(path, self.root / "models")

    def test_player_selected_directory_is_persisted(self):
        selected = self.root / "my-models"
        selected.mkdir()
        saved = set_model_directory(self.db, str(selected))
        self.assertEqual(model_directory(self.db), saved)
        self.assertEqual(self.db.get_setting("local_model_directory"), str(saved))

    def test_scan_finds_gguf_recursively_and_reports_size(self):
        folder = self.root / "models"
        nested = folder / "Qwen"
        nested.mkdir(parents=True)
        (nested / "Qwen-test.gguf").write_bytes(b"123456")
        (nested / "mmproj-Qwen.gguf").write_bytes(b"vision")
        (nested / "Qwen-test-00001-of-00002.gguf").write_bytes(b"part1")
        (nested / "Qwen-test-00002-of-00002.gguf").write_bytes(b"part2")
        (folder / "readme.txt").write_text("not a model", encoding="utf-8")
        models = scan_gguf_models(folder)
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["name"], "Qwen-test")
        self.assertEqual(models[0]["size"], 6)
        self.assertTrue(models[0]["path"].endswith("Qwen-test.gguf"))

    def test_invalid_selected_directory_is_rejected(self):
        with self.assertRaises(ValueError):
            set_model_directory(self.db, str(self.root / "missing"))

if __name__ == "__main__":
    unittest.main()
