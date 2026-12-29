import tempfile
import unittest
from pathlib import Path

from ai.hardware_profile import recommend_runtime


class HardwareRecommendationTests(unittest.TestCase):
    def make_model(self, size_mib=2048):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "model.gguf"
        with path.open("wb") as stream:
            stream.truncate(size_mib * 1024 * 1024)
        self.addCleanup(temp.cleanup)
        return path

    def test_nvidia_with_enough_vram_uses_cuda_and_caps_context(self):
        model = self.make_model(2048)
        profile = {
            "ram_gib": 32,
            "gpus": [{"name": "Test GPU", "vram_total_gib": 8, "vram_free_gib": 7}],
            "vulkan_available": True,
        }
        result = recommend_runtime(model, 32768, profile)
        self.assertEqual(result["backend"], "cuda")
        self.assertEqual(result["gpu_layers"], 99)
        self.assertEqual(result["context_window"], 8192)

    def test_multiple_nvidia_gpus_use_aggregate_free_vram(self):
        model = self.make_model(12288)
        profile = {
            "ram_gib": 64,
            "gpus": [
                {"name": "GPU 0", "vram_total_gib": 24, "vram_free_gib": 20},
                {"name": "GPU 1", "vram_total_gib": 24, "vram_free_gib": 20},
            ],
        }
        result = recommend_runtime(model, 32768, profile)
        self.assertEqual(result["backend"], "cuda")
        self.assertEqual(result["gpu_layers"], 99)
        self.assertEqual(result["context_window"], 32768)
        self.assertIn("2 张 NVIDIA 显卡", result["reason"])

    def test_insufficient_vram_falls_back_to_cpu(self):
        model = self.make_model(4096)
        profile = {
            "ram_gib": 16,
            "gpus": [{"name": "Small GPU", "vram_total_gib": 4, "vram_free_gib": 3}],
            "vulkan_available": True,
        }
        result = recommend_runtime(model, 8192, profile)
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["gpu_layers"], 0)
        self.assertLessEqual(result["context_window"], 4096)

    def test_cpu_context_is_limited_by_system_ram(self):
        model = self.make_model(512)
        result = recommend_runtime(model, 8192, {"ram_gib": 8, "gpus": []})
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["context_window"], 2048)

    def test_vulkan_is_used_when_available_without_nvidia_telemetry(self):
        model = self.make_model(512)
        result = recommend_runtime(
            model, 8192, {"ram_gib": 16, "gpus": [], "vulkan_available": True}
        )
        self.assertEqual(result["backend"], "vulkan")
        self.assertEqual(result["context_window"], 4096)

    def test_missing_ram_telemetry_does_not_crash(self):
        model = self.make_model(512)
        result = recommend_runtime(model, 8192, {"ram_gib": None, "gpus": []})
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["context_window"], 8192)


if __name__ == "__main__":
    unittest.main()
