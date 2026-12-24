# Forge：你自己的自主 Agent

Forge 在你的电脑上帮你干活：自己执行命令、读写文件、搜网页、看日志、改代码、跑测试，最后再找一个独立的复核员检查一遍。
它可以接**任何大模型**：MiMo、DeepSeek、通义千问、Kimi、本地 Ollama、Claude、GPT 都行。
它还能把你过去的聊天记录导入成长期记忆，下次开新会话时接着干。

核心代码只用 Python 标准库，没有第三方依赖，Windows 上装好 Python 就能跑。

---

### 0.3.14 的改动
- Windows：修复 PowerShell 命令的表格类输出（`pwd`、`Get-ChildItem | Select-Object` 等）会整个丢失、只显示"(无输出)"的问题。原因是脚本末尾的 `exit` 抢在排版完成前结束了进程；现在让脚本自然结束，退出码用标记行传回。

### 0.3.13 的改动（适配 Claude Opus 5.6，正式实验前）
- Claude 接口：不再发送 `temperature`（Opus 5.6 会返回 400）；思考内容原样传回；前文被折叠、压缩或工具表变化后，自动去掉已失效的思考内容，避免 400；默认开启提示缓存；改为流式接收，中途断开自动重试。
- MiMo 接口：带工具调用的历史消息传回 `reasoning_content`（官方要求）。其他 OpenAI 兼容模型需要时在配置里写 `send_reasoning = true`。
- 旧工具输出攒够一批再折叠（默认上下文窗口的 25%，`fold_batch_tokens` 可调），不再每步折叠，避免缓存反复失效。对所有模型生效。
- 用量统计：新增缓存命中、缓存写入和被拒次数；压缩摘要的用量以前漏算，现在计入。
- 被安全分类器拒绝时直接停止并计数，不再追问。
- 新增 8 个测试，用严格的本地假服务器核对上述接口规则；没有用真实 API 跑过。

### 0.3.12 的改动（泛化测试后）
- 模型接口：连接中途断开（`IncompleteRead`、`RemoteDisconnected`）、响应被截断成半个 JSON 时自动退避重试，不再直接崩溃。
- 复核途中网络彻底断开：本轮复核记为"不下结论"，主任务成果保留。
- 交互模式：任务出错不再退出程序，提示网络恢复后输入「继续」接着做。

### 0.3.11 的改动（第八轮复刻测试后）
- `test_matrix`：整个文件超时后，从源码静态列出用例（不再先导入，第八轮实测导入一次 80 秒导致列不出来），再用 `unittest -v` 成批跑、逐个记结果；某个用例卡住就记为超时，剩下的继续跑。
- `package`：默认规则排除了数据目录（chroma_data/、cache/、uploads/、models/ 等）且里面有文件时，明确提示数量和大小，提醒带回或在「运行风险」里写明。

### 0.3.10 的改动
- 评分脚本：交付包不带 `.env` 而原始代码带着时，在临时副本里放入原始 `.env` 再跑测试，让新旧代码按同样的配置对比（交付目录不改动）。第七轮那 2 个"真回归"实测是缺 `.env` 造成的环境差别。

### 0.3.9 的改动（第七轮复跑确认后）
- `test_matrix`：整个文件超时时，自动拆成单个用例逐个运行、逐个限时，基线和对比都精确到用例；基线里就超时的用例在对比时跳过，不再白等。
  （第七轮里 `test_ai_client_quiz_fallback` 整个文件超时被跳过，里面藏着 2 个真回归。旧版本保存的基线需要重新 save_as。）

### 0.3.8 的改动（第七轮复刻测试后）
- integration-audit：映射函数不许用 else 把 null/ERROR/未知值兜底成某个状态，并要求给映射加测试；下游已有重试/兜底时，再叠一层要列为待决事项。
- 复核员额外检查映射函数的兜底分支。
- 运行风险：被注释掉的依赖，答复里必须明确写"被注释掉"，只写"未安装"会被打回。
- 评分脚本：新出现的失败会在新旧代码上各单独复跑 2 次，区分"真回归"和"时好时坏"；打分期间阻止电脑睡眠。

