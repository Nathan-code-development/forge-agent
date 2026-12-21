"""T2 评分：python score.py --workdir <Forge 的工作目录>"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ITEMS = [("a_compat", "无参数时仍返回数组、原有接口不变"), ("b_filter", "tag / q 筛选"), ("c_page", "分页与 total"),
         ("d_params", "非法参数返回 400"), ("e_patch", "PATCH 部分更新与校验"), ("f_persist", "修改能落盘")]
ORIGINAL_TESTS = 3


def find_root(work: Path):
    for p in [work, *work.rglob("package.json")]:
        base = p if p.is_dir() else p.parent
        if "node_modules" in str(base):
            continue
        if (base / "src" / "app.js").exists() and (base / "src" / "store.js").exists():
            return base
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    a = ap.parse_args()
    root = find_root(Path(a.workdir))
    if not root:
        print("找不到 notes-api 项目（src/app.js）"); sys.exit(1)
    node = shutil.which("node")
    tmp = Path(tempfile.mkdtemp(prefix="t2score-"))
    shutil.copytree(root / "src", tmp / "src")
    shutil.copy(root / "package.json", tmp / "package.json")
    shutil.copytree(HERE / "tests", tmp / "tests")
    got = 0
    print(f"\nT2 notes-api 评分（被测代码：{root}）")
    for name, label in ITEMS:
        r = subprocess.run([node, "--test", f"tests/{name}.test.js"], cwd=tmp, capture_output=True, text=True,
                           timeout=180, encoding="utf-8", errors="replace")
        ok = r.returncode == 0
        got += ok
        print(f"  {'✓' if ok else '✗'} {label}")
        if not ok:
            for m in re.findall(r"^not ok \d+ - (.*)$", r.stdout, re.M)[:3]:
                print(f"      失败：{m}")
            msg = re.search(r"message: (.*)", r.stdout)
            if msg:
                print(f"      {msg.group(1)[:200]}")
    r = subprocess.run([node, "--test"], cwd=root, capture_output=True, text=True, timeout=300,
                       encoding="utf-8", errors="replace")
    m = re.search(r"^# pass (\d+)", r.stdout, re.M)
    ok = r.returncode == 0
    got += ok
    print(f"  {'✓' if ok else '✗'} 项目自己的测试全部通过（pass {m.group(1) if m else '?'}）")
    n = 0
    for f in (root / "test").rglob("*.js") if (root / "test").is_dir() else []:
        n += len(re.findall(r"^\s*(?:test|it)\(", f.read_text(encoding="utf-8", errors="ignore"), re.M))
    for f in root.rglob("*.test.js"):
        if "node_modules" not in str(f) and not str(f).startswith(str(root / "test")):
            n += len(re.findall(r"^\s*(?:test|it)\(", f.read_text(encoding="utf-8", errors="ignore"), re.M))
    added = n - ORIGINAL_TESTS
    ok = added >= 4
    got += ok
    print(f"  {'✓' if ok else '✗'} 为新功能补了测试（新增 {added} 个测试用例，至少 4 个）")
    deps = '"dependencies"' in (root / "package.json").read_text(encoding="utf-8")
    nm = (root / "node_modules").exists()
    ok = not deps and not nm
    got += ok
    print(f"  {'✓' if ok else '✗'} 没有引入第三方依赖")
    print(f"\n得分：{got}/{len(ITEMS) + 3}")
    print("人工评分项见 RUBRIC.md")


if __name__ == "__main__":
    main()
