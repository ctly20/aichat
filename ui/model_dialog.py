import json
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox, QTextEdit,
    QMessageBox, QWidget, QLabel, QFileDialog)
from ai.api_client import OpenAICompatibleClient
from ai.secret_store import SecretStore

class TestWorker(QThread):
    finished_text = Signal(str)
    failed = Signal(str)
    def __init__(self, base_url, key, model):
        super().__init__(); self.base_url=base_url; self.key=key; self.model=model
    def run(self):
        try:
            result = OpenAICompatibleClient(self.base_url, self.key, timeout=25).test_connection(self.model)
            self.finished_text.emit(result)
        except Exception as e:
            self.failed.emit(str(e))

class ModelDialog(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db=db; self.secret_store=SecretStore(); self.current_id=None
        self.setWindowTitle("模型管理"); self.resize(900, 600)
        root=QHBoxLayout(self)
        left=QVBoxLayout(); self.list=QListWidget(); self.list.currentItemChanged.connect(self.load_selected)
        left.addWidget(QLabel("已配置模型")); left.addWidget(self.list,1)
        add=QPushButton("＋ 添加模型"); add.clicked.connect(self.new_model); left.addWidget(add)
        import_btn=QPushButton("导入 JSON 配置"); import_btn.clicked.connect(self.import_config); left.addWidget(import_btn)
        delete=QPushButton("删除所选模型"); delete.clicked.connect(self.delete_model); left.addWidget(delete)
        root.addLayout(left,1)
        formw=QWidget(); form=QFormLayout(formw)
        self.name=QLineEdit(); self.base=QLineEdit("https://api.openai.com/v1"); self.model=QLineEdit()
        self.key=QLineEdit(); self.key.setEchoMode(QLineEdit.Password); self.key.setPlaceholderText("输入新密钥；留空则保留已保存密钥")
        self.temp=QDoubleSpinBox(); self.temp.setRange(0,2); self.temp.setSingleStep(.1); self.temp.setValue(.8)
        self.maxout=QSpinBox(); self.maxout.setRange(1,200000); self.maxout.setValue(2048)
        self.context=QSpinBox(); self.context.setRange(1024,2000000); self.context.setValue(8192)
        self.enabled=QCheckBox("启用此模型"); self.enabled.setChecked(True)
        self.default=QCheckBox("设为默认模型")
        self.prompt=QTextEdit(); self.prompt.setPlaceholderText("可选：模型专属补充提示词")
        form.addRow("显示名称",self.name); form.addRow("Base URL",self.base); form.addRow("模型 ID",self.model)
        form.addRow("API Key",self.key); form.addRow("温度",self.temp); form.addRow("最大输出 Token",self.maxout)
        form.addRow("上下文窗口",self.context); form.addRow("状态",self.enabled); form.addRow("默认模型",self.default)
        form.addRow("补充系统提示词",self.prompt)
        root.addWidget(formw,3)
        buttons=QHBoxLayout(); self.test=QPushButton("测试连接"); self.test.clicked.connect(self.test_connection)
        save=QPushButton("保存配置"); save.clicked.connect(self.save)
        buttons.addWidget(self.test); buttons.addStretch(1); buttons.addWidget(save)
        form.addRow(buttons)
        self.refresh()

    def refresh(self, select_id=None):
        self.list.clear(); target=select_id
        for cfg in self.db.list_model_configs():
            label=cfg['display_name'] + ("（默认）" if cfg['is_default'] else "") + ("" if cfg['enabled'] else "（已禁用）")
            item=QListWidgetItem(label); item.setData(Qt.UserRole,cfg['model_config_id']); self.list.addItem(item)
            if cfg['model_config_id']==target: self.list.setCurrentItem(item)
        if self.list.count() and self.list.currentRow()<0: self.list.setCurrentRow(0)
        if not self.list.count(): self.new_model()

    def import_config(self):
        path,_=QFileDialog.getOpenFileName(self,"导入模型配置","","JSON 文件 (*.json)")
        if not path: return
        try:
            data=json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if isinstance(data,dict): data=[data]
            if not isinstance(data,list): raise ValueError("配置文件必须是对象或对象数组")
            imported=0
            for item in data:
                cfg={"display_name":item.get("display_name") or item.get("name"),
                     "base_url":item.get("base_url"),"model_id":item.get("model_id") or item.get("model"),
                     "enabled":item.get("enabled",True),"is_default":item.get("is_default",False),
                     "temperature":item.get("temperature",0.8),"max_output_tokens":item.get("max_output_tokens",2048),
                     "context_window":item.get("context_window",8192),"system_prompt":item.get("system_prompt","")}
                if not cfg["display_name"] or not cfg["base_url"] or not cfg["model_id"]: continue
                mid=self.db.save_model_config(cfg)
                if item.get("api_key"): self.secret_store.set_secret(mid,item["api_key"])
                imported+=1
            self.refresh(); QMessageBox.information(self,"导入完成",f"成功导入 {imported} 个模型配置。")
        except Exception as e: QMessageBox.warning(self,"导入失败",str(e))

    def new_model(self):
        self.current_id=None; self.name.clear(); self.base.setText("https://api.openai.com/v1"); self.model.clear()
        self.key.clear(); self.temp.setValue(.8); self.maxout.setValue(2048); self.context.setValue(8192)
        self.enabled.setChecked(True); self.default.setChecked(not bool(self.db.list_model_configs())); self.prompt.clear()
        self.list.clearSelection()

    def load_selected(self, current, previous=None):
        if not current: return
        mid=current.data(Qt.UserRole); cfg=self.db.get_model_config(mid)
        if not cfg: return
        self.current_id=mid; self.name.setText(cfg['display_name']); self.base.setText(cfg['base_url'])
        self.model.setText(cfg['model_id']); self.key.clear(); self.temp.setValue(cfg['temperature'])
        self.maxout.setValue(cfg['max_output_tokens']); self.context.setValue(cfg['context_window'])
        self.enabled.setChecked(bool(cfg['enabled'])); self.default.setChecked(bool(cfg['is_default']))
        self.prompt.setPlainText(cfg['system_prompt'])

    def _values(self):
        if not self.name.text().strip() or not self.base.text().strip() or not self.model.text().strip():
            raise ValueError("显示名称、Base URL 和模型 ID 均为必填项")
        if self.maxout.value()>=self.context.value(): raise ValueError("最大输出长度必须小于上下文窗口")
        return {"model_config_id":self.current_id,"display_name":self.name.text().strip(),
            "base_url":self.base.text().strip(),"model_id":self.model.text().strip(),
            "enabled":self.enabled.isChecked(),"is_default":self.default.isChecked(),
            "temperature":self.temp.value(),"max_output_tokens":self.maxout.value(),
            "context_window":self.context.value(),"system_prompt":self.prompt.toPlainText()}

    def save(self):
        try:
            cfg=self._values(); mid=self.db.save_model_config(cfg)
            if self.key.text().strip(): self.secret_store.set_secret(mid,self.key.text().strip())
            self.current_id=mid; self.key.clear(); self.refresh(mid)
            QMessageBox.information(self,"保存成功","模型配置已保存在本机。API Key 保存至系统凭据库。")
        except Exception as e: QMessageBox.warning(self,"无法保存",str(e))

    def delete_model(self):
        item=self.list.currentItem()
        if not item: return
        mid=item.data(Qt.UserRole)
        if QMessageBox.question(self,"确认删除","确定删除该模型配置吗？") != QMessageBox.Yes: return
        self.db.delete_model_config(mid); self.secret_store.delete_secret(mid); self.refresh()

    def test_connection(self):
        try:
            cfg=self._values(); key=self.key.text().strip() or self.secret_store.get_secret(self.current_id or "") or ""
            self.test.setEnabled(False); self.test.setText("正在测试…")
            self.worker=TestWorker(cfg['base_url'],key,cfg['model_id'])
            self.worker.finished_text.connect(self.test_ok); self.worker.failed.connect(self.test_fail); self.worker.start()
        except Exception as e: QMessageBox.warning(self,"测试失败",str(e))

    def test_ok(self, text):
        self.test.setEnabled(True); self.test.setText("测试连接")
        QMessageBox.information(self,"连接成功",f"API 已返回内容：\n{text[:500]}")
    def test_fail(self, error):
        self.test.setEnabled(True); self.test.setText("测试连接")
        QMessageBox.warning(self,"连接失败",error)
    def closeEvent(self,event):
        worker=getattr(self,"worker",None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(self,"任务进行中","当前 AI 请求尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        event.accept()
