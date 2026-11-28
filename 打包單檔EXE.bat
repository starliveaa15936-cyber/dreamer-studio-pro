@echo off
chcp 65001 >nul
echo ============================================================
echo   Dreamer Studio Pro v3.0 — 一鍵打包獨立執行檔 (PyInstaller)
echo ============================================================
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [錯誤] 找不到 .venv 虛擬環境，請先執行 安裝環境.bat
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install -q pyinstaller
if errorlevel 1 (
    echo [錯誤] 安裝 PyInstaller 失敗
    pause
    exit /b 1
)

echo.
echo [1/2] 正在打包 DreamerStudioPro.exe（onedir 模式，啟動最快）...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --windowed --name "DreamerStudioPro" ^
    --add-data "core;core" ^
    --hidden-import "moderngl" ^
    --hidden-import "glcontext" ^
    --hidden-import "opencc" ^
    app.py

if errorlevel 1 (
    echo [錯誤] 打包失敗，請檢查上方訊息。
    pause
    exit /b 1
)

echo.
echo [2/2] 打包完成！輸出資料夾：dist\DreamerStudioPro\DreamerStudioPro.exe
echo ============================================================
pause
