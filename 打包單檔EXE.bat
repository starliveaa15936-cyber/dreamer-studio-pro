@echo off
chcp 65001 >nul
echo ============================================================
echo   Dreamer Studio Pro v3.5.0 — 一鍵打包獨立資料夾執行檔 (PyInstaller onedir)
echo ============================================================
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [錯誤] 找不到 .venv 虛擬環境，請先執行 安裝進階套件.bat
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
echo [1/2] 正在依 dreamer_studio.spec 打包 DreamerStudioPro.exe ...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm dreamer_studio.spec

if errorlevel 1 (
    echo [錯誤] 打包失敗，請檢查上方訊息。
    pause
    exit /b 1
)

echo.
echo [2/2] 打包完成！輸出資料夾：dist\DreamerStudioPro\DreamerStudioPro.exe
echo ============================================================
pause
