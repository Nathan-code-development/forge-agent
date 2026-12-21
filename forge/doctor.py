"""forge doctor：逐项检查 Forge 各功能的前置条件，每项不通过都给出修复方法。

  forge doctor            全部检查（不会改动任何东西）
  forge doctor --ssh      额外真的连一次 forge.toml 里配置的每台服务器
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

OK, BAD, WARN = "✓", "✗", "–"


def _run(cmd, timeout=20) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def _mod(name: str) -> bool:
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def doctor(cfg: dict, home: Path, test_ssh: bool = False) -> int:
    win = platform.system() == "Windows"
    rows: list[tuple[str, str, str, str]] = []   # (分组, 状态, 项目, 说明/修复)

    def add(group, ok, item, fix=""):
        rows.append((group, ok, item, fix))

    # ---- 基础
    add("基础", OK if sys.version_info >= (3, 10) else BAD, f"Python {sys.version.split()[0]}",
        "" if sys.version_info >= (3, 10) else "需要 3.10 以上")
    dm = cfg.get("default_model")
    m = cfg.get("models", {}).get(dm, {})
    key = os.environ.get(m.get("api_key_env", ""), "") if m.get("api_key_env") else m.get("api_key", "")
    from .config import ENV_SOURCES
    src = ENV_SOURCES.get(m.get("api_key_env", ""), "系统环境变量" if key and m.get("api_key_env") else "forge.toml")
    if key and src != str(home / ".env") and src != "系统环境变量":
        hint = f"来自 {src}——只在从这里能读到它的时候有效，建议挪到 {home / '.env'}"
        add("基础", WARN, f"默认模型 {dm} 的 key", hint)
    else:
        add("基础", OK if key or m.get("type") == "ollama" else BAD, f"默认模型 {dm} 的 key",
            f"来自 {src}" if key else f"在 {home / '.env'} 里写一行 {m.get('api_key_env')}=你的key，然后 forge models --test")
    for tool, why in (("git", "regression_check、版本管理"), ("node", "前端构建"), ("npm", "前端构建")):
        add("基础", OK if shutil.which(tool) else WARN, tool, "" if shutil.which(tool) else f"没装（{why}需要）")

    # ---- remote_run
    ssh = shutil.which("ssh")
    add("remote_run", OK if ssh else BAD, "ssh 命令",
        "" if ssh else "Windows：设置 → 系统 → 可选功能 → 添加功能 → OpenSSH 客户端")
    keyfiles = [p for p in (Path.home() / ".ssh").glob("id_*") if not p.name.endswith(".pub")] if (Path.home() / ".ssh").exists() else []
    add("remote_run", OK if keyfiles else BAD, "SSH 私钥",
        f"找到 {', '.join(p.name for p in keyfiles)}" if keyfiles else "运行 ssh-keygen -t ed25519（一路回车）")
    hosts = cfg.get("ssh", {}).get("hosts", {})
    add("remote_run", OK if hosts else BAD, "forge.toml 的 [ssh.hosts]",
        f"已配置：{', '.join(hosts)}" if hosts else '加一行，如 azure = { target = "perf-tester@你的域名" }')
    if test_ssh and ssh:
        for name, h in hosts.items():
            cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new"]
            if h.get("port"):
                cmd += ["-p", str(h["port"])]
            if h.get("identity"):
                cmd += ["-i", str(h["identity"])]
            code, out = _run(cmd + [h["target"], "echo forge-ok && whoami && hostname"], timeout=30)
            if code == 0 and "forge-ok" in out:
                add("remote_run", OK, f"连接 {name}", out.replace("forge-ok", "").strip().replace("\n", " @ "))
            elif "Permission denied" in out:
                add("remote_run", BAD, f"连接 {name}", "服务器还不认你的公钥：把 id_ed25519.pub 追加到服务器的 ~/.ssh/authorized_keys；"
                    "追加过仍不行，多半是 Windows 管道带进了 BOM 和 \\r，见 README「服务器准备」")
            else:
                add("remote_run", BAD, f"连接 {name}", out.splitlines()[-1][:150] if out else f"exit {code}")

    # ---- schedule_task
    if win:
        code, out = _run(["powershell", "-NoProfile", "-Command", "Get-Command Register-ScheduledTask | Out-Null; 'ok'"])
        add("schedule_task", OK if "ok" in out else BAD, "Windows 任务计划程序（Register-ScheduledTask）",
            "" if "ok" in out else "PowerShell 里没有 ScheduledTasks 模块")
    else:
        add("schedule_task", OK if shutil.which("at") else WARN, "at 命令", "" if shutil.which("at") else "sudo apt install at")
    add("schedule_task", OK, "无人值守时用的 Python", sys.executable)

    # ---- export-chat
    has_pw = _mod("playwright")
    add("export-chat", OK if has_pw else BAD, "playwright 库", "" if has_pw else "pip install playwright")
    if win:
        edge = any(Path(p).exists() for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                                              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
        add("export-chat", OK if edge else WARN, "Edge 浏览器（默认用它，免下载 Chromium）",
            "" if edge else "没找到 Edge：运行 python -m playwright install chromium，导出时加 --browser chromium")
    prof = home / "browser-profile"
    add("export-chat", OK if prof.exists() else WARN, "claude.ai 登录状态",
        "已有浏览器配置（之前登录过）" if prof.exists() else "第一次导出时会弹出浏览器让你登录")

    # ---- 文档与测试
    for mod, item, fix in (("pptx", "python-pptx（做 PPT）", "pip install python-pptx"),
                           ("docx", "python-docx（做 Word）", "pip install python-docx"),
                           ("openpyxl", "openpyxl（做 Excel）", "pip install openpyxl")):
        add("文档", OK if _mod(mod) else WARN, item, "" if _mod(mod) else fix)
    add("文档", OK if shutil.which("pdflatex") else WARN, "pdflatex（编译简历）",
        "" if shutil.which("pdflatex") else "装 MiKTeX：https://miktex.org/download ，装完重开终端")
    add("文档", OK if (shutil.which("soffice") or shutil.which("soffice.exe")) else WARN, "LibreOffice（PPT 渲染成图片检查）",
        "" if shutil.which("soffice") else "可选：装 LibreOffice 并把 program 目录加进 PATH")
    vis = cfg.get("roles", {}).get("vision") or (m.get("vision") and dm)
    add("文档", OK if vis else WARN, "看图模型（describe_image）", f"用 {vis}" if vis else "可选：[roles] vision = \"支持图片的模型\"")
    allowed = cfg.get("testing", {}).get("allowed_hosts", [])
    add("网站测试", OK if allowed else WARN, "[testing] allowed_hosts",
        f"{allowed}" if allowed else "没配也能用，但每次压测/越权检查都会先问你；无人值守时会被拒绝")

    group = None
    bad = 0
    for g, st, item, fix in rows:
        if g != group:
            print(f"\n【{g}】")
            group = g
        bad += st == BAD
        print(f"  {st} {item}" + (f"  —— {fix}" if fix else ""))
    print(f"\n{'全部就绪' if not bad else f'{bad} 项需要处理（✗）'}；– 表示可选项或用到时再装。")
    if not test_ssh and hosts:
        print("提示：forge doctor --ssh 会真的连一次服务器。")
    return bad
