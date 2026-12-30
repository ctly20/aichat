import json
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QListWidget,QListWidgetItem,QLineEdit,QTextEdit,QFormLayout,QPushButton,QMessageBox,QLabel,QComboBox,QFileDialog,QInputDialog)
from plugins.plugin_manager import PluginManager
from ai.api_client import OpenAICompatibleClient
from ai.secret_store import SecretStore

class PluginTestWorker(QThread):
    done=Signal(str); failed=Signal(str)
    def __init__(self,client,model,card,messages): super().__init__(); self.client=client; self.model=model; self.card=card; self.messages=messages
    def run(self):
        try:
            system=("你正在进行人物卡隔离测试，不属于任何正式世界。请只扮演人物卡中的角色，不更新正式世界状态。\n"+
                json.dumps(self.card,ensure_ascii=False)+"\n当前测试档位："+self.card.get("test_stage","默认"))
            answer=self.client.chat(self.model["model_id"],[{"role":"system","content":system}]+self.messages,
                temperature=self.model.get("temperature",0.8),max_tokens=self.model.get("max_output_tokens",1024))
            self.done.emit(answer)
        except Exception as e:self.failed.emit(str(e))

class PluginTestDialog(QDialog):
    def __init__(self,db,card,parent=None):
        super().__init__(parent); self.db=db; self.card=card; self.setWindowTitle("人物卡对话测试（不写入正式世界）"); self.resize(620,500)
        layout=QVBoxLayout(self); self.output=QTextEdit(); self.output.setReadOnly(True); layout.addWidget(self.output,1); self.history=[]
        row=QHBoxLayout(); self.input=QLineEdit(); self.input.setPlaceholderText("输入测试对话……"); send=QPushButton("发送测试"); send.clicked.connect(self.send)
        row.addWidget(self.input,1); row.addWidget(send); layout.addLayout(row); self.send_btn=send
    def send(self):
        prompt=self.input.text().strip()
        if not prompt:return
        models=[m for m in self.db.list_model_configs(include_secrets=True) if m["enabled"]]
        selected_id=self.db.get_setting("selected_model_id")
        model=next((m for m in models if m["model_config_id"]==selected_id),None) or next((m for m in models if m["is_default"]),models[0] if models else None)
        if not model: QMessageBox.information(self,"尚未配置模型","请先配置 API 模型。"); return
        try:
            key=SecretStore().get_secret(model["model_config_id"]) or ""
            client=OpenAICompatibleClient(model["base_url"],key)
        except Exception as exc:
            QMessageBox.warning(self,"模型配置无效",str(exc))
            return
        self.output.append("你："+prompt); self.input.clear(); self.send_btn.setEnabled(False)
        self.history.append({"role":"user","content":prompt})
        self.worker=PluginTestWorker(client,model,self.card,list(self.history))
        self.worker.done.connect(self.on_done); self.worker.failed.connect(self.on_failed); self.worker.start()
    def on_done(self,text):
        self.output.append("人物卡测试："+text); self.history.append({"role":"assistant","content":text}); self.send_btn.setEnabled(True)
    def on_failed(self,error):
        self.output.append("测试失败："+error)
        if self.history and self.history[-1]["role"]=="user": self.history.pop()
        self.send_btn.setEnabled(True)
    def closeEvent(self,event):
        worker=getattr(self,"worker",None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(self,"任务进行中","当前 AI 请求尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        event.accept()

class PluginDialog(QDialog):
    def __init__(self,db,world_id=None,parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.manager=PluginManager(db); self.current_plugin_id=None; self.setWindowTitle("插件 · 深度定制人物卡"); self.resize(820,600)
        root=QHBoxLayout(self); self.list=QListWidget(); self.list.currentItemChanged.connect(self.load_card); root.addWidget(self.list,1)
        right=QVBoxLayout(); form=QFormLayout(); self.name=QLineEdit(); self.identity=QLineEdit(); self.title=QLineEdit(); self.call=QLineEdit()
        self.description=QTextEdit(); self.detail=QTextEdit(); self.tiers=QLineEdit("高好感、中好感、低好感、傲娇、病娇"); self.profile_detail=QTextEdit(); self.profile_detail.setPlaceholderText('{"高好感":"表现细则……","低好感":"表现细则……"}')
        form.addRow("角色名",self.name); form.addRow("角色身份",self.identity); form.addRow("对玩家的称呼",self.call); form.addRow("标题",self.title); form.addRow("简介",self.description); form.addRow("详细介绍",self.detail); form.addRow("人设档位",self.tiers); form.addRow("各档位详细行为设定（JSON）",self.profile_detail)
        right.addLayout(form); buttons=QHBoxLayout(); save=QPushButton("保存 / 更新人物卡"); save.clicked.connect(self.save_card); test=QPushButton("对话测试"); test.clicked.connect(self.test_card); install=QPushButton("应用到当前世界"); install.clicked.connect(self.install_card); delete=QPushButton("删除人物卡"); delete.clicked.connect(self.delete_card); buttons.addWidget(save); buttons.addWidget(test); buttons.addWidget(install); buttons.addWidget(delete); right.addLayout(buttons)
        import_btn=QPushButton("导入人物卡 / 人设档位 JSON"); import_btn.clicked.connect(self.import_card); right.addWidget(import_btn)
        right.addWidget(QLabel("人物卡是全局模板；当前世界实际好感度、档位和心理状态保存在世界动态中。")); root.addLayout(right,3); self.refresh()
    def _card_data(self):
        profile_definitions=json.loads(self.profile_detail.toPlainText() or "{}")
        if not isinstance(profile_definitions,dict): raise ValueError("人设档位详细设定必须是 JSON 对象")
        return {"character_name":self.name.text().strip(),"identity":self.identity.text(),"player_title":self.call.text(),"title":self.title.text(),"description":self.description.toPlainText(),"detailed_description":self.detail.toPlainText(),"personality_profiles":[x.strip() for x in self.tiers.text().replace('，','、').split('、') if x.strip()],"profile_definitions":profile_definitions,"dynamic_fields":["affection","opinion_of_player","relationship_progress"]}
    def refresh(self,select_id=None):
        self.list.clear()
        for p in self.manager.list():
            if p['plugin_type']=='character_card':
                it=QListWidgetItem(p['name']); it.setData(Qt.UserRole,p['plugin_id']); self.list.addItem(it)
                if p['plugin_id']==select_id: self.list.setCurrentItem(it)
    def load_card(self,item):
        if not item:return
        card=next((x for x in self.manager.list() if x['plugin_id']==item.data(Qt.UserRole)),None)
        if not card:return
        self.current_plugin_id=card['plugin_id']
        d=card['definition']; self.name.setText(d.get('character_name',card['name'])); self.identity.setText(d.get('identity','')); self.call.setText(d.get('player_title','')); self.title.setText(d.get('title','')); self.description.setPlainText(d.get('description','')); self.detail.setPlainText(d.get('detailed_description','')); self.tiers.setText('、'.join(d.get('personality_profiles',[]))); self.profile_detail.setPlainText(json.dumps(d.get('profile_definitions',{}),ensure_ascii=False,indent=2))
    def save_card(self):
        if not self.name.text().strip(): QMessageBox.warning(self,"保存失败","角色名必填"); return
        try:
            if self.current_plugin_id: self.manager.update_character_card(self.current_plugin_id,self.name.text().strip(),self._card_data())
            else: self.current_plugin_id=self.manager.create_character_card(self.name.text().strip(),self._card_data())
            self.refresh(self.current_plugin_id); QMessageBox.information(self,"保存成功","人物卡模板已保存。")
        except Exception as e: QMessageBox.warning(self,"保存失败",str(e))
    def import_card(self):
        path,_=QFileDialog.getOpenFileName(self,"导入人物卡","","JSON 文件 (*.json)")
        if not path:return
        try:
            with open(path,"r",encoding="utf-8-sig") as f: data=json.load(f)
            if "definition" in data: data=data["definition"]
            name=data.get("character_name") or data.get("name")
            if not name: raise ValueError("人物卡 JSON 缺少角色名")
            pid=self.manager.create_character_card(name,data); self.current_plugin_id=pid; self.refresh(pid)
            QMessageBox.information(self,"导入成功","人物卡及人设档位已导入全局插件库。")
        except Exception as e: QMessageBox.warning(self,"导入失败",str(e))
    def delete_card(self):
        item=self.list.currentItem()
        if not item:return
        if QMessageBox.question(self,"确认删除","确定删除这张全局人物卡模板？已安装到世界的角色数据不会被删除。")==QMessageBox.Yes:
            self.manager.delete(item.data(Qt.UserRole)); self.current_plugin_id=None; self.refresh()
    def install_card(self):
        item=self.list.currentItem()
        if not item or not self.world_id:
            QMessageBox.information(self,"无法应用","请先保存并选中一张人物卡，并确保已选择当前世界。"); return
        try:
            cid=self.manager.install_to_world(self.world_id,item.data(Qt.UserRole))
            QMessageBox.information(self,"应用成功",f"人物卡已应用到当前世界。角色 ID：{cid}")
        except Exception as e: QMessageBox.warning(self,"应用失败",str(e))
    def test_card(self):
        try: card=self._card_data()
        except Exception as e: QMessageBox.warning(self,"人物卡格式错误",str(e)); return
        if not card["character_name"]: QMessageBox.information(self,"无法测试","请先填写角色名。"); return
        stage,ok=QInputDialog.getItem(self,"选择测试档位","请选择本次测试人设档位：",card["personality_profiles"] or ["默认"],0,False)
        if not ok:return
        card["test_stage"]=stage
        PluginTestDialog(self.db,card,self).exec()
