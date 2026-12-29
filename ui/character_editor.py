import json
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QLineEdit,QTextEdit,QDoubleSpinBox,
    QPushButton,QHBoxLayout,QMessageBox,QLabel,QCheckBox,QComboBox)
from characters.character_manager import CharacterManager

class CharacterEditor(QDialog):
    def __init__(self, db, world_id, character, parent=None):
        super().__init__(parent); self.db=db; self.world_id=world_id; self.character=character
        self.setWindowTitle("角色档案 · "+character["canonical_name"]); self.resize(700,760)
        root=QVBoxLayout(self); form=QFormLayout()
        core=character["core"]; dyn=character["dynamic"]
        self.name=QLineEdit(core.get("name",character["canonical_name"]))
        self.description=QTextEdit(str(core.get("description",""))) 
        self.description.setPlaceholderText("填写人物简介：外貌、背景、经历、核心动机等；此内容会作为手动核心设定保存。")
        self.group=QLineEdit(core.get("group","未分组"))
        self.age=QLineEdit(str(core.get("age","未知")))
        self.talents=QTextEdit("、".join(core.get("talents",[])) if isinstance(core.get("talents",[]),list) else str(core.get("talents","")))
        self.personality=QTextEdit("、".join(core.get("personality",[])) if isinstance(core.get("personality",[]),list) else str(core.get("personality","")))
        self.identity=QTextEdit(str(core.get("identity","")))
        self.relationships=QTextEdit(str(core.get("relationships",core.get("basic_relationship",""))))
        self.other=QTextEdit(str(core.get("other_settings",core.get("other",""))))
        self.motivations=QTextEdit("、".join(core.get("motivations",[])) if isinstance(core.get("motivations",[]),list) else str(core.get("motivations","")))
        self.secrets=QTextEdit("、".join(core.get("secrets",[])) if isinstance(core.get("secrets",[]),list) else str(core.get("secrets","")))
        self.behavior_rules=QTextEdit("、".join(core.get("behavior_rules",[])) if isinstance(core.get("behavior_rules",[]),list) else str(core.get("behavior_rules","")))
        self.affection=QDoubleSpinBox(); self.affection.setRange(-100,100); self.affection.setDecimals(0); self.affection.setValue(float(dyn.get("affection",0) or 0))
        self.opinion=QTextEdit(str(dyn.get("opinion_of_player","未知")))
        self.progress=QLineEdit(str(dyn.get("relationship_progress","未知")))
        self.stage=QComboBox(); self.stage.setEditable(True)
        with self.db.connect() as c:
            plugin_rows=c.execute("SELECT p.definition_json FROM world_plugin_instances wpi JOIN plugins p ON p.plugin_id=wpi.plugin_id WHERE wpi.world_id=? AND wpi.character_id=?",(self.world_id,character["character_id"])).fetchall()
        stages=[]
        for row in plugin_rows:
            try: stages.extend(json.loads(row["definition_json"]).get("personality_profiles",[]))
            except Exception: pass
        self.stage.addItems(list(dict.fromkeys(stages or ["默认","高好感","中好感","低好感","傲娇","病娇"])))
        self.stage.setCurrentText(str(dyn.get("current_personality_stage","默认")))
        self.location=QLineEdit(str(dyn.get("current_location","未知")))
        self.state=QLineEdit(str(dyn.get("current_state","未知")))
        injuries=dyn.get("injuries",[]); injuries=injuries if isinstance(injuries,list) else [str(injuries)] if injuries else []
        inventory=dyn.get("inventory",[]); inventory=inventory if isinstance(inventory,list) else [str(inventory)] if inventory else []
        experiences=dyn.get("manual_experiences",[]); experiences=experiences if isinstance(experiences,list) else [str(experiences)] if experiences else []
        self.injuries=QLineEdit("、".join(str(x) for x in injuries))
        self.inventory=QLineEdit("、".join(str(x) for x in inventory))
        self.experiences=QTextEdit("\n".join(str(x) for x in experiences))
        self.goals=QTextEdit("、".join(dyn.get("goals",[])) if isinstance(dyn.get("goals",[]),list) else str(dyn.get("goals","")))
        self.knowledge=QTextEdit("、".join(dyn.get("knowledge",[])) if isinstance(dyn.get("knowledge",[]),list) else str(dyn.get("knowledge","")))
        self.intention=QLineEdit(str(dyn.get("current_intention","未知")))
        self.schedule=QLineEdit(str(dyn.get("schedule","未知")))
        self.autonomy=QCheckBox("允许 AI 根据目标、性格与已知信息推动该 NPC 的独立行动")
        self.autonomy.setChecked(dyn.get("autonomy_enabled",True) is not False)
        self.timeline=QTextEdit(); self.timeline.setReadOnly(True)
        with self.db.connect() as c:
            rows=c.execute("SELECT e.event_json FROM character_events ce JOIN world_events e ON e.event_id=ce.event_id WHERE ce.world_id=? AND ce.character_id=? ORDER BY e.created_at",(self.world_id,character["character_id"])).fetchall()
        timeline=[]
        for row in rows:
            try:
                event=json.loads(row["event_json"]); timeline.append(f"{event.get('time','未知')} · {event.get('location','未知')}：{event.get('summary','')}")
            except Exception: pass
        self.timeline.setPlainText("\n".join(timeline) or "暂无关联事件")
        self.allow_auto=QCheckBox("解除动态字段手动锁定，允许 AI 后续自动更新")
        for label,widget in [("姓名",self.name),("人物简介",self.description),("分组",self.group),("年龄",self.age),("天赋",self.talents),("性格",self.personality),("身份",self.identity),("关系概述",self.relationships),("动机",self.motivations),("秘密（仅作为剧情事实，不自动公开）",self.secrets),("行为准则",self.behavior_rules),("其他设定",self.other),("好感度（-100～100）",self.affection),("对主角的看法",self.opinion),("关系进度",self.progress),("当前人设档位",self.stage),("当前位置",self.location),("当前状态",self.state),("伤势",self.injuries),("物品",self.inventory),("手动补充经历",self.experiences),("长期目标",self.goals),("已知信息",self.knowledge),("当前意图",self.intention),("日程/活动规律",self.schedule),("事件经历时间线（关联世界事件）",self.timeline)]: form.addRow(label,widget)
        form.addRow("NPC 自主行动",self.autonomy)
        form.addRow("动态更新策略",self.allow_auto)
        root.addWidget(QLabel("核心设定与世界动态分开保存；本次修改只作用于当前世界。")); root.addLayout(form)
        buttons=QHBoxLayout(); buttons.addStretch(1); cancel=QPushButton("取消"); save=QPushButton("保存当前世界")
        sync=QPushButton("保存并同步到全局角色库")
        cancel.clicked.connect(self.reject); save.clicked.connect(self.save); sync.clicked.connect(lambda:self.save(sync_global=True))
        buttons.addWidget(cancel); buttons.addWidget(save); buttons.addWidget(sync); root.addLayout(buttons)

    def save(self, sync_global=False):
        core={"name":self.name.text().strip(),"description":self.description.toPlainText().strip(),"group":self.group.text().strip() or "未分组","age":self.age.text().strip(),
              "talents":[x.strip() for x in self.talents.toPlainText().replace("，","、").split("、") if x.strip()],
              "personality":[x.strip() for x in self.personality.toPlainText().replace("，","、").split("、") if x.strip()],
              "identity":self.identity.toPlainText().strip(),"relationships":self.relationships.toPlainText().strip(),
              "other_settings":self.other.toPlainText().strip(),"motivations":[x.strip() for x in self.motivations.toPlainText().replace("，","、").split("、") if x.strip()],
              "secrets":[x.strip() for x in self.secrets.toPlainText().replace("，","、").split("、") if x.strip()],
              "behavior_rules":[x.strip() for x in self.behavior_rules.toPlainText().replace("，","、").split("、") if x.strip()],"source_priority":"manual"}
        dynamic=dict(self.character["dynamic"]); dynamic.update({"affection":int(self.affection.value()),
            "opinion_of_player":self.opinion.toPlainText().strip(),"relationship_progress":self.progress.text().strip(),"current_personality_stage":self.stage.currentText().strip(),
            "current_location":self.location.text().strip(),"current_state":self.state.text().strip(),
            "injuries":[x.strip() for x in self.injuries.text().split("、") if x.strip()],
            "inventory":[x.strip() for x in self.inventory.text().split("、") if x.strip()],
            "manual_experiences":[x.strip() for x in self.experiences.toPlainText().splitlines() if x.strip()],
            "goals":[x.strip() for x in self.goals.toPlainText().replace("，","、").split("、") if x.strip()],
            "knowledge":[x.strip() for x in self.knowledge.toPlainText().replace("，","、").split("、") if x.strip()],
            "current_intention":self.intention.text().strip(),"schedule":self.schedule.text().strip(),"autonomy_enabled":self.autonomy.isChecked()})
        original=self.character["dynamic"]
        editable_fields=["affection","opinion_of_player","relationship_progress","current_personality_stage","current_location","current_state","injuries","inventory","manual_experiences","goals","knowledge","current_intention","schedule","autonomy_enabled"]
        if self.allow_auto.isChecked():
            dynamic["_manual_fields"]=[]
        else:
            locked=set(original.get("_manual_fields",[]))
            for field in editable_fields:
                if dynamic.get(field)!=original.get(field): locked.add(field)
            dynamic["_manual_fields"]=sorted(locked)
        if not core["name"]: QMessageBox.warning(self,"保存失败","姓名不能为空"); return
        try:
            manager=CharacterManager(self.db)
            manager.update_core(self.world_id,self.character["character_id"],core,"manual")
            manager.update_dynamic(self.world_id,self.character["character_id"],dynamic,touch_seen=False)
            if sync_global:
                manager.sync_to_global_library(self.world_id,self.character["character_id"])
            self.accept()
        except Exception as e: QMessageBox.critical(self,"保存失败",str(e))
