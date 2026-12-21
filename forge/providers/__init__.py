"""根据配置创建模型适配器。"""
from __future__ import annotations

import os

from .anthropic import AnthropicProvider
from .base import Provider, ProviderError, Reply, ToolCall
from .openai_compat import OpenAICompatProvider
from .textproto import TextToolProvider

__all__ = ["make_provider", "Provider", "ProviderError", "Reply", "ToolCall", "TextToolProvider"]


def key_diagnosis(cfg: dict) -> str:
    """不发请求就能看出来的配置问题。返回空字符串表示没发现问题。"""
    key = _resolve_key(cfg)
    base = cfg.get("base_url", "")
    if cfg.get("type") == "ollama" or cfg.get("type") == "fake":
        return ""
    if not key:
        src = f"环境变量 {cfg['api_key_env']}" if cfg.get("api_key_env") else "api_key"
        return f"未配置 key（{src} 为空）"
    if key != key.strip() or key.startswith(("\"", "'")) or key.endswith(("\"", "'")):
        return "key 首尾有空格或引号，请在 .env 里去掉"
    if "token-plan" in base and key.startswith("sk-"):
        return "这是按量付费的 sk- key，但地址是 Token Plan；Token Plan 要用 tp- 开头的 key"
    if "api.xiaomimimo.com" in base and key.startswith(("tp-", "ttp-")):
        return "这是 Token Plan 的 tp- key，地址应改为 https://token-plan-cn.xiaomimimo.com/v1"
    return ""


def mask_key(cfg: dict) -> str:
    k = _resolve_key(cfg)
    return f"{k[:3]}…{k[-4:]}（{len(k)} 位）" if len(k) > 8 else ("已设置" if k else "未设置")


def _resolve_key(cfg: dict) -> str:
    if cfg.get("api_key"):
        return cfg["api_key"]
    env = cfg.get("api_key_env")
    return os.environ.get(env, "") if env else ""


def make_provider(cfg: dict) -> Provider:
    kind = cfg.get("type", "openai")
    opts = {k: v for k, v in cfg.items()
            if k not in ("type", "model", "base_url", "api_key", "api_key_env", "tool_mode")}
    key = _resolve_key(cfg)
    if kind == "anthropic":
        p: Provider = AnthropicProvider(cfg["model"], key, cfg.get("base_url", "https://api.anthropic.com"), **opts)
    elif kind in ("openai", "openai_compat", "ollama"):
        base = cfg.get("base_url") or ("http://localhost:11434/v1" if kind == "ollama" else "https://api.openai.com/v1")
        p = OpenAICompatProvider(cfg["model"], base, key, **opts)
    elif kind == "fake":
        from .fake import FakeProvider
        p = FakeProvider()
    else:
        raise ValueError(f"未知的模型类型: {kind}")
    # tool_mode: native | text | auto（auto = 先用原生，失败自动降级为文本协议）
    if cfg.get("tool_mode", "auto") == "text":
        p = TextToolProvider(p)
    return p
