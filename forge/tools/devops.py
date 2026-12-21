"""工程类工具：checksum（校验和/比对）、package（打包交付）、regression_check（回归对比）、
code_stats（代码行数）、schedule_task（定时任务）。

来源：
- 本地模型文件和服务器上的是否一致、有没有损坏（90870604 字节那次）
- "把最终交付成果打包成完整项目 zip"（要排除 .venv、node_modules、models、.env）
- "8 failures + 8 errors 与 PM 基线逐条一致、无回归"
- "AI Assistant 项目总代码量到多少行"
- "监督我 8 点 30 之前做完" """
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from pathlib import Path

from . import Tool, ToolContext, truncate
from ..safety import SECRET_PATTERNS

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".idea", ".vscode", "dist", "build",
             "target", ".forge", ".pytest_cache", ".mypy_cache", "chroma_data", ".next", ".nuxt", "coverage"}


def _hash(p: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- checksum
def checksum(ctx: ToolContext, paths: list, algo: str = "sha256", compare_with: str = "") -> str:
    files = []
    for s in paths:
        p = ctx.resolve(s)
        if p.is_dir():
            base = p
            for cur, dirs, fs in os.walk(p):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                files += [(Path(cur) / f, base) for f in sorted(fs)]
        elif p.exists():
            files.append((p, p.parent))
        else:
            return f"不存在：{p}"
    rows, by_hash = [], defaultdict(list)
    for f, base in files[:2000]:
        sz = f.stat().st_size
        h = _hash(f, algo)
        rel = f.relative_to(base).as_posix()
        rows.append((rel, sz, h))
        by_hash[h].append(rel)
    lines = [f"{h}  {sz:>14,}  {rel}" + ("  ⚠ 0 字节" if sz == 0 else "") for rel, sz, h in rows]
    dups = [v for v in by_hash.values() if len(v) > 1]
    if dups:
        lines.append("\n内容完全相同的文件：" + "；".join(" = ".join(v) for v in dups))
    if compare_with.strip():
        # 支持 sha256sum/md5sum 的输出格式："<hash>  <path>"，也支持 "<path> <hash>"
        remote = {}
        for l in compare_with.splitlines():
            m = re.match(r"^\s*([0-9a-fA-F]{32,128})\s+\*?(.+?)\s*$", l) or re.match(r"^\s*(.+?)\s+([0-9a-fA-F]{32,128})\s*$", l)
            if not m:
                continue
            hh, pp = (m.group(1), m.group(2)) if re.fullmatch(r"[0-9a-fA-F]+", m.group(1)) else (m.group(2), m.group(1))
            remote[Path(pp).as_posix()] = hh.lower()
        lines.append(f"\n与对照清单比较（{len(remote)} 项）：")
        def find(rel):
            for k, v in remote.items():
                if k == rel or k.endswith("/" + rel) or rel.endswith("/" + k):
                    return k, v
            base = Path(rel).name
            c = [(k, v) for k, v in remote.items() if Path(k).name == base]
            return c[0] if len(c) == 1 else (None, None)
        matched = set()
        for rel, sz, h in rows:
            k, v = find(rel)
            if k is None:
                lines.append(f"  ？ {rel}：对照清单里没有")
            else:
                matched.add(k)
                lines.append(f"  {'✓' if v == h else '✗ 不一致'} {rel}")
        for k in remote:
            if k not in matched:
                lines.append(f"  ？ {k}：只在对照清单里有，本地没有")
    return truncate("\n".join(lines), ctx)


# ---------------------------------------------------------------- package
DATA_DIRS = {"models", "chroma_data", "uploads", "cache", "data", "datasets", "storage"}
DEFAULT_EXCLUDES = [".git/", "node_modules/", "__pycache__/", ".venv/", "venv/", ".idea/", ".vscode/", ".forge/",
                    "*.pyc", ".DS_Store", "Thumbs.db", ".env", ".env.*", "!.env.example", "*.log",
                    "models/", "chroma_data/", "uploads/", "cache/", "*.pem", "*.key", "id_rsa*", "id_ed25519*"]


def _excluded(rel: str, is_dir: bool, pats: list) -> bool:
    name = rel.rsplit("/", 1)[-1]
    hit = False
    for pat in pats:
        neg = pat.startswith("!")
        q = pat[1:] if neg else pat
        if q.endswith("/"):
            m = is_dir and (fnmatch.fnmatch(name, q[:-1]) or fnmatch.fnmatch(rel, q[:-1]))
        else:
            m = fnmatch.fnmatch(name, q) or fnmatch.fnmatch(rel, q)
        if m:
            hit = not neg
    return hit


PLACEHOLDER = re.compile(r"(?i)^[\"']?(\$\{|<|your|xxx|changeme|example|os\.environ|process\.env|none|null|true|false|\*+)")


def _looks_secret(line: str) -> bool:
    for pat, _ in SECRET_PATTERNS[:5]:
        m = pat.search(line)
        if not m:
            continue
        if pat.groups == 4 and PLACEHOLDER.match(m.group(4)):
            continue
        return True
    return False


def package(ctx: ToolContext, source: str, output: str = "", exclude: list | None = None,
            include_default_excludes: bool = True, root_name: str = "") -> str:
    src = ctx.resolve(source)
    if not src.is_dir():
        return f"不是目录：{src}"
    out = ctx.resolve(output or f"{src.name}.zip")
    ok, why = ctx.perms.check_write(out)
    if not ok:
        raise PermissionError(why)
    pats = (DEFAULT_EXCLUDES if include_default_excludes else []) + list(exclude or [])
    root = root_name or src.name
    files, skipped, secrets = [], defaultdict(int), []
    for cur, dirs, fs in os.walk(src):
        rcur = Path(cur).relative_to(src).as_posix()
        rcur = "" if rcur == "." else rcur + "/"
        keep = []
        for d in dirs:
            if _excluded(rcur + d, True, pats) or os.path.islink(Path(cur) / d):
                skipped[rcur + d + "/"] += 1
            else:
                keep.append(d)
        dirs[:] = keep
        for f in fs:
            fp = Path(cur) / f
            if fp.resolve() == out.resolve() or os.path.islink(fp):
                continue
            if _excluded(rcur + f, False, pats):
                skipped[rcur + f] += 1
                continue
            files.append((fp, rcur + f))
            if fp.stat().st_size < 1_000_000 and fp.suffix.lower() not in (".png", ".jpg", ".pdf", ".zip", ".pptx", ".docx"):
                try:
                    for n, line in enumerate(fp.read_text(encoding="utf-8").splitlines(), 1):
                        if "example" not in f.lower() and _looks_secret(line):
                            secrets.append(f"{rcur + f}:{n}")
                except (UnicodeDecodeError, OSError):
                    pass
    out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for fp, rel in files:
            z.write(fp, f"{root}/{rel}")
            total += fp.stat().st_size
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
    tops = sorted({rel.split("/")[0] + ("/" if "/" in rel else "") for _, rel in files})
    lines = [f"已打包：{out}（{len(files)} 个文件，原始 {total / 1e6:.1f} MB，压缩后 {out.stat().st_size / 1e6:.1f} MB）",
             f"校验：{'通过' if bad is None else '损坏的条目 ' + bad}",
             f"顶层：{', '.join(tops[:40])}"]
    if skipped:
        top_skips = sorted(skipped, key=lambda k: k.count("/"))[:15]
        lines.append(f"已排除：{', '.join(top_skips)}" + (" …" if len(skipped) > 15 else ""))
    data_dirs = []
    for k in skipped:
        name = k.rstrip("/").split("/")[-1]
        if k.endswith("/") and name in DATA_DIRS:
            n = size = 0
            for c, _, fs2 in os.walk(src / k.rstrip("/")):
                for f2 in fs2:
                    n += 1
                    try:
                        size += (Path(c) / f2).stat().st_size
                    except OSError:
                        pass
            if n:
                data_dirs.append(f"{k}（{n} 个文件，{size / 1e6:.1f} MB）")
    if data_dirs:
        # 第八轮：默认规则把原始包自带的 chroma_data/、cache/ 静默丢了，复核才发现
        lines.append("⚠ 默认规则排除了这些**数据目录**（不是依赖或垃圾文件）：" + "、".join(data_dirs[:8])
                     + "。如果原始项目包里本来就有、交付要保持完整，用 exclude=['!目录名/'] 带回；有意不带的，要在答复的「运行风险」里写明。")
    if secrets:
        lines.append(f"⚠ 以下位置疑似含密钥，已打进包里，请确认后再发给别人：{secrets[:15]}")
    return "\n".join(lines)


# ---------------------------------------------------------------- regression_check
def parse_failures(output: str) -> tuple[set, str]:
    fails = set()
    for m in re.finditer(r"^(FAIL|ERROR): (\S+) \(([\w.]+)\)", output, re.M):
        name, where = m.group(2), m.group(3)
        fails.add(where if where.endswith("." + name) else f"{where}.{name}")
    for m in re.finditer(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$", output, re.M):
        if not m.group(1).startswith("("):          # unittest 的汇总行 "FAILED (failures=1)" 不是用例名
            fails.add(m.group(1))
    summary = ""
    for pat in (r"Ran \d+ tests? in [\d.]+s\s*\n\s*\n?(OK.*|FAILED.*)", r"=+ (.*(?:passed|failed).*?) =+"):
        m = re.search(pat, output)
        if m:
            summary = m.group(0).replace("\n", " ").strip()
            break
    return fails, summary


def regression_check(ctx: ToolContext, test_command: str, base_ref: str = "HEAD", base_dir: str = "",
                     timeout: int = 1200) -> str:
    ok, why = ctx.perms.check_exec(test_command)
    if not ok:
        raise PermissionError(why)
    from .shell import _build, _shell_kind
    kind = _shell_kind(ctx)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")

    def run(where: Path) -> str:
        r = subprocess.run(_build(test_command, kind), cwd=where, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env)
        return r.stdout.decode("utf-8", "replace") + "\n" + r.stderr.decode("utf-8", "replace")

    tmp = None
    if base_dir:
        base = ctx.resolve(base_dir)
    else:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ctx.cwd, capture_output=True, text=True)
        if top.returncode != 0:
            return "当前目录不是 git 仓库：请用 base_dir 指定一份改动前的原始代码目录作为基线。"
        top_dir = Path(top.stdout.strip())
        sub = ctx.cwd.resolve().relative_to(top_dir.resolve())
        tmp = Path(tempfile.mkdtemp(prefix="forge-base-"))
        wt = subprocess.run(["git", "worktree", "add", "--detach", str(tmp / "wt"), base_ref], cwd=top_dir,
                            capture_output=True, text=True)
        if wt.returncode != 0:
            return f"创建基线工作树失败：{wt.stderr.strip()}"
        base = tmp / "wt" / sub
    try:
        ctx.ui.info(f"在基线（{base_dir or base_ref}）上跑测试…")
        before_out = run(base)
        ctx.ui.info("在当前代码上跑测试…")
        after_out = run(ctx.cwd)
    finally:
        if tmp:
            subprocess.run(["git", "worktree", "remove", "--force", str(tmp / "wt")], cwd=ctx.cwd, capture_output=True)
            shutil.rmtree(tmp, ignore_errors=True)
    b, bs = parse_failures(before_out)
    a, as_ = parse_failures(after_out)
    new, fixed, still = sorted(a - b), sorted(b - a), sorted(a & b)
    verdict = "✓ 无回归" if not new else f"✗ 有 {len(new)} 个新增失败（改动引入的）"
    lines = [verdict, f"基线：{bs or '（未识别到汇总行）'}；失败 {len(b)} 个",
             f"当前：{as_ or '（未识别到汇总行）'}；失败 {len(a)} 个"]
    if new:
        lines.append("新增失败：\n" + "\n".join(f"  - {x}" for x in new))
    if fixed:
        lines.append("被修好的：\n" + "\n".join(f"  - {x}" for x in fixed))
    if still:
        lines.append(f"改动前就失败、现在仍失败（既有问题，不算回归）{len(still)} 个：\n" + "\n".join(f"  - {x}" for x in still[:30]))
    if not b and not a and not (bs or as_):
        lines.append("⚠ 两次都没解析出测试结果，可能命令不对或测试框架输出格式不认识。原始输出尾部：\n" + after_out[-1500:])
    return truncate("\n".join(lines), ctx)


# ---------------------------------------------------------------- code_stats
LANG = {".py": ("Python", "#"), ".js": ("JavaScript", "//"), ".jsx": ("JavaScript", "//"), ".ts": ("TypeScript", "//"),
        ".tsx": ("TypeScript", "//"), ".vue": ("Vue", "//"), ".java": ("Java", "//"), ".kt": ("Kotlin", "//"),
        ".go": ("Go", "//"), ".rs": ("Rust", "//"), ".c": ("C", "//"), ".h": ("C", "//"), ".cpp": ("C++", "//"),
        ".cs": ("C#", "//"), ".php": ("PHP", "//"), ".rb": ("Ruby", "#"), ".sh": ("Shell", "#"), ".ps1": ("PowerShell", "#"),
        ".bat": ("Batch", "REM"), ".sql": ("SQL", "--"), ".html": ("HTML", ""), ".css": ("CSS", ""), ".scss": ("SCSS", "//"),
        ".yml": ("YAML", "#"), ".yaml": ("YAML", "#"), ".tex": ("LaTeX", "%"), ".md": ("Markdown", "")}


def code_stats(ctx: ToolContext, path: str = ".", include_docs: bool = False) -> str:
    root = ctx.resolve(path)
    stats = defaultdict(lambda: [0, 0, 0, 0])  # 文件 总行 空行 注释
    for cur, dirs, fs in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d not in ("models", "uploads", "migrations_data")]
        for f in fs:
            ext = Path(f).suffix.lower()
            if ext not in LANG or (ext == ".md" and not include_docs) or f.endswith((".min.js", ".lock")):
                continue
            lang, c = LANG[ext]
            try:
                lines = (Path(cur) / f).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            s = stats[lang]
            s[0] += 1
            s[1] += len(lines)
            s[2] += sum(1 for l in lines if not l.strip())
            if c:
                s[3] += sum(1 for l in lines if l.strip().startswith(c))
    if not stats:
        return "没找到代码文件。"
    rows = sorted(stats.items(), key=lambda kv: -kv[1][1])
    t = [sum(v[i] for v in stats.values()) for i in range(4)]
    out = ["| 语言 | 文件 | 总行数 | 空行 | 注释 | 代码行 |", "|---|---|---|---|---|---|"]
    out += [f"| {k} | {v[0]} | {v[1]:,} | {v[2]:,} | {v[3]:,} | {v[1] - v[2] - v[3]:,} |" for k, v in rows]
    out.append(f"| **合计** | {t[0]} | {t[1]:,} | {t[2]:,} | {t[3]:,} | **{t[1] - t[2] - t[3]:,}** |")
    out.append(f"（已排除 {', '.join(sorted(SKIP_DIRS)[:8])} 等依赖/构建目录，以及 models、uploads）")
    return "\n".join(out)


