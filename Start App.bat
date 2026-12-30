@echo off
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
where py >nul 2>nul
if errorlevel 1 (python -m intelliresearch app) else (py -3 -m intelliresearch app)
pause
