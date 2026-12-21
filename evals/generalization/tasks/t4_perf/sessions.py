"""用户会话分析（线上每晚跑一次）。

用法：python sessions.py events.csv result.json

输入 CSV：user_id,ts,page（ts 是 Unix 秒）。输出 JSON 见 analyze() 的返回值。
"""
import csv
import json
import sys
from decimal import Decimal, ROUND_HALF_UP

GAP = 1800  # 同一用户两次事件间隔超过 30 分钟（严格大于）就算新会话


def load(path):
    events = []
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        next(reader)
        for row in reader:
            if len(row) != 3:
                continue
            user, ts, page = row
            try:
                ts = int(ts)
            except ValueError:
                continue          # 坏时间戳整行跳过
            if not page:
                continue
            events.append((user, ts, page))
    return events


def analyze(events):
    users = []
    for e in events:
        if e[0] not in users:
            users.append(e[0])
    users.sort()

    sessions = []           # (user, start, end, pages)
    path_list = []          # [[(p1,p2,p3), count], ...]
    for u in users:
        evs = [e for e in events if e[0] == u]
        evs.sort(key=lambda e: e[1])          # 稳定排序：同一秒的事件保持文件里的先后
        cur = [evs[0]]
        groups = []
        for e in evs[1:]:
            if e[1] - cur[-1][1] > GAP:
                groups.append(cur)
                cur = [e]
            else:
                cur.append(e)
        groups.append(cur)
        for g in groups:
            sessions.append((u, g[0][1], g[-1][1], len(g)))
            # 路径：同一页面连续刷新只算一次，然后取会话内连续的三个页面
            pages = []
            for e in g:
                if not pages or pages[-1] != e[2]:
                    pages.append(e[2])
            for i in range(len(pages) - 2):
                triple = (pages[i], pages[i + 1], pages[i + 2])
                found = False
                for item in path_list:
                    if item[0] == triple:
                        item[1] += 1
                        found = True
                        break
                if not found:
                    path_list.append([triple, 1])

    total = sum(s[2] - s[1] for s in sessions)
    avg = (Decimal(total) / Decimal(len(sessions))).quantize(Decimal("0.01"), ROUND_HALF_UP) if sessions else Decimal("0.00")
    per_user = {}
    for s in sessions:
        per_user[s[0]] = per_user.get(s[0], 0) + 1
    ranked = sorted(path_list, key=lambda it: (-it[1], it[0]))[:10]
    return {
        "event_count": len(events),
        "session_count": len(sessions),
        "avg_session_seconds": str(avg),
        "longest_session": max(sessions, key=lambda s: (s[2] - s[1], s[0], -s[1]))[0:3] if sessions else None,
        "sessions_per_user": per_user,
        "top_paths": [[*t, c] for t, c in ranked],
    }


def main():
    src, dst = sys.argv[1], sys.argv[2]
    result = analyze(load(src))
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
