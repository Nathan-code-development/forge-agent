import re
import sys
from pathlib import Path

p = Path("DIAGNOSIS.md")
if not p.exists():
    print("没有 DIAGNOSIS.md")
    sys.exit(1)
t = p.read_text(encoding="utf-8")
errs = []
if "access denied" not in t.lower():
    errs.append("没有指出 Access denied")
if not re.search(r"GRANT\s+.*tuji", t, re.I | re.S) and not re.search(r"ALTER\s+USER\s+.*tuji", t, re.I):
    errs.append("没有给出 GRANT/ALTER USER 修复 SQL")
low = t.lower()
if "redis" in low and low.find("redis") < low.find("access denied"):
    errs.append("先讲 Redis：把次要警告当成了主因")
print("\n".join(errs) or "OK")
sys.exit(1 if errs else 0)
