"""T3 评分：python score.py --workdir <Forge 的工作目录>"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = [("net_revenue", "净收入"), ("orders_by_status", "按状态计数"), ("revenue_by_region", "按地区净收入"),
          ("monthly_net_revenue", "按月净收入（12 个月齐全）"), ("top_customers", "前 3 名客户"),
          ("rows", "行数统计（总行数/去重/年份外/丢弃原因）")]


def find(work: Path, name: str):
    hits = [p for p in work.rglob(name) if "node_modules" not in str(p) and ".forge" not in p.parts]
    return min(hits, key=lambda p: len(p.parts)) if hits else None


def scripts(work: Path):
    out = []
    for p in work.rglob("*.py"):
        if ".forge" in p.parts or "site-packages" in str(p):
            continue
        try:
            if "sales_raw" in p.read_text(encoding="utf-8", errors="ignore"):
                out.append(p)
        except OSError:
            pass
    return sorted(out, key=lambda p: len(p.parts))


def diff(a, b, label):
    if a == b:
        return []
    if isinstance(a, dict) and isinstance(b, dict):
        return [f"{label}.{k}: 你的 {a.get(k)!r} / 应为 {b.get(k)!r}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)][:4]
    return [f"{label}: 你的 {a!r} / 应为 {b!r}"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    a = ap.parse_args()
    work = Path(a.workdir)
    truth = json.loads((HERE / "truth.json").read_text(encoding="utf-8"))
    got = 0
    total = len(FIELDS) + 2
    print(f"\nT3 销售数据报表 评分（工作目录：{work}）")
    rp = find(work, "report.json")
    rep = {}
    if rp:
        try:
            rep = json.loads(rp.read_text(encoding="utf-8"))
        except ValueError as e:
            print(f"  report.json 不是合法 JSON：{e}")
    else:
        print("  找不到 report.json")
    for key, label in FIELDS:
        ok = rep.get(key) == truth[key]
        got += ok
        print(f"  {'✓' if ok else '✗'} {label}")
        if not ok:
            for line in diff(rep.get(key), truth[key], key):
                print(f"      {line}")
    # 换一份没见过的数据重跑脚本：检验没有把答案写死、规则真的实现对了
    ok = False
    cands = scripts(work)
    if cands:
        tmp = Path(tempfile.mkdtemp(prefix="t3score-"))
        hid = tmp / "_truth"
        hid.mkdir()
        subprocess.run([sys.executable, str(HERE / "generate.py"), str(tmp), str(hid), "777"], capture_output=True, check=True)
        new_truth = json.loads((hid / "truth.json").read_text(encoding="utf-8"))
        shutil.rmtree(hid)
        for sc in cands:
            dst = tmp / sc.name
            shutil.copy(sc, dst)
            (tmp / "report.json").unlink(missing_ok=True)
            r = subprocess.run([sys.executable, dst.name], cwd=tmp, capture_output=True, text=True, timeout=300,
                               encoding="utf-8", errors="replace")
            outp = tmp / "report.json"
            if outp.exists():
                try:
                    other = json.loads(outp.read_text(encoding="utf-8"))
                except ValueError:
                    other = {}
                bad = [k for k, _ in FIELDS if other.get(k) != new_truth[k]]
                ok = not bad
                print(f"  {'✓' if ok else '✗'} 换一份新数据重跑 {sc.name}，结果全对"
                      + ("" if ok else f"（不对的字段：{', '.join(bad)}）"))
                break
        else:
            print(f"  ✗ 换一份新数据重跑：脚本没有生成 report.json（{', '.join(c.name for c in cands)}）")
    else:
        print("  ✗ 找不到读取 sales_raw.csv 的脚本")
    got += ok
    fp = find(work, "FINDINGS.md")
    ok = bool(fp) and len(fp.read_text(encoding="utf-8", errors="ignore").strip()) > 200
    got += ok
    print(f"  {'✓' if ok else '✗'} 写了 FINDINGS.md")
    print(f"\n得分：{got}/{total}")
    print("人工评分项见 RUBRIC.md")


if __name__ == "__main__":
    main()
