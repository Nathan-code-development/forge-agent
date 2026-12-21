"""远程服务器：remote_run（ssh 执行命令）、remote_copy（scp 传文件）。

过去的对话里，大量时间花在"Claude 写命令 → 你 ssh 上去执行 → 把输出贴回来"。
有了这两个工具，Agent 自己连服务器查日志、看 systemctl、比对文件。

要求：本机有 ssh/scp（Windows 10+ 自带 OpenSSH），并且配置了**密钥登录**——
Forge 不会替你输入服务器密码。sudo 命令和写操作每次都会先问你。"""
from __future__ import annotations

import re
import shutil
import subprocess
import time

from . import Tool, ToolContext, truncate
from ..safety import danger_reason, is_read_only


def _target(ctx: ToolContext, host: str) -> tuple[str, list]:
    hosts = ctx.config.get("ssh", {}).get("hosts", {})
    h = hosts.get(host, {"target": host})
    opts = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ServerAliveInterval=30"]
    if h.get("port"):
        opts += ["-p", str(h["port"])]
    if h.get("identity"):
        opts += ["-i", str(h["identity"])]
    return h["target"], opts


def _diagnose(err: str, target: str) -> str:
    if "Permission denied" in err or "publickey" in err:
        return (f"\n→ 密钥登录失败。请先在本机做一次密钥配置（只需一次）：\n"
                f"   ssh-keygen -t ed25519      （一路回车）\n"
                f"   然后把 ~/.ssh/id_ed25519.pub 的内容追加到服务器 {target} 的 ~/.ssh/authorized_keys\n"
                f"   已经追加过还要密码：多半是 Windows 管道带进了 BOM 和 \\r，在服务器上运行\n"
                f"   sed -i 's/^\\xEF\\xBB\\xBF//;s/\\r//g' ~/.ssh/authorized_keys\n"
                f"   （Linux/Mac 可直接 ssh-copy-id {target}；Windows 见技能 server-deploy）")
    if "Could not resolve hostname" in err:
        return "\n→ 域名解析失败：检查网络/代理（开了全局代理时 DNS 可能被劫持），或改用 IP。"
    if "timed out" in err.lower():
        return "\n→ 连接超时：检查服务器安全组是否放行 22 端口、本机网络是否能到达。"
    return ""


def remote_run(ctx: ToolContext, host: str, command: str, timeout: int = 120) -> str:
    if not shutil.which("ssh"):
        return "本机没有 ssh 命令。Windows：设置 → 应用 → 可选功能 → 添加 OpenSSH 客户端。"
    target, opts = _target(ctx, host)
    why = danger_reason(command)
    uses_sudo = bool(re.search(r"(^|[;&|]\s*)sudo\b", command))
    if why or uses_sudo:
        if not ctx.interactive:
            raise PermissionError(f"{'危险操作：' + why if why else 'sudo 命令'}，无人值守时不在服务器上执行。")
        ok = ctx.ui.confirm(f"在服务器 {target} 上执行{'危险操作：' + why if why else ' sudo 命令'}", command) == "yes"
        if not ok:
            raise PermissionError("用户拒绝")
        if uses_sudo and "sudo -n" not in command:
            command = re.sub(r"\bsudo\b(?!\s+-n)", "sudo -n", command)   # 不交互等密码，没权限就直接报错
    elif not is_read_only(command):
        ok, why2 = ctx.perms.check_action(f"在服务器 {target} 上执行命令", command, key=f"ssh:{target}")
        if not ok:
            raise PermissionError(why2)
    t0 = time.time()
    try:
        r = subprocess.run(["ssh", *opts, target, command], capture_output=True, timeout=int(timeout),
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"⏱ 远程命令超时（{timeout}s）。长时间任务请在服务器上用 nohup/tmux 后台运行，再用 remote_run 查看日志。"
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    res = out + (("\n[stderr]\n" + err) if err.strip() else "")
    if r.returncode == 255:
        res += _diagnose(err, target)
    if "sudo: a password is required" in err or "sudo: a terminal is required" in err:
        res += "\n→ 这台服务器的 sudo 需要密码。Forge 不会替你输入密码：请你自己登录执行，或请管理员配置免密 sudo（仅限需要的命令）。"
    return truncate(f"{res.rstrip() or '(无输出)'}\n[{target} exit={r.returncode} 用时 {time.time() - t0:.1f}s]", ctx)


def remote_copy(ctx: ToolContext, host: str, remote_path: str, local_path: str, direction: str = "download",
                recursive: bool = False) -> str:
    if not shutil.which("scp"):
        return "本机没有 scp 命令。"
    target, opts = _target(ctx, host)
    opts = [o if o != "-p" else "-P" for o in opts]      # scp 的端口参数是大写 -P
    local = ctx.resolve(local_path)
    if direction == "upload":
        ok, why = ctx.perms.check_action(f"上传文件到服务器 {target}", f"{local} → {remote_path}", key=f"scp-up:{target}")
        if not ok:
            raise PermissionError(why)
        src, dst = str(local), f"{target}:{remote_path}"
    else:
        ok, why = ctx.perms.check_write(local)
        if not ok:
            raise PermissionError(why)
        local.parent.mkdir(parents=True, exist_ok=True)
        src, dst = f"{target}:{remote_path}", str(local)
    cmd = ["scp", "-B", *opts] + (["-r"] if recursive else []) + [src, dst]
    r = subprocess.run(cmd, capture_output=True, timeout=1800, stdin=subprocess.DEVNULL)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0 and "subsystem request failed" in err:
        # 新版 scp 走 SFTP；服务器没开 SFTP 时改用老协议（-O）再试一次
        r = subprocess.run(["scp", "-O", *cmd[1:]], capture_output=True, timeout=1800, stdin=subprocess.DEVNULL)
        err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0:
        return f"传输失败（exit={r.returncode}）：{err.strip()}{_diagnose(err, target)}"
    return f"完成：{src} → {dst}"


TOOLS = [
    Tool("remote_run",
         "在远程服务器上通过 ssh 执行命令（需本机已配置密钥登录）。host 可以是 forge.toml [ssh.hosts] 里的别名，"
         "也可以直接写 user@host。只读命令（ls/cat/journalctl/systemctl status 等）在 edit 模式下自动执行；"
         "其他命令先确认；sudo 一律先确认，且不会等待密码输入。用来查日志、看服务状态、核对部署、比对文件校验和。",
         {"type": "object", "properties": {
             "host": {"type": "string"}, "command": {"type": "string"}, "timeout": {"type": "integer"}},
          "required": ["host", "command"]}, remote_run, "exec"),
    Tool("remote_copy",
         "用 scp 在本机和服务器之间传文件：direction=download（服务器→本机，默认）或 upload（本机→服务器，需确认）。",
         {"type": "object", "properties": {
             "host": {"type": "string"}, "remote_path": {"type": "string"}, "local_path": {"type": "string"},
             "direction": {"type": "string", "enum": ["download", "upload"]}, "recursive": {"type": "boolean"}},
          "required": ["host", "remote_path", "local_path"]}, remote_copy, "exec"),
]
