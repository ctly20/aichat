"""Conservative hardware detection and local inference recommendations.

No optional Python packages are required. Missing GPU telemetry never prevents
the application from starting; in that case the runtime uses a safe fallback.
"""
import os
import re
import subprocess
from pathlib import Path


def _system_memory_gib():
    """Return physical RAM in GiB, or None when it cannot be detected."""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return round(status.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round(pages * page_size / (1024 ** 3), 1)
    except (AttributeError, OSError, ValueError):
        return None


def _nvidia_gpus():
    """Read NVIDIA GPU names and memory from nvidia-smi, if available."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return []
        devices = []
        for line in result.stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) != 3:
                continue
            try:
                total_mib = int(re.sub(r"[^0-9]", "", parts[1]))
                free_mib = int(re.sub(r"[^0-9]", "", parts[2]))
            except ValueError:
                continue
            devices.append({
                "name": parts[0],
                "vram_total_gib": round(total_mib / 1024, 2),
                "vram_free_gib": round(free_mib / 1024, 2),
            })
        return devices
    except (OSError, subprocess.SubprocessError):
        return []


def detect_hardware():
    """Return a serializable snapshot of RAM and detected NVIDIA devices."""
    gpus = _nvidia_gpus()
    return {
        "ram_gib": _system_memory_gib(),
        "gpus": gpus,
        "nvidia_available": bool(gpus),
    }


def recommend_runtime(model_path, requested_context=8192, profile=None):
    """Choose a conservative backend/context for the given GGUF file.

    llama.cpp can split layers across multiple CUDA devices. Use aggregate free
    VRAM, but retain a per-device reserve to avoid treating all memory as usable.
    """
    profile = profile or detect_hardware()
    requested = max(1024, int(requested_context or 8192))
    try:
        model_gib = Path(model_path).stat().st_size / (1024 ** 3)
    except OSError:
        model_gib = 0.0

    ram = profile.get("ram_gib")
    gpus = [
        gpu for gpu in (profile.get("gpus") or [])
        if float(gpu.get("vram_free_gib", 0)) > 0
    ]

    if gpus:
        free_vram = sum(float(gpu.get("vram_free_gib", 0)) for gpu in gpus)
        gpu_names = " + ".join(gpu.get("name", "NVIDIA 显卡") for gpu in gpus)
        if free_vram >= 24:
            context_cap = 32768
        elif free_vram >= 12:
            context_cap = 16384
        elif free_vram >= 6:
            context_cap = 8192
        elif free_vram >= 3:
            context_cap = 4096
        else:
            context_cap = 2048
        if ram is not None and ram < 12:
            context_cap = min(context_cap, 4096)
        context = min(requested, context_cap)
        context_reserve = 0.55 if context <= 4096 else 0.9 if context <= 8192 else 1.4
        reserve = context_reserve + 0.25 * len(gpus)
        can_fit = free_vram >= model_gib + reserve
        if can_fit:
            return {
                "backend": "cuda",
                "gpu_layers": 99,
                "context_window": context,
                "reason": (
                    f"检测到 {len(gpus)} 张 NVIDIA 显卡（{gpu_names}），"
                    f"合计可用显存 {free_vram:.1f} GB；上下文自动设为 {context}。"
                ),
                "model_size_gib": round(model_gib, 2),
            }
        return {
            "backend": "cpu",
            "gpu_layers": 0,
            "context_window": min(context, 4096),
            "reason": (
                f"NVIDIA 显卡合计可用显存约 {free_vram:.1f} GB，"
                f"不足以安全容纳约 {model_gib:.1f} GB 的模型及显存余量，"
                "为避免启动时显存溢出，改用 CPU。"
            ),
            "model_size_gib": round(model_gib, 2),
        }

    if ram is not None and ram <= 8:
        context_cap = 2048
    elif ram is not None and ram <= 16:
        context_cap = 4096
    elif ram is not None and ram <= 32:
        context_cap = 8192
    else:
        context_cap = 16384
    context = min(requested, context_cap)
    return {
        "backend": "vulkan" if profile.get("vulkan_available") else "cpu",
        "gpu_layers": 99 if profile.get("vulkan_available") else 0,
        "context_window": context,
        "reason": f"未取得 NVIDIA 显存信息；根据系统内存将上下文设为 {context}。",
        "model_size_gib": round(model_gib, 2),
    }
