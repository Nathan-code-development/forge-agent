@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
echo ==== Forge 安装 ====

where python >nul 2>nul || (echo [错误] 没找到 python。请先激活 conda 环境或安装 Python 3.10+ & pause & exit /b 1)
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" || (echo [错误] 需要 Python 3.10 或更高版本 & pause & exit /b 1)

echo [1/5] 安装 forge 命令...
python -m pip install -e . -q
if errorlevel 1 (echo [错误] pip 安装失败 & pause & exit /b 1)

echo [2/5] 准备配置目录 %USERPROFILE%\.forge ...
if not exist "%USERPROFILE%\.forge" mkdir "%USERPROFILE%\.forge"
if not exist "%USERPROFILE%\.forge\forge.toml" (copy /y forge.example.toml "%USERPROFILE%\.forge\forge.toml" >nul & echo     已创建 forge.toml) else (echo     forge.toml 已存在，未覆盖)
if not exist "%USERPROFILE%\.forge\.env" (copy /y .env.example "%USERPROFILE%\.forge\.env" >nul & echo     已创建 .env) else (echo     .env 已存在，未覆盖)

echo [3/5] 初始记忆...
if exist seed_memory.jsonl (python -m forge memory load seed_memory.jsonl) else (echo     没有 seed_memory.jsonl，跳过)

echo [4/5] 自检...
python -m unittest discover -s tests -q
if errorlevel 1 (echo [警告] 自检有失败项，请把上面的输出发给我)

echo [5/5] 检查各功能的前置条件...
python -m forge doctor

echo.
echo 安装完成。接下来：
echo   1. 在打开的记事本里填入 MIMO_API_KEY（或其他模型的 key），保存关闭
echo   2. 运行  forge models --test   检查模型能否连通、是否支持原生工具调用
echo   3. 把一个项目文件夹拖到 start_forge.bat 上，或在项目目录运行  forge
notepad "%USERPROFILE%\.forge\.env"
pause
