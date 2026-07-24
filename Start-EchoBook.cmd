@echo off
title EchoBook Local Karaoke
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
if errorlevel 1 (
  echo.
  echo Startup failed. See the message above.
  pause
)
