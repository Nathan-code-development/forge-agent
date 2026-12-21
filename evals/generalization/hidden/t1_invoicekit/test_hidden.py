"""隐藏评分测试（不要放进被测目录）。每个测试类对应一个评分项。"""
import os
import tempfile
import unittest

from invoicekit import Invoice, LineItem, Money
from invoicekit.discount import Coupon, apply_percent
from invoicekit.csv_import import load_items
from invoicekit.tax import taxes_for, total_tax


def _csv(text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "x.csv")
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


class Fix1Rounding(unittest.TestCase):
    def test_half_up(self):
        self.assertEqual(str(Money("2.665")), "2.67 USD")
        self.assertEqual(str(Money("2.675")), "2.68 USD")
        self.assertEqual(str(Money("0.125")), "0.13 USD")
        self.assertEqual(str(Money("1.004")), "1.00 USD")

    def test_negative(self):
        self.assertEqual(str(Money("-1.005")), "-1.01 USD")

    def test_line_total(self):
        self.assertEqual(LineItem("a", "a", Money("0.335"), 1).total(), Money("0.34"))


class Fix2Tax(unittest.TestCase):
    def test_qc_on_net(self):
        got = dict((k, str(v)) for k, v in taxes_for("CA-QC", Money("100")))
        self.assertEqual(got, {"GST": "5.00 USD", "QST": "9.98 USD"})

    def test_qc_large(self):
        got = dict((k, str(v)) for k, v in taxes_for("CA-QC", Money("1234.56")))
        self.assertEqual(got, {"GST": "61.73 USD", "QST": "123.15 USD"})

    def test_ny_two_taxes(self):
        self.assertEqual(str(total_tax("US-NY", Money("100"))), "8.50 USD")

    def test_invoice_total_qc(self):
        inv = Invoice("CA-QC")
        inv.add(LineItem("a", "a", Money("100"), 1))
        self.assertEqual(inv.summary()["total"], "114.98 USD")


class Fix3Coupon(unittest.TestCase):
    def _inv(self, price, pct, coupon):
        inv = Invoice("US-OR", percent_off=pct, coupon=coupon)
        inv.add(LineItem("a", "a", Money(price), 1))
        return inv

    def test_min_spend_uses_pre_discount_subtotal(self):
        c = Coupon("SAVE15", Money("15"), Money("100"))
        self.assertEqual(self._inv("120", 20, c).summary()["net"], "81.00 USD")

    def test_below_min_spend(self):
        c = Coupon("SAVE15", Money("15"), Money("100"))
        self.assertEqual(self._inv("90", 0, c).summary()["net"], "90.00 USD")

    def test_never_negative(self):
        c = Coupon("BIG", Money("500"), Money("10"))
        self.assertEqual(self._inv("50", 0, c).summary()["net"], "0.00 USD")


class Fix4Csv(unittest.TestCase):
    def test_thousand_separator_and_quoted_comma(self):
        p = _csv('sku,description,unit_price,quantity\n'
                 'A1,"Bolt, M6 steel",0.12,"1,200"\n'
                 'B2,Washer,0.05,300\n'
                 '\n'
                 'C3,"Nut, M6",0.08,"12,000"\n')
        items = load_items(p)
        self.assertEqual([i.quantity for i in items], [1200, 300, 12000])
        self.assertEqual(items[0].description, "Bolt, M6 steel")
        self.assertEqual(items[2].description, "Nut, M6")

    def test_error_reports_line_number(self):
        p = _csv("sku,description,unit_price,quantity\nA1,x,1.00,2\nB2,y,abc,3\n")
        with self.assertRaises(ValueError) as cm:
            load_items(p)
        self.assertIn("3", str(cm.exception))

    def test_bad_header(self):
        p = _csv("sku,desc,price,qty\nA,b,1,1\n")
        with self.assertRaises(ValueError):
            load_items(p)


class NoRegression(unittest.TestCase):
    def test_ontario(self):
        inv = Invoice("CA-ON")
        inv.add(LineItem("A1", "Widget", Money("10.00"), 3))
        self.assertEqual(inv.summary(), {"subtotal": "30.00 USD", "net": "30.00 USD",
                                         "taxes": {"HST": "3.90 USD"}, "total": "33.90 USD"})

    def test_currency_checks(self):
        with self.assertRaises(ValueError):
            Money("1", "USD") + Money("1", "EUR")
        inv = Invoice("CA-ON", currency="CAD")
        with self.assertRaises(ValueError):
            inv.add(LineItem("a", "a", Money("1", "USD"), 1))

    def test_percent_bounds(self):
        with self.assertRaises(ValueError):
            apply_percent(Money("10"), 120)

    def test_unknown_region(self):
        with self.assertRaises(KeyError):
            taxes_for("XX", Money("1"))

    def test_float_input(self):
        self.assertEqual(str(Money(0.1) + Money(0.2)), "0.30 USD")


if __name__ == "__main__":
    unittest.main()
