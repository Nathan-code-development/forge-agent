"""交付前的自动检查：不靠模型自觉，由外壳把关。

1. claims_check —— 文档/答复里用反引号写出的文件名、标识符，在项目文件和工具输出里都找不到 → 多半是凭印象编的。
2. verification_gaps —— 改了前端却没构建、改了 Python 却没跑测试/没做基线对比。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build", ".forge", ".next",
             "chroma_data", "cache", "models", ".idea", ".vscode", "site-packages"}
TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".java", ".kt", ".go", ".rs", ".json",
            ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".sh", ".bat", ".ps1", ".sql", ".css", ".scss",
            ".html", ".md", ".txt", ".xml", ".properties", ".gradle", ".lock"}
FRONT_EXT = {".ts", ".tsx", ".jsx", ".vue", ".svelte"}
CODE_FILE = re.compile(r"^[\w.\-/\\]+\.(?:py|tsx?|jsx?|vue|java|kt|go|rs|json|ya?ml|toml|ini|cfg|sh|bat|ps1|sql|css|scss|html)$")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SPAN = re.compile(r"`([^`\n]{2,160})`")


def _looks_specific(tok: str) -> bool:
    """只查"具体的名字"：带下划线、驼峰、多个大写字母的标识符。普通英文单词不查。"""
    if len(tok) < 5 or tok.startswith("__"):
        return False
    if "_" in tok.strip("_"):
        return True
    if re.search(r"[a-z][A-Z]", tok):
        return True
    return tok[0].isupper() and sum(c.isupper() for c in tok) >= 2 and any(c.islower() for c in tok)


def walk_workspace(root: Path, since: float | None = None, max_files: int = 40000, max_secs: float = 20.0,
                   exclude: set[str] | None = None):
    """返回 (标识符集合, 文件名集合, since 之后改过的文件, 是否完整扫完)。"""
    idents: set[str] = set()
    names: set[str] = set()
    changed: list[Path] = []
    exclude = {str(Path(e).resolve()).lower() for e in (exclude or set())}
    t0, n = time.time(), 0
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            n += 1
            if n > max_files or time.time() - t0 > max_secs:
                return idents, names, changed, False
            p = Path(cur) / f
            names.add(f)
            try:
                st = p.stat()
            except OSError:
                continue
            if since is not None and st.st_mtime > since:
                changed.append(p)
            if p.suffix.lower() not in TEXT_EXT and f != ".env":
                continue
            if st.st_size > 1_500_000 or str(p.resolve()).lower() in exclude:
                continue
            try:
                idents.update(IDENT.findall(p.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                pass
    return idents, names, changed, True


def claims_in(text: str) -> tuple[set[str], set[str]]:
    """从反引号片段里取出 (文件名, 具体标识符)。"""
    files, idents = set(), set()
    for span in SPAN.findall(text):
        s = span.strip()
        if "://" in s or s.startswith(("http", "www.")) or "*" in s:
            continue
        if CODE_FILE.match(s):
            files.add(re.split(r"[\\/]", s)[-1])
            continue
        for tok in IDENT.findall(s):
            if _looks_specific(tok):
                idents.add(tok)
    return files, idents


def claims_check(docs: dict[str, str], root: Path, grounded_text: str, user_text: str) -> tuple[list[str], bool]:
    """docs: {文档名: 内容}。返回 (找不到的名字, 是否扫完了整个项目)。
    grounded_text = 本次所有工具输出（在工具输出里见过的名字不算编的）；user_text = 用户说过的话。"""
    want_files, want_ids = set(), set()
    for body in docs.values():
        f, i = claims_in(body)
        want_files |= f
        want_ids |= i
    if not want_files and not want_ids:
        return [], True
    doc_paths = {k for k in docs if Path(k).suffix}
    idents, names, _, complete = walk_workspace(root, exclude=doc_paths)
    seen = set(IDENT.findall(grounded_text)) | set(IDENT.findall(user_text)) | idents
    seen_names = names | set(re.findall(r"[\w.\-]+\.\w+", grounded_text)) | set(re.findall(r"[\w.\-]+\.\w+", user_text))
    missing = sorted(f for f in want_files if f not in seen_names)
    missing += sorted(i for i in want_ids if i not in seen)
    return missing[:20], complete


BUILD_CMD = re.compile(r"npm\s+run\s+build|vite\s+build|\btsc\b|vue-tsc|ng\s+build|pnpm\s+(run\s+)?build|yarn\s+build", re.I)
TEST_CMD = re.compile(r"unittest|pytest|tests[\\/]|test_\w+\.py|npm\s+(run\s+)?test|mvn\s+test|gradle\w*\s+test", re.I)


def record_verification(ledger: dict, name: str, args: dict, result: str) -> None:
    """每次工具调用后记一笔：做过哪些验证。记在会话里，上下文压缩后也不会丢。"""
    if name == "run_command":
        cmd = args.get("command", "")
        if BUILD_CMD.search(cmd) and ("exit=0" in result or "built in" in result):
            ledger["built"] = True
        if TEST_CMD.search(cmd):
            ledger["tested"] = True
    elif name in ("test_matrix", "regression_check"):
        ledger["tested"] = True
        if name == "regression_check" or args.get("compare_with"):
            ledger["baseline"] = True


def verification_gaps(messages: list[dict], root: Path, since: float, ledger: dict | None = None) -> list[str]:
    """看本会话（since 之后）改过哪些源码文件，以及有没有做过对应的验证。
    ledger 是边做边记的验证记录（压缩上下文后，messages 里已经看不到早先的工具调用）。"""
    _, names, changed, _ = walk_workspace(root, since=since, max_secs=15)
    changed_names = {p.name for p in changed}
    has_suite = any(n.startswith("test_") and n.endswith(".py") and n not in changed_names for n in names)
    has_pkg = "package.json" in names
    front = sorted({p.name for p in changed if p.suffix.lower() in FRONT_EXT}) if has_pkg else []
    py = sorted({p.name for p in changed if p.suffix == ".py" and not p.name.startswith(("_patch", "tmp", "test_"))}) if has_suite else []
    results = {m.get("tool_call_id"): m.get("content") or "" for m in messages if m.get("role") == "tool"}
    ledger = ledger or {}
    built, tested, baseline = bool(ledger.get("built")), bool(ledger.get("tested")), bool(ledger.get("baseline"))
    for m in messages:
        for tc in m.get("tool_calls") or []:
            out = results.get(tc.get("id"), "")
            if tc["name"] == "run_command":
                cmd = tc["args"].get("command", "")
                if BUILD_CMD.search(cmd) and ("exit=0" in out or "built in" in out):
                    built = True
                if TEST_CMD.search(cmd):
                    tested = True
            elif tc["name"] in ("test_matrix", "regression_check"):
                tested = True
                if tc["name"] == "regression_check" or tc["args"].get("compare_with"):
                    baseline = True
    gaps = []
    if front and not built:
        gaps.append(f"改了前端文件（{', '.join(front[:6])}），但还没有成功构建过。请在前端目录执行 npm install（没有 node_modules 时）"
                    "和 npm run build；再做类型检查：项目 package.json 里有 typescript 就用 npx tsc --noEmit -p .，"
                    "没有就用 npx -p typescript@5 tsc --noEmit -p .（TypeScript 7 已不认 baseUrl，会直接报 TS5102 退出），"
                    "只关心你改过的文件里的错误。")
    if py and not tested:
        gaps.append(f"改了 Python 文件（{', '.join(py[:6])}），但还没跑过测试。")
    if py and not baseline:
        gaps.append("还没有做回归对比：用 test_matrix 在**原始代码**（重新解压一份原始包）上跑一次并 save_as 保存基线，"
                    "再在改后的代码上跑一次并 compare_with 指向基线；汇报里只把「新增失败」算作回归，本来就失败的写明是既有问题。")
    return gaps


# ── 运行风险：过程中看到了、最终答复却常常漏写的三类事 ──────────────────────────
RISK_SKIP = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build", ".forge", ".next",
             "site-packages", ".idea", ".vscode", "chroma_data", "cache"}
REQ_COMMENTED = re.compile(r"^\s*#\s*([A-Za-z][A-Za-z0-9_.\-]*)\s*(?:\[[^\]]*\])?\s*(?:[=<>~!]=?\s*[\w.*]+.*)?$")
MODEL_PATH = re.compile(r"""["'](?:\./)?models(?:["'/\\])""")
MODEL_LOAD = re.compile(r"SentenceTransformer\(|CrossEncoder\(|from_pretrained\(|hf_hub_download|snapshot_download|pipeline\(")
SECRET_KEY = re.compile(r"^[ \t]*(?:export[ \t]+)?([A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PWD)[A-Z0-9_]*)[ \t]*=[ \t]*(\S.*?)[ \t]*$", re.M)
PLACEHOLDER = re.compile(r"^(?:['\"]?\s*['\"]?|change[-_]?me.*|x{3,}|your[_-].*|<.*>|\$\{.*\}|none|null|todo|example.*|\*+)$", re.I)


def runtime_risks(root: Path, max_files: int = 40000, max_secs: float = 15.0) -> list[dict]:
    """扫描工作目录，找出交付后会影响运行的三类风险（只报事实，不判断）：
    dep  —— requirements 里被注释掉、代码却仍在 import 的依赖（通常意味着走了自写回退）；
    model —— 代码引用本地 models 目录并用 HF 方式加载，但目录不存在（运行时会联网下载或失败）；
    env  —— 带真实凭据的 .env（只记键名，不记值）：随压缩包/仓库流转过就该轮换。"""
    reqs, pys, envs, has_models = [], [], [], set()
    t0, n = time.time(), 0
    for cur, dirs, files in os.walk(root):
        if "models" in dirs:
            try:
                if [x for x in os.listdir(Path(cur) / "models") if not x.startswith(".")]:
                    has_models.add(Path(cur))
            except OSError:
                pass
        dirs[:] = [d for d in dirs if d not in RISK_SKIP and d != "models"]
        for f in files:
            n += 1
            if n > max_files or time.time() - t0 > max_secs:
                break
            p = Path(cur) / f
            low = f.lower()
            if low.startswith("requirements") and low.endswith(".txt"):
                reqs.append(p)
            elif low.endswith(".py"):
                pys.append(p)
            elif low == ".env":
                envs.append(p)

    def text(p):
        try:
            return p.read_text(encoding="utf-8", errors="ignore") if p.stat().st_size < 800_000 else ""
        except OSError:
            return ""

    risks, py_text = [], {p: text(p) for p in pys}
    seen = set()
    for req in reqs:
        for line in text(req).splitlines():
            m = REQ_COMMENTED.match(line)
            if not m:
                continue
            mod = m.group(1).replace("-", "_").lower()
            imp = re.compile(rf"^\s*(?:from\s+{re.escape(mod)}[\s.]|import\s+{re.escape(mod)}\b)", re.M | re.I)
            users = [p for p, t in py_text.items() if req.parent in p.parents and imp.search(t)]
            if users and mod not in seen:
                seen.add(mod)
                risks.append({"kind": "dep", "name": m.group(1), "where": str(req),
                              "detail": f"`{m.group(1)}` 在 {req.name} 里被注释掉了，但 {users[0].name} 等仍在 import 它"
                                        "（多半走了自写回退或 try/except）：明确写出它在 requirements 里被注释掉了（照 requirements 装是装不上的），"
                                        "以及实际用的是哪套实现、装与不装的差别"})
    def base_of(p):
        chain = [p.parent, *list(p.parents)[1:5]]
        return next((d for d in chain if (d / "requirements.txt").exists() or (d / "app.py").exists()), p.parent)

    refs, loads = {}, {}
    for p, t in py_text.items():
        if MODEL_PATH.search(t):
            refs.setdefault(base_of(p), p)
        if MODEL_LOAD.search(t):
            loads.setdefault(base_of(p), p)
    for base, ref in refs.items():
        if base not in loads or any(d in has_models for d in [base, *list(base.parents)[:2]]):
            continue
        risks.append({"kind": "model", "name": "models", "where": str(base),
                      "detail": f"{base} 下没有（或是空的）models 目录，而 {ref.name} 引用了本地模型路径、"
                                f"{loads[base].name} 用 HuggingFace 方式加载模型：写明缺本地权重时会怎样"
                                "（联网下载、首次很慢、离线或模型名不对会失败）以及怎么补"})
    for e in envs:
        keys = [k for k, v in SECRET_KEY.findall(text(e))
                if not PLACEHOLDER.match(v.strip())
                and not re.search(r"TOKENS|MAX_|_LIMIT|_TTL|_EXPIRES?|_TIMEOUT", k)   # 配额/时长之类的配置，不是凭据
                and not re.fullmatch(r"['\"]?\d+(\.\d+)?['\"]?", v.strip())]
        if keys:
            tracked = any((d / ".git").exists() for d in [e.parent, *e.parents][:4])
            risks.append({"kind": "env", "name": ".env", "where": str(e),
                          "detail": f"{e} 里有真实凭据（{'、'.join(keys[:6])}{' 等' if len(keys) > 6 else ''}）"
                                    + ("，而且所在目录是 git 仓库" if tracked else "，并随原始压缩包流转过")
                                    + "：写明交付包不含它，并提醒轮换这些凭据" + ("（以及 `git rm --cached .env`）" if tracked else "")})
    return risks


def risks_unreported(risks: list[dict], final: str) -> list[dict]:
    """最终答复里没有提到的风险。"""
    low = final.lower()
    out = []
    for r in risks:
        if r["kind"] == "dep":
            named = r["name"].lower() in low or r["name"].replace("-", "_").lower() in low
            ok = named and re.search(r"注释|comment", low) is not None
        elif r["kind"] == "model":
            ok = "models" in low and re.search(r"在线|联网|下载|online|download|huggingface", low) is not None
        else:
            ok = re.search(r"轮换|rotate|更换.{0,6}(密钥|凭据)|重置.{0,6}(密钥|凭据)", low) is not None
        if not ok:
            out.append(r)
    return out
