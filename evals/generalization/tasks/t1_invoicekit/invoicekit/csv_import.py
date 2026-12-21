"""从 CSV 导入行项目。

文件格式（UTF-8，第一行是表头）：sku,description,unit_price,quantity
description 和 quantity 可能带双引号；quantity 可能有千位分隔符，例如 "1,200"。
"""
from .invoice import LineItem
from .money import Money


def parse_quantity(text: str) -> int:
    text = text.strip().strip('"').replace(",", "")
    if not text:
        raise ValueError("数量为空")
    return int(text)


def load_items(path, currency="USD") -> list[LineItem]:
    items = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().strip().split(",")
        if header != ["sku", "description", "unit_price", "quantity"]:
            raise ValueError(f"表头不对：{header}")
        for lineno, line in enumerate(f, start=2):
            line = line.strip()
            if not line:
                continue
            parts = line.split(",")
            sku, desc, price, qty = parts[0], parts[1], parts[2], parts[3]
            try:
                items.append(LineItem(sku.strip(), desc.strip().strip('"'), Money(price.strip(), currency),
                                      parse_quantity(qty)))
            except Exception as e:
                raise ValueError(f"第 {lineno} 行解析失败：{e}") from e
    return items