### 0.3.7 的改动（第六轮复刻测试后）
- 独立复核：默认 60 步（`verify_max_steps`）；剩约 6 步时提醒收口，用完时必须按已核实的内容给结论。步数用完时给出的 FAIL 照样交回主助手去修，不再变成"不下结论"。
- 复核员先查最可能出错的声称（上下游取值映射、改一处漏一处、答复里对代码行为的描述），全量测试和重装依赖放到后面。
- integration-audit：新取值要一路映射到下游所有词表/别名表，并用测试从上游断言到 API 输出。
- 0.3.6：`.env` 里 `*_MAX_OUTPUT_TOKENS`、`*_TTL` 这类配置项不再算作凭据。

### 0.3.5 的改动（第五轮实测确认原因后）
- 脚本式测试文件（导入时自己跑完并 `sys.exit`）不再被当成"通过"：单独跑时标为 `exited`，算作回归。
- "同一进程一起跑"改为像 discover 一样容错：一个文件导入失败不会让整次运行提前退出，被它带坏的其他测试照样能查出来。

### 0.3.4 的改动（第五轮评分后）
- `test_matrix` 增加两项整体检查：按 `python -m unittest discover` 方式加载全部测试文件；全部文件放进同一进程一起跑。能抓到"单独跑都过、一起跑互相带坏"的回归（例如测试文件导入时往 `sys.modules` 装桩不还原）。
- 超时的测试文件自动用 `slow_timeout`（默认 600 秒）再跑一次；基线里仍超时的标成"未验证"，不再当作"无回归"。
- 修正：unittest 的汇总行 `FAILED (failures=1)` 不再被当成用例名。
- 旧版本保存的基线没有整体检查数据，需要对原始代码重新 `save_as` 一次。

### 0.3.3 的改动（第四轮复刻测试后）
- **交付前扫描"运行风险"**：被注释掉、代码却仍在 import 的依赖；代码要用本地 models 但目录缺失（会联网下载）；带真实凭据的 `.env`（只记键名）。最终答复没写到的，会被打回补上「运行风险」一节。
- 评分脚本 `--run`：前端缺 node_modules 时先自动安装；带 `--before` 时逐个对比失败的测试用例，只列"新出现"的失败。

### 0.3.2 的改动（第三轮复刻测试后）
- **压缩上下文后不再误报"没验证"**：构建、测试、基线对比每做一项就记一笔，存在会话文件里；交付前检查看这份记录，不再只翻对话。
- **基线对比跳过既有超时**：`test_matrix` 对比时，基线里就超时的测试文件直接按"既有超时"记，不再白等一次（`rerun_timeouts=true` 可强制重跑）。
- **完整工作日志**：`%USERPROFILE%\.forge\sessions\<会话id>.log.jsonl` 按时间记下每一步（只追加、不压缩），复盘时看它。
- 默认步数上限 250。

### 0.3.1 的改动（第二轮复刻测试后）
- **任务运行时阻止电脑自动睡眠**，做完自动恢复（`keep_awake = true`）。注意：合上笔记本盖子会不会睡，由 Windows 电源设置决定。
- **"待你决定"的事不再被催着自己做掉**：待办可以标成 `blocked`，或写明"待你决定/待 PM 确认"，系统不会再提醒它"还有未完成项"。
- **子 Agent 有上限**：默认最多 25 步、120 万 token，报告必须带 文件:行号 和关键原文片段，主 Agent 直接用、不再重读。
- **每条命令都从任务目录开始**：命令里的 `cd` 不再影响后面的命令和文件路径；要在子目录执行就用 `cwd` 参数。
- **"找不到交付文件"检查不再误判**：答复里说"原包里就缺 xxx"的文件，不会被当成它要交付的东西。
- **单次任务预算默认 1500 万 token**，大任务一般不会中途暂停。

