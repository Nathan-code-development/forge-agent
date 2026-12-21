"""导入聊天记录导出包（你上传的那种 .zip / .md），变成长期记忆。

  forge import-chats 对话导出.zip [更多.zip ...]

做两件事：
1. 把每段对话的"用户↔助手"正文（去掉工具调用细节）切块，存成可检索的原文记忆（kind=transcript）；
2. 若配置了模型，再让模型从每块里提炼长期事实（profile/env/project/decision/todo/lesson），存为 kind=fact。
全程做密钥脱敏——你的旧对话里有 API key、订阅链接、token，这些不会进记忆。"""
from __future__ import annotations

import json
import re
import tempfile
import zipfile
from pathlib import Path

from .prompts import EXTRACT_MEMORY
from .providers.base import parse_json_loose
from .safety import redact

HEAD = re.compile(r"^#{2,3}\s*(👤|🤖)\s*([^\n]*)$", re.M)


def _from_official(path: Path, workdir: Path) -> list[Path]:
    """官方「导出数据」的 conversations.json（或含它的 zip）→ 先转成 Markdown 再导入。"""
    from .chat_export import load_official_export, write_package
    out = workdir / (path.stem + "_official")
    return [write_package(c, out, unique=True) / "对话记录.md" for c in load_official_export(path)]


def find_transcripts(path: Path, workdir: Path) -> list[Path]:
    if path.is_file() and path.suffix.lower() == ".md":
        return [path]
    if path.is_file() and path.suffix.lower() == ".json":
        return _from_official(path, workdir)
    if path.is_file() and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            has_md = any(n.lower().endswith(".md") for n in names)
            if any(n.endswith("conversations.json") for n in names) or (
                    not has_md and any(n.lower().endswith(".json") for n in names)):
                return _from_official(path, workdir)
    if path.is_dir():
        return [p for p in path.rglob("*.md") if _looks_like_chat(p)]
    if path.suffix.lower() == ".zip":
        out = workdir / path.stem
        out.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                # 只解压 .md，防路径穿越
                name = info.filename
                if not name.lower().endswith(".md") or ".." in Path(name).parts:
                    continue
                target = (out / name).resolve()
                if out.resolve() not in target.parents:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(info))
        return [p for p in out.rglob("*.md") if _looks_like_chat(p)]
    return []


def _looks_like_chat(p: Path) -> bool:
    try:
        head = p.read_text(encoding="utf-8", errors="replace")[:200000]
    except OSError:
        return False
    return len(HEAD.findall(head)) >= 2


def _clean_body(lines: list[str]) -> str:
    body = "\n".join(lines)
    body = re.sub(r"<a id=.*?</a>", "", body)
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "[图片]", body)
    return re.sub(r"\n{3,}", "\n\n", body).strip().strip("-").strip()


def parse_transcript(md: str) -> tuple[str, list[dict]]:
    """两种策略各解析一次，用文件自己声明的消息数来选：
    - 严格（默认）：折叠块里也跟踪代码围栏——防止工具输出里贴着的别的对话记录被当成消息；
    - 宽松：折叠块里不看代码围栏——旧版导出文件里工具结果的围栏常常不配对，严格模式会漏掉后面的消息。"""
    title, strict = _parse(md, fences_in_details=True)
    m = re.search(r"(?:消息数[：:]\s*|主线\s*)(\d+)", md[:3000])
    if not m:
        return title, strict
    declared = int(m.group(1))
    _, loose = _parse(md, fences_in_details=False)
    ok = [r for r in (strict, loose) if len(r) <= declared]
    return title, (max(ok, key=len) if ok else strict)


