"""金额：统一用 Decimal，保留两位小数。"""
from decimal import Decimal, ROUND_HALF_EVEN

CENT = Decimal("0.01")


class Money:
    __slots__ = ("amount", "currency")

    def __init__(self, amount, currency="USD"):
        if isinstance(amount, float):
            amount = repr(amount)
        self.amount = Decimal(str(amount))
        self.currency = currency

    def rounded(self) -> "Money":
        return Money(self.amount.quantize(CENT, rounding=ROUND_HALF_EVEN), self.currency)

    def _check(self, other):
        if not isinstance(other, Money):
            raise TypeError("只能和 Money 运算")
        if other.currency != self.currency:
            raise ValueError(f"币种不同：{self.currency} vs {other.currency}")

    def __add__(self, other):
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other):
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def __mul__(self, k):
        return Money(self.amount * Decimal(str(k)), self.currency)

    __rmul__ = __mul__

    def __eq__(self, other):
        return isinstance(other, Money) and self.currency == other.currency and self.amount == other.amount

    def __lt__(self, other):
        self._check(other)
        return self.amount < other.amount

    def __le__(self, other):
        self._check(other)
        return self.amount <= other.amount

    def __hash__(self):
        return hash((self.amount, self.currency))

    def __str__(self):
        return f"{self.rounded().amount:.2f} {self.currency}"

    def __repr__(self):
        return f"Money('{self.amount}', '{self.currency}')"

    @classmethod
    def zero(cls, currency="USD"):
        return cls("0", currency)
