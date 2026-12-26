@echo off
rem Stops the backend and the frontend that run.bat started. See launcher.ps1.
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0launcher.ps1" -Stop
