import tempfile
import unittest
from pathlib import Path

from ui.model_dialog import recover_local_model_selection, validate_local_model_selection


class LocalModelSelectionTests(unittest.TestCase):
    def test_external_mode_clears_local_gguf_path(self):
        self.assertEqual(
            validate_local_model_selection("model-alias", "missing.gguf", "external"),
            "",
        )

    def test_missing_gguf_path_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "已不存在"):
            validate_local_model_selection("model", "missing.gguf", "managed")

    def test_mismatched_model_id_and_gguf_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "actual.gguf"
            path.write_bytes(b"GGUF")
            with self.assertRaisesRegex(ValueError, "不一致"):
                validate_local_model_selection("different", str(path), "managed")

    def test_matching_gguf_path_is_normalized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.gguf"
            path.write_bytes(b"GGUF")
            self.assertEqual(
                validate_local_model_selection("model", str(path), "managed"),
                str(path.resolve()),
            )


    def test_missing_saved_path_recovers_unique_matching_library_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Qwen3.5-4B-4bit.gguf"
            path.write_bytes(b"GGUF")
            available = [{"name": path.stem, "path": str(path)}]
            recovered = recover_local_model_selection(
                "Qwen3.5-4B-4bit", r"F:\\old-models\\Qwen3.5-4B-4bit.gguf", available
            )
            self.assertEqual(recovered, str(path.resolve()))
            self.assertEqual(
                validate_local_model_selection("Qwen3.5-4B-4bit", recovered, "managed"),
                str(path.resolve()),
            )

    def test_missing_path_is_not_guessed_when_duplicate_model_files_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "one" / "model.gguf"
            second = Path(directory) / "two" / "model.gguf"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            available = [{"path": str(first)}, {"path": str(second)}]
            self.assertEqual(
                recover_local_model_selection("model", None, available),
                "",
            )


if __name__ == "__main__":
    unittest.main()
