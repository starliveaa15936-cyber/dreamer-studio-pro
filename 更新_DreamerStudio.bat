@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Dreamer Studio Pro — 一鍵同步 GitHub 最新版
echo ============================================================
echo.

rem 中文訊息一律放在 ( ) 區塊外，避免 cmd 在 UTF-8 模式下解析區塊內的中文時把後半句當成指令執行
where git >nul 2>nul
if errorlevel 1 goto :no_git

echo [1/2] 正在從 GitHub 拉取最新版本 ...
git pull --ff-only
if errorlevel 1 goto :pull_failed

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
exit /b 0

:no_git
echo [錯誤] 找不到 Git，請先安裝 Git for Windows。
pause
exit /b 1

:pull_failed
echo.
echo [提醒] 無法自動更新，目前狀態：
git status -sb --untracked-files=no
echo.
echo 常見原因：
echo   1. 本機有尚未提交的修改：上方會列出被修改的檔案。
echo   2. 本機和 GitHub 各自有新版本、版本分岔：上方第一行會顯示 ahead 和 behind。
echo      請先合併兩邊版本後再更新。
echo   3. 網路中斷或尚未登入 GitHub：請確認網路與登入狀態後再試。
pause
exit /b 1
