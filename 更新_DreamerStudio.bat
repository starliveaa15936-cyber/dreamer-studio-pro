@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Dreamer Studio Pro — 一鍵同步 GitHub 最新版
echo ============================================================
echo.

where git >nul 2>nul
if errorlevel 1 (
    echo [錯誤] 找不到 Git，請先安裝 Git for Windows。
    pause
    exit /b 1
)

echo [1/2] 正在從 GitHub 拉取最新版本 ...
git pull --ff-only
if errorlevel 1 (
    echo.
    echo [提醒] 無法自動快轉合併（可能是本機有尚未提交的修改，或尚未登入 GitHub）。
    echo        請確認網路與登入狀態後再試。
    pause
    exit /b 1
)

echo.
echo [2/2] 檢查 Python 套件是否需要同步 ...
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
) else (
    set "PY_EXE=python"
)

set "SYNC_PIP=N"
set /p "SYNC_PIP=是否順便同步 requirements.txt 套件？(Y 同步 / N 略過) [N]: "
if /i "%SYNC_PIP%"=="Y" (
    "%PY_EXE%" -m pip install -r requirements.txt
)

echo.
echo ============================================================
echo   更新完成！請雙擊「啟動_DreamerStudio.bat」啟動最新版。
echo ============================================================
pause
