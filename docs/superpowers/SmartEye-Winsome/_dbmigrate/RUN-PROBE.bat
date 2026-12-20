@echo off
cd /d "%~dp0"
title SQL probe
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0\01-probe.ps1"
echo.
pause
