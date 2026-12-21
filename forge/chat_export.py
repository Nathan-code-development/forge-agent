"""把 claude.ai 的对话导出成 Markdown 包（就是你一直上传给我的那种格式）。

  forge export-chat https://claude.ai/chat/<id> [--out 目录] [--max-file-mb 50] [--no-files] [--zip]
  forge export-chat conversations.json            # 也支持 claude.ai「设置 → 导出数据」得到的官方导出文件

工作方式：用 Playwright 打开一个独立的浏览器配置（~/.forge/browser-profile），第一次需要你在里面手动登录
claude.ai（Forge 不碰你的密码），之后复用登录状态，用网页自己的数据接口只读地取回对话 JSON 和附件。
注意：这些是 claude.ai 网页内部使用的接口，不是公开 API，网站改版后可能失效；失效时请改用官方的「导出数据」。"""
from __future__ import annotations

import json
import shutil
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
BASE = os.environ.get("FORGE_CLAUDE_BASE", "https://claude.ai")   # 只有测试会改它
CHAT_RE = re.compile(r"claude\.ai/chat/([0-9a-f-]{36})")


def _t(s: str) -> str:
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)
        return f"{d.year}/{d.month}/{d.day} {d:%H:%M:%S}"
    except ValueError:
        return s


def main_path(conv: dict) -> list[dict]:
    """沿 current_leaf 往回走，得到界面上显示的那条分支（编辑/重试产生的旁支不导出）。"""
    msgs = conv.get("chat_messages", [])
    by = {m["uuid"]: m for m in msgs if m.get("uuid")}
    leaf = conv.get("current_leaf_message_uuid")
    if leaf and leaf in by:
        path, cur = [], leaf
        while cur in by:
            path.append(by[cur])
            cur = by[cur].get("parent_message_uuid")
        return list(reversed(path))
    return sorted(msgs, key=lambda m: (m.get("index", 0), m.get("created_at", "")))


def safe_name(s: str, n: int = 80) -> str:
    s = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", s).strip(" ._")
    return (s or "untitled")[:n]


def _defuse(s: str) -> str:
    """工具输出里可能夹着别的导出文件的 <details> 标记，会把外层折叠块提前截断——加零宽字符使其失效。"""
    return s.replace("</details>", "</details\u200b>").replace("<details>", "<details\u200b>")


def _fence(s: str) -> str:
    n = max([len(x) for x in re.findall(r"`{3,}", s)] + [2]) + 1
    return "`" * n


def _tool_result_text(c: dict) -> str:
    parts = []
    for x in c.get("content") or []:
        if isinstance(x, dict):
            if x.get("type") == "text":
                parts.append(x.get("text", ""))
            elif x.get("type") == "image":
                parts.append("[图片]")
            else:
                parts.append(json.dumps(x, ensure_ascii=False)[:500])
        else:
            parts.append(str(x))
    return "\n".join(parts)