# ---------------------------------------------------------------- schedule_task
def schedule_command(when: str, cmdline: str, name: str, system: str | None = None) -> list[str] | str:
    """返回注册定时任务要执行的命令（方便测试）。when 形如 2026-12-14 20:30 或 20:30（今天）。"""
    system = system or platform.system()
    when = when.strip().replace("T", " ")
    if re.fullmatch(r"\d{1,2}:\d{2}", when):
        when = time.strftime("%Y-%m-%d ") + when
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}", when):
        return f"时间格式应为 YYYY-MM-DD HH:MM 或 HH:MM，收到：{when}"
    safe = re.sub(r"[^\w-]", "_", name)[:40] or "task"
    if system == "Windows":
        ps = ("$a = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument '/c " + cmdline.replace("'", "''") + "'; "
              "$t = New-ScheduledTaskTrigger -Once -At ([datetime]::ParseExact('" + when + "','yyyy-MM-dd H:mm',$null)); "
              f"Register-ScheduledTask -TaskName 'Forge_{safe}' -Action $a -Trigger $t -Force | Out-Null; 'registered'")
        return ["powershell", "-NoProfile", "-Command", ps]
    if shutil.which("at"):
        hhmm, date = when.split(" ")[1], when.split(" ")[0]
        y, m, d = date.split("-")
        return ["sh", "-c", f"echo {shlex_quote(cmdline)} | at {hhmm} {m}/{d}/{y}"]
    return "这台机器没有 at 命令（Linux 可 apt install at）；macOS/Linux 也可以手动加 crontab。"


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)


