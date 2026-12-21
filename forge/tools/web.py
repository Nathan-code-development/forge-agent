"""联网：web_search 搜索，web_fetch 读网页。

搜索后端可选（forge.toml 里 [search]）：
  tavily   —— 需要 TAVILY_API_KEY，质量最好
  searxng  —— 自建 SearXNG 实例的地址，免费
  bing     —— 需要 BING_API_KEY
  duckduckgo —— 无需 key，抓 HTML 版结果页（偶尔会被限流）
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from . import Tool, ToolContext, truncate

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def _get(url: str, timeout=30, headers=None, data=None) -> tuple[str, str]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        ctype = r.headers.get("Content-Type", "")
        raw = r.read(8_000_000)
        enc = "utf-8"
        m = re.search(r"charset=([\w-]+)", ctype)
        if m:
            enc = m.group(1)
        return raw.decode(enc, errors="replace"), ctype


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre", "table"}

    def __init__(self):
        super().__init__()
        self.out, self.skip, self.links, self.title, self._in_title = [], 0, [], "", False
        self._href = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in ("h1", "h2", "h3"):
            self.out.append("#" * int(tag[1]) + " ")
        if tag == "li":
            self.out.append("- ")
        if tag == "a":
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.skip:
            return
        self.out.append(data)
        if self._href and data.strip() and len(self.links) < 60:
            self.links.append((data.strip()[:80], self._href))
            self._href = None


def html_to_text(src: str) -> tuple[str, str, list]:
    p = _Text()
    try:
        p.feed(src)
    except Exception:
        pass
    txt = "".join(p.out)
    txt = re.sub(r"[ \t\r\f\v]+", " ", txt)
    txt = re.sub(r"\n\s*\n+", "\n\n", txt)
    return p.title.strip(), txt.strip(), p.links


def web_fetch(ctx: ToolContext, url: str, show_links: bool = False) -> str:
    if not re.match(r"https?://", url):
        url = "https://" + url
    try:
        body, ctype = _get(url, timeout=int(ctx.config.get("fetch_timeout", 30)))
    except Exception as e:
        return f"抓取失败：{e}。（国内服务器访问海外站点常见此问题，可在 forge.toml 配置代理 HTTPS_PROXY）"
    if "json" in ctype:
        return truncate(body, ctx)
    if "html" not in ctype and "<html" not in body[:2000].lower():
        return truncate(body, ctx)
    title, text, links = html_to_text(body)
    res = f"# {title}\nURL: {url}\n\n{text}"
    if show_links and links:
        base = url
        res += "\n\n## 链接\n" + "\n".join(f"- {t}: {urllib.parse.urljoin(base, h)}" for t, h in links)
    return truncate(res, ctx, limit=int(ctx.config.get("fetch_limit", 20000)))


def _ddg(q: str, n: int):
    body, _ = _get("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q}))
    res = []
    for m in re.finditer(r'<a rel="nofollow" class="result__a" href="(.*?)">(.*?)</a>.*?'
                         r'<a class="result__snippet"[^>]*>(.*?)</a>', body, re.S):
        href = html.unescape(m.group(1))
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        href = qs.get("uddg", [href])[0]
        strip = lambda s: html.unescape(re.sub(r"<.*?>", "", s)).strip()  # noqa: E731
        res.append((strip(m.group(2)), href, strip(m.group(3))))
        if len(res) >= n:
            break
    return res


def web_search(ctx: ToolContext, query: str, num: int = 8) -> str:
    cfg = ctx.config.get("search", {})
    backend = cfg.get("backend", "duckduckgo")
    num = max(1, min(int(num), 20))
    try:
        if backend == "tavily":
            key = os.environ.get(cfg.get("api_key_env", "TAVILY_API_KEY"), "")
            data = json.dumps({"api_key": key, "query": query, "max_results": num}).encode()
            body, _ = _get("https://api.tavily.com/search", data=data,
                           headers={"Content-Type": "application/json"})
            items = [(r["title"], r["url"], r.get("content", "")) for r in json.loads(body).get("results", [])]
        elif backend == "searxng":
            base = cfg.get("base_url", "http://localhost:8888").rstrip("/")
            body, _ = _get(f"{base}/search?" + urllib.parse.urlencode({"q": query, "format": "json"}))
            items = [(r["title"], r["url"], r.get("content", "")) for r in json.loads(body)["results"][:num]]
        elif backend == "bing":
            key = os.environ.get(cfg.get("api_key_env", "BING_API_KEY"), "")
            body, _ = _get("https://api.bing.microsoft.com/v7.0/search?" +
                           urllib.parse.urlencode({"q": query, "count": num}),
                           headers={"Ocp-Apim-Subscription-Key": key})
            items = [(r["name"], r["url"], r.get("snippet", ""))
                     for r in json.loads(body).get("webPages", {}).get("value", [])]
        else:
            items = _ddg(query, num)
    except Exception as e:
        return f"搜索失败（后端 {backend}）：{e}"
    if not items:
        return "没有结果。换个说法或更具体的关键词再试。"
    return "\n\n".join(f"[{i}] {t}\n{u}\n{s[:400]}" for i, (t, u, s) in enumerate(items, 1))


TOOLS = [
    Tool("web_search", "搜索网页，返回标题、链接、摘要。查当前信息（版本、价格、文档、报错）时用。"
                       "关键词要短而具体；摘要不够时再用 web_fetch 打开原文。",
         {"type": "object", "properties": {"query": {"type": "string"}, "num": {"type": "integer"}},
          "required": ["query"]}, web_search, "net"),
    Tool("web_fetch", "打开网页并转成纯文本（去掉脚本和导航）。show_links=true 时附带页面链接列表。",
         {"type": "object", "properties": {"url": {"type": "string"}, "show_links": {"type": "boolean"}},
          "required": ["url"]}, web_fetch, "net"),
]
