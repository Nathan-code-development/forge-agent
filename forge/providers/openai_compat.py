"""OpenAI 兼容接口：覆盖 OpenAI、MiMo、DeepSeek、通义千问、Kimi、智谱、
Ollama、vLLM、LM Studio、OpenRouter 等几乎所有服务。"""
from __future__ import annotations

import json
import uuid

from .base import Provider, ProviderError, Reply, ToolCall, parse_json_loose


class OpenAICompatProvider(Provider):
    name = "openai"

    def __init__(self, model: str, base_url: str, api_key: str = "", **opts):
        super().__init__(model, **opts)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.extra_body = opts.get("extra_body") or {}
        self.supports_native_tools = bool(opts.get("native_tools", True))
        # 部分推理模型（o1/o3、某些国产 reasoning 版）不接受 temperature
        self.send_temperature = bool(opts.get("send_temperature", True))
        self.max_tokens_field = opts.get("max_tokens_field", "max_tokens")
        # 鉴权头：bearer（OpenAI 标准）| api-key（MiMo 官方 curl 示例的写法）| both
        default_auth = "both" if "xiaomimimo.com" in self.base_url else "bearer"
        self.auth_header = opts.get("auth_header", default_auth)
        self.extra_headers = opts.get("extra_headers") or {}
        # MiMo 官方要求：带工具调用的历史 assistant 消息必须把 reasoning_content 原样传回，否则可能返回 400
        self.send_reasoning = bool(opts.get("send_reasoning", "mimo" in model.lower()))

    def _headers(self) -> dict:
        h = dict(self.extra_headers)
        if self.api_key:
            if self.auth_header in ("bearer", "both"):
                h["Authorization"] = f"Bearer {self.api_key}"
            if self.auth_header in ("api-key", "both"):
                h["api-key"] = self.api_key
        return h

    def _convert(self, messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            role = m["role"]
            if role == "assistant" and m.get("tool_calls"):
                out.append({
                    "role": "assistant",
                    "content": m.get("content") or "",
                    "tool_calls": [
                        {"id": tc["id"], "type": "function",
                         "function": {"name": tc["name"],
                                      "arguments": json.dumps(tc["args"], ensure_ascii=False)}}
                        for tc in m["tool_calls"]
                    ],
                })
                if self.send_reasoning and m.get("reasoning"):
                    out[-1]["reasoning_content"] = m["reasoning"]
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"],
                            "content": m["content"]})
            elif m.get("images"):
                parts = [{"type": "text", "text": m["content"] or ""}]
                parts += [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
                          for mime, b64 in m["images"]]
                out.append({"role": role, "content": parts})
            else:
                out.append({"role": role, "content": m["content"]})
        return out

    def chat(self, messages, tools=None) -> Reply:
        payload = {"model": self.model, "messages": self._convert(messages),
                   self.max_tokens_field: self.max_tokens}
        if self.send_temperature:
            payload["temperature"] = self.temperature
        if tools and self.supports_native_tools:
            payload["tools"] = [
                {"type": "function",
                 "function": {"name": t["name"], "description": t["description"],
                              "parameters": t["parameters"]}}
                for t in tools
            ]
            payload["tool_choice"] = "auto"
        payload.update(self.extra_body)
        data = self._post_json(f"{self.base_url}/chat/completions", payload, self._headers())
        if "choices" not in data or not data["choices"]:
            raise ProviderError(f"返回里没有 choices: {str(data)[:500]}")
        ch = data["choices"][0]
        msg = ch.get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = parse_json_loose(fn.get("arguments") or "{}")
            except ValueError as e:
                args = {"__parse_error__": str(e)}
            calls.append(ToolCall(id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                                  name=fn.get("name", ""), args=args))
        u = data.get("usage") or {}
        return Reply(
            text=msg.get("content") or "",
            tool_calls=calls,
            usage={"input": u.get("prompt_tokens", 0), "output": u.get("completion_tokens", 0),
                   "cache_read": (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0},
            stop_reason=ch.get("finish_reason") or "",
            reasoning=msg.get("reasoning_content") or msg.get("reasoning") or "",
        )