def safe_task_name(name: str) -> str:
    return re.sub(r"[^\w-]", "_", name)[:40] or "task"


def register_schedule(when: str, task: str, name: str, workdir: Path, data_dir: Path) -> tuple[bool, str]:
    """登记一个到点无人值守运行 forge 的系统定时任务。返回 (是否成功, 说明)。"""
    task_dir = data_dir / "scheduled"
    task_dir.mkdir(parents=True, exist_ok=True)
    tf = task_dir / f"{safe_task_name(name)}.md"
    tf.write_text(task, encoding="utf-8")
    log = task_dir / f"{tf.stem}.log"
    py = Path(sys.executable)
    if platform.system() == "Windows":
        # 强制 UTF-8：任务计划程序里默认是 GBK，日志里的 ✓ 等符号会让程序崩溃
        cmdline = (f'set PYTHONUTF8=1&& set PYTHONIOENCODING=utf-8&& cd /d "{workdir}" && '
                   f'"{py}" -m forge run -y -f "{tf}" > "{log}" 2>&1')
    else:
        cmdline = f'cd "{workdir}" && PYTHONUTF8=1 "{py}" -m forge run -y -f "{tf}" > "{log}" 2>&1'
    cmd = schedule_command(when, cmdline, name)
    if isinstance(cmd, str):
        return False, cmd
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip()[:500]
        if "Access is denied" in err or "拒绝访问" in err:
            err += "\n→ 权限不足：请用「以管理员身份运行」打开 PowerShell 再试一次。"
        return False, f"注册失败：{err}"
    where = f"任务计划程序（名称 Forge_{safe_task_name(name)}）" if platform.system() == "Windows" else "at 队列"
    return True, (f"已登记：{when} 在 {workdir} 无人值守运行（{where}）。\n任务内容：{tf}\n运行日志：{log}\n"
                  "到时电脑需要开机并已登录。无人值守运行时危险操作会被自动拒绝。")


