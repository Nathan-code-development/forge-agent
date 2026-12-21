---
name: chat-export
description: 用户要把 claude.ai / DeepSeek / ChatGPT 等网站的对话导出成 Markdown（含附件），或要导入旧对话作为记忆、"继续之前那个对话"时使用。
---
# 导出与导入对话记录

## 原则（真实踩过的坑）
- **不要用自动化浏览器去登录这些网站**：会触发人机验证和验证码，Agent 绕不过去、也不应该绕。
  之前一次尝试在后台反复启动浏览器、写脚本、杀进程，花了 85 步、337 万 token 仍未成功。
- `forge export-chat` 等需要键盘交互的命令，**让用户自己在 PowerShell 里运行**，不要放进 run_command 后台执行。
- 所有路线都只读取用户自己的数据，下载到用户自己的电脑。

## 路线一：单个 claude.ai 对话（含附件）——用户自己的浏览器 + 控制台脚本
让用户在 PowerShell 里运行（不是在 Forge 对话里）：
```
forge export-chat https://claude.ai/chat/<对话id>
```
它会把一段脚本复制到剪贴板并给出步骤：用户在**平时用的、已登录的**浏览器里打开该对话 → F12 → Console →
（首次粘贴时照浏览器提示输入那句确认的话，英文界面是 allow pasting）→ 粘贴回车 → 浏览器下载 `<标题>.forge.json`。然后：
```
forge export-chat "下载的文件.forge.json" --out D:\对话导出
```
得到 `<标题>_对话记录/对话记录.md` + `attachments/` + 同名 zip。超过 50 MB 的附件跳过（`--max-file-mb`）。

## 路线二：整个账号的全部对话——网站官方「导出数据」
- Claude：Settings → Privacy → Export data，邮件里下载 zip（官方导出**不含**你上传的原始文件）。
- DeepSeek：头像 → 设置 → 数据管理 → 导出所有历史对话（生成后下载链接有效 7 天）。
- ChatGPT 等：设置 → 数据控制 → 导出数据。
下载后：`forge export-chat 下载的.zip --out D:\对话导出`（生成每段对话的 Markdown 包），
或直接 `forge import-chats 下载的.zip`（导入长期记忆）。认不出格式时会提示顶层字段，把第一段对话发给开发者适配。

## "顺着之前的对话继续"
1. `memory_search` 查相关项目和决定。
2. 不够时让用户用上面的路线导出那段对话并 `forge import-chats`，或直接把 Markdown 给你读。
3. 读完先用三五句话复述：项目现状、上次做到哪、还没做的事，让用户确认后再继续。
