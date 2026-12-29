import logging
import sys
import tempfile
import unittest
from pathlib import Path

from core.crash_reporter import install_crash_logging


class CrashReporterTests(unittest.TestCase):
    def test_initializes_rotating_utf8_log_and_hook(self):
        original_hook = sys.excepthook
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = install_crash_logging(folder)
                self.assertTrue(path.parent.is_dir())
                self.assertEqual(path.name, "worldsystem.log")
                logger = logging.getLogger("worldsystem")
                self.assertTrue(any(
                    getattr(handler, "baseFilename", None) == str(Path(path).resolve())
                    for handler in logger.handlers
                ))
                self.assertIsNot(sys.excepthook, original_hook)
                logger.info("测试日志")
                for handler in logger.handlers:
                    handler.flush()
                self.assertIn("测试日志", path.read_text(encoding="utf-8"))
        finally:
            sys.excepthook = original_hook


if __name__ == "__main__":
    unittest.main()
