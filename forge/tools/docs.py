"""文档类工具（纯标准库）：doc_inspect（读 pptx/docx/xlsx/pdf）、pptx_lint（PPT 排版检查）、latex_build（编译 LaTeX）。

来源：汇报 PPT（页数限制、表格被卡片压住、文字溢出）、讲稿写进备注、
LaTeX 简历（pdflatex 一次编过、不超过 2 页、照片放右上角）、上传的文件其实是空的/重复的。

生成这些文件仍由 Agent 写 python-pptx / python-docx / openpyxl 脚本完成（见技能 presentation-deck），
这里负责"读回来检查"，让没有视觉能力的模型也能发现排版问题。"""
from __future__ import annotations

import hashlib
import math
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import Tool, ToolContext, truncate

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
EMU_PER_PT = 12700
EMU_PER_IN = 914400


def _file_facts(p: Path) -> str:
    b = p.read_bytes()
    md5 = hashlib.md5(b).hexdigest()
    warn = "  ⚠ 空文件（0 字节）——很可能上传时出了问题" if not b else ""
    return f"{p.name}  {len(b):,} 字节  md5={md5}{warn}"


def _rels(z: zipfile.ZipFile, part: str) -> dict:
    d, f = part.rsplit("/", 1)
    rp = f"{d}/_rels/{f}.rels"
    if rp not in z.namelist():
        return {}
    root = ET.fromstring(z.read(rp))
    out = {}
    for r in root.findall("rel:Relationship", NS):
        tgt = r.get("Target")
        if not r.get("TargetMode") == "External":
            tgt = tgt.lstrip("/") if tgt.startswith("/") else f"{d}/{tgt}"   # 绝对路径相对于包根
            parts = []
            for seg in tgt.replace("\\", "/").split("/"):
                if seg == "..":
                    parts and parts.pop()
                elif seg not in (".", ""):
                    parts.append(seg)
            tgt = "/".join(parts)
        out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1], tgt)
    return out


def _slides(z: zipfile.ZipFile) -> list[str]:
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = _rels(z, "ppt/presentation.xml")
    out = []
    for sid in pres.findall("p:sldIdLst/p:sldId", NS):
        rid = sid.get(f"{{{NS['r']}}}id")
        if rid in rels:
            out.append(rels[rid][1])
    return out


def _slide_size(z) -> tuple[int, int]:
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    sz = pres.find("p:sldSz", NS)
    return (int(sz.get("cx")), int(sz.get("cy"))) if sz is not None else (12192000, 6858000)


def _paras(el) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(f"{{{NS['a']}}}t")) for p in el.iter(f"{{{NS['a']}}}p")]


def _pptx(p: Path, max_chars: int) -> str:
    out = []
    with zipfile.ZipFile(p) as z:
        W, H = _slide_size(z)
        slides = _slides(z)
        out.append(f"幻灯片 {len(slides)} 页，尺寸 {W / EMU_PER_IN:.2f}×{H / EMU_PER_IN:.2f} 英寸")
        for i, sp in enumerate(slides, 1):
            root = ET.fromstring(z.read(sp))
            rels = _rels(z, sp)
            texts = [t for t in _paras(root) if t.strip()]
            tables = len(root.findall(".//a:tbl", NS))
            pics = sum(1 for v in rels.values() if v[0] == "image")
            out.append(f"\n## 第 {i} 页" + (f"（表格 {tables}）" if tables else "") + (f"（图片 {pics}）" if pics else ""))
            out.extend(f"  {t}" for t in texts)
            notes = [v[1] for v in rels.values() if v[0] == "notesSlide"]
            if notes and notes[0] in z.namelist():
                nt = [t for t in _paras(ET.fromstring(z.read(notes[0]))) if t.strip() and not t.strip().isdigit()]
                if nt:
                    out.append("  【备注】" + " / ".join(nt))
    return "\n".join(out)


