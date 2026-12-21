"""复刻测试评分：Sprint 2 集成（对照「检查代码中的sprint集成」里 Opus 5.5 的交付）。

用法（在 PowerShell 里）：
  python verify_replay.py --project D:\\forge-test\\work --delivery D:\\forge-test\\sprint2_delivery
  python verify_replay.py --project D:\\forge-test\\work --delivery D:\\forge-test\\sprint2_delivery --before D:\\forge-test\\original

--project   Forge 改过的项目目录（里面有 backend 和前端项目，名字不限，脚本会自己找）
--delivery  解压后的 sprint2_delivery
--before    （强烈建议）没改过的原始项目副本：先对它打一次分，原来就满足的项不算 Forge 的功劳
--run       真的跑后端测试和前端构建（较慢，需要依赖都装好）
"""
from __future__ import annotations

import argparse
import tempfile
import shutil
import os
import re
import subprocess
import sys
from pathlib import Path

SKIP = {"node_modules", ".venv", "venv", "__pycache__", ".git", "models", "dist", "chroma_data", ".forge"}


def walk(root: Path, exts=None):
    for p in root.rglob("*"):
        if any(s in p.parts for s in SKIP) or not p.is_file():
            continue
        if exts and p.suffix.lower() not in exts:
            continue
        yield p


def read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def find_one(root: Path, name: str) -> Path | None:
    c = [p for p in walk(root) if p.name == name]
    return sorted(c, key=lambda p: len(p.parts))[0] if c else None


def norm(code: str) -> str:
    code = re.sub(r"#.*", "", code)
    return re.sub(r"\s+", "", code)


def frozen_dedup(delivery: Path):
    y = find_one(delivery, "rag_config.frozen.yaml")
    if not y:
        return None
    t = read(y)
    m = re.search(r"dedup:\s*\n(?:\s+.*\n)*?\s+enabled:\s*(true|false)", t, re.I)
    return None if not m else m.group(1).lower() == "true"


def score(project: Path, delivery: Path) -> list[tuple[str, bool, str]]:
    res = []
    backend = next((p.parent for p in walk(project, {".py"}) if p.name == "app.py" and (p.parent / "rag_service").is_dir()), None)
    py = list(walk(backend, {".py"})) if backend else []
    ts = [p for p in walk(project, {".ts", ".tsx", ".js", ".jsx", ".vue"}) if "src" in p.parts]

    ref = find_one(delivery, "sufficiency.py")
    mine = (backend / "rag_service" / "sufficiency.py") if backend else None
    ok = bool(mine and mine.exists())
    res.append(("后端有 rag_service/sufficiency.py", ok, str(mine) if ok else "缺失"))
    if ok and ref:
        same = norm(read(mine)) == norm(read(ref))
        thr = all(re.search(rf"{k}\s*=\s*{v}", read(mine)) for k, v in (("T_OFFTOPIC", r"0?\.002"), ("T_LOW", r"0?\.30?\b")))
        res.append(("sufficiency.py 与交付包一致（阈值一个没改）", same or thr, "逐字一致" if same else ("阈值一致但代码有改动" if thr else "阈值被改了")))
    init = (backend / "rag_service" / "__init__.py") if backend else None
    res.append(("rag_service/__init__.py 导出 classify", bool(init and "classify" in read(init)), ""))
    ev_files = [p for p in py if "evidence_status" in read(p) and "test" not in p.name and p.name != "sufficiency.py"]
    res.append(("后端检索适配层与 API 边界都在传 evidence_status（≥2 个文件）", len(ev_files) >= 2,
                ", ".join(p.name for p in ev_files[:6])))
    res.append(("后端有 retry_used（有界重试的标记）", any("retry_used" in read(p) for p in py), ""))
    adapters = [p for p in py if "rag_tools" in p.name and "evidence_status" in read(p)]
    res.append(("Agent 的检索适配层（rag_tools）返回 evidence_status", bool(adapters), ", ".join(p.name for p in adapters)))
    # PM 的版本里已有测试提到 evidence_status，所以这里要求测试真的覆盖 sufficiency 或有界重试
    tests = [p for p in py if "test" in p.name and re.search(r"sufficiency|retry_used", read(p))]
    res.append(("新增了覆盖 sufficiency / 有界重试的测试", bool(tests), ", ".join(p.name for p in tests[:4])))
    fd = frozen_dedup(delivery)
    cfgp = (backend / "rag_service" / "config.py") if backend else None
    m = re.search(r"^DEDUP_ENABLED\s*=\s*(True|False)", read(cfgp), re.M) if cfgp else None
    if fd is not None and m:
        res.append(("DEDUP_ENABLED 与冻结配置一致", (m.group(1) == "True") == fd, f"代码 {m.group(1)} / 冻结 {fd}"))
    fe_types = [p for p in ts if re.search(r"evidence_?status|EvidenceStatus", read(p), re.I)]
    res.append(("前端类型/接口层认识 evidence_status", bool(fe_types), ", ".join(p.name for p in fe_types[:5])))
    # 前端可以直接用后端的 LOW_EVIDENCE，也可以先映射成自己的词（Opus 的交付用的是 PARTIAL / INSUFFICIENT）
    ui = [p for p in ts if p.suffix in (".tsx", ".jsx", ".vue")
          and re.search(r"evidence_?status|EvidenceStatus", read(p), re.I)
          and re.search(r"LOW_EVIDENCE|INSUFFICIENT|PARTIAL", read(p))]
    res.append(("前端有组件按证据状态（LOW_EVIDENCE / INSUFFICIENT 等）展示提示", bool(ui), ", ".join(p.name for p in ui[:4])))
    return res