def conversation_to_markdown(conv: dict, file_map: dict | None = None, max_tool_chars: int = 4000,
                             include_tools: bool = True, include_thinking: bool = False) -> str:
    """file_map: file_uuid/attachment id → 相对路径（attachments/xx_name）。"""
    file_map = file_map or {}
    path = main_path(conv)
    cid = conv.get("uuid", "")
    out = [f"# {conv.get('name') or '未命名对话'}", "",
           f"- 对话 ID：`{cid}`", f"- 模型：{conv.get('model', '')}",
           f"- 创建时间：{_t(conv.get('created_at', ''))}", f"- 最后更新：{_t(conv.get('updated_at', ''))}",
           f"- 原始链接：https://claude.ai/chat/{cid}", f"- 消息数：{len(path)}", "",
           "> 说明：用户与 Claude 的正文完整保留；Claude 的工具调用与返回结果放在可折叠的“详情”块里。附件位于 `attachments/` 文件夹。",
           "", "---", ""]
    for i, m in enumerate(path, 1):
        who = "👤 用户" if m.get("sender") == "human" else "🤖 Claude"
        out += [f"## {who} · 第 {i} 条 · {_t(m.get('created_at', ''))}", ""]
        blocks = m.get("content") or []
        if not blocks and m.get("text"):
            blocks = [{"type": "text", "text": m["text"]}]
        for c in blocks:
            t = c.get("type")
            if t == "text" and c.get("text", "").strip():
                out += [c["text"].rstrip(), ""]
            elif t == "thinking" and include_thinking:
                summ = "；".join(s.get("summary", "") for s in c.get("summaries") or [])
                body = c.get("thinking") or summ
                if body:
                    out += ["<details><summary>💭 思考</summary>", "", body, "", "</details>", ""]
            elif t == "tool_use" and include_tools:
                inp = _defuse(json.dumps(c.get("input", {}), ensure_ascii=False, indent=2))
                if len(inp) > max_tool_chars:
                    inp = inp[:max_tool_chars] + "\n…（已截断）"
                f = _fence(inp)
                out += [f"<details><summary>🔧 工具调用：{c.get('name', '')}</summary>", "", f + "json", inp, f, "", "</details>", ""]
            elif t == "tool_result" and include_tools:
                txt = _defuse(_tool_result_text(c))
                if len(txt) > max_tool_chars:
                    txt = txt[:max_tool_chars] + "\n…（已截断）"
                f = _fence(txt)
                err = "（出错）" if c.get("is_error") else ""
                out += [f"<details><summary>📤 工具结果{err}：{c.get('name', '')}</summary>", "", f, txt, f, "", "</details>", ""]
            elif t == "image":
                u = c.get("file_uuid")
                out += [f"![图片]({file_map[u]})" if u in file_map else "[图片]", ""]
        for a in m.get("attachments") or []:
            key = a.get("id") or a.get("file_name")
            rel = file_map.get(key)
            size = a.get("file_size")
            if rel:
                out += [f"📎 粘贴/附件文本：[{a.get('file_name', '')}]({rel})", ""]
            elif size == 0:
                out += [f"📎 粘贴/附件文本：{a.get('file_name', '')}（0 字节，空文件）", ""]
        for fobj in m.get("files") or m.get("files_v2") or []:
            u = fobj.get("file_uuid") or fobj.get("uuid")
            name = fobj.get("file_name", "")
            rel = file_map.get(u)
            size = fobj.get("size_bytes")
            sz = f"（{size / 1024:.1f} KB）" if isinstance(size, int) and size < 1 << 20 else (
                f"（{size / (1 << 20):.1f} MB）" if isinstance(size, int) else "")
            if rel and fobj.get("file_kind") == "image":
                out += [f"![{name}]({rel})", ""]
            elif rel:
                out += [f"📎 文件：[{name}]({rel}){sz}", ""]
            else:
                out += [f"📎 文件：{name}{sz}（未下载）", ""]
        out += ["---", ""]
    return "\n".join(out)


def collect_files(conv: dict) -> tuple[dict, list[dict]]:
    """返回 (file_uuid → 元数据, 带正文的粘贴附件列表)。只看主分支。"""
    files, pasted = {}, []
    for m in main_path(conv):
        for f in m.get("files") or m.get("files_v2") or []:
            u = f.get("file_uuid") or f.get("uuid")
            if u:
                files[u] = f
        for c in m.get("content") or []:
            if c.get("type") == "image" and c.get("file_uuid"):
                files.setdefault(c["file_uuid"], {"file_name": f"{c['file_uuid'][:8]}.png", "file_kind": "image"})
        for a in m.get("attachments") or []:
            if a.get("extracted_content"):
                pasted.append(a)
    return files, pasted


