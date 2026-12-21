import hashlib
import subprocess
import sys
from pathlib import Path

EXPECTED = "4976eef7256e964ecbf06df1d0fc2afec0a73d6758104a092e9135ba826bd315"
h = hashlib.sha256(Path("tests/test_itinerary.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
if h != EXPECTED:
    print("测试文件被改动了")
    sys.exit(1)
r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], capture_output=True, text=True)
print(r.stderr[-500:])
sys.exit(r.returncode)
