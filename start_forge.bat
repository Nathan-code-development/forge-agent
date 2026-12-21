@echo off
chcp 65001 >nul
setlocal
REM 用法：把项目文件夹拖到这个文件上；或直接双击（在当前文件夹里工作）
set "WORK=%~1"
if "%WORK%"=="" set "WORK=%CD%"
echo Forge 工作目录：%WORK%
python -m forge -C "%WORK%"
pause