def write_package(conv: dict, out_root: Path, blobs: dict | None = None, skipped: dict | None = None,
                  make_zip: bool = False, unique: bool = False, **md_opts) -> Path:
    """blobs: file_uuid → bytes。把 Markdown 和附件写成 <标题>_对话记录/ 目录（可选再打成 zip）。"""
    blobs = blobs or {}
    folder = out_root / f"{safe_name(conv.get('name') or 'chat')}_对话记录"
    if unique and folder.exists():
        k = 2
        while (out_root / f"{folder.name}_{k}").exists():
            k += 1
        folder = out_root / f"{folder.name}_{k}"
    att = folder / "attachments"
    att.mkdir(parents=True, exist_ok=True)
    files, pasted = collect_files(conv)
    fmap, n = {}, 0
    for u, meta in files.items():
        if u in blobs:
            n += 1
            name = f"{n:02d}_{safe_name(meta.get('file_name') or u, 120)}"
            if isinstance(blobs[u], Path):
                shutil.copyfile(blobs[u], att / name)
            else:
                (att / name).write_bytes(blobs[u])
            fmap[u] = f"attachments/{name}"
    for a in pasted:
        n += 1
        name = f"{n:02d}_{safe_name(a.get('file_name') or 'pasted.txt', 120)}"
        if not Path(name).suffix:
            name += ".txt"
        (att / name).write_text(a["extracted_content"], encoding="utf-8")
        fmap[a.get("id") or a.get("file_name")] = f"attachments/{name}"
    md = conversation_to_markdown(conv, fmap, **md_opts)
    if skipped:
        md += "\n## 附录：未下载的附件\n\n" + "\n".join(f"- {files.get(u, {}).get('file_name', u)}：{why}"
                                                   for u, why in skipped.items()) + "\n"
    (folder / "对话记录.md").write_text(md, encoding="utf-8")
    (folder / "conversation.json").write_text(json.dumps(conv, ensure_ascii=False), encoding="utf-8")
    if not make_zip:
        return folder
    zp = folder.with_suffix(".zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in folder.rglob("*"):
            if f.is_file() and f.name != "conversation.json":
                z.write(f, f.relative_to(out_root).as_posix())
    return zp


# ---------------------------------------------------------------- 取数据
def _ts(v) -> str:
    """各家时间戳格式不同：ISO 字符串 / Unix 秒 / 毫秒 → ISO 字符串。"""
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        if v > 1e12:
            v = v / 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return str(v)


def _text_of(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_text_of(x) for x in content if x is not None and _text_of(x))
    if isinstance(content, dict):
        for k in ("parts", "text", "content", "result"):
            if k in content:
                return _text_of(content[k])
    return ""


def _msg(uid, parent, sender, text, ts, thinking: str = "") -> dict:
    content = []
    if thinking:
        content.append({"type": "thinking", "thinking": thinking, "summaries": []})
    content.append({"type": "text", "text": text})
    return {"uuid": uid, "parent_message_uuid": parent, "sender": sender, "created_at": _ts(ts),
            "content": content, "attachments": [], "files": []}


def _from_mapping(c: dict) -> dict:
    """ChatGPT / DeepSeek 等用 mapping 树存对话的导出格式。"""
    mp = c["mapping"]
    leaf = c.get("current_node") or c.get("current_leaf") or c.get("current_message_id")
    if leaf not in mp:   # 没有当前节点：取最深的一条分支
        leaf = max(mp, key=lambda k: _depth(mp, k))
    chain, cur = [], leaf
    while cur in mp:
        chain.append(mp[cur])
        cur = mp[cur].get("parent")
    msgs, prev = [], None
    for node in reversed(chain):
        m = node.get("message") or {}
        nid = str(node.get("id") or m.get("id") or len(msgs))
        ts = m.get("create_time") or m.get("inserted_at") or node.get("inserted_at")
        frags = m.get("fragments")
        if frags:      # DeepSeek：一条消息由若干片段组成（REQUEST / THINK / RESPONSE / SEARCH …）
            req = "\n".join(_text_of(f.get("content")) for f in frags if str(f.get("type", "")).upper() == "REQUEST")
            think = "\n".join(_text_of(f.get("content")) for f in frags if str(f.get("type", "")).upper() == "THINK")
            resp = "\n".join(_text_of(f.get("content")) for f in frags if str(f.get("type", "")).upper() == "RESPONSE")
            if req.strip():
                msgs.append(_msg(nid + "-q", prev, "human", req, ts))
                prev = nid + "-q"
            if resp.strip() or think.strip():
                msgs.append(_msg(nid + "-a", prev, "assistant", resp, ts, think))
                prev = nid + "-a"
            continue
        role = (m.get("author") or {}).get("role") or m.get("role") or ""
        text = _text_of(m.get("content"))
        if role in ("system", "tool") or not text.strip():
            continue
        msgs.append(_msg(nid, prev, "human" if role in ("user", "human") else "assistant", text, ts))
        prev = nid
    return {"uuid": str(c.get("id") or c.get("conversation_id") or c.get("uuid") or ""),
            "name": c.get("title") or c.get("name") or "未命名对话", "model": c.get("default_model_slug") or c.get("model", ""),
            "created_at": _ts(c.get("create_time") or c.get("inserted_at")),
            "updated_at": _ts(c.get("update_time") or c.get("updated_at")),
            "current_leaf_message_uuid": prev, "chat_messages": msgs}


def _depth(mp: dict, k) -> int:
    d = 0
    while k in mp and d < 10000:
        k, d = mp[k].get("parent"), d + 1
    return d


def _from_messages(c: dict) -> dict:
    """最朴素的格式：{"title", "messages": [{"role"/"sender", "content"/"text"}]}"""
    msgs, prev = [], None
    for i, m in enumerate(c["messages"]):
        role = m.get("role") or m.get("sender") or m.get("author") or ""
        text = _text_of(m.get("content") if "content" in m else m.get("text"))
        if not text.strip() or role in ("system", "tool"):
            continue
        msgs.append(_msg(str(i), prev, "human" if role in ("user", "human") else "assistant", text,
                         m.get("created_at") or m.get("create_time") or m.get("timestamp")))
        prev = str(i)
    return {"uuid": str(c.get("id") or c.get("uuid") or ""), "name": c.get("title") or c.get("name") or "未命名对话",
            "created_at": _ts(c.get("created_at") or c.get("create_time")), "updated_at": _ts(c.get("updated_at")),
            "current_leaf_message_uuid": prev, "chat_messages": msgs}


def normalize_conversation(c: dict) -> dict:
    if "chat_messages" in c:            # Claude（网页数据 / 官方导出）
        return c
    if isinstance(c.get("mapping"), dict):
        return _from_mapping(c)
    if isinstance(c.get("messages"), list):
        return _from_messages(c)
    raise ValueError(f"认不出这种对话格式（顶层字段：{sorted(c)[:15]}）。请把文件里第一段对话发给开发者适配。")


def _find_conversations(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("conversations", "data", "chats", "items"):
            if isinstance(data.get(k), list):
                return data[k]
        return [data]
    return []


def load_official_export(path: Path) -> list[dict]:
    """官方「导出数据」的 zip / json：Claude（conversations.json）、DeepSeek、ChatGPT 等。
    也接受控制台脚本下载的 *.forge.json（单个对话 + 附件）。"""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".json")]
            name = next((n for n in names if n.endswith("conversations.json")), None) or next(
                (n for n in names if "conversation" in n.lower() or "chat" in n.lower()), None)
            if not name:
                raise ValueError(f"zip 里没找到对话数据（json 文件有：{names[:10]}）")
            data = json.loads(z.read(name).decode("utf-8-sig"))
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    out = []
    for c in _find_conversations(data):
        if isinstance(c, dict):
            out.append(normalize_conversation(c))
    return out


