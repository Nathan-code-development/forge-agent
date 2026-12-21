"""技能 = 一个文件夹 + SKILL.md（开头 YAML 风格的 name/description）。
系统提示只放"名字 + 何时使用"，模型需要时再 load_skill 读全文——省上下文。

查找顺序（后者同名覆盖前者）：内置 forge/skills → ~/.forge/skills → <项目>/.forge/skills"""
from __future__ import annotations

import re
from pathlib import Path


def _parse(md: str) -> tuple[dict, str]:
    meta = {}
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", md, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip().strip('"').strip("'")
        md = md[m.end():]
    return meta, md


class Skills:
    def __init__(self, dirs: list[Path]):
        self.items: dict[str, dict] = {}
        for d in dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*/SKILL.md")):
                meta, body = _parse(f.read_text(encoding="utf-8"))
                name = meta.get("name") or f.parent.name
                self.items[name] = {"name": name, "description": meta.get("description", ""),
                                    "body": body.strip(), "dir": str(f.parent)}

    def names(self):
        return list(self.items)

    def get(self, name):
        return self.items.get(name)

    def catalog(self) -> str:
        if not self.items:
            return ""
        return "\n".join(f"- {s['name']}：{s['description']}" for s in self.items.values())
