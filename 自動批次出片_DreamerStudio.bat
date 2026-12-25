@echo off
rem cmd misreads Chinese text after a change of code page, so this file starts again in UTF-8.
if "%~1"=="utf8" goto :start
chcp 65001 >nul
cmd /c ""%~f0" utf8"
exit /b %errorlevel%

:start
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

echo 照歌詞排圖片：把用歌詞命名的圖片放進「歌名_圖片」資料夾，或讓每首歌自己一個資料夾。
echo 沒有歌詞檔的歌會由 AI 聽寫，歌詞要先看過才出片；沒聽到人聲就當成純音樂。
echo 有歌詞沒對上（紅字），或聽不出從哪裡開始唱的歌不會直接出片，會轉到 needs_review 等你確認。
echo 圖片檔名都對不上歌詞時，會照歌曲段落輪流放。
echo 待審的歌：在工作室選單的「待審中心」修好、存好，再跑一次這個檔案就會用它出片。
echo.
set "IN_DIR="
set /p "IN_DIR=請貼上待處理歌曲資料夾路徑（內放音訊＋選配同名歌詞/背景圖/圖片資料夾）: "
if not defined IN_DIR goto :missing_input
rem Explorer pastes quoted paths: drop the quotes and the trailing backslash.
set "IN_DIR=%IN_DIR:"=%"
if "%IN_DIR:~-1%"=="\" set "IN_DIR=%IN_DIR:~0,-1%"

set "OUT_DIR=%IN_DIR%_MV輸出"
set /p "OUT_DIR=請輸入輸出資料夾路徑 [直接按 Enter 預設為 %OUT_DIR%]: "
set "OUT_DIR=%OUT_DIR:"=%"
if "%OUT_DIR:~-1%"=="\" set "OUT_DIR=%OUT_DIR:~0,-1%"

set "SONG_LANG="
set /p "SONG_LANG=歌曲語言 zh 中文 / en 英文 / ja 日文 / ko 韓文 / auto 自動偵測 [直接按 Enter 用中文，有選模板則沿用模板]: "
set "LANG_ARG="
if defined SONG_LANG set "LANG_ARG=--language %SONG_LANG%"

set "PRESET_FILE="
set /p "PRESET_FILE=選配：貼上工作室儲存的風格模板 .json 路徑 [直接按 Enter 略過並自動依背景配色]: "

set "MAKE_COMP=Y"
set /p "MAKE_COMP=完成後是否自動將所有過關單曲組裝成一支長合輯 MV？(Y/N) [Y]: "

set "KEEP_WATCH=N"
set /p "KEEP_WATCH=做完後是否繼續監控資料夾，放入新歌就自動製作？(Y/N) [N]: "

set "EXTRA_ARGS=--align --short --srt --thumb --yt-kit --register-review"
set "PRESET_ARG=--auto-theme"
if not defined PRESET_FILE goto :preset_ready
set "PRESET_FILE=%PRESET_FILE:"=%"
set PRESET_ARG=--preset "%PRESET_FILE%"
:preset_ready
if /i "%MAKE_COMP%"=="Y" (
    set "EXTRA_ARGS=%EXTRA_ARGS% --auto-compile"
)

if /i "%KEEP_WATCH%"=="Y" (
    set "EXTRA_ARGS=%EXTRA_ARGS% --watch"
)

echo.
echo 正在啟動無人值守批次產線（已完成過的歌曲會由 batch_manifest.json 自動秒跳過）...
echo 註：全程僅於本機輸出影片與 _youtube_kit.txt 待審文案，絕不會自動上傳至 YouTube。
echo.
"%PY_EXE%" cli.py batch --input-dir "%IN_DIR%" --output-dir "%OUT_DIR%" %LANG_ARG% %PRESET_ARG% %EXTRA_ARGS%
if errorlevel 2 goto :bad_input

echo.
echo ============================================================
echo   批次執行完畢！請先看輸出資料夾裡的「批次總結.txt」。
echo ============================================================
pause
exit /b 0

:bad_input
echo [提醒] 設定有誤，尚未開始製作。請依上方訊息修正後重新執行。
pause
exit /b 2

:missing_input
echo [提醒] 未輸入歌曲資料夾路徑，已取消執行。
pause
exit /b 1
