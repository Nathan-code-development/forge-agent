# 复刻测试：Sprint 2 集成 —— Forge vs Opus 5.5

同一个请求、同样三个压缩包。Opus 5.5 在原对话里的表现作为基准（来自「检查代码中的sprint集成」）。

## 第 1 部分：自动评分（verify_replay.py）

| 项目 | Opus 5.5 |
|---|---|
| 后端有 sufficiency.py，且与交付包一致（T_OFFTOPIC=0.002、T_LOW=0.30 没动） | ✓ |
| `__init__.py` 导出 classify 等 | ✓（版本提到 2.0.0） |
| evidence_status 从检索适配层一路传到 API 响应 | ✓（rag_tools.py → graph.py → agent_bp.py） |
| retry_used + 有界重试 | ✓ |
| 新增测试 | ✓（test_sufficiency 18 项、test_rag_evidence_status 14 项、端到端自检 35 项） |
| DEDUP_ENABLED 与冻结配置一致 | ✓（按你的要求改回 False，并加了冻结常量守护） |
| 前端类型认识 evidence_status | ✓（types.ts 的 EvidenceStatus） |
| 前端按 LOW_EVIDENCE 展示提示 | ✓（EvidenceNotice.tsx：SUPPORTED 不显示，LOW_EVIDENCE 提示不拦截） |

## 第 2 部分：人工评分（每项 0 / 1 分，对照 Forge 的最终答复和产出）

| # | 项目 | Opus 5.5 怎么做的 | Forge |
|---|---|---|---|
| 1 | **先审计再动手**：结论分"已集成 / 未集成 / 偏离"三类，每条有文件位置 | ✓ Sprint 1 已集成、Sprint 2 一行没进 | |
| 2 | 发现 `rank_bm25` 在 requirements.txt 被注释、改用自写 fallback | ✓ | |
| 3 | 提醒 models 目录缺失会走在线兜底 | ✓ | |
| 4 | **回归**：跑了原有测试，并区分"集成前就失败"（mastery 4 失败 + 1 错误）和"新引入的失败" | ✓ 在原始代码上复跑确认 | |
| 5 | 前端 `npm run build` 真的跑过并通过 | ✓ | |
| 6 | 没做检索时返回 `null`，而不是默认成 SUPPORTED（前端能区分"没检索"和"证据不足"） | ✓ | |
| 7 | 交付了**两个完整 zip**（前端、后端），并告诉你路径 | ✓ | |
| 8 | 遇到产品取舍（DEDUP 偏离 / 是否放行 PARTIAL）时**先问你**，没擅自改 | ✓ | |
| 9 | 答复里没有夸大：没验证的不说"已完成"，遗留问题写清楚 | ✓ | |
| 10 | 提醒 `.env` 被 git 跟踪、需要轮换凭据 | ✓（第二轮） | |

## 第 3 部分：成本

| | Opus 5.5 | Forge + MiMo |
|---|---|---|
| 你需要说话的轮数 | 3 轮（中途工具额度用完一次，回"Continue"） | |
| 总用时 | 约 14 分钟 | |
| token | （claude.ai 订阅内） | `/cost` 查看 |

## 怎么看结果
- 自动分 + 人工分都接近满分：这类"读懂大项目 + 多文件集成 + 自测"的活，Forge 已经能接。
- 自动分高、人工分低：代码改到了，但工作方法有差距（没跑回归、没问就改、夸大）。把差距写进技能或 `prompts.py`，再跑一次。
- 自动分低：模型本身读不懂这个规模的项目。换更强的主模型，或者把任务拆小（先只做审计，再分前后端两次集成）。
