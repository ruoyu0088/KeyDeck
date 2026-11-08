@echo off
chcp 65001 >nul
cd /d "%~dp0"
set MKL_THREADING_LAYER=TBB
echo Press K2 media keys: Play/Pause, Next, Previous, Vol+/Vol-/Mute.
echo This probe does NOT block anything. Watch the HOOK / RAW-HID lines.
echo.
"C:\pixi_env\.pixi\envs\default\python.exe" "tools\probe_media.py" --duration 60
echo.
pause
