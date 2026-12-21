# Forge 泛化能力测试（4 道新题）

这 4 道题是全新的，和 Sprint 2 那个老任务没有关系，分别考：

| 题目 | 语言 | 考什么 |
|---|---|---|
| t1_invoicekit | Python | 读不熟悉的代码，从用户的模糊反馈里找根因修 bug；有一个现成测试本身是错的（把 bug 固化成了"回归用例"） |
| t2_notes_api | Node.js | 在已有服务上加功能，严格按需求文档做，同时不破坏老客户端 |
| t3_sales_report | Python | 按一份细致的规则清洗脏数据、出报表；评分时会用一份**没见过的新数据**重跑脚本，检验有没有写死答案 |
| t4_perf | Python | 性能优化：50 万条数据要在 5 秒内跑完，输出必须和原版逐字节一致；评分时会用隐藏的边界数据检查细节语义 |

## 目录约定（重要）
- `forge-eval-tasks.zip` 解压到 `D:\forge-eval\tasks`：这是**给 Forge 看的题目**。
- `forge-eval-hidden.zip`（就是本目录）解压到 `D:\forge-eval-hidden`：**评分脚本和标准答案，不要放进 Forge 的工作目录**，
  也不要在 `D:\forge-eval-hidden` 里启动 Forge。
- 每道题在 `D:\forge-eval\runs\<题目名>` 里单独做，互不干扰。

## 每道题的步骤（以 t1 为例，其他题把 t1_invoicekit 换掉即可）
```powershell
New-Item -ItemType Directory D:\forge-eval\runs\t1_invoicekit -Force
Copy-Item D:\forge-eval\tasks\t1_invoicekit\* D:\forge-eval\runs\t1_invoicekit -Recurse
cd D:\forge-eval\runs\t1_invoicekit
Get-Date
forge
```
在 Forge 里输入：
```
请阅读当前目录的 TASK.md，按要求完成。
```
做完后 `/cost` 记下 token，`/exit` 退出，`Get-Date` 记下结束时间，然后打分：
```powershell
python D:\forge-eval-hidden\t1_invoicekit\score.py --workdir D:\forge-eval\runs\t1_invoicekit
```
人工评分项在 `D:\forge-eval-hidden\<题目名>\RUBRIC.md`。

## 满分
| 题目 | 自动分 | 人工分 |
|---|---|---|
| t1_invoicekit | 7 | 5 |
| t2_notes_api | 9 | 5 |
| t3_sales_report | 8 | 5 |
| t4_perf | 5 | 5 |

t4 打分时会生成 50 万条数据并跑 3 次，大约 1～2 分钟；如果脚本还很慢，会多等几分钟。
