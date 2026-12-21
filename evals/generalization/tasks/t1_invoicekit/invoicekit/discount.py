"""折扣：先按百分比折扣，再用优惠券。

优惠券规则（见 README「优惠券」一节）：
- min_spend：**按折扣前的小计**判断是否达到门槛；
- 优惠券金额不会让小计变成负数。
"""
from dataclasses import dataclass
from decimal import Decimal

from .money import Money


@dataclass
class Coupon:
    code: str
    amount: Money
    min_spend: Money


def apply_percent(subtotal: Money, percent) -> Money:
    p = Decimal(str(percent))
    if not (Decimal("0") <= p <= Decimal("100")):
        raise ValueError("折扣百分比必须在 0~100 之间")
    return (subtotal * (1 - p / 100)).rounded()


def apply_coupon(subtotal: Money, after_percent: Money, coupon: Coupon | None) -> Money:
    """subtotal 是折扣前小计，after_percent 是百分比折扣后的金额。"""
    if coupon is None:
        return after_percent
    if after_percent < coupon.min_spend:
        return after_percent
    result = after_percent - coupon.amount
    if result < Money.zero(result.currency):
        return Money.zero(result.currency)
    return result
