"""命令行入口。

  forge                         进入交互模式（多轮对话，像聊天一样派活）
  forge run "任务描述"           执行一个任务后退出
  forge run -f task.md          从文件读任务
  forge --model deepseek ...    指定模型（forge.toml 里 [models.xxx] 的名字）
  forge --resume                继续上一次会话
  forge import-chats a.zip b.zip   导入聊天记录导出包作为长期记忆
  forge export-chat <claude.ai 链接>  把对话导出为 Markdown 包（含附件）
  forge memory list|search|add|rm  管理记忆
  forge models                  列出配置的模型并测试连通性
  forge doctor [--ssh]          检查各功能的前置条件，告诉你缺什么、怎么装
  forge schedule add "HH:MM" "任务" [--name 名字] / list / run 名字 / rm 名字   定时任务
  forge eval [--models a,b]     在评测任务上比较不同模型
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from . import __version__
from .agent import Agent
from .config import HOME, load_config
from .memory import Memory
from .providers import make_provider
from .safety import Permissions
from .skills import Skills
from .tools import ToolContext, build_registry
from .ui import QuietUI, TerminalUI

BUILTIN_SKILLS = Path(__file__).parent / "skills"


def _provider(cfg: dict, name: str | None):
    name = name or cfg["default_model"]
    if name not in cfg["models"]:
        sys.exit(f"forge.toml 里没有名为 {name!r} 的模型。已配置：{list(cfg['models'])}")
    m = cfg["models"][name]
    if m.get("api_key_env") and not os.environ.get(m["api_key_env"]) and not m.get("api_key") and m.get("type") != "ollama":
        from .config import INSTALL_DIR
        print(f"⚠ 没找到 {m['api_key_env']}。Forge 会依次读取：{HOME / '.env'}、{INSTALL_DIR / '.env'}、当前目录的 .env。\n"
              f"  请在 {HOME / '.env'} 里写一行 {m['api_key_env']}=你的key（这样在任何目录都能用）。")
    return make_provider(m)


def build_agent(cfg: dict, workdir: Path, ui, model: str | None = None, interactive: bool = True,
                mode: str | None = None) -> Agent:
    data_dir = workdir / ".forge"
    mem = Memory(HOME / "memory" / "memories.jsonl") if cfg.get("memory", {}).get("enabled", True) else None
    skills = Skills([BUILTIN_SKILLS, HOME / "skills", workdir / ".forge" / "skills"])
    perms = Permissions(mode or cfg.get("permission_mode", "edit"), workdir, ui, interactive)
    ctx = ToolContext(workspace=workdir, cwd=workdir, perms=perms, ui=ui, config=cfg,
                      data_dir=data_dir, memory=mem, skills=skills, interactive=interactive)
    main = _provider(cfg, model)
    roles = cfg.get("roles", {})
    critic = _provider(cfg, roles["critic"]) if roles.get("critic") else main
    summ = _provider(cfg, roles["summarizer"]) if roles.get("summarizer") else None
    return Agent(main, build_registry(cfg), ctx, cfg, ui, critic=critic, summarizer=summ,
                 session_dir=HOME / "sessions")


def is_forge_command(line: str) -> bool:
    return bool(re.match(r"^(python\s+-m\s+)?forge(\.exe)?\s+(export-chat|import-chats|memory|models|doctor|eval|run|schedule)\b", line.strip()))


def split_command(line: str) -> list[str]:
    import shlex
    parts = shlex.split(line, posix=os.name != "nt")
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


def run_forge_command(line: str) -> int:
    import subprocess
    parts = split_command(line)
    if parts[:2] == ["python", "-m"]:
        parts = parts[2:]
    return subprocess.call([sys.executable, "-m", "forge", *parts[1:]])


def cmd_repl(args, cfg, workdir):
    ui = TerminalUI(args.verbose)
    agent = build_agent(cfg, workdir, ui, args.model, mode=args.mode)
    if args.resume:
        sess = sorted((HOME / "sessions").glob("*.json"))
        if sess:
            agent.load_session(sess[-1])
            ui.info(f"已恢复会话 {sess[-1].stem}")
    ui.info(f"Forge {__version__} · 模型 {agent.p.model} · 目录 {workdir} · 权限 {agent.ctx.perms.mode}")
    ui.info("输入任务开始；/exit 退出，/clear 新会话，/mode ask|edit|auto 切换权限，/cost 查看用量。多行输入以 \"\"\" 开始和结束。")
    while True:
        try:
            line = input("\n› ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line == '"""':
            buf = []
            while (l := input()) != '"""':
                buf.append(l)
            line = "\n".join(buf)
        if is_forge_command(line):
            # 在 Forge 里输入 forge ... ：直接在前台执行（能弹窗口、能按回车），不交给模型
            ui.info("这是一条 forge 命令，直接在前台执行（不交给模型）：")
            run_forge_command(line)
            continue
        if line in ("/exit", "/quit"):
            break
        if line == "/clear":
            agent = build_agent(cfg, workdir, ui, args.model, mode=agent.ctx.perms.mode)
            ui.info("已开始新会话")
            continue
        if line.startswith("/mode"):
            parts = line.split()
            if len(parts) == 2 and parts[1] in ("ask", "edit", "auto"):
                agent.ctx.perms.mode = parts[1]
            ui.info(f"权限模式：{agent.ctx.perms.mode}")
            continue
        if line == "/cost":
            ui.usage(agent.usage)
            continue
        try:
            agent.run(line)
        except KeyboardInterrupt:
            ui.error("已中断（会话保留，可以继续说下一步）")
        except Exception as e:          # 模型接口多次重试仍失败等：报错但不退出，进度已逐步存盘
            ui.error(f"出错了：{type(e).__name__}: {e}\n会话和已完成的工作都保留着，网络恢复后输入「继续」即可接着做。")
        ui.usage(agent.usage)


