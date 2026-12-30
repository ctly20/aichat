from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QSplitter,QListWidget,QListWidgetItem,
    QWidget,QFormLayout,QLineEdit,QTextEdit,QComboBox,QPushButton,QLabel,QFileDialog,QMessageBox,QInputDialog)
from world_lore.lore_manager import LoreManager
from ai.api_client import OpenAICompatibleClient
from ai.secret_store import SecretStore

class LoreDraftWorker(QThread):
    done=Signal(str); failed=Signal(str)
    def __init__(self,client,model,topic,rule_type): super().__init__(); self.client=client; self.model=model; self.topic=topic; self.rule_type=rule_type
    def run(self):
        try:
            prompt="你是世界观设定创作者。根据主题生成可直接编辑的中文世界观条目正文。\n规则类型："+self.rule_type+"\n主题："+self.topic+"\n要求：逻辑自洽、具体、避免与未知设定冲突；不要编造用户未提供的既有事实；只输出正文。"
            result=self.client.chat(self.model["model_id"],[{"role":"system","content":"你负责辅助创作世界观，不是剧情角色。"},{"role":"user","content":prompt}],temperature=self.model.get("temperature",0.7),max_tokens=self.model.get("max_output_tokens",2048))
            self.done.emit(result)
        except Exception as e:self.failed.emit(str(e))

