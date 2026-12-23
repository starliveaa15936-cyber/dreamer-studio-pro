@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Dreamer Studio Pro 完整環境與進階套件安裝工具
echo   1. 自動建立獨立虛擬環境 (.venv) 避免與系統套件衝突
echo   2. 依 requirements.txt 固定版本安裝全部核心與 AI 套件
echo   3. 安裝 Demucs 深度人聲分離引擎
echo ============================================================
echo.

set "USE_VENV=Y"
set /p "USE_VENV=是否建立/使用專案獨立虛擬環境 .venv？(Y 建議 / N 安裝到系統 Python) [Y]: "

if /i "%USE_VENV%"=="N" (
    set "PY_EXE=python"
    echo [模式] 使用系統 Python 安裝。
) else (
    if not exist ".venv\Scripts\python.exe" (
        echo 正在建立虛擬環境 .venv ...
        python -m venv .venv
        if errorlevel 1 (
            echo [錯誤] 建立虛擬環境失敗，請確認已安裝 Python 3.11 並加入 PATH。
            pause
            exit /b 1
        )
    )
    set "PY_EXE=.venv\Scripts\python.exe"
    echo [模式] 使用獨立虛擬環境 .venv。
)

"%PY_EXE%" -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))"
if errorlevel 1 (
    echo [錯誤] 需要 Python 3.11。若資料夾內已有舊版 .venv，請先刪除 .venv 再重新執行。
    pause
    exit /b 1
)

echo.
echo [1/3] 升級 pip ...
"%PY_EXE%" -m pip install --upgrade pip

echo.
echo [2/3] 依 requirements.txt 安裝核心 UI、合成與 AI 對齊套件 ...
"%PY_EXE%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [錯誤] 部分套件安裝失敗，請檢視上方訊息。
    pause
    exit /b 1
)

echo.
echo [3/3] 安裝 Demucs 人聲分離核心 ...
"%PY_EXE%" -m pip install demucs==4.1.0 --no-deps
if errorlevel 1 (
    echo [錯誤] Demucs 安裝失敗。
    pause
    exit /b 1
)

echo 如需 Remotion 渲染與打包，請確認已安裝 Node.js。
if not exist "remotion_renderer\node_modules\@remotion\cli" (
    echo 請於 remotion_renderer 資料夾執行 npm ci。
)

echo.
echo ============================================================
echo   安裝完成！請關閉此視窗，雙擊「啟動_DreamerStudio.bat」啟動。
echo ============================================================
pause
