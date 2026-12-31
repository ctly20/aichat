"""Cross-platform hardware inventory and conservative llama.cpp recommendations.

Detection is best-effort: unavailable telemetry is represented as None, never
as fabricated zeroes. NVIDIA telemetry comes from nvidia-smi; Windows CIM is
used to identify CPU and non-NVIDIA display adapters without optional packages.
"""
import csv
import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path


def _run_json_command(command, timeout=6):
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _system_memory():
    """Return physical RAM total and available GiB when the OS exposes them."""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return {
                    "ram_gib": round(status.ullTotalPhys / (1024 ** 3), 1),
                    "ram_available_gib": round(status.ullAvailPhys / (1024 ** 3), 1),
                    "ram_used_percent": int(status.dwMemoryLoad),
                }
        except Exception:
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        total = pages * page_size
        available = None
        if hasattr(os, "sysconf") and "SC_AVPHYS_PAGES" in getattr(os, "sysconf_names", {}):
            available = os.sysconf("SC_AVPHYS_PAGES") * page_size
        return {
            "ram_gib": round(total / (1024 ** 3), 1),
            "ram_available_gib": round(available / (1024 ** 3), 1) if available else None,
            "ram_used_percent": round((1 - available / total) * 100) if available and total else None,
        }
    except (AttributeError, OSError, ValueError):
        return {"ram_gib": None, "ram_available_gib": None, "ram_used_percent": None}


def _system_memory_gib():
    """Backward-compatible total-RAM helper."""
    return _system_memory()["ram_gib"]


_CPU_SAMPLE = None


def _cpu_utilization():
    """Best-effort CPU utilization percentage from OS counters."""
    global _CPU_SAMPLE
    try:
        if os.name == "nt":
            import ctypes

            class FILETIME(ctypes.Structure):
                _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

            idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            ):
                return None
            def ticks(value):
                return (value.high << 32) | value.low
            current = (ticks(idle), ticks(kernel), ticks(user))
        else:
            stat = Path("/proc/stat")
            if not stat.is_file():
                return None
            values = stat.read_text(errors="ignore").splitlines()[0].split()[1:]
            numbers = [int(value) for value in values]
            current = (numbers[3], sum(numbers), sum(numbers[1:]))
    except (OSError, ValueError, AttributeError):
        return None
    previous = _CPU_SAMPLE
    _CPU_SAMPLE = current
    if previous is None:
        return None
    idle_delta = current[0] - previous[0]
    total_delta = current[1] - previous[1]
    if total_delta <= 0 or idle_delta < 0:
        return None
    return max(0, min(100, round((1 - idle_delta / total_delta) * 100)))


def _cpu_info():
    logical = os.cpu_count()
    info = {
        "name": platform.processor() or platform.machine() or "CPU（型号未识别）",
        "physical_cores": None,
        "logical_processors": logical,
        "utilization_percent": _cpu_utilization(),
    }
    if os.name == "nt":
        rows = _run_json_command([
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "Get-CimInstance Win32_Processor | Select-Object -First 1 Name,NumberOfCores,NumberOfLogicalProcessors | ConvertTo-Json -Compress",
        ])
        if isinstance(rows, dict):
            info["name"] = str(rows.get("Name") or info["name"]).strip()
            info["physical_cores"] = rows.get("NumberOfCores")
            info["logical_processors"] = rows.get("NumberOfLogicalProcessors") or logical
    elif Path("/proc/cpuinfo").is_file():
        try:
            for line in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
                if line.lower().startswith("model name") and ":" in line:
                    info["name"] = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
    try:
        info["physical_cores"] = int(info["physical_cores"]) if info["physical_cores"] is not None else None
    except (TypeError, ValueError):
        info["physical_cores"] = None
    try:
        info["logical_processors"] = int(info["logical_processors"]) if info["logical_processors"] is not None else None
    except (TypeError, ValueError):
        info["logical_processors"] = logical
    return info


