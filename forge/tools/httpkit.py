"""HTTP 小工具库（零依赖）：会话、模板替换、JSON 路径取值、分位数。
被 http_request / load_test / isolation_check 共用。"""
from __future__ import annotations

import http.cookiejar
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

UA = "Forge-Agent/0.2 (+testing)"


@dataclass
class Resp:
    status: int
    headers: dict
    body: bytes
    ms: float
    error: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        try:
            return json.loads(self.body or b"null")
        except Exception:
            return None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and not self.error


@dataclass
class Session:
    headers: dict = field(default_factory=dict)
    jar: http.cookiejar.CookieJar = field(default_factory=http.cookiejar.CookieJar)
    vars: dict = field(default_factory=dict)
    insecure: bool = False

    def request(self, method: str, url: str, json_body=None, data=None, headers=None,
                timeout: float = 30) -> Resp:
        h = {"User-Agent": UA, **self.headers, **(headers or {})}
        body = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        elif data is not None:
            body = data if isinstance(data, bytes) else str(data).encode("utf-8")
        req = urllib.request.Request(url, data=body, method=method.upper(), headers=h)
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if self.insecure:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        opener = urllib.request.build_opener(*handlers)
        t0 = time.perf_counter()
        try:
            with opener.open(req, timeout=timeout) as r:
                b = r.read()
                return Resp(r.status, dict(r.headers), b, (time.perf_counter() - t0) * 1000)
        except urllib.error.HTTPError as e:
            b = e.read() if hasattr(e, "read") else b""
            return Resp(e.code, dict(e.headers or {}), b, (time.perf_counter() - t0) * 1000)
        except Exception as e:  # noqa: BLE001  超时、连接被拒等
            kind = "timeout" if "timed out" in str(e).lower() else type(e).__name__
            return Resp(0, {}, b"", (time.perf_counter() - t0) * 1000, error=f"{kind}: {e}")


def fill(obj, vars: dict):
    """把字符串里的 {name} 换成变量值；整串恰好是 {name} 时保留原类型（数字/列表）。"""
    if isinstance(obj, str):
        m = re.fullmatch(r"\{([\w.:-]+)\}", obj)
        if m and m.group(1) in vars:
            return vars[m.group(1)]
        return re.sub(r"\{([\w.:-]+)\}", lambda mm: str(vars.get(mm.group(1), mm.group(0))), obj)
    if isinstance(obj, list):
        return [fill(x, vars) for x in obj]
    if isinstance(obj, dict):
        return {k: fill(v, vars) for k, v in obj.items()}
    return obj


def jget(data, path: str):
    """取值：a.b.0.c；a[*].id 返回列表；取不到返回 None。"""
    if not path:
        return data
    parts = re.findall(r"[^.\[\]]+|\[\*\]", path.replace("[*]", ".[*]"))
    cur = [data]
    star = False
    for p in parts:
        nxt = []
        for c in cur:
            if p == "[*]":
                star = True
                if isinstance(c, list):
                    nxt.extend(c)
            elif isinstance(c, dict) and p in c:
                nxt.append(c[p])
            elif isinstance(c, list) and p.lstrip("-").isdigit() and -len(c) <= int(p) < len(c):
                nxt.append(c[int(p)])
        cur = nxt
    if star:
        return cur
    return cur[0] if cur else None


def pct(vals: list, p: float):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 1)


def mask_headers(h: dict) -> dict:
    out = {}
    for k, v in h.items():
        if k.lower() in ("authorization", "cookie", "set-cookie", "x-api-key", "api-key"):
            out[k] = (str(v)[:10] + "…(已隐藏)") if v else v
        else:
            out[k] = v
    return out


def login(sess: Session, base: str, spec: dict, account: dict, timeout=30) -> tuple[bool, str]:
    """按配置登录：成功后把 token 放进会话头，把 user_id 等存进会话变量。"""
    vars = {**account}
    r = sess.request(spec.get("method", "POST"), base + fill(spec["path"], vars),
                     json_body=fill(spec.get("json"), vars) if spec.get("json") is not None else None,
                     timeout=timeout)
    if not r.ok:
        return False, f"登录失败 HTTP {r.status} {r.error} {r.text[:200]}"
    data = r.json()
    if spec.get("token_path"):
        tok = jget(data, spec["token_path"])
        if not tok:
            return False, f"登录返回里找不到 token（{spec['token_path']}）"
        sess.headers[spec.get("auth_header", "Authorization")] = spec.get("auth_prefix", "Bearer ") + str(tok)
    if spec.get("user_id_path"):
        sess.vars["user_id"] = jget(data, spec["user_id_path"])
    for k, p in (spec.get("extract") or {}).items():
        sess.vars[k] = jget(data, p)
    return True, ""
