import unittest
from ai.local_runtime import _windows_asset


class LocalRuntimeAssetTests(unittest.TestCase):
    def setUp(self):
        self.releases = [
            {
                "tag_name": "b-test",
                "assets": [
                    {"name": "llama-b-test-bin-win-cpu-x64.zip", "browser_download_url": "https://example.test/cpu.zip"},
                    {"name": "llama-b-test-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://example.test/cuda.zip"},
                    {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://example.test/cudart.zip"},
                    {"name": "llama-b-test-bin-win-vulkan-x64.zip", "browser_download_url": "https://example.test/vulkan.zip"},
                ],
            }
        ]

    def test_windows_asset_prefers_cuda_when_requested(self):
        tag, asset = _windows_asset(self.releases, "cuda")
        self.assertEqual(tag, "b-test")
        self.assertIn("cuda-12.4", asset[0]["name"])
        self.assertIn("cudart-", asset[1]["name"])

    def test_windows_asset_uses_cpu_when_gpu_not_requested(self):
        tag, asset = _windows_asset(self.releases, "cpu")
        self.assertEqual(tag, "b-test")
        self.assertIn("cpu-x64", asset[0]["name"])
        self.assertEqual(len(asset), 1)

    def test_windows_asset_selects_vulkan_for_supported_gpu_fallback(self):
        tag, asset = _windows_asset(self.releases, "vulkan")
        self.assertEqual(tag, "b-test")
        self.assertIn("vulkan-x64", asset[0]["name"])

    def test_missing_windows_asset_is_reported(self):
        with self.assertRaises(RuntimeError):
            _windows_asset([{"tag_name": "empty", "assets": []}], "cpu")



    def test_runtime_mode_values_are_supported_by_startup_api(self):
        import inspect
        from ai.local_runtime import LocalRuntimeManager
        parameters = inspect.signature(LocalRuntimeManager.start_server).parameters
        self.assertIn("runtime_mode", parameters)
        self.assertIn("executable_path", parameters)

    def test_external_runtime_does_not_require_local_gguf_file(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ai.local_runtime import LocalRuntimeManager

        with tempfile.TemporaryDirectory() as directory:
            manager = LocalRuntimeManager(root=Path(directory) / "runtime")
            with patch.object(manager, "_health", return_value=True):
                url, message = manager.start_server(
                    "", "externally-loaded-model", runtime_mode="external", port=19930
                )
            self.assertEqual(url, "http://127.0.0.1:19930")
            self.assertIn("外部", message)

    def test_manual_runtime_creates_log_directory_before_startup(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch, MagicMock
        from ai.local_runtime import LocalRuntimeManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "not-created-yet" / "runtime"
            model = Path(directory) / "test.gguf"
            model.write_bytes(b"GGUF")
            executable = Path(directory) / "manual" / "llama-server.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"exe")
            manager = LocalRuntimeManager(root=root)
            process = MagicMock()
            process.poll.return_value = None
            recommendation = {
                "backend": "cuda",
                "context_window": 4096,
                "gpu_layers": 99,
                "reason": "测试配置",
            }
            with patch("ai.local_runtime.detect_hardware", return_value={}), \
                 patch("ai.local_runtime.recommend_runtime", return_value=recommendation), \
                 patch.object(manager, "_health", side_effect=[False, True]), \
                 patch.object(manager, "_port_available", return_value=True), \
                 patch("ai.local_runtime.subprocess.Popen", return_value=process) as popen:
                url, _ = manager.start_server(
                    model, "test-model", runtime_mode="manual",
                    executable_path=str(executable), port=19931,
                    compute_settings={"mode": "cuda", "gpu_layers": 7, "cpu_threads": 6, "tensor_split": "1,1"},
                )
            self.assertEqual(url, "http://127.0.0.1:19931")
            self.assertTrue((root / "llama-server.log").is_file())
            self.assertTrue(__import__("os").path.samefile(popen.call_args.kwargs["cwd"], executable.parent))
            command = popen.call_args.args[0]
            self.assertEqual(command[command.index("--n-gpu-layers") + 1], "7")
            self.assertEqual(command[command.index("--threads") + 1], "6")
            self.assertEqual(command[command.index("--tensor-split") + 1], "1,1")
            manager.stop_server()

    def test_stop_server_closes_log_when_process_exits_during_terminate(self):
        from unittest.mock import MagicMock
        from ai.local_runtime import LocalRuntimeManager

        class ExitedProcess:
            def poll(self):
                return None
            def terminate(self):
                raise ProcessLookupError("process already exited")
            def wait(self, timeout=None):
                return -1

        manager = LocalRuntimeManager()
        manager.process = ExitedProcess()
        manager.current_model_path = "old.gguf"
        log_handle = MagicMock()
        manager.log_handle = log_handle
        manager.stop_server()
        self.assertIsNone(manager.process)
        self.assertIsNone(manager.current_model_path)
        log_handle.close.assert_called_once()
        self.assertIsNone(manager.log_handle)

    def test_manual_runtime_closes_log_when_process_launch_fails(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ai.local_runtime import LocalRuntimeManager, RuntimeErrorDetail

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runtime"
            model = Path(directory) / "test.gguf"
            model.write_bytes(b"GGUF")
            executable = Path(directory) / "llama-server.exe"
            executable.write_bytes(b"exe")
            manager = LocalRuntimeManager(root=root)
            recommendation = {
                "backend": "cpu",
                "context_window": 4096,
                "gpu_layers": 0,
                "reason": "测试配置",
            }
            with patch("ai.local_runtime.detect_hardware", return_value={}), \
                 patch("ai.local_runtime.recommend_runtime", return_value=recommendation), \
                 patch.object(manager, "_health", return_value=False), \
                 patch.object(manager, "_port_available", return_value=True), \
                 patch("ai.local_runtime.subprocess.Popen", side_effect=OSError("launch failed")):
                with self.assertRaises(RuntimeErrorDetail):
                    manager.start_server(
                        model, "test-model", runtime_mode="manual",
                        executable_path=str(executable), port=19932,
                    )
            self.assertTrue((root / "llama-server.log").is_file())
            self.assertIsNone(manager.log_handle)


    def test_interrupted_runtime_download_cleans_partial_archive_and_staging(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ai.local_runtime import LocalRuntimeManager, RuntimeErrorDetail

        class ReleasesResponse:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps([{
                    "tag_name": "test-release",
                    "assets": [{
                        "name": "llama-test-bin-win-cpu-x64.zip",
                        "browser_download_url": "https://example.test/runtime.zip"
                    }]
                }]).encode("utf-8")

        class InterruptedDownload:
            def __init__(self):
                self.read_count = 0
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                self.read_count += 1
                if self.read_count == 1:
                    return b"x" * 2048
                raise OSError("simulated interrupted download")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runtime"
            manager = LocalRuntimeManager(root=root)
            with patch("ai.local_runtime._request", return_value=ReleasesResponse()), \
                 patch("ai.local_runtime.urllib.request.urlopen", return_value=InterruptedDownload()):
                with self.assertRaises(RuntimeErrorDetail):
                    manager._download_runtime("cpu")
            self.assertEqual(list(root.glob("*.zip")), [])
            self.assertEqual(list(root.glob("*.extracting")), [])

    def test_staged_runtime_promotion_restores_existing_runtime_on_failure(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ai.local_runtime import LocalRuntimeManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "runtime"
            staging = root / "runtime.new"
            target.mkdir()
            staging.mkdir()
            (target / "old.txt").write_text("old", encoding="utf-8")
            (staging / "new.txt").write_text("new", encoding="utf-8")
            original_replace = Path.replace
            failed = {"done": False}

            def fail_staging_once(path, destination):
                if path == staging and not failed["done"]:
                    failed["done"] = True
                    raise OSError("simulated promotion failure")
                return original_replace(path, destination)

            with patch.object(Path, "replace", fail_staging_once):
                with self.assertRaises(OSError):
                    LocalRuntimeManager._promote_staged_runtime(staging, target)
            self.assertEqual((target / "old.txt").read_text(encoding="utf-8"), "old")
            self.assertFalse((target / "new.txt").exists())

    def test_staged_runtime_promotion_replaces_existing_runtime_after_success(self):
        import tempfile
        from pathlib import Path
        from ai.local_runtime import LocalRuntimeManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "runtime"
            staging = root / "runtime.new"
            target.mkdir()
            staging.mkdir()
            (target / "old.txt").write_text("old", encoding="utf-8")
            (staging / "new.txt").write_text("new", encoding="utf-8")
            LocalRuntimeManager._promote_staged_runtime(staging, target)
            self.assertFalse((target / "old.txt").exists())
            self.assertEqual((target / "new.txt").read_text(encoding="utf-8"), "new")

class TensorSplitValidationTests(unittest.TestCase):
    def test_tensor_split_whitespace_is_normalized(self):
        from ai.local_runtime import _normalize_tensor_split
        self.assertEqual(_normalize_tensor_split(" 1, 1.5, 2 "), "1,1.5,2")

    def test_tensor_split_rejects_single_gpu_value(self):
        from ai.local_runtime import _normalize_tensor_split, RuntimeErrorDetail
        with self.assertRaises(RuntimeErrorDetail):
            _normalize_tensor_split("1")

    def test_tensor_split_rejects_zero_negative_and_non_finite_values(self):
        from ai.local_runtime import _normalize_tensor_split, RuntimeErrorDetail
        for value in ("1,0", "1,-2", "1,nan", "1,inf", "1,1e309"):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeErrorDetail):
                    _normalize_tensor_split(value)

    def test_empty_tensor_split_remains_automatic(self):
        from ai.local_runtime import _normalize_tensor_split
        self.assertEqual(_normalize_tensor_split("  "), "")


if __name__ == "__main__":
    unittest.main()