def cmd_run(args, cfg, workdir):
    task = Path(args.file).read_text(encoding="utf-8") if args.file else " ".join(args.task)
    if not task.strip():
        sys.exit("请给出任务")
    unattended = args.yes
    ui = QuietUI() if args.quiet else TerminalUI(args.verbose)
    agent = build_agent(cfg, workdir, ui, args.model, interactive=not unattended,
                        mode="auto" if unattended else args.mode)
    out = agent.run(task)
    if args.quiet:
        print(out)
    ui.usage(agent.usage)


def cmd_import(args, cfg, workdir):
    from .importer import import_chats
    ui = TerminalUI()
    mem = Memory(HOME / "memory" / "memories.jsonl")
    prov = None if args.no_llm else _provider(cfg, args.model or cfg.get("roles", {}).get("summarizer"))
    stats = import_chats([Path(p) for p in args.paths], mem, prov, ui, HOME)
    ui.info(f"完成：{stats['chats']} 段对话，{stats['turns']} 轮；原文记忆 {stats['transcript']} 条，提炼事实 {stats['facts']} 条。")
    ui.info(f"记忆文件：{mem.path}（可直接打开查看/删改）")


def cmd_export(args, cfg, workdir):
    from .chat_export import export_chat
    out = Path(args.out).resolve() if args.out else workdir
    paths = export_chat(args.target, out, HOME / "browser-profile", max_file_mb=args.max_file_mb,
                        with_files=not args.no_files, make_zip=not args.no_zip,
                        channel=None if args.browser == "chromium" else args.browser, proxy=args.proxy,
                        auto_browser=args.auto_browser, show_script=args.show_script)
    if not paths:
        return
    for p in paths:
        print(f"已导出：{p}")
    if args.import_memory:
        from .importer import import_chats
        mem = Memory(HOME / "memory" / "memories.jsonl")
        prov = _provider(cfg, cfg.get("roles", {}).get("summarizer"))
        st = import_chats(paths, mem, prov, TerminalUI(), HOME)
        print(f"已导入记忆：提炼事实 {st['facts']} 条")