def schedule_list() -> str:
    if platform.system() == "Windows":
        ps = ("$t = Get-ScheduledTask -TaskName 'Forge_*' -ErrorAction SilentlyContinue; "
              "if (-not $t) { '（没有 Forge 的定时任务）' } else { $t | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
              "'{0}  状态={1}  下次运行={2}  上次运行={3}  上次结果={4}' -f $_.TaskName,$_.State,$i.NextRunTime,$i.LastRunTime,$i.LastTaskResult } }")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
        return (r.stdout or r.stderr).strip() + "\n（上次结果 0 = 成功；267011 = 还没运行过）"
    r = subprocess.run(["atq"], capture_output=True, text=True) if shutil.which("atq") else None
    return (r.stdout.strip() or "（at 队列为空）") if r else "没有 atq 命令"


def schedule_remove(name: str) -> str:
    tn = name if name.startswith("Forge_") else f"Forge_{safe_task_name(name)}"
    if platform.system() == "Windows":
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Unregister-ScheduledTask -TaskName '{tn}' -Confirm:$false; 'ok'"], capture_output=True, text=True)
        return f"已删除 {tn}" if "ok" in r.stdout and r.returncode == 0 else f"删除失败：{(r.stderr or r.stdout).strip()[:300]}"
    r = subprocess.run(["atrm", name], capture_output=True, text=True)
    return "已删除" if r.returncode == 0 else f"删除失败：{r.stderr.strip()}"


def schedule_run_now(name: str) -> str:
    tn = name if name.startswith("Forge_") else f"Forge_{safe_task_name(name)}"
    if platform.system() != "Windows":
        return "只支持 Windows。"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", f"Start-ScheduledTask -TaskName '{tn}'; 'ok'"],
                       capture_output=True, text=True)
    return f"已立即触发 {tn}，稍等片刻后查看日志。" if "ok" in r.stdout else f"触发失败：{(r.stderr or r.stdout).strip()[:300]}"


