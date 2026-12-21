"""工具注册表。每个工具 = 名字 + 说明 + JSON Schema + Python 函数。"""
from __future__ import annotations

import hashlib
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., str]
    kind: str = "read"   # read | write | exec | net | meta
    group: str = "core"  # 工具组：core 常驻，其余按需用 enable_tools 加载（省 token）

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class ToolContext:
    workspace: Path
    cwd: Path
    perms: Any
    ui: Any
    config: dict
    data_dir: Path
    memory: Any = None
    skills: Any = None
    interactive: bool = True
    read_files: dict = field(default_factory=dict)    # path -> mtime at read
    changed_files: set = field(default_factory=set)
    todos: list = field(default_factory=list)
    bg_procs: dict = field(default_factory=dict)
    spawn: Any = None          # 由 Agent 注入：创建子 Agent 的回调
    depth: int = 0             # 子 Agent 嵌套深度
    registry: Any = None       # 由 Agent 注入：用于 enable_tools

    def resolve(self, p: str) -> Path:
        q = Path(p).expanduser()
        return (q if q.is_absolute() else self.cwd / q).resolve()


def truncate(text: str, ctx: ToolContext, limit: int | None = None) -> str:
    """长输出只给模型看头尾，全文落盘，告诉模型路径——省上下文又不丢信息。"""
    limit = limit or int(ctx.config.get("tool_output_limit", 12000))
    if len(text) <= limit:
        return text
    out_dir = ctx.data_dir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.md5(text.encode("utf-8", "replace")).hexdigest()[:10]
    f = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{h}.txt"
    f.write_text(text, encoding="utf-8", errors="replace")
    half = limit // 2
    return (text[:half] + f"\n\n…（中间省略 {len(text) - limit} 个字符；完整输出已保存到 {f}，"
            f"需要时用 read_file 或 grep 查看）…\n\n" + text[-half:])


ARG_ALIASES = {"old_string": "old", "old_str": "old", "new_string": "new", "new_str": "new",
               "file_path": "path", "filepath": "path", "file": "path", "cmd": "command"}

GROUPS = {
    "testing": "接口与网站测试：http_request（带登录会话的请求）、load_test（并发压测）、isolation_check（多用户越权检查）、har_summary（分析 HAR）",
    "remote": "远程服务器：remote_run（ssh 执行命令）、remote_copy（scp 传文件）",
    "docs": "文档：doc_inspect（读 pptx/docx/xlsx/pdf）、pptx_lint（PPT 排版检查）、latex_build（编译 LaTeX 并查页数）",
    "devops": "工程：checksum（校验和比对）、package（打包交付 zip，路径用 / 分隔）、test_matrix（逐个文件跑测试、记基线、对比回归）、regression_check（回归对比）、code_stats（代码行数）、schedule_task（定时任务）",
    "vision": "图片：describe_image（让视觉模型看截图/图表）",
}


class Registry:
    def __init__(self):
        self.tools: dict[str, Tool] = {}
        self.active: set[str] = {"core"}

    def add(self, tool: Tool):
        self.tools[tool.name] = tool

    def enable(self, groups) -> list[str]:
        done = []
        for g in groups:
            if g in GROUPS or g == "core":
                self.active.add(g)
                done.append(g)
        return done

    def catalog(self) -> str:
        have = {t.group for t in self.tools.values()}
        return "\n".join(f"- {g}：{d}" for g, d in GROUPS.items() if g in have and g not in self.active)

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools.values() if t.group in self.active]

    def run(self, name: str, args: dict, ctx: ToolContext) -> tuple[str, bool]:
        """返回 (结果文本, 是否出错)。出错也返回文本给模型，让它自己纠正。"""
        if name == "__invalid__":
            return (f"工具调用格式错误：{args.get('error')}。请检查 JSON 是否合法后重试。", True)
        t = self.tools.get(name)
        if not t:
            return (f"没有名为 {name!r} 的工具。可用工具：{', '.join(self.tools)}", True)
        if t.group not in self.active:      # 模型直接叫了未加载组里的工具：自动加载该组再执行
            self.active.add(t.group)
        if "__parse_error__" in args:
            return (f"参数不是合法 JSON：{args['__parse_error__']}。请重新调用。", True)
        props = t.parameters.get("properties", {})
        for alias, real in ARG_ALIASES.items():   # 很多模型按 Claude Code 的习惯写 old_string/new_string/file_path
            if alias in args and real in props and real not in args:
                args = dict(args)
                args[real] = args.pop(alias)
        req = t.parameters.get("required", [])
        missing = [r for r in req if r not in args]
        if missing:
            return (f"缺少必填参数：{missing}（你传的是 {sorted(args)}，参数名要用 {sorted(props)}）", True)
        allowed = set(t.parameters.get("properties", {}))
        clean = {k: v for k, v in args.items() if k in allowed}
        try:
            return t.func(ctx, **clean), False
        except PermissionError as e:
            return f"权限被拒绝：{e}", True
        except Exception as e:  # noqa: BLE001
            tb = traceback.format_exc(limit=3)
            return f"工具执行出错：{type(e).__name__}: {e}\n{tb}", True


def build_registry(config: dict) -> Registry:
    from . import devops, docs, files, meta, net, remote, search, shell, vision, web

    reg = Registry()
    groups = {net: "testing", remote: "remote", docs: "docs", devops: "devops", vision: "vision"}
    for mod in (shell, files, search, web, meta, net, remote, docs, devops, vision):
        for t in mod.TOOLS:
            if t.name in config.get("disabled_tools", []):
                continue
            t.group = groups.get(mod, "core")
            reg.add(t)
    reg.enable(config.get("toolsets", {}).get("always", []))
    if config.get("browser", {}).get("enabled"):
        try:
            from . import browser
            for t in browser.TOOLS:
                t.group = "browser"
                reg.add(t)
            reg.active.add("browser")
        except ImportError:
            pass
    return reg
