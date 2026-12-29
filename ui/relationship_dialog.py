from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QComboBox,QLineEdit,QTextEdit,
    QSpinBox,QPushButton,QHBoxLayout,QListWidget,QMessageBox)
from characters.character_manager import CharacterManager


class RelationshipDialog(QDialog):
    def __init__(self, db, world_id, character, parent=None):
        super().__init__(parent)
        self.db, self.world_id, self.character = db, world_id, character
        self.manager = CharacterManager(db)
        self.setWindowTitle("人物关系管理 · " + character["canonical_name"])
        self.resize(620, 520)
        root = QVBoxLayout(self)
        self.items = QListWidget()
        root.addWidget(self.items, 1)
        form = QFormLayout()
        self.target = QComboBox()
        for item in self.manager.list_world(world_id):
            if item["character_id"] != character["character_id"]:
                self.target.addItem(item["canonical_name"], item["character_id"])
        self.kind = QLineEdit("朋友")
        self.description = QTextEdit()
        self.description.setMaximumHeight(72)
        self.strength = QSpinBox()
        self.strength.setRange(-100, 100)
        form.addRow("关系对象", self.target)
        form.addRow("关系类型", self.kind)
        form.addRow("关系描述", self.description)
        form.addRow("关系倾向（-100～100）", self.strength)
        root.addLayout(form)
        buttons = QHBoxLayout()
        add = QPushButton("保存/更新关系")
        delete = QPushButton("删除选中关系")
        close = QPushButton("关闭")
        add.clicked.connect(self.save_relation)
        delete.clicked.connect(self.delete_relation)
        close.clicked.connect(self.accept)
        buttons.addWidget(add); buttons.addWidget(delete); buttons.addStretch(1); buttons.addWidget(close)
        root.addLayout(buttons)
        self.refresh()

    def refresh(self):
        self.items.clear()
        for relation in self.manager.list_relationships(self.world_id, self.character["character_id"]):
            if relation["from_character_id"] == self.character["character_id"]:
                direction = "→ " + relation["to_name"]
            else:
                direction = "← " + relation["from_name"]
            self.items.addItem(f'{direction} · {relation["relation_type"]} · {relation["strength"]} · {relation["description"]}')
            self.items.item(self.items.count()-1).setData(256, relation["relationship_id"])

    def save_relation(self):
        target_id = self.target.currentData()
        if not target_id:
            QMessageBox.information(self, "无法保存", "当前世界没有其他角色可建立关系。")
            return
        try:
            self.manager.set_relationship(self.world_id, self.character["character_id"], target_id,
                self.kind.text(), self.description.toPlainText(), self.strength.value())
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def delete_relation(self):
        item = self.items.currentItem()
        if not item:
            return
        if QMessageBox.question(self, "确认删除", "删除选中的人物关系？") != QMessageBox.Yes:
            return
        self.manager.delete_relationship(self.world_id, item.data(256))
        self.refresh()
