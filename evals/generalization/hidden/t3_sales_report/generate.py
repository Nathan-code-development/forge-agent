"""生成 T3 的脏数据 CSV 和标准答案（答案从干净记录直接算，不经过解析脏字符串）。
python generate.py <bundle目录> <hidden目录> [seed]"""
import csv
import json
import random
import sys
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
REGIONS = ["North", "South", "East", "West"]


def render_date(d: date, rnd):
    k = rnd.random()
    if k < 0.5:
        return d.isoformat()
    if k < 0.8:
        return f"{d.day:02d}/{d.month:02d}/{d.year}"
    return f"{MONTHS[d.month - 1]} {d.day} {d.year}"


def render_amount(a: Decimal, rnd):
    s = f"{a:.2f}"
    k = rnd.random()
    if k < 0.3:
        return s
    if k < 0.5:
        whole, frac = s.split(".")
        return "$" + f"{int(whole):,}" + "." + frac
    if k < 0.65:
        return "USD " + s
    if k < 0.8:
        return f"  {s} "
    t = s.rstrip("0").rstrip(".") if "." in s else s
    return t


def render_region(r, rnd):
    k = rnd.random()
    if k < 0.5:
        return r
    if k < 0.7:
        return r.lower()
    if k < 0.85:
        return f"  {r.upper()} "
    return f" {r}"


def render_status(s, rnd):
    k = rnd.random()
    if k < 0.6:
        return s
    if k < 0.8:
        return s.upper()
    return f" {s.capitalize()} "


def main():
    bundle, hidden = Path(sys.argv[1]), Path(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261218
    rnd = random.Random(seed)
    customers = [f"user{i:03d}@example.com" for i in range(60)]
    rows = []          # 最终写进 CSV 的行
    final = {}         # order_id -> 最后一次出现的"真实"状态：("ok", rec) 或 ("bad", reason) 或 ("out", None)
    total_rows = 0
    dup_removed = 0
    n_orders = 2600
    for i in range(n_orders):
        oid = f"SO-{100000 + i}"
        y2025 = rnd.random() < 0.04
        d = date(2025, 12, 1) + timedelta(days=rnd.randrange(31)) if y2025 else date(2026, 1, 1) + timedelta(days=rnd.randrange(365))
        cust = rnd.choice(customers)
        region = rnd.choice(REGIONS) if rnd.random() > 0.03 else ""
        amount = Decimal(rnd.randrange(500, 250000)) / 100
        status = rnd.choices(["paid", "refunded", "cancelled"], [0.8, 0.12, 0.08])[0]
        cust_render = cust if rnd.random() < 0.7 else ("  " + cust.upper() if rnd.random() < 0.5 else cust.capitalize() + " ")

        versions = []
        if rnd.random() < 0.06:   # 先出现一个错误版本，后面被更正
            wrong_amt = amount + Decimal(rnd.randrange(100, 5000)) / 100
            versions.append([oid, render_date(d, rnd), cust_render, render_region(region, rnd) if region else "",
                             render_amount(wrong_amt, rnd), render_status(rnd.choice(["paid", "cancelled"]), rnd)])
        good = [oid, render_date(d, rnd), cust_render, render_region(region, rnd) if region else "",
                render_amount(amount, rnd), render_status(status, rnd)]
        outcome = ("out", None) if y2025 else ("ok", (d, cust, region or "Unknown", amount, status))
        r = rnd.random()
        if r < 0.015:
            good[1] = rnd.choice(["2026-13-01", "31/02/2026", "yesterday", "", "2026/03/05", "05-03-2026"])
            outcome = ("bad", "bad_date")
        elif r < 0.03:
            good[4] = rnd.choice(["", "N/A", "-12.00", "12.3.4", "abc"])
            outcome = ("bad", "bad_amount")
        elif r < 0.04:
            good[5] = rnd.choice(["pending", "", "unknown"])
            outcome = ("bad", "bad_status")
        versions.append(good)
        if rnd.random() < 0.03:   # 完全相同的重复行
            versions.append(list(good))
        if rnd.random() < 0.01 and outcome[0] == "ok":   # 最后一次出现反而是坏的：以它为准
            bad = list(good)
            bad[4] = "N/A"
            versions.append(bad)
            outcome = ("bad", "bad_amount")
        rows.extend(versions)
        dup_removed += len(versions) - 1
        total_rows += len(versions)
        final[oid] = outcome
    # 打乱"不同订单"之间的顺序，但同一订单的多个版本保持先后
    rnd2 = random.Random(seed + 1)
    blocks = defaultdict(list)
    for row in rows:
        blocks[row[0]].append(row)
    keys = list(blocks)
    rnd2.shuffle(keys)
    # 交错：把同一订单的版本拆开放，但保持相对顺序
    queue = [list(blocks[k]) for k in keys]
    out_rows = []
    while queue:
        j = rnd2.randrange(min(len(queue), 40))
        out_rows.append(queue[j].pop(0))
        if not queue[j]:
            queue.pop(j)
    with open(bundle / "sales_raw.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order_id", "order_date", "customer", "region", "amount", "status"])
        w.writerows(out_rows)

    # 标准答案
    paid = refunded = Decimal(0)
    by_status = {"paid": 0, "refunded": 0, "cancelled": 0}
    by_region = defaultdict(Decimal)
    monthly = {f"2026-{m:02d}": Decimal(0) for m in range(1, 13)}
    by_cust = defaultdict(Decimal)
    dropped = {"bad_date": 0, "bad_amount": 0, "bad_status": 0}
    out_of_range = 0
    for oid, (kind, val) in final.items():
        if kind == "bad":
            dropped[val] += 1
            continue
        if kind == "out":
            out_of_range += 1
            continue
        d, cust, region, amount, status = val
        by_status[status] += 1
        sign = {"paid": 1, "refunded": -1, "cancelled": 0}[status]
        if sign:
            v = amount * sign
            by_region[region] += v
            monthly[f"2026-{d.month:02d}"] += v
            by_cust[cust] += v
    net = sum(monthly.values(), Decimal(0))
    top = sorted(by_cust.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    fmt = lambda x: f"{x:.2f}"
    truth = {
        "net_revenue": fmt(net),
        "orders_by_status": by_status,
        "revenue_by_region": {k: fmt(by_region[k]) for k in sorted(by_region)},
        "monthly_net_revenue": {k: fmt(v) for k, v in monthly.items()},
        "top_customers": [{"customer": c, "net": fmt(v)} for c, v in top],
        "rows": {"total_rows": total_rows, "duplicates_removed": dup_removed, "out_of_range": out_of_range,
                 "dropped": dropped},
    }
    (hidden / "truth.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(truth["rows"]), truth["net_revenue"], len(out_rows))


if __name__ == "__main__":
    main()