def _parse(md: str, fences_in_details: bool) -> tuple[str, list[dict]]:
    """逐行解析导出的 Markdown。
    - <details> 里的工具调用/结果整块跳过（按层数配对，不用正则一刀切）；
    - 代码块（``` 围栏）里的内容不当作标题——工具输出里常贴着别的对话记录，里面也有"## 👤 用户"这种行；
    - 遇到正文里的「## 附录」就结束。"""
    title = (re.match(r"#\s*(.+)", md) or [None, "对话"])[1].strip()
    turns: list[dict] = []
    cur: dict | None = None
    fence, depth = None, 0

    def flush():
        if cur is not None:
            text = _clean_body(cur["lines"])
            if text:
                turns.append({"role": cur["role"], "meta": cur["meta"], "text": text})

    for line in md.splitlines():
        st = line.strip()
        if depth > 0 and not fences_in_details:
            fence = None
        if fence:                                     # 在代码块里
            if depth == 0 and cur is not None:
                cur["lines"].append(line)
            if len(line) - len(line.lstrip(" ")) <= 3 and re.fullmatch(re.escape(fence[0]) + "{" + str(len(fence)) + ",}", st):
                fence = None
            continue
        # Markdown 规定代码围栏最多缩进 3 个空格；Python 3.13 报错里缩进很深的 "~~~~^^" 不是围栏
        m = re.match(r"^ {0,3}(`{3,}(?!.*`)|~{3,})", line)
        if m and (depth == 0 or fences_in_details):
            fence = m.group(1)
            if depth == 0 and cur is not None:
                cur["lines"].append(line)
            continue
        if st.startswith("<details"):
            depth += 1
            if "</details>" in st:                    # 同一行开合
                depth -= 1
            continue
        if st.startswith("</details>") and depth > 0:
            depth -= 1
            continue
        if depth > 0:
            continue
        if re.match(r"^#{1,2}\s*附录", st):
            break
        h = HEAD.match(line)
        if h:
            flush()
            cur = {"role": "user" if h.group(1) == "👤" else "assistant", "meta": h.group(2).strip(), "lines": []}
            continue
        if cur is not None:
            cur["lines"].append(line)
    flush()
    return title, turns


def chunk_turns(turns: list[dict], size: int = 12000) -> list[str]:
    chunks, cur = [], ""
    for t in turns:
        txt = t["text"]
        if t["role"] == "assistant" and len(txt) > 4000:
            txt = txt[:2500] + "\n…\n" + txt[-1500:]
        piece = f"【{'用户' if t['role'] == 'user' else '助手'} {t['meta']}】\n{txt}\n\n"
        if len(cur) + len(piece) > size and cur:
            chunks.append(cur)
            cur = ""
        cur += piece[: size]
    if cur:
        chunks.append(cur)
    return chunks


def import_chats(paths: list[Path], memory, provider=None, ui=None, data_dir: Path | None = None,
                 max_chunks_per_chat: int = 60) -> dict:
    say = (ui.info if ui else print)
    stats = {"chats": 0, "turns": 0, "transcript": 0, "facts": 0}
    tmp = Path(tempfile.mkdtemp(prefix="forge-import-", dir=str(data_dir) if data_dir else None))
    for p in paths:
        for md_file in find_transcripts(p, tmp):
            title, turns = parse_transcript(md_file.read_text(encoding="utf-8", errors="replace"))
            if not turns:
                continue
            stats["chats"] += 1
            stats["turns"] += len(turns)
            say(f"· {title}：{len(turns)} 轮")
            chunks = chunk_turns(turns)
            # 1) 原文块：用户的话最能反映需求，单独存短摘录
            for t in turns:
                bare = re.sub(r"\[图片\]|📎[^\n]*|\*\*上传的文件[^\n]*|-\s*📎[^\n]*|\s", "", t["text"])
                if t["role"] == "user" and len(bare) > 8:
                    memory.add(f"[{title}｜{t['meta']}] 用户：{t['text'][:600]}",
                               tags=["transcript", title], source=str(md_file.name), kind="transcript")
                    stats["transcript"] += 1
            # 2) 提炼事实
            if provider is None:
                continue
            sel = chunks if len(chunks) <= max_chunks_per_chat else (
                chunks[: max_chunks_per_chat // 3] + chunks[-(max_chunks_per_chat * 2 // 3):])
            for i, ch in enumerate(sel, 1):
                say(f"  提炼 {i}/{len(sel)} …")
                try:
                    rep = provider.chat([
                        {"role": "system", "content": "你负责从对话中提炼长期记忆，只输出 JSON。"},
                        {"role": "user", "content": f"对话标题：{title}\n\n{redact(ch)}\n\n{EXTRACT_MEMORY}"}])
                    facts = _parse_facts(rep.text)
                except Exception as e:  # noqa: BLE001
                    say(f"  跳过（{e}）")
                    continue
                for f in facts:
                    memory.add(f["text"], tags=f.get("tags", []) + [title], source=title, kind="fact")
                    stats["facts"] += 1
    return stats


def _parse_facts(text: str) -> list[dict]:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        try:
            arr = parse_json_loose('{"a":' + m.group(0) + "}")["a"]
        except Exception:
            return []
    out = []
    for x in arr:
        if isinstance(x, str):
            x = {"text": x, "tags": []}
        if isinstance(x, dict) and x.get("text"):
            out.append({"text": str(x["text"]), "tags": [str(t) for t in x.get("tags", [])]})
    return out
