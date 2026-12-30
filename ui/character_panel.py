from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QLabel, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QScrollArea, QPushButton, QToolButton, QMenu, QMessageBox, QInputDialog, QComboBox, QCheckBox
from characters.character_manager import CharacterManager
from ui.character_editor import CharacterEditor
from ui.relationship_dialog import RelationshipDialog
from ui.relationship_graph_dialog import RelationshipGraphDialog

class DoubleClickInfo(QToolButton):
    double_clicked=Signal()
    def __init__(self):
        super().__init__(); self.setText("ⓘ"); self.setToolTip("双击打开角色详情")
    def mouseDoubleClickEvent(self,event):
        self.double_clicked.emit(); event.accept()

class CharacterPanel(QWidget):
    system_notice=Signal(str)
    def __init__(self,db,parent=None):
        super().__init__(parent); self.db=db; self.world_id=None
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        header=QHBoxLayout()
        title=QLabel("☷  角色信息")
        header.addWidget(title,1)
        self.graph_button=QPushButton("关系网络")
        self.graph_button.setToolTip("查看当前世界中 NPC 之间的动态关系与单向认知")
        self.graph_button.clicked.connect(self.open_relationship_graph)
        header.addWidget(self.graph_button)
        layout.addLayout(header)
        self.search=QLineEdit(); self.search.setPlaceholderText("搜索角色……"); self.search.textChanged.connect(self.refresh); layout.addWidget(self.search)
        self.group_filter=QComboBox(); self.group_filter.addItem("全部分组"); self.group_filter.currentIndexChanged.connect(self.refresh); layout.addWidget(self.group_filter)
        self.show_ignored=QCheckBox("显示已忽略角色"); self.show_ignored.stateChanged.connect(self.refresh); layout.addWidget(self.show_ignored)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); self.body=QWidget(); self.rows=QVBoxLayout(self.body); self.rows.addStretch(1)
        self.scroll.setWidget(self.body); layout.addWidget(self.scroll,1)
        self.note=QLabel("角色将从当前世界剧情中自动提取。\n单击右侧“编辑”按钮即可修改人物简介和档案。"); self.note.setWordWrap(True); layout.addWidget(self.note)
    def set_world(self,world_id):
        self.world_id=world_id
        self.refresh()
        dialog=getattr(self,"_relationship_graph_dialog",None)
        if dialog is not None and dialog.isVisible():
            dialog.world_id=world_id
            dialog.refresh()
    def refresh(self):
        while self.rows.count():
            item=self.rows.takeAt(0); widget=item.widget()
            if widget: widget.deleteLater()
        self.rows.addStretch(1)
        if not self.world_id: return
        query=self.search.text().casefold()
        chars=CharacterManager(self.db).list_world(self.world_id,include_ignored=self.show_ignored.isChecked())
        current_group=self.group_filter.currentText()
        groups=sorted({x["core"].get("group","未分组") or "未分组" for x in chars})
        self.group_filter.blockSignals(True); old=current_group; self.group_filter.clear(); self.group_filter.addItem("全部分组"); self.group_filter.addItems(groups)
        if old in [self.group_filter.itemText(i) for i in range(self.group_filter.count())]: self.group_filter.setCurrentText(old)
        self.group_filter.blockSignals(False)
        current_group=self.group_filter.currentText()
        for char in chars:
            if query and query not in char["canonical_name"].casefold(): continue
            if current_group!="全部分组" and (char["core"].get("group","未分组") or "未分组")!=current_group: continue
            row=QWidget(); h=QHBoxLayout(row); h.setContentsMargins(5,4,5,4)
            row.setContextMenuPolicy(Qt.CustomContextMenu)
            row.customContextMenuRequested.connect(lambda pos,c=char,w=row:self.show_character_menu(w,c,pos))
            name=QLabel(char["canonical_name"]); h.addWidget(name,1)
            affection = int(char.get("dynamic", {}).get("affection", 0) or 0)
            affection_label = QLabel(f"好感度 {affection:+d}")
            affection_label.setToolTip("当前世界中该角色对主角的好感度（-100～100）")
            h.addWidget(affection_label)
            active=QLabel("● 活跃" if char.get("active",False) else "")
            h.addWidget(active)
            info=QPushButton("编辑"); info.setToolTip("打开并编辑人物详细档案"); info.clicked.connect(lambda checked=False,c=char:self.edit(c)); h.addWidget(info)
            self.rows.insertWidget(self.rows.count()-1,row)
        self.note.setText(f"当前世界角色：{len(chars)} 人\n单击姓名不会打开详情；单击“编辑”打开人物详情。")
    def show_character_menu(self,row,char,pos):
        menu=QMenu(self)
        edit=menu.addAction("编辑角色详情")
        ignore=menu.addAction("取消忽略" if char.get("ignored") else "忽略此角色")
        relationships=menu.addAction("管理人物关系")
        merge=menu.addAction("合并到其他角色")
        delete=menu.addAction("从当前世界删除")
        chosen=menu.exec(row.mapToGlobal(pos))
        manager=CharacterManager(self.db)
        if chosen==edit: self.edit(char)
        elif chosen==ignore:
            manager.ignore(self.world_id,char["character_id"],not bool(char.get("ignored"))); self.refresh()
        elif chosen==relationships:
            RelationshipDialog(self.db,self.world_id,char,self).exec(); self.refresh()
        elif chosen==delete:
            if QMessageBox.question(self,"确认删除","只从当前世界移除此角色，不删除其他世界的人物档案。")==QMessageBox.Yes:
                manager.delete_from_world(self.world_id,char["character_id"]); self.refresh()
        elif chosen==merge:
            others=[x for x in manager.list_world(self.world_id) if x["character_id"]!=char["character_id"]]
            if not others: QMessageBox.information(self,"无法合并","当前世界没有其他角色。"); return
            names=[x["canonical_name"] for x in others]
            name,ok=QInputDialog.getItem(self,"合并角色","选择保留的目标角色：",names,0,False)
            if ok:
                keep=next(x for x in others if x["canonical_name"]==name)
                try: manager.merge(self.world_id,keep["character_id"],char["character_id"]); self.refresh()
                except Exception as e: QMessageBox.warning(self,"合并失败",str(e))
    def open_relationship_graph(self):
        if not self.world_id:
            return
        dialog = getattr(self, "_relationship_graph_dialog", None)
        if dialog is None:
            dialog = RelationshipGraphDialog(self.db, self.world_id, self)
            self._relationship_graph_dialog = dialog
        else:
            dialog.world_id = self.world_id
            dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def edit(self,char):
        dialog=CharacterEditor(self.db,self.world_id,char,self)
        if dialog.exec():
            self.system_notice.emit("检测到设定变更，已同步。")
            self.refresh()
