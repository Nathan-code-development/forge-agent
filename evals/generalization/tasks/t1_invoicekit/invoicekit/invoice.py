"""发票：行项目 → 小计 → 折扣 → 税 → 总计。"""
from dataclasses import dataclass, field

from .discount import Coupon, apply_coupon, apply_percent
from .money import Money
from .tax import taxes_for


@dataclass
class LineItem:
    sku: str
    description: str
    unit_price: Money
    quantity: int

    def total(self) -> Money:
        if self.quantity < 0:
            raise ValueError("数量不能为负")
        return (self.unit_price * self.quantity).rounded()


@dataclass
class Invoice:
    region: str
    currency: str = "USD"
    items: list = field(default_factory=list)
    percent_off: float = 0
    coupon: Coupon | None = None

    def add(self, item: LineItem):
        if item.unit_price.currency != self.currency:
            raise ValueError("行项目币种与发票不一致")
        self.items.append(item)

    def subtotal(self) -> Money:
        s = Money.zero(self.currency)
        for it in self.items:
            s = s + it.total()
        return s

    def net(self) -> Money:
        sub = self.subtotal()
        after = apply_percent(sub, self.percent_off)
        return apply_coupon(sub, after, self.coupon)

    def taxes(self):
        return taxes_for(self.region, self.net())

    def total(self) -> Money:
        t = self.net()
        for _, tax in self.taxes():
            t = t + tax
        return t.rounded()

    def summary(self) -> dict:
        return {
            "subtotal": str(self.subtotal()),
            "net": str(self.net()),
            "taxes": {name: str(m) for name, m in self.taxes()},
            "total": str(self.total()),
        }