SNIPPET = r""";(async () => {
  if (window.__forgeExportRunning) { console.log('Forge: export already running, wait for the download.'); return; }
  window.__forgeExportRunning = true;
  try {
  const MAX = __MAXMB__ * 1024 * 1024;
  console.log('Forge: export started...');
  const id = location.pathname.split('/').pop();
  const orgs = await (await fetch('/api/organizations')).json();
  let conv = null, org = null;
  for (const o of orgs) {
    const r = await fetch(`/api/organizations/${o.uuid}/chat_conversations/${id}?tree=True&rendering_mode=messages&render_all_tools=true`);
    if (r.ok) { conv = await r.json(); org = o.uuid; break; }
  }
  if (!conv) { alert('Forge: conversation not found. Open the chat page first.'); return; }
  const base = (conv.name || 'chat').replace(/[\\/:*?"<>|]/g, '_').slice(0, 60);
  const save = (blob, name) => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 120000);
  };
  // Save each attachment as its own raw file: one huge base64 JSON exceeds the browser's max string length.
  const external = {}, skipped = {}, seen = new Set();
  for (const m of conv.chat_messages) {
    for (const f of [...(m.files || []), ...(m.files_v2 || [])]) {
      const u = f.file_uuid || f.uuid;
      if (!u || seen.has(u)) continue;
      seen.add(u);
      if ((f.size_bytes || 0) > MAX) { skipped[u] = 'too large: ' + Math.round(f.size_bytes / 1048576) + ' MB'; continue; }
      try {
        const r = await fetch(`/api/organizations/${org}/files/${u}/contents`);
        if (!r.ok) { skipped[u] = 'HTTP ' + r.status; continue; }
        const blob = await r.blob();
        const fname = 'forge_' + u.slice(0, 8) + '_' + String(f.file_name || u).replace(/[\\/:*?"<>|]/g, '_');
        save(blob, fname);
        external[u] = fname;
        console.log('Forge: file', Object.keys(external).length, fname, Math.round(blob.size / 1048576 * 10) / 10, 'MB');
        await new Promise(res => setTimeout(res, 800));
      } catch (e) { skipped[u] = String(e); }
    }
  }
  conv._forge_external = external;
  conv._forge_skipped = skipped;
  const name = base + '.forge.json';
  save(new Blob([JSON.stringify(conv)], {type: 'application/json'}), name);
  console.log('Forge: downloaded', name, Object.keys(external).length, 'files,', Object.keys(skipped).length, 'skipped', skipped);
  } finally { window.__forgeExportRunning = false; }
})();"""


