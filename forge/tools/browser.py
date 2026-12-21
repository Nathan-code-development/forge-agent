"""可选：浏览器操控（Playwright）。在 forge.toml 里 [browser] enabled = true 才加载。
安装：pip install playwright && python -m playwright install chromium

用于 Callboard 那类场景："帮我操控网页并点 refresh"、本地 localhost 页面联调、
看前端改完是否真的生效（而不是让用户截图回来说"还是老样子"）。"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright  # noqa: F401  (ImportError → 不加载)

from . import Tool, ToolContext, truncate

_state: dict = {}

SNAPSHOT_JS = """
() => {
  const els = [...document.querySelectorAll('a,button,input,textarea,select,[role=button],[onclick]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  return els.slice(0, 150).map((e, i) => {
    e.setAttribute('data-forge-id', String(i));
    const label = (e.innerText || e.value || e.placeholder || e.getAttribute('aria-label') || e.name || '').trim().slice(0, 80);
    return `[${i}] <${e.tagName.toLowerCase()}${e.type ? ' type=' + e.type : ''}> ${label}`;
  }).join('\\n');
}
"""


def _page(ctx: ToolContext):
    if "page" not in _state:
        cfg = ctx.config.get("browser", {})
        pw = sync_playwright().start()
        b = pw.chromium.launch(headless=bool(cfg.get("headless", False)))
        _state.update(pw=pw, browser=b, page=b.new_page())
    return _state["page"]


def browser_open(ctx: ToolContext, url: str) -> str:
    p = _page(ctx)
    p.goto(url, wait_until="domcontentloaded", timeout=60000)
    return browser_snapshot(ctx)


def browser_snapshot(ctx: ToolContext) -> str:
    p = _page(ctx)
    text = p.inner_text("body")[:8000]
    els = p.evaluate(SNAPSHOT_JS)
    return truncate(f"标题：{p.title()}\nURL：{p.url}\n\n--- 可交互元素 ---\n{els}\n\n--- 页面文字 ---\n{text}", ctx)


def browser_click(ctx: ToolContext, id: int = -1, text: str = "") -> str:
    p = _page(ctx)
    if id >= 0:
        p.click(f"[data-forge-id='{id}']", timeout=10000)
    elif text:
        p.get_by_text(text, exact=False).first.click(timeout=10000)
    else:
        return "需要 id 或 text"
    p.wait_for_timeout(800)
    return browser_snapshot(ctx)


def browser_type(ctx: ToolContext, id: int, value: str, submit: bool = False) -> str:
    p = _page(ctx)
    sel = f"[data-forge-id='{id}']"
    p.fill(sel, value, timeout=10000)
    if submit:
        p.press(sel, "Enter")
        p.wait_for_timeout(1000)
    return browser_snapshot(ctx)


def browser_screenshot(ctx: ToolContext, path: str = "screenshot.png") -> str:
    p = _page(ctx)
    out = ctx.resolve(path)
    p.screenshot(path=str(out), full_page=True)
    return f"已截图：{out}"


S = lambda props, req=None: {"type": "object", "properties": props, "required": req or []}  # noqa: E731
TOOLS = [
    Tool("browser_open", "用浏览器打开网址，返回页面文字和带编号的可交互元素。", S({"url": {"type": "string"}}, ["url"]),
         browser_open, "net"),
    Tool("browser_snapshot", "重新读取当前页面（文字 + 可交互元素编号）。", S({}), browser_snapshot, "net"),
    Tool("browser_click", "点击元素：用 snapshot 里的编号 id，或用可见文字 text。",
         S({"id": {"type": "integer"}, "text": {"type": "string"}}), browser_click, "net"),
    Tool("browser_type", "在编号为 id 的输入框里填入文字，submit=true 时回车。",
         S({"id": {"type": "integer"}, "value": {"type": "string"}, "submit": {"type": "boolean"}}, ["id", "value"]),
         browser_type, "net"),
    Tool("browser_screenshot", "整页截图保存到文件。", S({"path": {"type": "string"}}), browser_screenshot, "net"),
]