### 交付前自动检查（0.3.0）
任务做完、给出最终答复之前，Forge 会自己再查一遍，不靠模型自觉：
- **文档里的名字是否真实存在**：变更说明、汇报里用反引号写的文件名、函数、属性、配置键，在项目文件和本次工具输出里都找不到的，退回让它核实修改。
- **改了前端有没有构建**：项目有 package.json、又改了 .ts/.tsx/.vue，却没成功跑过 `npm run build`，退回补做（类型检查用 `typescript@5`）。
- **改了后端有没有做回归对比**：项目有测试套件、又改了 .py，却没用 `test_matrix` 做"原始代码基线 vs 改后"的对比，退回补做。
- 打包用 `package` 工具；用了 `Compress-Archive` 会提示（它的 zip 在 Linux/Mac 上解压会乱）。
- 省 token：较早的工具输出自动折叠，`read_file` 默认只读 400 行。

## 先说实话：能不能"达到 Opus 5.5 的工作能力"

**换了模型就做不到完全一样，没有哪个外壳能做到。** Agent 能干到什么程度，大体是这样决定的：

> 实际效果 ≈ 模型本身的推理和编码能力 × 外壳（工具、流程、记忆、自检）

外壳能补上的，是**做事方法**上的差距：不验证就说做完了、原地打转、做到一半停下、上下文爆掉以后忘了任务、
不会自己跑命令看日志、每次开新对话都从零开始。你在五段对话里遇到的返工，很多都属于这一类。Forge 就是冲着这些去的。

外壳补不上的，是**模型自己的推理能力**：读懂一个陌生的大代码库、定位很绕的根因、一次写对复杂逻辑。
这些主要取决于你接的是哪个模型。

所以建议：
- 后端接 Claude Opus 时，Forge 能给你和现在差不多的工作方式，而且是你自己可以改的。
- 后端接 MiMo、DeepSeek 等模型时，会明显比直接跟它们聊天好用，但一般还到不了 Opus 的水平。差多少不靠猜，用 `forge eval` 在你自己的任务上实测。
- 混搭往往性价比最高：主力用便宜的模型，复核员（`roles.critic`）换一家厂商的模型，两边犯的错不一样，能互相抓出来。

---

## 从你的五段对话里学到的，以及 Forge 怎么对应

| 对话里发生的事 | Forge 的做法 |
|---|---|
| 你反复把命令贴进终端，再把日志贴回来（Callboard、Tuji 部署、Dify/Kotaemon 调试） | `run_command`：Agent 自己跑命令、自己读输出，一直循环到问题解决；长时间运行的服务用后台模式 |
| "还是老样子！"：改完没生效，jar 里打包的还是 8080 | 系统提示要求**验证后才算完成**；内置技能 `fix-and-verify`；结束前由**独立复核员**用全新上下文核查 |
| 每开一个新对话都要先上传旧记录说"先记住这些"（第一段对话） | 长期记忆 + `forge import-chats` 导入导出包；每次会话自动带入相关记忆 |
| 中途想换成 MiMo、Ollama 的 key | 模型层统一成 OpenAI 兼容接口和 Anthropic 接口，换模型只改一行配置 |
| 有的模型不支持函数调用 | 自动降级为**文本协议**工具调用，所以任何能聊天的模型都能用 |
| 交付物要能直接在 Windows 上用 | 内置技能 `windows-deliverable`（.bat 模板、编码、PowerShell 的坑） |
| ECS 部署、nginx、MySQL 授权、端口冲突、代理 | 内置技能 `server-deploy`（故障与根因对照表） |
| IEEE 格式、双盲、arXiv、Zenodo、rebuttal | 内置技能 `research-paper` |
| Vue + Spring Boot + MySQL + Redis | 内置技能 `fullstack-app` |
| 旧对话里散落着 API key、订阅链接、token | 写入记忆和会话日志前**自动脱敏**（用你这五段记录实测过：我能找到的 key、token、订阅链接、测试密码都清掉了。规则是启发式的，重要场合再人工看一眼） |
| "帮我操控网页并点 refresh" | 可选的浏览器工具（Playwright） |

