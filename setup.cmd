@echo off
rem TharOS setup: double-click to install (or repair/update). No admin needed.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
if errorlevel 1 pause
if not errorlevel 1 timeout /t 8
