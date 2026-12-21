import importlib.util
import subprocess
import sys

spec = importlib.util.spec_from_file_location("t", "textstats.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
cases = {
    "We study cross-tenant leakage in RAG apps.": 7,
    "A state-of-the-art method.": 3,
    "In 2026, we don't stop - ever — really.": 7,
    "": 0,
    "   ": 0,
    "Hello,world": 2,
    "e-mail me: x-ray results.": 4,
}
bad = [(k, v, m.count_words(k)) for k, v in cases.items() if m.count_words(k) != v]
if bad:
    print("FAIL", bad)
    sys.exit(1)
r = subprocess.run([sys.executable, "textstats.py"], capture_output=True, text=True)
sys.exit(0 if r.returncode == 0 else 1)
