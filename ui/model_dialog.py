import json
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox, QTextEdit,
    QMessageBox, QWidget, QLabel, QFileDialog, QComboBox, QInputDialog)
from ai.api_client import OpenAICompatibleClient
from ai.secret_store import SecretStore
from ai.local_model_manager import model_directory, set_model_directory, scan_gguf_models

PROVIDERS = [
    ("云端 OpenAI 兼容", "openai_compatible"),
    ("本地 llama.cpp", "local_llama_cpp"),
    ("本地 Ollama", "local_ollama"),
    ("本地 LM Studio", "local_lm_studio"),
    ("本地 LocalAI", "local_localai"),
    ("本地 Jan", "local_jan"),
    ("本地 GPT4All", "local_gpt4all"),
    ("本地 KoboldCpp", "local_koboldcpp"),
    ("本地 Text Generation WebUI", "local_textgen"),
    ("本地 vLLM", "local_vllm"),
    ("本地 SGLang", "local_sglang"),
    ("本地 llama-box", "local_llama_box"),
    ("本地自定义 OpenAI 兼容接口", "local_openai_compatible"),
]

PRESETS = {
    "llama.cpp": ("http://127.0.0.1:9931/v1", "local_llama_cpp"),
    "Ollama": ("http://127.0.0.1:11434/v1", "local_ollama"),
    "LM Studio": ("http://127.0.0.1:1234/v1", "local_lm_studio"),
    "LocalAI": ("http://127.0.0.1:8080/v1", "local_localai"),
    "Jan": ("http://127.0.0.1:1337/v1", "local_jan"),
    "GPT4All": ("http://127.0.0.1:4891/v1", "local_gpt4all"),
    "KoboldCpp": ("http://127.0.0.1:5001/v1", "local_koboldcpp"),
    "Text Generation WebUI": ("http://127.0.0.1:5000/v1", "local_textgen"),
    "vLLM": ("http://127.0.0.1:8000/v1", "local_vllm"),
    "SGLang": ("http://127.0.0.1:30000/v1", "local_sglang"),
    "llama-box": ("http://127.0.0.1:8080/v1", "local_llama_box"),
}


def validate_local_model_selection(model_id, selected_model_path, runtime_mode):
    """Return a safe GGUF path, clearing stale paths for external/no-file configs."""
    if runtime_mode == "external" or not selected_model_path:
        return ""
    path = Path(selected_model_path).expanduser()
    if not path.is_file() or path.suffix.casefold() != ".gguf":
        raise ValueError("所选 GGUF 文件已不存在或格式无效，请重新选择模型文件。")
    expected = Path(str(model_id or "")).stem.casefold()
    if expected and path.stem.casefold() != expected:
        raise ValueError("模型 ID 与所选 GGUF 文件名不一致，请重新选择文件或恢复对应模型 ID。")
    return str(path.resolve())


def recover_local_model_selection(model_id, selected_model_path, available_models):
    """Recover a moved/missing saved path only when one exact GGUF filename matches."""
    if selected_model_path:
        current = Path(str(selected_model_path)).expanduser()
        try:
            if current.is_file() and current.suffix.casefold() == ".gguf":
                return str(current.resolve())
        except OSError:
            pass

    expected = Path(str(model_id or "")).stem.casefold()
    if not expected:
        return selected_model_path or ""

    matches = {}
    for model in available_models or []:
        if not isinstance(model, dict):
            continue
        raw_path = model.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        candidate = Path(raw_path).expanduser()
        try:
            if (candidate.is_file() and candidate.suffix.casefold() == ".gguf"
                    and candidate.stem.casefold() == expected):
                resolved = str(candidate.resolve())
                matches[resolved.casefold()] = resolved
        except OSError:
            continue

    # Never guess when multiple folders contain identically named GGUF files.
    if len(matches) == 1:
        return next(iter(matches.values()))
    return selected_model_path or ""


