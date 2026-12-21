"""describe_image：把图片（截图、PPT 渲染图、报错弹窗、PM 的聊天截图）交给支持视觉的模型来看。

你和 Claude 的对话里大量信息是截图。主模型如果不支持图片，就在 forge.toml 里指定一个视觉模型：
  [roles]
  vision = "mimo_vl"      # 指向 [models.mimo_vl]，需要是支持图片输入的模型
主模型本身支持图片时，给它的配置加 vision = true 即可。"""
from __future__ import annotations

import base64
import mimetypes

from . import Tool, ToolContext

MAX_BYTES = 8 * 1024 * 1024


def _vision_provider(ctx: ToolContext):
    from ..providers import make_provider
    cfg = ctx.config
    name = cfg.get("roles", {}).get("vision")
    if not name:
        dm = cfg.get("default_model")
        if cfg.get("models", {}).get(dm, {}).get("vision"):
            name = dm
    if not name or name not in cfg.get("models", {}):
        return None
    return make_provider(cfg["models"][name])


def describe_image(ctx: ToolContext, path: str, question: str = "") -> str:
    p = ctx.resolve(path)
    if not p.exists():
        return f"文件不存在：{p}"
    data = p.read_bytes()
    if len(data) > MAX_BYTES:
        return f"图片太大（{len(data) / 1e6:.1f} MB），请先缩小到 8 MB 以内。"
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    if not mime.startswith("image/"):
        return f"{p.name} 不是图片。"
    prov = _vision_provider(ctx)
    if prov is None:
        return ("没有配置视觉模型，看不了图片。在 forge.toml 里加 [roles] vision = \"模型名\"（指向一个支持图片输入的模型），"
                "或在主模型配置里写 vision = true。也可以请用户用文字描述截图内容。")
    q = question or "请详细描述这张图片：如果是界面截图，列出可见的文字、按钮、报错信息、表格数据；如果是图表，读出数据。只描述看到的，不要猜。"
    rep = prov.chat([{"role": "user", "content": q, "images": [(mime, base64.b64encode(data).decode())]}])
    return f"（视觉模型 {prov.model} 的描述）\n{rep.text}"


TOOLS = [
    Tool("describe_image",
         "让视觉模型看一张图片（截图、照片、PPT 渲染图、图表）并回答问题。question 写清楚你想从图里知道什么，"
         "比如「读出表格里每一行的数字」「这个报错弹窗写了什么」「第 5 页表格是否被下面的卡片压住」。",
         {"type": "object", "properties": {"path": {"type": "string"}, "question": {"type": "string"}},
          "required": ["path"]}, describe_image, "read"),
]
