@echo off
cd /d "%~dp0"
title Num Order Hub - keep this window open
where py >nul 2>nul
if %errorlevel%==0 (
  py server.py
  goto end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py
  goto end
)
echo.
echo  Python is not installed on this laptop.
echo  Opening the download page - install it, tick "Add python.exe to PATH", then run this file again.
start https://www.python.org/downloads/
:end
pause
