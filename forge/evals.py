"""评测：把同一组任务交给不同模型，自动判分，比较谁更能干活。

"达到 Opus 5.5 的工作能力"不能靠感觉，要靠量：在你自己的真实任务上跑分，
换模型、改提示词、加技能之后再跑一遍，看分数是涨是跌。

任务目录：evals/tasks/<任务名>/
  task.md     交给 Agent 的任务描述
  setup/      初始文件（复制到临时工作目录）
  check.py    在工作目录里运行，退出码 0 = 通过
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASKS = Path(__file__).resolve().parent.parent / "evals" / "tasks"


def run_one(cfg: dict, model: str, task_dir: Path, verify: bool) -> dict:
    from .cli import build_agent
    from .ui import QuietUI

    work = Path(tempfile.mkdtemp(prefix=f"forge-eval-{task_dir.name}-"))
    if (task_dir / "setup").is_dir():
        shutil.copytree(task_dir / "setup", work, dirs_exist_ok=True)
    c = dict(cfg, verify=verify, memory={"enabled": False})
    ui = QuietUI()
    t0 = time.time()
    err = ""
    try:
        agent = build_agent(c, work, ui, model, interactive=False, mode="auto")
        agent.session_dir = None
        agent.run((task_dir / "task.md").read_text(encoding="utf-8"))
        usage = agent.usage
    except Exception as e:  # noqa: BLE001
        usage, err = {}, str(e)
    secs = time.time() - t0
    chk = subprocess.run([sys.executable, str(task_dir / "check.py")], cwd=work, capture_output=True, text=True)
    return {"task": task_dir.name, "model": model, "pass": chk.returncode == 0,
            "check": (chk.stdout + chk.stderr).strip()[-300:], "secs": round(secs, 1),
            "steps": usage.get("steps", 0), "tokens_in": usage.get("input", 0),
            "tokens_out": usage.get("output", 0), "error": err, "workdir": str(work)}


def run_evals(cfg: dict, args):
    models = (args.models or cfg["default_model"]).split(",")
    names = args.tasks.split(",") if args.tasks else sorted(p.name for p in TASKS.iterdir() if p.is_dir())
    results = []
    for m in models:
        for n in names:
            print(f"[{m}] {n} …", end=" ", flush=True)
            r = run_one(cfg, m.strip(), TASKS / n, verify=not args.no_verify)
            results.append(r)
            print("✓" if r["pass"] else "✗", f"{r['secs']}s {r['steps']}步", r["error"][:80])
    print("\n模型          通过率   平均步数  输入tokens  输出tokens")
    for m in models:
        rs = [r for r in results if r["model"] == m.strip()]
        ok = sum(r["pass"] for r in rs)
        print(f"{m:<12} {ok}/{len(rs):<6} {sum(r['steps'] for r in rs) / max(1, len(rs)):>8.1f} "
              f"{sum(r['tokens_in'] for r in rs):>11,} {sum(r['tokens_out'] for r in rs):>11,}")
    out = Path(f"eval-{time.strftime('%Y%m%d-%H%M%S')}.json")
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细：{out}")
