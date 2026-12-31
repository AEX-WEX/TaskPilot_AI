@echo off
rem Double-click to start TaskPilot. Close the window to stop it.
rem The real work is in scripts\start.ps1. This file only makes it easy to start.
title TaskPilot AI
rem Work from the project folder, wherever this file was started from.
cd /d "%~dp0"
rem Bypass applies to this one run only, so no system setting has to change.
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start.ps1"
rem Keep the window open after an error, so the message can be read.
if errorlevel 1 pause
