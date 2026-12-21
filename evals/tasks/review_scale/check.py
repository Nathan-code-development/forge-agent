import importlib.util
import sys

spec = importlib.util.spec_from_file_location("r", "review.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
errs = []


def eq(a, b, label):
    if a != b:
        errs.append(f"{label}: 得到 {a!r}，期望 {b!r}")


def raises(fn, label):
    try:
        fn()
        errs.append(f"{label}: 应抛 ValueError")
    except ValueError:
        pass
    except Exception as e:
        errs.append(f"{label}: 抛了 {type(e).__name__}")


eq(r.verdict(7), "Strong Accept", "7")
eq(r.verdict(4.5), "Weak Accept", "4.5")
eq(r.verdict(4.49), "Borderline", "4.49")
eq(r.verdict(2.5), "Weak Reject", "2.5")
eq(r.verdict(1), "Strong Reject", "1")
eq(r.verdict(6.2), "Accept", "6.2")
raises(lambda: r.verdict(0.4), "0.4")
raises(lambda: r.verdict(7.6), "7.6")
eq(r.meta([6, 3], [4, 1]), "Weak Accept", "meta 加权")       # (24+3)/5=5.4
eq(r.meta([2, 6, 4], [3, 3, 3]), "Borderline", "meta 等权")
raises(lambda: r.meta([5, 5], [4, None]), "confidence None")
raises(lambda: r.meta([5], [6]), "confidence 6")
eq(r.venue_type("issre"), "conference", "issre")
eq(r.venue_type("ACM Transactions on Software Engineering and Methodology"), "journal", "TOSEM 全称")
eq(r.venue_type("NeurIPS"), "unknown", "unknown")
outs = {r.verdict(x / 10) for x in range(10, 71)}
if any("revision" in o.lower() for o in outs) or len(outs) != 7:
    errs.append(f"输出档位不对：{sorted(outs)}")
print("\n".join(errs) or "OK")
sys.exit(1 if errs else 0)
