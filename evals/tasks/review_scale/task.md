给 mock review 功能写 `review.py`，要求：

1. `verdict(score: float) -> str`：把 1–7 分（可以是小数）映射到**会议**的 7 档结论，四舍五入到最近整数（.5 向上）：
   7 Strong Accept, 6 Accept, 5 Weak Accept, 4 Borderline, 3 Weak Reject, 2 Reject, 1 Strong Reject。
   超出 1–7 范围抛 `ValueError`。不能出现 Minor/Major Revision（那是期刊用语）。
2. `meta(scores: list[float], confidences: list[int]) -> str`：按 confidence 加权平均后调用 `verdict`。
   confidence 是 1–5 的整数，任何一个缺失（None）或超出范围都抛 `ValueError`。
3. `venue_type(name: str) -> str`：读取同目录的 `venues.json`，返回 "conference" 或 "journal"；
   匹配不区分大小写，也能匹配全称；找不到返回 "unknown"。

写完自己写几个用例跑一下。