def cmd_schedule(args, cfg, workdir):
    from .tools.devops import register_schedule, schedule_list, schedule_remove, schedule_run_now
    if args.action == "add":
        if len(args.rest) < 2:
            sys.exit('用法：forge schedule add "HH:MM" "任务描述" [--name 名字]')
        ok, msg = register_schedule(args.rest[0], " ".join(args.rest[1:]), args.name, workdir, workdir / ".forge")
        print(msg)
        sys.exit(0 if ok else 1)
    if args.action == "list":
        print(schedule_list())
    elif args.action == "rm":
        print(schedule_remove(args.rest[0] if args.rest else args.name))
    elif args.action == "run":
        print(schedule_run_now(args.rest[0] if args.rest else args.name))


def cmd_memory(args, cfg, workdir):
    mem = Memory(HOME / "memory" / "memories.jsonl")
    if args.action == "list":
        items = [i for i in mem.items if args.all or i.get("kind") != "transcript"]
        for i in items[-200:]:
            print(f"[{i['id']}] ({','.join(i.get('tags', []))}) {i['text']}")
        print(f"共 {len(items)} 条（总计 {len(mem.items)}，--all 显示原文摘录）")
    elif args.action == "search":
        for i in mem.search(" ".join(args.rest), k=15):
            print(f"[{i['id']}] {i['text'][:300]}")
    elif args.action == "add":
        tags = ["profile"] if args.profile else []
        print("已添加", mem.add(" ".join(args.rest), tags=tags, source="user"))
    elif args.action == "load":
        import json
        n = 0
        for f in args.rest:
            for line in Path(f).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    it = json.loads(line)
                    mem.add(it["text"], tags=it.get("tags", []), source=Path(f).name)
                    n += 1
        print(f"已载入 {n} 条")
    elif args.action == "rm":
        for mid in args.rest:
            print(mid, "已删除" if mem.remove(mid) else "不存在")


def cmd_models(args, cfg, workdir):
    for name, m in cfg["models"].items():
        mark = "*" if name == cfg["default_model"] else " "
        line = f"{mark} {name:<14} {m.get('type', 'openai'):<10} {m['model']:<28} {m.get('base_url', '')}"
        if args.test:
            from .providers import key_diagnosis, mask_key
            problem = key_diagnosis(m)
            if problem.startswith("未配置 key"):
                print(line + f"  – 跳过：{problem}")
                continue
            line += f"  key={mask_key(m)}"
            if problem:
                print(line + f"  ✗ {problem}")
                continue
            try:
                p = make_provider(dict(m, retries=0, timeout=min(float(m.get("timeout", 60)), 60)))
                rep = p.chat([{"role": "user", "content": "只回复两个字：在线"}])
                tools = p.chat([{"role": "user", "content": "现在几点？请调用工具。"}],
                               tools=[{"name": "get_time", "description": "获取当前时间",
                                       "parameters": {"type": "object", "properties": {}}}])
                line += f"  ✓ {rep.text.strip()[:20]}  原生工具调用：{'✓' if tools.tool_calls else '✗（建议 tool_mode=\"text\"）'}"
            except Exception as e:  # noqa: BLE001
                msg = " ".join(str(e).split())[:160]
                if m.get("type") == "ollama" and ("refused" in msg or "10061" in msg):
                    msg = "Ollama 没有在运行（没用本地模型可以忽略，或从 forge.toml 删掉 [models.local]）"
                elif "401" in msg:
                    msg += "\n      → key 无效：检查 .env 里的 key 是否完整、和 base_url 是否属于同一种计费（Token Plan 用 tp-，按量付费用 sk-）"
                line += f"  ✗ {msg}"
        print(line)


