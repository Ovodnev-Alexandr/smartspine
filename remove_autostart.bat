@echo off
rem Выключить автозапуск SmartSpine
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0smartspine.py" --remove-autostart
pause
