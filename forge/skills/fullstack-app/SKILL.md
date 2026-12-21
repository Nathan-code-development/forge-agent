---
name: fullstack-app
description: 从零搭建或扩展 Web 应用时使用，默认技术栈 Vite+Vue 前端、Spring Boot 后端、MySQL、Redis（验证码/缓存），以及接入大模型 API。
---
# 全栈应用

## 默认技术栈（用户另有要求时以用户为准）
- 前端：Vite + Vue 3 + Vue Router + Pinia；移动端适配优先（viewport、rem/vw、底部导航）。
- 后端：Spring Boot 3（Java 17）、Spring Security 或自写拦截器、MyBatis-Plus/JPA。
- 数据库：MySQL 8；Redis 存邮箱验证码（带 TTL）、限流计数。
- 部署：jar + nohup + nginx（见技能 server-deploy），不假设服务器有 Docker。

## 做法
1. 先列功能清单和数据表，再写代码；每个功能对应接口、页面、表。
2. 配置全部走环境变量：端口、数据库、Redis、邮箱 SMTP、AI 的 base_url / model / key。
3. 接大模型：用 OpenAI 兼容接口（`/v1/chat/completions`），base_url、model、key 可配置，便于换国产模型；
   超时设长（生成类 120–300s），前端显示进度/预计等待时间，并防止用户在生成中途离开或重复点击。
4. 耗时的附加工作（如给每个地点配图）放后台异步做，不阻塞主流程；失败就留空，允许用户手动替换。
5. 首页不要强制登录：先展示"大厅"，用户点需要登录的功能时再弹窗询问是否去登录。

## 交付前检查
- `mvn -q -DskipTests package` 能过；`npm run build` 能过。
- 新用户注册 → 验证码 → 登录 → 核心功能 → 收藏增删改查，全流程走一遍（能自动化就写脚本跑）。
- 给出部署包：jar、dist、env 示例、nginx 配置片段、启动脚本、部署说明。
