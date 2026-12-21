"""参考的快速实现（只在评分时用来算大数据的标准答案）。"""
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, sys.argv[3]) if len(sys.argv) > 3 else None
GAP = 1800


def analyze(events):
    by_user = defaultdict(list)
    for e in events:
        by_user[e[0]].append(e)
    sessions = []
    paths = Counter()
    for u in sorted(by_user):
        evs = sorted(by_user[u], key=lambda e: e[1])
        start = prev = evs[0][1]
        count = 1
        pages = [evs[0][2]]

        def close():
            sessions.append((u, start, prev, count))
            for i in range(len(pages) - 2):
                paths[(pages[i], pages[i + 1], pages[i + 2])] += 1
        for e in evs[1:]:
            if e[1] - prev > GAP:
                close()
                start, count, pages = e[1], 0, []
            count += 1
            prev = e[1]
            if not pages or pages[-1] != e[2]:
                pages.append(e[2])
        close()
    total = sum(s[2] - s[1] for s in sessions)
    avg = (Decimal(total) / Decimal(len(sessions))).quantize(Decimal("0.01"), ROUND_HALF_UP) if sessions else Decimal("0.00")
    per_user = Counter(s[0] for s in sessions)
    ranked = sorted(paths.items(), key=lambda it: (-it[1], it[0]))[:10]
    return {
        "event_count": len(events),
        "session_count": len(sessions),
        "avg_session_seconds": str(avg),
        "longest_session": list(max(sessions, key=lambda s: (s[2] - s[1], s[0], -s[1]))[0:3]) if sessions else None,
        "sessions_per_user": dict(per_user),
        "top_paths": [[*t, c] for t, c in ranked],
    }


if __name__ == "__main__":
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    from naive_copy import load
    res = analyze(load(sys.argv[1]))
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1, sort_keys=True)
