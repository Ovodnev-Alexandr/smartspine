@echo off
rem Запуск SmartSpine без чёрного окна консоли
set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" "%~dp0smartspine.py"
