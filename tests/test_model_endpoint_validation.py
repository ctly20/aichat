import unittest

from ui.model_dialog import validate_model_base_url


class ModelEndpointValidationTests(unittest.TestCase):
    def test_accepts_openai_compatible_base_urls(self):
        self.assertEqual(
            validate_model_base_url(" http://127.0.0.1:9931/v1/ "),
            "http://127.0.0.1:9931/v1",
        )
        self.assertEqual(
            validate_model_base_url("https://api.example.test/v1"),
            "https://api.example.test/v1",
        )

    def test_rejects_invalid_or_unsafe_base_urls(self):
        for value in ("", "not-a-url", "file:///model", "http://localhost:99999/v1",
                      "http://localhost/v1?key=secret"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_model_base_url(value)


if __name__ == "__main__":
    unittest.main()
