"""元工具：待办清单、向用户提问、记忆、技能、子 Agent。"""
from __future__ import annotations

from . import Tool, ToolContext

STATUS = {"pending": "☐", "in_progress": "▶", "completed": "☑", "blocked": "⏸"}


def todo_write(ctx: ToolContext, items: list) -> str:
    clean = []
    for it in items:
        if isinstance(it, str):
            it = {"content": it, "status": "pending"}
        st = it.get("status", "pending")
        if st not in STATUS:
            st = "pending"
        clean.append({"content": str(it.get("content", "")).strip(), "status": st})
    ctx.todos[:] = clean
    ctx.ui.todos(clean)
    left = sum(1 for t in clean if t["status"] not in ("completed", "blocked"))
    return f"待办已更新：共 {len(clean)} 项，未完成 {left} 项。"


def ask_user(ctx: ToolContext, question: str, options: list | None = None) -> str:
    if not ctx.interactive:
        return ("用户当前不在（无人值守运行）。请按最合理的理解继续，"
                "并在最终答复开头写明你做了哪个假设。")
    return "用户回答：" + ctx.ui.ask(question, options or [])


def memory_save(ctx: ToolContext, text: str, tags: list | None = None) -> str:
    if not ctx.memory:
        return "记忆功能未启用。"
    mid = ctx.memory.add(text, tags=tags or [], source="agent")
    return f"已记住（id={mid}）。"


def memory_search(ctx: ToolContext, query: str, k: int = 8) -> str:
    if not ctx.memory:
        return "记忆功能未启用。"
    hits = ctx.memory.search(query, k=int(k))
    if not hits:
        return "没有相关记忆。"
    return "\n".join(f"- [{h['id']}] ({','.join(h.get('tags', []))}) {h['text']}" for h in hits)


def load_skill(ctx: ToolContext, name: str) -> str:
    if not ctx.skills:
        return "没有可用技能。"
    sk = ctx.skills.get(name)
    if not sk:
        return f"没有名为 {name} 的技能。可用：{', '.join(ctx.skills.names())}"
    return f"# 技能：{sk['name']}\n（目录：{sk['dir']}）\n\n{sk['body']}"


def enable_tools(ctx: ToolContext, groups: list) -> str:
    reg = getattr(ctx, "registry", None)
    if reg is None:
        return "工具组不可用。"
    done = reg.enable(groups)
    if not done:
        from . import GROUPS
        return f"没有这些工具组：{groups}。可选：{list(GROUPS)}"
    names = [t.name for t in reg.tools.values() if t.group in done]
    return f"已加载 {done}：{names}。下一步起可以直接调用。"


def delegate(ctx: ToolContext, task: str, context: str = "") -> str:
    if ctx.spawn is None:
        return "子 Agent 不可用。"
    if ctx.depth >= 1:
        return "子 Agent 不能再派生子 Agent，请自己完成。"
    return ctx.spawn(task, context)


TOOLS = [
    Tool("todo_write",
         "维护任务清单（整体替换）。多于 3 步的任务开始时就建清单；开始做某项时标 in_progress，"
         "做完立刻标 completed。同一时间只有一项 in_progress。最后一项通常是\"检查/验证结果\"。"
         "需要用户/PM 拍板、或卡在外部条件上的项标 blocked，并在汇报里写明要谁决定什么——不要替用户做决定。",
         {"type": "object", "properties": {"items": {"type": "array", "items": {
             "type": "object", "properties": {
                 "content": {"type": "string"},
                 "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "blocked"]}},
             "required": ["content", "status"]}}}, "required": ["items"]},
         todo_write, "meta"),
    Tool("ask_user",
         "向用户提一个问题并等待回答。只在\"猜错代价大且无法从文件/环境中查到\"时用；能自己查的先查。",
         {"type": "object", "properties": {
             "question": {"type": "string"},
             "options": {"type": "array", "items": {"type": "string"}, "description": "可选的备选答案"}},
          "required": ["question"]}, ask_user, "meta"),
    Tool("memory_save",
         "把跨会话也有用的事实存入长期记忆：用户偏好、环境信息（系统、路径、服务器）、项目状态与关键决定。"
         "不要存密钥、密码、token。一条记忆写成一句独立可读的话。",
         {"type": "object", "properties": {
             "text": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}},
          "required": ["text"]}, memory_save, "meta"),
    Tool("memory_search", "检索长期记忆（中英文都可以）。用户提到\"之前/上次/那个项目\"时先查。",
         {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"}},
          "required": ["query"]}, memory_search, "meta"),
    Tool("load_skill", "加载一个技能的完整操作手册。系统提示里列出了可用技能及其适用场景，匹配时先加载再动手。",
         {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
         load_skill, "meta"),
    Tool("enable_tools",
         "加载专用工具组（系统提示里列出了可选的组和用途）。任务需要时先加载再调用，例如做压测前加载 testing。",
         {"type": "object", "properties": {"groups": {"type": "array", "items": {"type": "string"}}},
          "required": ["groups"]}, enable_tools, "meta"),
    Tool("delegate",
         "把一个边界清晰、可独立完成的子任务交给全新上下文的子 Agent（如：在大代码库里查某个调用链、"
         "通读一份长日志找根因）。它看不到当前对话，所以 task 和 context 要写全。返回它的最终报告"
         "（带文件:行号和关键原文片段）。报告里已经贴出的片段直接用，不要再读一遍；只有要编辑那一处时才 read_file。"
         "子 Agent 有步数和 token 上限，一次只交一个具体问题，不要把整个项目的审计都丢给它。",
         {"type": "object", "properties": {
             "task": {"type": "string"}, "context": {"type": "string", "description": "子 Agent 需要的背景"}},
          "required": ["task"]}, delegate, "meta"),
]
