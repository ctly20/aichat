from PySide6.QtWidgets import QDialog,QVBoxLayout,QPushButton,QFileDialog,QMessageBox,QLabel,QInputDialog
from core.backup_manager import BackupManager

class BackupDialog(QDialog):
    def __init__(self,db,world_id,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.manager=BackupManager(db)
        self.setWindowTitle("数据备份与迁移"); self.resize(420,260); layout=QVBoxLayout(self)
        layout.addWidget(QLabel("所有备份与导出文件均保存在你选择的本地位置。导入世界会创建一个新世界，不覆盖现有世界。"))
        b1=QPushButton("备份整个数据库（SQLite）"); b1.clicked.connect(self.backup_db)
        b2=QPushButton("导出当前世界（JSON）"); b2.clicked.connect(self.export_world)
        b3=QPushButton("导入世界备份（JSON）"); b3.clicked.connect(self.import_world)
        b4=QPushButton("恢复整个数据库（覆盖当前数据）"); b4.clicked.connect(self.restore_db)
        for b in (b1,b2,b3,b4): layout.addWidget(b)
    def backup_db(self):
        path,_=QFileDialog.getSaveFileName(self,"保存数据库备份","worldsystem_backup.db","SQLite 数据库 (*.db)")
        if path:
            try: self.manager.backup_database(path); QMessageBox.information(self,"备份完成",f"已保存：\n{path}")
            except Exception as e: QMessageBox.warning(self,"备份失败",str(e))
    def restore_db(self):
        path,_=QFileDialog.getOpenFileName(self,"选择数据库备份","","SQLite 数据库 (*.db)")
        if not path:return
        if QMessageBox.warning(self,"危险操作","恢复会覆盖当前全部世界与设置。程序会先自动备份当前数据库。确定继续？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        try:
            backup=self.manager.restore_database(path)
            QMessageBox.information(self,"恢复完成",f"数据库已恢复。\n恢复前备份：{backup or '无'}\n建议关闭并重新启动软件。")
        except Exception as e: QMessageBox.critical(self,"恢复失败",str(e))
    def export_world(self):
        path,_=QFileDialog.getSaveFileName(self,"导出当前世界","world_export.json","JSON 文件 (*.json)")
        if path:
            try: self.manager.export_world(self.world_id,path); QMessageBox.information(self,"导出完成",f"已保存：\n{path}")
            except Exception as e: QMessageBox.warning(self,"导出失败",str(e))
    def import_world(self):
        path,_=QFileDialog.getOpenFileName(self,"导入世界备份","","JSON 文件 (*.json)")
        if path:
            try:
                name,ok=QInputDialog.getText(self,"导入世界","可选：输入导入后的世界名称")
                if not ok:return
                wid=self.manager.import_world(path,name.strip() or None)
                QMessageBox.information(self,"导入完成",f"已创建新世界：{wid}\n请切换世界查看。")
            except Exception as e: QMessageBox.warning(self,"导入失败",str(e))
