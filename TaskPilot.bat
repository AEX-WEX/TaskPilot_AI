@echo off
rem Double-click to start TaskPilot. Close the window to stop it.
title TaskPilot AI
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start.ps1"
if errorlevel 1 pause
