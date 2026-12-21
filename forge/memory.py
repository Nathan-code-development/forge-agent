"""长期记忆：JSONL 存储 + BM25 检索（中文按字二元组切分），零依赖。

你在第一份对话里做的事——"先记住这些聊天记录，之后顺着继续"——
就是这个模块要自动完成的：每次开新会话，相关记忆自动带进来。"""
from __future__ import annotations

import json
import math
import re
import time
import uuid
from collections import Counter
from pathlib import Path

from .safety import redact

CJK = re.compile(r"[㐀-鿿豈-﫿]")


def tokenize(text: str) -> list[str]:
    text = text.lower()
    toks = re.findall(r"[a-z0-9][a-z0-9_.\-/:]*[a-z0-9]|[a-z0-9]", text)
    # 英文复合词再拆一层：rag-trust-lab → rag, trust, lab
    extra = [p for t in toks if re.search(r"[-_./:]", t) for p in re.split(r"[-_./:]+", t) if p]
    cjk = "".join(ch if CJK.match(ch) else " " for ch in text).split()
    grams = []
    for seg in cjk:
        grams.extend(seg)
        grams.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return toks + extra + grams


class Memory:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.items: list[dict] = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        self.items.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        self._index()

    def _index(self):
        self.docs = [Counter(tokenize(it["text"] + " " + " ".join(it.get("tags", [])))) for it in self.items]
        self.df = Counter()
        for d in self.docs:
            self.df.update(d.keys())
        self.avgdl = (sum(sum(d.values()) for d in self.docs) / len(self.docs)) if self.docs else 1

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in self.items), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, text: str, tags=None, source: str = "", kind: str = "fact") -> str:
        text = redact(text.strip())
        if not text:
            return ""
        # 去重：几乎相同的记忆只保留新的
        for it in self.items:
            if it["text"] == text:
                it["updated"] = time.time()
                self._save()
                return it["id"]
        it = {"id": uuid.uuid4().hex[:8], "text": text, "tags": list(tags or []),
              "source": source, "kind": kind, "created": time.time()}
        self.items.append(it)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
        self._index()
        return it["id"]

    def remove(self, mid: str) -> bool:
        n = len(self.items)
        self.items = [i for i in self.items if i["id"] != mid]
        if len(self.items) != n:
            self._save()
            self._index()
            return True
        return False

    def search(self, query: str, k: int = 8, kinds=None, k1=1.5, b=0.75) -> list[dict]:
        q = tokenize(query)
        if not q or not self.items:
            return []
        N = len(self.docs)
        scores = []
        for i, d in enumerate(self.docs):
            if kinds and self.items[i].get("kind", "fact") not in kinds:
                continue
            dl = sum(d.values()) or 1
            s = 0.0
            for t in set(q):
                tf = d.get(t)
                if not tf:
                    continue
                idf = math.log(1 + (N - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / self.avgdl))
            if s > 0:
                scores.append((s, i))
        scores.sort(reverse=True)
        return [self.items[i] for _, i in scores[:k]]

    def profile(self) -> list[dict]:
        return [i for i in self.items if "profile" in i.get("tags", [])]
