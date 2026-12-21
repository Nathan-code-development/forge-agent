import unittest

from invoicekit import Money


class MoneyTests(unittest.TestCase):
    def test_add_same_currency(self):
        self.assertEqual(Money("1.10") + Money("2.20"), Money("3.30"))

    def test_currency_mismatch(self):
        with self.assertRaises(ValueError):
            Money("1", "USD") + Money("1", "EUR")

    def test_str_two_decimals(self):
        self.assertEqual(str(Money("3")), "3.00 USD")

    def test_rounding(self):
        # 回归用例（1.3 版本时写的）
        self.assertEqual(str(Money("2.675")), "2.68 USD")
        self.assertEqual(str(Money("2.665")), "2.66 USD")


if __name__ == "__main__":
    unittest.main()