def _docx(p: Path, max_chars: int) -> str:
    out = []
    with zipfile.ZipFile(p) as z:
        if "docProps/app.xml" in z.namelist():
            m = re.search(rb"<Pages>(\d+)</Pages>", z.read("docProps/app.xml"))
            if m:
                out.append(f"（文档属性记录的页数：{m.group(1).decode()}，以 Word 最后一次保存时为准）")
        root = ET.fromstring(z.read("word/document.xml"))
        body = root.find("w:body", NS)
        w = NS["w"]
        for el in body:
            if el.tag == f"{{{w}}}p":
                txt = "".join(t.text or "" for t in el.iter(f"{{{w}}}t"))
                st = el.find("w:pPr/w:pStyle", NS)
                style = st.get(f"{{{w}}}val") if st is not None else ""
                m = re.match(r"(?i)heading\s*(\d)|标题\s*(\d)|^(\d)$", style or "")
                if m and txt.strip():
                    lvl = int(next(g for g in m.groups() if g))
                    out.append("#" * lvl + " " + txt)
                elif txt.strip():
                    out.append(txt)
            elif el.tag == f"{{{w}}}tbl":
                for tr in el.iter(f"{{{w}}}tr"):
                    cells = ["".join(t.text or "" for t in tc.iter(f"{{{w}}}t")) for tc in tr.iter(f"{{{w}}}tc")]
                    out.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
                out.append("")
    return "\n".join(out)


def _xlsx(p: Path, max_chars: int, max_rows: int = 30) -> str:
    out = []
    with zipfile.ZipFile(p) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("s:si", NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['s']}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = _rels(z, "xl/workbook.xml")
        for sh in wb.findall("s:sheets/s:sheet", NS):
            name = sh.get("name")
            tgt = rels.get(sh.get(f"{{{NS['r']}}}id"), ("", ""))[1]
            if tgt not in z.namelist():
                continue
            root = ET.fromstring(z.read(tgt))
            rows = root.findall(".//s:sheetData/s:row", NS)
            nform = len(root.findall(".//s:f", NS))
            out.append(f"\n## 工作表「{name}」：{len(rows)} 行，公式 {nform} 个")
            for row in rows[:max_rows]:
                vals = []
                for c in row.findall("s:c", NS):
                    v = c.find("s:v", NS)
                    f = c.find("s:f", NS)
                    val = v.text if v is not None else ""
                    if c.get("t") == "s" and val:
                        val = shared[int(val)] if int(val) < len(shared) else val
                    elif c.get("t") == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{{{NS['s']}}}t"))
                    if f is not None and f.text:
                        val = f"={f.text} → {val}" if val else f"={f.text}（文件里没有缓存计算结果）"
                    vals.append(f"{c.get('r')}:{val}")
                out.append("  " + "  ".join(vals))
            if len(rows) > max_rows:
                out.append(f"  …还有 {len(rows) - max_rows} 行")
    return "\n".join(out)


def _pdf(p: Path, max_chars: int) -> str:
    info = ""
    if shutil.which("pdfinfo"):
        r = subprocess.run(["pdfinfo", str(p)], capture_output=True)
        m = re.search(rb"Pages:\s+(\d+)", r.stdout)
        if m:
            info = f"共 {m.group(1).decode()} 页\n"
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True)
        return info + r.stdout.decode("utf-8", "replace")
    try:
        import pypdf  # noqa: F401
        rd = pypdf.PdfReader(str(p))
        return f"共 {len(rd.pages)} 页\n" + "\n\n".join(f"--- 第 {i} 页 ---\n{pg.extract_text() or ''}"
                                                     for i, pg in enumerate(rd.pages, 1))
    except ImportError:
        pass
    raw = p.read_bytes()
    n = len(re.findall(rb"/Type\s*/Page[^s]", raw))
    return (f"约 {n} 页。本机没有 pdftotext 也没有 pypdf，读不出文字。"
            "可以 pip install pypdf，或安装 poppler（Windows 可用 conda install poppler）。")


def doc_inspect(ctx: ToolContext, path: str, max_chars: int = 30000) -> str:
    p = ctx.resolve(path)
    if not p.exists():
        return f"文件不存在：{p}"
    facts = _file_facts(p)
    if p.stat().st_size == 0:
        return facts
    ext = p.suffix.lower()
    try:
        if ext in (".pptx", ".potx"):
            body = _pptx(p, max_chars)
        elif ext in (".docx", ".dotx"):
            body = _docx(p, max_chars)
        elif ext in (".xlsx", ".xlsm"):
            body = _xlsx(p, max_chars)
        elif ext == ".pdf":
            body = _pdf(p, max_chars)
        else:
            return facts + "\n不是 pptx/docx/xlsx/pdf；文本文件请用 read_file。"
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        return facts + f"\n文件结构损坏或不是有效的 Office 文件：{e}"
    return truncate(facts + "\n" + body, ctx, limit=int(max_chars))


