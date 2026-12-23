import json
from contextvars import ContextVar
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/chat/completions"
usage_sink = ContextVar("deepseek_usage_sink", default=None)


class ProviderFailure(RuntimeError):
    def __init__(self, message, *, transient=False, retry_after=0):
        super().__init__(message)
        self.transient = transient
        self.retry_after = retry_after


class DeepSeek:
    def __init__(self, api_key, endpoint=ENDPOINT, *, transport=None):
        self.transport = transport
        self.api_key = api_key
        self.endpoint = endpoint

    def complete(self, role, prompt, context, max_tokens):
        messages = [
            {"role": "system", "content": prompt + "\n请返回一个 JSON 对象。"},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ]
        for attempt in range(2):
            request = Request(
                self.endpoint,
                data=json.dumps({
                    "model": MODEL,
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "max_tokens": max_tokens,
                    "thinking": {"type": "disabled"},
                }).encode(),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
            try:
                with (self.transport or urlopen)(request, timeout=55) as response:
                    payload = json.load(response)
                sink = usage_sink.get()
                if sink is not None and isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
                    sink(payload["usage"])
                choice = payload["choices"][0]
                content = choice["message"]["content"]
            except HTTPError as error:
                detail = "请检查 DEEPSEEK_API_KEY。" if error.code == 401 else ""
                delay = error.headers.get("Retry-After", "")
                delay = int(delay) if delay.isdecimal() and len(delay) <= 8 else 0
                raise ProviderFailure(
                    f"{role}：DeepSeek 返回 HTTP {error.code}。{detail}",
                    transient=error.code in (408, 429) or 500 <= error.code <= 599,
                    retry_after=delay,
                ) from None
            except (URLError, TimeoutError, OSError):
                raise ProviderFailure(f"{role}：DeepSeek 连接失败或超时。", transient=True) from None
            except (ValueError, KeyError, IndexError, TypeError):
                raise RuntimeError(f"{role}：DeepSeek 响应格式无效。") from None

            if choice.get("finish_reason") == "length":
                raise RuntimeError(f"{role}：DeepSeek 输出达到长度上限。")
            if choice.get("finish_reason") == "content_filter":
                raise RuntimeError(f"{role}：DeepSeek 没有返回可用的剧情内容。")
            if not isinstance(content, str) or not content.strip():
                if attempt == 0:
                    messages[0]["content"] += "严格参照提示中的 JSON 示例填写字段，不要输出空白。"
                    continue
                raise RuntimeError(f"{role}：DeepSeek 两次返回空白内容。")
            try:
                result = json.loads(content)
            except ValueError:
                raise RuntimeError(f"{role}：DeepSeek 没有返回有效的 JSON。") from None
            if not isinstance(result, dict):
                raise RuntimeError(f"{role}：DeepSeek 没有返回 JSON 对象。")
            return result
