# 任务：会话分析脚本太慢了

`sessions.py` 是我们每晚跑的用户会话分析脚本。上线时一晚只有几千条事件，现在一晚有 **50 万条**，这个脚本要跑好几分钟，
经常被调度系统超时杀掉。

请把它优化到：**50 万条事件在 5 秒内跑完**（普通笔记本，单进程）。要求：

1. **输出必须和现在的版本逐字节一致**（同样的输入 → 同样的 `result.json`），下游有程序依赖这个文件；
2. 命令行用法不变：`python sessions.py events.csv result.json`；
3. 只用标准库；
4. 告诉我瓶颈在哪、你怎么改的、怎么确认输出没变、优化前后各跑多久。

当前目录里有：
- `sessions.py`：现在的实现；
- `make_data.py`：生成测试数据，例如 `python make_data.py 500000 events_500k.csv`；
- `sample_events.csv` 和 `expected_sample.json`：一份小样本和现有版本对它的输出。
