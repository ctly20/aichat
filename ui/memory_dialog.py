import json
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QTextEdit, QPushButton, QMessageBox, QInputDialog, QLineEdit,
    QComboBox, QSpinBox, QCheckBox, QFormLayout)
from memory.long_term_memory import LongTermMemory

class MemoryEditDialog(QDialog):
    def __init__(self, memory=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑长期记忆" if memory else "新增长期记忆")
        self.resize(560, 420)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit(memory.get("title", "") if memory else "")
        self.category = QComboBox()
        self.category.addItem("重要事件", "event")
        for label, value in [("人物关系", "relationship"), ("承诺约定", "promise"),
                             ("秘密", "secret"), ("线索", "clue"), ("玩家偏好", "preference"),
                             ("长期目标", "goal"), ("重要物品", "item"), ("世界事实", "world_fact")]:
            self.category.addItem(label, value)
        self.content = QTextEdit(memory.get("content", "") if memory else "")
        self.importance = QSpinBox(); self.importance.setRange(1, 10); self.importance.setValue(memory.get("importance", 5) if memory else 5)
        self.pinned = QCheckBox("永久保留，不参与自动归档"); self.pinned.setChecked(memory.get("pinned", False) if memory else False)
        self.tags = QLineEdit("，".join(memory.get("tags", [])) if memory else "")
        if memory:
            idx = self.category.findData(memory.get("category", "event"))
            if idx >= 0: self.category.setCurrentIndex(idx)
        form.addRow("标题", self.title)
        form.addRow("类型", self.category)
        form.addRow("内容", self.content)
        form.addRow("重要度", self.importance)
        form.addRow("标签（用逗号分隔）", self.tags)
        form.addRow("", self.pinned)
        root.addLayout(form)
        buttons = QHBoxLayout(); buttons.addStretch(1)
        cancel = QPushButton("取消"); cancel.clicked.connect(self.reject)
        save = QPushButton("保存"); save.clicked.connect(self.accept)
        buttons.addWidget(cancel); buttons.addWidget(save); root.addLayout(buttons)

    def data(self):
        return {"title": self.title.text().strip(), "category": self.category.currentData(),
                "content": self.content.toPlainText().strip(), "importance": self.importance.value(),
                "pinned": self.pinned.isChecked(),
                "tags": [x.strip() for x in self.tags.text().replace("，", ",").split(",") if x.strip()]}

class MemoryDialog(QDialog):
    def __init__(self, db, world_id, parent=None):
        super().__init__(parent)
        self.db, self.world_id = db, world_id
        self.manager = LongTermMemory(db)
        self.setWindowTitle("当前世界 · 长期记忆")
        self.resize(900, 620)
        root = QVBoxLayout(self)
        self.search = QLineEdit(); self.search.setPlaceholderText("搜索记忆标题、内容或标签……")
        self.search.textChanged.connect(self.refresh); root.addWidget(self.search)
        self.items = QListWidget(); self.items.currentItemChanged.connect(self.show_detail)
        root.addWidget(self.items, 1)
        self.detail = QTextEdit(); self.detail.setReadOnly(True); self.detail.setMaximumHeight(150)
        root.addWidget(self.detail)
        row = QHBoxLayout()
        self.add_btn = QPushButton("新增记忆"); self.add_btn.clicked.connect(self.add_memory)
        self.edit_btn = QPushButton("编辑"); self.edit_btn.clicked.connect(self.edit_memory)
        self.pin_btn = QPushButton("置顶 / 取消置顶"); self.pin_btn.clicked.connect(self.toggle_pin)
        self.archive_btn = QPushButton("归档 / 恢复"); self.archive_btn.clicked.connect(self.toggle_archive)
        self.delete_btn = QPushButton("删除"); self.delete_btn.clicked.connect(self.delete_memory)
        for button in (self.add_btn, self.edit_btn, self.pin_btn, self.archive_btn, self.delete_btn): row.addWidget(button)
        root.addLayout(row)
        self.refresh()

    def selected(self):
        item = self.items.currentItem()
        return item.data(Qt.UserRole) if item else None

    def refresh(self):
        selected = self.selected()
        self.items.clear()
        for memory in self.manager.list(self.world_id, include_archived=True, query=self.search.text()):
            label = ("★ " if memory["pinned"] else "") + ("[已归档] " if not memory["active"] else "")
            label += f"[{memory['importance']}/10] {memory['title']}"
            item = QListWidgetItem(label); item.setData(Qt.UserRole, memory); self.items.addItem(item)
            if selected and memory["memory_id"] == selected["memory_id"]: self.items.setCurrentItem(item)

    def show_detail(self, item, previous=None):
        memory = item.data(Qt.UserRole) if item else None
        self.detail.setPlainText((memory["content"] + "\\n\\n标签：" + "、".join(memory["tags"])) if memory else "")

    def add_memory(self):
        dialog = MemoryEditDialog(parent=self)
        if dialog.exec() != QDialog.Accepted: return
        try:
            data = dialog.data()
            self.manager.add(self.world_id, **data)
            self.refresh()
        except Exception as exc: QMessageBox.warning(self, "保存失败", str(exc))

    def edit_memory(self):
        memory = self.selected()
        if not memory: return
        dialog = MemoryEditDialog(memory, self)
        if dialog.exec() != QDialog.Accepted: return
        try:
            self.manager.update(self.world_id, memory["memory_id"], **dialog.data())
            self.refresh()
        except Exception as exc: QMessageBox.warning(self, "保存失败", str(exc))

    def toggle_pin(self):
        memory = self.selected()
        if memory:
            self.manager.update(self.world_id, memory["memory_id"], pinned=not memory["pinned"])
            self.refresh()

    def toggle_archive(self):
        memory = self.selected()
        if memory:
            self.manager.update(self.world_id, memory["memory_id"], active=not memory["active"])
            self.refresh()

    def delete_memory(self):
        memory = self.selected()
        if not memory: return
        if QMessageBox.question(self, "删除记忆", "确定永久删除这条记忆？") == QMessageBox.Yes:
            self.manager.delete(self.world_id, memory["memory_id"])
            self.refresh()
