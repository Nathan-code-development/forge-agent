"""Agent 主循环：想 → 调工具 → 看结果 → 再想……直到完成，然后独立复核。

关键设计（每一条都对应"让普通模型干出强模型的活"）：
- 原生工具调用失败自动降级为文本协议 → 任何模型都能用
- 长输出落盘、上下文快满时自动压缩成交接摘要 → 小上下文模型也能跑长任务
- 死循环检测、未完成待办提醒 → 防止弱模型原地打转或半途而废
- 结束前用全新上下文的复核员独立验收 → 弥补"自己检查自己"的盲区
- 每次会话自动带入相关长期记忆 → 跨对话延续
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from .providers import Provider, ProviderError, Reply, TextToolProvider
from .providers.base import FOLD_MARK
from .prompts import COMPACT, CRITIC, build_system
from .safety import redact
from .tools import Registry, ToolContext


def est_tokens(messages: list[dict]) -> int:
    # 粗估：中文约 1 字 ≈ 1 token，英文约 4 字符 ≈ 1 token；取保守值
    n = 0
    for m in messages:
        c = m.get("content") or ""
        cjk = sum(1 for ch in c if "㐀" <= ch <= "鿿")
        n += cjk + (len(c) - cjk) // 3 + 8
        for tc in m.get("tool_calls") or []:
            n += len(json.dumps(tc["args"], ensure_ascii=False)) // 3 + 8
        n += m.get("think_tokens", 0)      # 思考内容会随历史一起发回去，也占上下文
    return n


WAITING_USER = re.compile(r"待你|待用户|等你|等用户|需要你决定|需你决定|由你决定|待确认|待\s*PM|等\s*PM|拍板|你来定|决定后")


NOT_MINE = re.compile(r"缺少|缺失|就缺|没有提供|未提供|不存在|找不到|原始包|原包|不在包|需要.{0,6}提供|missing|not found|does not exist", re.I)


class Agent:
    def __init__(self, provider: Provider, registry: Registry, ctx: ToolContext, config: dict,
                 ui, critic: Provider | None = None, summarizer: Provider | None = None,
                 session_dir: Path | None = None):
        self.p = provider
        self.reg = registry
        self.ctx = ctx
        self.cfg = config
        self.ui = ui
        self.critic = critic
        self.stopped_early = False
        self.summarizer = summarizer or provider
        self.messages: list[dict] = []
        self.usage = {"input": 0, "output": 0, "steps": 0, "cache_read": 0, "cache_write": 0, "refusals": 0}
        self.session_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.started = time.time()
        self.verified: dict = {}          # 做过的验证（构建/测试/基线对比），压缩上下文也保留
        self._logged: set[int] = set()    # 已写进完整工作日志的消息
        self.session_dir = session_dir
        ctx.spawn = self._spawn
        ctx.registry = registry

    # ---------- 系统提示 ----------
    def system_prompt(self, task: str) -> str:
        mem, prof = [], []
        if self.ctx.memory and self.cfg.get("memory", {}).get("enabled", True):
            k = int(self.cfg.get("memory", {}).get("auto_recall", 8))
            prof = self.ctx.memory.profile()[:20]
            pid = {m["id"] for m in prof}
            mem = [m for m in self.ctx.memory.search(task, k=k + len(pid)) if m["id"] not in pid][:k]
        from .tools.shell import _shell_kind
        extra = self.cfg.get("extra_system", "")
        hosts = self.cfg.get("ssh", {}).get("hosts", {})
        if hosts:
            extra = (extra + "\n\n" if extra else "") + (
                "# 已配置的服务器（remote_run / remote_copy 的 host 参数直接写别名；已配好密钥登录，不用再查配置文件）\n"
                + "\n".join(f"- {k} → {v.get('target', '')}" + (f"（端口 {v['port']}）" if v.get("port") else "")
                             for k, v in hosts.items()))
        cat = self.reg.catalog()
        if cat:
            extra = (extra + "\n\n" if extra else "") + ("# 可按需加载的工具组（用 enable_tools 加载；没加载时这些工具不在你的工具列表里）\n" + cat)
        return build_system(self.ctx.cwd, _shell_kind(self.ctx),
                            self.ctx.skills.catalog() if self.ctx.skills else "", mem, prof, extra)

    # ---------- 调模型（含自动降级） ----------
    def _call(self, messages, tools) -> Reply:
        try:
            rep = self.p.chat(messages, tools)
        except ProviderError as e:
            # 400 且提到 tools/function → 这个模型不支持原生工具调用，降级为文本协议
            body = (e.body or str(e)).lower()
            if (e.status == 400 and tools and not isinstance(self.p, TextToolProvider) and self.p.name != "anthropic"
                    and any(w in body for w in ("tool", "function"))):
                self.ui.info("该模型不支持原生工具调用，已自动切换为文本协议。")
                self.p = TextToolProvider(self.p)
                rep = self.p.chat(messages, tools)
            else:
                raise
        self._add_usage(rep.usage)
        return rep

    def _add_usage(self, u: dict):
        for k in ("input", "output", "cache_read", "cache_write", "refusals"):
            self.usage[k] += u.get(k) or 0

    # ---------- 上下文压缩 ----------
    def _maybe_compact(self):
        limit = self.p.context_window * float(self.cfg.get("compact_at", 0.7))
        if est_tokens(self.messages) < limit or len(self.messages) < 8:
            return
        self.ui.info("上下文接近上限，正在压缩为交接摘要…")
        # 保留系统提示 + 第一条用户消息 + 最近若干条；切点不能落在 tool 结果中间
        keep_tail = 6
        cut = len(self.messages) - keep_tail
        while cut > 2 and self.messages[cut]["role"] == "tool":
            cut -= 1
        middle = self.messages[1:cut]
        if not middle:
            return
        transcript = []
        for m in middle:
            c = m.get("content") or ""
            if m["role"] == "tool":
                c = c[:1500]
            calls = "".join(f"\n[调用 {t['name']} {json.dumps(t['args'], ensure_ascii=False)[:300]}]"
                            for t in m.get("tool_calls") or [])
            transcript.append(f"<{m['role']}>{c}{calls}</{m['role']}>")
        req = [{"role": "system", "content": "你负责为长任务写交接摘要。"},
               {"role": "user", "content": "\n".join(transcript)[-200000:] + "\n\n" + COMPACT}]
        try:
            rep = self.summarizer.chat(req)
            self._add_usage(rep.usage)
            summary = rep.text.strip() or "（摘要生成失败，早期对话已被截断）"
        except ProviderError as e:
            self.ui.error(f"压缩失败：{e}；改为直接截断旧消息")
            summary = "（早期对话已被截断）"
        todo = "\n".join(f"- [{t['status']}] {t['content']}" for t in self.ctx.todos)
        note = (f"[系统：以下是此前工作的交接摘要，原始记录已压缩]\n{summary}"
                + (f"\n\n当前待办：\n{todo}" if todo else "")
                + f"\n\n本会话改动过的文件：{sorted(self.ctx.changed_files)}")
        self.messages = [self.messages[0], {"role": "user", "content": note},
                         {"role": "assistant", "content": "收到，我会基于摘要继续。"}] + self.messages[cut:]

    # ---------- 主循环 ----------
    def run(self, task: str, max_steps: int | None = None) -> str:
        if not self.messages:
            self.messages.append({"role": "system", "content": self.system_prompt(task)})
        self.messages.append({"role": "user", "content": task})
        self.stopped_early = False
        from .power import keep_awake
        with keep_awake(self.ctx.depth == 0 and bool(self.cfg.get("keep_awake", True))):
            return self._run_task(task, max_steps)

    def _run_task(self, task: str, max_steps: int | None) -> str:
        final = self._loop(max_steps or int(self.cfg.get("max_steps", 250)))
        if self.stopped_early:
            # 预算/步数用完时任务本来就没做完：这时复核只会判 FAIL，再交回修正又会悄悄开一份新预算
            if self.ctx.depth == 0:
                self.ui.info("⏸ 任务暂停（预算或步数用完）。输入「继续」接着做，会再给一份同样大小的预算。")
        elif self.cfg.get("verify") and self.critic is not None and self._changed_something():
            for r in range(int(self.cfg.get("verify_rounds", 2))):
                ok, report = self._verify(task, final)
                if ok:
                    self.ui.info("✓ 独立复核通过")
                    break
                if ok is None:
                    # 复核员自己没查完（步数/预算用完），不能当成 FAIL 交回去改
                    self.ui.info("… 复核员没能在步数内查完，这一轮不下结论（不算失败，也不算通过）。")
                    break
                self.ui.info(f"✗ 复核未通过（第 {r + 1} 轮），交回修正")
                self.messages.append({"role": "user", "content":
                                      "[系统：独立复核员检查了你的结果，发现以下问题。请逐条核实并修复，"
                                      "确实不是问题的说明理由；完成后重新给出最终答复。]\n\n" + report})
                final = self._loop(int(self.cfg.get("max_steps", 250)) // 2)
        self._save_session()
        return final

    DELIVERABLE = re.compile(r"[\w\-.()\u4e00-\u9fff/\\:]+\.(?:pptx|docx|xlsx|pdf|zip|html|tex|csv|md|bat|ps1|sh|py|png|json|txt)\b", re.I)

    def _missing_deliverables(self, text: str) -> list[str]:
        """答复里说"已生成 xxx.pptx"，但文件不存在 → 拦下来。只在本会话写过文件或跑过命令时检查。"""
        if not self._did_work():
            return []
        names = set()
        for m in self.DELIVERABLE.finditer(text):
            seps = "。；;！!？?\n"
            lo = max([text.rfind(c, 0, m.start()) for c in seps] + [-1]) + 1
            his = [i for i in (text.find(c, m.end()) for c in seps) if i != -1]
            around = text[lo: min(his) if his else len(text)]     # 只看同一句话
            if NOT_MINE.search(around):      # "原始包里就缺 xxx.json"——说的是缺的东西，不是自己的交付物
                continue
            names.add(m.group(0).strip("`'\"（）()"))
        known = {Path(f).name for f in self.ctx.changed_files} | {Path(f).name for f in self.ctx.read_files}
        missing = []
        for n in sorted(names):
            if n.startswith(("http", "www.")) or "://" in n:
                continue
            p = Path(n)
            cands = [p] if p.is_absolute() else [self.ctx.cwd / p, self.ctx.workspace / p]
            if any(c.exists() for c in cands) or p.name in known:
                continue
            try:
                found = any(True for _ in self.ctx.workspace.rglob(p.name))
            except OSError:
                found = False
            if not found:
                missing.append(n)
        return missing[:8]

    FOLD_MARK = FOLD_MARK

    def _fold_old_outputs(self):
        """只保留最近几次工具输出的全文，更早的截成头尾。每步都要把整个上下文重新发给模型，
        旧输出不折叠的话，token 会随步数平方级增长。
        攒够一批再折叠：每次折叠都改动前文，会让后面的提示缓存和思考内容作废，不能每步都做。"""
        keep = int(self.cfg.get("keep_recent_outputs", 8))
        limit = int(self.cfg.get("fold_outputs_over", 2500))
        tool_idx = [i for i, m in enumerate(self.messages) if m.get("role") == "tool"]
        old = [i for i in (tool_idx[:-keep] if keep else tool_idx)
               if len(self.messages[i].get("content") or "") > limit
               and self.FOLD_MARK not in self.messages[i]["content"]]
        batch = self.cfg.get("fold_batch_tokens")
        batch = int(self.p.context_window * 0.25) if batch is None else int(batch)
        if not old or est_tokens([self.messages[i] for i in old]) < batch:
            return
        for i in old:
            c = self.messages[i]["content"]
            self.messages[i]["content"] = c[:1200] + "\n" + self.FOLD_MARK + "\n" + c[-300:]

    def _delivery_checks(self, final: str) -> str:
        """交付前由外壳把关：文档里的名字是否真实存在、改过的代码是否做过对应验证。"""
        from .checks import claims_check, verification_gaps
        problems = []
        try:
            gaps = verification_gaps(self.messages, self.ctx.workspace, self.started, self.verified)
        except OSError:
            gaps = []
        problems += gaps
        docs = {"最终答复": final}
        for f in sorted(self.ctx.changed_files):
            p = Path(f)
            if p.suffix.lower() in (".md", ".txt") and p.exists() and p.stat().st_size < 400_000:
                docs[str(p)] = p.read_text(encoding="utf-8", errors="ignore")
        grounded = "\n".join(m.get("content") or "" for m in self.messages if m.get("role") == "tool")
        said = "\n".join(m.get("content") or "" for m in self.messages
                         if m.get("role") == "user" and not (m.get("content") or "").startswith("[系统"))
        try:
            missing, _ = claims_check(docs, self.ctx.workspace, grounded, said)
        except OSError:
            missing = []
        if missing:
            problems.append("你的答复/文档里写了这些名字，但在项目文件和本次的工具输出里都找不到："
                            + "、".join(f"`{x}`" for x in missing)
                            + "。逐个用 grep 去代码里核实：不存在的就按代码实际情况改正或删掉；"
                              "确实来自第三方库或项目外的，在文档里注明出处。")
        try:
            from .checks import runtime_risks, risks_unreported
            left = risks_unreported(runtime_risks(self.ctx.workspace), final)
        except OSError:
            left = []
        if left:
            problems.append("工作目录里有这些会影响交付后运行的情况，但最终答复没有写到。请在答复（和变更说明）里加一节"
                            "「运行风险」，逐条写明现状、影响和处理办法；确认与本任务无关的也写一句说明：\n"
                            + "\n".join("   - " + r["detail"] for r in left[:8]))
        if not problems:
            return ""
        self.ui.info("交付前自动检查发现 %d 个问题，交回修正" % len(problems))
        return ("[系统：交付前自动检查发现以下问题，请处理后再给最终答复（做不到的写明原因，不要假装做了）：\n"
                + "\n".join(f"{i}. {x}" for i, x in enumerate(problems, 1)) + "]")

    def _changed_something(self) -> bool:
        """有没有改过东西：写文件，或执行过非只读的命令。纯查看类任务不跑复核，省一半 token。
        verify = "always" 时总是复核。"""
        if self.cfg.get("verify") == "always":
            return True
        from .safety import is_read_only
        if self.ctx.changed_files:
            return True
        for m in self.messages:
            for tc in m.get("tool_calls") or []:
                t = self.reg.tools.get(tc["name"])
                if t is None:
                    continue
                if tc["name"] in ("run_command", "remote_run") and not is_read_only(tc["args"].get("command", "")):
                    return True
                if t.kind == "write" or tc["name"] in ("remote_copy", "schedule_task", "load_test", "isolation_check"):
                    return True
                if tc["name"] == "http_request" and str(tc["args"].get("method", "GET")).upper() not in ("GET", "HEAD"):
                    return True
        return False

    def _did_work(self) -> bool:
        return bool(self.ctx.changed_files) or any(
            tc["name"] == "run_command" for m in self.messages for tc in m.get("tool_calls") or [])

    def _loop(self, max_steps: int) -> str:
        recent: list[str] = []
        nudged = 0
        empty = 0
        checked_files = False
        checked_delivery = False
        budget = int(self.cfg.get("task_token_budget", 15_000_000))
        start_in = self.usage["input"]
        warned = False
        wrap = getattr(self, "wrap_up", None)        # 复核员：快到步数上限时先收口，别查到一半没结论
        for step in range(max_steps):
            if wrap and step == max(1, max_steps - wrap[0]):
                self.messages.append({"role": "user", "content": wrap[1]})
            spent = self.usage["input"] - start_in
            if budget and spent > budget:
                self.stopped_early = True
                self.messages.append({"role": "user", "content":
                                      f"[系统：本次任务已读入 {spent:,} token，超过预算 {budget:,}。立即停止调用工具，"
                                      "用几句话说明：做成了什么、卡在哪里、你建议用户接下来怎么做。]"})
                fallback = (f"（已超过本次任务的 token 预算 {budget:,}，自动停止。已改动的文件："
                            f"{sorted(self.ctx.changed_files) or '无'}。输入「继续」会接着做，或在 forge.toml 调大 task_token_budget。）")
                try:
                    return self._call(self.messages, None).text.strip() or fallback
                except ProviderError:
                    return fallback
            if budget and not warned and spent > budget * 0.6:
                warned = True
                self.messages.append({"role": "user", "content":
                                      f"[系统：本次任务已用掉 token 预算的 60%（{spent:,}/{budget:,}）。如果同一个问题已经换了几种办法"
                                      "还没解决，现在就停下来，向用户说明情况并请他决定，不要继续试。]"})
            self._fold_old_outputs()
            self._maybe_compact()
            tools = self.reg.schemas()          # 每步重新取：enable_tools 加载的组下一步就能用
            try:
                rep = self._call(self.messages, tools)
            except ProviderError as e:
                self.ui.error(f"模型调用失败：{e}")
                return f"（模型调用失败：{e}）"
            self.usage["steps"] += 1
            if rep.text.strip():
                self.ui.assistant(rep.text)
            msg = {"role": "assistant", "content": rep.text}
            if rep.tool_calls:
                msg["tool_calls"] = [{"id": c.id, "name": c.name, "args": c.args} for c in rep.tool_calls]
            if rep.reasoning:
                msg["reasoning"] = rep.reasoning
            if rep.raw:
                msg["raw"] = rep.raw
            if rep.reasoning or rep.raw:
                msg["think_tokens"] = max(0, (rep.usage.get("output") or 0) - est_tokens([msg]))
            self.messages.append(msg)

            if rep.stop_reason == "refusal":
                # 被安全分类器拦下：追问只会再被拦，直接停并计数（评测时要和"没做出来"分开统计）
                self.usage["refusals"] += 1
                self.stopped_early = True
                self.ui.error("模型的安全分类器拒绝了这次请求，任务停止。")
                return rep.text.strip() or "（模型的安全分类器拒绝了这次请求）"

            if not rep.tool_calls:
                if not rep.text.strip():
                    empty += 1
                    if empty <= 2:
                        self.messages.append({"role": "user", "content": "[系统：你的回复是空的。请继续完成任务，或给出最终答复。]"})
                        continue
                if rep.stop_reason in ("length", "max_tokens"):
                    self.messages.append({"role": "user", "content": "[系统：输出被截断了，请从中断处继续。若在写大文件，请分多次 edit/写入。]"})
                    continue
                missing = self._missing_deliverables(rep.text) if not checked_files else []
                checked_files = True
                if missing:
                    self.messages.append({"role": "user", "content":
                                          "[系统：你的答复里提到了这些文件，但在工作目录里找不到："
                                          + "、".join(missing) + "。如果它们是你要交付的成果，请确认已经生成并写在正确的位置；"
                                          "如果只是提到别处的文件，请忽略本提示，重新给出最终答复。]"})
                    continue
                if not checked_delivery and self.ctx.depth == 0 and self._did_work():
                    checked_delivery = True
                    note = self._delivery_checks(rep.text)
                    if note:
                        self.messages.append({"role": "user", "content": note})
                        continue
                open_items = [t for t in self.ctx.todos if t["status"] not in ("completed", "blocked")
                              and not WAITING_USER.search(t["content"])]
                if open_items and nudged < 2:
                    nudged += 1
                    self.messages.append({"role": "user", "content":
                                          "[系统：待办里还有未完成项："
                                          + "；".join(t["content"] for t in open_items)
                                          + "。如果确实已完成请更新待办；如果做不了请说明原因。否则继续。]"})
                    continue
                return rep.text

            for c in rep.tool_calls:
                sig = c.name + json.dumps(c.args, sort_keys=True, ensure_ascii=False)
                recent.append(sig)
                self.ui.tool_start(c.name, c.args)
                result, err = self.reg.run(c.name, c.args, self.ctx)
                if recent[-3:].count(sig) == 3:
                    result += ("\n\n[系统：你已经连续 3 次用完全相同的参数调用这个工具。"
                               "结果不会变——请换一种方法，或者向用户说明卡在哪里。]")
                self.ui.tool_end(c.name, result, err)
                if not err:
                    from .checks import record_verification
                    record_verification(self.verified, c.name, c.args, result)
                self.messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": result})
            try:   # 每步都存一次：进程被意外关掉时，forge --resume 能接着做
                self._save_session()
            except OSError:
                pass
        self.stopped_early = True
        self.messages.append({"role": "user", "content": wrap[2] if wrap else "[系统：已达到最大步数。请总结目前完成了什么、还差什么。]"})
        try:
            rep = self._call(self.messages, None)
            return rep.text
        except ProviderError:
            return "（已达最大步数）"

    # ---------- 独立复核 ----------
    def _verify(self, task: str, final: str) -> tuple[bool, str]:
        self.ui.info("正在用独立上下文复核结果…")
        changed = "\n".join(sorted(self.ctx.changed_files)) or "（无）"
        sub = self._child(self.critic, CRITIC, read_only=True)
        steps = int(self.cfg.get("verify_max_steps", 60))
        sub.wrap_up = (6,
                       "[系统：复核步数只剩约 6 步。不要再开新的大检查（全量测试、npm install）；"
                       "把手头的核查收尾，然后写结论：已经实锤的问题逐条列出并给 VERDICT: FAIL；"
                       "全部核实无误才给 VERDICT: PASS；没来得及查的项写成\"未复核\"。]",
                       "[系统：复核步数已用完。立即停止调用工具，按已核实的内容写结论：实锤的问题逐条列出（文件、位置、复现方式）"
                       "并以 VERDICT: FAIL 结尾；没发现问题就写明哪些项未复核，再以 VERDICT: PASS 结尾。]")
        try:
            report = sub.run(
                f"## 原始任务\n{task}\n\n## 助手的最终答复\n{final}\n\n## 助手改动过的文件\n{changed}\n\n"
                f"工作目录：{self.ctx.cwd}\n你最多有 {steps} 步。请开始核查。", max_steps=steps)
        except Exception as e:          # 复核途中网络彻底断了：不能连主任务的成果一起丢掉
            self._add_usage(sub.usage)
            return None, f"复核中断（{type(e).__name__}: {e}），这一轮不下结论。"
        self._add_usage(sub.usage)
        up = report.upper().replace("：", ":").replace(" ", "")
        if "VERDICT:FAIL" in up:
            return False, report         # 哪怕步数用完：实锤的问题也要交回去修
        if "VERDICT:PASS" in up and not (sub.stopped_early and "未复核" in report):
            return True, report
        return None, report              # 没查完 / 没给结论

    # ---------- 子 Agent ----------
    def _child(self, provider: Provider, system: str, read_only: bool = False) -> "Agent":
        from copy import copy
        from .tools import Registry
        reg = Registry()
        for t in self.reg.tools.values():
            if t.name in ("delegate", "ask_user", "todo_write", "memory_save"):
                continue
            if read_only and (t.kind == "write" or t.name in ("load_test", "isolation_check", "schedule_task", "remote_copy")):
                continue
            reg.add(t)
        reg.active = set(self.reg.active)
        cctx = copy(self.ctx)
        cctx.todos, cctx.depth = [], self.ctx.depth + 1
        cctx.read_files = dict(self.ctx.read_files)
        cctx.changed_files = set() if read_only else self.ctx.changed_files
        cfg = dict(self.cfg, verify=False)
        child = Agent(provider, reg, cctx, cfg, self.ui)
        child.messages = [{"role": "system", "content": system + "\n\n" + self.system_prompt("")[:3000]}]
        return child

    SUB_SYSTEM = ("你是一个子助手，独立完成交给你的任务。省着用步数：先 grep 定位，再只读需要的片段，不要通读大文件。\n"
                  "最后的报告是主助手唯一能看到的东西，它会直接拿来用、不再重读你读过的文件，所以报告要：\n"
                  "- 先给结论，再给证据；每条证据带 文件:行号，并贴出主助手改代码时要用到的关键原文片段（原样，不要改写）；\n"
                  "- 只写和任务有关的发现，不复述过程，总长不超过 120 行；\n"
                  "- 没查到/不确定的明确写出来，不要猜。")

    def _spawn(self, task: str, context: str = "") -> str:
        self.ui.info(f"↳ 派出子 Agent：{task[:80]}")
        child = self._child(self.p, self.SUB_SYSTEM)
        child.cfg["task_token_budget"] = int(self.cfg.get("delegate_token_budget", 1_200_000))
        out = child.run(f"{task}\n\n背景：{context}" if context else task,
                        max_steps=int(self.cfg.get("delegate_max_steps", 25)))
        self._add_usage(child.usage)
        self.ctx.read_files.update(child.ctx.read_files)
        return out

    # ---------- 会话保存 ----------
    def _save_session(self):
        if not self.session_dir:
            return
        self.session_dir.mkdir(parents=True, exist_ok=True)
        f = self.session_dir / f"{self.session_id}.json"
        self._append_transcript()
        data = {"id": self.session_id, "cwd": str(self.ctx.cwd), "model": self.p.model,
                "usage": self.usage, "todos": self.ctx.todos, "verified": self.verified,
                "messages": [self._for_disk(m) for m in self.messages]}
        f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    @staticmethod
    def _for_disk(m: dict) -> dict:
        """raw 是未脱敏的原始内容，不落盘：恢复会话时按普通消息重建，只是少了之前的思考内容。"""
        d = {k: v for k, v in m.items() if k not in ("raw", "think_tokens")}
        d["content"] = redact(m.get("content") or "")
        if m.get("reasoning"):
            d["reasoning"] = redact(m["reasoning"])
        return d

    def _append_transcript(self):
        """完整工作日志（只追加、不压缩）：sessions/<id>.log.jsonl。会话文件在压缩上下文后只剩交接摘要，
        事后要复盘每一步，看这个日志。"""
        new = [m for m in self.messages if id(m) not in self._logged and m.get("role") != "system"]
        if not new:
            return
        with open(self.session_dir / f"{self.session_id}.log.jsonl", "a", encoding="utf-8") as fh:
            for m in new:
                self._logged.add(id(m))
                rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "role": m.get("role"),
                       "content": redact(m.get("content") or "")}
                if m.get("tool_calls"):
                    rec["tool_calls"] = [{"name": tc["name"], "args": tc["args"]} for tc in m["tool_calls"]]
                if m.get("name"):
                    rec["tool"] = m["name"]
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def load_session(self, f: Path):
        data = json.loads(f.read_text(encoding="utf-8"))
        self.messages = data["messages"]
        self.verified = dict(data.get("verified") or {})
        self._logged = {id(m) for m in self.messages}
        self.ctx.todos[:] = data.get("todos", [])
        self.session_id = data["id"]
        try:   # 会话 id 前缀就是创建时间；恢复的会话也要从那时起算"本会话改过的文件"
            self.started = time.mktime(time.strptime(self.session_id[:15], "%Y%m%d-%H%M%S"))
        except ValueError:
            pass