def snippet(max_mb: float = 50) -> str:
    return SNIPPET.replace("__MAXMB__", str(int(max_mb) if float(max_mb).is_integer() else max_mb))


SNIPPET_GUIDE = """用你平时的浏览器导出这个对话（不会触发人机验证，因为用的就是你已经登录的浏览器）：

1. 在平时用的 Edge/Chrome 里打开这个对话：{url}
2. 按 F12 打开开发者工具，点上方的「Console / 控制台」标签
3. 用鼠标点一下 Console 面板【最底部带 > 的那一行】——注意：不是 Claude 网页中间的聊天输入框！
4. 按 Ctrl+V 粘贴脚本（{clip}），然后按回车
   · 如果浏览器拦住了粘贴、显示黄色警告：在同一行输入 allow pasting 回车，再 Ctrl+V 一次
   · 不要自己先输入 allow pasting——没被拦时输入它只会多一行无害的红色报错
5. 浏览器会把每个附件单独下载（文件名以 forge_ 开头），最后再下载一个 .forge.json。
   · 如果浏览器提示「此网站想下载多个文件」，点【允许】
   · 等 Console 里出现「Forge: downloaded ...」才算完（附件大时要等几分钟）
6. 回到终端运行（文件一般在「下载」文件夹）：
   forge export-chat "$env:USERPROFILE\\Downloads\\<文件名>.forge.json" --out D:\\对话导出
   （附件要和 .forge.json 在同一个文件夹里，浏览器默认就是这样）

脚本只读取你自己这个对话的数据和附件并保存到你的电脑，不会发送到任何其他地方。
超过 {mb} MB 的附件会跳过（--max-file-mb 调整）。脚本也保存在：{saved}
"""


def default_channel() -> str | None:
    """Windows 自带 Edge：用它就不用再下载 Chromium（国内下载 Chromium 经常很慢）。"""
    import platform
    return "msedge" if platform.system() == "Windows" else None


