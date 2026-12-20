@echo off
cd /d "%~dp0"
title MIGRATE S_Factor_PunrasarSpecialities_Live
echo Migrating S_Factor_PunrasarSpecialities_Live ...
echo Leave this window open. Minimise it if it is in the way.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0\02-migrate.ps1" -Database "S_Factor_PunrasarSpecialities_Live"
echo.
echo ===== FINISHED (exit code %ERRORLEVEL%) =====
pause
