"""执行命令。Windows 用 PowerShell，Linux/macOS 用 bash。

之前对话里最费时间的环节，是你把命令贴进终端、再把日志贴回来。
这个工具让 Agent 自己跑命令、自己读日志，循环直到问题解决。"""
from __future__ import annotations

import os
import re
import platform
import shutil
import subprocess
import time
from pathlib import Path

from . import Tool, ToolContext, truncate

MARK = "__FORGE_CWD__"
EXIT_MARK = "__FORGE_EXIT__"
EXIT_RE = re.compile(re.escape(EXIT_MARK) + r"(-?\d+)")


def _shell_kind(ctx: ToolContext) -> str:
    k = ctx.config.get("shell", "auto")
    if k != "auto":
        return k
    if platform.system() == "Windows":
        return "powershell"
    return "bash" if shutil.which("bash") else "sh"


def _split_chain(line: str) -> list[tuple[str, str]]:
    """按引号外的 && / || 切分，返回 [(连接符, 片段)]，第一个连接符为空。"""
    parts, buf, op, q, i = [], "", "", None, 0
    while i < len(line):
        ch = line[i]
        if q:
            buf += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            buf += ch
        elif line.startswith("&&", i) or line.startswith("||", i):
            parts.append((op, buf.strip()))
            op, buf = line[i : i + 2], ""
            i += 2
            continue
        else:
            buf += ch
        i += 1
    parts.append((op, buf.strip()))
    return parts


def _call_op(stmt: str) -> str:
    """PowerShell 里以引号开头的语句是字符串表达式，不会被执行：
    "C:/x/python.exe" a.py 会报 Unexpected token。前面补上调用运算符 &。"""
    return "& " + stmt if stmt[:1] in ("\"", "'") else stmt


def adapt_powershell(cmd: str, legacy: bool) -> str:
    """把模型常写的 bash 风格命令改成 PowerShell 能执行的形式。
    legacy=True 表示 Windows 自带的 PowerShell 5.1（不支持 && 和 ||）。"""
    if "@\"" in cmd or "@'" in cmd:      # here-string，原样执行
        return cmd
    out = []
    for line in cmd.splitlines() or [""]:
        chain = _split_chain(line)
        if len(chain) == 1 or not legacy:
            segs = [(op, _call_op(s)) for op, s in chain]
            out.append(" ".join(f"{op} {s}".strip() for op, s in segs))
            continue
        # a && b || c  →  a; if ($?) { b; if (-not $?) { c } }
        expr = _call_op(chain[-1][1])
        for k in range(len(chain) - 1, 0, -1):
            cond = "$?" if chain[k][0] == "&&" else "-not $?"
            expr = f"{_call_op(chain[k - 1][1])}; if ({cond}) {{ {expr} }}"
        out.append(expr)
    return "\n".join(out)


def _build(cmd: str, kind: str, keep_exit: bool = False) -> list[str]:
    """PowerShell 的脚本末尾不能写 exit：它会在表格类结果（pwd、Get-ChildItem | Select-Object 等）
    排版完成前结束进程，输出整个丢失。所以让脚本自然结束，退出码用标记行传回，由 real_exit 读取。
    keep_exit=True 只给不解析输出的场合（后台进程）用。"""
    if kind == "powershell":
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        legacy = "pwsh" not in Path(exe).name.lower()
        cmd = adapt_powershell(cmd, legacy)
        script = (
            "$ErrorActionPreference='Continue'; "
            "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
            "if ($PSStyle) { $PSStyle.OutputRendering='PlainText' }; "      # PowerShell 7：表头不要颜色控制符
            f"{cmd}\n"
            "$__ec = if ($LASTEXITCODE -ne $null) { $LASTEXITCODE } elseif ($?) { 0 } else { 1 }; "
            + ("exit $__ec" if keep_exit else
               f"Write-Output \"`n{MARK}$((Get-Location).Path)\"; Write-Output \"{EXIT_MARK}$__ec\"")
        )
        return [exe, "-NoProfile", "-NonInteractive", "-Command", script]
    if kind == "cmd":
        return ["cmd", "/d", "/s", "/c", f"{cmd} & echo. & echo {MARK}%CD%"]
    script = f"{cmd}\n__ec=$?; printf '\\n{MARK}%s\\n' \"$PWD\"; exit $__ec"
    return [shutil.which(kind) or "/bin/sh", "-c", script]


def real_exit(out: str, returncode: int) -> tuple[str, int]:
    """取出退出码标记，返回 (去掉标记行的输出, 退出码)。没有标记（命令自己 exit 了、语法错误、非 PowerShell）就用进程退出码。"""
    m = EXIT_RE.findall(out)
    if not m:
        return out, returncode
    return "\n".join(l for l in out.splitlines() if not EXIT_RE.search(l)), int(m[-1])


def split_marker(out: str) -> tuple[str, str]:
    """去掉记录工作目录的标记行，其余输出原样保留。
    PowerShell 的表格输出可能晚于标记行出现，不能只取标记前面的部分（否则会丢输出）。"""
    newcwd, keep = "", []
    for line in out.splitlines():
        if MARK in line:
            before, _, after = line.partition(MARK)
            newcwd = after.strip() or newcwd
            if before.strip():
                keep.append(before)
        else:
            keep.append(line)
    return "\n".join(keep).strip("\n").rstrip(), newcwd