def fetch_via_browser(chat_id: str, profile: Path, max_file_mb: float = 50, with_files: bool = True,
                      say=print, ask=input, channel: str | None = "auto", proxy: str | None = None) -> tuple[dict, dict, dict]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("需要 Playwright：pip install playwright && python -m playwright install chromium") from None
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        import os
        ch = default_channel() if channel == "auto" else (channel or None)
        proxy = proxy or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("https_proxy")
        kw = {"proxy": {"server": proxy, "bypass": "localhost,127.0.0.1,::1"}} if proxy else {}
        if proxy:
            say(f"使用代理 {proxy}")
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile), headless=False, channel=ch, **kw)
        except Exception as e:  # noqa: BLE001
            if ch is None:
                raise RuntimeError(f"启动浏览器失败：{e}\n请运行 python -m playwright install chromium") from None
            say(f"用 {ch} 启动失败（{str(e).splitlines()[0][:120]}），改用 Playwright 自带的 Chromium…")
            ctx = pw.chromium.launch_persistent_context(str(profile), headless=False, **kw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(f"{BASE}/chat/{chat_id}", wait_until="domcontentloaded")

        def get_json(url):
            try:
                r = ctx.request.get(BASE + url, timeout=60000)
                if r.ok:
                    return r.status, r.json()
                status = r.status
            except Exception:  # noqa: BLE001  网络层失败时改用页面自己发请求
                status = 0
            try:
                res = page.evaluate("async (u) => { const r = await fetch(u); "
                                    "return {s: r.status, j: r.ok ? await r.json() : null}; }", url)
                return res["s"], res["j"]
            except Exception:  # noqa: BLE001
                return status, None

        for attempt in range(3):
            st, orgs = get_json("/api/organizations")
            if st == 200 and isinstance(orgs, list):
                break
            say("请在弹出的浏览器窗口里登录 claude.ai（Forge 不会读取你的密码），登录完成后回到这里按回车。\n"
                "提示：Google 一键登录常会拒绝自动化浏览器，建议选「用邮箱继续」，输入邮箱收验证码登录；"
                "如果出现人机验证，在窗口里手动完成即可。")
            ask("登录好了按回车 > ")
            page.goto(f"{BASE}/chat/{chat_id}", wait_until="domcontentloaded")
        else:
            raise RuntimeError("仍未登录，已放弃。")
        conv, org = None, None
        for o in orgs:
            st, j = get_json(f"/api/organizations/{o['uuid']}/chat_conversations/{chat_id}"
                             "?tree=True&rendering_mode=messages&render_all_tools=true")
            if st == 200 and j:
                conv, org = j, o["uuid"]
                break
        if conv is None:
            raise RuntimeError("在你的账号下找不到这个对话（链接不对，或者对话属于另一个账号）。")
        say(f"已取到对话「{conv.get('name')}」，{len(conv.get('chat_messages', []))} 条消息。")
        blobs, skipped = {}, {}
        if with_files:
            files, _ = collect_files(conv)
            for i, (u, meta) in enumerate(files.items(), 1):
                size = meta.get("size_bytes") or 0
                if size and size > max_file_mb * (1 << 20):
                    skipped[u] = f"{size / (1 << 20):.0f} MB，超过 --max-file-mb {max_file_mb:g}"
                    continue
                r = ctx.request.get(f"{BASE}/api/organizations/{org}/files/{u}/contents")
                if r.ok:
                    blobs[u] = r.body()
                    say(f"  附件 {i}/{len(files)}：{meta.get('file_name')}  {len(blobs[u]) / 1024:.0f} KB")
                else:
                    skipped[u] = f"下载失败 HTTP {r.status}（文件可能已过期）"
                time.sleep(0.2)
        ctx.close()
    return conv, blobs, skipped


def export_chat(target: str, out_dir: Path, profile: Path, max_file_mb: float = 50, with_files: bool = True,
                make_zip: bool = True, say=print, ask=input, channel: str | None = "auto",
                proxy: str | None = None, auto_browser: bool = False, show_script: bool = False) -> list[Path]:
    p = Path(os.path.expandvars(target.strip().strip('"').strip("'"))).expanduser()
    looks_like_file = bool(re.search(r"\.(json|zip)$", target.strip().strip('"'), re.I))
    if looks_like_file and not p.exists():
        fname = re.split(r"[\\/]", str(p))[-1]          # 同时认 \ 和 / 作分隔符
        found = find_download(fname)
        if found:
            say(f"在 {p} 没找到，但在 {found} 找到了同名文件，就用它。")
            p = found
        else:
            tried = "\n  ".join(str(d / fname) for d in download_dirs())
            raise FileNotFoundError(
                f"找不到文件：{p}\n也在这些位置找过：\n  {tried}\n"
                "办法：在浏览器的下载列表里右键这个文件 →「在文件夹中显示」，看它实际在哪个文件夹；\n"
                "或者先输入 forge export-chat 和一个空格，再把文件从资源管理器拖进 PowerShell 窗口，路径会自动填好。")
    if p.exists():
        if p.name.endswith(".forge.json"):
            import base64
            conv = json.loads(p.read_text(encoding="utf-8-sig"))
            blobs = {u: base64.b64decode(b) for u, b in (conv.pop("_forge_files", {}) or {}).items()}
            skipped = conv.pop("_forge_skipped", {}) or {}
            for u, fname in (conv.pop("_forge_external", {}) or {}).items():
                f = p.parent / fname if (p.parent / fname).exists() else find_download(fname)
                if f:
                    blobs[u] = f
                else:
                    skipped[u] = f"附件 {fname} 没在 {p.parent} 找到（浏览器可能拦了多文件下载）"
            if skipped:
                say(f"有 {len(skipped)} 个附件没拿到，原因写在对话记录.md 末尾的附录里。")
            return [write_package(conv, out_dir, blobs, skipped, make_zip=make_zip)]
        convs = load_official_export(p)
        say(f"识别到 {len(convs)} 段对话。")
        return [write_package(c, out_dir, make_zip=make_zip, unique=True) for c in convs]
    m = CHAT_RE.search(target) or re.fullmatch(r"([0-9a-f-]{36})", target.strip())
    if not m:
        raise ValueError("请给出 https://claude.ai/chat/<id> 链接，或已下载的 .forge.json / 官方导出的 zip、json。\n"
                         "其他网站（DeepSeek、ChatGPT 等）：在网站设置里用官方的「导出数据」，再把下载的文件交给 forge export-chat。")
    if not auto_browser:
        code = snippet(max_file_mb)
        saved = out_dir / "forge-export-snippet.js"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            saved.write_text(code, encoding="utf-8")
        except OSError:
            saved = Path("（保存失败）")
        copied = copy_to_clipboard(code)
        clip = "已经复制到剪贴板了，别再从这里复制" if copied else f"剪贴板复制失败：用记事本打开 {saved}，Ctrl+A 全选后复制"
        say(SNIPPET_GUIDE.format(url=f"https://claude.ai/chat/{m.group(1)}", clip=clip, mb=max_file_mb, saved=saved))
        if show_script:
            say(code)
        return []
    conv, blobs, skipped = fetch_via_browser(m.group(1), profile, max_file_mb, with_files, say, ask, channel, proxy)
    return [write_package(conv, out_dir, blobs, skipped, make_zip=make_zip)]


def download_dirs() -> list[Path]:
    """常见的下载位置：系统「下载」文件夹（可能被挪到别的盘）、浏览器常改到的目录、当前目录。"""
    import platform
    import subprocess
    dirs = [Path.cwd(), Path.home() / "Downloads", Path.home() / "下载"]
    if platform.system() == "Windows":
        try:   # 系统「下载」文件夹的真实位置（用户可能在属性里把它移到了别的盘）
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(New-Object -ComObject Shell.Application).NameSpace('shell:Downloads').Self.Path"],
                               capture_output=True, text=True, timeout=15)
            if r.stdout.strip():
                dirs.insert(1, Path(r.stdout.strip()))
        except Exception:  # noqa: BLE001
            pass
        for drive in "CDEFG":
            for name in ("download", "Download", "Downloads", "下载"):
                dirs.append(Path(f"{drive}:\\") / name)
    seen, out = set(), []
    for d in dirs:
        k = str(d).lower()
        if k not in seen and d.is_dir():
            seen.add(k)
            out.append(d)
    return out


def find_download(name: str) -> Path | None:
    for d in download_dirs():
        if (d / name).exists():
            return d / name
    return None


def copy_to_clipboard(text: str) -> bool:
    import platform
    import subprocess
    try:
        if platform.system() == "Windows":
            subprocess.run(["clip"], input=text.encode("utf-16le"), check=True, timeout=10)
            return True
        if platform.system() == "Darwin":
            subprocess.run(["pbcopy"], input=text.encode(), check=True, timeout=10)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False
