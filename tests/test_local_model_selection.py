import tempfile
import unittest
from pathlib import Path

from ui.model_dialog import validate_local_model_selection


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


if __name__ == "__main__":
    unittest.main()
