"""OpenAI 兼容 Chat Completions 客户端，支持本地推理服务。"""
import json
import urllib.request
import urllib.error
from urllib.parse import urlparse

class APIError(RuntimeError):
    pass

class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        parsed = urlparse(self.base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Base URL 必须是有效的 HTTP 或 HTTPS 地址")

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

    def list_models(self):
        url = self._api_root()
        if not url.endswith("/models"):
            url += "/models"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, 12)) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1000]
            raise APIError(f"获取模型列表失败（HTTP {exc.code}）：{detail}") from exc
        except urllib.error.URLError as exc:
            raise APIError(f"无法连接模型服务：{exc.reason}") from exc
        except (TimeoutError, json.JSONDecodeError) as exc:
            raise APIError("模型列表请求超时或返回了无效 JSON") from exc
        items = data.get("data", []) if isinstance(data, dict) else []
        return [str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")]

    def _request(self, payload):
        url = self._api_root()
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1200]
            raise APIError(f"API 返回 HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise APIError(f"无法连接 API：{exc.reason}") from exc
        except TimeoutError as exc:
            raise APIError("API 请求超时") from exc
        except json.JSONDecodeError as exc:
            raise APIError("API 返回内容不是有效 JSON") from exc
        try:
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, list):
                return "".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in content)
            return content
        except (KeyError, IndexError, TypeError) as exc:
            raise APIError("API 响应缺少 choices[0].message.content") from exc

    def chat(self, model: str, messages: list[dict], temperature=0.8, max_tokens=2048):
        return self._request({
            "model": model,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        })

    def test_connection(self, model: str):
        return self.chat(model, [{"role": "user", "content": "请只回复：连接成功"}],
                         temperature=0, max_tokens=32)