def run_command(ctx: ToolContext, command: str, timeout: int = 120, background: bool = False,
                cwd: str = "") -> str:
    ok, why = ctx.perms.check_exec(command)
    if not ok:
        raise PermissionError(why)
    work = ctx.resolve(cwd) if cwd else ctx.cwd
    kind = _shell_kind(ctx)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if kind == "powershell" and platform.system() != "Windows":
        env.setdefault("TERM", "xterm")       # 没有终端宽度时 PowerShell 画不出表格
    if background:
        log_dir = ctx.data_dir / "bg"
        log_dir.mkdir(parents=True, exist_ok=True)
        log = log_dir / f"{int(time.time())}.log"
        fh = open(log, "w", encoding="utf-8", errors="replace")
        kw = {}
        if platform.system() == "Windows":
            kw["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        p = subprocess.Popen(_build(command, kind, keep_exit=True), cwd=work, stdout=fh, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env=env, **kw)
        ctx.bg_procs[p.pid] = {"cmd": command, "log": str(log), "proc": p}
        time.sleep(2)
        head = log.read_text(encoding="utf-8", errors="replace")[-3000:]
        state = "仍在运行" if p.poll() is None else f"已退出，退出码 {p.returncode}"
        return (f"已在后台启动（pid={p.pid}，{state}）。日志：{log}\n用 bg_status 查看输出。\n"
                f"--- 最初 2 秒的输出 ---\n{head}")
    timeout = max(1, min(int(timeout), int(ctx.config.get("max_command_timeout", 1800))))
    t0 = time.time()
    try:
        r = subprocess.run(_build(command, kind), cwd=work, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace") + (e.stderr or b"").decode("utf-8", "replace")
        return truncate(f"⏱ 超时（{timeout}s）被终止。若是服务器/监听类命令，请改用 background=true。\n{out}", ctx)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    # 每条命令都从任务目录开始；命令里的 cd 只在这一条命令里有效，不会改变后续命令和文件工具的相对路径基准
    out, code = real_exit(out, r.returncode)
    out, newcwd = split_marker(out)
    cd_note = ""
    if newcwd and Path(newcwd).is_dir() and Path(newcwd).resolve() != Path(work).resolve():
        cd_note = (f"\n（这条命令结束时在 {newcwd}；下一条命令和文件工具仍从 {ctx.cwd} 开始。"
                   f"要在别的目录执行，就在同一条命令里 cd，或用 cwd 参数。）")
    res = out
    if err.strip():
        res += ("\n" if res else "") + "[stderr]\n" + err.rstrip()
    res = res or "(无输出)"
    note = ""
    if re.search(r"Compress-Archive", command, re.I):
        note = ("\n⚠ Windows PowerShell 5.1 的 Compress-Archive 用反斜杠作 zip 内路径分隔符，"
                "在 Linux/Mac 上解压目录会乱。交付用的 zip 请改用 package 工具重新打包。")
    return truncate(f"{res}\n[exit={code}  用时 {time.time() - t0:.1f}s  cwd={work}]{note}{cd_note}", ctx)


def bg_status(ctx: ToolContext, pid: int = 0, tail: int = 60, stop: bool = False) -> str:
    if not ctx.bg_procs:
        return "没有后台进程。"
    if not pid:
        rows = []
        for k, v in ctx.bg_procs.items():
            st = "运行中" if v["proc"].poll() is None else f"退出({v['proc'].returncode})"
            rows.append(f"pid={k} [{st}] {v['cmd'][:80]}  日志={v['log']}")
        return "\n".join(rows)
    v = ctx.bg_procs.get(int(pid))
    if not v:
        return f"找不到 pid={pid}"
    if stop and v["proc"].poll() is None:
        v["proc"].terminate()
        time.sleep(1)
    lines = Path(v["log"]).read_text(encoding="utf-8", errors="replace").splitlines()[-int(tail):]
    st = "运行中" if v["proc"].poll() is None else f"已退出({v['proc'].returncode})"
    return f"[{st}] {v['cmd']}\n" + "\n".join(lines)


TOOLS = [
    Tool(
        "run_command",
        "在终端执行命令并返回输出和退出码。Windows 上是 PowerShell，Linux/macOS 上是 bash。"
        "每条命令都从任务目录开始，cd 只在本条命令内有效；要在子目录里执行就用 cwd 参数（或同一条命令里先 cd）。长时间运行的服务（dev server、docker compose up 不带 -d 等）用 background=true。"
        "可以用它跑测试、构建、git、docker、ssh、curl 等。不要用它来读/写文件——用专门的文件工具。"
        "PowerShell 注意：运行带引号的程序路径要写成 & \"C:/路径/程序.exe\" 参数；设置环境变量用 $env:NAME=\"值\"；"
        "curl 请写 curl.exe。",
        {"type": "object", "properties": {
            "command": {"type": "string", "description": "要执行的命令"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 120"},
            "background": {"type": "boolean", "description": "后台运行，立即返回"},
            "cwd": {"type": "string", "description": "可选，执行目录"}},
         "required": ["command"]},
        run_command, "exec"),
    Tool(
        "bg_status",
        "查看后台进程：不给 pid 列出全部；给 pid 返回最后若干行日志；stop=true 结束它。",
        {"type": "object", "properties": {
            "pid": {"type": "integer"}, "tail": {"type": "integer"}, "stop": {"type": "boolean"}}},
        bg_status, "exec"),
]