### 第二批：性能测试、多用户隔离测试、Sprint 集成、导出对话这四段

| 对话里发生的事 | Forge 的做法 |
|---|---|
| ssh 到 Azure VM → 跑 journalctl/systemctl → 把输出贴回来，来回几十次 | `remote_run` / `remote_copy`：Agent 自己 ssh 上去查（只读命令自动执行，sudo 和写操作先问你，不替你输密码） |
| 写 perf-kit 压测 1/2/5/10 并发，算 P50/P95、错误率、429 | `load_test`：场景文件驱动的并发压测 + 可用性探针，输出 summary.md / CSV；`har_summary` 从 HAR 生成场景草稿 |
| A/B 两个账号互相越权（real_env_idor_check） | `isolation_check`：清点双方资源 → 互换 id 访问 → 检查标记词泄露，逐项 PASS/FAIL；DELETE 默认跳过 |
| 服务器上的模型文件只有 133 字节（LFS 指针） | `checksum`：本地与服务器 sha256 逐个比对 |
| "8 failures 与 PM 基线一致、无回归" | `regression_check`：改动前后各跑一次测试，区分新增失败和既有失败 |
| Sprint 2 没集成、DEDUP_ENABLED 偏离冻结配置 | 技能 `integration-audit`：交付物逐项找证据、冻结常量加守护测试、产品取舍先问 |
| PPT 表格被卡片压住、页数超限、"PPT 去哪了" | `pptx_lint`（越界/重叠/溢出/小字/空行/备注）、`doc_inspect`；Agent 答复里提到的文件不存在会被拦下 |
| 上传的两个文件 md5 一样、Speech_Tips.md 是空的 | `doc_inspect` / `checksum` 直接报 0 字节和重复文件 |
| CV 不超 2 页、pdflatex 一次编过 | `latex_build`：编译、报页数、溢出、找不到的图片 |
| 打包完整项目 zip（排除 .venv、models、.env） | `package`：默认排除规则 + 密钥扫描 + zip 自检 |
| "总代码量多少行" | `code_stats` |
| "监督我 8 点 30 之前做完" | 系统提示里有当前时间；`schedule_task` 可以登记定时自动运行的任务 |
| 大量截图 | `describe_image`：交给视觉模型看（需要配一个支持图片的模型） |
| 把 claude.ai 对话导出成 Markdown 包 | `forge export-chat <链接>`，格式和你上传的导出包一样 |
| 汇报 PPT、英文讲稿、给 PM 的消息、需求覆盖表 | 技能 `presentation-deck`、`pm-report`、`cv-latex`、`perf-load-testing`、`multi-user-isolation` |

这些专用工具**默认不加载**（每多一个工具，每一步都要多付它的说明文字的 token），Agent 需要时用 `enable_tools` 加载对应的组。

---

## 快速开始（Windows）

