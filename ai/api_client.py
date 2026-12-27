"""OpenAI 兼容 Chat Completions 客户端。"""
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
        parsed=urlparse(self.base_url)
        if parsed.scheme not in ("http","https") or not parsed.netloc:
            raise ValueError("Base URL 必须是有效的 HTTP 或 HTTPS 地址")

    def _request(self, payload):
        url = self.base_url
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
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
            return data["choices"][0]["message"]["content"]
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
        answer = self.chat(model, [{"role": "user", "content": "请只回复：连接成功"}],
                           temperature=0, max_tokens=32)
        return answer