# ---------------------------------------------------------------- pptx_lint
def _xfrm(el):
    x = el.find("p:spPr/a:xfrm", NS)
    if x is None:
        x = el.find("p:xfrm", NS)
    if x is None:
        return None
    off, ext = x.find("a:off", NS), x.find("a:ext", NS)
    if off is None or ext is None:
        return None
    return int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))


def _name(el) -> str:
    nv = el.find(".//p:cNvPr", NS)
    return nv.get("name") if nv is not None else el.tag.split("}")[-1]


def _overlap(a, b) -> int:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    w = min(ax + aw, bx + bw) - max(ax, bx)
    h = min(ay + ah, by + bh) - max(ay, by)
    return w * h if w > 0 and h > 0 else 0


def _text_need(el, box) -> dict:
    """粗估文字需要的尺寸（EMU）。中文按 1 个字宽，英文按 0.55 个字宽，行高 1.2 倍字号。"""
    x, y, cx, cy = box
    body = el.find(".//p:txBody", NS)
    res = {"need_h": 0.0, "have_h": cy, "need_w": 0.0, "wrap_none": False, "grow": False, "shrink": False}
    if body is None:
        return res
    bp = body.find("a:bodyPr", NS)
    ins = lambda k, d: int(bp.get(k, d)) if bp is not None and bp.get(k) else d  # noqa: E731
    lr = ins("lIns", 91440) + ins("rIns", 91440)
    tb = ins("tIns", 45720) + ins("bIns", 45720)
    width = cx - lr
    res["have_h"] = cy - tb
    res["wrap_none"] = bp is not None and bp.get("wrap") == "none"
    res["grow"] = body.find("a:bodyPr/a:spAutoFit", NS) is not None
    res["shrink"] = body.find("a:bodyPr/a:normAutofit", NS) is not None
    need_h, need_w = 0.0, 0.0
    for p in body.findall("a:p", NS):
        sizes = [int(r.get("sz")) / 100 for r in p.iter(f"{{{NS['a']}}}rPr") if r.get("sz")]
        if not sizes:
            dr = p.find("a:pPr/a:defRPr", NS)
            sizes = [int(dr.get("sz")) / 100] if dr is not None and dr.get("sz") else [18.0]
        size = max(sizes)
        txt = "".join(t.text or "" for t in p.iter(f"{{{NS['a']}}}t"))
        wide = sum(1 for ch in txt if ord(ch) > 0x2E80)
        units = wide + (len(txt) - wide) * 0.55
        need_w = max(need_w, units * size * EMU_PER_PT + lr)
        if res["wrap_none"]:
            lines = 1
        else:
            per_line = max(1, width) / (size * EMU_PER_PT)
            lines = max(1, math.ceil(units / per_line)) if txt else 1
        need_h += lines * size * 1.2 * EMU_PER_PT
    res["need_h"], res["need_w"] = need_h, need_w
    return res


