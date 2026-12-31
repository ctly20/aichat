"""Download and manage the official Windows llama.cpp runtime on first use."""
import json
import os
import shutil
import socket
import subprocess
import time
import uuid
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from core.database import APP_DIR
from ai.hardware_profile import detect_hardware, recommend_runtime

RUNTIME_ROOT = APP_DIR / "runtime" / "llama.cpp"
RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=20"
USER_AGENT = "WorldSystem-LocalRuntime/1.0"


class RuntimeErrorDetail(RuntimeError):
    pass


def _normalize_tensor_split(value):
    """Validate and canonicalize llama.cpp's comma-separated GPU weights."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) < 2:
        raise RuntimeErrorDetail("多 GPU 分配比例至少需要两个正数，例如 1,1。")
    try:
        values = [float(part) for part in parts]
    except ValueError as exc:
        raise RuntimeErrorDetail("多 GPU 分配比例格式无效，请使用例如 1,1 或 3,1。") from exc
    import math
    if any(not math.isfinite(number) or number <= 0 for number in values):
        raise RuntimeErrorDetail("多 GPU 分配比例必须全部为有限的正数，例如 1,1。")
    return ",".join(format(number, ".15g") for number in values)


def _request(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def _windows_asset(releases, backend):
    for release in releases:
        assets = release.get("assets", [])
        if backend == "cuda":
            main = next((a for a in assets if "bin-win-cuda-12.4-x64.zip" in a.get("name", "").lower()), None)
            cudart = next((a for a in assets if "cudart-llama-bin-win-cuda-12.4-x64.zip" in a.get("name", "").lower()), None)
            if main and cudart:
                return release.get("tag_name", "latest"), [main, cudart]
        if backend == "vulkan":
            vulkan = next((a for a in assets if "bin-win-vulkan-x64.zip" in a.get("name", "").lower()), None)
            if vulkan:
                return release.get("tag_name", "latest"), [vulkan]
        if backend == "cpu":
            cpu = next((a for a in assets if "bin-win-cpu-x64.zip" in a.get("name", "").lower()), None)
            if cpu:
                return release.get("tag_name", "latest"), [cpu]
    raise RuntimeErrorDetail(f"未能从 llama.cpp 官方发布页找到 Windows x64 的 {backend} 运行包。")


class LocalRuntimeManager:
    def __init__(self, root=None):
        self.root = Path(root) if root else RUNTIME_ROOT
        self.process = None
        self.log_handle = None
        self.current_model_path = None
        self.server_url = "http://127.0.0.1:9931"
        self.last_recommendation = None

    def _runtime_dir(self, tag, asset_name):
        name = asset_name.lower()
        flavor = "cuda" if "cuda" in name else "vulkan" if "vulkan" in name else "cpu"
        return self.root / f"{tag}-{flavor}"

    def _find_server(self, folder):
        matches = list(Path(folder).rglob("llama-server.exe"))
        return matches[0] if matches else None

    def _find_installed_runtime(self, backend="cpu"):
        if not self.root.exists():
            return None
        flavors = {"cuda": ("cuda", "vulkan", "cpu"),
                   "vulkan": ("vulkan", "cpu"),
                   "cpu": ("cpu",)}.get(backend, ("cpu",))
        for flavor in flavors:
            folders = sorted(
                (p for p in self.root.iterdir() if p.is_dir() and p.name.endswith("-" + flavor)),
                key=lambda p: p.name, reverse=True
            )
            for folder in folders:
                if not (folder / "runtime.complete").is_file():
                    continue
                server = self._find_server(folder)
                if server:
                    return server, flavor
        return None

    @staticmethod
    def _promote_staged_runtime(staging, target):
        """Replace a runtime only after staging is complete, restoring it on failure."""
        staging = Path(staging)
        target = Path(target)
        backup = target.with_name(target.name + ".previous-" + uuid.uuid4().hex)
        had_target = target.exists()
        if had_target:
            target.replace(backup)
        try:
            staging.replace(target)
        except Exception:
            if had_target and backup.exists() and not target.exists():
                backup.replace(target)
            raise
        else:
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)

    def _download_runtime(self, backend="cpu"):
        installed = self._find_installed_runtime(backend)
        if installed:
            return installed
        try:
            with _request(RELEASES_API, timeout=25) as response:
                releases = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise RuntimeErrorDetail(f"无法读取 llama.cpp 官方版本信息：{exc}") from exc

        tag, assets = _windows_asset(releases, backend)
        asset = assets[0]
        target = self._runtime_dir(tag, asset["name"])
        self.root.mkdir(parents=True, exist_ok=True)
        archives = []
        try:
            staging = target.with_name(target.name + "." + uuid.uuid4().hex + ".extracting")
            staging.mkdir(parents=True, exist_ok=False)
            for download_asset in assets:
                archive = self.root / f"{tag}-{uuid.uuid4().hex}-{download_asset['name']}"
                # Track the destination before opening it so interrupted downloads are cleaned up too.
                archives.append(archive)
                req = urllib.request.Request(download_asset["browser_download_url"], headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=180) as response, archive.open("wb") as output:
                    shutil.copyfileobj(response, output)
                if archive.stat().st_size < 1024:
                    raise RuntimeErrorDetail(f"下载的运行组件不完整：{download_asset['name']}")
                with zipfile.ZipFile(archive) as bundle:
                    root_resolved = staging.resolve()
                    for member in bundle.infolist():
                        destination = (staging / member.filename).resolve()
                        if root_resolved not in destination.parents and destination != root_resolved:
                            raise RuntimeErrorDetail("运行包包含不安全的文件路径，已停止解压。")
                    bundle.extractall(staging)
            server = self._find_server(staging)
            if not server:
                raise RuntimeErrorDetail("运行包中没有找到 llama-server.exe。")
            (staging / "runtime.complete").write_text(tag, encoding="utf-8")
            self._promote_staged_runtime(staging, target)
            for archive in archives:
                archive.unlink(missing_ok=True)
            server = self._find_server(target)
            return server, backend
        except Exception as exc:
            for archive in archives:
                archive.unlink(missing_ok=True)
            if "staging" in locals() and staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise RuntimeErrorDetail(f"下载或安装 llama.cpp 运行环境失败：{exc}") from exc

    @staticmethod
    def _port_available(port):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", int(port)))
            return True
        except OSError:
            return False

    @staticmethod
    def _health(url, timeout=1.5):
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=timeout) as response:
                return response.status == 200
        except Exception:
            return False

    @staticmethod
    def _has_vulkan():
        windows = Path(os.environ.get("WINDIR", "C:/Windows"))
        return (windows / "System32" / "vulkan-1.dll").is_file() or bool(shutil.which("vulkan-1.dll"))

    @staticmethod
    def _has_nvidia():
        executable = shutil.which("nvidia-smi")
        if not executable:
            return False
        try:
            result = subprocess.run([executable, "-L"], capture_output=True, timeout=5, check=False)
            return result.returncode == 0 and bool(result.stdout.strip())
        except Exception:
            return False

    def start_server(self, model_path, model_alias, context_window=8192, port=9931, runtime_mode="managed", executable_path="", compute_settings=None):
        model = Path(model_path).expanduser().resolve() if runtime_mode != "external" else None
        base = f"http://127.0.0.1:{int(port)}"
        if self.process and self.process.poll() is None:
            if model is not None and self.current_model_path == str(model) and self._health(base):
                return base, "本地模型已在运行"
            self.stop_server()
        # An externally managed llama-server already owns its model. Connecting to
        # it must not require the same GGUF file to be registered in this app.
        if runtime_mode == "external":
            if self._health(base):
                self.server_url = base
                return base, "已连接外部玩家手动启动的 llama.cpp 服务"
            raise RuntimeErrorDetail(f"未检测到外部 llama.cpp 服务：{base}。请先启动 llama-server，或切换为软件自动管理。")
        if not model.is_file() or model.suffix.lower() != ".gguf":
            raise RuntimeErrorDetail("本地模型文件不存在，或不是 GGUF 格式。")
        if self._health(base):
            return base, "检测到已有本地模型服务"
        if not self._port_available(port):
            available = next((p for p in range(int(port) + 1, int(port) + 21) if self._port_available(p)), None)
            if available is None:
                raise RuntimeErrorDetail("默认本地 AI 端口已被占用，且附近没有可用端口。")
            port = available
            base = f"http://127.0.0.1:{int(port)}"

        profile = detect_hardware()
        profile["vulkan_available"] = self._has_vulkan()
        recommendation = recommend_runtime(model, context_window, profile)
        self.last_recommendation = recommendation
        backend = recommendation["backend"]
        effective_context = recommendation["context_window"]
        compute_settings = compute_settings or {}
        requested_backend = compute_settings.get("mode", "auto")
        if requested_backend in ("cpu", "cuda", "vulkan"):
            backend = requested_backend
            recommendation["backend"] = backend
            recommendation["gpu_layers"] = 0 if backend == "cpu" else int(compute_settings.get("gpu_layers", 99))
            recommendation["reason"] += f" 玩家手动指定后端：{backend}。"
        elif requested_backend != "auto":
            raise RuntimeErrorDetail("算力设置中的运行后端无效。")
        cpu_threads = int(compute_settings.get("cpu_threads", 0) or 0)
        if cpu_threads < 0 or cpu_threads > 256:
            raise RuntimeErrorDetail("CPU 线程数必须在 0 到 256 之间。")
        tensor_split = _normalize_tensor_split(compute_settings.get("tensor_split", ""))
        if runtime_mode == "manual":
            server = Path(executable_path).expanduser().resolve() if executable_path else None
            if not server or not server.is_file() or server.name.casefold() != "llama-server.exe":
                raise RuntimeErrorDetail("请在本地 AI 管理中选择有效的 llama-server.exe。")
            backend = "manual"
            recommendation["gpu_layers"] = (99 if requested_backend == "auto" else int(compute_settings.get("gpu_layers", 99))) if recommendation["backend"] in ("cuda", "vulkan") else 0
        elif runtime_mode == "managed":
            try:
                server, backend = self._download_runtime(backend)
                recommendation["backend"] = backend
                recommendation["gpu_layers"] = (99 if requested_backend == "auto" else int(compute_settings.get("gpu_layers", 99))) if backend in ("cuda", "vulkan") else 0
            except Exception as first_error:
                if backend == "cpu":
                    raise
                server, backend = self._download_runtime("cpu")
                recommendation["backend"] = "cpu"
                recommendation["gpu_layers"] = 0
                recommendation["reason"] += " GPU 运行包准备失败，已回退 CPU：" + str(first_error)
        else:
            raise RuntimeErrorDetail(f"不支持的 llama.cpp 运行方式：{runtime_mode}")
        attempts = [(server, backend)]
        last_error = None
        for executable, active_backend in attempts:
            use_gpu = active_backend in ("cuda", "vulkan") or (active_backend == "manual" and recommendation.get("gpu_layers", 0) > 0)
            log_path = self.root / "llama-server.log"
            command = [
                str(executable), "--model", str(model), "--alias", str(model_alias),
                "--host", "127.0.0.1", "--port", str(int(port)),
                "--ctx-size", str(int(effective_context)),
                "--n-gpu-layers", str(recommendation["gpu_layers"] if active_backend == backend else (99 if use_gpu else 0)),
            ]
            if cpu_threads > 0:
                command.extend(["--threads", str(cpu_threads)])
            if tensor_split and use_gpu:
                command.extend(["--tensor-split", tensor_split])
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            log = None
            try:
                # Manual llama-server paths may be outside the managed runtime
                # directory. Always prepare the log directory before opening it.
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log = open(log_path, "a", encoding="utf-8", errors="replace")
                process = subprocess.Popen(command, cwd=str(executable.parent),
                    stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        last_error = f"llama-server 已退出（代码 {process.returncode}），日志：{log_path}"
                        break
                    if self._health(base):
                        self.process = process
                        self.log_handle = log
                        self.server_url = base
                        self.current_model_path = str(model)
                        if active_backend != recommendation["backend"]:
                            recommendation["backend"] = active_backend
                            recommendation["gpu_layers"] = 99 if use_gpu else 0
                            recommendation["reason"] += f" 首选后端启动失败，已自动回退到 {active_backend}。"
                        reason = recommendation["reason"]
                        return base, ("手动指定的 llama-server" if active_backend == "manual" else "NVIDIA CUDA 加速" if active_backend == "cuda" else "Vulkan GPU 加速" if active_backend == "vulkan" else "CPU 模式") + f"；上下文 {effective_context}；{reason}"
                    time.sleep(0.5)
                else:
                    last_error = f"llama-server 启动超时，日志：{log_path}"
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                log.close()
                log = None
            except Exception as exc:
                if log is not None:
                    try:
                        log.close()
                    except Exception:
                        pass
                last_error = str(exc)
            if use_gpu:
                next_backend = "vulkan" if active_backend == "cuda" and self._has_vulkan() else "cpu"
                if next_backend not in [kind for _, kind in attempts]:
                    try:
                        fallback_server, _ = self._download_runtime(next_backend)
                        attempts.append((fallback_server, next_backend))
                    except Exception as exc:
                        last_error = f"{last_error}；{next_backend} 回退运行包准备失败：{exc}"
                        if next_backend == "vulkan" and "cpu" not in [kind for _, kind in attempts]:
                            try:
                                cpu_server, _ = self._download_runtime("cpu")
                                attempts.append((cpu_server, "cpu"))
                            except Exception as cpu_exc:
                                last_error = f"{last_error}；CPU 回退运行包准备失败：{cpu_exc}"
        raise RuntimeErrorDetail(last_error or "llama-server 启动失败。")

    def stop_server(self):
        process = self.process
        self.process = None
        self.current_model_path = None
        try:
            if process is not None:
                try:
                    running = process.poll() is None
                except Exception:
                    running = False
                if running:
                    try:
                        process.terminate()
                    except OSError:
                        # The process may have exited between poll() and terminate().
                        pass
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        try:
                            process.kill()
                        except OSError:
                            pass
                        try:
                            process.wait(timeout=5)
                        except (subprocess.TimeoutExpired, OSError):
                            pass
                    except OSError:
                        pass
        finally:
            if self.log_handle:
                try:
                    self.log_handle.close()
                except Exception:
                    pass
                self.log_handle = None
