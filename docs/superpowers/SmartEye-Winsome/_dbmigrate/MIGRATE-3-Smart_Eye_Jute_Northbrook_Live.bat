@echo off
cd /d "%~dp0"
title MIGRATE Smart_Eye_Jute_Northbrook_Live
echo Migrating Smart_Eye_Jute_Northbrook_Live ...
echo Leave this window open. Minimise it if it is in the way.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0\02-migrate.ps1" -Database "Smart_Eye_Jute_Northbrook_Live"
echo.
echo ===== FINISHED (exit code %ERRORLEVEL%) =====
pause