def parse_imported_model_configs(data, local_only=False):
    """Validate an entire model-config import before any records are persisted."""
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError("配置文件必须是对象或对象数组")
    parsed = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index + 1} 条模型配置必须是对象")
        provider = item.get("provider", "local_openai_compatible" if item.get("local") else "openai_compatible")
        cfg = {
            "display_name": item.get("display_name") or item.get("name"),
            "provider": provider,
            "base_url": item.get("base_url"),
            "model_id": item.get("model_id") or item.get("model"),
            "enabled": item.get("enabled", True),
            "is_default": item.get("is_default", False),
            "temperature": item.get("temperature", 0.8),
            "max_output_tokens": item.get("max_output_tokens", 2048),
            "context_window": item.get("context_window", 8192),
            "system_prompt": item.get("system_prompt", ""),
        }
        if not cfg["display_name"] or not cfg["base_url"] or not cfg["model_id"]:
            continue
        if not isinstance(provider, str) or provider not in {value for _, value in PROVIDERS}:
            raise ValueError(f"第 {index + 1} 条模型配置的服务类型无效")
        if local_only and not provider.startswith("local_"):
            continue
        if not isinstance(cfg["display_name"], str) or not isinstance(cfg["model_id"], str):
            raise ValueError(f"第 {index + 1} 条模型配置的名称或模型 ID 无效")
        cfg["display_name"] = cfg["display_name"].strip()
        cfg["model_id"] = cfg["model_id"].strip()
        cfg["base_url"] = cfg["base_url"].strip() if isinstance(cfg["base_url"], str) else ""
        if not cfg["display_name"] or not cfg["model_id"]:
            raise ValueError(f"第 {index + 1} 条模型配置的名称和模型 ID 不能为空")
        api_key = item.get("api_key") or ""
        if not isinstance(api_key, str):
            raise ValueError(f"第 {index + 1} 条模型配置的 API Key 必须是文本")
        try:
            cfg["base_url"] = OpenAICompatibleClient(cfg["base_url"], "").base_url
        except ValueError as exc:
            raise ValueError(f"第 {index + 1} 条模型配置的 Base URL 无效：{exc}") from exc
        def parse_flag(value, field):
            if isinstance(value, bool):
                return value
            if isinstance(value, int) and value in (0, 1):
                return bool(value)
            if isinstance(value, str):
                normalized = value.strip().casefold()
                if normalized in ("true", "1", "yes", "on"):
                    return True
                if normalized in ("false", "0", "no", "off"):
                    return False
            raise ValueError(f"第 {index + 1} 条模型配置的 {field} 必须是布尔值")
        cfg["enabled"] = parse_flag(cfg["enabled"], "启用状态")
        cfg["is_default"] = parse_flag(cfg["is_default"], "默认状态")
        try:
            cfg["temperature"] = float(cfg["temperature"])
            cfg["max_output_tokens"] = int(cfg["max_output_tokens"])
            cfg["context_window"] = int(cfg["context_window"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"第 {index + 1} 条模型配置的数值参数无效") from exc
        if (not 0 <= cfg["temperature"] <= 2 or cfg["context_window"] < 1024
                or cfg["max_output_tokens"] < 1
                or cfg["max_output_tokens"] >= cfg["context_window"]):
            raise ValueError(f"第 {index + 1} 条模型配置的温度或 Token 参数超出范围")
        if not isinstance(cfg["base_url"], str) or not cfg["base_url"].strip():
            raise ValueError(f"第 {index + 1} 条模型配置的 Base URL 无效")
        if not isinstance(cfg["system_prompt"], str):
            raise ValueError(f"第 {index + 1} 条模型配置的系统提示词必须是文本")
        parsed.append((cfg, api_key))
    return parsed

def validate_model_base_url(value):
    base_url = str(value or "").strip()
    if not base_url:
        raise ValueError("Base URL 不能为空")
    OpenAICompatibleClient(base_url, "")
    return base_url.rstrip("/")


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

class ModelsWorker(QThread):
    loaded = Signal(list)
    failed = Signal(str)
    def __init__(self, base_url, key):
        super().__init__(); self.base_url=base_url; self.key=key
    def run(self):
        try:
            self.loaded.emit(OpenAICompatibleClient(self.base_url,self.key,timeout=12).list_models())
        except Exception as e:
            self.failed.emit(str(e))

class ModelDialog(QDialog):
    def __init__(self, db, parent=None, local_only=False):
        super().__init__(parent)
        self.db=db; self.secret_store=SecretStore(); self.current_id=None; self.local_only=local_only; self.selected_model_path=None
        self.setWindowTitle("本地 AI 管理" if local_only else "模型管理"); self.resize(1020, 720)
        root=QHBoxLayout(self)
        left=QVBoxLayout(); self.list=QListWidget(); self.list.currentItemChanged.connect(self.load_selected)
        left.addWidget(QLabel("已配置本地 AI" if local_only else "已配置模型")); left.addWidget(self.list,1)
        add=QPushButton("＋ 添加本地 AI" if local_only else "＋ 添加模型"); add.clicked.connect(self.new_model); left.addWidget(add)
        import_btn=QPushButton("导入 JSON 配置"); import_btn.clicked.connect(self.import_config); left.addWidget(import_btn)
        delete=QPushButton("删除所选配置"); delete.clicked.connect(self.delete_model); left.addWidget(delete)
        if local_only:
            left.addWidget(QLabel("本地模型文件库（GGUF）"))
            self.folder_label=QLabel()
            self.folder_label.setWordWrap(True)
            left.addWidget(self.folder_label)
            folder_btn=QPushButton("选择模型文件夹…"); folder_btn.clicked.connect(self.choose_model_folder); left.addWidget(folder_btn)
            scan_btn=QPushButton("扫描文件夹中的 GGUF 模型"); scan_btn.clicked.connect(self.scan_local_models); left.addWidget(scan_btn)
            self.file_models=QListWidget(); self.file_models.setMinimumHeight(130)
            self.file_models.itemDoubleClicked.connect(self.use_local_model_file)
            left.addWidget(self.file_models,1)
            use_file=QPushButton("使用选中的模型文件"); use_file.clicked.connect(lambda:self.use_local_model_file(self.file_models.currentItem()))
            left.addWidget(use_file)
            self.scan_local_models()
        root.addLayout(left,1)
        formw=QWidget(); form=QFormLayout(formw)
        self.name=QLineEdit()
        self.provider=QComboBox()
        for label,value in PROVIDERS:
            if not local_only or value.startswith("local_"): self.provider.addItem(label,value)
        self.provider.currentIndexChanged.connect(self.on_provider_changed)
        self.preset=QComboBox(); self.preset.addItem("选择本地服务预设…","")
        for label in PRESETS: self.preset.addItem(label,label)
        self.preset.currentIndexChanged.connect(self.apply_preset)
        self.base=QLineEdit("https://api.openai.com/v1"); self.model=QLineEdit()
        self.key=QLineEdit(); self.key.setEchoMode(QLineEdit.Password); self.key.setPlaceholderText("本地服务通常可留空；输入新密钥会覆盖已保存密钥")
        self.temp=QDoubleSpinBox(); self.temp.setRange(0,2); self.temp.setSingleStep(.1); self.temp.setValue(.8)
        self.maxout=QSpinBox(); self.maxout.setRange(1,200000); self.maxout.setValue(2048)
        self.context=QSpinBox(); self.context.setRange(1024,2000000); self.context.setValue(8192)
        self.enabled=QCheckBox("启用此模型"); self.enabled.setChecked(True)
        self.default=QCheckBox("设为默认模型")
        self.prompt=QTextEdit(); self.prompt.setPlaceholderText("可选：模型专属补充提示词")
        form.addRow("显示名称",self.name); form.addRow("服务类型",self.provider)
        if local_only: form.addRow("快速预设",self.preset)
        form.addRow("Base URL",self.base); form.addRow("模型 ID",self.model)
        self.fetch_models=QPushButton("从服务获取模型列表"); self.fetch_models.clicked.connect(self.fetch_model_list)
        form.addRow("",self.fetch_models)
        form.addRow("API Key",self.key); form.addRow("温度",self.temp); form.addRow("最大输出 Token",self.maxout)
        form.addRow("上下文窗口",self.context)
        self.runtime_mode=QComboBox()
        self.runtime_mode.addItem("软件自动管理（自动下载并启动）","managed")
        self.runtime_mode.addItem("使用已有 llama-server.exe","manual")
        self.runtime_mode.addItem("连接外部已启动服务","external")
        self.runtime_mode.currentIndexChanged.connect(self.on_runtime_mode_changed)
        self.runtime_executable=QLineEdit()
        runtime_browse=QPushButton("选择 llama-server.exe…")
        runtime_browse.clicked.connect(self.choose_runtime_executable)
        runtime_path_row=QWidget(); runtime_path_layout=QHBoxLayout(runtime_path_row)
        runtime_path_layout.setContentsMargins(0,0,0,0)
        runtime_path_layout.addWidget(self.runtime_executable,1); runtime_path_layout.addWidget(runtime_browse)
        self.runtime_path_row=runtime_path_row
        self.runtime_browse=runtime_browse
        self.runtime_mode_label=QLabel("llama.cpp 运行方式")
        self.runtime_path_label=QLabel("运行程序")
        form.addRow(self.runtime_mode_label,self.runtime_mode)
        form.addRow(self.runtime_path_label,self.runtime_path_row)
        form.addRow("状态",self.enabled); form.addRow("默认模型",self.default)
        form.addRow("补充系统提示词",self.prompt)
        root.addWidget(formw,3)
        buttons=QHBoxLayout(); self.test=QPushButton("测试连接"); self.test.clicked.connect(self.test_connection)
        save=QPushButton("保存配置"); save.clicked.connect(self.save)
        buttons.addWidget(self.test); buttons.addStretch(1); buttons.addWidget(save); form.addRow(buttons)
        self.refresh()

    def _visible_configs(self):
        configs=self.db.list_model_configs()
        return [c for c in configs if not self.local_only or str(c.get("provider","")).startswith("local_")]

    def refresh(self, select_id=None):
        self.list.clear()
        for cfg in self._visible_configs():
            label=cfg['display_name'] + ("（默认）" if cfg['is_default'] else "") + ("" if cfg['enabled'] else "（已禁用）")
            item=QListWidgetItem(label); item.setData(Qt.UserRole,cfg['model_config_id']); self.list.addItem(item)
            if cfg['model_config_id']==select_id: self.list.setCurrentItem(item)
        if self.list.count() and self.list.currentRow()<0: self.list.setCurrentRow(0)
        if not self.list.count(): self.new_model()

    def choose_model_folder(self):
        current=str(model_directory(self.db))
        path=QFileDialog.getExistingDirectory(self,"选择本地模型文件夹",current)
        if not path: return
        try:
            set_model_directory(self.db,path)
            self.scan_local_models()
        except Exception as e: QMessageBox.warning(self,"文件夹设置失败",str(e))

    def _scanned_local_models(self):
        if not self.local_only:
            return []
        return [
            data for index in range(self.file_models.count())
            if isinstance((data := self.file_models.item(index).data(Qt.UserRole)), dict)
        ]

    def scan_local_models(self):
        if not self.local_only: return
        folder=model_directory(self.db)
        self.folder_label.setText(f"当前目录：{folder}")
        self.file_models.clear()
        models=scan_gguf_models(folder)
        for model in models:
            item=QListWidgetItem(f"{model['name']}  ·  {model['size_text']}")
            item.setData(Qt.UserRole,model)
            self.file_models.addItem(item)
        if not models:
            self.file_models.addItem("未发现 GGUF 文件。可将模型放入此目录，或选择其他文件夹。")

    def use_local_model_file(self,item):
        if item is None: return
        model=item.data(Qt.UserRole)
        if not isinstance(model,dict): return
        self.name.setText(model["name"])
        self.model.setText(model["name"]); self.selected_model_path=model["path"]
        self.provider.setCurrentIndex(max(0,self.provider.findData("local_llama_cpp")))
        self.base.setText("http://127.0.0.1:9931/v1")
        QMessageBox.information(self,"已载入模型文件","已选择 GGUF 文件。保存配置后，世界系统会在启动时自动准备 llama.cpp 并加载该模型。首次准备运行环境需要联网下载官方运行包。")

    def choose_runtime_executable(self):
        path,_=QFileDialog.getOpenFileName(self,"选择 llama-server.exe","","llama-server.exe (llama-server.exe)")
        if path: self.runtime_executable.setText(path)

    def on_runtime_mode_changed(self,index):
        mode=self.runtime_mode.currentData()
        visible=self.provider.currentData()=="local_llama_cpp" and mode=="manual"
        self.runtime_path_label.setVisible(visible)
        self.runtime_path_row.setVisible(visible)

    def on_provider_changed(self, index):
        provider=self.provider.currentData()
        self.runtime_mode_label.setVisible(provider=="local_llama_cpp")
        self.runtime_mode.setVisible(provider=="local_llama_cpp")
        self.on_runtime_mode_changed(self.runtime_mode.currentIndex())
        defaults={value:url for url,value in PRESETS.values()}
        if provider in defaults and (not self.base.text().strip() or self.base.text().startswith("https://api.openai.com")):
            self.base.setText(defaults[provider])

    def apply_preset(self,index):
        preset=self.preset.currentData()
        if preset not in PRESETS: return
        url,provider=PRESETS[preset]
        self.base.setText(url)
        self.provider.setCurrentIndex(max(0,self.provider.findData(provider)))
        if not self.name.text().strip(): self.name.setText(preset)

    def import_config(self):
        path,_=QFileDialog.getOpenFileName(self,"导入模型配置","","JSON 文件 (*.json)")
        if not path: return
        try:
            data=json.loads(Path(path).read_text(encoding="utf-8-sig"))
            parsed = parse_imported_model_configs(data, self.local_only)
            imported = 0
            for cfg, api_key in parsed:
                mid = self.db.save_model_config(cfg)
                if api_key:
                    self.secret_store.set_secret(mid, api_key)
                imported += 1
            self.refresh(); QMessageBox.information(self,"导入完成",f"成功导入 {imported} 个模型配置。")
        except Exception as e: QMessageBox.warning(self,"导入失败",str(e))

    def new_model(self):
        self.current_id=None; self.selected_model_path=None; self.name.clear(); self.model.clear(); self.key.clear()
        self.provider.setCurrentIndex(0)
        if self.local_only: self.preset.setCurrentIndex(0)
        self.base.setText("http://127.0.0.1:9931/v1" if self.local_only else "https://api.openai.com/v1")
        self.temp.setValue(.8); self.maxout.setValue(2048); self.context.setValue(8192)
        self.enabled.setChecked(True); self.default.setChecked(not bool(self._visible_configs())); self.prompt.clear()
        self.runtime_mode.setCurrentIndex(0); self.runtime_executable.clear(); self.on_runtime_mode_changed(0)
        self.list.clearSelection()

    def load_selected(self, current, previous=None):
        if not current: return
        mid=current.data(Qt.UserRole); cfg=self.db.get_model_config(mid)
        if not cfg: return
        self.current_id=mid; self.name.setText(cfg['display_name']); self.base.setText(cfg['base_url'])
        self.model.setText(cfg['model_id'])
        saved_path = self.db.get_setting('local_model_path_'+mid, '') or None
        self.selected_model_path = recover_local_model_selection(
            cfg['model_id'], saved_path, self._scanned_local_models()
        ) or None
        self.key.clear()
        idx=self.provider.findData(cfg.get("provider","openai_compatible"))
        if idx>=0: self.provider.setCurrentIndex(idx)
        mode=self.db.get_setting("llama_runtime_mode_"+mid,"managed")
        mode_idx=self.runtime_mode.findData(mode)
        self.runtime_mode.setCurrentIndex(max(0,mode_idx))
        self.runtime_executable.setText(self.db.get_setting("llama_runtime_executable_"+mid,"") or "")
        self.on_runtime_mode_changed(self.runtime_mode.currentIndex())
        self.temp.setValue(cfg['temperature']); self.maxout.setValue(cfg['max_output_tokens'])
        self.context.setValue(cfg['context_window']); self.enabled.setChecked(bool(cfg['enabled']))
        self.default.setChecked(bool(cfg['is_default'])); self.prompt.setPlainText(cfg['system_prompt'])

    def _values(self):
        if not self.name.text().strip() or not self.base.text().strip() or not self.model.text().strip():
            raise ValueError("显示名称、Base URL 和模型 ID 均为必填项")
        base_url = validate_model_base_url(self.base.text())
        if self.maxout.value()>=self.context.value(): raise ValueError("最大输出长度必须小于上下文窗口")
        return {"model_config_id":self.current_id,"display_name":self.name.text().strip(),
            "provider":self.provider.currentData(),"base_url":base_url,"model_id":self.model.text().strip(),
            "enabled":self.enabled.isChecked(),"is_default":self.default.isChecked(),
            "temperature":self.temp.value(),"max_output_tokens":self.maxout.value(),
            "context_window":self.context.value(),"system_prompt":self.prompt.toPlainText()}

    def save(self):
        try:
            cfg=self._values()
            runtime_mode = self.runtime_mode.currentData()
            saved_model_path = ""
            if self.provider.currentData() == "local_llama_cpp":
                self.selected_model_path = recover_local_model_selection(
                    cfg["model_id"], self.selected_model_path, self._scanned_local_models()
                ) or None
                saved_model_path = validate_local_model_selection(
                    cfg["model_id"], self.selected_model_path, runtime_mode
                )
            mid=self.db.save_model_config(cfg)
            if self.key.text().strip(): self.secret_store.set_secret(mid,self.key.text().strip())
            self.current_id=mid
            if self.provider.currentData()=='local_llama_cpp':
                self.db.set_setting("llama_runtime_mode_"+mid,runtime_mode)
                self.db.set_setting("llama_runtime_executable_"+mid,self.runtime_executable.text().strip())
            self.db.set_setting('local_model_path_'+mid,saved_model_path)
            if cfg["is_default"]:
                self.db.set_setting("selected_model_id",mid)
            self.key.clear(); self.refresh(mid); self.on_runtime_mode_changed(self.runtime_mode.currentIndex())
            QMessageBox.information(self,"保存成功","模型配置已保存在本机。API Key 保存至系统凭据库。")
        except Exception as e: QMessageBox.warning(self,"无法保存",str(e))

    def delete_model(self):
        item=self.list.currentItem()
        if not item: return
        mid=item.data(Qt.UserRole)
        if QMessageBox.question(self,"确认删除","确定删除该模型配置吗？") != QMessageBox.Yes: return
        self.db.delete_model_config(mid); self.secret_store.delete_secret(mid); self.db.set_setting('local_model_path_'+mid,''); self.refresh()

    def fetch_model_list(self):
        try:
            key=self.key.text().strip() or self.secret_store.get_secret(self.current_id or "") or ""
            self.fetch_models.setEnabled(False); self.fetch_models.setText("正在获取…")
            self.models_worker=ModelsWorker(self.base.text().strip(),key)
            self.models_worker.loaded.connect(self.models_loaded)
            self.models_worker.failed.connect(self.models_failed)
            self.models_worker.start()
        except Exception as e: self.models_failed(str(e))

    def models_loaded(self, models):
        self.fetch_models.setEnabled(True); self.fetch_models.setText("从服务获取模型列表")
        if not models:
            QMessageBox.information(self,"模型列表","服务没有返回可用模型，请手动填写模型 ID。"); return
        choice,ok=QInputDialog.getItem(self,"选择模型","请选择服务返回的模型：",models,0,False)
        if ok: self.model.setText(choice)

    def models_failed(self,error):
        self.fetch_models.setEnabled(True); self.fetch_models.setText("从服务获取模型列表")
        QMessageBox.warning(self,"获取模型列表失败",error)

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
        workers=[getattr(self,"worker",None),getattr(self,"models_worker",None)]
        if any(w is not None and w.isRunning() for w in workers):
            QMessageBox.information(self,"任务进行中","当前 AI 请求尚未完成，请等待任务结束后再关闭窗口。")
            event.ignore(); return
        event.accept()
