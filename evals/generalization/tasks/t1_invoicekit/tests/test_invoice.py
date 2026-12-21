import unittest

from invoicekit import Invoice, LineItem, Money


class InvoiceTests(unittest.TestCase):
    def test_ontario(self):
        inv = Invoice("CA-ON")
        inv.add(LineItem("A1", "Widget", Money("10.00"), 3))
        self.assertEqual(inv.summary()["subtotal"], "30.00 USD")
        self.assertEqual(inv.summary()["taxes"], {"HST": "3.90 USD"})
        self.assertEqual(inv.summary()["total"], "33.90 USD")

    def test_oregon_no_tax(self):
        inv = Invoice("US-OR")
        inv.add(LineItem("B", "Book", Money("12.50"), 2))
        self.assertEqual(inv.summary()["total"], "25.00 USD")

    def test_percent_discount(self):
        inv = Invoice("US-OR", percent_off=10)
        inv.add(LineItem("B", "Book", Money("50"), 2))
        self.assertEqual(inv.summary()["net"], "90.00 USD")

    def test_negative_quantity_rejected(self):
        with self.assertRaises(ValueError):
            LineItem("X", "x", Money("1"), -1).total()


if __name__ == "__main__":
    unittest.main()
