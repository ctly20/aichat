import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.hardware_profile import detect_hardware, recommend_runtime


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
        profile = {"ram_gib": 32, "gpus": [{"name": "Test GPU", "vendor": "NVIDIA", "vram_total_gib": 8, "vram_free_gib": 7}], "vulkan_available": True}
        result = recommend_runtime(model, 32768, profile)
        self.assertEqual(result["backend"], "cuda")
        self.assertEqual(result["gpu_layers"], 99)
        self.assertEqual(result["context_window"], 8192)

    def test_multiple_nvidia_gpus_use_aggregate_free_vram(self):
        model = self.make_model(12288)
        profile = {"ram_gib": 64, "gpus": [
            {"name": "GPU 0", "vendor": "NVIDIA", "vram_total_gib": 24, "vram_free_gib": 20},
            {"name": "GPU 1", "vendor": "NVIDIA", "vram_total_gib": 24, "vram_free_gib": 20}]}
        result = recommend_runtime(model, 32768, profile)
        self.assertEqual(result["backend"], "cuda")
        self.assertEqual(result["gpu_layers"], 99)
        self.assertEqual(result["context_window"], 32768)
        self.assertIn("2 张 NVIDIA 显卡", result["reason"])

    def test_low_vram_uses_partial_gpu_offload_instead_of_claiming_full_fit(self):
        model = self.make_model(4096)
        profile = {"ram_gib": 16, "gpus": [{"name": "Small GPU", "vendor": "NVIDIA", "vram_free_gib": 2.0}], "vulkan_available": True}
        result = recommend_runtime(model, 8192, profile)
        self.assertEqual(result["backend"], "cuda")
        self.assertEqual(result["gpu_layers"], 1)
        self.assertIn("少量 GPU 层", result["reason"])

    def test_cpu_context_is_limited_by_system_ram(self):
        model = self.make_model(512)
        result = recommend_runtime(model, 8192, {"ram_gib": 8, "gpus": []})
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["context_window"], 2048)

    def test_amd_or_intel_gpu_can_try_vulkan_when_runtime_exists(self):
        model = self.make_model(512)
        profile = {"ram_gib": 16, "gpus": [{"name": "Intel Arc", "vendor": "Intel", "vram_free_gib": None}], "vulkan_available": True}
        result = recommend_runtime(model, 8192, profile)
        self.assertEqual(result["backend"], "vulkan")
        self.assertEqual(result["gpu_layers"], 99)

    def test_amd_adapter_with_vram_telemetry_never_selects_cuda(self):
        model = self.make_model(512)
        profile = {"ram_gib": 32, "gpus": [{"name": "AMD Radeon", "vendor": "AMD", "vram_free_gib": 16}], "vulkan_available": False}
        result = recommend_runtime(model, 8192, profile)
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["gpu_layers"], 0)

    def test_no_vulkan_falls_back_to_cpu_even_if_adapter_is_identified(self):
        model = self.make_model(512)
        profile = {"ram_gib": 16, "gpus": [{"name": "AMD Radeon", "vendor": "AMD"}], "vulkan_available": False}
        result = recommend_runtime(model, 8192, profile)
        self.assertEqual(result["backend"], "cpu")

    def test_missing_ram_telemetry_does_not_crash(self):
        model = self.make_model(512)
        result = recommend_runtime(model, 8192, {"ram_gib": None, "gpus": []})
        self.assertEqual(result["backend"], "cpu")
        self.assertEqual(result["context_window"], 8192)

    def test_nvidia_device_remains_visible_when_some_telemetry_is_unavailable(self):
        from types import SimpleNamespace
        with patch("ai.hardware_profile.shutil.which", return_value="nvidia-smi"), \
             patch("ai.hardware_profile.subprocess.run", return_value=SimpleNamespace(
                 returncode=0,
                 stdout="0, NVIDIA Test, 24576, [N/A], [N/A], [N/A]\\n",
             )):
            devices = __import__("ai.hardware_profile", fromlist=["_nvidia_gpus"])._nvidia_gpus()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["name"], "NVIDIA Test")
        self.assertEqual(devices[0]["vram_total_gib"], 24.0)
        self.assertIsNone(devices[0]["vram_used_gib"])
        self.assertIsNone(devices[0]["vram_free_gib"])
        self.assertIsNone(devices[0]["utilization_percent"])

    def test_detect_hardware_returns_cpu_ram_and_gpu_inventory(self):
        with patch("ai.hardware_profile._cpu_info", return_value={"name": "Test CPU", "physical_cores": 8, "logical_processors": 16}), \
             patch("ai.hardware_profile._system_memory", return_value={"ram_gib": 32, "ram_available_gib": 20, "ram_used_percent": 37}), \
             patch("ai.hardware_profile._nvidia_gpus", return_value=[{"name": "RTX test", "vendor": "NVIDIA", "vram_total_gib": 8, "vram_used_gib": 2, "vram_free_gib": 6, "utilization_percent": 12}]), \
             patch("ai.hardware_profile._windows_display_adapters", return_value=[{"name": "Intel UHD", "vendor": "Intel"}]), \
             patch("ai.hardware_profile._has_vulkan_runtime", return_value=True):
            profile = detect_hardware()
        self.assertEqual(profile["cpu"]["logical_processors"], 16)
        self.assertEqual(profile["ram_available_gib"], 20)
        self.assertEqual(profile["gpu_count"], 2)
        self.assertEqual(profile["gpus"][1]["vendor"], "Intel")


if __name__ == "__main__":
    unittest.main()
