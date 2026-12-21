"""按地区计税。

税率表：每个地区是一组 (税名, 税率)。规则（见 README「税」一节）：
同一地区的多个税**都按税前净额计算**，互不叠加。
"""
from decimal import Decimal

from .money import Money

RATES = {
    "CA-ON": [("HST", Decimal("0.13"))],
    "CA-QC": [("GST", Decimal("0.05")), ("QST", Decimal("0.09975"))],
    "CA-AB": [("GST", Decimal("0.05"))],
    "US-NY": [("State", Decimal("0.04")), ("City", Decimal("0.045"))],
    "US-OR": [],
}


def taxes_for(region: str, net: Money) -> list[tuple[str, Money]]:
    if region not in RATES:
        raise KeyError(f"未知地区：{region}")
    out = []
    base = net
    for name, rate in RATES[region]:
        tax = (base * rate).rounded()
        out.append((name, tax))
        base = base + tax
    return out


def total_tax(region: str, net: Money) -> Money:
    total = Money.zero(net.currency)
    for _, t in taxes_for(region, net):
        total = total + t
    return total
