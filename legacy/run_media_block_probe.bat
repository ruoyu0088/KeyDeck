@echo off
chcp 65001 >nul
cd /d "%~dp0"
set MKL_THREADING_LAYER=TBB
echo A small window will open. Click it once so it has focus.
echo Then press K2 media keys and watch:
echo   HOOK / BLOCK / RAW-HID / APPCOMMAND
echo If APPCOMMAND still appears after BLOCK, the hook did not stop the action.
echo.
"C:\pixi_env\.pixi\envs\default\python.exe" "tools\probe_media.py" --visible --block --duration 60
echo.
pause
