@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "INBOX=%USERPROFILE%\Desktop\MV待製作"
if not "%~1"=="" set "INBOX=%~f1"
if not exist "%INBOX%" mkdir "%INBOX%"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" app.py --cine-folder "%INBOX%"
) else (
    start "" pythonw.exe app.py --cine-folder "%INBOX%"
)
