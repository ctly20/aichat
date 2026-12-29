"""Application crash logging for supportable Windows desktop failures."""
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core.database import APP_DIR


def install_crash_logging(log_dir=None):
    directory = Path(log_dir) if log_dir else APP_DIR / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "worldsystem.log"

    logger = logging.getLogger("worldsystem")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(getattr(handler, "baseFilename", None) == str(log_path.resolve())
               for handler in logger.handlers):
        handler = RotatingFileHandler(
            log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        ))
        logger.addHandler(handler)

    def handle_exception(exc_type, exc_value, traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, traceback)
            return
        logger.critical(
            "未处理的程序异常",
            exc_info=(exc_type, exc_value, traceback),
        )
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None,
                    "世界系统发生错误",
                    "程序遇到了未处理的错误。详细记录已保存到：\n"
                    + str(log_path),
                )
        except Exception:
            # Logging must never cause a second crash.
            pass
        sys.__excepthook__(exc_type, exc_value, traceback)

    sys.excepthook = handle_exception
    logger.info("世界系统启动日志已初始化")
    return log_path
