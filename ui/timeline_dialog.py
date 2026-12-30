from PySide6.QtCore import Qt
import json
from PySide6.QtWidgets import QDialog,QVBoxLayout,QSplitter,QListWidget,QListWidgetItem,QTextEdit,QLabel
from core.world_manager import WorldStateManager

class TimelineDialog(QDialog):
    def __init__(self,db,world_id,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.setWindowTitle("世界事件时间线"); self.resize(850,600)
        layout=QVBoxLayout(self); self.state=QLabel(); self.state.setWordWrap(True); layout.addWidget(self.state)
        split=QSplitter(); self.list=QListWidget(); self.detail=QTextEdit(); self.detail.setReadOnly(True); split.addWidget(self.list); split.addWidget(self.detail); split.setSizes([300,550]); layout.addWidget(split,1)
        self.events=WorldStateManager(db).list_events(world_id,limit=500)
        state=WorldStateManager(db).get_state(world_id)
        hooks = state.get("unresolved_hooks", [])
        if not isinstance(hooks, list):
            hooks = []
        self.state.setText(f"当前时间：{state.get('current_time','未知')}  |  当前地点：{state.get('current_location','未知')}  |  当前场景：{state.get('current_scene','未知')}\n未解伏笔：{len(hooks)} 项")
        for event in self.events:
            item=QListWidgetItem(f"{event.get('time','未知')} · {event.get('summary','未命名事件')}")
            item.setData(Qt.UserRole,event); self.list.addItem(item)
        self.list.currentItemChanged.connect(self.show_event)
    def show_event(self,item,previous=None):
        if item:self.detail.setPlainText(json.dumps(item.data(Qt.UserRole),ensure_ascii=False,indent=2))
