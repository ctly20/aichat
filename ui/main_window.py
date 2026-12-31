from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QFrame, QLabel,
    QPushButton, QListWidget, QListWidgetItem, QTextEdit, QLineEdit,
    QMessageBox, QInputDialog, QSplitter, QToolButton, QComboBox, QAbstractItemView
)
from core.database import Database
from ui.theme import DARK, LIGHT
from ui.model_dialog import ModelDialog
from ai.chat_worker import ChatWorker
from ui.character_panel import CharacterPanel
from ui.settings_dialog import SettingsDialog
from ui.compression_dialog import CompressionDialog
from ui.memory_dialog import MemoryDialog
from core.context_builder import ContextBuilder
from core.world_manager import WorldStateManager
from ui.timeline_dialog import TimelineDialog
from pathlib import Path
from urllib.parse import urlparse
from ai.local_runtime import LocalRuntimeManager
from ai.local_model_manager import model_directory, scan_gguf_models
from ui.local_runtime_worker import LocalRuntimeWorker

class MainWindow(QMainWindow):
    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.local_runtime_manager = LocalRuntimeManager()
        self.local_runtime_worker = None
        self.dark_mode = self.db.get_setting("theme", "dark") != "light"
        self.current_world = self.db.active_world()
        self.setWindowTitle("世界系统")
        self.resize(1280, 820)
        self._build_ui()
        self._apply_theme()
        self._auto_register_first_local_model()
        self.refresh_worlds()
        self.refresh_model_selector()
        self.load_current_world()
        self._auto_start_selected_local_model()
        if self.db.get_setting("local_setup_prompted", "0") != "1" and not self.db.list_model_configs():
            self.db.set_setting("local_setup_prompted", "1")
            QTimer.singleShot(700, self._prompt_first_run_model_setup)

    def _prompt_first_run_model_setup(self):
        answer = QMessageBox.question(
            self, "首次本地 AI 设置",
            f"尚未配置 AI 模型。是否现在选择已有 GGUF 模型文件夹并设置本地 AI？\n默认模型目录：{model_directory(self.db)}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
        )
        if answer == QMessageBox.Yes:
            from ui.model_dialog import ModelDialog
            ModelDialog(self.db, self, local_only=True).exec()
            self.refresh_model_selector()
            self.load_current_world()
            self._auto_start_selected_local_model()

    def _auto_register_first_local_model(self):
        """首次运行时若只有本地 GGUF 文件且尚无模型配置，自动建立默认配置。"""
        if self.db.list_model_configs():
            return
        models = scan_gguf_models(model_directory(self.db))
        if not models:
            return
        selected = models[0]
        if len(models) > 1:
            names = [f"{m['name']}（{m['size_text']}）" for m in models]
            choice, ok = QInputDialog.getItem(
                self, "选择默认本地模型", "检测到多个 GGUF 模型，请选择启动时默认使用的模型：",
                names, 0, False
            )
            if not ok:
                return
            selected = models[names.index(choice)]
        config = {
            "display_name": selected["name"], "provider": "local_llama_cpp",
            "base_url": "http://127.0.0.1:9931/v1", "model_id": selected["name"],
            "enabled": True, "is_default": True, "temperature": 0.8,
            "max_output_tokens": 2048, "context_window": 8192, "system_prompt": ""
        }
        model_id = self.db.save_model_config(config)
        self.db.set_setting("local_model_path_" + model_id, selected["path"])

    def _auto_start_selected_local_model(self):
        model_id = self.model_selector.currentData()
        if model_id:
            self._start_runtime_for_config(model_id)

    def _start_runtime_for_config(self, model_id):
        if self.local_runtime_worker and self.local_runtime_worker.isRunning():
            return
        config = self.db.get_model_config(model_id)
        if not config:
            return
        if config.get("provider") != "local_llama_cpp":
            if self.local_runtime_manager.process is not None:
                self.local_runtime_manager.stop_server()
            return
        runtime_mode = self.db.get_setting("llama_runtime_mode_" + model_id, "managed") or "managed"
        executable_path = self.db.get_setting("llama_runtime_executable_" + model_id, "") or ""
        model_path = ""
        if runtime_mode != "external":
            model_path = self.db.get_setting("local_model_path_" + model_id, "") or ""
            if not model_path and str(config.get("model_id", "")).lower().endswith(".gguf"):
                model_path = config["model_id"]

            # Recover the GGUF path from the configured model library when an older
            # config only stored the model alias (rather than the absolute file path).
            if not model_path or not Path(model_path).is_file():
                model_alias = str(config.get("model_id", "")).strip()
                alias_stem = Path(model_alias).stem.casefold()
                matches = [
                    item for item in scan_gguf_models(model_directory(self.db))
                    if item["name"].casefold() == alias_stem
                    or Path(item["path"]).name.casefold() == model_alias.casefold()
                ]
                if matches:
                    model_path = matches[0]["path"]
                    self.db.set_setting("local_model_path_" + model_id, model_path)

            if not model_path or not Path(model_path).is_file():
                if self.local_runtime_manager.process is not None:
                    self.local_runtime_manager.stop_server()
                self.chat_hint.setText(
                    "本地 AI 尚未启动：没有找到该模型的 GGUF 文件。请在「模型管理 → 本地模型文件库」"
                    "选择模型文件并保存；之后软件会在启动时自动加载。"
                )
                return
        self.chat_hint.setText("正在准备本地 AI：检查运行环境并启动模型……首次启动可能需要下载 llama.cpp 运行组件。")
        self.send_btn.setEnabled(False)
        self.model_selector.setEnabled(False)
        self.settings_btn.setEnabled(False)
        runtime_port = 9931
        if runtime_mode == "external":
            try:
                parsed_base = urlparse(str(config.get("base_url", "")))
                if parsed_base.port:
                    runtime_port = parsed_base.port
                elif parsed_base.scheme == "https":
                    runtime_port = 443
                elif parsed_base.scheme == "http":
                    runtime_port = 80
            except ValueError:
                runtime_port = 9931
        compute_settings = {
            "mode": self.db.get_setting("hardware_compute_mode", "auto") or "auto",
            "gpu_layers": int(self.db.get_setting("hardware_gpu_layers", "99") or 99),
            "cpu_threads": int(self.db.get_setting("hardware_cpu_threads", "0") or 0),
            "tensor_split": self.db.get_setting("hardware_tensor_split", "") or "",
        }
        self.local_runtime_worker = LocalRuntimeWorker(
            self.local_runtime_manager, model_path, config["model_id"],
            config.get("context_window", 8192), runtime_port, runtime_mode, executable_path,
            compute_settings
        )
        self.local_runtime_worker.ready.connect(lambda url, mode: self._on_local_runtime_ready(model_id, url, mode))
        self.local_runtime_worker.failed.connect(self._on_local_runtime_failed)
        self.local_runtime_worker.start()

    def _on_local_runtime_ready(self, model_id, url, mode):
        config = self.db.get_model_config(model_id)
        if config:
            config["base_url"] = url + "/v1"
            self.db.save_model_config(config)
        recommendation = getattr(self.local_runtime_manager, "last_recommendation", None)
        if recommendation:
            self.db.set_setting(
                "runtime_context_window_" + model_id,
                recommendation["context_window"],
            )
        self.send_btn.setEnabled(True)
        self.model_selector.setEnabled(True)
        self.settings_btn.setEnabled(True)
        self.chat_hint.setText(f"本地 AI 已就绪 · {mode} · {url}")

    def _on_local_runtime_failed(self, error):
        self.send_btn.setEnabled(True)
        self.model_selector.setEnabled(True)
        self.settings_btn.setEnabled(True)
        self.chat_hint.setText("本地 AI 启动失败；可在设置中检查模型文件或切换外部服务。")
        QMessageBox.warning(self, "本地 AI 启动失败", error)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        top = QHBoxLayout()
        self.settings_btn = QPushButton("⚙ 设置")
        self.world_toggle_btn = QPushButton("☰ 世界")
        self.character_toggle_btn = QPushButton("☷ 角色")
        self.world_title = QLabel("当前世界")
        self.world_title.setAlignment(Qt.AlignCenter)
        self.world_title.setStyleSheet("font-size: 17px; font-weight: 600;")
        self.theme_btn = QPushButton("切换白天/黑夜")
        self.model_selector = QComboBox(); self.model_selector.setMinimumWidth(170)
        self.model_selector.currentIndexChanged.connect(self.on_model_selected)
        top.addWidget(self.settings_btn)
        top.addWidget(self.world_toggle_btn)
        top.addStretch(1)
        top.addWidget(self.world_title, 2)
        top.addStretch(1)
        top.addWidget(self.character_toggle_btn)
        top.addWidget(self.model_selector)
        top.addWidget(self.theme_btn)
        outer.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter, 1)

        # Left world panel
        left = QFrame()
        self.left_panel = left
        left.setObjectName("panel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_layout.setSpacing(10)
        left_layout.addWidget(QLabel("☰  世界 / 对话管理"))
        self.world_list = QListWidget()
        self.world_list.itemClicked.connect(self.on_world_clicked)
        self.world_list.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.world_list.itemChanged.connect(self.on_world_item_changed)
        left_layout.addWidget(self.world_list, 1)
        self.new_world_btn = QPushButton("＋ 新建对话 / 世界")
        self.new_world_btn.clicked.connect(self.create_world)
        left_layout.addWidget(self.new_world_btn)
        self.timeline_btn=QPushButton("世界事件时间线")
        self.timeline_btn.clicked.connect(self.open_timeline)
        left_layout.addWidget(self.timeline_btn)
        self.usage_label = QLabel("当前世界上下文：第一阶段尚未接入模型")
        self.usage_label.setObjectName("muted")
        self.usage_label.setWordWrap(True)
        left_layout.addWidget(self.usage_label)
        self.compress_btn = QPushButton("额外压缩当前世界")
        self.compress_btn.setEnabled(True)
        self.compress_btn.setToolTip("预览旧事件的结构化压缩结果，确认后可撤销")
        self.compress_btn.clicked.connect(self.open_compression)
        left_layout.addWidget(self.compress_btn)
        self.memory_btn = QPushButton("长期记忆管理")
        self.memory_btn.setToolTip("查看、编辑、置顶、归档或删除当前世界的长期记忆")
        self.memory_btn.clicked.connect(self.open_memory)
        left_layout.addWidget(self.memory_btn)
        splitter.addWidget(left)

        # Chat center
        center = QFrame()
        center.setObjectName("panel")
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(14, 14, 14, 14)
        center_layout.setSpacing(10)
        self.chat_hint = QLabel("系统已就绪。请先在设置中配置 OpenAI 兼容模型。")
        self.chat_hint.setObjectName("muted")
        center_layout.addWidget(self.chat_hint)
        self.chat_view = QTextEdit()
        self.chat_view.setReadOnly(True)
        self.chat_view.setPlaceholderText("当前世界的聊天记录会显示在这里。")
        center_layout.addWidget(self.chat_view, 1)
        input_row = QHBoxLayout()
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("输入你想说的话……")
        self.message_input.returnPressed.connect(self.send_message)
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self.send_message)
        input_row.addWidget(self.message_input, 1)
        input_row.addWidget(self.send_btn)
        center_layout.addLayout(input_row)
        splitter.addWidget(center)

        # Right character panel
        right = QFrame()
        self.right_panel = right
        right.setObjectName("panel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(12, 12, 12, 12)
        right_layout.setSpacing(10)
        self.character_panel = CharacterPanel(self.db, right)
        self.character_panel.system_notice.connect(self.on_character_sync)
        right_layout.addWidget(self.character_panel, 1)
        splitter.addWidget(right)
        splitter.setSizes([230, 780, 250])

        self.theme_btn.clicked.connect(self.toggle_theme)
        self.settings_btn.clicked.connect(self.show_settings_placeholder)
        self.world_toggle_btn.clicked.connect(lambda:self.left_panel.setVisible(not self.left_panel.isVisible()))
        self.character_toggle_btn.clicked.connect(lambda:self.right_panel.setVisible(not self.right_panel.isVisible()))

    def _apply_theme(self):
        self.setStyleSheet(DARK if self.dark_mode else LIGHT)

    def toggle_theme(self):
        self.dark_mode = not self.dark_mode
        self.db.set_setting("theme", "dark" if self.dark_mode else "light")
        self._apply_theme()

    def refresh_worlds(self):
        self.world_list.blockSignals(True)
        self.world_list.clear()
        active_id = self.current_world["world_id"] if self.current_world else None
        for world in self.db.list_worlds():
            item = QListWidgetItem(world["name"])
            item.setData(Qt.UserRole, world["world_id"])
            item.setFlags(item.flags() | Qt.ItemIsEditable)
            item.setToolTip("双击改名；Enter 或失焦保存，Esc 取消" if world["world_id"] != active_id else "当前世界 · 双击改名")
            if world["world_id"] == active_id:
                font=item.font(); font.setBold(True); item.setFont(font)
            self.world_list.addItem(item)
        self.world_list.blockSignals(False)

    def load_current_world(self):
        self.current_world = self.db.active_world()
        if not self.current_world:
            return
        self.world_title.setText(self.current_world["name"])
        self.character_panel.set_world(self.current_world["world_id"])
        self.chat_view.clear()
        messages = self.db.get_messages(self.current_world["world_id"])
        if not messages:
            self.chat_view.append("【系统】世界已创建。等待主角行动。")
        else:
            for msg in messages:
                self._append_message(msg["role"], msg["content"])
        self.update_usage_label()
        if self.model_selector.currentData():
            self.chat_hint.setText(f"系统已就绪 · 当前模型：{self.model_selector.currentText()}")
        else:
            self.chat_hint.setText(f"尚未配置 AI 模型。可将 GGUF 文件放入 {model_directory(self.db)}，或在设置中选择模型文件夹；也可连接其他本地服务或云端 API。")
        self.refresh_worlds()

    def on_world_clicked(self, item):
        world_id = item.data(Qt.UserRole)
        if not world_id or world_id == self.current_world["world_id"]:
            return
        self.db.switch_world(world_id)
        self.load_current_world()

    def on_world_item_changed(self, item):
        world_id=item.data(Qt.UserRole)
        if not world_id: return
        new_name=item.text().strip()
        try:
            self.db.rename_world(world_id,new_name)
            if self.current_world and self.current_world["world_id"]==world_id:
                self.current_world["name"]=new_name
                self.world_title.setText(new_name)
            self.refresh_worlds()
        except Exception as exc:
            QMessageBox.warning(self,"改名失败",str(exc))
            self.refresh_worlds()

    def create_world(self):
        answer = QMessageBox.question(
            self, "新建对话确认",
            "确定创建一个新的世界条目吗？\n\n新世界会继承当前世界的世界观规则、插件配置和角色核心设定；聊天记录、好感度、关系、人物经历、事件与世界状态都会重置。旧世界数据完整保留。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if answer != QMessageBox.Yes:
            return
        name, ok = QInputDialog.getText(self, "新建世界", "请输入世界名称：", text="新世界")
        if not ok:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(self, "无法创建", "世界名称不能为空。")
            return
        self.db.create_world(name, activate=True, source_world_id=self.current_world["world_id"] if self.current_world else None)
        self.load_current_world()

    def _append_message(self, role, content):
        if role == "user":
            self.chat_view.append(f"<p align='right'><b>主角</b><br>{self._escape(content)}</p>")
        else:
            rendered=content if content.lstrip().startswith("【系统】") else "【系统】\n"+content
            self.chat_view.append(f"<p>{self._escape(rendered)}</p>")

    @staticmethod
    def _escape(value):
        return (value.replace("&", "&amp;").replace("<", "&lt;")
                     .replace(">", "&gt;").replace("\n", "<br>"))

    def send_message(self):
        text = self.message_input.text().strip()
        if not text or not self.current_world:
            return
        models = [m for m in self.db.list_model_configs(include_secrets=True) if m["enabled"]]
        selected_id=self.db.get_setting("selected_model_id")
        selected = next((m for m in models if m["model_config_id"]==selected_id),None) or next((m for m in models if m["is_default"]), models[0] if models else None)
        if not selected:
            QMessageBox.information(self, "尚未配置模型", "请先点击左上角设置，添加并启用一个模型。")
            return
        runtime_context = self.db.get_setting("runtime_context_window_" + selected["model_config_id"])
        if runtime_context:
            selected["context_window"] = int(runtime_context)
        world_id = self.current_world["world_id"]
        try:
            self.db.add_message(world_id, "user", text)
            self._append_message("user", text)
            self.message_input.clear()
            self.message_input.setEnabled(False)
            self.send_btn.setEnabled(False)
            self.model_selector.setEnabled(False)
            self.character_panel.setEnabled(False)
            self.new_world_btn.setEnabled(False); self.settings_btn.setEnabled(False); self.compress_btn.setEnabled(False)
            self.chat_hint.setText(f"正在请求模型：{selected['display_name']}……")
            self.worker = ChatWorker(self.db, world_id, selected, text)
            self.worker.succeeded.connect(self.on_ai_reply)
            self.worker.analysis_finished.connect(self.on_analysis_finished)
            self.worker.analysis_warning.connect(self.on_analysis_warning)
            self.worker.failed.connect(self.on_ai_error)
            self.worker.start()
            self.update_usage_label()
        except Exception as exc:
            self.message_input.setEnabled(True); self.send_btn.setEnabled(True); self.model_selector.setEnabled(True); self.character_panel.setEnabled(True); self.new_world_btn.setEnabled(True); self.settings_btn.setEnabled(True); self.compress_btn.setEnabled(True)
            QMessageBox.critical(self, "发送失败", str(exc))

    def on_ai_reply(self, world_id, answer):
        try:
            # 写入前再次确认世界仍存在；消息只归属请求发起时的世界。
            self.db.add_message(world_id, "system", answer)
            if self.current_world and self.current_world["world_id"] == world_id:
                self._append_message("system", answer)
                self.character_panel.refresh()
                self.update_usage_label()
                self.chat_hint.setText("世界推进完成。")
        except Exception as exc:
            QMessageBox.critical(self, "保存回复失败", str(exc))

    def on_analysis_warning(self, error):
        self.chat_hint.setText("剧情回复已保存，但本轮世界状态整理失败；原始聊天记录仍完整保留。")

    def on_analysis_finished(self, world_id):
        if self.current_world and self.current_world["world_id"] == world_id:
            self.character_panel.refresh()
            self.update_usage_label()
        self.message_input.setEnabled(True); self.send_btn.setEnabled(True); self.model_selector.setEnabled(True); self.character_panel.setEnabled(True); self.new_world_btn.setEnabled(True); self.settings_btn.setEnabled(True); self.compress_btn.setEnabled(True)
        self.message_input.setFocus()

    def on_ai_error(self, error):
        self.message_input.setEnabled(True); self.send_btn.setEnabled(True); self.model_selector.setEnabled(True); self.character_panel.setEnabled(True); self.new_world_btn.setEnabled(True); self.settings_btn.setEnabled(True); self.compress_btn.setEnabled(True)
        self.chat_hint.setText("模型请求失败；主角消息已保存在当前世界。")
        QMessageBox.warning(self, "模型请求失败", error)

    def on_character_sync(self, message):
        if not self.current_world: return
        self.db.add_message(self.current_world["world_id"],"system",message)
        self._append_message("system",message)
        self.update_usage_label()

    def update_usage_label(self):
        if not self.current_world: return
        models=[m for m in self.db.list_model_configs() if m["enabled"]]
        selected_id=self.db.get_setting("selected_model_id")
        model=next((m for m in models if m["model_config_id"]==selected_id),None) or next((m for m in models if m["is_default"]),models[0] if models else None)
        if not model:
            self.usage_label.setText(f"当前世界：{self.current_world['name']}\n尚未配置模型")
            return
        runtime_context = self.db.get_setting("runtime_context_window_" + model["model_config_id"])
        context_window = int(runtime_context) if runtime_context else model["context_window"]
        packet=ContextBuilder(self.db).build(self.current_world["world_id"],context_window,model["max_output_tokens"],model_prompt=model.get("system_prompt",""))
        u=packet["usage"]
        labels={"system_prompt":"固定系统提示","world_identity":"世界标识","hard_rules":"硬规则","soft_lore":"软背景","world_state":"世界状态","character_state":"角色动态","npc_agency":"NPC 行动与人物关系","plugin_personality":"插件人设","long_term_memory":"长期摘要","recalled_memories":"召回记忆","recent_events":"近期事件","recent_dialogue":"近期对话"}
        parts=[]
        for key,label in labels.items():
            value=u["sections"].get(key,0); percent=(value/u["used"]*100) if u["used"] else 0
            parts.append(f"{label} {value:,} ({percent:.0f}%)")
        status="接近上限，下一轮将尝试压缩" if u["should_compress"] else "正常"
        self.usage_label.setText(f"当前世界：{self.current_world['name']}\n估算占用：{u['used']:,} / {u['budget']:,} Token\n剩余：{u['remaining']:,} Token\n上下文字符数：{u['total_characters']:,}\n"+"\n".join(parts)+f"\n状态：{status}（Token 为估算值）")

    def open_timeline(self):
        if self.current_world: TimelineDialog(self.db,self.current_world["world_id"],self).exec()

    def open_compression(self):
        if not self.current_world: return
        CompressionDialog(self.db,self.current_world["world_id"],self).exec()
        self.update_usage_label()

    def open_memory(self):
        if not self.current_world: return
        MemoryDialog(self.db, self.current_world["world_id"], self).exec()
        self.update_usage_label()

    def refresh_model_selector(self):
        models=[m for m in self.db.list_model_configs() if m["enabled"]]
        selected_id=self.db.get_setting("selected_model_id")
        if not selected_id:
            default=next((m for m in models if m["is_default"]),models[0] if models else None)
            selected_id=default["model_config_id"] if default else None
        self.model_selector.blockSignals(True); self.model_selector.clear()
        for model in models: self.model_selector.addItem(model["display_name"],model["model_config_id"])
        index=next((i for i in range(self.model_selector.count()) if self.model_selector.itemData(i)==selected_id),0)
        if self.model_selector.count(): self.model_selector.setCurrentIndex(index)
        self.model_selector.blockSignals(False)
        current_id=self.model_selector.currentData()
        if current_id: self.db.set_setting("selected_model_id",current_id)

    def on_model_selected(self,index):
        model_id=self.model_selector.itemData(index)
        if model_id:
            self.db.set_setting("selected_model_id",model_id)
            self.update_usage_label()
            self._start_runtime_for_config(model_id)

    def closeEvent(self,event):
        worker=getattr(self,"worker",None)
        runtime_worker=getattr(self,"local_runtime_worker",None)
        if (worker is not None and worker.isRunning()) or (runtime_worker is not None and runtime_worker.isRunning()):
            QMessageBox.information(self,"任务进行中","AI 请求或本地模型启动尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        self.local_runtime_manager.stop_server()
        event.accept()

    def show_settings_placeholder(self):
        dialog = SettingsDialog(self.db, self.current_world["world_id"] if self.current_world else None, self)
        dialog.exec()
        self.refresh_model_selector()
        self.load_current_world()
        self._auto_start_selected_local_model()
