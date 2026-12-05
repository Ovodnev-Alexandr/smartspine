@echo off
rem Включить автозапуск SmartSpine вместе с Windows
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0smartspine.py" --install-autostart
pause
