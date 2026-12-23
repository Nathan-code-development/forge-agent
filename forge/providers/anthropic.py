"""Anthropic Messages API 原生适配（Claude 系列）。

和早期 Claude 相比，Opus 5.6 这一代有几条硬规则，这里逐条处理：
- 不接受 temperature：只有配置里明确写了才发送。
- 思考内容要原样传回：回复的原始内容块存在消息的 "raw" 里，下次请求照发。
- 思考内容绑定它前面的全部内容（系统提示、工具、消息）。Forge 会折叠旧输出、压缩上下文、
  中途加载工具组，这些都会改动前文。每次发送前在本地核对，前文变过的思考内容先去掉，
  避免 400；没变过的照常保留。
- 每步都重发整个上下文，所以默认开启提示缓存。
- max_tokens 要给得大（思考也算在内），所以默认用流式接收，避免长时间没有数据而断线。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request

from .base import FOLD_MARK, Provider, ProviderError, Reply, ToolCall

THINKING = ("thinking", "redacted_thinking")
# 会核对"思考内容的前文是否变过"的型号；对它们加一道服务端兜底（万一本地漏判，丢弃该块而不是报错）
CHECKS_PREFIX = re.compile(r"(opus|sonnet|haiku)-5-[5-9]|(fable|mythos)-5-[1-9]")
EPHEMERAL = {"type": "ephemeral"}


class _Chain:
    """已发送内容的累积指纹。"""

    def __init__(self, system: str, tools: list | None):
        self.h = hashlib.sha256(self._dump([system, tools or []]))

    @staticmethod
    def _dump(x) -> bytes:
        return json.dumps(x, ensure_ascii=False, sort_keys=True).encode("utf-8", "surrogatepass")

    def add(self, role: str, block: dict):
        self.h.update(b"\0" + self._dump([role, block]))

    def value(self) -> str:
        return self.h.hexdigest()


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, model: str, api_key: str, base_url: str = "https://api.anthropic.com", **opts):
        opts.setdefault("timeout", 600)          # 流式时是"多久没收到数据"的上限
        super().__init__(model, **opts)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.effort = opts.get("effort")         # low | medium | high | xhigh | max；不写就用模型默认值
        self.cache = bool(opts.get("cache", True))
        self.stream = bool(opts.get("stream", True))
        self.drop_block = bool(opts.get("drop_block", CHECKS_PREFIX.search(model) is not None))

    # ---- 组装请求 ----
    def _convert(self, messages):
        return self._build(messages)[:2]

    def _build(self, messages, tools=None):
        """返回 (system, messages, 前文指纹)。tools 是已转成 Anthropic 格式的工具表。"""
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        out: list[dict] = []
        chain = _Chain(system, tools)

        def push(role, block):
            chain.add(role, block)
            if out and out[-1]["role"] == role:
                out[-1]["content"].append(block)
            else:
                out.append({"role": role, "content": [block]})

        for m in messages:
            r = m["role"]
            if r == "system":
                continue
            if r == "user":
                for mime, b64 in m.get("images") or []:
                    push("user", {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
                push("user", {"type": "text", "text": m["content"] or "(空)"})
            elif r == "assistant":
                raw = m.get("raw") or {}
                if raw.get("content") and raw.get("model") == self.model:
                    keep = raw.get("prefix") == chain.value()
                    blocks = [b for b in raw["content"] if keep or b.get("type") not in THINKING]
                    # 去掉思考内容后可能剩下空文本块，API 不收
                    blocks = [b for b in blocks if b.get("type") != "text" or b.get("text")]
                else:
                    blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                    blocks += [{"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["args"]}
                               for tc in m.get("tool_calls") or []]
                for b in blocks or [{"type": "text", "text": "(空)"}]:
                    push("assistant", b)
            elif r == "tool":
                push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                              "content": m["content"]})
        return system, out, chain.value()

    @staticmethod
    def _tools(messages, tools):
        """返回 (工具表, 是否禁止调用)。收尾时上层会传 tools=None；沿用上一次的工具表并禁止调用，
        这样前文不变，思考内容和缓存都还有效。"""
        if tools:
            return [{"name": t["name"], "description": t["description"],
                     "input_schema": t["parameters"]} for t in tools], False
        for m in reversed(messages):
            if (m.get("raw") or {}).get("tools"):
                return m["raw"]["tools"], True
        return None, False

    @staticmethod
    def _with_cache(system, msgs):
        """缓存断点：系统提示 + 最近两条用户侧消息 + 已折叠部分的末尾（下次折叠时这之前还能命中）。只改副本，不动原始消息。"""
        sys_blocks = [{"type": "text", "text": system, "cache_control": EPHEMERAL}] if system else None
        users = [i for i, m in enumerate(msgs) if m["role"] == "user"]
        folded = [i for i in users if any(FOLD_MARK in str(b.get("content") or "") for b in msgs[i]["content"])]
        out = list(msgs)
        for i in set(users[-2:] + folded[-1:]):
            c = list(out[i]["content"])
            c[-1] = dict(c[-1], cache_control=EPHEMERAL)
            out[i] = {"role": "user", "content": c}
        return sys_blocks, out

    def chat(self, messages, tools=None) -> Reply:
        tool_defs, forbid = self._tools(messages, tools)
        system, msgs, prefix = self._build(messages, tool_defs)
        payload = {"model": self.model, "max_tokens": self.max_tokens, "messages": msgs}
        if system:
            payload["system"] = system
        if self.cache:
            sys_blocks, payload["messages"] = self._with_cache(system, msgs)
            if sys_blocks:
                payload["system"] = sys_blocks
        if tool_defs:
            payload["tools"] = tool_defs
            if forbid:
                payload["tool_choice"] = {"type": "none"}
        if "temperature" in self.opts:
            payload["temperature"] = self.temperature
        if self.effort:
            payload["output_config"] = {"effort": self.effort}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        if self.drop_block:
            payload["thinking"] = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
            headers["anthropic-beta"] = "thinking-binding-controls-2026-08-01"
        url = f"{self.base_url}/v1/messages"
        if self.stream:
            data = self._post_stream(url, dict(payload, stream=True), headers)
        else:
            data = self._post_json(url, payload, headers)
        if "content" not in data:
            raise ProviderError(f"异常返回: {str(data)[:500]}")
        text, calls = [], []
        for b in data["content"]:
            if b.get("type") == "text":
                text.append(b["text"])
            elif b.get("type") == "tool_use":
                bad = b.pop("_bad_json", None)
                calls.append(ToolCall(id=b["id"], name=b["name"],
                                      args={"__parse_error__": bad} if bad else (b.get("input") or {})))
        u = data.get("usage") or {}
        read, write = u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0
        usage = {"input": (u.get("input_tokens") or 0) + read + write, "output": u.get("output_tokens") or 0,
                 "cache_read": read, "cache_write": write}
        return Reply(text="\n".join(text), tool_calls=calls, usage=usage,
                     stop_reason=data.get("stop_reason") or "",
                     raw={"model": self.model, "content": data["content"], "prefix": prefix, "tools": tool_defs})

    # ---- 流式接收 ----
    def _post_stream(self, url: str, payload: dict, headers: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=body, method="POST",
                                         headers={"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return self._read_events(r)
            except urllib.error.HTTPError as e:
                err = e.read().decode("utf-8", "replace")[:4000]
                if not (e.code in (408, 409, 429) or e.code >= 500):
                    raise ProviderError(f"HTTP {e.code}: {err[:500]}", e.code, err) from None
                last = ProviderError(f"HTTP {e.code}: {err[:300]}", e.code, err)
            except ProviderError as e:           # 传输途中服务端报错（如过载）
                last = e
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException,
                    json.JSONDecodeError, UnicodeDecodeError) as e:
                last = ProviderError(f"网络错误: {type(e).__name__}: {e}")
            if attempt < self.retries:
                time.sleep(min(2 ** attempt * 2, 30))
        raise last or ProviderError("未知错误")

    @staticmethod
    def _read_events(stream) -> dict:
        msg: dict = {}
        blocks: dict[int, dict] = {}
        partial: dict[int, str] = {}
        done = False
        for line in stream:
            line = line.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            t = ev.get("type")
            if t == "message_start":
                msg = ev["message"]
            elif t == "content_block_start":
                blocks[ev["index"]] = dict(ev["content_block"])
            elif t == "content_block_delta":
                b, d = blocks[ev["index"]], ev["delta"]
                k = d.get("type")
                if k == "text_delta":
                    b["text"] = b.get("text", "") + d["text"]
                elif k == "input_json_delta":
                    partial[ev["index"]] = partial.get(ev["index"], "") + d["partial_json"]
                elif k == "thinking_delta":
                    b["thinking"] = b.get("thinking", "") + d["thinking"]
                elif k == "signature_delta":
                    b["signature"] = b.get("signature", "") + d["signature"]
            elif t == "message_delta":
                msg.update(ev.get("delta") or {})
                msg["usage"] = {**(msg.get("usage") or {}), **(ev.get("usage") or {})}
            elif t == "message_stop":
                done = True
            elif t == "error":
                e = ev.get("error") or {}
                raise ProviderError(f"服务端中途报错: {e.get('type')}: {e.get('message')}", None, json.dumps(e))
        if not done:
            raise http.client.IncompleteRead(b"")
        for i, s in partial.items():
            if s.strip():
                try:
                    blocks[i]["input"] = json.loads(s)
                except ValueError:               # 写到一半被 max_tokens 截断
                    blocks[i].update(input={}, _bad_json=f"参数不完整: {s[:200]}")
        msg["content"] = [blocks[i] for i in sorted(blocks)]
        return msg
