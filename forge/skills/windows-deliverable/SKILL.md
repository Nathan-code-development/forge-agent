---
name: windows-deliverable
description: 需要用户在 Windows 上执行步骤、或交付要在 Windows 上运行的代码包时使用（.bat、PowerShell、conda、Docker Desktop、路径与编码问题）。
---
# 给 Windows 用户交付东西

用户的典型环境（如与记忆冲突，以记忆/实际检查为准）：
Windows + PowerShell，提示符常带 `(base)`（conda base 环境）；项目常放在 `F:\` 或 `C:\Users\<用户>\Desktop\`；
有 Docker Desktop；git 已安装。

## 原则
1. **能自己跑就自己跑**。只有必须在用户机器上执行的步骤才交给用户。
2. 交给用户执行的步骤，优先给**一个可双击的 .bat**，其次是一段可整体粘贴的 PowerShell。不要让用户手动改十几个文件。
3. 更新已有项目：给"更新包 zip + 一键脚本"，脚本负责备份旧文件 → 覆盖 → 给出下一步（如 git add/commit）。

## .bat 模板要点
```bat
@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
REM 1) 检查前置条件
where git >nul 2>nul || (echo [错误] 没找到 git & pause & exit /b 1)
REM 2) 备份
if not exist backup mkdir backup
REM 3) 做事；每步检查 errorlevel
...
if errorlevel 1 (echo [错误] 第 3 步失败 & pause & exit /b 1)
echo 完成。
pause
```
- 第一行后立刻 `chcp 65001`，否则中文乱码。
- 路径一律加引号，`cd /d` 才能跨盘符。
- 解压用 PowerShell：`powershell -NoProfile -Command "Expand-Archive -Force 'x.zip' '.'"`。
- 结尾 `pause`，否则窗口一闪而过，用户看不到报错。

## PowerShell 常见坑
- 多行命令续行用反引号 `` ` ``，cmd 用 `^`；用户粘贴进错误的 shell 会出现 `More?` 提示——这是 cmd 在等续行。
- `curl` 在旧 PowerShell 里是 Invoke-WebRequest 的别名，要用 `curl.exe`。
- 环境变量：`$env:NAME="value"`（当前窗口）；永久用 `setx`（新窗口才生效）。
- `docker compose` 要在含 `docker-compose.yml` 的目录执行，否则报 "no configuration file provided"。

## cmd 还是 PowerShell
用户有时明确要 cmd（"要求用 cmd 的不要 powershell"）。按用户正在用的终端给命令，并在代码块上方写明是哪一个：
- cmd：`chcp 65001`、`cd /d D:\path`、`&&` 可用、变量 `%VAR%`、续行 `^`。
- PowerShell：`$env:VAR`、续行反引号、Windows 自带的 5.1 不支持 `&&`（用 `;` 或 `if ($?) {}`）。
用户说过偏好后用 memory_save 记下。

## Python / Node 项目在 Windows 上的常见问题
- `.venv\Scripts\activate.bat` 找不到：多半打包时删了 .venv，重建：`python -m venv .venv` → 激活 → `pip install -r requirements.txt`。
- `py -3.12` 报 No suitable Python：没装 py 启动器对应版本，直接用 `python`（先 `python --version` 确认）。
- `Activate.ps1 不是可识别的命令/被禁止运行`：路径不对或执行策略，`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`。
- `npm ci` 报 ENOENT：没在含 package.json / package-lock.json 的前端目录里执行。
- `git checkout <分支>` 报本地改动会被覆盖：先 `git stash`（或提交），切换后再 `git stash pop`。
- `git apply` 之前先 `git apply --check`；路径前缀不对时用 `--directory=backend`；CRLF 问题加 `--whitespace=nowarn`。
- 中文路径/文件名在 scp、ssh 报错里会显示成 `\350\277\231...`，那是 UTF-8 转义，不是文件坏了。

## 交付前自检
- zip 里的目录结构和脚本里写的路径一致（自己 `unzip -l` 看一遍）。
- 文本文件用 UTF-8；.bat 用 CRLF 换行（`unix2dos` 或 Python 写 `\r\n`）。
- 汇报里写清楚：把文件放哪、双击哪个、预期看到什么、出错时把哪段输出发回来。
