`textstats.py` 里的 `count_words` 现在统计的是字符数，这是错的。论文和 rebuttal 需要按**英文单词**计数：

- 用连字符连接的完整单词算 1 个词（如 `cross-tenant`、`state-of-the-art` 各算 1 个）
- 数字算词（`2026` 算 1 个），标点不算词
- 撇号缩写算 1 个词（`don't`）
- 单独的连字符或破折号（` - `、` — `）不算词

请修好它，并确认 `python textstats.py` 能正常运行。
