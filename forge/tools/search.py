"""在代码/文本里找东西：glob 找文件，grep 找内容。有 ripgrep 就用，没有就纯 Python。"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import Tool, ToolContext, truncate

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", ".forge", ".idea"}


def _walk(root: Path):
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for f in files:
            yield Path(cur) / f


def glob_files(ctx: ToolContext, pattern: str, path: str = ".") -> str:
    root = ctx.resolve(path)
    pat = pattern.replace("\\", "/")
    hits = []
    for f in _walk(root):
        rel = f.relative_to(root).as_posix()
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(f.name, pat):
            hits.append(f)
    hits.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    if not hits:
        return f"没有匹配 {pattern} 的文件（在 {root} 下）"
    lines = [str(h.relative_to(root)) for h in hits[:300]]
    more = f"\n…共 {len(hits)} 个，只列前 300" if len(hits) > 300 else ""
    return "\n".join(lines) + more


def grep(ctx: ToolContext, pattern: str, path: str = ".", glob: str = "", ignore_case: bool = False,
         context: int = 0) -> str:
    root = ctx.resolve(path)
    rg = shutil.which("rg")
    if rg:
        cmd = [rg, "-n", "--no-heading", "--color", "never", "-M", "400"]
        if ignore_case:
            cmd.append("-i")
        if context:
            cmd += ["-C", str(int(context))]
        if glob:
            cmd += ["-g", glob]
        cmd += ["-e", pattern, str(root)]
        r = subprocess.run(cmd, capture_output=True)
        out = r.stdout.decode("utf-8", "replace")
        return truncate(out or "无匹配", ctx)
    flags = re.I if ignore_case else 0
    try:
        rx = re.compile(pattern, flags)
    except re.error as e:
        return f"正则错误：{e}"
    files = [root] if root.is_file() else _walk(root)
    out, n = [], 0
    for f in files:
        if glob and not fnmatch.fnmatch(f.name, glob):
            continue
        try:
            if f.stat().st_size > 5_000_000:
                continue
            lines = f.read_text(encoding="utf-8", errors="strict").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, 1):
            if rx.search(line):
                lo, hi = max(1, i - context), min(len(lines), i + context)
                for j in range(lo, hi + 1):
                    out.append(f"{f}:{j}:{lines[j - 1][:400]}")
                n += 1
                if n >= 500:
                    return truncate("\n".join(out) + "\n…（超过 500 处，已截断）", ctx)
    return truncate("\n".join(out) or "无匹配", ctx)


TOOLS = [
    Tool("glob", "按通配符找文件，例如 **/*.py、src/**/application*.yml。按修改时间倒序。",
         {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
          "required": ["pattern"]}, glob_files, "read"),
    Tool("grep", "用正则在文件内容里搜索，返回 文件:行号:内容。glob 可限定文件名，如 *.java。",
         {"type": "object", "properties": {
             "pattern": {"type": "string"}, "path": {"type": "string"}, "glob": {"type": "string"},
             "ignore_case": {"type": "boolean"}, "context": {"type": "integer", "description": "上下文行数"}},
          "required": ["pattern"]}, grep, "read"),
]