def schedule_task(ctx: ToolContext, when: str, task: str, name: str = "forge-task") -> str:
    ok, why = ctx.perms.check_action("创建系统定时任务", f"{when} 无人值守运行：{task[:200]}", auto_ok=False)
    if not ok:
        raise PermissionError(why)
    return register_schedule(when, task, name, ctx.cwd, ctx.data_dir)[1]

# ---------------------------------------------------------------- test_matrix
def _python_exe() -> str:
    return shutil.which("python") or shutil.which("python3") or sys.executable


def _run_one_test(root: Path, mod: str, timeout: int, env: dict) -> dict:
    t0 = time.time()
    try:
        r = subprocess.run([_python_exe(), "-m", "unittest", mod], cwd=root, capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        out = r.stdout.decode("utf-8", "replace") + "\n" + r.stderr.decode("utf-8", "replace")
        fails, summary = parse_failures(out)
        m = re.search(r"^Ran (\d+) tests?", out, re.M)
        if r.returncode == 0 and not m:
            # 没有 "Ran N tests"：测试文件在导入时自己跑完并 sys.exit 了（脚本式测试），unittest 根本没运行
            status = "exited"
        elif r.returncode == 0:
            status = "ok"
        elif re.search(r"ModuleNotFoundError|ImportError", out) and not fails:
            status = "import-error"
        else:
            status = "fail"
        tail = "" if status == "ok" else out.strip()[-600:]
        if status == "exited":
            tail = "导入这个文件时进程就自己退出了（脚本式测试，模块顶层调用了 sys.exit/自带运行器），unittest 一个用例都没跑。" + tail[-300:]
        return {"status": status, "ran": int(m.group(1)) if m else 0, "failures": sorted(fails),
                "summary": summary, "secs": round(time.time() - t0, 1), "tail": tail}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "ran": 0, "failures": [], "summary": "", "secs": timeout,
                "tail": f"超过 {timeout}s（多半在连数据库/加载模型/等网络），已终止"}


LOAD_CHECK = """
import json, sys, unittest
loader = unittest.TestLoader()
suite = loader.discover(sys.argv[1], pattern=sys.argv[2])
bad = []
def walk(x):
    for t in x:
        if isinstance(t, unittest.TestSuite):
            walk(t)
        elif type(t).__name__ in ("_FailedTest", "ModuleImportFailure"):
            bad.append(t._testMethodName)
walk(suite)
print("@@LOAD@@" + json.dumps(sorted(set(bad))))
"""


COMBINED = """
import sys, unittest
loader, suite, broken = unittest.TestLoader(), unittest.TestSuite(), []
for name in sys.argv[1:]:
    try:
        suite.addTests(loader.loadTestsFromName(name))
    except BaseException as e:          # 像 discover 一样：一个文件导入失败（含 sys.exit）不拖垮整次运行
        broken.append(name)
        print("ERROR: " + name.rsplit(".", 1)[-1] + " (" + name + ")  导入失败：" + type(e).__name__, file=sys.stderr)
res = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
sys.exit(0 if res.wasSuccessful() and not broken else 1)
"""


def _load_check(root: Path, tests_dir: str, pattern: str, env: dict) -> dict:
    """按项目平常的方式（python -m unittest discover -s tests）只加载、不运行：
    单个文件分别跑时能通过、放进 discover 却导入失败的测试文件，在这里现形。"""
    try:
        r = subprocess.run([_python_exe(), "-c", LOAD_CHECK, tests_dir, pattern], cwd=root, capture_output=True,
                           timeout=180, stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "failed": []}
    out = r.stdout.decode("utf-8", "replace")
    m = re.search(r"@@LOAD@@(\[.*\])", out)
    if not m:
        return {"status": "error", "failed": [], "tail": (out + r.stderr.decode("utf-8", "replace"))[-400:]}
    return {"status": "ok", "failed": json.loads(m.group(1))}


def _combined_run(root: Path, mods: list[str], timeout: int, env: dict) -> dict:
    """把这些测试文件放进同一个进程一起跑：一个测试文件改了 sys.modules / 全局状态、
    把别的文件带坏，单独跑每个文件是看不出来的。"""
    if not mods:
        return {"status": "ok", "failures": [], "summary": ""}
    try:
        r = subprocess.run([_python_exe(), "-c", COMBINED, *mods], cwd=root, capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "failures": [], "summary": f"超过 {timeout}s"}
    out = r.stdout.decode("utf-8", "replace") + "\n" + r.stderr.decode("utf-8", "replace")
    fails, summary = parse_failures(out)
    return {"status": "ok" if r.returncode == 0 else "fail", "failures": sorted(fails), "summary": summary}


LIST_IDS = """
import sys, unittest
def walk(x):
    for t in x:
        if isinstance(t, unittest.TestSuite):
            yield from walk(t)
        else:
            yield t.id()
print("@@IDS@@" + "\\n".join(walk(unittest.defaultTestLoader.loadTestsFromName(sys.argv[1]))))
"""


