import json
from PySide6.QtCore import QThread, Signal, QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QFormLayout, QComboBox, QSpinBox, QLineEdit, QMessageBox, QGroupBox
)
from ai.hardware_profile import detect_hardware
from ai.local_runtime import _normalize_tensor_split


class HardwareDetectionWorker(QThread):
    completed = Signal(dict)
    failed = Signal(str)

    def run(self):
        try:
            self.completed.emit(detect_hardware())
        except Exception as exc:
            self.failed.emit(str(exc))


class HardwareDialog(QDialog):
    """Hardware inventory, live telemetry and persistent llama.cpp controls."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._detection_worker = None
        self.setWindowTitle("硬件检测与算力管理")
        self.resize(700, 760)
        layout = QVBoxLayout(self)
        intro = QLabel("自动识别处理器、系统内存和显卡，并为软件管理的 llama.cpp 保存算力参数。")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setMinimumHeight(260)
        layout.addWidget(self.report, 1)

        group = QGroupBox("llama.cpp 算力配置")
        form = QFormLayout(group)
        self.mode = QComboBox()
        self.mode.addItem("自动推荐", "auto")
        self.mode.addItem("CPU 推理", "cpu")
        self.mode.addItem("CUDA GPU + CPU 混合", "cuda")
        self.mode.addItem("Vulkan GPU + CPU 混合", "vulkan")
        self.gpu_layers = QSpinBox()
        self.gpu_layers.setRange(0, 999)
        self.gpu_layers.setSpecialValueText("0（不卸载到 GPU）")
        self.gpu_layers.setToolTip("99 通常表示尽可能卸载所有可卸载层；也可输入较小数值进行部分卸载。")
        self.cpu_threads = QSpinBox()
        self.cpu_threads.setRange(0, 256)
        self.cpu_threads.setSpecialValueText("自动")
        self.tensor_split = QLineEdit()
        self.tensor_split.setPlaceholderText("留空自动；多卡示例：1,1 或 3,1")
        self.tensor_split.setToolTip("按 GPU 顺序填写权重分配比例，例如 1,1；需与 llama.cpp 可见 GPU 数量对应。")
        form.addRow("运行后端", self.mode)
        form.addRow("GPU 卸载层数", self.gpu_layers)
        form.addRow("CPU 线程数", self.cpu_threads)
        form.addRow("多 GPU 分配比例", self.tensor_split)
        layout.addWidget(group)

        note = QLabel("设置仅作用于软件自动管理或指定 llama-server.exe 的本地 llama.cpp。外部服务（Ollama、LM Studio 等）的算力由服务自身管理。修改后需重启本地模型生效。")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("重新检测")
        self.refresh_button.clicked.connect(self.refresh)
        save_button = QPushButton("保存算力设置")
        save_button.clicked.connect(self.save_settings)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(save_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self._load_settings()
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def _load_settings(self):
        mode = self.db.get_setting("hardware_compute_mode", "auto") or "auto"
        index = self.mode.findData(mode)
        self.mode.setCurrentIndex(max(0, index))
        try:
            self.gpu_layers.setValue(int(self.db.get_setting("hardware_gpu_layers", "99")))
            self.cpu_threads.setValue(int(self.db.get_setting("hardware_cpu_threads", "0")))
        except (TypeError, ValueError):
            self.gpu_layers.setValue(99)
            self.cpu_threads.setValue(0)
        self.tensor_split.setText(self.db.get_setting("hardware_tensor_split", "") or "")

    def save_settings(self):
        try:
            split = _normalize_tensor_split(self.tensor_split.text())
        except Exception as exc:
            QMessageBox.warning(self, "设置无效", str(exc))
            return
        self.tensor_split.setText(split)
        self.db.set_setting("hardware_compute_mode", self.mode.currentData())
        self.db.set_setting("hardware_gpu_layers", self.gpu_layers.value())
        self.db.set_setting("hardware_cpu_threads", self.cpu_threads.value())
        self.db.set_setting("hardware_tensor_split", split)
        QMessageBox.information(self, "已保存", "算力配置已保存。重启本地 llama.cpp 模型后生效。")

    @staticmethod
    def _value(value, suffix=""):
        return f"{value}{suffix}" if value is not None else "无法获取"

    def refresh(self):
        worker = self._detection_worker
        if worker is not None and worker.isRunning():
            return
        self.refresh_button.setEnabled(False)
        worker = HardwareDetectionWorker(self)
        self._detection_worker = worker
        worker.completed.connect(self._show_profile)
        worker.failed.connect(self._show_detection_error)
        worker.finished.connect(lambda: self.refresh_button.setEnabled(True))
        worker.start()

    def _show_profile(self, profile):
        cpu = profile.get("cpu") or {}
        lines = [
            "【CPU】",
            f"型号：{cpu.get('name') or '无法识别'}",
            f"物理核心：{self._value(cpu.get('physical_cores'))}",
            f"逻辑处理器 / 线程：{self._value(cpu.get('logical_processors'))}",
            f"CPU 使用率：{self._value(cpu.get('utilization_percent'), '%')}",
            "",
            "【系统内存】",
            f"总内存：{self._value(profile.get('ram_gib'), ' GB')}",
            f"可用内存：{self._value(profile.get('ram_available_gib'), ' GB')}",
            f"内存占用：{self._value(profile.get('ram_used_percent'), '%')}",
            "",
            f"【显卡】（识别到 {profile.get('gpu_count', len(profile.get('gpus') or []))} 张）",
        ]
        for index, gpu in enumerate(profile.get("gpus") or [], 1):
            lines.extend([
                f"{index}. {gpu.get('name', '未知显卡')}（{gpu.get('vendor', '未知厂商')}）",
                f"   显存总量：{self._value(gpu.get('vram_total_gib'), ' GB')}",
                f"   已用 / 可用显存：{self._value(gpu.get('vram_used_gib'), ' GB')} / {self._value(gpu.get('vram_free_gib'), ' GB')}",
                f"   GPU 使用率：{self._value(gpu.get('utilization_percent'), '%')}",
                f"   数据来源：{gpu.get('telemetry', '未知')}",
            ])
        if not profile.get("gpus"):
            lines.append("未识别到显卡，或当前系统未提供设备信息。")
        lines.extend([
            "",
            "【计算后端】",
            f"NVIDIA CUDA 设备：{'已检测到' if profile.get('nvidia_available') else '未检测到'}",
            f"Vulkan 运行时：{'已检测到' if profile.get('vulkan_available') else '未检测到'}",
            "",
            "实时数据每 3 秒刷新。硬件检测在后台执行，不会阻塞设置窗口；无法取得的遥测显示为“无法获取”。",
        ])
        self.report.setPlainText("\\n".join(lines))

    def _show_detection_error(self, error):
        self.report.setPlainText(f"硬件检测失败：{error}")

    def closeEvent(self, event):
        self.timer.stop()
        worker = self._detection_worker
        if worker is not None and worker.isRunning():
            worker.wait()
        super().closeEvent(event)
