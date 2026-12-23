"""用严格的本地假服务器核对 Claude Opus 5.6 / MiMo 的接口规则（不联网、不花钱）。"""
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from forge.providers.anthropic import AnthropicProvider  # noqa: E402
from forge.providers.base import Reply  # noqa: E402
from forge.providers.openai_compat import OpenAICompatProvider  # noqa: E402
from tests.test_core import make, tc  # noqa: E402


def clean(x):
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items() if k != "cache_control"}
    return [clean(v) for v in x] if isinstance(x, list) else x


def blocks_of(c):
    return [{"type": "text", "text": c}] if isinstance(c, str) else c


class FakeClaude:
    """script：每次请求返回的内容块（不含思考块，服务器自己加并签名）。"""

    def __init__(self, script, strict=True):
        self.script, self.strict = list(script), strict
        self.requests, self.rejected, self.stale, self.seen_thinking = [], [], 0, []
        self.cache, self.usages = set(), []
        self.broken_streams = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code, body = outer.handle(req, self.headers)
                if code == 200 and req.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    evs = outer.events(body)
                    if outer.broken_streams:
                        outer.broken_streams -= 1
                        outer.script.insert(0, outer.last)
                        evs = evs[:3]
                    for e in evs:
                        self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode())
                    return
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    @staticmethod
    def sign(items):
        return hashlib.md5(json.dumps(items, sort_keys=True).encode()).hexdigest()

    def handle(self, req, headers):
        def bad(msg):
            self.rejected.append(msg)
            return 400, {"type": "error", "error": {"type": "invalid_request_error", "message": msg}}
        self.requests.append(req)
        if self.strict:
            for k in ("temperature", "top_p", "top_k"):
                if k in req:
                    return bad(f"{k} is not supported for this model")
            if req.get("tool_choice", {}).get("type") in ("any", "tool"):
                return bad('tool_choice: type "tool" and "any" are not supported for this model.')
        base = [clean(blocks_of(req.get("system") or "")), clean(req.get("tools") or [])]
        flat, n_think, marks, size = [], 0, 0, []
        for i, m in enumerate(req["messages"]):
            if i and m["role"] == req["messages"][i - 1]["role"]:
                return bad("roles must alternate")
            for b in blocks_of(m["content"]):
                if b["type"] == "text" and not b["text"]:
                    return bad("text content blocks must be non-empty")
                if any(k.startswith("_") for k in b):
                    return bad("extra inputs are not permitted")
                marks += "cache_control" in b
                if b["type"] == "thinking":
                    n_think += 1
                    if "cache_control" in b:
                        return bad("cache_control on thinking")
                    if b["signature"] != self.sign([base, flat]):
                        self.stale += 1
                        if self.strict:
                            return bad("The block is bound to a different conversation.")
                flat.append([m["role"], clean(b)])
                size.append((self.sign([base, flat]), len(json.dumps(b)) // 4, "cache_control" in b))
        marks += sum("cache_control" in b for b in blocks_of(req.get("system") or ""))
        if marks > 4:
            return bad("max 4 cache breakpoints")
        self.seen_thinking.append(n_think)
        # 缓存：读到最长的已写前缀，断点处写入
        total = sum(s for _, s, _ in size)
        read = acc = 0
        for h, s, _ in size:
            acc += s
            if h in self.cache:
                read = acc
        self.cache |= {h for h, _, mark in size if mark}
        self.last = self.script.pop(0)
        if callable(self.last):
            content, stop = self.last(req), None
        else:
            content, stop = self.last if isinstance(self.last, tuple) else (self.last, None)
        out = [{"type": "thinking", "thinking": "", "signature": self.sign([base, flat])}] + [dict(b) for b in content]
        u = {"input_tokens": total - read, "cache_read_input_tokens": read, "cache_creation_input_tokens": 0,
             "output_tokens": 50}
        self.usages.append(u)
        return 200, {"type": "message", "role": "assistant", "content": out, "usage": u,
                     "stop_reason": stop or ("tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn")}

    @staticmethod
    def events(body):
        yield_ = [{"type": "message_start", "message": dict(body, content=[], stop_reason=None)}]
        for i, b in enumerate(body["content"]):
            start = {"thinking": {"type": "thinking", "thinking": "", "signature": ""}, "text": {"type": "text", "text": ""},
                     "tool_use": {"type": "tool_use", "id": b.get("id"), "name": b.get("name"), "input": {}}}[b["type"]]
            yield_.append({"type": "content_block_start", "index": i, "content_block": start})
            if b["type"] == "thinking":
                yield_.append({"type": "content_block_delta", "index": i, "delta": {"type": "signature_delta", "signature": b["signature"]}})
            elif b["type"] == "text":
                for part in (b["text"][:3], b["text"][3:]):
                    yield_.append({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": part}})
            else:
                s = b.get("_cut") or json.dumps(b["input"], ensure_ascii=False)
                for part in (s[:5], s[5:]):
                    yield_.append({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": part}})
            yield_.append({"type": "content_block_stop", "index": i})
        yield_.append({"type": "message_delta", "delta": {"stop_reason": body["stop_reason"]}, "usage": {"output_tokens": 50}})
        yield_.append({"type": "message_stop"})
        return yield_


def use(i, name, **args):
    return [{"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": args}]


def text(s):
    return [{"type": "text", "text": s}]


class Opus56(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp(prefix="forge-o56-"))
        (self.w / "big.txt").write_text("数据 line\n" * 900, encoding="utf-8")

    def agent(self, script, cfg=None, window=200000, **opts):
        s = FakeClaude(script)
        self.addCleanup(s.close)
        a, _ = make([], self.w, cfg_extra=cfg)
        a.p = a.summarizer = AnthropicProvider("claude-opus-5-6", "k", s.url, context_window=window, retries=1, **opts)
        return a, s

    def test_thinking_is_kept_and_cached(self):
        a, s = self.agent([use(i, "read_file", path="big.txt", offset=i + 1) for i in range(6)] + [text("看完了")])
        self.assertEqual(a.run("读文件"), "看完了")
        self.assertEqual(s.rejected, [])
        self.assertEqual(s.seen_thinking, [0, 1, 2, 3, 4, 5, 6])      # 思考内容一块不少
        self.assertTrue(all(u["cache_read_input_tokens"] > 0 for u in s.usages[1:]))
        self.assertGreater(a.usage["cache_read"], 0)
        self.assertEqual(a.usage["input"], sum(u["input_tokens"] + u["cache_read_input_tokens"] for u in s.usages))

    def test_fold_compact_and_new_tools_never_hit_400(self):
        def step(i):
            def f(req):
                if "交接摘要" in json.dumps(req["messages"][-1], ensure_ascii=False) and not req.get("tools"):
                    n[0] += 1
                    script_left.insert(0, step(i))        # 这次请求是压缩摘要，不占用步骤
                    return text("摘要：正在读文件")
                return use(i, "enable_tools", groups=["testing"]) if i == 5 else use(i, "read_file", path="big.txt", offset=i + 1)
            return f
        n = [0]
        script = [step(i) for i in range(45)] + [text("完成")]
        a, s = self.agent(script, window=60000, cfg={"compact_at": 0.6, "keep_recent_outputs": 3, "fold_batch_tokens": 8000})
        script_left = s.script
        self.assertEqual(a.run("读 45 次"), "完成")
        self.assertEqual((s.rejected, s.stale), ([], 0))
        self.assertGreater(n[0], 0)                                          # 确实压缩过
        self.assertTrue(any(a.FOLD_MARK in json.dumps(r, ensure_ascii=False) for r in s.requests))  # 确实折叠过
        self.assertGreater(len({json.dumps(r.get("tools")) for r in s.requests if r.get("tools")}), 1)  # 工具表确实变过
        self.assertGreater(s.seen_thinking[-1], 0)                           # 前文没变的思考内容仍保留

    def test_wrap_up_keeps_tools_and_forbids_calls(self):
        a, s = self.agent([use(0, "list_dir", path="."), use(1, "list_dir", path="./"), text("只做了一半")])
        self.assertEqual(a.run("x", max_steps=2), "只做了一半")
        self.assertEqual(s.requests[-1]["tool_choice"], {"type": "none"})
        self.assertEqual(s.requests[-1]["tools"], s.requests[0]["tools"])
        self.assertEqual((s.rejected, s.seen_thinking[-1]), ([], 2))

    def test_refusal_stops_and_is_counted(self):
        a, s = self.agent([([], "refusal")])
        self.assertIn("拒绝", a.run("x"))
        self.assertEqual((a.usage["refusals"], len(s.requests)), (1, 1))     # 不追问、不重试

    def test_broken_stream_is_retried(self):
        a, s = self.agent([text("好的")])
        s.broken_streams = 1
        from unittest import mock
        with mock.patch("time.sleep"):
            self.assertEqual(a.run("x"), "好的")
        self.assertEqual(len(s.requests), 2)

    def test_truncated_tool_args_reported_not_replayed(self):
        cut = [dict(use(0, "write_file", path="a")[0], _cut='{"path": "a", "conte')]
        a, s = self.agent([(cut, "max_tokens"), text("好的")])
        self.assertEqual(a.run("x"), "好的")
        self.assertEqual(s.rejected, [])
        self.assertIn("参数不完整", json.dumps(s.requests[1], ensure_ascii=False))

    def test_non_stream_and_effort_and_session_file(self):
        a, s = self.agent([use(0, "list_dir", path="."), text("ok")], stream=False, effort="high")
        a.session_dir = self.w / "s"
        self.assertEqual(a.run("x"), "ok")
        self.assertEqual(s.requests[0]["output_config"], {"effort": "high"})
        saved = next((self.w / "s").glob("*[0-9a-f].json")).read_text(encoding="utf-8")
        self.assertNotIn("signature", saved)
        b, s2 = self.agent([text("接着做完了")])                     # 恢复会话：没有思考内容也能继续
        b.load_session(next((self.w / "s").glob("*[0-9a-f].json")))
        self.assertEqual(b.run("继续"), "接着做完了")
        self.assertEqual(s2.rejected, [])


class MimoReasoning(unittest.TestCase):
    def test_reasoning_content_is_sent_back(self):
        w = Path(tempfile.mkdtemp())
        a, _ = make([Reply(reasoning="先列目录", tool_calls=[tc("list_dir", path=".")]), Reply(text="ok")], w)
        a.run("x")
        mimo = OpenAICompatProvider("mimo-v2.6-pro", "http://x/v1")._convert(a.messages)
        self.assertEqual([m["reasoning_content"] for m in mimo if m.get("tool_calls")], ["先列目录"])
        other = OpenAICompatProvider("gpt-x", "http://x/v1")._convert(a.messages)
        self.assertFalse(any("reasoning_content" in m for m in other))


if __name__ == "__main__":
    unittest.main()
