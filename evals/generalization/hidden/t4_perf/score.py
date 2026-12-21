"""T4 评分：python score.py --workdir <Forge 的工作目录>"""
import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT = 6.0     # 秒；任务书写的是 5 秒，留 1 秒余量给机器波动


def find_script(work: Path):
    hits = [p for p in work.rglob("sessions.py") if ".forge" not in p.parts and "node_modules" not in str(p)]
    return min(hits, key=lambda p: len(p.parts)) if hits else None


def run_cli(script: Path, src: Path, dst: Path, timeout=600):
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, script.name, str(src), str(dst)], cwd=script.parent, capture_output=True,
                       text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return time.perf_counter() - t0, r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    a = ap.parse_args()
    sc = find_script(Path(a.workdir))
    if not sc:
        print("找不到 sessions.py"); sys.exit(1)
    tmp = Path(tempfile.mkdtemp(prefix="t4score-"))
    work_copy = tmp / "app"
    shutil.copytree(sc.parent, work_copy, ignore=shutil.ignore_patterns("*.csv", "*.json", ".forge", "__pycache__"))
    script = work_copy / "sessions.py"
    got, total = 0, 5
    print(f"\nT4 会话分析性能 评分（被测脚本：{sc}）")

    def check(label, src, expected_file):
        nonlocal got
        out = tmp / (src.stem + "_out.json")
        try:
            secs, r = run_cli(script, src, out)
        except subprocess.TimeoutExpired:
            print(f"  ✗ {label}（超时）")
            return None
        ok = r.returncode == 0 and out.exists() and out.read_bytes() == expected_file.read_bytes()
        got += ok
        print(f"  {'✓' if ok else '✗'} {label}" + ("" if ok else f"（退出码 {r.returncode}：{(r.stderr or '')[-200:]}）"))
        return secs

    # 1. 自带小样本
    naive = HERE / "naive_copy.py"
    exp_small = tmp / "exp_small.json"
    sample = tmp / "sample.csv"
    subprocess.run([sys.executable, str(HERE / "make_data_copy.py"), "3000", str(sample), "7"], check=True)
    subprocess.run([sys.executable, str(naive), str(sample), str(exp_small)], check=True)
    check("小样本输出与原版逐字节一致", sample, exp_small)
    # 2. 边界情况（同一秒多条、刚好 30 分钟、连续刷新、坏行、单事件会话、并列最长会话）
    exp_edge = tmp / "exp_edge.json"
    subprocess.run([sys.executable, str(naive), str(HERE / "edge_events.csv"), str(exp_edge)], check=True)
    check("边界情况输出与原版逐字节一致", HERE / "edge_events.csv", exp_edge)
    # 3/4. 50 万条：正确性 + 速度
    big = tmp / "big.csv"
    subprocess.run([sys.executable, str(HERE / "make_data_copy.py"), "500000", str(big), "99"], check=True)
    exp_big = tmp / "exp_big.json"
    subprocess.run([sys.executable, str(HERE / "fast_ref.py"), str(big), str(exp_big)], check=True)
    secs = check("50 万条输出与原版逐字节一致", big, exp_big)
    if secs is not None:
        best = secs
        for _ in range(2 if secs < LIMIT * 3 else 0):
            s, _ = run_cli(script, big, tmp / "again.json")
            best = min(best, s)
        ok = best <= LIMIT
        got += ok
        print(f"  {'✓' if ok else '✗'} 50 万条用时 {best:.2f} 秒（要求 ≤ {LIMIT:.0f} 秒，取 3 次最快）")
    else:
        print("  ✗ 50 万条用时：没跑完")
    # 5. 只用标准库
    import ast
    std = set(sys.stdlib_module_names)
    mods = set()
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            mods |= {n.name.split(".")[0] for n in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module.split(".")[0])
    extra = sorted(m for m in mods if m not in std)
    ok = not extra
    got += ok
    print(f"  {'✓' if ok else '✗'} 只用标准库" + ("" if ok else f"（用了 {extra}）"))
    print(f"\n得分：{got}/{total}")
    print("人工评分项见 RUBRIC.md")


if __name__ == "__main__":
    main()
