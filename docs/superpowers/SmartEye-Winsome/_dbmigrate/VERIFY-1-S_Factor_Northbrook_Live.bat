@echo off
cd /d "%~dp0"
title VERIFY S_Factor_Northbrook_Live
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0\03-verify.ps1" -Database "S_Factor_Northbrook_Live"
echo.
echo ===== FINISHED (exit code %ERRORLEVEL%) =====
pause
