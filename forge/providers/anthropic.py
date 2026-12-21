"""Anthropic Messages API 原生适配（Claude 系列）。"""
from __future__ import annotations

from .base import Provider, ProviderError, Reply, ToolCall


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, model: str, api_key: str, base_url: str = "https://api.anthropic.com", **opts):
        super().__init__(model, **opts)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def _convert(self, messages):
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        out: list[dict] = []

        def push(role, block):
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
                if m.get("content"):
                    push("assistant", {"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    push("assistant", {"type": "tool_use", "id": tc["id"],
                                       "name": tc["name"], "input": tc["args"]})
                if not m.get("content") and not m.get("tool_calls"):
                    push("assistant", {"type": "text", "text": "(空)"})
            elif r == "tool":
                push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                              "content": m["content"]})
        return system, out

    def chat(self, messages, tools=None) -> Reply:
        system, msgs = self._convert(messages)
        payload = {"model": self.model, "max_tokens": self.max_tokens,
                   "messages": msgs, "temperature": self.temperature}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [{"name": t["name"], "description": t["description"],
                                 "input_schema": t["parameters"]} for t in tools]
        data = self._post_json(f"{self.base_url}/v1/messages", payload,
                               {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"})
        if "content" not in data:
            raise ProviderError(f"异常返回: {str(data)[:500]}")
        text, calls = [], []
        for b in data["content"]:
            if b.get("type") == "text":
                text.append(b["text"])
            elif b.get("type") == "tool_use":
                calls.append(ToolCall(id=b["id"], name=b["name"], args=b.get("input") or {}))
        u = data.get("usage") or {}
        return Reply(text="\n".join(text), tool_calls=calls,
                     usage={"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0)},
                     stop_reason=data.get("stop_reason", ""))
