"""文件读写。规则借鉴成熟编程 Agent 的做法：
- 改已有文件前必须先读过（防止盲改覆盖）；
- edit 用"精确字符串替换"，old 必须唯一，改动最小、可审查；
- 读文件带行号，大文件分段读。"""
from __future__ import annotations

import difflib
import os
from pathlib import Path

from . import Tool, ToolContext, truncate

TEXT_LIMIT = 2_000_000


def _check_fresh(ctx: ToolContext, p: Path):
    if p.exists():
        key = str(p)
        if key not in ctx.read_files:
            raise PermissionError(f"修改已有文件前必须先用 read_file 读它：{p}")
        if abs(p.stat().st_mtime - ctx.read_files[key]) > 1e-3:
            raise PermissionError(f"{p} 在你读过之后被改动过（可能是命令或用户改的），请重新 read_file 再改。")


def _mark(ctx: ToolContext, p: Path):
    ctx.read_files[str(p)] = p.stat().st_mtime
    ctx.changed_files.add(str(p))


def read_file(ctx: ToolContext, path: str, offset: int = 1, limit: int = 0) -> str:
    p = ctx.resolve(path)
    if not p.exists():
        near = [x.name for x in p.parent.iterdir()][:30] if p.parent.exists() else []
        return f"文件不存在：{p}" + (f"\n同目录下有：{near}" if near else "")
    if p.is_dir():
        return f"{p} 是目录，请用 list_dir。"
    if p.stat().st_size > TEXT_LIMIT and not limit:
        limit = 2000
    raw = p.read_bytes()
    if b"\x00" in raw[:8000]:
        return f"{p} 是二进制文件（{len(raw)} 字节）。需要的话用 run_command 调用合适的程序处理（如 unzip、python 脚本）。"
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    ctx.read_files[str(p)] = p.stat().st_mtime
    offset = max(1, int(offset or 1))
    limit = int(limit or 0) or int(ctx.config.get("read_default_lines", 400))
    chunk = lines[offset - 1 : offset - 1 + limit]
    body = "\n".join(f"{i:>6}\t{l}" for i, l in enumerate(chunk, offset))
    more = len(lines) - (offset - 1 + len(chunk))
    if more > 0:
        body += f"\n…（还有 {more} 行，用 offset={offset + len(chunk)} 继续读）"
    return truncate(body or "(空文件)", ctx, limit=60000)


def write_file(ctx: ToolContext, path: str, content: str) -> str:
    p = ctx.resolve(path)
    _check_fresh(ctx, p)
    ok, why = ctx.perms.check_write(p)
    if not ok:
        raise PermissionError(why)
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="")
    _mark(ctx, p)
    return f"{'覆盖' if existed else '新建'} {p}（{len(content.splitlines())} 行）"


def edit_file(ctx: ToolContext, path: str, old: str, new: str, replace_all: bool = False) -> str:
    p = ctx.resolve(path)
    if not p.exists():
        return f"文件不存在：{p}。新文件请用 write_file。"
    _check_fresh(ctx, p)
    text = p.read_text(encoding="utf-8", errors="replace")
    n = text.count(old)
    if n == 0:
        # 给模型一点线索：最相近的片段
        cands = difflib.get_close_matches(old.strip().splitlines()[0] if old.strip() else old,
                                          text.splitlines(), n=3, cutoff=0.5)
        hint = ("\n最相近的行：\n" + "\n".join(cands)) if cands else ""
        return f"没找到要替换的原文（注意缩进、空格、换行要完全一致）。{hint}"
    if n > 1 and not replace_all:
        return f"原文出现了 {n} 次，不唯一。请多带几行上下文，或设 replace_all=true。"
    ok, why = ctx.perms.check_write(p)
    if not ok:
        raise PermissionError(why)
    new_text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    p.write_text(new_text, encoding="utf-8", newline="")
    _mark(ctx, p)
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "旧", "新", n=1))
    return f"已修改 {p}（替换 {n if replace_all else 1} 处）\n{diff[:3000]}"


def list_dir(ctx: ToolContext, path: str = ".", depth: int = 2) -> str:
    root = ctx.resolve(path)
    if not root.is_dir():
        return f"不是目录：{root}"
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".idea", ".forge"}
    out, count = [], 0
    for cur, dirs, files in os.walk(root):
        rel = Path(cur).relative_to(root)
        d = 0 if str(rel) == "." else len(rel.parts)
        dirs[:] = sorted(x for x in dirs if x not in skip)
        if d >= int(depth):
            dirs[:] = []
        ind = "  " * d
        if d:
            out.append(f"{'  ' * (d - 1)}{rel.name}/")
        for f in sorted(files):
            fp = Path(cur) / f
            try:
                sz = fp.stat().st_size
            except OSError:
                sz = -1
            out.append(f"{ind}{f}  ({sz:,} B)")
            count += 1
            if count > 800:
                out.append("…（太多了，已截断；请缩小范围）")
                return "\n".join(out)
    return f"{root}\n" + "\n".join(out)


TOOLS = [
    Tool("read_file", "读取文本文件，返回带行号的内容。默认最多 400 行；大文件先 grep 找到位置，再用 offset/limit 只读需要的片段。改文件前必须先读。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "offset": {"type": "integer", "description": "起始行号，从 1 开始"},
             "limit": {"type": "integer", "description": "最多读多少行"}}, "required": ["path"]},
         read_file, "read"),
    Tool("write_file", "新建文件或整体覆盖文件（会自动建目录）。覆盖已有文件前必须先 read_file。小改动请用 edit_file。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "content": {"type": "string", "description": "完整文件内容"}},
          "required": ["path", "content"]},
         write_file, "write"),
    Tool("edit_file", "精确替换文件中的一段文字。old 必须与文件内容逐字一致（含缩进）且唯一出现；"
                      "不唯一时多带几行上下文。replace_all=true 替换全部。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"},
             "replace_all": {"type": "boolean"}}, "required": ["path", "old", "new"]},
         edit_file, "write"),
    Tool("list_dir", "列出目录结构（默认 2 层，自动跳过 node_modules/.git 等）。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "depth": {"type": "integer"}}},
         list_dir, "read"),
]