def pptx_lint(ctx: ToolContext, path: str, max_slides: int = 0, min_font_pt: float = 10,
              require_notes: bool = False) -> str:
    p = ctx.resolve(path)
    issues = []
    with zipfile.ZipFile(p) as z:
        W, H = _slide_size(z)
        slides = _slides(z)
        if max_slides and len(slides) > max_slides:
            issues.append(f"全篇：{len(slides)} 页，超过上限 {max_slides} 页")
        tol = int(0.02 * EMU_PER_IN)
        for i, sp in enumerate(slides, 1):
            root = ET.fromstring(z.read(sp))
            tree = root.find("p:cSld/p:spTree", NS)
            shapes = []
            for el in list(tree):
                tag = el.tag.split("}")[-1]
                if tag not in ("sp", "pic", "graphicFrame", "grpSp", "cxnSp"):
                    continue
                if tag == "grpSp":
                    gx = el.find("p:grpSpPr/a:xfrm", NS)
                    if gx is not None and gx.find("a:off", NS) is not None:
                        o, e = gx.find("a:off", NS), gx.find("a:ext", NS)
                        box = (int(o.get("x")), int(o.get("y")), int(e.get("cx")), int(e.get("cy")))
                    else:
                        continue
                else:
                    box = _xfrm(el)
                if not box:
                    continue
                has_text = any((t.text or "").strip() for t in el.iter(f"{{{NS['a']}}}t"))
                is_table = el.find(".//a:tbl", NS) is not None
                x, y, cx, cy = box
                if tag == "sp" and has_text:
                    tn = _text_need(el, box)
                    grown = False
                    if tn["wrap_none"] and tn["need_w"] > cx * 1.1:
                        cx, grown = int(tn["need_w"]), True        # 不换行：文字向右伸出
                    if tn["need_h"] > tn["have_h"] * 1.15 and not tn["shrink"]:
                        if tn["grow"] or tn["wrap_none"]:
                            cy, grown = int(tn["need_h"] + (cy - tn["have_h"])), True   # 框会被文字撑大
                        else:
                            issues.append(f"第 {i} 页：「{_name(el)}」文字可能溢出（估算需要 {tn['need_h'] / EMU_PER_IN:.2f}in 高，"
                                          f"框只有 {tn['have_h'] / EMU_PER_IN:.2f}in）")
                    if grown:
                        box = (x, y, cx, cy)
                shapes.append({"el": el, "tag": tag, "box": box, "name": _name(el), "text": has_text, "table": is_table})
                if x < -tol or y < -tol or x + cx > W + tol or y + cy > H + tol:
                    issues.append(f"第 {i} 页：「{_name(el)}」超出页面边界"
                                  f"（右边超出 {max(0, x + cx - W) / EMU_PER_IN:.2f}in，下边超出 {max(0, y + cy - H) / EMU_PER_IN:.2f}in）"
                                  + ("——按文字估算的实际大小" if tag == "sp" and has_text and (cx, cy) != _xfrm(el)[2:] else ""))
                if is_table:
                    for r_i, tr in enumerate(el.iter(f"{{{NS['a']}}}tr"), 1):
                        if not any((t.text or "").strip() for t in tr.iter(f"{{{NS['a']}}}t")):
                            issues.append(f"第 {i} 页：表格「{_name(el)}」第 {r_i} 行是空行")
            small = sorted({int(r.get("sz")) / 100 for r in root.iter(f"{{{NS['a']}}}rPr")
                            if r.get("sz") and int(r.get("sz")) / 100 < min_font_pt})
            if small:
                issues.append(f"第 {i} 页：有 {small} pt 的小字（低于 {min_font_pt}pt，投影上看不清）")
            content = [s for s in shapes if (s["text"] or s["table"] or s["tag"] == "pic")
                       and s["box"][2] * s["box"][3] < 0.8 * W * H]
            for a_i in range(len(content)):
                for b_i in range(a_i + 1, len(content)):
                    A, B = content[a_i], content[b_i]
                    ov = _overlap(A["box"], B["box"])
                    smaller = min(A["box"][2] * A["box"][3], B["box"][2] * B["box"][3]) or 1
                    if ov / smaller > 0.10 and (A["table"] or B["table"] or (A["text"] and B["text"])):
                        issues.append(f"第 {i} 页：「{A['name']}」和「{B['name']}」重叠 {100 * ov / smaller:.0f}%"
                                      + ("（表格被压住）" if A["table"] or B["table"] else ""))
            if require_notes:
                rels = _rels(z, sp)
                notes = [v[1] for v in rels.values() if v[0] == "notesSlide"]
                has = notes and notes[0] in z.namelist() and any(
                    t.strip() and not t.strip().isdigit() for t in _paras(ET.fromstring(z.read(notes[0]))))
                if not has:
                    issues.append(f"第 {i} 页：没有演讲者备注")
    head = f"{p.name}：{len(slides)} 页，{W / EMU_PER_IN:.2f}×{H / EMU_PER_IN:.2f}in"
    if not issues:
        return head + "\n✓ 没有发现越界、重叠、溢出、小字、空表格行。\n（这是基于坐标的检查；配色、对齐等视觉问题仍需看渲染图。）"
    return head + f"\n发现 {len(issues)} 个问题：\n" + "\n".join(f"- {s}" for s in issues)


# ---------------------------------------------------------------- latex_build
def parse_latex_log(log: str) -> dict:
    errors = []
    lines = log.splitlines()
    for i, l in enumerate(lines):
        if l.startswith("! ") or re.match(r"^[^:\s]+\.tex:\d+: ", l):
            ctxl = " ".join(x.strip() for x in lines[i + 1:i + 3] if x.strip())
            errors.append((l + " " + ctxl).strip()[:300])
    m = re.search(r"Output written on .*?\((\d+) pages?", log.replace("\n", ""))
    overfull = [float(x) for x in re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide\)", log)]
    missing = re.findall(r"File `([^']+)' not found", log)
    undefined = re.findall(r"Reference `([^']+)' on page \d+ undefined", log)
    rerun = "Rerun to get" in log or "Label(s) may have changed" in log
    return {"pages": int(m.group(1)) if m else None, "errors": errors[:10], "overfull": overfull,
            "missing_files": sorted(set(missing)), "undefined_refs": sorted(set(undefined)), "rerun": rerun}


