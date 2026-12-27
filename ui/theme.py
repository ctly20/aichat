DARK = """
QWidget { background: #171a20; color: #e8eaf0; font-size: 13px; }
QLineEdit, QTextEdit, QListWidget {
    background: #222731; color: #e8eaf0; border: 1px solid #3a414d;
    border-radius: 7px; padding: 7px;
}
QPushButton {
    background: #303947; color: #f2f4f8; border: 1px solid #465264;
    border-radius: 7px; padding: 7px 12px;
}
QPushButton:hover { background: #3b485a; }
QPushButton:pressed { background: #263140; }
QListWidget::item { padding: 8px; border-radius: 5px; }
QListWidget::item:selected { background: #34516e; }
QLabel#muted { color: #a8b0bd; }
QFrame#panel { background: #1d222b; border: 1px solid #303744; border-radius: 9px; }
"""
LIGHT = """
QWidget { background: #f4f6f9; color: #202631; font-size: 13px; }
QLineEdit, QTextEdit, QListWidget {
    background: #ffffff; color: #202631; border: 1px solid #d5dbe4;
    border-radius: 7px; padding: 7px;
}
QPushButton {
    background: #e8edf4; color: #202631; border: 1px solid #cbd3df;
    border-radius: 7px; padding: 7px 12px;
}
QPushButton:hover { background: #dce5f0; }
QPushButton:pressed { background: #cfd9e6; }
QListWidget::item { padding: 8px; border-radius: 5px; }
QListWidget::item:selected { background: #d5e6fa; }
QLabel#muted { color: #687386; }
QFrame#panel { background: #ffffff; border: 1px solid #dce1e8; border-radius: 9px; }
"""