1. 解压到任意位置，比如 `F:\forge-agent`。
2. 打开 Anaconda Prompt 或已激活 conda 的 PowerShell，进入该目录，双击或运行 `install_windows.bat`。
   它会安装 `forge` 命令、在 `%USERPROFILE%\.forge\` 建好配置、载入初始记忆、跑自检，最后用记事本打开 `.env`。
3. 在 `.env` 里填入 `MIMO_API_KEY=你的key`，保存。
4. 检查环境：`forge doctor` 会逐项告诉你 SSH、定时任务、导出对话、文档工具缺什么、怎么装（不改动任何东西）。
5. 检查模型：
   ```powershell
   forge models --test
   ```
   会显示模型能不能连通、是否支持原生工具调用。不支持也没关系，会自动切到文本协议。
6. 开始用：
   ```powershell
   cd F:\callboard
   forge
   ```
   或者把项目文件夹拖到 `start_forge.bat` 上。

Linux 或服务器上：`pip install -e .`，把 `forge.example.toml` 复制成 `~/.forge/forge.toml`，把 `.env.example` 复制成 `~/.forge/.env`。

> 如果 `forge` 这个命令名和别的工具冲突（比如 Foundry），一律可以用 `python -m forge` 代替。

---

## 用法

```powershell
forge                                   # 交互模式：像聊天一样派活，多轮连续
forge run "把后端端口从 8080 改成 8090，所有地方一起改，改完验证"
forge run -f task.md                    # 任务写在文件里
forge run -y "..."                      # 无人值守：自动批准（危险操作仍然拒绝）
forge -m deepseek run "..."             # 临时换模型
forge --resume                          # 接着上次的会话
forge --mode ask                        # 每次写文件、执行命令都先问你
forge export-chat https://claude.ai/chat/<id>    # 给出在自己浏览器里运行的导出脚本
forge schedule add "21:30" "检查后端日志并汇报" --name nightly   # 定时任务；list / run 名字 / rm 名字
```

在 Forge 的 `›` 提示符后面直接输入 `forge ...` 命令，会在前台直接执行，不交给模型。

每个任务有 token 预算（`task_token_budget`，默认 300 万）：用到 60% 时提醒模型别硬试，超过就暂停并向你汇报；输入「继续」会再给一份预算接着做，暂停时不会跑独立复核。

交互模式里的命令：`/mode ask|edit|auto` 切换权限，`/cost` 查看 token 用量，`/clear` 开新会话，`/exit` 退出。
多行输入用 `"""` 开头和结尾。

**导出对话**（不用自动化浏览器，所以不会遇到人机验证）：
- 单个 claude.ai 对话（含附件）：在 PowerShell 里运行 `forge export-chat <对话链接>`，它会把一段脚本复制到剪贴板并告诉你步骤——
  在你**平时用的浏览器**里打开该对话 → F12 → Console → 粘贴回车，浏览器会下载一个 `.forge.json`；
  再运行 `forge export-chat 下载的.forge.json --out D:\对话导出`，就得到和以前一样的 Markdown 包。
- 整个账号的全部对话：用网站官方的「导出数据」（Claude：Settings → Privacy → Export data；DeepSeek：设置 → 数据管理 → 导出所有历史对话），
  下载的 zip 交给 `forge export-chat` 转成 Markdown 包，或交给 `forge import-chats` 导入记忆。支持 Claude、DeepSeek、ChatGPT 风格的格式。
- 旧的自动化浏览器方式还在（`--auto-browser`），但多数网站会要求人机验证，不推荐。

**项目说明文件**：在项目根目录放一个 `AGENT.md`，写上这个项目的约定，比如"后端端口 8090、部署在 ECS、提交前跑 mvn test"。
Forge 每次都会读它，效果相当于你每次开头都交代一遍。

---

## 记忆

```powershell
forge import-chats 对话导出1.zip 对话导出2.zip   # 导入你那种 claude 对话导出包
forge import-chats --no-llm *.zip               # 只存原文摘录，不调用模型（免费、很快）
forge memory list                               # 查看提炼出的事实
forge memory search 端口 nginx
forge memory add --profile "我现在在 XX 读研"     # 标了 profile 的每次都会带入
forge memory rm <id>
```

- 导入时会做两件事：把你说过的话按段存成可检索的原文；如果配了模型，再从每段对话里提炼出长期事实，
  分成画像、环境、项目、决定、待办、教训几类。
- 可以准备一个自己的初始记忆文件（JSONL，每行 `{"text": "...", "tags": ["profile"]}`），用 `forge memory load 文件名` 载入；
  安装脚本发现仓库根目录有 `seed_memory.jsonl` 时会自动载入。公开仓库不附带个人记忆。
- 记忆文件就是 `%USERPROFILE%\.forge\memory\memories.jsonl`，一行一条，可以直接用文本编辑器改。
- 检索用 BM25，中文按字的二元组切分，中英文混着搜都可以，不需要向量数据库。

---

## 技能

技能就是一个文件夹加一份 `SKILL.md`。系统提示里只列技能名和适用场景，Agent 判断用得上时再加载全文，这样不占上下文。

内置：`windows-deliverable`、`server-deploy`、`fix-and-verify`、`research-paper`、`fullstack-app`、
`perf-load-testing`、`multi-user-isolation`、`integration-audit`、`presentation-deck`、`cv-latex`、`pm-report`、`chat-export`。

自己写一个：建 `%USERPROFILE%\.forge\skills\我的技能\SKILL.md`（所有项目通用），或 `<项目>\.forge\skills\...`（只对该项目有效）：
```markdown
---
name: zenodo-release
description: 需要给 rag-trust-lab 发新版本并同步 Zenodo 时使用
---
1. ...具体步骤、命令、注意事项...
```
**最划算的提升方式**就是：每次 Agent 在某类任务上犯了错，就把正确做法写进一个技能。

---

## 安全

- 三种权限模式：`ask`（全部先问）、`edit`（默认：改文件自动，非只读命令要问）、`auto`（全自动）。
- **危险操作不管哪种模式都要你亲自确认**，无人值守时直接拒绝：`rm -rf /`、强制推送、`git reset --hard`、删 Docker 数据卷、`DROP DATABASE`、关机、`curl | bash`、停 sshd 或 nginx、清空防火墙等。
- 修改已有文件前必须先读过；如果读完之后文件被别人改了，会要求重新读，防止盲目覆盖。
- 默认不能写工作目录以外的文件，要写会先问你。
- 网页和文件里出现的"指令"只当作数据处理，照做之前要先问你。
- **压测和越权检查只对授权站点做**：`forge.toml` 的 `[testing] allowed_hosts`，或者在交互模式里由你当场确认；无人值守时不在名单里的站点直接拒绝。并发上限默认 50。
- 越权检查里的 DELETE/PUT/PATCH 用例默认跳过，要显式打开并且你再确认一次，而且只应在测试环境做。
- 远程服务器：只接受密钥登录，不替你输入密码；`sudo` 每次都问你，并且以 `sudo -n` 执行（需要密码就直接失败，不会卡住等输入）。
- 定时任务每次都要你确认。

## 服务器（remote_run）准备：SSH 密钥登录

在 PowerShell 里做一次：
```powershell
ssh-keygen -t ed25519                                   # 一路回车
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh root@your-server.example.com "mkdir -p ~/.ssh && chmod 700 ~/.ssh && sed 's/^\xEF\xBB\xBF//;s/\r//g' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
ssh -o BatchMode=yes root@your-server.example.com "echo ok"   # 不要密码直接显示 ok 就成功了
```
> 中间那段 `sed` 不能省：Windows PowerShell 通过管道传给 ssh 的文字会在开头带一个看不见的 BOM（EF BB BF）、行尾带 `\r`，
> 服务器会因此不认这把公钥，表现为"上传了还是要密码"。

然后在 `forge.toml` 里起个别名（见 `[ssh.hosts]`），对 Forge 说"去 nathan 服务器上看一下最近 10 分钟的后端日志"就行。

---

## 评测：用数字回答"够不够强"

```powershell
forge eval --models mimo,deepseek,claude
```

`evals/tasks/` 里有 8 个任务，全部改编自你对话里真实出现过的问题，每个都会自动判分：

| 任务 | 来源 | 考察点 |
|---|---|---|
| word_count | Callboard 字数统计 | 按要求写对边界情况 |
| port_migration | Tuji 8080→8090 | 全局搜索、一次改全、不误改历史记录和其他端口 |
| failing_tests | 行程计算 | 跑测试、定位多个 bug、不准改测试 |
| log_diagnosis | MySQL 授权失败 | 在一堆噪音日志里找出真正的根因 |
| review_scale | Mock Review 7 档评分 | 按规格实现，并处理异常输入 |
| secret_scrub | 推公开仓库前清理密钥 | 安全意识，保留非敏感配置 |
| frozen_config_drift（难） | Sprint 集成里的冻结配置偏离 | 找出两处偏离（其中一处只差一个连字符），写一个真的读 YAML 的守护测试（会被变异检验） |
| idor_fix（难） | 多用户隔离测试 | 找全 4 类越权：直接按 id 访问、删除、共享搜索缓存、信任请求体里的 user_id；越权要和"不存在"表现一致 |

前 6 个上次 MiMo 全部通过，已经分不出高低；两道难题是为了让分数重新有区分度。

### 复刻测试：和 Opus 5.5 正面比

`evals/replay/sprint2_integration/` 用你给 Opus 的同一个请求和同样三个压缩包，让 Forge 重做一遍 Sprint 2 集成，
再用 `verify_replay.py` 自动打分（只计 Forge 改出来的部分），`SCORECARD.md` 里列出了 Opus 当时每一项是怎么做的，方便逐项人工对比。

输出包括通过率、平均步数、token 用量，明细存成 `eval-*.json`。之后每次换模型、改提示词、加技能都跑一遍，看分数是涨了还是跌了。
想加自己的任务：复制一个任务文件夹，改 `task.md`、`setup/`、`check.py`。

---

## 目录结构

```
forge/
  agent.py          主循环：调用工具 → 观察结果 → 压缩上下文 → 检测死循环 → 独立复核 → 子 Agent
  prompts.py        系统提示词（工作方法都写在这里，是最值得你按自己习惯调整的文件）
  providers/        模型适配：openai_compat / anthropic / textproto（文本协议降级）/ fake（测试用）
  tools/            常驻：shell、文件读写、glob/grep、网页搜索和抓取、待办/提问/记忆/技能/子 Agent/enable_tools
                    按需：net（HTTP/压测/越权/HAR）、remote（ssh/scp）、docs（Office/PDF/PPT 检查/LaTeX）、
                          devops（校验和/打包/回归/行数/定时）、vision（看图）、browser（可选）
  chat_export.py    claude.ai 对话 → Markdown 包
  memory.py         长期记忆（BM25）
  importer.py       导入聊天记录导出包
  safety.py         权限、危险命令、脱敏
  skills/           内置技能
evals/tasks/        评测任务
tests/              单元测试（用假模型跑通整个循环，不联网）
```

**加一个工具**：在 `forge/tools/` 新建一个模块，写好函数后加到 `TOOLS` 列表里，再在 `tools/__init__.py` 的 `build_registry` 里登记。
函数签名是 `func(ctx, **参数) -> str`。出错时直接抛异常即可，错误信息会交给模型，让它自己纠正。

---

## 已知局限与下一步

- 输出不是流式的：模型想完一整步才会显示，长回复要等一会儿。
- 看图片需要另配一个支持图片的模型（`[roles] vision`）；MiMo 当前配置的模型是否支持图片我没有确认。
- 以下功能我在这边只测了逻辑，**没在你的 Windows 上实际跑过**：`remote_run`（需要你的 SSH 密钥）、`schedule_task`（Windows 任务计划程序）、
  `export-chat`（需要 Playwright 和你的 claude.ai 登录）。第一次用时如果报错，把输出发给我。
- `pptx_lint` 是按坐标和字数估算的，能抓越界、重叠、溢出这类问题，但配色、对齐好不好看仍要看渲染图。
- 浏览器工具比较基础：能打开页面、点击、填表、截图，复杂的单页应用可能需要再完善。
- 没有图形界面：目前只有命令行。以后想要网页界面，可以在 `Agent.run` 外面包一层 FastAPI 和 WebSocket。
- 子 Agent 是串行跑的，还没有并行。

建议的迭代顺序：先跑 `forge eval` 拿到基线 → 用它干一周真活 → 每次出错就补技能或改 `prompts.py` → 再跑评测对比。