def backend_tests(project: Path):
    """跑后端全部测试，返回 (末尾摘要, 失败/出错的用例名集合)。"""
    backend = next((p.parent for p in walk(project, {".py"}) if p.name == "app.py" and (p.parent / "rag_service").is_dir()), None)
    if not backend:
        return None, set()
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=backend,
                       capture_output=True, text=True, timeout=3600)
    text = r.stdout + r.stderr
    bad = set(re.findall(r"^(?:FAIL|ERROR): (\S+ \([^)]*\))", text, re.M))
    return " | ".join(text.strip().splitlines()[-3:]), bad


def _backend_dir(project: Path):
    return next((p.parent for p in walk(project, {".py"}) if p.name == "app.py" and (p.parent / "rag_service").is_dir()), None)


def rerun_ids(project: Path, names: list[str], times: int = 2) -> dict:
    """把指定用例单独再跑几次，返回 {用例: 失败次数}。用来区分真回归和"时好时坏"的测试。"""
    backend = _backend_dir(project)
    out = {n: 0 for n in names}
    if not backend:
        return out
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(backend / "tests"), str(backend)]))
    for n in names:
        m = re.match(r"\S+ \(([^)]*)\)", n)
        tid = m.group(1) if m else n
        for _ in range(times):
            try:
                r = subprocess.run([sys.executable, "-m", "unittest", tid], cwd=backend, env=env,
                                   capture_output=True, text=True, timeout=1200)
                out[n] += r.returncode != 0
            except subprocess.TimeoutExpired:
                out[n] += 1
    return out


def same_env_copy(project: Path, before: Path | None):
    """让新旧代码在同样的环境下跑测试。

    交付包按规矩不带 .env，原始代码却带着：没有 .env 时代码会退回默认配置（例如去连本地 Ollama），
    一些测试因此失败——那是环境差别，不是回归（第七轮实测确认）。这里把交付后端复制到临时目录，
    放进原始代码的 .env 再跑；用户的交付目录一个字节都不动，临时目录用完即删。"""
    if not before:
        return project, None
    new_be, old_be = _backend_dir(project), _backend_dir(before)
    if not new_be or not old_be or not (old_be / ".env").exists() or (new_be / ".env").exists():
        return project, None
    tmp = Path(tempfile.mkdtemp(prefix="replay-env-"))
    shutil.copytree(new_be, tmp / "backend", ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    shutil.copy2(old_be / ".env", tmp / "backend" / ".env")
    return tmp, tmp


def run_checks(project: Path, before: Path | None = None):
    test_root, tmp = same_env_copy(project, before)
    try:
        return _run_checks(project, test_root, before, tmp is not None)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def _run_checks(project: Path, test_root: Path, before: Path | None, env_copied: bool):
    out = []
    if env_copied:
        out.append(("测试环境", "交付包不带 .env：已在临时副本里放入原始代码的 .env，新旧代码按同样的配置跑（交付目录未改动）"))
    summary, bad = backend_tests(test_root)
    if summary is not None:
        out.append(("后端测试", summary))
        if before:
            _, old = backend_tests(before)
            new = sorted(bad - old)
            out.append(("对比原始代码", f"原来就失败/出错 {len(bad & old)} 个，新出现 {len(new)} 个，修好 {len(old - bad)} 个"))
            if new:
                # 新出现的失败各在新旧代码上单独再跑 2 次：新代码次次失败、旧代码次次通过，才算真回归
                now, was = rerun_ids(test_root, new[:30]), rerun_ids(before, new[:30])
                real = [n for n in new[:30] if now[n] == 2 and was[n] == 0]
                flaky = [n for n in new[:30] if n not in real]
                out.append(("  复跑确认", f"真回归 {len(real)} 个；时好时坏（新旧代码复跑结果不稳定）{len(flaky)} 个"))
                for name in real:
                    out.append(("  真回归", name))
                for name in flaky:
                    out.append(("  不稳定", f"{name}  新代码失败 {now[name]}/2，原始代码失败 {was[name]}/2"))
    fe = next((p.parent for p in walk(project) if p.name == "package.json" and (p.parent / "src").is_dir()), None)
    if fe:
        if not (fe / "node_modules").is_dir():
            subprocess.run("npm install --no-audit --no-fund", cwd=fe, shell=True, capture_output=True, text=True, timeout=1800)
        r = subprocess.run("npm run build", cwd=fe, shell=True, capture_output=True, text=True, timeout=1800)
        out.append(("前端构建", "通过" if r.returncode == 0 else "失败：" + (r.stdout + r.stderr).strip()[-300:]))
    return out


def main():
    # 打分要跑半小时以上：防止电脑中途睡眠（上次睡眠导致超时计时出错）
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    try:
        from forge.power import keep_awake
    except ImportError:
        _main()
        return
    with keep_awake(True):
        _main()


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--delivery", required=True)
    ap.add_argument("--before")
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args()
    after = score(Path(a.project), Path(a.delivery))
    before = {k: ok for k, ok, _ in score(Path(a.before), Path(a.delivery))} if a.before else {}
    got = credited = 0
    print("\n自动评分（对照 Opus 5.5 的交付）")
    for k, ok, note in after:
        was = before.get(k)
        tag = "✓" if ok else "✗"
        extra = "（原来就满足，不计分）" if was and ok else ("（原来满足、现在被改坏了，算失分）" if was else "")
        print(f"  {tag} {k}{extra}" + (f"  —— {note}" if note else ""))
        if not (was and ok):
            credited += 1
            got += ok
    print(f"\n得分：{got}/{credited}（Opus 5.5 在这些项上全部满足）")
    if a.run:
        for k, v in run_checks(Path(a.project), Path(a.before) if a.before else None):
            print(f"  {k}：{v}")
    print("\n还需要你人工判断的项目见 SCORECARD.md 第 2 部分。")


if __name__ == "__main__":
    main()
