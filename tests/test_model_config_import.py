import unittest

from ui.model_dialog import parse_imported_model_configs


class ModelConfigImportTests(unittest.TestCase):
    def test_validates_all_entries_before_returning_any_config(self):
        data = [
            {"name": "有效配置", "base_url": "http://127.0.0.1:9931/v1", "model": "local-model"},
            {"name": "无效配置", "base_url": "http://127.0.0.1:9932/v1", "model": "bad", "temperature": "not-a-number"},
        ]
        with self.assertRaisesRegex(ValueError, "第 2 条"):
            parse_imported_model_configs(data)

    def test_rejects_non_object_entries(self):
        with self.assertRaisesRegex(ValueError, "必须是对象"):
            parse_imported_model_configs([{"name": "valid"}, "invalid"])

    def test_filters_cloud_models_in_local_only_mode(self):
        data = [
            {"name": "cloud", "base_url": "https://example.test/v1", "model": "cloud"},
            {"name": "local", "provider": "local_openai_compatible",
             "base_url": "http://127.0.0.1:9931/v1", "model": "local"},
        ]
        parsed = parse_imported_model_configs(data, local_only=True)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][0]["display_name"], "local")

    def test_rejects_invalid_boolean_and_provider_fields(self):
        base = {"name": "invalid", "base_url": "http://127.0.0.1:9931/v1", "model": "test"}
        for extra, message in (
            ({"enabled": "sometimes"}, "布尔值"),
            ({"provider": "unknown-provider"}, "服务类型"),
            ({"base_url": "file:///tmp/model"}, "Base URL"),
            ({"base_url": "http://localhost:99999/v1"}, "Base URL"),
            ({"base_url": "http://localhost/v1?key=secret"}, "Base URL"),
        ):
            with self.subTest(extra=extra):
                with self.assertRaisesRegex(ValueError, message):
                    parse_imported_model_configs({**base, **extra})

    def test_rejects_blank_normalized_fields_and_non_text_api_keys(self):
        base = {"name": "  ", "base_url": "http://127.0.0.1:9931/v1", "model": "test"}
        with self.assertRaisesRegex(ValueError, "不能为空"):
            parse_imported_model_configs(base)
        base["name"] = "valid"
        base["api_key"] = {"unexpected": "object"}
        with self.assertRaisesRegex(ValueError, "API Key"):
            parse_imported_model_configs(base)

    def test_rejects_invalid_token_limits(self):
        data = {"name": "invalid", "base_url": "http://127.0.0.1:9931/v1",
                "model": "test", "context_window": 2048, "max_output_tokens": 2048}
        with self.assertRaisesRegex(ValueError, "Token 参数"):
            parse_imported_model_configs(data)


if __name__ == "__main__":
    unittest.main()
