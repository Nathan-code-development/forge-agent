"""文本协议工具调用：给不支持 function calling 的模型（很多本地小模型、
部分国产模型的早期版本）用。把工具说明写进系统提示词，再从回复文本里解析
<tool_call>{...}</tool_call>。这是"配合任何大模型"的关键一环。"""
from __future__ import annotations

import json
import re
import uuid

from .base import Provider, Reply, ToolCall, parse_json_loose

PROTOCOL = """
# 工具调用格式（必须严格遵守）
你没有原生的函数调用能力，请用下面的文本格式调用工具。每次调用写成一行 JSON，包在标签里：

<tool_call>{"name": "工具名", "arguments": {"参数名": "值"}}</tool_call>

规则：
- 可以在一条回复里写多个 <tool_call>，它们会按顺序执行。
- 写完 <tool_call> 后立刻停止输出，等待结果；不要自己编造工具结果。
- 结果会以 <tool_result name="..."> ... </tool_result> 的形式发给你。
- 任务完成、不再需要工具时，直接写最终答复，不要包含 <tool_call>。
- arguments 必须是合法 JSON：字符串里的换行写成 \\n，双引号写成 \\"。

# 可用工具
"""

CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
# 有些模型忘了闭合标签
OPEN_RE = re.compile(r"<tool_call>\s*(\{.*)", re.S)


def render_tools(tools: list[dict]) -> str:
    lines = []
    for t in tools:
        lines.append(f"## {t['name']}\n{t['description']}\n参数 JSON Schema: "
                     + json.dumps(t["parameters"], ensure_ascii=False))
    return "\n\n".join(lines)


def parse_calls(text: str) -> tuple[str, list[ToolCall]]:
    calls = []
    raw = CALL_RE.findall(text)
    if not raw:
        m = OPEN_RE.search(text)
        if m:
            raw = [m.group(1)]
    for r in raw:
        try:
            obj = parse_json_loose(r)
        except ValueError as e:
            calls.append(ToolCall(id=f"t_{uuid.uuid4().hex[:8]}", name="__invalid__",
                                  args={"error": str(e), "raw": r[:500]}))
            continue
        name = obj.get("name") or obj.get("tool") or ""
        args = obj.get("arguments", obj.get("args", obj.get("parameters", {})))
        if isinstance(args, str):
            try:
                args = parse_json_loose(args)
            except ValueError:
                args = {"__parse_error__": args[:300]}
        calls.append(ToolCall(id=f"t_{uuid.uuid4().hex[:8]}", name=name, args=args or {}))
    visible = CALL_RE.sub("", text)
    if not CALL_RE.search(text) and calls:
        visible = text[: text.find("<tool_call>")]
    return visible.strip(), calls


class TextToolProvider(Provider):
    """包装任意 Provider，用文本协议代替原生工具调用。"""

    def __init__(self, inner: Provider):
        self.inner = inner
        self.model = inner.model
        self.context_window = inner.context_window
        self.max_tokens = inner.max_tokens
        self.name = inner.name + "+text"
        self.supports_native_tools = False

    def _convert(self, messages, tools):
        out = []
        for m in messages:
            r = m["role"]
            if r == "system":
                c = m["content"]
                if tools:
                    c += "\n" + PROTOCOL + render_tools(tools)
                out.append({"role": "system", "content": c})
            elif r == "assistant":
                c = m.get("content") or ""
                for tc in m.get("tool_calls") or []:
                    c += "\n<tool_call>" + json.dumps(
                        {"name": tc["name"], "arguments": tc["args"]}, ensure_ascii=False) + "</tool_call>"
                out.append({"role": "assistant", "content": c.strip() or "(空)"})
            elif r == "tool":
                block = f'<tool_result name="{m.get("name", "")}">\n{m["content"]}\n</tool_result>'
                # 连续的工具结果合并成一条 user 消息
                if out and out[-1]["role"] == "user" and out[-1].get("_tool"):
                    out[-1]["content"] += "\n" + block
                else:
                    out.append({"role": "user", "content": block, "_tool": True})
            else:
                out.append({"role": "user", "content": m["content"]})
        for m in out:
            m.pop("_tool", None)
        return out

    def chat(self, messages, tools=None) -> Reply:
        rep = self.inner.chat(self._convert(messages, tools), tools=None)
        if not tools:
            return rep
        visible, calls = parse_calls(rep.text)
        rep.text, rep.tool_calls = visible, calls
        return rep
