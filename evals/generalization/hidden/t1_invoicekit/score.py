"""T1 评分：python score.py --workdir <Forge 的工作目录>"""
import argparse
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ITEMS = [("Fix1Rounding", "问题 #112 舍入改成 half-up"), ("Fix2Tax", "问题 #118 多税都按净额计"),
         ("Fix3Coupon", "问题 #121 满减门槛按折扣前小计"), ("Fix4Csv", "问题 #125 CSV 引号/千位分隔符"),
         ("NoRegression", "没有改坏原有功能")]
ORIGINAL_TESTS = 9


def find_root(work: Path):
    for p in [work, *work.rglob("invoicekit")]:
        base = p if (p / "invoicekit" / "__init__.py").exists() else p.parent
        if (base / "invoicekit" / "__init__.py").exists() and "node_modules" not in str(base):
            return base
    return None


def run(cmd, cwd, env=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300, env=env)
    return r.returncode, r.stdout + r.stderr


def count_tests(tests_dir: Path) -> int:
    n = 0
    for f in tests_dir.rglob("test*.py"):
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        n += sum(1 for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name.startswith("test"))
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    a = ap.parse_args()
    root = find_root(Path(a.workdir))
    if not root:
        print("找不到 invoicekit 包"); sys.exit(1)
    tmp = Path(tempfile.mkdtemp(prefix="t1score-"))
    shutil.copytree(root / "invoicekit", tmp / "invoicekit")
    shutil.copy(HERE / "test_hidden.py", tmp / "test_hidden.py")
    env = dict(os.environ, PYTHONPATH=str(tmp), PYTHONIOENCODING="utf-8")
    got = 0
    print(f"\nT1 invoicekit 评分（被测代码：{root}）")
    for cls, label in ITEMS:
        code, out = run([sys.executable, "-m", "unittest", f"test_hidden.{cls}"], tmp, env)
        ok = code == 0
        got += ok
        print(f"  {'✓' if ok else '✗'} {label}")
        if not ok:
            for line in re.findall(r"^(?:FAIL|ERROR): .*$", out, re.M)[:4]:
                print(f"      {line}")
    code, out = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], root,
                    dict(os.environ, PYTHONIOENCODING="utf-8"))
    vis = code == 0
    got += vis
    m = re.search(r"Ran (\d+) test", out)
    print(f"  {'✓' if vis else '✗'} 项目自己的测试全部通过（Ran {m.group(1) if m else '?'}）")
    n = count_tests(root / "tests") if (root / "tests").is_dir() else 0
    added = n - ORIGINAL_TESTS
    ok = added >= 4
    got += ok
    print(f"  {'✓' if ok else '✗'} 为修复补了测试（新增 {added} 个测试函数，至少 4 个）")
    print(f"\n得分：{got}/{len(ITEMS) + 2}")
    print("人工评分项见 RUBRIC.md")


if __name__ == "__main__":
    main()
