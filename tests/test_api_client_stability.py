import json
import unittest
import urllib.error
from unittest.mock import patch

from ai.api_client import APIError, OpenAICompatibleClient


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class APIClientStabilityTests(unittest.TestCase):
    def client(self):
        return OpenAICompatibleClient("http://127.0.0.1:9931/v1", "", timeout=2)

    def mock_response(self, payload):
        return Response(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def test_rejects_non_object_response(self):
        with patch("urllib.request.urlopen", return_value=self.mock_response([])):
            with self.assertRaisesRegex(APIError, "顶层内容"):
                self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_rejects_missing_or_empty_choices(self):
        for payload in ({}, {"choices": []}, {"choices": None}):
            with self.subTest(payload=payload):
                with patch("urllib.request.urlopen", return_value=self.mock_response(payload)):
                    with self.assertRaisesRegex(APIError, "choices"):
                        self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_rejects_null_content_with_clear_error(self):
        payload = {"choices": [{"message": {"content": None}}]}
        with patch("urllib.request.urlopen", return_value=self.mock_response(payload)):
            with self.assertRaisesRegex(APIError, "content=null"):
                self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_rejects_unsupported_content_type(self):
        payload = {"choices": [{"message": {"content": {"text": "hi"}}}]}
        with patch("urllib.request.urlopen", return_value=self.mock_response(payload)):
            with self.assertRaisesRegex(APIError, "类型不受支持"):
                self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_joins_text_content_blocks_and_ignores_non_text_blocks(self):
        payload = {"choices": [{"message": {"content": [
            {"type": "text", "text": "你好"},
            {"type": "image", "image_url": "data:image/png;base64,..."},
            {"type": "text", "text": "，世界"},
        ]}}]}
        with patch("urllib.request.urlopen", return_value=self.mock_response(payload)):
            answer = self.client().chat("demo", [{"role": "user", "content": "hi"}])
        self.assertEqual(answer, "你好，世界")

    def test_rejects_empty_model_and_invalid_request_parameters(self):
        with self.assertRaisesRegex(ValueError, "模型 ID"):
            self.client().chat("", [{"role": "user", "content": "hi"}])
        with self.assertRaisesRegex(ValueError, "温度"):
            self.client().chat("demo", [{"role": "user", "content": "hi"}], temperature=3)
        with self.assertRaisesRegex(ValueError, "最大输出"):
            self.client().chat("demo", [{"role": "user", "content": "hi"}], max_tokens=0)

    def test_rejects_malformed_utf8_json(self):
        with patch("urllib.request.urlopen", return_value=Response(b"not-json")):
            with self.assertRaisesRegex(APIError, "不是有效的 UTF-8 JSON"):
                self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_http_error_is_reported_without_losing_status(self):
        error = urllib.error.HTTPError(
            "http://127.0.0.1:9931/v1/chat/completions",
            404,
            "Not Found",
            {},
            None,
        )
        error.fp = Response(b'{"error":"route missing"}')
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(APIError, "HTTP 404"):
                self.client().chat("demo", [{"role": "user", "content": "hi"}])

    def test_rejects_non_finite_timeout_and_unsafe_base_urls(self):
        with self.assertRaisesRegex(ValueError, "正数"):
            OpenAICompatibleClient("http://localhost:9931", "", timeout=float("nan"))
        for url in (
            "http://localhost:9931/v1?token=secret",
            "http://user:password@localhost:9931/v1",
            "http://localhost:99999/v1",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    OpenAICompatibleClient(url, "")

    def test_rejects_malformed_chat_message_entries(self):
        with self.assertRaisesRegex(ValueError, "消息必须是"):
            self.client().chat("demo", ["not-an-object"])
        with self.assertRaisesRegex(ValueError, "消息必须是"):
            self.client().chat("demo", [{"role": "unknown", "content": "hi"}])

    def test_timeout_must_be_positive(self):
        with self.assertRaisesRegex(ValueError, "正数"):
            OpenAICompatibleClient("http://localhost:9931", "", timeout=0)


if __name__ == "__main__":
    unittest.main()
