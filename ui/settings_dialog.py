from PySide6.QtWidgets import QDialog,QVBoxLayout,QPushButton,QLabel
from ui.model_dialog import ModelDialog
from ui.lore_dialog import LoreDialog
from ui.plugin_dialog import PluginDialog
from ui.backup_dialog import BackupDialog

class SettingsDialog(QDialog):
    def __init__(self,db,world_id,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id
        self.setWindowTitle("系统设置"); self.resize(400,370); layout=QVBoxLayout(self)
        layout.addWidget(QLabel("世界系统设置"))
        appearance=QPushButton("外观：切换白天 / 黑夜模式")
        appearance.clicked.connect(self.parent().toggle_theme if hasattr(self.parent(),"toggle_theme") else lambda:None)
        b1=QPushButton("模型管理 · 云端 API 配置"); b1.clicked.connect(lambda:self.open_dialog(ModelDialog(self.db,self)))
        local=QPushButton("本地 AI 管理 · 多模型配置"); local.clicked.connect(lambda:self.open_dialog(ModelDialog(self.db,self,local_only=True)))
        b2=QPushButton("世界观管理"); b2.clicked.connect(lambda:self.open_dialog(LoreDialog(self.db,self.world_id,self)))
        b3=QPushButton("插件管理 · 深度人物卡"); b3.clicked.connect(lambda:self.open_dialog(PluginDialog(self.db,self.world_id,self)))
        b4=QPushButton("数据备份与恢复"); b4.clicked.connect(lambda:self.open_dialog(BackupDialog(self.db,self.world_id,self)))
        for b in (appearance,b1,local,b2,b3,b4): layout.addWidget(b)
        layout.addStretch(1)
        layout.addWidget(QLabel("提示音和桌面通知默认不启用。"))
    def open_dialog(self,dialog): dialog.exec()
