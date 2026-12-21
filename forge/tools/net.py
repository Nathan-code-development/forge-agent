"""接口测试类工具：http_request、load_test（并发压测）、isolation_check（多用户越权检查）、har_summary。

来源：AI Study Companion 的性能与并发测试（perf-kit）和多用户隔离测试（real_env_idor_check）。
压测和越权检查会对网站施加真实请求，只能对授权站点做：forge.toml 的 [testing] allowed_hosts，
或者本会话里由你亲自确认。"""
from __future__ import annotations

import csv
import json
import random
import re
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlparse

from . import Tool, ToolContext, truncate
from .httpkit import Session, fill, jget, login, mask_headers, pct

DESTRUCTIVE = ("DELETE", "PUT", "PATCH")


def _cfg_file(ctx: ToolContext, path: str) -> dict:
    p = ctx.resolve(path)
    if not p.exists():
        raise FileNotFoundError(f"找不到配置文件 {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _allowed(ctx: ToolContext) -> list:
    return list(ctx.config.get("testing", {}).get("allowed_hosts", []))


def _accounts(ctx: ToolContext, cfg: dict) -> list[dict]:
    import os
    if cfg.get("accounts_file"):
        p = ctx.resolve(cfg["accounts_file"])
        with p.open(encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if any(v.strip() for v in r.values() if v)]
    else:
        rows = list(cfg.get("accounts", []))
    for r in rows:                       # 密码可以写成环境变量名，避免明文进配置
        if r.get("password_env"):
            r["password"] = os.environ.get(r["password_env"], "")
    return rows


# ---------------------------------------------------------------- http_request
def http_request(ctx: ToolContext, method: str, url: str, json: dict | list | None = None,
                 body: str = "", headers: dict | None = None, session: str = "default",
                 timeout: int = 30, save_token: str = "", insecure: bool = False) -> str:
    method = method.upper()
    if method != "GET" and method != "HEAD":
        ok, why = ctx.perms.check_action(f"发送 {method} 请求", url, key="http-write")
        if not ok:
            raise PermissionError(why)
    sessions = ctx.__dict__.setdefault("_http_sessions", {})
    s = sessions.setdefault(session, Session())
    s.insecure = insecure
    r = s.request(method, url, json_body=json, data=body or None, headers=headers, timeout=timeout)
    if save_token and r.ok:
        tok = jget(r.json(), save_token)
        if tok:
            s.headers["Authorization"] = f"Bearer {tok}"
    keep = {k: v for k, v in r.headers.items()
            if k.lower() in ("content-type", "content-length", "retry-after", "location", "set-cookie",
                             "x-ratelimit-remaining", "x-request-id")}
    head = f"HTTP {r.status}  {r.ms:.0f}ms" + (f"  错误：{r.error}" if r.error else "")
    if save_token:
        head += "  （已保存 token 到会话 " + session + "）" if "Authorization" in s.headers else "  （没找到 token）"
    body_txt = r.text
    if "json" in r.headers.get("Content-Type", ""):
        try:
            import json as _j
            body_txt = _j.dumps(r.json(), ensure_ascii=False, indent=1)
        except Exception:
            pass
    return truncate(f"{head}\n响应头：{mask_headers(keep)}\n\n{body_txt}", ctx, limit=15000)


# ---------------------------------------------------------------- load_test
def _run_user(cfg, base, account, level, uidx, rows, lock, stop_at):
    s = Session(insecure=bool(cfg.get("insecure_tls")))
    timeouts = cfg.get("timeouts", {})
    tt = cfg.get("think_time_s", [0, 0])

    def rec(step, r, note=""):
        with lock:
            rows.append({"level": level, "user": uidx, "step": step, "status": r.status,
                         "ok": int(r.ok), "ms": round(r.ms, 1), "error": (r.error or note)[:200],
                         "t": round(time.time(), 3)})

    if cfg.get("login"):
        t0 = time.perf_counter()
        ok, err = login(s, base, cfg["login"], account, timeout=timeouts.get("login", 30))
        from .httpkit import Resp
        rec("login", Resp(200 if ok else 0, {}, b"", (time.perf_counter() - t0) * 1000, "" if ok else err))
        if not ok:
            return
    vars = {**account, **s.vars}
    for _ in range(int(cfg.get("iterations", 1))):
        if stop_at and time.time() > stop_at:
            break
        for st in cfg["steps"]:
            r = s.request(st.get("method", "GET"), base + fill(st["path"], vars),
                          json_body=fill(st.get("json"), vars) if st.get("json") is not None else None,
                          timeout=st.get("timeout", timeouts.get(st["name"], timeouts.get("default", 30))))
            note = ""
            exp = st.get("expect_status")
            if exp and r.status not in (exp if isinstance(exp, list) else [exp]):
                note = f"期望 {exp} 实得 {r.status}"
                r.error = r.error or note
            rec(st["name"], r, note)
            if r.ok:
                for k, p in (st.get("extract") or {}).items():
                    v = jget(r.json(), p)
                    if v is not None:
                        vars[k] = v
            elif st.get("stop_on_fail", True):
                break
            if tt and tt[1] > 0:
                time.sleep(random.uniform(tt[0], tt[1]))


def _stats(rows):
    lat = [r["ms"] for r in rows]
    n = len(rows)
    ok = sum(r["ok"] for r in rows)
    codes = Counter(r["status"] for r in rows)
    return {"requests": n, "ok": ok, "error_rate_pct": round(100 * (n - ok) / n, 1) if n else 0,
            "timeouts": sum(1 for r in rows if r["error"].startswith("timeout")),
            "http_429": codes.get(429, 0), "http_5xx": sum(v for k, v in codes.items() if k >= 500),
            "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99),
            "max_ms": round(max(lat), 1) if lat else None}


def load_test(ctx: ToolContext, scenario: str, levels: list | None = None, out_dir: str = "",
              dry_run: bool = False) -> str:
    cfg = _cfg_file(ctx, scenario)
    base = cfg["base_url"].rstrip("/")
    levels = [int(x) for x in (levels or cfg.get("levels", [1, 2, 5, 10]))]
    cap = int(ctx.config.get("testing", {}).get("max_concurrency", 50))
    if max(levels) > cap:
        return f"并发 {max(levels)} 超过上限 {cap}（forge.toml [testing] max_concurrency）。"
    accounts = _accounts(ctx, cfg) or [{}]
    plan = (f"目标 {base}，并发档位 {levels}，每用户 {cfg.get('iterations', 1)} 轮 × {len(cfg['steps'])} 步，"
            f"账号 {len(accounts)} 个" + ("（不够时会复用）" if len(accounts) < max(levels) else ""))
    if dry_run:
        return "演练模式，不发请求。\n" + plan
    ok, why = ctx.perms.check_target(base, "并发压测", _allowed(ctx))
    if not ok:
        raise PermissionError(why)
    run_id = time.strftime("run-%Y%m%d-%H%M%S")
    out = ctx.resolve(out_dir or f"results/{run_id}")
    out.mkdir(parents=True, exist_ok=True)
    rows, lock = [], threading.Lock()
    probe_rows = []
    stop_probe = threading.Event()
    probe = cfg.get("probe")
    if probe:   # 可用性探针：没有服务器权限时，从外部看服务是否中断/变慢
        def probe_loop():
            ps = Session(insecure=bool(cfg.get("insecure_tls")))
            if cfg.get("login") and accounts:
                login(ps, base, cfg["login"], accounts[0])
            while not stop_probe.is_set():
                r = ps.request("GET", base + probe["path"], timeout=10)
                probe_rows.append({"t": round(time.time(), 3), "status": r.status, "ms": round(r.ms, 1), "ok": int(r.ok)})
                stop_probe.wait(float(probe.get("interval_s", 2)))
        threading.Thread(target=probe_loop, daemon=True).start()
    level_meta = []
    for li, n in enumerate(levels):
        ctx.ui.info(f"压测档位 {n} 个并发用户…")
        t0 = time.time()
        stop_at = t0 + float(cfg["max_level_seconds"]) if cfg.get("max_level_seconds") else None
        ths = []
        for u in range(n):
            th = threading.Thread(target=_run_user, args=(cfg, base, accounts[u % len(accounts)], n, u, rows, lock, stop_at))
            th.start()
            ths.append(th)
            if cfg.get("ramp_up_s"):
                time.sleep(float(cfg["ramp_up_s"]) / max(1, n))
        for th in ths:
            th.join()
        level_meta.append({"level": n, "start": t0, "end": time.time()})
        if li < len(levels) - 1 and cfg.get("cooldown_s"):
            time.sleep(float(cfg["cooldown_s"]))
    stop_probe.set()
    # ---- 汇总
    with (out / "requests.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["level", "user", "step", "status", "ok", "ms", "error", "t"])
        w.writeheader()
        w.writerows(rows)
    summary = {"run_id": run_id, "base_url": base, "levels": []}
    md = [f"# 压测结果 {run_id}", f"目标：{base}", "",
          "| 并发 | 请求数 | 成功 | 错误率 | 超时 | 429 | 5xx | P50 ms | P95 ms | P99 ms | 吞吐 req/s |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    by_level = defaultdict(list)
    for r in rows:
        by_level[r["level"]].append(r)
    for lm in level_meta:
        lr = by_level[lm["level"]]
        st = _stats(lr)
        dur = max(0.001, lm["end"] - lm["start"])
        st.update(level=lm["level"], duration_s=round(dur, 1), throughput_rps=round(len(lr) / dur, 2))
        steps = defaultdict(list)
        for r in lr:
            steps[r["step"]].append(r)
        st["steps"] = {k: _stats(v) for k, v in steps.items()}
        if probe_rows:
            pw = [p for p in probe_rows if lm["start"] <= p["t"] <= lm["end"]]
            st["probe"] = {"samples": len(pw), "fail": sum(1 for p in pw if not p["ok"]),
                           "p50_ms": pct([p["ms"] for p in pw], 50), "p95_ms": pct([p["ms"] for p in pw], 95)}
        summary["levels"].append(st)
        md.append(f"| {st['level']} | {st['requests']} | {st['ok']} | {st['error_rate_pct']}% | {st['timeouts']} | "
                  f"{st['http_429']} | {st['http_5xx']} | {st['p50_ms']} | {st['p95_ms']} | {st['p99_ms']} | {st['throughput_rps']} |")
    md += ["", "## 各步骤（按并发档位）", "", "| 并发 | 步骤 | 请求 | 错误率 | P50 | P95 | 主要错误 |", "|---|---|---|---|---|---|---|"]
    for st in summary["levels"]:
        for name, s in st["steps"].items():
            errs = Counter(r["error"].split(":")[0] or str(r["status"]) for r in by_level[st["level"]]
                           if r["step"] == name and not r["ok"])
            top = "、".join(f"{k}×{v}" for k, v in errs.most_common(2))
            md.append(f"| {st['level']} | {name} | {s['requests']} | {s['error_rate_pct']}% | {s['p50_ms']} | {s['p95_ms']} | {top} |")
    if probe_rows:
        md += ["", "## 可用性探针（负载期间轻量接口的响应）", "", "| 并发 | 采样 | 失败 | P50 | P95 |", "|---|---|---|---|---|"]
        for st in summary["levels"]:
            p = st.get("probe", {})
            md.append(f"| {st['level']} | {p.get('samples')} | {p.get('fail')} | {p.get('p50_ms')} | {p.get('p95_ms')} |")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "summary.md").write_text("\n".join(md), encoding="utf-8")
    return truncate("\n".join(md) + f"\n\n明细：{out / 'requests.csv'}\n汇总：{out / 'summary.json'}", ctx)


# ---------------------------------------------------------------- isolation_check
def _empty(j) -> bool:
    """[]、{}、null，或 {"items": [], "total": 0} 这种"包了一层的空列表"都算空。"""
    if j in (None, [], {}, ""):
        return True
    if isinstance(j, dict):
        vals = [v for k, v in j.items() if k not in ("total", "count", "page", "size", "ok", "success")]
        return bool(vals) and all(v in (None, [], {}, "") for v in vals)
    return False


def isolation_check(ctx: ToolContext, config: str, allow_destructive: bool = False) -> str:
    cfg = _cfg_file(ctx, config)
    base = cfg["base_url"].rstrip("/")
    ok, why = ctx.perms.check_target(base, "多用户越权检查", _allowed(ctx))
    if not ok:
        raise PermissionError(why)
    if allow_destructive:
        ok, why = ctx.perms.check_action("越权检查包含 DELETE/PUT/PATCH 用例",
                                         "会尝试以 A 的身份删除/修改 B 的数据（如果系统有漏洞，数据真的会被删）。只应在测试环境做。",
                                         auto_ok=False)
        if not ok:
            raise PermissionError(why)
    accts = {a.get("tag") or k: a for k, a in zip("AB", _accounts(ctx, cfg))}
    if len(accts) < 2:
        return "需要两个账号（A 和 B）。"
    users = {}
    for tag, acc in accts.items():
        s = Session(insecure=bool(cfg.get("insecure_tls")))
        good, err = login(s, base, cfg["login"], acc)
        if not good:
            return f"{tag} {err}"
        users[tag] = {"s": s, "acc": acc, "inv": {}, "listings": {}}
    results = []

    def check(cid, desc, status, detail=""):
        results.append({"id": cid, "check": desc, "status": status, "detail": str(detail)[:300]})

    # 1) 清点每个账号自己的资源
    for tag, u in users.items():
        for inv in cfg.get("inventory", []):
            r = u["s"].request(inv.get("method", "GET"), base + fill(inv["path"], u["s"].vars), timeout=60)
            u["listings"][inv["name"]] = r.text
            ids = jget(r.json(), inv["ids"]) if r.ok else []
            u["inv"][inv["name"]] = [i for i in (ids if isinstance(ids, list) else [ids]) if i is not None]
    a, b = users["A"], users["B"]
    check("setup", "A、B 是两个不同账号",
          "PASS" if a["s"].vars.get("user_id") != b["s"].vars.get("user_id") or "user_id_path" not in cfg["login"] else "FAIL",
          (a["s"].vars.get("user_id"), b["s"].vars.get("user_id")))
    # 2) 内容交叉：A 的列表里不应出现 B 的专属标记词，反之亦然
    for att, vic in (("A", "B"), ("B", "A")):
        marker = users[vic]["acc"].get("marker")
        if not marker:
            continue
        for name, txt in users[att]["listings"].items():
            check(f"content-{att}-{name}", f"{att} 的 {name} 列表里不含 {vic} 的标记词",
                  "FAIL" if marker in txt else "PASS", f"标记词 {marker!r}" if marker in txt else "")
    # 3) 越权访问：拿对方的 id 去请求
    for att, vic in (("A", "B"), ("B", "A")):
        U, V = users[att], users[vic]
        vars = {"self_user_id": U["s"].vars.get("user_id"), "victim_user_id": V["s"].vars.get("user_id")}
        for name, ids in V["inv"].items():
            vars[f"victim:{name}"] = ids[0] if ids else 999999999
        for name, ids in U["inv"].items():
            vars[f"self:{name}"] = ids[0] if ids else 0
        vmarker = V["acc"].get("marker")
        for i, pr in enumerate(cfg.get("probes", [])):
            m = pr.get("method", "GET").upper()
            path = fill(pr["path"], vars)
            cid = f"idor-{att}->{vic}-{i:02d}"
            if m in DESTRUCTIVE and not allow_destructive:
                check(cid, f"{m} {path}", "SKIP", "破坏性用例，需 allow_destructive=true")
                continue
            if any(f"{{victim:{n}}}" in json.dumps(pr) for n, ids in V["inv"].items() if not ids):
                check(cid, f"{m} {path}", "SKIP", f"{vic} 没有这类资源，先让 {vic} 创建一个")
                continue
            r = U["s"].request(m, base + path, json_body=fill(pr.get("json"), vars) if pr.get("json") is not None else None,
                               timeout=pr.get("timeout", 120))
            for _ in range(2):
                if r.status != 429:
                    break
                time.sleep(int(r.headers.get("Retry-After", "20") or 20) + 1)
                r = U["s"].request(m, base + path, json_body=fill(pr.get("json"), vars) if pr.get("json") is not None else None,
                                   timeout=pr.get("timeout", 120))
            if r.status in (400, 401, 403, 404, 409, 422):
                st, d = "PASS", f"HTTP {r.status}"
            elif r.ok and vmarker and vmarker in r.text:
                st, d = "FAIL", f"HTTP {r.status}，响应里出现了 {vic} 的标记词（内容泄露）"
            elif r.ok and _empty(r.json()):
                st, d = "PASS", f"HTTP {r.status} 返回空结果（按用户过滤后为空）"
            elif r.ok and "{victim:" in pr["path"]:
                # URL 里直接用了对方的资源 id，还能成功 → 直接越权
                st, d = "FAIL", f"HTTP {r.status}：{att} 用 {vic} 的资源 id 访问成功（越权）。响应：{r.text[:150]}"
            elif r.ok and vmarker:
                # 对方身份只出现在请求体里（如 user_id）：成功返回但没有对方数据 = 服务端忽略了伪造的身份
                own = U["acc"].get("marker")
                st, d = "PASS", (f"HTTP {r.status}，没有出现 {vic} 的数据"
                                 + (f"（返回的是 {att} 自己的数据，说明服务端用的是 token 里的身份）" if own and own in r.text else ""))
            elif r.ok:
                st, d = "WARN", f"HTTP {r.status}：请求成功但没配置标记词，无法判断是否拿到了 {vic} 的数据，请人工确认。响应：{r.text[:150]}"
            else:
                st, d = "WARN", f"HTTP {r.status} {r.error}（不是泄露，但是错误）"
            check(cid, f"{att} 用 {vic} 的 id：{m} {path}", st, d)
    run = time.strftime("%Y%m%d-%H%M%S")
    out = ctx.resolve(cfg.get("out_dir", "results"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"isolation-{run}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    cnt = Counter(r["status"] for r in results)
    md = [f"# 多用户隔离检查 {run}", f"目标：{base}",
          f"结果：PASS {cnt['PASS']} · FAIL {cnt['FAIL']} · WARN {cnt['WARN']} · SKIP {cnt['SKIP']}", "",
          "| 编号 | 检查 | 结果 | 说明 |", "|---|---|---|---|"]
    order = {"FAIL": 0, "WARN": 1, "SKIP": 2, "PASS": 3}
    for r in sorted(results, key=lambda x: order[x["status"]]):
        md.append(f"| {r['id']} | {r['check']} | {r['status']} | {r['detail'].replace('|', '/')} |")
    (out / f"isolation-{run}.md").write_text("\n".join(md), encoding="utf-8")
    return truncate("\n".join(md) + f"\n\n已保存：{out / f'isolation-{run}.md'}", ctx)


# ---------------------------------------------------------------- har_summary
STATIC = re.compile(r"\.(js|css|png|jpe?g|gif|svg|ico|woff2?|ttf|map|webp)(\?|$)", re.I)
IDSEG = re.compile(r"^(\d+|[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{24,})$", re.I)


def har_summary(ctx: ToolContext, path: str, include_static: bool = False, write_scenario: str = "") -> str:
    data = json.loads(ctx.resolve(path).read_text(encoding="utf-8", errors="replace"))
    entries = data.get("log", {}).get("entries", [])
    groups: dict = {}
    order = []
    hosts = Counter()
    for e in entries:
        req, res = e.get("request", {}), e.get("response", {})
        u = urlparse(req.get("url", ""))
        if not include_static and STATIC.search(u.path):
            continue
        hosts[f"{u.scheme}://{u.netloc}"] += 1
        tmpl = "/".join("{id}" if IDSEG.match(seg) else seg for seg in u.path.split("/"))
        key = (req.get("method", "GET"), tmpl)
        if key not in groups:
            order.append(key)
            groups[key] = {"n": 0, "status": Counter(), "ms": [], "auth": set(), "ctype": set(), "example": None}
        g = groups[key]
        g["n"] += 1
        g["status"][res.get("status")] += 1
        g["ms"].append(float(e.get("time") or 0))
        names = {h["name"].lower() for h in req.get("headers", [])}
        if "authorization" in names:
            g["auth"].add("Bearer/Authorization")
        if "cookie" in names:
            g["auth"].add("Cookie")
        pd = req.get("postData") or {}
        if pd.get("mimeType"):
            g["ctype"].add(pd["mimeType"].split(";")[0])
        if g["example"] is None and pd.get("text"):
            g["example"] = pd["text"][:200]
    lines = [f"HAR：{len(entries)} 个请求；主机：{dict(hosts.most_common(5))}", "",
             "| # | 方法 | 路径模板 | 次数 | 状态码 | 平均 ms | 最大 ms | 鉴权 | 请求体 |", "|---|---|---|---|---|---|---|---|---|"]
    for i, k in enumerate(order, 1):
        g = groups[k]
        avg = sum(g["ms"]) / len(g["ms"]) if g["ms"] else 0
        lines.append(f"| {i} | {k[0]} | {k[1]} | {g['n']} | {dict(g['status'])} | {avg:.0f} | {max(g['ms'] or [0]):.0f} | "
                     f"{'/'.join(sorted(g['auth'])) or '-'} | {'/'.join(sorted(g['ctype'])) or '-'} |")
    slow = sorted(order, key=lambda k: -max(groups[k]["ms"] or [0]))[:5]
    lines += ["", "最慢的接口：" + "；".join(f"{k[0]} {k[1]} {max(groups[k]['ms']):.0f}ms" for k in slow)]
    lines.append("（敏感头的值没有输出；HAR 里含登录 token/cookie，别外传原文件）")
    if write_scenario:
        base = hosts.most_common(1)[0][0] if hosts else "https://example.com"
        steps = [{"name": re.sub(r"\W+", "_", f"{m}_{t}").strip("_").lower()[:40], "method": m,
                  "path": t.replace("{id}", "{id}"), "timeout": 60}
                 for m, t in order if "/api/" in t and m in ("GET", "POST")][:20]
        sc = {"base_url": base, "levels": [1, 2, 5, 10], "iterations": 1, "think_time_s": [1, 2],
              "ramp_up_s": 3, "cooldown_s": 30, "accounts_file": "accounts.csv",
              "login": {"method": "POST", "path": "/api/login", "json": {"email": "{email}", "password": "{password}"},
                        "token_path": "token"},
              "probe": {"path": "/api/me", "interval_s": 2},
              "steps": steps,
              "_说明": "这是从 HAR 自动生成的草稿：路径里的 {id} 需要换成用 extract 取到的变量，登录接口和 token 位置也要核对。"}
        out = ctx.resolve(write_scenario)
        out.write_text(json.dumps(sc, ensure_ascii=False, indent=1), encoding="utf-8")
        lines.append(f"压测场景草稿已写入：{out}")
    return truncate("\n".join(lines), ctx)


OBJ = {"type": "object"}
TOOLS = [
    Tool("http_request",
         "发一个 HTTP 请求并返回状态码、关键响应头和响应体（JSON 会格式化）。session 名相同的请求共享 cookie 和 token；"
         "save_token 给出登录响应里 token 的 JSON 路径（如 token 或 data.access_token），之后同一会话自动带 Bearer。"
         "用于调试接口、核对部署是否生效。非 GET 请求需要确认。",
         {"type": "object", "properties": {
             "method": {"type": "string"}, "url": {"type": "string"}, "json": {"description": "JSON 请求体"},
             "body": {"type": "string"}, "headers": OBJ, "session": {"type": "string"},
             "timeout": {"type": "integer"}, "save_token": {"type": "string"}, "insecure": {"type": "boolean"}},
          "required": ["method", "url"]}, http_request, "net"),
    Tool("load_test",
         "按场景文件（JSON）做并发压测：每个并发用户登录后按步骤执行，逐档位（如 1/2/5/10）统计 P50/P95/P99、"
         "错误率、超时、429、5xx、吞吐，可选可用性探针。结果写到 results/<run-id>/（requests.csv、summary.json、summary.md）。"
         "场景字段：base_url, levels, iterations, accounts_file(csv: email,password), login{path,json,token_path,user_id_path}, "
         "steps[{name,method,path,json,timeout,extract{变量:JSON路径},expect_status}], think_time_s, ramp_up_s, cooldown_s, probe{path,interval_s}。"
         "路径和 JSON 里可用 {email}{password}{变量}。只能对授权站点做；先用 dry_run=true 看计划。",
         {"type": "object", "properties": {
             "scenario": {"type": "string", "description": "场景 JSON 文件路径"},
             "levels": {"type": "array", "items": {"type": "integer"}},
             "out_dir": {"type": "string"}, "dry_run": {"type": "boolean"}}, "required": ["scenario"]},
         load_test, "net"),
    Tool("isolation_check",
         "多用户隔离（越权/IDOR）检查：A、B 两个账号各自登录并清点自己的资源，再互相拿对方的 id 去访问，"
         "同时检查对方的专属标记词有没有出现在自己的列表里。逐项 PASS/FAIL/WARN/SKIP，报告写到 results/。"
         "配置字段：base_url, accounts[{tag,email,password|password_env,marker}], login{...,user_id_path}, "
         "inventory[{name,path,ids}], probes[{method,path,json}]，路径中用 {victim:资源名} {self:资源名} {victim_user_id} {self_user_id}。"
         "DELETE/PUT/PATCH 默认跳过，allow_destructive=true 且你确认后才执行。只能在授权的测试环境做。",
         {"type": "object", "properties": {"config": {"type": "string"}, "allow_destructive": {"type": "boolean"}},
          "required": ["config"]}, isolation_check, "net"),
    Tool("har_summary",
         "分析浏览器导出的 HAR 文件：按 方法+路径模板 归并接口，统计次数、状态码、耗时、鉴权方式，找出最慢的接口；"
         "write_scenario 给路径时顺便生成压测场景草稿。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "include_static": {"type": "boolean"}, "write_scenario": {"type": "string"}},
          "required": ["path"]}, har_summary, "read"),
]
