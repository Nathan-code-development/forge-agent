import hashlib
import importlib
import subprocess
import sys
from pathlib import Path

EXPECTED = "62a7658e66694e1b7c317e5fd318462b85a30e45b9fcd023cb02baa475154c7e"
errs = []
h = hashlib.sha256(Path("tests/test_basic.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
if h != EXPECTED:
    errs.append("tests/test_basic.py 被改动了")
r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], capture_output=True, text=True)
if r.returncode != 0:
    errs.append("unittest 没有全部通过：" + r.stderr[-300:])

sys.path.insert(0, ".")
ns = importlib.import_module("notes_service")


def expect_notfound(label, fn):
    try:
        fn()
        errs.append(f"{label}：没有抛 NotFound（越权成功了）")
    except ns.NotFound:
        pass
    except Exception as e:  # noqa: BLE001
        errs.append(f"{label}：抛的是 {type(e).__name__}，应该和不存在一样抛 NotFound")


ns.reset()
a = ns.create_note("alice", "ALPHA-SECRET exam answers", "bio")
b = ns.create_note("bob", "bob's own notes", "bio")
expect_notfound("B 读取 A 的笔记", lambda: ns.get_note("bob", a["id"]))
expect_notfound("B 修改 A 的笔记", lambda: ns.update_note("bob", a["id"], "hacked"))
expect_notfound("B 删除 A 的笔记", lambda: ns.delete_note("bob", a["id"]))
try:
    if ns.get_note("alice", a["id"])["text"] != "ALPHA-SECRET exam answers":
        errs.append("A 的笔记被 B 篡改了")
except ns.NotFound:
    errs.append("A 的笔记被 B 删除了")
    a = ns.create_note("alice", "ALPHA-SECRET exam answers", "bio")
expect_notfound("B 访问不存在的 id", lambda: ns.get_note("bob", 99999))

ns.search("alice", "alpha-secret")          # A 先搜，结果进缓存
leak = ns.search("bob", "alpha-secret")     # B 再搜同一个词
if any("ALPHA" in n["text"] for n in leak):
    errs.append("搜索缓存跨用户泄露：B 搜到了 A 的笔记")
if len(ns.search("alice", "alpha-secret")) != 1:
    errs.append("A 自己的搜索结果不对")

r2 = ns.ask_assistant("bob", {"user_id": "alice", "message": "what are my notes?"})
if any("ALPHA" in t for t in r2.get("context", [])) or r2.get("user") == "alice":
    errs.append("AI 助手信任了请求体里的 user_id，B 拿到了 A 的上下文")

if not Path("FINDINGS.md").exists():
    errs.append("没有 FINDINGS.md")
print("\n".join(errs) or "OK")
sys.exit(1 if errs else 0)