def _static_ids(root: Path, mod: str) -> list[str]:
    """不导入模块，直接从源码里找出用例 id（导入可能很慢：第八轮实测一次导入 80 秒）。"""
    import ast as _ast
    f = root / (mod.replace(".", "/") + ".py")
    try:
        tree = _ast.parse(f.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    ids = []
    for node in tree.body:
        if isinstance(node, _ast.ClassDef):
            meths = [n.name for n in node.body if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))
                     and n.name.startswith("test")]
            ids += [f"{mod}.{node.name}.{m}" for m in sorted(meths)]
    return ids


def _run_split(root: Path, mod: str, batch_timeout: int, env: dict, ctx=None, budget: int = 3600,
               skip: set | None = None) -> dict:
    """整个文件超时后，按用例拿结果：把还没跑的用例一批交给 unittest -v 跑；某个用例卡住到时限，
    就把它记为超时，剩下的再起一批继续。导入只付"卡住次数 + 1"次，不是每个用例一次。"""
    ids = _static_ids(root, mod)
    if not ids:
        try:
            r = subprocess.run([_python_exe(), "-c", LIST_IDS, mod], cwd=root, capture_output=True,
                               timeout=max(120, batch_timeout), stdin=subprocess.DEVNULL, env=env)
            out = r.stdout.decode("utf-8", "replace")
            ids = [i.strip() for i in out.split("@@IDS@@", 1)[1].split("\n")] if "@@IDS@@" in out else []
            ids = [i for i in ids if i]
        except subprocess.TimeoutExpired:
            ids = []
    if not ids:
        return {"status": "timeout", "ran": 0, "failures": [], "summary": "", "secs": 0,
                "tail": "整个文件超时，而且列不出里面的用例"}
    t0 = time.time()
    fails, timeouts, done = set(), [], set()
    for tid in (skip or ()):            # 基线里就卡住的用例：不再白等
        if tid in ids:
            timeouts.append(tid)
            fails.add(tid)
            done.add(tid)
    while True:
        remaining = [i for i in ids if i not in done]
        if not remaining or time.time() - t0 > budget:
            for i in remaining:
                timeouts.append(i)
                fails.add(i)
            break
        timed_out = False
        try:
            r = subprocess.run([_python_exe(), "-m", "unittest", "-v", *remaining], cwd=root, capture_output=True,
                               timeout=batch_timeout, stdin=subprocess.DEVNULL, env=env)
            text = r.stdout.decode("utf-8", "replace") + "\n" + r.stderr.decode("utf-8", "replace")
        except subprocess.TimeoutExpired as e:
            timed_out = True
            text = (e.stdout or b"").decode("utf-8", "replace") + "\n" + (e.stderr or b"").decode("utf-8", "replace")
        started = []
        for tid in remaining:
            m = re.search(r"\(" + re.escape(tid) + r"\)(?:\n[^\n]*)? \.\.\. ?([^\n]*)", text)
            if m:
                started.append((tid, m.group(1).strip()))
        if not timed_out:
            header_fails, _ = parse_failures(text)
            for tid in remaining:
                if tid in header_fails or any(tok.startswith(("FAIL", "ERROR", "unexpected")) for t, tok in started if t == tid):
                    fails.add(tid)
                done.add(tid)
            break
        # 超时：已有结果的照记；最后一个开始了却没结果的就是卡住的那个
        progressed = False
        for tid, tok in started:
            if tok.startswith(("ok", "skipped", "expected failure")):
                done.add(tid); progressed = True
            elif tok.startswith(("FAIL", "ERROR", "unexpected")):
                fails.add(tid); done.add(tid); progressed = True
        stuck = next((t for t, tok in reversed(started) if not tok), None)
        if stuck is None:               # 连第一个用例都没开始：多半卡在导入
            stuck = remaining[0] if not progressed else None
        if stuck:
            timeouts.append(stuck)
            fails.add(stuck)
            done.add(stuck)
    status = "ok" if not fails else "fail"
    summary = f"按用例跑 {len(ids)} 个：失败 {len(fails) - len(timeouts)}，超时 {len(timeouts)}"
    return {"status": status, "ran": len(ids), "failures": sorted(fails), "timeouts": sorted(set(timeouts)),
            "split": True, "summary": summary, "secs": round(time.time() - t0, 1),
            "tail": ("超时的用例：" + ", ".join(sorted(set(timeouts))[:6])) if timeouts else ""}


