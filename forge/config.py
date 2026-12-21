"""配置加载：forge.toml（项目目录 > ~/.forge/forge.toml），环境变量可覆盖。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

HOME = Path(os.environ.get("FORGE_HOME", Path.home() / ".forge"))

DEFAULTS: dict = {
    "default_model": "mimo",
    "models": {
        "mimo": {"type": "openai", "base_url": "https://token-plan-cn.xiaomimimo.com/v1",
                 "model": "mimo-v2.6-pro", "api_key_env": "MIMO_API_KEY",
                 "context_window": 128000, "max_tokens": 16000},
    },
    "roles": {},                 # 例如 {"critic": "deepseek", "summarizer": "local"}
    "permission_mode": "edit",   # ask | edit | auto
    "max_steps": 250,
    "verify": True,              # 结束前用独立上下文复核
    "verify_rounds": 2,
    "memory": {"enabled": True, "auto_recall": 8},
    "search": {"backend": "duckduckgo"},
    "browser": {"enabled": False, "headless": False},
    "shell": "auto",
    "tool_output_limit": 12000,
    "compact_at": 0.7,
    "language": "zh",
}


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "models":
            out[k] = _merge(out[k], v)
        elif k == "models" and isinstance(v, dict):
            out[k] = {**out.get(k, {}), **v}
        else:
            out[k] = v
    return out


TOP_KEYS = {"default_model", "permission_mode", "max_steps", "verify", "verify_rounds", "compact_at",
            "tool_output_limit", "shell", "language", "max_command_timeout", "extra_system"}


def _lift_misplaced(d: dict) -> dict:
    """TOML 里写在某个 [表] 后面的顶层设置会被归进那个表（早期示例配置就有这个问题）。
    这里把它们挪回顶层：表里出现 permission_mode、max_steps 这类键时视为顶层设置。"""
    def walk(node: dict):
        for k in list(node):
            v = node[k]
            if isinstance(v, dict):
                for kk in list(v):
                    if kk in TOP_KEYS and not isinstance(v[kk], dict):
                        d.setdefault(kk, v.pop(kk))
                walk(v)
    walk({k: v for k, v in d.items() if isinstance(v, dict)})
    return d


def _read(p: Path) -> dict:
    if not p.exists():
        return {}
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if tomllib is None:
        raise RuntimeError("Python 3.11 以下没有 tomllib，请改用 forge.json 或升级 Python")
    return _lift_misplaced(tomllib.loads(p.read_text(encoding="utf-8")))


INSTALL_DIR = Path(__file__).resolve().parent.parent      # Forge 的安装目录（如 F:\forge-agent）
ENV_SOURCES: dict[str, str] = {}                           # 变量名 → 来自哪个文件（给 doctor 用）


def load_env_file(p: Path):
    """读取 .env（KEY=VALUE）。密钥放这里，不要写进 forge.toml。
    - 已经有非空值的环境变量不覆盖（系统环境变量 > 先读的文件）；
    - 空值（如 MIMO_API_KEY=）不会挡住后面文件里的真实值；
    - 兼容记事本保存的带 BOM 的 UTF-8。"""
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k.lower().startswith("export "):
            k = k[7:].strip()
        if v and not os.environ.get(k):
            os.environ[k] = v
            ENV_SOURCES[k] = str(p)


def env_locations(workdir: Path) -> list[Path]:
    out = []
    for p in (HOME / ".env", INSTALL_DIR / ".env", workdir / ".env"):
        if p.resolve() not in [q.resolve() for q in out]:
            out.append(p)
    return out


def config_locations(workdir: Path) -> list[Path]:
    out = []
    for p in (HOME / "forge.toml", HOME / "forge.json", INSTALL_DIR / "forge.toml",
              workdir / "forge.toml", workdir / "forge.json"):
        if p.resolve() not in [q.resolve() for q in out]:
            out.append(p)
    return out


def load_config(workdir: Path, explicit: str | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    for p in env_locations(workdir):
        load_env_file(p)
    for p in config_locations(workdir):
        cfg = _merge(cfg, _read(p))
    if explicit:
        cfg = _merge(cfg, _read(Path(explicit)))
    if os.environ.get("FORGE_MODEL"):
        cfg["default_model"] = os.environ["FORGE_MODEL"]
    return cfg
