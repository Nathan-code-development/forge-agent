"""统一的模型接口。

内部消息格式沿用 OpenAI 风格：
  {"role": "system"|"user"|"assistant"|"tool", "content": str,
   "tool_calls": [{"id","name","args"}],   # 仅 assistant
   "reasoning": str, "raw": dict,          # 仅 assistant：思考内容，部分模型要求传回
   "tool_call_id": str, "name": str}       # 仅 tool
各适配器负责把它翻译成自家 API 的格式。
"""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


FOLD_MARK = "…（较早的工具输出已折叠以节省 token；需要细节请重新读取）"


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    stop_reason: str = ""
    reasoning: str = ""
    raw: dict = field(default_factory=dict)     # 原始内容块；下一步要原样传回（目前只有 Claude 用）


class ProviderError(RuntimeError):
    def __init__(self, msg: str, status: int | None = None, body: str = ""):
        super().__init__(msg)
        self.status = status
        self.body = body


class Provider:
    """所有模型适配器的基类。"""

    name = "base"
    supports_native_tools = True

    def __init__(self, model: str, **opts):
        self.model = model
        self.opts = opts
        self.context_window = int(opts.get("context_window", 128000))
        self.max_tokens = int(opts.get("max_tokens", 8192))
        self.temperature = float(opts.get("temperature", 0.2))
        self.timeout = float(opts.get("timeout", 300))
        self.retries = int(opts.get("retries", 4))

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> Reply:
        raise NotImplementedError

    # ---- 通用 HTTP ----
    def _post_json(self, url: str, payload: dict, headers: dict) -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/json")
            for k, v in headers.items():
                req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:4000]
                # 429 / 5xx 退避重试；4xx 直接抛出（多半是参数问题，重试无用）
                if e.code in (408, 409, 429) or e.code >= 500:
                    last = ProviderError(f"HTTP {e.code}: {body[:300]}", e.code, body)
                    time.sleep(min(2 ** attempt * 2, 30))
                    continue
                raise ProviderError(f"HTTP {e.code}: {body[:500]}", e.code, body) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException,
                    json.JSONDecodeError, UnicodeDecodeError) as e:
                # 连接中途断开（IncompleteRead / RemoteDisconnected）、响应被截断成半个 JSON：都是网络抖动，重试即可。
                # 第四轮泛化测试里 t3 两次因 IncompleteRead 直接崩溃退出。
                last = ProviderError(f"网络错误: {type(e).__name__}: {e}")
                time.sleep(min(2 ** attempt * 2, 30))
        raise last or ProviderError("未知错误")


def parse_json_loose(s: str):
    """模型给的 JSON 经常不规范：去代码围栏、尾逗号、单引号等，尽量救回来。"""
    if isinstance(s, dict):
        return s
    if s is None:
        return {}
    s = s.strip()
    if not s:
        return {}
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    try:
        return json.loads(s)
    except Exception:
        pass
    t = re.sub(r",\s*([}\]])", r"\1", s)
    try:
        return json.loads(t)
    except Exception:
        pass
    # 截取第一个完整的 {...}
    start = t.find("{")
    if start >= 0:
        depth, in_str, esc = 0, False, False
        for i, ch in enumerate(t[start:], start):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[start : i + 1])
                    except Exception:
                        break
    raise ValueError(f"无法解析的 JSON 参数: {s[:200]}")
