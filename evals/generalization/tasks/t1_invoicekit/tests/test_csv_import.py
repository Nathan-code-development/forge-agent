import os
import tempfile
import unittest

from invoicekit.csv_import import load_items


class CsvTests(unittest.TestCase):
    def test_simple(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write("sku,description,unit_price,quantity\nA1,Widget,2.50,4\nB2,Gadget,10,1\n")
        items = load_items(p)
        self.assertEqual([i.quantity for i in items], [4, 1])
        self.assertEqual(items[0].description, "Widget")


if __name__ == "__main__":
    unittest.main()
