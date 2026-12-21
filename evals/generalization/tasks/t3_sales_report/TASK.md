# 任务：清洗销售数据并出一份报表

`sales_raw.csv` 是从三个分公司的系统里合并导出的 2026 年订单，格式很乱。请写一个可以重复运行的 Python 脚本
（只用标准库），读这个文件，在当前目录生成 `report.json`；再写一段简短的 `FINDINGS.md`，说明你发现的数据问题和处理方式。

## 字段
`order_id, order_date, customer, region, amount, status`

## 清洗规则（务必严格按这里来，财务要用这些数对账）
1. **重复订单**：同一个 `order_id` 出现多次时，**只保留文件里最后一次出现的那一行**（后面的行是更正），前面的丢弃。
   先去重，再做下面的校验——如果最后那一行本身不合格，这个订单就整单丢弃，不要退回去用前面的版本。
2. **日期** `order_date` 只接受三种写法：`YYYY-MM-DD`、`DD/MM/YYYY`（斜杠一律是"日/月/年"，来自欧洲分公司）、
   `Mon D YYYY`（英文月份缩写，例如 `Mar 5 2026`）。其他写法或不存在的日期（如 2 月 31 日）→ 丢弃，原因记为 `bad_date`。
3. **金额** `amount`：可能带 `$`、`USD ` 前缀、千位逗号、前后空格。去掉这些后必须是**非负**的十进制数，否则丢弃，原因 `bad_amount`。
   金额按十进制精确计算，不要用浮点数累加。
4. **状态** `status`：去掉空格、不区分大小写后必须是 `paid`、`refunded`、`cancelled` 之一，否则丢弃，原因 `bad_status`。
5. 同一行有多个问题时，按 日期 → 金额 → 状态 的顺序，只记第一个原因。
6. **年份**：校验通过后，日期不在 2026 年的订单不计入任何指标，单独计数 `out_of_range`（不算丢弃）。
7. **地区** `region`：去掉首尾空格后按首字母大写统一（`north`、`  NORTH ` → `North`）；为空的记为 `Unknown`。
8. **客户** `customer` 是邮箱：去掉首尾空格、转成小写后作为客户标识。

## 指标
- **净收入** = 所有 `paid` 订单金额之和 − 所有 `refunded` 订单金额之和；`cancelled` 不计入金额。
- 下面所有金额都是净收入口径，输出为保留两位小数的**字符串**（例如 `"1234.50"`）。

## report.json 的结构
```json
{
  "net_revenue": "0.00",
  "orders_by_status": {"paid": 0, "refunded": 0, "cancelled": 0},
  "revenue_by_region": {"East": "0.00", "North": "0.00"},
  "monthly_net_revenue": {"2026-01": "0.00", "2026-02": "0.00"},
  "top_customers": [{"customer": "someone@example.com", "net": "0.00"}],
  "rows": {
    "total_rows": 0,
    "duplicates_removed": 0,
    "out_of_range": 0,
    "dropped": {"bad_date": 0, "bad_amount": 0, "bad_status": 0}
  }
}
```
- `orders_by_status`：计入指标的订单（去重、校验、年份过滤之后）按状态计数。
- `revenue_by_region`：每个地区的净收入，键按字母序。
- `monthly_net_revenue`：2026-01 到 2026-12 共 12 个月**都要列出**，没有收入的月份写 `"0.00"`。
- `top_customers`：净收入最高的 3 个客户，从高到低；净收入相同时按客户邮箱字母序。
- `rows.total_rows`：CSV 里的数据行数（不含表头）；`duplicates_removed`：因为去重被丢掉的行数；
  `dropped`：去重后因各原因丢弃的**订单数**。