class LoreDialog(QDialog):
    def __init__(self,db,world_id,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.manager=LoreManager(db); self.current_lore_id=None
        self.setWindowTitle("世界观管理"); self.resize(900,650)
        root=QVBoxLayout(self); split=QSplitter(); root.addWidget(split,1)
        left=QWidget(); ll=QVBoxLayout(left); ll.addWidget(QLabel("待学条目")); self.pending=QListWidget(); ll.addWidget(self.pending,1)
        ll.addWidget(QLabel("已学条目")); self.learned=QListWidget(); ll.addWidget(self.learned,1)
        split.addWidget(left)
        right=QWidget(); rl=QVBoxLayout(right); form=QFormLayout()
        self.title=QLineEdit(); self.rule=QComboBox(); self.rule.addItem("硬规则（不可自动修改）","hard"); self.rule.addItem("软背景（允许合理扩展）","soft")
        self.content=QTextEdit(); form.addRow("条目标题（必填）",self.title); form.addRow("规则类型",self.rule); form.addRow("文本内容",self.content)
        rl.addLayout(form)
        row=QHBoxLayout(); new=QPushButton("新建条目"); new.clicked.connect(self.new_item); imp=QPushButton("导入 TXT / MD"); imp.clicked.connect(self.import_file); assist=QPushButton("AI 辅助创作"); self.assist_button=assist; assist.clicked.connect(self.ai_assist); add=QPushButton("保存 / 更新条目"); add.clicked.connect(self.add_item)
        row.addWidget(new); row.addWidget(imp); row.addWidget(assist); row.addWidget(add); rl.addLayout(row)
        actions=QHBoxLayout(); learn=QPushButton("学习选中条目"); learn.clicked.connect(self.learn_selected); allb=QPushButton("全部学习"); allb.clicked.connect(self.learn_all)
        delete=QPushButton("删除选中条目"); delete.clicked.connect(self.delete_selected); actions.addWidget(learn); actions.addWidget(allb); actions.addWidget(delete); rl.addLayout(actions)
        self.stats=QLabel(); self.stats.setWordWrap(True); rl.addWidget(self.stats); split.addWidget(right); split.setSizes([300,600])
        self.pending.itemClicked.connect(self.load_item); self.learned.itemClicked.connect(self.load_item); self.refresh()
    def refresh(self):
        self.pending.clear(); self.learned.clear()
        for item in self.manager.list(self.world_id):
            target=self.pending if item['learning_status']=='pending' else self.learned
            row=QListWidgetItem(f"[{ '硬规则' if item['rule_type']=='hard' else '软背景' }] {item['title']}")
            row.setData(Qt.UserRole,item['lore_id']); target.addItem(row)
        count=self.manager.learned_char_count(self.world_id)
        self.stats.setText(f"已学习字数：{count} / {self.manager.learned_char_limit} 字。\n硬规则学习后仍不可被剧情推演自动修改。")
    def load_item(self,item):
        lid=item.data(Qt.UserRole); data=next((x for x in self.manager.list(self.world_id) if x['lore_id']==lid),None)
        if data:
            self.current_lore_id=lid
            self.title.setText(data['title']); self.content.setPlainText(data['content']); self.rule.setCurrentIndex(0 if data['rule_type']=='hard' else 1)
    def new_item(self):
        self.current_lore_id=None; self.title.clear(); self.content.clear(); self.rule.setCurrentIndex(1)
    def ai_assist(self):
        worker = getattr(self, "worker", None)
        if worker is not None and worker.isRunning():
            return
        topic,ok=QInputDialog.getText(self,"AI 辅助创作","请输入世界观条目主题：")
        if not ok or not topic.strip(): return
        models=[m for m in self.db.list_model_configs(include_secrets=True) if m["enabled"]]
        selected_id=self.db.get_setting("selected_model_id")
        model=next((m for m in models if m["model_config_id"]==selected_id),None) or next((m for m in models if m["is_default"]),models[0] if models else None)
        if not model: QMessageBox.information(self,"尚未配置模型","请先在模型管理中配置 API。"); return
        key=SecretStore().get_secret(model["model_config_id"]) or ""
        try:
            client = OpenAICompatibleClient(model["base_url"], key)
        except Exception as exc:
            QMessageBox.warning(self, "模型配置无效", str(exc))
            return
        if self.assist_button is not None:
            self.assist_button.setEnabled(False)
            self.assist_button.setText("正在创作…")
        try:
            worker = LoreDraftWorker(client, model, topic, self.rule.currentData())
            worker.done.connect(self.on_assist_done)
            worker.failed.connect(self.on_assist_failed)
            worker.finished.connect(self._finish_assist)
            self.worker = worker
            worker.start()
        except Exception as exc:
            self.worker = None
            self._finish_assist()
            QMessageBox.warning(self, "创作失败", f"无法启动 AI 创作任务：{exc}")

    def _finish_assist(self):
        self.worker = None
        button = getattr(self, "assist_button", None)
        if button is not None:
            button.setEnabled(True)
            button.setText("AI 辅助创作")

    def on_assist_done(self, result):
        self.content.setPlainText(result)

    def on_assist_failed(self, error):
        QMessageBox.warning(self, "创作失败", error)
    def import_file(self):
        path,_=QFileDialog.getOpenFileName(self,"导入世界观","","文本文件 (*.txt *.md)")
        if path:
            try: self.content.setPlainText(self.manager.read_text_file(path))
            except Exception as e: QMessageBox.warning(self,"导入失败",str(e))
    def add_item(self):
        try:
            if self.current_lore_id:
                self.manager.update(self.world_id,self.current_lore_id,self.title.text(),self.content.toPlainText(),self.rule.currentData())
            else:
                self.manager.add(self.world_id,self.title.text(),self.content.toPlainText(),self.rule.currentData())
            self.current_lore_id=None; self.title.clear(); self.content.clear(); self.refresh()
        except Exception as e: QMessageBox.warning(self,"保存失败",str(e))
    def _selected(self):
        return self.current_lore_id
    def learn_selected(self):
        lid=self._selected()
        if not lid: return
        try: self.manager.learn(self.world_id,lid); self.current_lore_id=None; self.refresh()
        except Exception as e: QMessageBox.warning(self,"学习失败",str(e))
    def learn_all(self):
        learned=self.manager.learn_all(self.world_id); self.refresh(); QMessageBox.information(self,"学习完成",f"成功学习 {len(learned)} 个条目。")
    def delete_selected(self):
        lid=self._selected()
        if lid and QMessageBox.question(self,"确认删除","确定删除该世界观条目？")==QMessageBox.Yes:
            self.manager.remove(self.world_id,lid); self.current_lore_id=None; self.refresh()
    def closeEvent(self,event):
        worker=getattr(self,"worker",None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(self,"任务进行中","当前 AI 请求尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        event.accept()
