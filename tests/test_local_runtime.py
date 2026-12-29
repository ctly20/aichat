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

if __name__ == "__main__":
    unittest.main()
