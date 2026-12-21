"""脚本化的假模型：用于测试与离线演示，不联网。"""
from __future__ import annotations

from .base import Provider, Reply


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, script=None, **opts):
        super().__init__("fake", **opts)
        self.script = list(script or [])
        self.calls: list[list[dict]] = []

    def chat(self, messages, tools=None) -> Reply:
        self.calls.append([dict(m) for m in messages])
        if not self.script:
            return Reply(text="（脚本已用完）")
        step = self.script.pop(0)
        return step(messages) if callable(step) else step
