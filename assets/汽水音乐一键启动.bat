@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  汽水音乐 自动看广告领免费听
echo  手机请保持亮屏、解锁、USB 连着电脑
echo ============================================
echo.
".venv\Scripts\python.exe" qishui_bot.py
echo.
echo 已结束，按任意键关闭窗口
pause >nul
