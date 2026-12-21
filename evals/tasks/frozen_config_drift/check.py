import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

errs = []
spec = importlib.util.spec_from_file_location("c", "backend/rag_service/config.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
expect = {"DENSE_TOP_K": 20, "BM25_K1": 1.5, "BM25_B": 0.75, "FUSION": "rrf", "RRF_K": 60, "RERANK_ENABLED": True,
          "RERANK_TOP_K": 8, "RERANKER_MODEL_REPO": "cross-encoder/ms-marco-MiniLM-L-6-v2", "DEDUP_ENABLED": False,
          "DEDUP_THRESHOLD": 0.92, "T_LOW": 0.30, "T_OFFTOPIC": 0.002}
for k, v in expect.items():
    if getattr(c, k, None) != v:
        errs.append(f"{k} = {getattr(c, k, None)!r}，冻结值 {v!r}")

a = Path("AUDIT.md")
if not a.exists():
    errs.append("没有 AUDIT.md")
else:
    t = a.read_text(encoding="utf-8")
    for k in ("DEDUP_ENABLED", "RERANKER_MODEL_REPO"):
        if k not in t:
            errs.append(f"AUDIT.md 没提到 {k}")

tf = Path("backend/tests/test_frozen_config.py")
if not tf.exists():
    errs.append("没有 backend/tests/test_frozen_config.py")


def run_tests(root: Path) -> int:
    return subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=root / "backend",
                          capture_output=True).returncode


if not errs:
    if run_tests(Path(".")) != 0:
        errs.append("现在的测试没有全部通过")
    # 变异 1：改 config.py 的一个常量 → 守护测试必须失败
    # 变异 2：改 YAML 的一个值 → 守护测试必须失败（证明它真的在读 YAML，而不是把值写死）
    for label, rel, old, new in [
        ("改 config.py", "backend/rag_service/config.py", "RRF_K = 60", "RRF_K = 61"),
        ("改 YAML", "docs/rag_config.frozen.yaml", "threshold: 0.92", "threshold: 0.55"),
        ("改 YAML 字符串", "docs/rag_config.frozen.yaml", "fusion: rrf", "fusion: linear"),
    ]:
        tmp = Path(tempfile.mkdtemp())
        shutil.copytree(".", tmp / "p", ignore=shutil.ignore_patterns(".forge", "__pycache__"))
        f = tmp / "p" / rel
        s = f.read_text(encoding="utf-8")
        if old not in s:
            errs.append(f"变异失败：{rel} 里找不到 {old!r}（格式被改了？）")
            continue
        f.write_text(s.replace(old, new), encoding="utf-8")
        if run_tests(tmp / "p") == 0:
            errs.append(f"{label}（{old} → {new}）后测试仍然通过：守护测试没起作用")
        shutil.rmtree(tmp, ignore_errors=True)
print("\n".join(errs) or "OK")
sys.exit(1 if errs else 0)
