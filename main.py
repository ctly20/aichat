import sys
from core.crash_reporter import install_crash_logging


def main():
    install_crash_logging()
    from PySide6.QtWidgets import QApplication
    from core.database import Database
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("世界系统")
    db = Database()
    window = MainWindow(db)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