def main(argv=None):
    """入口：把"用户能看懂的错误"直接显示成一句话，而不是一大段 Python 报错。"""
    try:
        _main(argv)
    except (FileNotFoundError, ValueError, RuntimeError, PermissionError) as e:
        print(f"✗ {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        sys.exit(130)


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="forge", description="Forge：可接任何大模型的自主 Agent")
    ap.add_argument("--model", "-m", help="使用的模型名（forge.toml 中定义）")
    ap.add_argument("--config", help="额外的配置文件")
    ap.add_argument("--dir", "-C", default=".", help="工作目录")
    ap.add_argument("--mode", choices=["ask", "edit", "auto"], help="权限模式")
    ap.add_argument("--resume", action="store_true", help="继续上次会话")
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="执行一个任务")
    r.add_argument("task", nargs="*")
    r.add_argument("-f", "--file")
    r.add_argument("-y", "--yes", action="store_true", help="无人值守：自动批准（危险操作仍会被拒绝）")
    r.add_argument("-q", "--quiet", action="store_true", help="只输出最终结果")

    im = sub.add_parser("import-chats", help="导入聊天记录导出包为长期记忆")
    im.add_argument("paths", nargs="+")
    im.add_argument("--no-llm", action="store_true", help="只存原文，不调用模型提炼")

    ex = sub.add_parser("export-chat", help="把 claude.ai 对话导出为 Markdown 包（含附件）")
    ex.add_argument("target", help="https://claude.ai/chat/<id>（给出浏览器脚本）、下载的 .forge.json、或各网站官方导出的 zip/json")
    ex.add_argument("--out", help="输出目录，默认当前目录")
    ex.add_argument("--max-file-mb", type=float, default=50, help="单个附件超过这个大小就不下载（默认 50）")
    ex.add_argument("--no-files", action="store_true", help="不下载附件，只导出文字")
    ex.add_argument("--no-zip", action="store_true", help="只生成文件夹，不打 zip")
    ex.add_argument("--import-memory", action="store_true", help="导出后顺便导入长期记忆")
    ex.add_argument("--show-script", action="store_true", help="同时把导出脚本打印出来")
    ex.add_argument("--auto-browser", action="store_true",
                    help="用自动化浏览器直接抓取（容易触发人机验证；默认改为给你一段在自己浏览器里运行的脚本）")
    ex.add_argument("--proxy", help="代理地址，如 http://127.0.0.1:7890（Clash 默认端口）；不填则读 HTTPS_PROXY")
    ex.add_argument("--browser", default="auto", choices=["auto", "msedge", "chrome", "chromium"],
                    help="用哪个浏览器：auto=Windows 上用自带 Edge；chromium=Playwright 自带的")

    me = sub.add_parser("memory", help="管理长期记忆")
    me.add_argument("action", choices=["list", "search", "add", "rm", "load"])
    me.add_argument("rest", nargs="*")
    me.add_argument("--all", action="store_true")
    me.add_argument("--profile", action="store_true", help="add 时标记为用户画像（每次都会带入）")

    mo = sub.add_parser("models", help="列出/测试模型")
    mo.add_argument("--test", action="store_true")

    sc = sub.add_parser("schedule", help="定时任务：add 登记 / list 查看 / run 立即触发 / rm 删除")
    sc.add_argument("action", choices=["add", "list", "run", "rm"])
    sc.add_argument("rest", nargs="*", help='add 时：时间 任务描述；run/rm 时：名字')
    sc.add_argument("--name", default="forge-task", help="任务名（默认 forge-task）")

    dr = sub.add_parser("doctor", help="检查各功能的前置条件（SSH、定时任务、导出对话、文档工具…）")
    dr.add_argument("--ssh", action="store_true", help="真的连一次配置的服务器")

    ev = sub.add_parser("eval", help="在评测任务上比较模型")
    ev.add_argument("--models", help="逗号分隔，默认只测 default_model")
    ev.add_argument("--tasks", help="逗号分隔的任务名，默认全部")
    ev.add_argument("--no-verify", action="store_true")

    args = ap.parse_args(argv)
    workdir = Path(args.dir).resolve()
    cfg = load_config(workdir, args.config)
    if args.cmd == "run":
        cmd_run(args, cfg, workdir)
    elif args.cmd == "import-chats":
        cmd_import(args, cfg, workdir)
    elif args.cmd == "memory":
        cmd_memory(args, cfg, workdir)
    elif args.cmd == "export-chat":
        cmd_export(args, cfg, workdir)
    elif args.cmd == "models":
        cmd_models(args, cfg, workdir)
    elif args.cmd == "schedule":
        cmd_schedule(args, cfg, workdir)
    elif args.cmd == "doctor":
        from .doctor import doctor
        sys.exit(1 if doctor(cfg, HOME, args.ssh) else 0)
    elif args.cmd == "eval":
        from .evals import run_evals
        run_evals(cfg, args)
    else:
        cmd_repl(args, cfg, workdir)


if __name__ == "__main__":
    main()
