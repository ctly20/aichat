"""OpenAI 兼容 Chat Completions 客户端，支持本地推理服务。"""
import json
import math
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse


class APIError(RuntimeError):
    """可安全展示给用户的 API 请求或响应错误。"""


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, timeout: int = 60):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.api_key = str(api_key or "")
        try:
            self.timeout = float(timeout)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("API 超时时间必须是正数") from exc
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("API 超时时间必须是正数")
        parsed = urlparse(self.base_url)
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Base URL 包含无效端口") from exc
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("Base URL 必须是有效且安全的 HTTP 或 HTTPS 地址")

    def _api_root(self):
        # 本地服务经常只填写 http://127.0.0.1:端口；自动补全 OpenAI 兼容 API 前缀。
        path = urlparse(self.base_url).path.rstrip("/")
        if not path:
            return self.base_url + "/v1"
        return self.base_url

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @staticmethod
    def _read_json(response, operation):
        raw = response.read()
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise APIError(f"{operation}返回内容不是有效的 UTF-8 JSON") from exc

    @staticmethod
    def _http_error(operation, exc, limit=1200):
        detail = exc.read().decode("utf-8", errors="replace")[:limit].strip()
        suffix = f"：{detail}" if detail else ""
        return APIError(f"{operation}失败（HTTP {exc.code}）{suffix}")

    def list_models(self):
        url = self._api_root()
        if not url.endswith("/models"):
            url += "/models"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, 12)) as response:
                data = self._read_json(response, "模型列表请求")
        except urllib.error.HTTPError as exc:
            raise self._http_error("获取模型列表", exc, 1000) from exc
        except urllib.error.URLError as exc:
            raise APIError(f"无法连接模型服务：{exc.reason}") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise APIError("获取模型列表超时") from exc
        except OSError as exc:
            raise APIError(f"读取模型列表失败：{exc}") from exc

        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise APIError("模型列表响应格式不正确：缺少 data 数组")
        return [
            str(item["id"])
            for item in data["data"]
            if isinstance(item, dict) and item.get("id") not in (None, "")
        ]

    def _request(self, payload):
        url = self._api_root()
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                data = self._read_json(response, "聊天 API")
        except urllib.error.HTTPError as exc:
            raise self._http_error("API 请求", exc) from exc
        except urllib.error.URLError as exc:
            raise APIError(f"无法连接 API：{exc.reason}") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise APIError("API 请求超时") from exc
        except OSError as exc:
            raise APIError(f"API 网络请求失败：{exc}") from exc

        if not isinstance(data, dict):
            raise APIError("API 响应格式不正确：顶层内容必须是 JSON 对象")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            message = data.get("error")
            detail = message.get("message") if isinstance(message, dict) else None
            suffix = f"：{detail}" if detail else ""
            raise APIError(f"API 响应没有可用的 choices{suffix}")
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        if not isinstance(message, dict) or "content" not in message:
            raise APIError("API 响应缺少 choices[0].message.content")
        content = message["content"]
        if content is None:
            raise APIError("模型返回了空内容（content=null）")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    value = item.get("text")
                    if isinstance(value, str):
                        parts.append(value)
            result = "".join(parts)
            if not result.strip():
                raise APIError("模型返回了空内容或不支持的内容块格式")
            return result
        raise APIError(f"API 响应 content 类型不受支持：{type(content).__name__}")

    def chat(self, model: str, messages: list[dict], temperature=0.8, max_tokens=2048):
        model = str(model or "").strip()
        if not model:
            raise ValueError("模型 ID 不能为空")
        if not isinstance(messages, list) or not messages:
            raise ValueError("聊天消息必须是非空列表")
        if any(
            not isinstance(message, dict)
            or message.get("role") not in ("system", "user", "assistant", "tool")
            or "content" not in message
            for message in messages
        ):
            raise ValueError("聊天消息必须是包含有效 role 和 content 的对象数组")
        try:
            temperature = float(temperature)
            if isinstance(max_tokens, bool):
                raise ValueError("最大输出长度不能是布尔值")
            max_tokens = int(max_tokens)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("温度或最大输出长度不是有效数字") from exc
        if not math.isfinite(temperature) or not 0 <= temperature <= 2 or max_tokens < 1:
            raise ValueError("温度必须在 0 到 2 之间，最大输出长度必须大于 0")
        return self._request({
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })

    def test_connection(self, model: str):
        return self.chat(
            model,
            [{"role": "user", "content": "请只回复：连接成功"}],
            temperature=0,
            max_tokens=32,
        )
