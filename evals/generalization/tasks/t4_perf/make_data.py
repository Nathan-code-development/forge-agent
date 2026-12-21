"""生成测试数据：python make_data.py <事件数> <输出文件> [seed]"""
import random
import sys


def main():
    n, out = int(sys.argv[1]), sys.argv[2]
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rnd = random.Random(seed)
    pages = ["/", "/search", "/item", "/cart", "/checkout", "/login", "/help", "/account", "/deals", "/blog"]
    n_users = max(10, n // 40)
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write("user_id,ts,page\n")
        t0 = 1767225600
        for _ in range(n):
            u = f"u{rnd.randrange(n_users):05d}"
            ts = t0 + rnd.randrange(0, 86400 * 3)
            p = rnd.choice(pages) if rnd.random() > 0.15 else "/item"
            if rnd.random() < 0.001:
                f.write(f"{u},oops,{p}\n")
            elif rnd.random() < 0.001:
                f.write(f"{u},{ts},\n")
            else:
                f.write(f"{u},{ts},{p}\n")


if __name__ == "__main__":
    main()
