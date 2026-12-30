import json
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QTabWidget,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


from characters.character_manager import CharacterManager


class CharacterEditor(QDialog):
    """当前世界角色档案编辑器，长表单滚动、操作栏固定在窗口底部。"""

    def __init__(self, db, world_id, character, parent=None):
        super().__init__(parent)
        self.db = db
        self.world_id = world_id
        self.character = character
        self._saving = False

        self.setWindowTitle("角色档案 · " + character["canonical_name"])
        self.setMinimumSize(560, 420)
        self.setSizeGripEnabled(True)
        self._resize_for_available_screen()

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        intro = QLabel(
            "核心设定与世界动态分开保存；本次修改只作用于当前世界。"
            "好感度等动态字段会随当前世界单独保存。"
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setFrameShape(QFrame.Shape.StyledPanel)

        self.form_host = QWidget()
        self.form_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        form = QFormLayout(self.form_host)
        form.setContentsMargins(12, 12, 12, 12)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.form = form

        core = character["core"]
        dyn = character["dynamic"]

        self.name = QLineEdit(str(core.get("name") or character["canonical_name"]))
        self.description = self._text_edit(
            str(core.get("description", "")),
            "填写人物简介：外貌、背景、经历、核心动机等；此内容会作为手动核心设定保存。",
            min_height=88,
        )
        self.group = QLineEdit(str(core.get("group") or "未分组"))
        self.age = QLineEdit(str(core.get("age", "未知")))

        self.affection = QDoubleSpinBox()
        self.affection.setRange(-100, 100)
        self.affection.setDecimals(0)
        self.affection.setSingleStep(1)
        try:
            affection_value = float(dyn.get("affection", 0) or 0)
            if not math.isfinite(affection_value):
                affection_value = 0
        except (TypeError, ValueError, OverflowError):
            affection_value = 0
        self.affection.setValue(max(-100, min(100, affection_value)))
        self.affection.setToolTip("当前世界中该角色对主角的好感度，范围为 -100 至 100。")

        self.opinion = self._text_edit(str(dyn.get("opinion_of_player", "未知")), min_height=68)
        self.progress = QLineEdit(str(dyn.get("relationship_progress", "未知")))
        self.stage = QComboBox()
        self.stage.setEditable(True)

        with self.db.connect() as connection:
            plugin_rows = connection.execute(
                """
                SELECT p.definition_json
                FROM world_plugin_instances wpi
                JOIN plugins p ON p.plugin_id = wpi.plugin_id
                WHERE wpi.world_id = ? AND wpi.character_id = ?
                """,
                (self.world_id, character["character_id"]),
            ).fetchall()

        stages = []
        for row in plugin_rows:
            try:
                definition = json.loads(row["definition_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(definition, dict):
                continue
            profiles = definition.get("personality_profiles", [])
            if isinstance(profiles, list):
                stages.extend(
                    value.strip()[:100] for value in profiles
                    if isinstance(value, str) and value.strip()
                )
        self.stage.addItems(list(dict.fromkeys(stages or [
            "默认", "高好感", "中好感", "低好感", "傲娇", "病娇"
        ])))
        self.stage.setCurrentText(str(dyn.get("current_personality_stage", "默认")))

        self.talents = self._text_edit(self._list_value(core.get("talents", [])))
        self.personality = self._text_edit(self._list_value(core.get("personality", [])))
        self.identity = self._text_edit(str(core.get("identity", "")))
        self.relationships = self._text_edit(
            str(core.get("relationships", core.get("basic_relationship", "")))
        )
        self.motivations = self._text_edit(self._list_value(core.get("motivations", [])))
        self.secrets = self._text_edit(self._list_value(core.get("secrets", [])))
        self.behavior_rules = self._text_edit(self._list_value(core.get("behavior_rules", [])))
        self.other = self._text_edit(str(core.get("other_settings", core.get("other", ""))))

        self.location = QLineEdit(str(dyn.get("current_location", "未知")))
        self.state = QLineEdit(str(dyn.get("current_state", "未知")))

        injuries = self._as_list(dyn.get("injuries", []))
        inventory = self._as_list(dyn.get("inventory", []))
        experiences = self._as_list(dyn.get("manual_experiences", []))
        self.injuries = QLineEdit("、".join(injuries))
        self.inventory = QLineEdit("、".join(inventory))
        self.experiences = self._text_edit("\n".join(experiences), min_height=76)
        self.goals = self._text_edit(self._list_value(dyn.get("goals", [])))
        self.knowledge = self._text_edit(self._list_value(dyn.get("knowledge", [])))
        self.intention = QLineEdit(str(dyn.get("current_intention", "未知")))
        self.schedule = QLineEdit(str(dyn.get("schedule", "未知")))

        self.autonomy = QCheckBox("允许 AI 根据目标、性格与已知信息推动该 NPC 的独立行动")
        self.autonomy.setChecked(dyn.get("autonomy_enabled", True) is not False)

        self.timeline = self._text_edit("", read_only=True, min_height=100)
        with self.db.connect() as connection:
            rows = connection.execute(
                """
                SELECT e.event_json
                FROM character_events ce
                JOIN world_events e ON e.event_id = ce.event_id
                WHERE ce.world_id = ? AND ce.character_id = ?
                ORDER BY e.created_at
                """,
                (self.world_id, character["character_id"]),
            ).fetchall()

        timeline = []
        for row in rows:
            try:
                event = json.loads(row["event_json"])
                if not isinstance(event, dict):
                    continue
                timeline.append(
                    f'{event.get("time", "未知")} · {event.get("location", "未知")}：'
                    f'{event.get("summary", "")}'
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        self.timeline.setPlainText("\n".join(timeline) or "暂无关联事件")

        self.relationship_history = self._text_edit("", read_only=True, min_height=132)
        self._load_relationship_history()

        self.cognition_list = QListWidget()
        self._cognition_by_id = {}
        self.cognition_status = QLabel("选择左侧人物查看当前角色对其的认知。")
        self.cognition_status.setWordWrap(True)
        self.cognition_impression = self._text_edit("", read_only=True, min_height=58)
        self.cognition_facts = self._text_edit("", read_only=True, min_height=90)
        self.cognition_beliefs = self._text_edit("", read_only=True, min_height=76)
        self.cognition_events = self._text_edit("", read_only=True, min_height=70)
        self._load_cognition_list()

        self.allow_auto = QCheckBox("解除动态字段手动锁定，允许 AI 后续自动更新")

        rows = [
            ("姓名", self.name),
            ("分组", self.group),
            ("年龄", self.age),
            ("好感度（-100～100）", self.affection),
            ("对主角的看法", self.opinion),
            ("关系进度", self.progress),
            ("当前人设档位", self.stage),
            ("人物简介", self.description),
            ("天赋", self.talents),
            ("性格", self.personality),
            ("身份", self.identity),
            ("关系概述", self.relationships),
            ("动机", self.motivations),
            ("秘密（仅作为剧情事实，不自动公开）", self.secrets),
            ("行为准则", self.behavior_rules),
            ("其他设定", self.other),
            ("当前位置", self.location),
            ("当前状态", self.state),
            ("伤势", self.injuries),
            ("物品", self.inventory),
            ("手动补充经历", self.experiences),
            ("长期目标", self.goals),
            ("已知信息", self.knowledge),
            ("当前意图", self.intention),
            ("日程/活动规律", self.schedule),
            ("事件经历时间线（关联世界事件）", self.timeline),
            ("好感度与人物关系变化历史", self.relationship_history),
        ]
        for label, widget in rows:
            form.addRow(label, widget)
        form.addRow("NPC 自主行动", self.autonomy)
        form.addRow("动态更新策略", self.allow_auto)

        self.scroll_area.setWidget(self.form_host)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.scroll_area, "角色简介")
        self.tabs.addTab(self._build_cognition_page(), "对其他 NPC 的认知")
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        shortcut_hint = QLabel("单行输入框按 Enter 保存；多行文本按 Ctrl+Enter 保存")
        shortcut_hint.setWordWrap(True)
        footer.addWidget(shortcut_hint, 1)

        self.cancel_button = QPushButton("取消")
        self.save_button = QPushButton("保存")
        self.sync_button = QPushButton("保存并同步到全局角色库")
        for button in (self.cancel_button, self.save_button, self.sync_button):
            button.setAutoDefault(False)
            button.setDefault(False)

        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.save)
        self.sync_button.clicked.connect(lambda: self.save(sync_global=True))
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.save_button)
        footer.addWidget(self.sync_button)
        root.addLayout(footer)

        line_edits = [
            self.name, self.group, self.age, self.progress, self.location,
            self.state, self.injuries, self.inventory, self.intention, self.schedule,
        ]
        for line_edit in line_edits:
            line_edit.returnPressed.connect(self.save)
        self.stage.lineEdit().returnPressed.connect(self.save)
        self.affection.lineEdit().returnPressed.connect(self.save)

        self._save_shortcuts = []
        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self.save)
            self._save_shortcuts.append(shortcut)

    def _build_cognition_page(self):
        page = QWidget(self)
        layout = QVBoxLayout(page)
        intro = QLabel(
            "这里记录当前角色自己知道什么、听说过谁，以及对其他人物的个人印象。"
            "每个方向独立保存，不会因为 A 认识 B 就自动让 B 认识 A。新加入的人物会自动列出。"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        body = QHBoxLayout()
        self.cognition_list.setMinimumWidth(170)
        body.addWidget(self.cognition_list, 1)

        detail = QVBoxLayout()
        detail.addWidget(self.cognition_status)
        detail.addWidget(QLabel("个人印象"))
        detail.addWidget(self.cognition_impression, 1)
        detail.addWidget(QLabel("已掌握的信息（含来源与可信度）"))
        detail.addWidget(self.cognition_facts, 2)
        detail.addWidget(QLabel("猜测、传闻或尚未证实的判断"))
        detail.addWidget(self.cognition_beliefs, 2)
        detail.addWidget(QLabel("关联剧情来源"))
        detail.addWidget(self.cognition_events, 1)
        body.addLayout(detail, 3)
        layout.addLayout(body, 1)

        refresh = QPushButton("刷新人物列表")
        refresh.clicked.connect(self._load_cognition_list)
        layout.addWidget(refresh)
        self.cognition_list.currentItemChanged.connect(self._show_cognition)
        self._show_cognition(self.cognition_list.currentItem())
        return page

    def _load_cognition_list(self):
        rows = CharacterManager(self.db).list_character_cognitions(
            self.world_id, self.character["character_id"]
        )
        self._cognition_by_id = {row["target_character_id"]: row for row in rows}
        self.cognition_list.clear()
        for row in rows:
            item = QListWidgetItem(
                f'{row["target_name"]}  ·  {row["awareness_label"]}'
            )
            item.setData(Qt.ItemDataRole.UserRole, row["target_character_id"])
            self.cognition_list.addItem(item)
        if rows:
            self.cognition_list.setCurrentRow(0)
        else:
            self._show_cognition(None)

    def _show_cognition(self, current, previous=None):
        if current is None:
            self.cognition_status.setText("当前世界没有其他可查看的人物。")
            self.cognition_impression.clear()
            self.cognition_facts.clear()
            self.cognition_beliefs.clear()
            self.cognition_events.clear()
            return
        target_id = current.data(Qt.ItemDataRole.UserRole)
        record = self._cognition_by_id.get(target_id, {})
        self.cognition_status.setText(
            f'{record.get("target_name", "未知人物")}：{record.get("awareness_label", "陌生人（尚未听说）")}'
        )
        self.cognition_impression.setPlainText(record.get("impression") or "暂无个人印象")

        def render_claims(values):
            lines = []
            for claim in values or []:
                if isinstance(claim, dict):
                    content = str(claim.get("content") or "").strip()
                    source = {
                        "direct_observation": "亲眼所见",
                        "player_told": "玩家告知",
                        "npc_told": "他人告知",
                        "rumor": "传闻",
                        "inference": "推测",
                        "manual": "手动记录",
                    }.get(claim.get("source"), str(claim.get("source") or "来源未知"))
                    confidence = claim.get("confidence")
                    status = " · 已更正" if claim.get("status") == "corrected" else ""
                    try:
                        numeric_confidence = float(confidence)
                        suffix = (
                            f" · 可信度 {max(0.0, min(1.0, numeric_confidence)):.0%}"
                            if math.isfinite(numeric_confidence) else ""
                        )
                    except (TypeError, ValueError, OverflowError):
                        suffix = ""
                    if content:
                        lines.append(f"• {content}（{source}{suffix}{status}）")
                elif str(claim).strip():
                    lines.append(f"• {str(claim).strip()}")
            return "\n".join(lines) or "暂无记录"

        self.cognition_facts.setPlainText(render_claims(record.get("known_facts")))
        self.cognition_beliefs.setPlainText(render_claims(record.get("beliefs")))
        event_ids = record.get("source_event_ids", [])
        event_lines = []
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            with self.db.connect() as connection:
                events = connection.execute(
                    "SELECT event_id,event_json FROM world_events WHERE world_id=? AND event_id IN (" + placeholders + ")",
                    [self.world_id, *event_ids],
                ).fetchall()
            by_event = {row["event_id"]: row["event_json"] for row in events}
            for event_id in event_ids:
                raw = by_event.get(event_id)
                if not raw:
                    continue
                try:
                    event = json.loads(raw)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(event, dict):
                    continue
                event_lines.append(
                    f'{event.get("time", "时间未知")}：{event.get("summary", "相关剧情事件")}'
                )
        self.cognition_events.setPlainText("\n".join(event_lines) or "暂无关联剧情来源")

    def _load_relationship_history(self):
        """Show an auditable, world-scoped timeline of affection and relationship changes."""
        history = CharacterManager(self.db).list_relationship_history(
            self.world_id, self.character["character_id"], limit=200
        )
        if not history:
            self.relationship_history.setPlainText("暂无好感度或人物关系变化记录")
            return

        event_ids = list(dict.fromkeys(
            event_id
            for item in history
            for event_id in item.get("source_event_ids", [])
            if isinstance(event_id, str) and event_id
        ))
        events = {}
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            with self.db.connect() as connection:
                rows = connection.execute(
                    "SELECT event_id,event_json FROM world_events "
                    "WHERE world_id=? AND event_id IN (" + placeholders + ")",
                    [self.world_id, *event_ids],
                ).fetchall()
            for row in rows:
                try:
                    event = json.loads(row["event_json"])
                    if isinstance(event, dict):
                        events[row["event_id"]] = event
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue

        field_names = {
            "affection": "好感度",
            "relationship_progress": "关系进度",
            "relationship_relation_type": "关系类型",
            "relationship_description": "关系描述",
            "relationship_strength": "关系倾向",
            "relationship_status": "关系状态",
            "relationship_deleted": "关系删除",
        }

        def display(value):
            if value is None:
                return "无"
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
            return str(value)

        lines = []
        for item in history:
            field = field_names.get(item.get("field_name"), item.get("field_name", "字段"))
            source = "AI 自动更新" if item.get("source") == "auto" else "玩家手动修改"
            lines.append(
                f"{item.get('created_at', '时间未知')} · {field} · {source}\n"
                f"  {display(item.get('old_value'))}  →  {display(item.get('new_value'))}"
            )
            linked = []
            for event_id in item.get("source_event_ids", []):
                event = events.get(event_id)
                if event:
                    summary = str(event.get("summary") or event.get("description") or "剧情事件")
                    event_time = str(event.get("time") or "时间未知")
                    linked.append(f"{event_time}：{summary}")
                else:
                    linked.append(f"事件记录：{event_id}")
            if linked:
                lines.append("  关联剧情：" + "；".join(linked))
            lines.append("")
        self.relationship_history.setPlainText("\n".join(lines).strip())
    @staticmethod
    def _list_value(value):
        if isinstance(value, list):
            return "、".join(str(item) for item in value)
        return str(value or "")

    @staticmethod
    def _as_list(value):
        if isinstance(value, list):
            return [str(item) for item in value if str(item).strip()]
        if value:
            return [str(value)]
        return []

    @staticmethod
    def _text_edit(value="", placeholder="", read_only=False, min_height=72):
        widget = QTextEdit()
        widget.setPlainText(value)
        if placeholder:
            widget.setPlaceholderText(placeholder)
        widget.setReadOnly(read_only)
        widget.setMinimumHeight(min_height)
        return widget

    def _resize_for_available_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.resize(760, 640)
            return
        available = screen.availableGeometry()
        width = max(560, min(820, int(available.width() * 0.76)))
        height = max(420, min(700, int(available.height() * 0.82)))
        self.resize(width, height)

    def save(self, sync_global=False):
        if self._saving:
            return
        self._saving = True
        try:
            core = {
                "name": self.name.text().strip(),
                "description": self.description.toPlainText().strip(),
                "group": self.group.text().strip() or "未分组",
                "age": self.age.text().strip(),
                "talents": [
                    value.strip()
                    for value in self.talents.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "personality": [
                    value.strip()
                    for value in self.personality.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "identity": self.identity.toPlainText().strip(),
                "relationships": self.relationships.toPlainText().strip(),
                "other_settings": self.other.toPlainText().strip(),
                "motivations": [
                    value.strip()
                    for value in self.motivations.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "secrets": [
                    value.strip()
                    for value in self.secrets.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "behavior_rules": [
                    value.strip()
                    for value in self.behavior_rules.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "source_priority": "manual",
            }
            dynamic = dict(self.character["dynamic"])
            dynamic.update({
                "affection": int(self.affection.value()),
                "opinion_of_player": self.opinion.toPlainText().strip(),
                "relationship_progress": self.progress.text().strip(),
                "current_personality_stage": self.stage.currentText().strip(),
                "current_location": self.location.text().strip(),
                "current_state": self.state.text().strip(),
                "injuries": [value.strip() for value in self.injuries.text().split("、") if value.strip()],
                "inventory": [value.strip() for value in self.inventory.text().split("、") if value.strip()],
                "manual_experiences": [
                    value.strip() for value in self.experiences.toPlainText().splitlines() if value.strip()
                ],
                "goals": [
                    value.strip()
                    for value in self.goals.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "knowledge": [
                    value.strip()
                    for value in self.knowledge.toPlainText().replace("，", "、").split("、")
                    if value.strip()
                ],
                "current_intention": self.intention.text().strip(),
                "schedule": self.schedule.text().strip(),
                "autonomy_enabled": self.autonomy.isChecked(),
            })

            original = self.character["dynamic"]
            editable_fields = [
                "affection", "opinion_of_player", "relationship_progress",
                "current_personality_stage", "current_location", "current_state",
                "injuries", "inventory", "manual_experiences", "goals", "knowledge",
                "current_intention", "schedule", "autonomy_enabled",
            ]
            if self.allow_auto.isChecked():
                dynamic["_manual_fields"] = []
            else:
                locked = set(original.get("_manual_fields", []))
                for field in editable_fields:
                    if dynamic.get(field) != original.get(field):
                        locked.add(field)
                dynamic["_manual_fields"] = sorted(locked)

            if not core["name"]:
                QMessageBox.warning(self, "保存失败", "姓名不能为空")
                return

            manager = CharacterManager(self.db)
            manager.update_core(self.world_id, self.character["character_id"], core, "manual")
            manager.update_dynamic(
                self.world_id, self.character["character_id"], dynamic, touch_seen=False
            )
            if sync_global:
                manager.sync_to_global_library(self.world_id, self.character["character_id"])
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
        finally:
            self._saving = False
