"""终端界面（零依赖，ANSI 颜色；Windows 10+ 终端也支持）。"""
from __future__ import annotations

import json
import os
import sys

if os.name == "nt":
    os.system("")  # 打开 Windows 控制台的 ANSI 支持
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass

C = {"dim": "\033[2m", "b": "\033[1m", "cyan": "\033[36m", "green": "\033[32m",
     "yellow": "\033[33m", "red": "\033[31m", "mag": "\033[35m", "x": "\033[0m"}
if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
    C = {k: "" for k in C}


def _short(args: dict, n=160) -> str:
    if "command" in args:
        s = args["command"]
    elif "path" in args:
        s = args["path"] + (f"  ({len(args['content'])} 字符)" if "content" in args else "")
    elif "query" in args:
        s = args["query"]
    elif "url" in args:
        s = args["url"]
    else:
        s = json.dumps(args, ensure_ascii=False)
    s = s.replace("\n", " ⏎ ")
    return s[:n] + ("…" if len(s) > n else "")


class TerminalUI:
    def __init__(self, verbose: bool = False):
        self.verbose = verbose

    def info(self, msg):
        print(f"{C['dim']}{msg}{C['x']}", flush=True)

    def error(self, msg):
        print(f"{C['red']}✗ {msg}{C['x']}", flush=True)

    def assistant(self, text):
        if text.strip():
            print(f"\n{C['b']}Forge{C['x']} {text.strip()}\n", flush=True)

    def tool_start(self, name, args):
        print(f"{C['cyan']}● {name}{C['x']} {C['dim']}{_short(args)}{C['x']}", flush=True)

    def tool_end(self, name, result, is_error):
        lines = result.strip().splitlines()
        head = lines[:6] if self.verbose else lines[:2]
        col = C["red"] if is_error else C["dim"]
        for l in head:
            print(f"  {col}│ {l[:200]}{C['x']}")
        if len(lines) > len(head):
            print(f"  {C['dim']}│ …（共 {len(lines)} 行）{C['x']}", flush=True)

    def todos(self, items):
        marks = {"pending": "☐", "in_progress": f"{C['yellow']}▶", "completed": f"{C['green']}☑"}
        print(f"{C['mag']}── 待办 ──{C['x']}")
        for t in items:
            print(f"  {marks[t['status']]} {t['content']}{C['x']}")

    def confirm(self, title, detail) -> str:
        print(f"\n{C['yellow']}? {title}{C['x']}\n  {detail[:1500]}")
        while True:
            a = input(f"  允许吗？[y]是 / [a]本次会话都允许 / [n]否 > ").strip().lower()
            if a in ("y", "yes", "是", ""):
                return "yes"
            if a in ("a", "always"):
                return "always"
            if a in ("n", "no", "否"):
                return "no"

    def ask(self, question, options) -> str:
        print(f"\n{C['yellow']}? {question}{C['x']}")
        for i, o in enumerate(options, 1):
            print(f"  {i}. {o}")
        a = input("  > ").strip()
        if a.isdigit() and options and 1 <= int(a) <= len(options):
            return options[int(a) - 1]
        return a

    def usage(self, u):
        cached = f"（其中缓存命中 {u['cache_read']:,}）" if u.get("cache_read") else ""
        refused = f"  被拒 {u['refusals']} 次" if u.get("refusals") else ""
        self.info(f"[tokens 输入 {u.get('input', 0):,}{cached} / 输出 {u.get('output', 0):,}  步数 {u.get('steps', 0)}{refused}]")


class QuietUI(TerminalUI):
    """评测/无人值守用：不打印过程，不等待输入。"""

    def __init__(self):
        super().__init__(False)
        self.log: list[str] = []

    def info(self, msg):
        self.log.append(str(msg))

    error = assistant = info

    def tool_start(self, name, args):
        self.log.append(f"tool {name} {_short(args)}")

    def tool_end(self, *a):
        pass

    def todos(self, items):
        pass

    def confirm(self, *a):
        return "no"

    def ask(self, *a):
        return ""

    def usage(self, u):
        pass
