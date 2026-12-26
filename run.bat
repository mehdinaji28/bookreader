@echo off
rem Starts Ollama, the backend and the frontend in the background. See launcher.ps1.
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0launcher.ps1"
