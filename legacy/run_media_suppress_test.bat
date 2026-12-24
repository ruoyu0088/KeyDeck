@echo off
cd /d "%~dp0"
set MKL_THREADING_LAYER=TBB
"C:\pixi_env\.pixi\envs\default\python.exe" "tools\appcommand_sink.py" --probe-block --duration=45
pause