def _nvidia_gpus():
    """Read NVIDIA model, VRAM and live utilization from nvidia-smi."""
    executable = shutil.which("nvidia-smi")
    if not executable:
        return []
    try:
        result = subprocess.run(
            [executable, "--query-gpu=index,name,memory.total,memory.used,memory.free,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return []
        devices = []
        for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
            parts = [part.strip() for part in row]
            if len(parts) < 6 or not parts[1]:
                continue

            def mib_value(value):
                match = re.fullmatch(r"\\s*(\\d+)\\s*(?:MiB)?\\s*", value, re.I)
                return int(match.group(1)) if match else None

            total, used, free = (mib_value(value) for value in parts[2:5])
            try:
                utilization = int(parts[5].strip().rstrip("%"))
                if not 0 <= utilization <= 100:
                    utilization = None
            except ValueError:
                utilization = None
            devices.append({
                "index": parts[0], "name": parts[1], "vendor": "NVIDIA",
                "vram_total_gib": round(total / 1024, 2) if total is not None else None,
                "vram_used_gib": round(used / 1024, 2) if used is not None else None,
                "vram_free_gib": round(free / 1024, 2) if free is not None else None,
                "utilization_percent": utilization, "telemetry": "nvidia-smi",
            })
        return devices
    except (OSError, subprocess.SubprocessError):
        return []


def _windows_display_adapters():
    """Identify AMD/Intel/other adapters; CIM cannot reliably report free VRAM."""
    if os.name != "nt":
        return []
    rows = _run_json_command([
        "powershell", "-NoProfile", "-NonInteractive", "-Command",
        "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
    ])
    if not rows:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    devices = []
    for row in rows if isinstance(rows, list) else []:
        name = str(row.get("Name") or "").strip()
        if not name:
            continue
        vendor = ("NVIDIA" if re.search(r"NVIDIA|GeForce|Quadro", name, re.I)
                  else "AMD" if re.search(r"AMD|Radeon|ATI", name, re.I)
                  else "Intel" if re.search(r"Intel|Arc|UHD|Iris", name, re.I)
                  else "其他")
        raw_memory = row.get("AdapterRAM")
        try:
            total = int(raw_memory) if raw_memory is not None else 0
        except (TypeError, ValueError):
            total = 0
        devices.append({
            "name": name, "vendor": vendor,
            "vram_total_gib": round(total / (1024 ** 3), 2) if total > 0 else None,
            "vram_used_gib": None, "vram_free_gib": None,
            "utilization_percent": None, "telemetry": "Windows CIM（实时显存/利用率不可用，AdapterRAM 仅作参考）",
            "driver_version": str(row.get("DriverVersion") or ""),
        })
    return devices


def detect_hardware():
    """Return CPU, RAM, and all detectable display adapters."""
    memory = _system_memory()
    nvidia = _nvidia_gpus()
    other = _windows_display_adapters()
    if nvidia:
        known = {str(gpu.get("name", "")).casefold() for gpu in nvidia}
        other = [gpu for gpu in other if gpu.get("vendor") != "NVIDIA"
                 or str(gpu.get("name", "")).casefold() not in known]
    gpus = nvidia + other
    return {
        "cpu": _cpu_info(),
        "ram_gib": memory["ram_gib"],
        "ram_available_gib": memory["ram_available_gib"],
        "ram_used_percent": memory["ram_used_percent"],
        "gpus": gpus,
        "gpu_count": len(gpus),
        "nvidia_available": bool(nvidia),
        "vulkan_available": _has_vulkan_runtime(),
        "detection_notes": [
            "NVIDIA 显存与利用率由 nvidia-smi 提供。" if nvidia else "未取得 NVIDIA nvidia-smi 遥测数据。",
            "AMD/Intel 显卡可识别型号；Windows CIM 通常不提供可靠的实时剩余显存与利用率。",
        ],
    }


def _has_vulkan_runtime():
    if os.name == "nt":
        windows = Path(os.environ.get("WINDIR", "C:/Windows"))
        return (windows / "System32" / "vulkan-1.dll").is_file() or bool(shutil.which("vulkan-1.dll"))
    return bool(shutil.which("vulkaninfo")) or Path("/usr/lib/libvulkan.so.1").exists()


def recommend_runtime(model_path, requested_context=8192, profile=None):
    """Choose a conservative backend/context; GPU layers can coexist with CPU layers."""
    profile = profile or detect_hardware()
    requested = max(1024, int(requested_context or 8192))
    try:
        model_gib = Path(model_path).stat().st_size / (1024 ** 3)
    except OSError:
        model_gib = 0.0

    ram = profile.get("ram_gib")
    gpus = profile.get("gpus") or []
    # Only NVIDIA devices may select the CUDA backend. Keep vendor-less legacy
    # profiles compatible, but never infer NVIDIA from a non-NVIDIA adapter's VRAM.
    nvidia = [gpu for gpu in gpus if gpu.get("vendor") == "NVIDIA"
              or (not gpu.get("vendor") and gpu.get("vram_free_gib") is not None)]
    measured = [gpu for gpu in nvidia if float(gpu.get("vram_free_gib") or 0) > 0]

    if measured:
        free_vram = sum(float(gpu.get("vram_free_gib", 0)) for gpu in measured)
        gpu_names = " + ".join(gpu.get("name", "NVIDIA 显卡") for gpu in measured)
        context_cap = 32768 if free_vram >= 24 else 16384 if free_vram >= 12 else 8192 if free_vram >= 6 else 4096 if free_vram >= 3 else 2048
        if ram is not None and ram < 12:
            context_cap = min(context_cap, 4096)
        context = min(requested, context_cap)
        reserve = (0.55 if context <= 4096 else 0.9 if context <= 8192 else 1.4) + 0.25 * len(measured)
        can_fit = free_vram >= model_gib + reserve
        if can_fit:
            return {"backend": "cuda", "gpu_layers": 99, "context_window": context,
                    "reason": f"检测到 {len(measured)} 张 NVIDIA 显卡（{gpu_names}），合计可用显存 {free_vram:.1f} GB；自动启用 GPU 卸载，剩余层由 CPU 承担；上下文 {context}。",
                    "model_size_gib": round(model_gib, 2)}
        # Partial offload is safer than forcing every layer onto an undersized GPU.
        if free_vram >= 1.5:
            return {"backend": "cuda", "gpu_layers": 1, "context_window": min(context, 4096),
                    "reason": f"检测到 NVIDIA 显卡，但显存不足以完整容纳模型；采用少量 GPU 层卸载，其余由 CPU/RAM 承担。可用显存 {free_vram:.1f} GB。",
                    "model_size_gib": round(model_gib, 2)}
        return {"backend": "cpu", "gpu_layers": 0, "context_window": min(context, 4096),
                "reason": f"NVIDIA 可用显存仅 {free_vram:.1f} GB，不足以安全启用 GPU 卸载，改用 CPU。",
                "model_size_gib": round(model_gib, 2)}

    if gpus and profile.get("vulkan_available"):
        context_cap = 8192 if ram is None or ram > 16 else 4096
        context = min(requested, context_cap)
        names = "、".join(gpu.get("name", "GPU") for gpu in gpus)
        return {"backend": "vulkan", "gpu_layers": 99, "context_window": context,
                "reason": f"检测到图形设备：{names}；系统存在 Vulkan 运行时，尝试 Vulkan GPU 卸载，其余层由 CPU 承担。显存遥测不可用时以启动日志为准。",
                "model_size_gib": round(model_gib, 2)}

    if ram is not None and ram <= 8:
        context_cap = 2048
    elif ram is not None and ram <= 16:
        context_cap = 4096
    elif ram is not None and ram <= 32:
        context_cap = 8192
    else:
        context_cap = 16384
    context = min(requested, context_cap)
    return {"backend": "cpu", "gpu_layers": 0, "context_window": context,
            "reason": f"使用 CPU 推理；系统内存 {ram if ram is not None else '未知'} GB；上下文 {context}。",
            "model_size_gib": round(model_gib, 2)}
