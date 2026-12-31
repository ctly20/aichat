from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit
from ai.hardware_profile import detect_hardware


class HardwareDialog(QDialog):
    """Read-only hardware inventory with an explicit refresh action."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("硬件检测与算力管理")
        self.resize(620, 560)
        layout = QVBoxLayout(self)
        intro = QLabel("自动识别处理器、系统内存和显卡。无法取得的遥测数据会明确标记为不可用。")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setMinimumHeight(380)
        layout.addWidget(self.report, 1)
        row = QHBoxLayout()
        self.refresh_button = QPushButton("重新检测硬件")
        self.refresh_button.clicked.connect(self.refresh)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        row.addWidget(self.refresh_button)
        row.addStretch(1)
        row.addWidget(close_button)
        layout.addLayout(row)
        self.refresh()

    @staticmethod
    def _value(value, suffix=""):
        return f"{value}{suffix}" if value is not None else "无法获取"

    def refresh(self):
        self.refresh_button.setEnabled(False)
        try:
            profile = detect_hardware()
            cpu = profile.get("cpu") or {}
            lines = [
                "【CPU】",
                f"型号：{cpu.get('name') or '无法识别'}",
                f"物理核心：{self._value(cpu.get('physical_cores'))}",
                f"逻辑处理器 / 线程：{self._value(cpu.get('logical_processors'))}",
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
                lines.append("未识别到独立或集成显卡，或当前系统未提供设备信息。")
            lines.extend([
                "",
                "【计算后端】",
                f"NVIDIA CUDA 设备：{'已检测到' if profile.get('nvidia_available') else '未检测到'}",
                f"Vulkan 运行时：{'已检测到' if profile.get('vulkan_available') else '未检测到'}",
                "",
                "说明：显卡型号识别不等于推理后端一定可用。实际可用的 CUDA/Vulkan 能力还取决于驱动、运行库和 llama.cpp 构建版本。外部 Ollama、LM Studio 等服务的算力分配由对应服务自身控制。",
            ])
            self.report.setPlainText("\n".join(lines))
        except Exception as exc:
            self.report.setPlainText(f"硬件检测失败：{exc}")
        finally:
            self.refresh_button.setEnabled(True)