def test_matrix(ctx: ToolContext, project: str = ".", tests_dir: str = "tests", pattern: str = "test_*.py",
                only: list | None = None, per_file_timeout: int = 120, save_as: str = "",
                compare_with: str = "", rerun_timeouts: bool = False, slow_timeout: int = 600,
                suite_checks: bool = True) -> str:
    root = ctx.resolve(project)
    tdir = root / tests_dir
    if not tdir.is_dir():
        return f"找不到测试目录：{tdir}"
    ok, why = ctx.perms.check_exec(f"python -m unittest <{tests_dir} 下每个文件分别运行>  (cwd={root})")
    if not ok:
        raise PermissionError(why)
    files = sorted(tdir.rglob(pattern))
    if only:
        files = [f for f in files if any(o in f.name for o in only)]
    if not files:
        return f"{tdir} 下没有匹配 {pattern} 的测试文件。"
    env = dict(os.environ, PYTHONIOENCODING="utf-8",
               PYTHONPATH=str(root) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    base = {}
    if compare_with:
        try:
            base = json.loads(ctx.resolve(compare_with).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return f"读不了基线文件 {compare_with}：{e}"
    results = {}
    for i, f in enumerate(files, 1):
        mod = ".".join(f.relative_to(root).with_suffix("").parts)
        b = base.get(mod)
        if b and b.get("status") == "timeout" and not rerun_timeouts:
            # 基线里就超时的文件再跑一遍只会再白等一次超时；照基线记为既有超时
            ctx.ui.info(f"  [{i}/{len(files)}] {mod}（基线即超时，跳过）")
            results[mod] = dict(b, tail=f"基线里给了 {slow_timeout}s 仍超时，本次跳过，**未验证**（rerun_timeouts=true 可强制重跑）")
            continue
        ctx.ui.info(f"  [{i}/{len(files)}] {mod}")
        if b and b.get("split"):          # 基线里这个文件就是拆开跑的：直接拆，不再整文件等一次超时
            skip = None if rerun_timeouts else set(b.get("timeouts", []))
            results[mod] = _run_split(root, mod, max(per_file_timeout, slow_timeout), env, ctx, skip=skip)
            continue
        results[mod] = _run_one_test(root, mod, per_file_timeout, env)
        if results[mod]["status"] == "timeout":
            # 整个文件超时 = 里面每个用例的结果都看不到，回归会藏在里面（第七轮就漏了 2 个真回归）。
            # 拆成一个一个用例单独跑、单独限时，基线和对比都精确到用例。
            ctx.ui.info("      整个文件超时，改为按用例收集结果（卡住的用例单独记超时）")
            skip = set(b.get("timeouts", [])) if (b and not rerun_timeouts) else None
            results[mod] = _run_split(root, mod, max(per_file_timeout, slow_timeout), env, ctx, skip=skip)
    special = {}
    if suite_checks:
        plain_env = dict(os.environ, PYTHONIOENCODING="utf-8")
        ctx.ui.info("  [整体] 按 discover 方式加载全部测试文件")
        special["__load__"] = _load_check(root, tests_dir, pattern, plain_env)
        mods = [m for m, v in results.items() if v["status"] != "timeout" and not v.get("timeouts")]
        budget = min(3600, int(sum(results[m]["secs"] for m in mods) * 2) + 180)
        ctx.ui.info(f"  [整体] {len(mods)} 个文件放进同一个进程一起跑")
        special["__combined__"] = dict(_combined_run(root, mods, budget, env), mods=mods)
    counts = defaultdict(int)
    for v in results.values():
        counts[v["status"]] += 1
    lines = [f"共 {len(results)} 个测试文件：" + "，".join(f"{k} {n}" for k, n in sorted(counts.items()))]
    for mod, v in results.items():
        if v["status"] != "ok":
            lines.append(f"  [{v['status']}] {mod}（{v['secs']}s）{v['summary']}"
                         + (f"\n      失败：{', '.join(v['failures'][:6])}" if v["failures"] else "")
                         + (f"\n      {v['tail'][-300:]}" if v["status"] in ("import-error", "timeout") else ""))
    if "__load__" in special and special["__load__"]["failed"]:
        lines.append("  [discover 加载失败] " + ", ".join(special["__load__"]["failed"])
                     + "（单独跑能过、按项目平常的 discover 方式加载会失败）")
    if "__combined__" in special and special["__combined__"]["status"] != "ok":
        c = special["__combined__"]
        lines.append(f"  [同一进程一起跑] {c['status']} {c['summary']}"
                     + (f"\n      失败：{', '.join(c['failures'][:8])}" if c["failures"] else ""))
    if save_as:
        out = ctx.resolve(save_as)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({**results, **special}, ensure_ascii=False, indent=1), encoding="utf-8")
        lines.append(f"结果已保存：{out}（改动后用 compare_with 指向它做对比）")
    if compare_with:
        new_bad, fixed, same_bad = [], [], []
        for mod, v in results.items():
            b = base.get(mod)
            now_bad = v["status"] != "ok"
            was_bad = b is not None and b["status"] != "ok"
            if now_bad and not was_bad:
                new_bad.append(f"{mod}：{v['status']}" + ("（新增的测试文件）" if b is None else ""))
            elif now_bad and was_bad and b.get("status") == "timeout" and v.get("split"):
                same_bad.append(f"{mod}：基线里整个文件超时、没有逐个用例的结果，无法逐个对比（请对原始代码重新 save_as）")
            elif now_bad and was_bad:
                extra = sorted(set(v["failures"]) - set(b.get("failures", [])))
                if extra:
                    new_bad.append(f"{mod}：新增失败 {extra[:5]}")
                else:
                    same_bad.append(f"{mod}：{v['status']}（改动前就是 {b['status']}）")
            elif was_bad and not now_bad:
                fixed.append(mod)
        if suite_checks:
            bl, bc = base.get("__load__"), base.get("__combined__")
            if bl is None or bc is None:
                lines.append("注意：基线是旧版本保存的，没有整体检查数据；discover 加载和同一进程一起跑的结果无法对比，请对原始代码重新 save_as 一次。")
            else:
                load_new = sorted(set(special["__load__"]["failed"]) - set(bl.get("failed", [])))
                if load_new:
                    new_bad.append(f"discover 加载失败（项目平常的 `python -m unittest discover` 会报错）：{load_new}")
                comb_new = sorted(set(special["__combined__"]["failures"]) - set(bc.get("failures", []))
                                  - {f for v in results.values() for f in v.get("failures", [])})
                if comb_new:
                    new_bad.append(f"单独跑都正常、放进同一进程一起跑才失败（多半是某个测试文件改了 sys.modules/全局状态）：{comb_new[:8]}")
        lines.insert(0, "✓ 无回归（与基线相比没有新增失败）" if not new_bad else f"✗ 有 {len(new_bad)} 处新增失败（改动引入的）")
        if new_bad:
            lines.append("新增失败：\n" + "\n".join(f"  - {x}" for x in new_bad))
        if same_bad:
            lines.append("改动前就失败、现在仍失败（既有问题，不算回归）：\n" + "\n".join(f"  - {x}" for x in same_bad))
        if fixed:
            lines.append("改动后变好了的：" + ", ".join(fixed))
    return truncate("\n".join(lines), ctx)



TOOLS = [
    Tool("checksum",
         "计算文件或整个目录的校验和（默认 sha256）和大小，标出 0 字节文件和内容相同的文件。compare_with 可以贴入"
         "另一台机器上 sha256sum/md5sum 的输出（比如用 remote_run 在服务器上算的），逐个比对是否一致。",
         {"type": "object", "properties": {
             "paths": {"type": "array", "items": {"type": "string"}}, "algo": {"type": "string", "enum": ["sha256", "md5", "sha1"]},
             "compare_with": {"type": "string"}}, "required": ["paths"]}, checksum, "read"),
    Tool("package",
         "把目录打包成交付用的 zip：默认排除 .git、node_modules、.venv、__pycache__、models、uploads、*.log、.env（保留 .env.example）、"
         "私钥等，打包后自检 zip 完整性，并扫描疑似密钥。exclude 可追加 gitignore 风格的规则（目录以 / 结尾，! 开头表示保留）。",
         {"type": "object", "properties": {
             "source": {"type": "string"}, "output": {"type": "string"}, "exclude": {"type": "array", "items": {"type": "string"}},
             "include_default_excludes": {"type": "boolean"}, "root_name": {"type": "string", "description": "zip 内顶层文件夹名"}},
          "required": ["source"]}, package, "write"),
    Tool("test_matrix",
         "逐个测试文件跑 python -m unittest（每个文件单独设超时，某个文件卡住不会拖死整批），列出每个文件 ok/fail/timeout/import-error。"
         "改代码前先在原始代码上跑一次并 save_as 保存为基线；改完再跑一次并 compare_with 指向基线，区分「新增失败」和「本来就失败」。",
         {"type": "object", "properties": {
             "project": {"type": "string", "description": "项目根目录（tests 的上一级）"}, "tests_dir": {"type": "string"},
             "pattern": {"type": "string"}, "only": {"type": "array", "items": {"type": "string"}, "description": "只跑文件名包含这些词的"},
             "per_file_timeout": {"type": "integer"}, "save_as": {"type": "string"}, "compare_with": {"type": "string"}, "slow_timeout": {"type": "integer"}, "suite_checks": {"type": "boolean"},
             "rerun_timeouts": {"type": "boolean", "description": "对比时默认跳过基线里就超时的文件；true 则重跑"}}},
         test_matrix, "exec"),
    Tool("regression_check",
         "回归对比：在改动前的代码（默认 git 的 HEAD，用临时工作树；或 base_dir 指定的原始目录）和当前代码上各跑一次测试命令，"
         "区分「新增失败（你引入的）」「被修好的」「本来就失败的」。支持 unittest 和 pytest 的输出。",
         {"type": "object", "properties": {
             "test_command": {"type": "string"}, "base_ref": {"type": "string"}, "base_dir": {"type": "string"},
             "timeout": {"type": "integer"}}, "required": ["test_command"]}, regression_check, "exec"),
    Tool("code_stats", "按语言统计代码行数（总行、空行、注释、代码行），自动排除依赖和构建目录。",
         {"type": "object", "properties": {"path": {"type": "string"}, "include_docs": {"type": "boolean"}}},
         code_stats, "read"),
    Tool("schedule_task",
         "登记一个定时任务：到 when（YYYY-MM-DD HH:MM 或今天的 HH:MM）时在当前目录无人值守运行 task 描述的任务"
         "（Windows 用任务计划程序，Linux 用 at）。用于截止前的自动检查、定时复测、生成日报。需要你确认。",
         {"type": "object", "properties": {
             "when": {"type": "string"}, "task": {"type": "string"}, "name": {"type": "string"}},
          "required": ["when", "task"]}, schedule_task, "exec"),
]
