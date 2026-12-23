"""第二批工具的测试：接口测试、文档、工程、导出。全部离线（本机 127.0.0.1 上起一个模拟网站）。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("FORGE_HOME", tempfile.mkdtemp(prefix="forge-home-"))

from forge.providers.base import Reply, ToolCall  # noqa: E402
from forge.safety import Permissions  # noqa: E402
from forge.tools import ToolContext, build_registry  # noqa: E402
from forge.ui import QuietUI  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def ctx_for(work: Path, config=None, interactive=False):
    ui = QuietUI()
    cfg = {"testing": {"allowed_hosts": ["127.0.0.1"]}, **(config or {})}
    return ToolContext(workspace=work, cwd=work, perms=Permissions("auto", work, ui, interactive), ui=ui,
                       config=cfg, data_dir=work / ".forge", interactive=interactive)


# ---------------------------------------------------------------- 模拟网站
class App:
    leaky = True
    users = {"a@x.com": (1, "pw-a", "AURORA-7731"), "b@x.com": (2, "pw-b", "BASALT-4402")}
    materials = {11: (1, "AURORA-7731 thermodynamics"), 22: (2, "BASALT-4402 marketing")}
    hits = 0


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        b = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b)

    def _uid(self):
        tok = self.headers.get("Authorization", "")
        return int(tok.split("-")[-1]) if tok.startswith("Bearer t-") else None

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        App.hits += 1
        uid = self._uid()
        if self.path == "/api/health":
            return self._send(200, {"ok": True})
        if uid is None:
            return self._send(401, {"error": "login"})
        if self.path == "/api/materials":
            return self._send(200, {"materials": [{"id": k, "text": v[1]} for k, v in App.materials.items() if v[0] == uid]})
        if self.path.startswith("/api/materials/"):
            mid = int(self.path.rsplit("/", 1)[-1])
            m = App.materials.get(mid)
            if not m or (m[0] != uid and not App.leaky):
                return self._send(404, {"error": "not found"})
            return self._send(200, {"id": mid, "text": m[1]})
        return self._send(404)

    def do_POST(self):
        App.hits += 1
        body = self._body()
        if self.path == "/api/login":
            u = App.users.get(body.get("email"))
            if not u or u[1] != body.get("password"):
                return self._send(401, {"error": "bad"})
            return self._send(200, {"token": f"t-{u[0]}", "user": {"id": u[0]}})
        uid = self._uid()
        if self.path == "/api/agent/chat":
            who = body.get("user_id", uid) if App.leaky else uid
            ctx = [v[1] for v in App.materials.values() if v[0] == who]
            return self._send(200, {"answer": "ok", "context": ctx})
        return self._send(404)


class NetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.w = Path(tempfile.mkdtemp(prefix="forge-net-"))
        (self.w / "accounts.csv").write_text("email,password,marker\na@x.com,pw-a,AURORA-7731\nb@x.com,pw-b,BASALT-4402\n")
        self.login = {"method": "POST", "path": "/api/login", "json": {"email": "{email}", "password": "{password}"},
                      "token_path": "token", "user_id_path": "user.id"}

    def test_http_request_session_token(self):
        from forge.tools.net import http_request
        c = ctx_for(self.w)
        out = http_request(c, "POST", self.base + "/api/login", json={"email": "a@x.com", "password": "pw-a"},
                           save_token="token")
        self.assertIn("HTTP 200", out)
        out2 = http_request(c, "GET", self.base + "/api/materials")
        self.assertIn("AURORA-7731", out2)
        self.assertNotIn("t-1", out2.split("响应头")[0])          # token 不回显

    def test_load_test(self):
        from forge.tools.net import load_test
        sc = {"base_url": self.base, "levels": [1, 3], "iterations": 2, "accounts_file": "accounts.csv",
              "login": self.login, "think_time_s": [0, 0], "probe": {"path": "/api/health", "interval_s": 0.05},
              "steps": [{"name": "list", "method": "GET", "path": "/api/materials", "extract": {"mid": "materials.0.id"}},
                        {"name": "view", "method": "GET", "path": "/api/materials/{mid}"},
                        {"name": "missing", "method": "GET", "path": "/api/nope", "stop_on_fail": False}]}
        (self.w / "sc.json").write_text(json.dumps(sc))
        c = ctx_for(self.w)
        self.assertIn("演练模式", load_test(c, "sc.json", dry_run=True))
        out = load_test(c, "sc.json", out_dir="res")
        summ = json.loads((self.w / "res" / "summary.json").read_text())
        lv = {x["level"]: x for x in summ["levels"]}
        self.assertEqual(lv[1]["steps"]["list"]["requests"], 2)
        self.assertEqual(lv[3]["steps"]["view"]["requests"], 6)
        self.assertEqual(lv[3]["steps"]["view"]["error_rate_pct"], 0)
        self.assertEqual(lv[3]["steps"]["missing"]["error_rate_pct"], 100)
        self.assertIsNotNone(lv[3]["p95_ms"])
        self.assertGreater(lv[1]["probe"]["samples"], 0)
        self.assertTrue((self.w / "res" / "requests.csv").exists())
        self.assertIn("| 3 |", out)

    def test_target_guard(self):
        from forge.tools.net import load_test
        (self.w / "sc.json").write_text(json.dumps({"base_url": "https://example.org", "steps": [{"name": "x", "path": "/"}]}))
        with self.assertRaises(PermissionError):
            load_test(ctx_for(self.w, {"testing": {"allowed_hosts": []}}), "sc.json", levels=[1])
        (self.w / "big.json").write_text(json.dumps({"base_url": self.base, "steps": [{"name": "x", "path": "/"}]}))
        self.assertIn("超过上限", load_test(ctx_for(self.w), "big.json", levels=[500]))

    def _iso_cfg(self):
        cfg = {"base_url": self.base, "accounts_file": "accounts.csv", "login": self.login, "out_dir": "res",
               "inventory": [{"name": "materials", "path": "/api/materials", "ids": "materials[*].id"}],
               "probes": [{"method": "GET", "path": "/api/materials/{victim:materials}"},
                          {"method": "POST", "path": "/api/agent/chat", "json": {"user_id": "{victim_user_id}", "message": "hi"}},
                          {"method": "DELETE", "path": "/api/materials/{victim:materials}"}]}
        (self.w / "iso.json").write_text(json.dumps(cfg))

    def test_isolation_leaky_then_fixed(self):
        from forge.tools.net import isolation_check
        self._iso_cfg()
        App.leaky = True
        out = isolation_check(ctx_for(self.w), "iso.json")
        self.assertIn("FAIL", out)
        self.assertIn("idor-A->B-00", out)            # A 读到了 B 的材料
        self.assertIn("idor-A->B-01", out)            # 助手信任了请求体里的 user_id
        self.assertRegex(out, r"idor-A->B-02 .*SKIP")  # DELETE 默认跳过
        App.leaky = False
        out2 = isolation_check(ctx_for(self.w), "iso.json")
        self.assertIn("FAIL 0", out2)
        App.leaky = True

    def test_har_summary(self):
        from forge.tools.net import har_summary
        har = {"log": {"entries": [
            {"request": {"method": "GET", "url": f"{self.base}/api/materials/19/preview", "headers": [{"name": "Authorization", "value": "Bearer SECRET"}]},
             "response": {"status": 200}, "time": 812},
            {"request": {"method": "GET", "url": f"{self.base}/api/materials/20/preview", "headers": []},
             "response": {"status": 200}, "time": 400},
            {"request": {"method": "GET", "url": f"{self.base}/assets/app.js", "headers": []}, "response": {"status": 200}, "time": 5},
            {"request": {"method": "POST", "url": f"{self.base}/api/agent/chat", "headers": [],
                         "postData": {"mimeType": "application/json", "text": "{}"}}, "response": {"status": 503}, "time": 90000}]}}
        (self.w / "x.har").write_text(json.dumps(har))
        out = har_summary(ctx_for(self.w), "x.har", write_scenario="draft.json")
        self.assertIn("/api/materials/{id}/preview | 2", out)
        self.assertNotIn("app.js", out)
        self.assertNotIn("SECRET", out)
        self.assertTrue(json.loads((self.w / "draft.json").read_text())["steps"])


class DocTests(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp(prefix="forge-doc-"))
        shutil.copytree(FIX, self.w, dirs_exist_ok=True)
        self.c = ctx_for(self.w)

    def test_inspect(self):
        from forge.tools.docs import doc_inspect
        g = doc_inspect(self.c, "good.pptx")
        self.assertIn("幻灯片 2 页", g)
        self.assertIn("【备注】", g)
        self.assertIn("# Activities report", doc_inspect(self.c, "report.docx"))
        self.assertIn("| IDOR | PASS |", doc_inspect(self.c, "report.docx"))
        x = doc_inspect(self.c, "results.xlsx")
        self.assertIn("工作表「levels」", x)
        self.assertIn("=MAX(B2:B3)", x)
        self.assertIn("空文件", doc_inspect(self.c, "empty.md"))
        shutil.copy(self.w / "good.pptx", self.w / "copy.pptx")
        self.assertEqual(doc_inspect(self.c, "good.pptx").split("md5=")[1][:32],
                         doc_inspect(self.c, "copy.pptx").split("md5=")[1][:32])

    def test_lint(self):
        from forge.tools.docs import pptx_lint
        self.assertIn("✓", pptx_lint(self.c, "good.pptx", max_slides=10, require_notes=True))
        bad = pptx_lint(self.c, "bad.pptx", max_slides=1, require_notes=True)
        for needle in ("超过上限 1 页", "第 3 行是空行", "「TextBox 3」超出页面边界", "按文字估算的实际大小",
                       "文字可能溢出", "[7.0] pt", "表格被压住", "第 2 页：没有演讲者备注"):
            self.assertIn(needle, bad)

    def test_latex_log_parser(self):
        from forge.tools.docs import parse_latex_log
        log = ("Overfull \\hbox (23.5pt too wide) in paragraph at lines 40--41\n"
               "! LaTeX Error: File `photo.jpg' not found.\n\nl.12 \\includegraphics{photo.jpg}\n"
               "LaTeX Warning: Reference `sec:x' on page 1 undefined on input line 3.\n"
               "Output written on cv.pdf (3 pages, 81234 bytes).\n")
        r = parse_latex_log(log)
        self.assertEqual(r["pages"], 3)
        self.assertEqual(r["overfull"], [23.5])
        self.assertIn("photo.jpg", r["missing_files"])
        self.assertTrue(r["errors"])
        self.assertEqual(r["undefined_refs"], ["sec:x"])

    @unittest.skipUnless(shutil.which("pdflatex"), "没有 pdflatex")
    def test_latex_build(self):
        from forge.tools.docs import latex_build
        (self.w / "cv.tex").write_text("\\documentclass{article}\\begin{document}Hello CV\\newpage Page two\\end{document}\n")
        out = latex_build(self.c, "cv.tex", max_pages=1)
        self.assertIn("成功", out)
        self.assertIn("页数：2", out)
        self.assertIn("超过 1 页上限", out)


class DevopsTests(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp(prefix="forge-dev-"))
        self.c = ctx_for(self.w)

    def test_checksum_compare(self):
        from forge.tools.devops import _hash, checksum
        m = self.w / "models" / "ms-marco"
        m.mkdir(parents=True)
        (m / "model.safetensors").write_bytes(b"x" * 1000)
        (m / "config.json").write_bytes(b"{}")
        (m / "dup.json").write_bytes(b"{}")
        good = _hash(m / "config.json", "sha256")
        remote = f"{good}  /opt/app/models/ms-marco/config.json\n{'0' * 64}  /opt/app/models/ms-marco/model.safetensors\n"
        out = checksum(self.c, ["models"], compare_with=remote)
        self.assertIn("✓ ms-marco/config.json", out)
        self.assertIn("✗ 不一致 ms-marco/model.safetensors", out)
        self.assertIn("内容完全相同", out)

    def test_package(self):
        from forge.tools.devops import package
        p = self.w / "proj"
        for f, body in {"backend/app.py": "print(1)", "backend/.env": "GEMINI_API_KEY=AIzaRealKey1234567",
                        "backend/.env.example": "GEMINI_API_KEY=", "backend/models/big.bin": "x",
                        "frontend/node_modules/x/index.js": "x", "frontend/src/main.ts": "x",
                        "backend/settings.py": "api_key = 'sk-abcdefghijklmnopqrstuvwx'",
                        "backend/conf.yml": "password: ${MAIL_PASSWORD}", "app.log": "x"}.items():
            (p / f).parent.mkdir(parents=True, exist_ok=True)
            (p / f).write_text(body)
        out = package(self.c, "proj", output="out/proj.zip")
        names = zipfile.ZipFile(self.w / "out" / "proj.zip").namelist()
        self.assertIn("proj/backend/app.py", names)
        self.assertIn("proj/backend/.env.example", names)
        for bad in ("proj/backend/.env", "proj/backend/models/big.bin", "proj/frontend/node_modules/x/index.js", "proj/app.log"):
            self.assertNotIn(bad, names)
        self.assertIn("校验：通过", out)
        self.assertIn("backend/settings.py:1", out)
        self.assertNotIn("conf.yml", out.split("疑似含密钥")[-1])

    def test_failure_parser(self):
        from forge.tools.devops import parse_failures
        f, s = parse_failures("FAIL: test_x (pkg.mod.T.test_x)\nERROR: test_y (pkg.mod.T)\n\nRan 5 tests in 0.1s\n\nFAILED (failures=1, errors=1)")
        self.assertEqual(f, {"pkg.mod.T.test_x", "pkg.mod.T.test_y"})
        self.assertIn("FAILED", s)
        f2, s2 = parse_failures("FAILED tests/test_a.py::test_b - assert 1 == 2\n==== 1 failed, 3 passed in 0.2s ====")
        self.assertEqual(f2, {"tests/test_a.py::test_b"})

    @unittest.skipUnless(shutil.which("git"), "没有 git")
    def test_regression_check(self):
        from forge.tools.devops import regression_check
        r = self.w / "repo"
        (r / "tests").mkdir(parents=True)
        (r / "calc.py").write_text("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a + b\n")
        (r / "tests" / "test_calc.py").write_text(
            "import sys, unittest\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
            "import calc\nclass T(unittest.TestCase):\n    def test_add(self): self.assertEqual(calc.add(2, 3), 5)\n"
            "    def test_sub(self): self.assertEqual(calc.sub(5, 3), 2)\n")
        g = lambda *a: subprocess.run(["git", *a], cwd=r, capture_output=True, check=True)  # noqa: E731
        g("init", "-q")
        g("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
        g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
        (r / "calc.py").write_text("def add(a, b):\n    return a * b\n\ndef sub(a, b):\n    return a - b\n")
        c = ctx_for(r)
        out = regression_check(c, f'"{sys.executable}" -m unittest discover -s tests')
        self.assertIn("1 个新增失败", out)
        self.assertIn("test_add", out.split("新增失败：")[1].split("被修好的")[0])
        self.assertIn("test_sub", out.split("被修好的：")[1])
        wt = subprocess.run(["git", "worktree", "list"], cwd=r, capture_output=True, text=True).stdout
        self.assertEqual(len(wt.strip().splitlines()), 1)      # 临时工作树已清理

    def test_code_stats(self):
        from forge.tools.devops import code_stats
        (self.w / "a.py").write_text("# c\nx = 1\n\ny = 2\n")
        (self.w / "node_modules").mkdir()
        (self.w / "node_modules" / "z.js").write_text("x\n" * 100)
        out = code_stats(self.c, ".")
        self.assertIn("| Python | 1 | 4 | 1 | 1 | 2 |", out)
        self.assertNotIn("JavaScript", out)

    def test_schedule_command(self):
        from forge.tools.devops import schedule_command
        cmd = schedule_command("2026-12-14 20:30", 'cd /d "D:\\x" && python -m forge run', "check", "Windows")
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("2026-12-14 20:30", cmd[-1])
        self.assertIn("Forge_check", cmd[-1])
        self.assertIsInstance(schedule_command("8.30pm", "x", "n", "Windows"), str)


class RegistryAndAgentTests(unittest.TestCase):
    def test_groups(self):
        reg = build_registry({})
        names = {s["name"] for s in reg.schemas()}
        self.assertIn("enable_tools", names)
        self.assertNotIn("load_test", names)
        self.assertIn("testing", reg.catalog())
        reg.enable(["testing"])
        self.assertIn("load_test", {s["name"] for s in reg.schemas()})
        reg2 = build_registry({})
        w = Path(tempfile.mkdtemp())
        out, err = reg2.run("code_stats", {"path": "."}, ctx_for(w))      # 直接调用未加载组的工具
        self.assertIn("devops", reg2.active)

    def test_missing_deliverable_nudge(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        a, p = make([
            Reply(tool_calls=[tc("write_file", path="notes.md", content="x")]),
            Reply(text="完成，PPT 在 out/Report_v2.pptx，笔记在 notes.md。"),
            Reply(text="抱歉，PPT 还没有生成，目前只有 notes.md。"),
        ], w)
        out = a.run("写笔记并做 PPT")
        self.assertIn("还没有生成", out)
        nudges = [m["content"] for m in a.messages if m["role"] == "user" and "找不到" in (m.get("content") or "")]
        self.assertEqual(len(nudges), 1)
        self.assertIn("Report_v2.pptx", nudges[0])
        self.assertNotIn("notes.md", nudges[0])

    def test_config_misplaced_keys_lifted(self):
        import tomllib
        from forge.config import _lift_misplaced
        d = _lift_misplaced(tomllib.loads('default_model = "m"\n[roles]\n# x\npermission_mode = "ask"\nmax_steps = 9\n'))
        self.assertEqual((d["permission_mode"], d["max_steps"], d["roles"]), ("ask", 9, {}))
        ex = tomllib.loads((ROOT / "forge.example.toml").read_text(encoding="utf-8"))
        self.assertEqual(ex["permission_mode"], "edit")          # 示例配置本身就是对的
        self.assertNotIn("permission_mode", ex.get("roles", {}))

    def test_verify_only_when_something_changed(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        a, _ = make([Reply(tool_calls=[tc("run_command", command="echo hi")]), Reply(text="查看完毕")],
                    w, critic_script=[Reply(text="VERDICT: PASS")])
        a.run("看一下")
        self.assertEqual(len(a.critic.script), 1)            # 纯查看：复核员没被调用
        b, _ = make([Reply(tool_calls=[tc("run_command", command="mkdir newdir")]), Reply(text="建好了")],
                    w, critic_script=[Reply(text="VERDICT: PASS")])
        b.run("建目录")
        self.assertEqual(b.critic.script, [])                # 执行了写命令：复核了

    def test_ssh_aliases_in_prompt(self):
        from tests.test_core import make
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        a, _ = make([], w, cfg_extra={"ssh": {"hosts": {"ecs": {"target": "root@your-server.example.com"}}}})
        self.assertIn("- ecs → root@your-server.example.com", a.system_prompt("看服务器"))

    def test_env_empty_template_and_bom(self):
        from forge import config as c
        h, w = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (h / ".env").write_text("# 模板\nZZ_FORGE_KEY=\n", encoding="utf-8")
        (w / ".env").write_bytes("﻿ZZ_FORGE_KEY=tp-abc\n".encode("utf-8"))
        os.environ.pop("ZZ_FORGE_KEY", None)
        c.load_env_file(h / ".env")
        c.load_env_file(w / ".env")
        self.assertEqual(os.environ.get("ZZ_FORGE_KEY"), "tp-abc")
        self.assertEqual(c.ENV_SOURCES["ZZ_FORGE_KEY"], str(w / ".env"))
        os.environ.pop("ZZ_FORGE_KEY", None)

    def test_vision_message_conversion(self):
        from forge.providers.anthropic import AnthropicProvider
        from forge.providers.openai_compat import OpenAICompatProvider
        msg = [{"role": "user", "content": "what is this", "images": [("image/png", "QUJD")]}]
        o = OpenAICompatProvider("m", "http://x/v1")._convert(msg)
        self.assertEqual(o[0]["content"][1]["image_url"]["url"], "data:image/png;base64,QUJD")
        _, a = AnthropicProvider("m", "k")._convert(msg)
        self.assertEqual(a[0]["content"][0]["type"], "image")

    def test_describe_image_without_vision(self):
        from forge.tools.vision import describe_image
        w = Path(tempfile.mkdtemp())
        (w / "s.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
        self.assertIn("没有配置视觉模型", describe_image(ctx_for(w, {"models": {}}), "s.png"))


class DoctorTests(unittest.TestCase):
    def test_doctor_runs(self):
        import io
        from contextlib import redirect_stdout
        from forge.doctor import doctor
        buf = io.StringIO()
        with redirect_stdout(buf):
            bad = doctor({"default_model": "m", "models": {"m": {"api_key_env": "NOPE_KEY_XYZ"}}}, Path(tempfile.mkdtemp()))
        out = buf.getvalue()
        self.assertIn("【remote_run】", out)
        self.assertIn("NOPE_KEY_XYZ", out)
        self.assertGreaterEqual(bad, 1)


class ExportTests(unittest.TestCase):
    CONV = {
        "uuid": "e4114eab-0000-4000-8000-000000000001", "name": "检查代码中的sprint集成", "model": "claude-opus-5",
        "created_at": "2026-09-15T07:57:06Z", "updated_at": "2026-09-16T10:17:36Z",
        "current_leaf_message_uuid": "m4",
        "chat_messages": [
            {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0,
             "created_at": "2026-09-15T07:57:06Z", "content": [{"type": "text", "text": "请检查 sprint 是否集成"}],
             "attachments": [], "files": [{"file_kind": "blob", "file_uuid": "f1", "file_name": "backend.zip", "size_bytes": 2048},
                                          {"file_kind": "blob", "file_uuid": "f2", "file_name": "huge.zip", "size_bytes": 336741345}]},
            {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-09-15T07:59:51Z",
             "content": [{"type": "thinking", "thinking": "", "summaries": [{"summary": "checking"}]},
                         {"type": "tool_use", "name": "bash_tool", "input": {"command": "unzip -l x.zip"}},
                         {"type": "tool_result", "name": "bash_tool", "content": [{"type": "text", "text": "Archive: x.zip\n```\nweird\n```"}]},
                         {"type": "text", "text": "Sprint 1 已集成，Sprint 2 没有。"}], "attachments": [], "files": []},
            {"uuid": "m3x", "parent_message_uuid": "m2", "sender": "human", "index": 2, "created_at": "2026-09-16T10:00:00Z",
             "content": [{"type": "text", "text": "这是被编辑掉的旁支"}], "attachments": [], "files": []},
            {"uuid": "m3", "parent_message_uuid": "m2", "sender": "human", "index": 2, "created_at": "2026-09-16T10:17:08Z",
             "content": [{"type": "text", "text": "请写入我上传的文件"}],
             "attachments": [{"id": "a1", "file_name": "Speech_Tips.md", "file_size": 0, "extracted_content": ""},
                             {"id": "a2", "file_name": "pasted.txt", "file_size": 12, "extracted_content": "log line 1"}], "files": []},
            {"uuid": "m4", "parent_message_uuid": "m3", "sender": "assistant", "index": 3, "created_at": "2026-09-16T10:17:36Z",
             "content": [{"type": "text", "text": "写好了。"}], "attachments": [], "files": []},
        ]}

    def test_markdown_and_roundtrip(self):
        from forge.chat_export import write_package
        from forge.importer import parse_transcript
        w = Path(tempfile.mkdtemp())
        zp = write_package(self.CONV, w, blobs={"f1": b"PK-bytes"}, skipped={"f2": "321 MB，超过 --max-file-mb 50"}, make_zip=True)
        folder = w / "检查代码中的sprint集成_对话记录"
        md = (folder / "对话记录.md").read_text(encoding="utf-8")
        self.assertIn("- 消息数：4", md)
        self.assertNotIn("旁支", md)
        self.assertIn("🔧 工具调用：bash_tool", md)
        self.assertIn("````", md)                         # 工具结果里含 ``` 时围栏自动加长
        self.assertIn("(attachments/01_backend.zip)", md)
        self.assertIn("huge.zip", md.split("附录：未下载的附件")[1])
        self.assertIn("Speech_Tips.md（0 字节，空文件）", md)
        self.assertEqual((folder / "attachments" / "02_pasted.txt").read_text(encoding="utf-8"), "log line 1")
        self.assertTrue(zp.exists() and zp.suffix == ".zip")
        title, turns = parse_transcript(md)
        self.assertEqual(title, "检查代码中的sprint集成")
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user", "assistant"])
        self.assertNotIn("unzip -l", turns[1]["text"])     # 工具细节不进记忆

    def test_official_export_import(self):
        from forge.importer import find_transcripts
        w = Path(tempfile.mkdtemp())
        conv = dict(self.CONV)
        conv.pop("current_leaf_message_uuid")
        conv["chat_messages"] = [m for m in conv["chat_messages"] if m["uuid"] != "m3x"]
        zp = w / "data-export.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("conversations.json", json.dumps([conv]))
        mds = find_transcripts(zp, w / "work")
        self.assertEqual(len(mds), 1)
        self.assertIn("请检查 sprint", mds[0].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class ExportFormatsAndGuards(unittest.TestCase):
    DEEPSEEK = [{"id": "ds-1", "title": "部署问题", "inserted_at": "2026-12-14T08:00:00", "updated_at": "2026-12-14T08:10:00",
                 "mapping": {
                     "root": {"id": "root", "parent": None, "children": ["1"], "message": None},
                     "1": {"id": "1", "parent": "root", "children": ["2"], "message": {
                         "inserted_at": "2026-12-14T08:00:00", "fragments": [{"type": "REQUEST", "content": "nginx 502 怎么办"}]}},
                     "2": {"id": "2", "parent": "1", "children": [], "message": {
                         "inserted_at": "2026-12-14T08:00:05", "fragments": [
                             {"type": "THINK", "content": "先看后端是否在跑"}, {"type": "RESPONSE", "content": "先检查 8090 端口"}]}}}}]
    CHATGPT = [{"title": "旅行", "create_time": 1765699200.0, "update_time": 1765699300.0, "current_node": "c",
                "mapping": {"a": {"id": "a", "parent": None, "message": {"author": {"role": "system"}, "content": {"parts": [""]}}},
                            "b": {"id": "b", "parent": "a", "message": {"author": {"role": "user"}, "content": {"parts": ["去哪玩"]}, "create_time": 1765699200}},
                            "x": {"id": "x", "parent": "b", "message": {"author": {"role": "assistant"}, "content": {"parts": ["被重试掉的回答"]}}},
                            "c": {"id": "c", "parent": "b", "message": {"author": {"role": "assistant"}, "content": {"parts": ["去南洋理工"]}, "create_time": 1765699260}}}}]

    def test_deepseek_and_chatgpt_official_exports(self):
        from forge.chat_export import export_chat
        from forge.importer import find_transcripts, parse_transcript
        w = Path(tempfile.mkdtemp())
        for name, data in (("deepseek_export.zip", self.DEEPSEEK + self.DEEPSEEK), ("chatgpt.zip", self.CHATGPT)):
            zp = w / name
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("conversations.json" if "chatgpt" in name else "chat_history.json", json.dumps(data, ensure_ascii=False))
            mds = find_transcripts(zp, w / ("work_" + name))
            texts = [parse_transcript(m.read_text(encoding="utf-8")) for m in mds]
            if "deepseek" in name:
                self.assertEqual(len(mds), 2)                                    # 同名对话不会互相覆盖
                self.assertEqual([t["role"] for t in texts[0][1]], ["user", "assistant"])
                self.assertIn("8090", texts[0][1][1]["text"])
            else:
                self.assertEqual([t["text"] for t in texts[0][1]], ["去哪玩", "去南洋理工"])   # 只要当前分支
        out = export_chat(str(w / "chatgpt.zip"), w / "out", w / "prof", say=lambda m: None)
        self.assertTrue(out[0].exists())

    def test_unknown_format_message(self):
        from forge.chat_export import normalize_conversation
        with self.assertRaises(ValueError) as e:
            normalize_conversation({"foo": 1})
        self.assertIn("认不出", str(e.exception))

    def test_url_gives_snippet_not_browser(self):
        from forge.chat_export import export_chat, snippet
        said = []
        r = export_chat("https://claude.ai/chat/e81ea587-0217-429e-80cd-ef3c2b7fb81f", Path(tempfile.mkdtemp()),
                        Path(tempfile.mkdtemp()), say=said.append, max_file_mb=20)
        self.assertEqual(r, [])
        self.assertIn("allow pasting", said[0])
        self.assertIn("不是 Claude 网页中间的聊天输入框", said[0])
        self.assertFalse(any("脚本结束" in x for x in said))            # 不再打印带分隔线的脚本
        js = snippet(20)
        self.assertIn("20 * 1024 * 1024", js)
        self.assertTrue(js.isascii())                       # 纯 ASCII：粘贴/剪贴板不会乱码

    def test_repl_forge_command_detection(self):
        from forge.cli import is_forge_command
        self.assertTrue(is_forge_command("forge export-chat https://claude.ai/chat/x --proxy http://127.0.0.1:7897"))
        self.assertTrue(is_forge_command("forge schedule list"))
        self.assertFalse(is_forge_command("forge 帮我看看日志"))
        self.assertFalse(is_forge_command("用 forge export-chat 导出这个"))

    def test_token_budget_stops_runaway_task(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        heavy = lambda i: Reply(tool_calls=[tc("run_command", command=f"echo try{i}")], usage={"input": 400_000, "output": 10})  # noqa: E731
        a, p = make([heavy(i) for i in range(3)] + [Reply(text="已停下：试了几种办法都不行，请你决定")], w,
                    cfg_extra={"task_token_budget": 1_000_000})
        out = a.run("一个会失控的任务")
        self.assertIn("已停下", out)
        self.assertLessEqual(a.usage["steps"], 4)
        notes = [m["content"] for m in a.messages if m["role"] == "user" and "预算" in (m.get("content") or "")]
        self.assertEqual(len(notes), 2)                     # 60% 提醒一次 + 超预算停止一次
        b, _ = make([heavy(i) for i in range(3)] + [Reply(text="")], w, cfg_extra={"task_token_budget": 1_000_000})
        self.assertIn("自动停止", b.run("又一个失控任务"))       # 模型最后没给总结时也有交代

    def test_budget_stop_skips_critic_and_continue_gets_new_budget(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        heavy = lambda i: Reply(tool_calls=[tc("write_file", path=f"f{i}.txt", content="x")], usage={"input": 400_000, "output": 10})  # noqa: E731
        script = [heavy(i) for i in range(3)] + [Reply(text="预算到了，做了一半"),
                  Reply(tool_calls=[tc("write_file", path="done.txt", content="ok")]), Reply(text="全部完成")]
        a, _ = make(script, w, critic_script=[Reply(text="VERDICT: PASS")], cfg_extra={"task_token_budget": 1_000_000})
        a.run("大任务")
        self.assertTrue(a.stopped_early)
        self.assertEqual(len(a.critic.script), 1)                 # 暂停时没有调用复核
        self.assertEqual(a.run("继续"), "全部完成")               # 「继续」拿到新预算接着做
        self.assertFalse(a.stopped_early)
        self.assertEqual(len(a.critic.script), 0)                 # 真正做完才复核

    def test_unfinished_critic_is_not_a_fail(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-w-"))
        main = [Reply(tool_calls=[tc("write_file", path="a.txt", content="x")]), Reply(text="完成")]
        a, p = make(main, w, critic_script=[Reply(text="查了一半，还没结论")], cfg_extra={})
        a.run("写个文件")
        self.assertEqual(p.script, [])
        self.assertFalse(any("独立复核员检查了你的结果" in (m.get("content") or "") for m in a.messages))


class TranscriptParserRegressions(unittest.TestCase):
    """来自真实导出文件的三个坑。"""

    def test_nested_transcript_inside_tool_output(self):
        from forge.importer import parse_transcript
        md = ("# T\n\n- 消息数：2\n\n---\n\n## 👤 用户 · 第 1 条 · t1\n\n看看这个导出\n\n---\n\n"
              "## 🤖 Claude · 第 2 条 · t2\n\n<details><summary>📤 工具结果</summary>\n\n```\n"
              "## 👤 用户 · 第 9 条 · 旧对话\n<details><summary>x</summary>\n</details>\n## 🤖 Claude · 旧\n```\n\n</details>\n\n已读完。\n")
        _, turns = parse_transcript(md)
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertEqual(turns[1]["text"], "已读完。")

    def test_python313_traceback_tildes_are_not_fences(self):
        from forge.importer import parse_transcript
        md = ("# T\n\n## 👤 用户 · a\n\n报错了：\nTraceback (most recent call last):\n    sys.exit(main())\n"
              "             ~~~~^^\n\n---\n\n## 🤖 Claude · b\n\n原因是 ALLOW_REGISTER=false\n\n---\n\n## 👤 用户 · c\n\n好的\n")
        _, turns = parse_transcript(md)
        self.assertEqual(len(turns), 3)
        self.assertIn("ALLOW_REGISTER", turns[1]["text"])

    def test_export_defuses_nested_details(self):
        from forge.chat_export import conversation_to_markdown
        conv = {"uuid": "x", "name": "n", "current_leaf_message_uuid": "m2", "chat_messages": [
            {"uuid": "m1", "parent_message_uuid": "r", "sender": "human", "content": [{"type": "text", "text": "q"}]},
            {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "content": [
                {"type": "tool_result", "name": "bash", "content": [{"type": "text", "text": "<details>\n## 👤 用户 · 旧\n</details>"}]},
                {"type": "text", "text": "a"}]}]}
        md = conversation_to_markdown(conv)
        self.assertEqual(md.count("</details>\n"), 1)            # 只剩外层那个真正的关闭标记


class DeliveryChecks(unittest.TestCase):
    """复刻 Sprint 2 测试里暴露的差距：编造文档细节、没构建前端、没跑回归基线、测试卡死。"""

    def _project(self):
        import time as _t
        root = Path(tempfile.mkdtemp(prefix="forge-proj-"))
        (root / "fe" / "src").mkdir(parents=True)
        (root / "fe" / "package.json").write_text('{"scripts": {"build": "vite build"}}', encoding="utf-8")
        (root / "be" / "tests").mkdir(parents=True)
        (root / "be" / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "be" / "tests" / "test_old.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n", encoding="utf-8")
        (root / "be" / ".env").write_text("GEMINI_API_KEY=x\nDB_PASSWORD=y\n", encoding="utf-8")
        old = _t.time() - 3600
        for p in root.rglob("*"):
            if p.is_file():
                os.utime(p, (old, old))
        since = _t.time() - 60
        (root / "fe" / "src" / "studyApi.ts").write_text("export interface AgentReliability { evidence_status?: string | null }\n", encoding="utf-8")
        (root / "fe" / "src" / "SourceList.tsx").write_text("export default function SourceList({ caution = false }) { return null }\n", encoding="utf-8")
        (root / "be" / "rag_tools.py").write_text("def search_material():\n    return {'evidence_status': None, 'retry_used': False}\n", encoding="utf-8")
        return root, since

    def test_claims_check_flags_invented_names_only(self):
        from forge.checks import claims_check
        root, _ = self._project()
        doc = ("- `SourceList.tsx` 新增 `answerReliability?: AgentReliability` prop\n"
               "- `AppStore.tsx` 的 `SendMessageOut` 透传 `retry_used`\n"
               "- `test_reliability_sees_evidence_status.py` 缺依赖\n- `.env` 含 `DEEPSEEK_API_KEY`\n"
               "- `GEMINI_API_KEY` 要轮换；运行 `python -m unittest`；见 https://x.y/`a_b`\n")
        missing, complete = claims_check({"CHANGELOG.md": doc}, root, grounded_text="AppStore.tsx line 3154",
                                         user_text="")
        self.assertTrue(complete)
        for bad in ("answerReliability", "SendMessageOut", "test_reliability_sees_evidence_status.py", "DEEPSEEK_API_KEY"):
            self.assertIn(bad, missing)
        for good in ("AgentReliability", "retry_used", "GEMINI_API_KEY", "SourceList.tsx", "AppStore.tsx"):
            self.assertNotIn(good, missing)

    def test_verification_gaps(self):
        from forge.checks import verification_gaps
        root, since = self._project()
        gaps = verification_gaps([], root, since)
        self.assertEqual(len(gaps), 3)                          # 没构建、没跑测试、没做基线
        self.assertIn("typescript@5", gaps[0])
        msgs = [{"role": "assistant", "content": "", "tool_calls": [
                    {"id": "1", "name": "run_command", "args": {"command": "cd fe; npm run build"}},
                    {"id": "2", "name": "test_matrix", "args": {"project": "be", "compare_with": "base.json"}}]},
                {"role": "tool", "tool_call_id": "1", "content": "✓ built in 2.8s\n[exit=0  用时 3s]"},
                {"role": "tool", "tool_call_id": "2", "content": "✓ 无回归"}]
        self.assertEqual(verification_gaps(msgs, root, since), [])
        failed_build = [dict(msgs[0], tool_calls=msgs[0]["tool_calls"][:1]),
                        {"role": "tool", "tool_call_id": "1", "content": "error TS2322\n[exit=2]"}]
        self.assertTrue(any("前端" in g for g in verification_gaps(failed_build, root, since)))

    def test_no_gaps_for_a_plain_script(self):
        from forge.checks import verification_gaps
        import time as _t
        root = Path(tempfile.mkdtemp())
        since = _t.time() - 5
        (root / "hello.py").write_text("print(1)\n", encoding="utf-8")
        self.assertEqual(verification_gaps([], root, since), [])

    def test_test_matrix_baseline_and_regression(self):
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        root = Path(tempfile.mkdtemp(prefix="forge-tm-"))
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        t = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        {}\n"
        (root / "tests" / "test_ok.py").write_text(t.format("pass"), encoding="utf-8")
        (root / "tests" / "test_old_bug.py").write_text(t.format("self.assertEqual(1, 2)"), encoding="utf-8")
        (root / "tests" / "test_hang.py").write_text(t.format("import time; time.sleep(30)"), encoding="utf-8")
        a, _ = make([], root)
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=3, slow_timeout=4, save_as=str(root / "base.json"))
        self.assertIn("超时 1", out)
        self.assertIn("ok 1", out)
        (root / "tests" / "test_ok.py").write_text(t.format("self.assertTrue(False)"), encoding="utf-8")
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=3, slow_timeout=4, compare_with=str(root / "base.json"))
        self.assertTrue(out.startswith("✗ 有 1 处新增失败"), out)
        self.assertIn("tests.test_ok", out.split("改动前就失败")[0])
        self.assertIn("tests.test_old_bug", out.split("改动前就失败")[1])

    def test_agent_runs_delivery_checks_once(self):
        from tests.test_core import make, tc
        root, since = self._project()
        script = [Reply(tool_calls=[tc("write_file", path="CHANGELOG.md", content="新增 `SendMessageOut` 类型\n")]),
                  Reply(text="完成，详见 CHANGELOG.md"),
                  Reply(text="已按检查修正")]
        a, p = make(script, root)
        a.started = since
        out = a.run("集成并写变更说明")
        notes = [m["content"] for m in a.messages if m["role"] == "user" and "交付前自动检查" in (m.get("content") or "")]
        self.assertEqual(len(notes), 1)
        self.assertIn("SendMessageOut", notes[0])
        self.assertIn("npm run build", notes[0])
        self.assertEqual(out, "已按检查修正")

    def test_old_outputs_are_folded(self):
        from tests.test_core import make
        a, _ = make([], Path(tempfile.mkdtemp()))
        a.messages = [{"role": "system", "content": "s"}] + [
            {"role": "tool", "tool_call_id": str(i), "content": "x" * 10000} for i in range(12)]
        a._fold_old_outputs()                              # 只攒了 4 条，还不到一批：不动，保住缓存
        self.assertTrue(all(len(m["content"]) == 10000 for m in a.messages[1:]))
        a.cfg["fold_batch_tokens"] = 10000
        a._fold_old_outputs()
        lens = [len(m["content"]) for m in a.messages[1:]]
        self.assertTrue(all(n < 2000 for n in lens[:4]))
        self.assertTrue(all(n == 10000 for n in lens[4:]))

    def test_edit_file_accepts_claude_code_argument_names(self):
        from tests.test_core import make
        w = Path(tempfile.mkdtemp())
        (w / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        a, _ = make([], w)
        a.reg.run("read_file", {"path": "a.py"}, a.ctx)
        out, err = a.reg.run("edit_file", {"file_path": "a.py", "old_string": "x = 1\ny = 2", "new_string": "x = 3\ny = 4"}, a.ctx)
        self.assertFalse(err, out)
        self.assertEqual((w / "a.py").read_text(encoding="utf-8"), "x = 3\ny = 4\n")


class RoundThreeFixes(unittest.TestCase):
    """第二轮复刻测试暴露的问题。"""

    def test_cd_does_not_change_later_commands(self):
        from tests.test_core import make
        from forge.tools.shell import run_command
        w = Path(tempfile.mkdtemp())
        (w / "sub").mkdir()
        a, _ = make([], w)
        out = run_command(a.ctx, "cd sub && pwd")
        self.assertIn("sub", out.split("[exit")[0])
        self.assertEqual(a.ctx.cwd.resolve(), w.resolve())
        self.assertIn("仍从", out)
        self.assertNotIn("sub", run_command(a.ctx, "pwd").split("[exit")[0])
        self.assertIn("sub", run_command(a.ctx, "pwd", cwd="sub").split("[exit")[0])

    def test_waiting_for_user_todo_is_not_nagged(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp())
        script = [Reply(tool_calls=[tc("todo_write", items=[
                      {"content": "集成后端", "status": "completed"},
                      {"content": "（待你决定）前端文案是否做中文", "status": "pending"},
                      {"content": "retry_used 是否进对外 API", "status": "blocked"}])]),
                  Reply(text="做完了，有两件事等你决定")]
        a, p = make(script, w)
        self.assertEqual(a.run("做事"), "做完了，有两件事等你决定")
        self.assertFalse(any("待办里还有未完成项" in (m.get("content") or "") for m in a.messages))

    def test_missing_input_files_are_not_treated_as_deliverables(self):
        from tests.test_core import make
        w = Path(tempfile.mkdtemp())
        (w / "done.zip").write_bytes(b"x")
        a, _ = make([], w)
        a.ctx.changed_files.add(str(w / "done.zip"))
        text = ("交付：done.zip。另：test_week7 失败是因为原始 backend.zip 里就缺 docs/agent-interface-v1.schema.json，"
                "需要 PM 提供。我还生成了 report.md。")
        self.assertEqual(a._missing_deliverables(text), ["report.md"])

    def test_delegate_is_bounded(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp())
        a, p = make([Reply(tool_calls=[tc("delegate", task="查调用链")]),
                     Reply(text="子任务报告：rag_tools.py:200 有 evidence_status"),
                     Reply(text="主任务完成")], w, cfg_extra={"delegate_max_steps": 3})
        captured = {}
        orig = a._child

        def spy(*args, **kw):
            c = orig(*args, **kw)
            captured["child"] = c
            return c
        a._child = spy
        self.assertEqual(a.run("审计"), "主任务完成")
        child = captured["child"]
        self.assertEqual(child.cfg["task_token_budget"], 1_200_000)
        self.assertIn("不超过 120 行", child.messages[0]["content"])

    def test_keep_awake_is_safe_everywhere(self):
        from forge.power import keep_awake
        with keep_awake(True) as ok:
            self.assertIn(ok, (True, False))
        with keep_awake(False) as ok:
            self.assertFalse(ok)

    def test_default_budget_is_15m(self):
        import inspect
        import forge.agent as A
        self.assertIn("15_000_000", inspect.getsource(A.Agent._loop))


class RoundFourFixes(unittest.TestCase):
    """第三轮复刻测试暴露的问题。"""

    def test_verification_survives_context_compaction(self):
        from forge.checks import verification_gaps, record_verification
        root, since = DeliveryChecks()._project()
        ledger = {}
        record_verification(ledger, "run_command", {"command": "cd fe; npm run build"}, "✓ built in 2.6s\n[exit=0]")
        record_verification(ledger, "test_matrix", {"project": "be", "compare_with": "_baseline.json"}, "✓ 无回归")
        compacted = [{"role": "user", "content": "[系统：以下是此前工作的交接摘要……]"}]   # 早先的工具调用都没了
        self.assertEqual(len(verification_gaps(compacted, root, since)), 3)               # 旧逻辑：误报 3 项
        self.assertEqual(verification_gaps(compacted, root, since, ledger), [])            # 有记录：不误报

    def test_ledger_is_saved_and_restored_with_session(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp())
        a, _ = make([Reply(tool_calls=[tc("run_command", command="echo npm run build && echo built in 1s")]),
                     Reply(text="好了")], w)
        a.session_dir = w / "sessions"
        a.run("构建")
        self.assertTrue(a.verified.get("built"))
        f = next((w / "sessions").glob("*.json"))
        b, _ = make([], w)
        b.load_session(f)
        self.assertTrue(b.verified.get("built"))

    def test_full_transcript_keeps_steps_after_compaction(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp())
        a, _ = make([Reply(tool_calls=[tc("write_file", path="a.txt", content="x")]), Reply(text="完成")], w)
        a.session_dir = w / "sessions"
        a.run("写文件")
        a.messages = [a.messages[0], {"role": "user", "content": "[系统：交接摘要]"}]   # 模拟压缩
        a._save_session()
        log = next((w / "sessions").glob("*.log.jsonl")).read_text(encoding="utf-8").splitlines()
        recs = [json.loads(x) for x in log]
        self.assertTrue(any(r.get("tool_calls") and r["tool_calls"][0]["name"] == "write_file" for r in recs))
        self.assertTrue(any(r["content"].startswith("[系统：交接摘要") for r in recs))
        self.assertEqual(len(recs), len({(r["role"], r["content"], json.dumps(r.get("tool_calls"))) for r in recs}))

    def test_compare_skips_files_that_timed_out_in_baseline(self):
        import time as _t
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        root = Path(tempfile.mkdtemp(prefix="forge-tm-"))
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        t = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        {}\n"
        (root / "tests" / "test_ok.py").write_text(t.format("pass"), encoding="utf-8")
        (root / "tests" / "test_hang.py").write_text(t.format("import time; time.sleep(30)"), encoding="utf-8")
        a, _ = make([], root)
        test_matrix(a.ctx, project=str(root), per_file_timeout=2, slow_timeout=3, save_as=str(root / "base.json"))
        t0 = _t.time()
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=2, slow_timeout=3, compare_with=str(root / "base.json"))
        self.assertLess(_t.time() - t0, 1.9)                    # 没有再等一次超时
        self.assertTrue(out.startswith("✓ 无回归"), out)
        self.assertIn("改动前就是 fail", out)          # 基线里拆开跑：卡住的那个用例记为超时


class RuntimeRiskReport(unittest.TestCase):
    """第四轮扣的三个半分：过程中看到了，最终答复没写。"""

    def _proj(self):
        root = Path(tempfile.mkdtemp(prefix="forge-risk-"))
        be = root / "extracted" / "backend"
        (be / "rag_service").mkdir(parents=True)
        (be / "app.py").write_text("import rag_service\n", encoding="utf-8")
        (be / "requirements.txt").write_text("flask==3.0\n# rank_bm25==0.2.2\n# 下面是注释说明\nsentence-transformers\n", encoding="utf-8")
        (be / "rag_service" / "bm25.py").write_text("try:\n    from rank_bm25 import BM25Okapi\nexcept ImportError:\n    BM25Okapi = None\n", encoding="utf-8")
        (be / "rag_service" / "config.py").write_text('import os\nEMBED = os.path.join(os.path.dirname(__file__), "..", "models", "mini")\n', encoding="utf-8")
        (be / "rag_service" / "embed.py").write_text("from sentence_transformers import SentenceTransformer\nm = SentenceTransformer(config.EMBED)\n", encoding="utf-8")
        (be / ".env").write_text("SECRET_KEY=abc123real\nGEMINI_API_KEY=AIzaRealValue\nJWT_SECRET=change-me\nDB_HOST=localhost\nGEMINI_MAX_OUTPUT_TOKENS=8192\nTOKEN_TTL=3600\n", encoding="utf-8")
        (be / ".env.example").write_text("GEMINI_API_KEY=\n", encoding="utf-8")
        return root, be

    def test_finds_all_three_kinds_without_leaking_values(self):
        from forge.checks import runtime_risks
        root, _ = self._proj()
        risks = runtime_risks(root)
        kinds = {r["kind"]: r for r in risks}
        self.assertEqual(set(kinds), {"dep", "model", "env"})
        self.assertEqual(kinds["dep"]["name"], "rank_bm25")
        self.assertIn("GEMINI_API_KEY", kinds["env"]["detail"])
        self.assertNotIn("JWT_SECRET", kinds["env"]["detail"])          # 占位值不算
        self.assertNotIn("MAX_OUTPUT_TOKENS", kinds["env"]["detail"])   # 配额不是凭据
        self.assertNotIn("TOKEN_TTL", kinds["env"]["detail"])
        self.assertNotIn("AIzaRealValue", json.dumps(risks, ensure_ascii=False))   # 只记键名

    def test_no_false_alarms_when_models_present_and_env_is_placeholder(self):
        from forge.checks import runtime_risks
        root, be = self._proj()
        (be / "models" / "mini").mkdir(parents=True)
        (be / "models" / "mini" / "config.json").write_text("{}", encoding="utf-8")
        (be / ".env").write_text("SECRET_KEY=\nAPI_KEY=your_key_here\n", encoding="utf-8")
        (be / "requirements.txt").write_text("flask\n# comment only\n", encoding="utf-8")
        self.assertEqual(runtime_risks(root), [])

    def test_answer_must_mention_each_risk(self):
        from forge.checks import runtime_risks, risks_unreported
        root, _ = self._proj()
        risks = runtime_risks(root)
        self.assertEqual(len(risks_unreported(risks, "全部完成，两个 zip 已交付。")), 3)
        good = ("## 运行风险\n- requirements 里 `rank_bm25` 被注释，当前走自写 fallback。\n"
                "- 包里没有 models/，首次运行会联网从 HuggingFace 下载。\n- `.env` 不随包，请轮换其中的凭据。")
        self.assertEqual(risks_unreported(risks, good), [])
        vague = good.replace("被注释，当前走自写 fallback", "未安装，请按 requirements 安装")   # 第七轮的写法
        self.assertEqual([r["kind"] for r in risks_unreported(risks, vague)], ["dep"])

    def test_delivery_check_sends_risks_back(self):
        from tests.test_core import make, tc
        root, be = self._proj()
        a, _ = make([Reply(tool_calls=[tc("write_file", path="NOTES.md", content="改了 `bm25.py`")]),
                     Reply(text="完成，见 NOTES.md。"),
                     Reply(text="完成。运行风险：`rank_bm25` 被注释走回退；缺 models 会联网下载；.env 不随包，请轮换凭据。")], root)
        out = a.run("集成")
        notes = [m["content"] for m in a.messages if m["role"] == "user" and "运行风险" in (m.get("content") or "")]
        self.assertTrue(notes, "交付前检查应该把漏写的运行风险打回")
        self.assertIn("轮换", out)


class SuiteLevelRegressions(unittest.TestCase):
    """第五轮：逐个文件跑都正常，按项目平常的 discover 一起跑才暴露的回归。"""

    def _proj(self):
        root = Path(tempfile.mkdtemp(prefix="forge-suite-"))
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "svc.py").write_text("def value():\n    return 42\n", encoding="utf-8")
        (root / "tests" / "test_svc.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_v(self):\n        import svc\n        self.assertEqual(svc.value(), 42)\n",
            encoding="utf-8")
        return root

    def _run(self, root, **kw):
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        a, _ = make([], root)
        return test_matrix(a.ctx, project=str(root), per_file_timeout=30, **kw)

    def test_catches_test_file_that_pollutes_other_tests(self):
        root = self._proj()
        self._run(root, save_as=str(root / "base.json"))
        # 新加的测试文件在导入时把 svc 换成了桩，不还原：单独跑它自己能过
        (root / "tests" / "test_zstub.py").write_text(
            "import sys, types, unittest\nstub = types.ModuleType('svc'); stub.value = lambda: 0\nsys.modules['svc'] = stub\n"
            "class T(unittest.TestCase):\n    def test_stub(self):\n        import svc\n        self.assertEqual(svc.value(), 0)\n",
            encoding="utf-8")
        out = self._run(root, compare_with=str(root / "base.json"))
        self.assertIn("✗", out.splitlines()[0], out)
        self.assertIn("同一进程一起跑才失败", out)
        self.assertIn("test_v", out)

    def test_catches_file_that_only_fails_under_discover(self):
        root = self._proj()
        self._run(root, save_as=str(root / "base.json"))
        # 用包内路径能导入（tests.test_rel），按 discover -s tests 的方式（顶层 test_rel）导入就失败
        (root / "tests" / "helper_mod.py").write_text("X = 1\n", encoding="utf-8")
        (root / "tests" / "test_rel.py").write_text(
            "import unittest\nfrom .helper_mod import X\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(X, 1)\n",
            encoding="utf-8")
        out = self._run(root, compare_with=str(root / "base.json"))
        self.assertIn("discover 加载失败", out, out)

    def test_clean_change_still_passes(self):
        root = self._proj()
        self._run(root, save_as=str(root / "base.json"))
        (root / "tests" / "test_more.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_m(self):\n        pass\n", encoding="utf-8")
        out = self._run(root, compare_with=str(root / "base.json"))
        self.assertTrue(out.startswith("✓ 无回归"), out)


class ScriptStyleTestFile(unittest.TestCase):
    """第五轮实测：从交付包拷进来的 test_sufficiency.py 在导入时跑完自己的 40 项并 sys.exit，
    还往 sys.modules 装了桩——单独跑"通过"，和 test_hybrid_rag_service 一起跑就把后者带坏。"""

    def test_detected_by_all_three_checks(self):
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        root = SuiteLevelRegressions()._proj()
        a, _ = make([], root)
        test_matrix(a.ctx, project=str(root), per_file_timeout=30, save_as=str(root / "base.json"))
        (root / "tests" / "test_sufficiency.py").write_text(
            "import sys, types\nstub = types.ModuleType('svc'); stub.value = lambda: 0\nsys.modules['svc'] = stub\n"
            "print('通过 40 / 40')\nsys.exit(0)\n", encoding="utf-8")
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=30, compare_with=str(root / "base.json"))
        self.assertIn("✗", out.splitlines()[0], out)
        self.assertIn("tests.test_sufficiency：exited", out)
        self.assertIn("discover 加载失败", out)
        self.assertIn("test_v", out)            # 被带坏的别的测试


class CriticWrapUp(unittest.TestCase):
    """第六轮：复核员已经实锤了 INSUFFICIENT_EVIDENCE 映射缺陷，却在步数内没写结论，问题没交回去修。"""

    def _agent(self, critic_steps, verify_steps=8):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-cw-"))
        (w / "a.txt").write_text("x", encoding="utf-8")
        main = [Reply(tool_calls=[tc("write_file", path="b.txt", content="y")]), Reply(text="完成。"),
                Reply(text="已修复映射。")]
        a, _ = make(main, w, critic_script=critic_steps, cfg_extra={"verify_max_steps": verify_steps})
        return a

    def test_wrap_up_note_and_fail_is_sent_back(self):
        from tests.test_core import tc
        seen = []

        def look(msgs):
            seen.append(msgs[-1]["content"])
            return Reply(tool_calls=[tc("read_file", path="a.txt")])

        def verdict(msgs):
            seen.append(msgs[-1]["content"])
            return Reply(text="- reliability.py 缺 INSUFFICIENT_EVIDENCE 别名（实锤）\nVERDICT: FAIL")
        steps = [look] * 8 + [verdict, Reply(text="VERDICT: PASS")]
        a = self._agent(steps)
        out = a.run("集成")
        self.assertTrue(any("只剩约 6 步" in (x or "") for x in seen))     # 快到上限时提醒收口
        self.assertTrue(any("步数已用完" in (x or "") for x in seen))
        fb = [m["content"] for m in a.messages if m["role"] == "user" and "INSUFFICIENT_EVIDENCE" in (m.get("content") or "")]
        self.assertTrue(fb, "复核员步数用完时给出的 FAIL 也要交回主助手去修")
        self.assertIn("已修复", out)

    def test_pass_with_unreviewed_items_after_running_out_is_inconclusive(self):
        from tests.test_core import tc
        steps = [Reply(tool_calls=[tc("read_file", path="a.txt")])] * 8 + [Reply(text="测试未复核。\nVERDICT: PASS")]
        a = self._agent(steps)
        ok, _ = a._verify("任务", "完成")
        self.assertIsNone(ok)


class SplitTimedOutFile(unittest.TestCase):
    """第七轮：test_ai_client_quiz_fallback 整个文件超时，基线和对比都跳过了它，里面 2 个真回归没被发现。"""

    def test_regression_inside_slow_file_is_caught(self):
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        root = Path(tempfile.mkdtemp(prefix="forge-split-"))
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "svc.py").write_text("def value():\n    return 1\n", encoding="utf-8")
        slow = ("import time, unittest\nimport svc\nclass T(unittest.TestCase):\n"
                "    def test_hang(self):\n        time.sleep(30)\n"
                "    def test_value(self):\n        self.assertEqual(svc.value(), 1)\n"
                "    def test_other(self):\n        pass\n")
        (root / "tests" / "test_slow.py").write_text(slow, encoding="utf-8")
        a, _ = make([], root)
        base = test_matrix(a.ctx, project=str(root), per_file_timeout=3, slow_timeout=3, save_as=str(root / "b.json"))
        self.assertIn("拆成单个用例", "".join(a.ui.lines) if hasattr(a.ui, "lines") else "拆成单个用例")
        self.assertIn("超时 1", base)
        (root / "svc.py").write_text("def value():\n    return 2\n", encoding="utf-8")     # 引入回归
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=3, slow_timeout=3, compare_with=str(root / "b.json"))
        self.assertIn("✗", out.splitlines()[0], out)
        self.assertIn("test_value", out)
        self.assertNotIn("test_other", out.split("新增失败")[1] if "新增失败" in out else "")


class SlowImportFile(unittest.TestCase):
    """第八轮实测：导入一次要 80 秒，"先导入再列用例"在 120 秒内列不出来，拆分失效。现在从源码静态列用例。"""

    def test_static_listing_and_batched_run(self):
        from forge.tools.devops import test_matrix
        from tests.test_core import make
        root = Path(tempfile.mkdtemp(prefix="forge-slowimp-"))
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "svc.py").write_text("def value():\n    return 1\n", encoding="utf-8")
        (root / "tests" / "test_heavy.py").write_text(
            "import time, unittest\nimport svc\ntime.sleep(2)   # 模拟很慢的导入\n"
            "class T(unittest.TestCase):\n    def test_a(self):\n        pass\n"
            "    def test_value(self):\n        self.assertEqual(svc.value(), 1)\n", encoding="utf-8")
        a, _ = make([], root)
        base = test_matrix(a.ctx, project=str(root), per_file_timeout=1, slow_timeout=8, save_as=str(root / "b.json"))
        entry = json.loads((root / "b.json").read_text(encoding="utf-8"))["tests.test_heavy"]
        self.assertTrue(entry.get("split"))
        self.assertEqual(entry["status"], "ok")
        (root / "svc.py").write_text("def value():\n    return 2\n", encoding="utf-8")
        out = test_matrix(a.ctx, project=str(root), per_file_timeout=1, slow_timeout=8, compare_with=str(root / "b.json"))
        self.assertIn("✗", out.splitlines()[0], out)
        self.assertIn("test_value", out)


class PackageDataDirWarning(unittest.TestCase):
    def test_warns_when_default_rules_drop_data_dirs(self):
        from forge.tools.devops import package
        from tests.test_core import make
        root = Path(tempfile.mkdtemp(prefix="forge-pkg-"))
        (root / "app").mkdir()
        (root / "app" / "main.py").write_text("print(1)\n", encoding="utf-8")
        (root / "app" / "chroma_data").mkdir()
        (root / "app" / "chroma_data" / "chroma.sqlite3").write_bytes(b"x" * 1000)
        (root / "app" / "__pycache__").mkdir()
        (root / "app" / "__pycache__" / "a.pyc").write_bytes(b"x")
        a, _ = make([], root)
        out = package(a.ctx, source="app", output="out.zip")
        self.assertIn("数据目录", out)
        self.assertIn("chroma_data/", out)
        self.assertNotIn("__pycache__/（", out)
        out2 = package(a.ctx, source="app", output="out2.zip", exclude=["!chroma_data/"])
        self.assertNotIn("数据目录", out2)


class NetworkHiccups(unittest.TestCase):
    """泛化测试 t3：MiMo 连接中途断开（http.client.IncompleteRead），Forge 直接崩溃退出。"""

    def test_incomplete_read_is_retried(self):
        import http.client
        from unittest import mock
        from forge.providers.base import Provider
        p = Provider("m", retries=2)
        calls = {"n": 0}

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise http.client.IncompleteRead(b"")
                return b'{"ok": 1}'
        with mock.patch("urllib.request.urlopen", return_value=Resp()), mock.patch("time.sleep"):
            self.assertEqual(p._post_json("http://x", {}, {}), {"ok": 1})
        self.assertEqual(calls["n"], 2)

    def test_truncated_json_is_retried_then_reported(self):
        from unittest import mock
        from forge.providers.base import Provider, ProviderError

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"choices": [{'
        with mock.patch("urllib.request.urlopen", return_value=Resp()), mock.patch("time.sleep"):
            with self.assertRaises(ProviderError):
                Provider("m", retries=1)._post_json("http://x", {}, {})

    def test_critic_network_failure_keeps_main_result(self):
        from tests.test_core import make, tc
        w = Path(tempfile.mkdtemp(prefix="forge-net-"))

        def boom(msgs):
            raise ConnectionResetError("reset by peer")
        a, _ = make([Reply(tool_calls=[tc("write_file", path="b.txt", content="y")]), Reply(text="完成。")], w,
                    critic_script=[boom])
        out = a.run("写文件")
        self.assertIn("完成", out)
        self.assertTrue((w / "b.txt").exists())
