@echo off
chcp 65001 >nul
cd /d "%~dp0"
set MKL_THREADING_LAYER=TBB
"C:\pixi_env\.pixi\envs\default\python.exe" "example_remote_letters.py" %*
echo.
pause
