import json
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QListWidget,QListWidgetItem,QTextEdit,QPushButton,QMessageBox,QLabel,QSplitter
from core.world_manager import WorldStateManager
from memory.memory_manager import MemoryManager, ManualCompressor
from ai.api_client import OpenAICompatibleClient
from ai.secret_store import SecretStore

class CompressionPreviewWorker(QThread):
    done=Signal(object); failed=Signal(str)
    def __init__(self,db,world_id,event_ids,model):
        super().__init__(); self.db=db; self.world_id=world_id; self.event_ids=event_ids; self.model=model
    def run(self):
        try:
            key=SecretStore().get_secret(self.model['model_config_id']) or ''
            client=OpenAICompatibleClient(self.model['base_url'],key)
            result=ManualCompressor(self.db,client,self.model,WorldStateManager(self.db)).preview(self.world_id,self.event_ids)
            self.done.emit(result)
        except Exception as e:self.failed.emit(str(e))

class CompressionDialog(QDialog):
    def __init__(self,db,world_id,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.preview_data=None
        self.setWindowTitle("额外压缩当前世界"); self.resize(900,650)
        root=QVBoxLayout(self); split=QSplitter(); root.addWidget(split,1)
        self.events=QListWidget(); split.addWidget(self.events)
        self.preview=QTextEdit(); self.preview.setReadOnly(True); split.addWidget(self.preview); split.setSizes([350,550])
        row=QHBoxLayout(); self.make=QPushButton("生成压缩预览"); self.make.clicked.connect(self.make_preview)
        self.confirm=QPushButton("确认压缩"); self.confirm.setEnabled(False); self.confirm.clicked.connect(self.confirm_compression)
        self.undo=QPushButton("撤销最近压缩"); self.undo.clicked.connect(self.undo_latest)
        row.addWidget(self.make); row.addWidget(self.confirm); row.addStretch(1); row.addWidget(self.undo); root.addLayout(row)
        root.addWidget(QLabel("预览阶段不会修改正式数据；确认后保留原始事件日志并创建可撤销快照。每批最多 8 个旧事件。"))
        self.refresh()
    def refresh(self):
        self.events.clear()
        for event in WorldStateManager(self.db).list_events(self.world_id,limit=300,include_compressed=False):
            label=f"{event.get('time','未知')} · {event.get('summary','未命名事件')}"
            item=QListWidgetItem(label); item.setData(Qt.UserRole,event['event_id']); self.events.addItem(item)
    def _selected_ids(self): return [i.data(Qt.UserRole) for i in self.events.selectedItems()]
    def _client_model(self):
        configs=[x for x in self.db.list_model_configs(include_secrets=True) if x['enabled']]
        selected_id=self.db.get_setting("selected_model_id")
        cfg=next((x for x in configs if x['model_config_id']==selected_id),None) or next((x for x in configs if x['is_default']),configs[0] if configs else None)
        if not cfg: raise ValueError("请先配置可用模型")
        return cfg
    def make_preview(self):
        try:
            ids=self._selected_ids()
            if not ids: raise ValueError("请先选择需要压缩的旧事件")
            cfg=self._client_model()
            self.make.setEnabled(False); self.confirm.setEnabled(False); self.make.setText("正在生成预览…")
            self.worker=CompressionPreviewWorker(self.db,self.world_id,ids,cfg)
            self.worker.done.connect(self.on_preview_done); self.worker.failed.connect(self.on_preview_failed); self.worker.start()
        except Exception as e: QMessageBox.warning(self,"生成预览失败",str(e))
    def on_preview_done(self,result):
        self.preview_data=result; self.preview.setPlainText(json.dumps(result['summary'],ensure_ascii=False,indent=2))
        self.confirm.setEnabled(True); self.make.setEnabled(True); self.make.setText("生成压缩预览")
    def on_preview_failed(self,error):
        self.make.setEnabled(True); self.make.setText("生成压缩预览")
        QMessageBox.warning(self,"生成预览失败",error)
    def confirm_compression(self):
        if not self.preview_data:return
        if QMessageBox.question(self,"确认压缩","确认将预览结果写入当前世界？原始事件会保留，可撤销。")==QMessageBox.Yes:
            try:
                result=ManualCompressor(self.db,None,{},WorldStateManager(self.db)).confirm(self.preview_data)
                QMessageBox.information(self,"压缩完成",f"已保存压缩结果。撤销快照：{result['rollback_snapshot_id']}")
                self.preview_data=None; self.confirm.setEnabled(False); self.refresh()
            except Exception as e: QMessageBox.critical(self,"压缩失败",str(e))
    def undo_latest(self):
        snaps=MemoryManager(self.db).list_snapshots(self.world_id)
        snap=next((x for x in snaps if x['source'] in ('manual_compression_rollback','auto_compression_rollback','summary_compaction_rollback')),None)
        if not snap: QMessageBox.information(self,"没有可撤销记录","当前世界没有额外压缩的撤销快照。"); return
        if QMessageBox.question(self,"确认撤销","恢复最近一次额外压缩前的事件状态？")==QMessageBox.Yes:
            try: MemoryManager(self.db).restore_snapshot(self.world_id,snap['snapshot_id']); self.refresh(); QMessageBox.information(self,"已撤销","当前世界已恢复到压缩前状态。")
            except Exception as e: QMessageBox.warning(self,"撤销失败",str(e))
    def closeEvent(self,event):
        worker=getattr(self,"worker",None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(self,"任务进行中","当前 AI 请求尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        event.accept()
