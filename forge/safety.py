"""权限与安全：危险命令拦截、工作区边界、密钥脱敏。

权限模式（permission_mode）：
  ask   —— 写文件、执行命令都先问
  edit  —— 改文件自动，执行命令时只读命令自动，其余先问（默认）
  auto  —— 全部自动，只有"危险操作"仍然要确认
无论哪种模式，危险操作都必须人工确认；无人值守时直接拒绝。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

DANGEROUS = [
    (r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\b.*\s(/|~|\*|\$HOME)(\s|$)", "递归强删根目录/家目录/通配"),
    (r"\bmkfs\b|\bdd\s+if=|>\s*/dev/sd", "格式化或写裸盘"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "fork 炸弹"),
    (r"\bgit\s+push\b.*(--force|-f\b)", "强制推送"),
    (r"\bgit\s+reset\s+--hard\b|\bgit\s+clean\s+-[a-z]*f", "丢弃未提交的改动"),
    (r"\bdocker\s+(system|volume)\s+prune\b|\bdocker\s+compose\s+down\b.*-v\b", "删除 Docker 数据卷"),
    (r"\b(drop|truncate)\s+(database|table|schema)\b", "删库/删表"),
    (r"\bdelete\s+from\s+\w+\s*;?\s*$", "无条件 DELETE"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "关机/重启"),
    (r"\b(curl|wget|iwr|Invoke-WebRequest)\b[^|]*\|\s*(sh|bash|iex|python)", "下载后直接执行"),
    (r"\bchmod\s+-R\s+777\s+/", "全盘放开权限"),
    (r"Remove-Item\b.*-Recurse.*\s([A-Za-z]:\\?|~|\\)(\s|$)", "递归删除盘符/家目录"),
    (r"\bformat\s+[A-Za-z]:", "格式化磁盘"),
    (r"\bsystemctl\s+(stop|disable)\s+(sshd|nginx|mysqld?|firewalld)\b", "停掉关键服务"),
    (r"\biptables\s+-F\b|\bufw\s+disable\b", "清空防火墙"),
    (r"Get-Process\b[^|;]*\|\s*(Stop-Process|kill)\b|\b(Stop-Process|kill)\s+(-Name|-ProcessName)\b|"
     r"\btaskkill\b[^;]*/IM\b|\b(pkill|killall)\b",
     "按进程名批量结束进程（会连 Forge 自己和你正在用的其他程序一起关掉）"),
]

READ_ONLY_PREFIXES = [
    "ls", "dir", "pwd", "cat", "type", "head", "tail", "wc", "echo", "which", "where",
    "grep", "egrep", "rg", "find", "tree", "stat", "file", "du", "df", "date", "whoami", "uname",
    "hostname", "uptime", "id", "free", "ps ", "ps", "top -bn1", "lsof", "pgrep", "nproc", "lscpu", "lsblk",
    "ss -", "netstat", "ip addr", "ip a", "ifconfig", "ping -c", "dig", "nslookup", "getent",
    "systemctl status", "systemctl is-active", "systemctl is-enabled", "systemctl list-units", "systemctl show",
    "systemctl cat", "journalctl", "nginx -t", "nginx -T", "crontab -l",
    "awk", "sort", "uniq", "cut", "tr", "nl", "column", "jq", "sha256sum", "md5sum", "sha1sum", "basename", "dirname",
    "readlink", "realpath", "test", "[", "true", "sed -n", "unzip -l", "tar -tf", "tar -tzf",
    "git status", "git log", "git diff", "git show", "git branch", "git remote -v", "git rev-parse",
    "python --version", "python3 --version", "node --version", "npm --version", "java -version",
    "mvn -v", "docker ps", "docker compose ps", "docker logs", "docker compose logs", "docker images", "docker inspect",
    "docker stats --no-stream", "Get-ChildItem", "Get-Content", "Get-Location", "Test-Path", "Select-String",
    "Get-Process", "Get-Service", "Get-ScheduledTask", "Get-NetTCPConnection", "curl",
    "pip list", "pip show", "pip freeze", "conda list", "conda env list", "nvidia-smi", "sudo -n -l",
]
# 这些命令有"写"的用法，单独把关
_RO_GUARDS = {
    "sort": re.compile(r"\s-o\b|--output"),
    "awk": re.compile(r"system\s*\(|getline|print\s*>|-i\s*inplace"),
    "curl": re.compile(r"\s(-d|--data\S*|-X|--request|-T|--upload-file|-F|--form|-O|--remote-name)\b|\s-o\s+(?!/dev/null)\S"),
    "find": re.compile(r"-delete|-exec|-ok\b|-fprint"),
    "journalctl": re.compile(r"--vacuum|--rotate|--flush"),
}

SECRET_PATTERNS = [
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,})"), "sk-***"),
    (re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{16,})"), "sk-ant-***"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})"), "gh_***"),
    (re.compile(r"\b(AKIA[0-9A-Z]{16})\b"), "AKIA***"),
    (re.compile(r"(?i)(?<![a-z])(api[_-]?key|token|secret|password|passwd|pwd|access[_-]?key)(\s*[=:]\s*)([\"']?)([^\s\"'&]{4,})"),
     None),
    (re.compile(r"(?i)(--[\w-]*(?:password|passwd|token|secret)[\w-]*[ =])([^\s\"']{4,})"), None),
    (re.compile(r"(?i)([?&](?:u|uid|token|key|sig|signature|auth|password)=)([^&\s\"']{8,})"), None),
    (re.compile(r"\b[a-f0-9]{32,}\b"), "<hex-redacted>"),
    # 没有前缀的裸 token：≥32 位、同时含大写小写和数字的 base64url 串
    (re.compile(r"(?<![\w/.-])(?=[\w-]*[A-Z])(?=[\w-]*[a-z])(?=[\w-]*\d)[A-Za-z0-9_-]{32,}(?![\w/.-])"),
     "<token-redacted>"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "<private-key>"),
]


def redact(text: str) -> str:
    """把常见密钥/口令/订阅链接参数替换掉，用于写日志、写记忆。"""
    if not text:
        return text
    for pat, rep in SECRET_PATTERNS:
        if rep is not None:
            text = pat.sub(rep, text)
        elif pat.groups == 4:
            text = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}***", text)
        else:
            text = pat.sub(lambda m: f"{m.group(1)}***", text)
    return text


# 递归删除时这些目标视为危险：根、家目录、盘符、顶层系统目录、以及它们下面的通配
_BIG_TARGETS = [
    r"/\*?", r"/\.\*?",                                  # /  /*  /.*
    r"~/?\*?", r"~/\.\*",                                # ~  ~/  ~/*  ~/.*
    r"\$HOME/?\*?", r"\$\{HOME\}/?\*?", r"\$env:USERPROFILE\\?\*?", r"%USERPROFILE%\\?\*?",
    r"\*", r"\.\*", r"\./\*", r"\.\.?/?",                 # *  .*  ./*  .  ..
    r"/(bin|boot|dev|etc|home|lib|lib64|opt|proc|root|sbin|srv|sys|usr|var|www|mnt|data)(/\*?)?",
    r"/home/[^/]+/?\*?", r"/www/wwwroot/?\*?", r"/var/(lib|log|www)/?\*?",
    r"[A-Za-z]:\\?\*?", r"[A-Za-z]:/?\*?", r"\\", r"\\\*",  # C:  C:\  C:\*  \
]
_BIG_TARGET = re.compile("^(" + "|".join(_BIG_TARGETS) + ")$")


def _rm_danger(cmd: str) -> str | None:
    """逐段解析 rm / Remove-Item：递归 + 目标是"大目标"时判为危险。"""
    import shlex
    for seg in re.split(r"&&|\|\||;|\n|\|", cmd):
        try:
            toks = shlex.split(seg, posix=True)
        except ValueError:
            toks = seg.split()
        toks = [t for t in toks if t not in ("sudo", "-n", "command", "env")]
        if not toks:
            continue
        name = toks[0].lower()
        if name in ("rm", "/bin/rm", "/usr/bin/rm"):
            flags = "".join(t[1:] for t in toks[1:] if t.startswith("-") and not t.startswith("--"))
            longf = {t for t in toks[1:] if t.startswith("--")}
            rec = "r" in flags.lower() or "--recursive" in longf
            if "--no-preserve-root" in longf:
                return "rm --no-preserve-root"
            targets = [t for t in toks[1:] if not t.startswith("-")]
            if rec and any(_BIG_TARGET.match(t.rstrip()) for t in targets):
                return "递归删除根目录/家目录/系统目录/通配"
        elif name in ("remove-item", "ri", "rd", "rmdir", "del", "erase"):
            low = [t.lower() for t in toks[1:]]
            rec = any(t in ("-recurse", "-r", "/s") for t in low)
            targets = [t for t in toks[1:] if not t.startswith(("-", "/s", "/q", "/S", "/Q"))]
            if rec and any(_BIG_TARGET.match(t.strip("'\"")) for t in targets):
                return "递归删除盘符/家目录/系统目录"
    return None


def danger_reason(cmd: str) -> str | None:
    why = _rm_danger(cmd)
    if why:
        return why
    for pat, why in DANGEROUS:
        if re.search(pat, cmd, re.I | re.S):
            return why
    return None


def is_read_only(cmd: str) -> bool:
    c = cmd.strip()
    if (not c or ">" in c or "`" in c or "$(" in c or "\n" in c
            or re.search(r"\s-(delete|exec|execdir|ok)\b|\bsed\s+-i|\bxargs\b", c)):
        return False   # 有重定向、命令替换或多行脚本的，不算纯只读
    return all(_ro_single(p) for p in re.split(r"&&|\|\||;|\|", c) if p.strip())


def _ro_single(c: str) -> bool:
    c = c.strip()
    if c == "sudo -n -l":
        return True
    while c.startswith(("sudo -n ", "command ")):
        c = c.split(" ", 2)[-1] if c.startswith("sudo -n ") else c.split(" ", 1)[1]
    hit = next((p for p in READ_ONLY_PREFIXES
                if c == p or c.startswith(p + " ") or (p.endswith((" ", "-")) and c.startswith(p))), None)
    if hit is None:
        return False
    guard = _RO_GUARDS.get(hit.split()[0])
    return not (guard and guard.search(" " + c))


class Permissions:
    def __init__(self, mode: str, workspace: Path, ui, interactive: bool = True,
                 allow_outside_workspace: bool = False):
        self.mode = mode
        self.workspace = workspace.resolve()
        self.ui = ui
        self.interactive = interactive
        self.allow_outside = allow_outside_workspace
        self.always_allow: set[str] = set()   # 本会话内"以后都允许"的类别

    def inside_workspace(self, p: Path) -> bool:
        try:
            p.resolve().relative_to(self.workspace)
            return True
        except ValueError:
            return False

    def _ask(self, title: str, detail: str, key: str | None = None) -> bool:
        if key and key in self.always_allow:
            return True
        if not self.interactive:
            return False
        ans = self.ui.confirm(title, detail)
        if ans == "always" and key:
            self.always_allow.add(key)
            return True
        return ans in ("yes", "always")

    def check_write(self, path: Path) -> tuple[bool, str]:
        if not self.inside_workspace(path) and not self.allow_outside:
            ok = self._ask("写入工作区以外的文件", str(path))
            return ok, "" if ok else "用户拒绝在工作区以外写文件"
        if self.mode == "ask":
            ok = self._ask("写文件", str(path), key="write")
            return ok, "" if ok else "用户拒绝写入"
        return True, ""

    def check_exec(self, cmd: str) -> tuple[bool, str]:
        why = danger_reason(cmd)
        if why:
            if not self.interactive:
                return False, f"危险操作（{why}），无人值守时禁止执行。请在最终回复里说明需要用户手动处理。"
            ok = self.ui.confirm(f"⚠ 危险操作：{why}", cmd) in ("yes",)
            return ok, "" if ok else f"用户拒绝了危险操作（{why}）"
        if self.mode == "auto":
            return True, ""
        if self.mode == "edit" and is_read_only(cmd):
            return True, ""
        ok = self._ask("执行命令", cmd, key="exec")
        return ok, "" if ok else "用户拒绝执行该命令"

    def check_net(self, url: str) -> tuple[bool, str]:
        return True, ""

    def check_action(self, title: str, detail: str, key: str | None = None,
                     auto_ok: bool = True) -> tuple[bool, str]:
        """通用确认：auto 模式下且 auto_ok 时直接放行，否则询问。"""
        if self.mode == "auto" and auto_ok:
            return True, ""
        ok = self._ask(title, detail, key=key)
        return ok, "" if ok else f"用户拒绝：{title}"

    def check_target(self, url: str, purpose: str, allowed_hosts: list) -> tuple[bool, str]:
        """压测、越权检查这类"对网站施加动作"的工具，只能对用户授权过的站点做。
        授权方式：forge.toml 的 [testing] allowed_hosts，或本会话内用户亲自确认。"""
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower()
        if not host:
            return False, f"无法解析目标地址：{url}"
        if host in [h.lower() for h in allowed_hosts] or f"target:{host}" in self.always_allow:
            return True, ""
        if not self.interactive:
            return False, (f"{host} 不在 [testing] allowed_hosts 里，无人值守时不能对它做{purpose}。"
                           "如果这是你有权测试的站点，请把它加进 forge.toml。")
        ans = self.ui.confirm(f"对 {host} 进行{purpose}",
                              "只能对你自己的、或负责人明确授权你测试的站点进行。确认有权限吗？")
        if ans in ("yes", "always"):
            self.always_allow.add(f"target:{host}")
            return True, ""
        return False, f"用户未授权对 {host} 进行{purpose}"
