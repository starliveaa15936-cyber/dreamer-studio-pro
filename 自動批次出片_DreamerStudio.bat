@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Dreamer Studio Pro — 純本機全自動批次出片產線
echo   （含品管分流 needs_review / 斷點續跑 / 待審 YouTube 文案包）
echo ============================================================
echo.

rem 中文訊息一律放在 ( ) 區塊外，避免 cmd 在 UTF-8 模式下解析區塊內的中文時異常
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
) else (
    set "PY_EXE=python"
)

set "IN_DIR="
set /p "IN_DIR=請貼上待處理歌曲資料夾路徑（內放音訊＋選配同名歌詞/背景圖）: "
if "%IN_DIR%"=="" goto :missing_input

set "OUT_DIR=%IN_DIR%_MV輸出"
set /p "OUT_DIR=請輸入輸出資料夾路徑 [直接按 Enter 預設為 %OUT_DIR%]: "

set "PRESET_FILE="
set /p "PRESET_FILE=選配：貼上工作室儲存的風格模板 .json 路徑 [直接按 Enter 略過並自動依背景配色]: "

set "MAKE_COMP=Y"
set /p "MAKE_COMP=完成後是否自動將所有過關單曲組裝成一支長合輯 MV？(Y/N) [Y]: "

set "EXTRA_ARGS=--align --detect-missing --short --srt --thumb --yt-kit --register-review"
if "%PRESET_FILE%"=="" (
    set "EXTRA_ARGS=%EXTRA_ARGS% --auto-theme"
) else (
    set "EXTRA_ARGS=%EXTRA_ARGS% --preset "%PRESET_FILE%""
)
if /i "%MAKE_COMP%"=="Y" (
    set "EXTRA_ARGS=%EXTRA_ARGS% --auto-compile"
)

echo.
echo 正在啟動無人值守批次產線（已完成過的歌曲會由 batch_manifest.json 自動秒跳過）...
echo 註：全程僅於本機輸出影片與 _youtube_kit.txt 待審文案，絕不會自動上傳至 YouTube。
echo.
"%PY_EXE%" cli.py batch --input-dir "%IN_DIR%" --output-dir "%OUT_DIR%" %EXTRA_ARGS%

echo.
echo ============================================================
echo   批次執行完畢！請至輸出資料夾審核影片與 _youtube_kit.txt 文案。
echo   若有歌曲未通過品管，已自動存入 needs_review 資料夾與「專案庫」供微調。
echo ============================================================
pause
exit /b 0

:missing_input
echo [提醒] 未輸入歌曲資料夾路徑，已取消執行。
pause
exit /b 1