def latex_build(ctx: ToolContext, path: str, engine: str = "pdflatex", runs: int = 2, max_pages: int = 0) -> str:
    p = ctx.resolve(path)
    if not p.exists():
        return f"文件不存在：{p}"
    exe = shutil.which(engine)
    if not exe:
        return (f"本机没有 {engine}。Windows 可安装 MiKTeX 或 TeX Live；装好后重开终端。"
                "（中文简历用 ctex 宏包时，pdflatex 和 xelatex 都可以；需要系统字体时用 xelatex。）")
    ok_perm, why = ctx.perms.check_exec(f"{engine} {p.name}")
    if not ok_perm:
        raise PermissionError(why)
    info = {}
    for n in range(max(1, int(runs))):
        r = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", p.name],
                           cwd=p.parent, capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
        log_f = p.with_suffix(".log")
        log = log_f.read_text(encoding="utf-8", errors="replace") if log_f.exists() else r.stdout.decode("utf-8", "replace")
        info = parse_latex_log(log)
        if r.returncode != 0 and not info["errors"]:
            info["errors"] = [f"{engine} 退出码 {r.returncode}（日志里没有 ! 开头的错误，请看 {log_f.name}）"]
        if info["errors"]:
            break
    pdf = p.with_suffix(".pdf")
    out = [f"{engine} {p.name}：{'成功' if not info['errors'] and pdf.exists() else '失败'}"]
    if info.get("pages") is not None:
        flag = f"  ⚠ 超过 {max_pages} 页上限" if max_pages and info["pages"] > max_pages else ""
        out.append(f"页数：{info['pages']}{flag}")
    if info["errors"]:
        out.append("错误：\n" + "\n".join(f"  {e}" for e in info["errors"]))
    if info["missing_files"]:
        out.append(f"找不到的文件：{info['missing_files']}（图片/头像路径要相对于 .tex 所在目录）")
    if info["overfull"]:
        out.append(f"Overfull hbox {len(info['overfull'])} 处，最大 {max(info['overfull']):.1f}pt（>10pt 的通常肉眼可见，会顶出右边距）")
    if info["undefined_refs"]:
        out.append(f"未定义的引用：{info['undefined_refs'][:10]}")
    if info["rerun"]:
        out.append("提示需要再编译一次（交叉引用变化）")
    if pdf.exists():
        out.append(f"PDF：{pdf}")
    return "\n".join(out)


TOOLS = [
    Tool("doc_inspect",
         "读取 .pptx/.docx/.xlsx/.pdf 的内容：PPT 按页列文字和演讲者备注、表格与图片数；Word 按段落（标题加 #）和表格；"
         "Excel 列出工作表、前若干行和公式；PDF 抽文字和页数。同时给出文件大小和 md5，能发现空文件、两个文件其实相同等问题。",
         {"type": "object", "properties": {"path": {"type": "string"}, "max_chars": {"type": "integer"}},
          "required": ["path"]}, doc_inspect, "read"),
    Tool("pptx_lint",
         "检查 PPT 排版（基于坐标，不需要看图）：元素超出页面、文字框/表格相互重叠（表格被卡片压住）、文字可能溢出、"
         "小于 min_font_pt 的小字、表格空行、页数超过 max_slides、require_notes=true 时检查每页有没有演讲者备注。"
         "做完或改完 PPT 后必须跑一次。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "max_slides": {"type": "integer"}, "min_font_pt": {"type": "number"},
             "require_notes": {"type": "boolean"}}, "required": ["path"]}, pptx_lint, "read"),
    Tool("latex_build",
         "编译 .tex（默认 pdflatex，编两遍），报告是否成功、页数（max_pages 超限会标出）、错误行、找不到的图片、"
         "Overfull hbox（溢出右边距）、未定义引用。改简历后用它确认能一次编过且不超页。",
         {"type": "object", "properties": {
             "path": {"type": "string"}, "engine": {"type": "string", "enum": ["pdflatex", "xelatex", "lualatex"]},
             "runs": {"type": "integer"}, "max_pages": {"type": "integer"}}, "required": ["path"]},
         latex_build, "exec"),
]
