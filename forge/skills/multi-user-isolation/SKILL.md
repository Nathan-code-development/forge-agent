---
name: multi-user-isolation
description: 上线前的多用户隔离测试、越权（IDOR）检查、修复跨用户数据泄露、核对修复是否已部署时使用。只针对用户自己负责、有权测试的系统。
---
# 多用户隔离测试

工具：`enable_tools(["testing","remote"])`，核心是 isolation_check。只在测试环境/有授权的站点做；破坏性用例（DELETE）默认跳过。

## 准备
- 建 A、B 两个账号，上传**内容完全不同**的材料，并在每份材料里放一个只属于该账号的**标记词**（如 A 的 PDF 里有 "AURORA-7731"，B 的有 "BASALT-4402"）。两个账号的材料一个字都不要重叠，否则内容泄漏检查会误判。
- 两个账号都把功能走一遍：Summary、Flashcard、Quiz（作答一次 + 开始一次不提交）、AI 助手对话、预览、历史、Progress——没有数据的功能测不出泄漏。

## 检查矩阵（isolation_check 配置里写成 inventory + probes）
1. **列表交叉**：A 的每个列表接口里不能出现 B 的标记词，反之亦然。
2. **改 id 越权**：A 拿 B 的 material/summary/quiz/attempt/flashcard/session id 去 GET、POST、（测试环境才）DELETE。期望 403/404，且**统一成 404 更好**（不暴露资源是否存在）。
3. **信任客户端传来的身份**：请求体里带 `user_id`、`session_id` 的接口（典型是 AI 助手 `/api/agent/chat`），把 user_id 改成对方的——服务端必须用 token 里的身份，忽略请求体里的。
4. **混合 id**：一个请求里同时带自己和对方的 id（如 `material_ids: [我的, 对方的]`）。
5. **会话归属**：用对方的会话 id 读历史、继续对话。
6. **派生数据**：检索缓存（BM25/向量库命名空间）、题库、摘要缓存、后台任务结果——这些最容易漏 user_id。
7. **id 复用**：删除材料后新上传的材料复用了旧 id，能否检索到上一个使用者的数据。
8. **前端存储**：localStorage/全局状态按用户隔离；换账号登录后看不到上一个人的聊天记录。

## 真实发现过的阻断级问题（可作为检查清单）
打包发布时带上了别人的 BM25 缓存；material_id 复用导致检索到前一个用户的数据；题库跨账号共享；前端聊天记录放在全局缓存里；AI 助手盲目信任浏览器传来的 user_id。

## 修复原则
所有查询、缓存键、向量库过滤、后台任务都按 `user_id`（必要时加 `material_id`）限定；鉴权身份只从 token 取；归属校验先于业务处理；越权统一返回 404。修完跑 isolation_check 全量 + 单元测试 + `regression_check`。

## 核对"PM 说部署好了"
- `git log --oneline -1` 对上修复提交号；服务器 `systemctl show <svc> -p ActiveEnterTimestamp` 晚于部署时间。
- 有数据库变更时查迁移是否执行：`journalctl -u <svc> --since ... | grep -iE "Unknown column|migrat"`，出现 Unknown column 说明没迁移。
- 用 isolation_check 在真实环境再跑一遍（测试替身下通过 ≠ 真实模型下通过）。

## 截止时间前的取舍
离截止很近时：**不再推新代码**，就测已部署的版本；不造成"A 看到 B 的数据"的问题列为遗留风险，写明风险、为什么没修、计划何时修。`.env` 进过 git 历史 = 密钥已泄露，必须轮换（JWT_SECRET、数据库密码、邮箱授权码、模型 API key），不是删文件就行。

## 汇报
PASS/FAIL 总数 → 发现的漏洞（现象、影响、根因、修复）→ 复测结果 → 遗留风险表（风险/影响/为什么没修/计划）→ 需要负责人做的事。
