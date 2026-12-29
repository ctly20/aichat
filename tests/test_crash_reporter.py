import logging
import sys
import tempfile
import unittest
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core.crash_reporter import install_crash_logging


class CrashReporterTests(unittest.TestCase):
    def test_initializes_rotating_utf8_log_and_hook(self):
        original_hook = sys.excepthook
        logger = logging.getLogger("worldsystem")
        added_handlers = []
        temporary_directory = tempfile.TemporaryDirectory()
        try:
            path = install_crash_logging(temporary_directory.name)
            self.assertTrue(path.parent.is_dir())
            self.assertEqual(path.name, "worldsystem.log")
            matching = [
                handler for handler in logger.handlers
                if isinstance(handler, RotatingFileHandler)
                and Path(handler.baseFilename).resolve() == path.resolve()
            ]
            self.assertTrue(matching, "未找到本次测试创建的轮转日志处理器")
            added_handlers = matching
            self.assertIsNot(sys.excepthook, original_hook)
            logger.info("测试日志")
            for handler in matching:
                handler.flush()
            self.assertIn("测试日志", path.read_text(encoding="utf-8"))
        finally:
            sys.excepthook = original_hook
            for handler in added_handlers:
                logger.removeHandler(handler)
                handler.flush()
                handler.close()
            # On Windows the temporary directory must outlive the log file handle.
            temporary_directory.cleanup()


if __name__ == "__main__":
    unittest.main()
