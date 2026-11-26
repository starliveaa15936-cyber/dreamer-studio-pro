@echo off
chcp 65001 >nul
echo ====================================================
echo   Dreamer Studio Pro 進階套件安裝工具
echo   1. PyQt6        (現代高質感剪輯檯 UI 與多軌時間軸)
echo   2. sounddevice  (零延遲記憶體即時播音預覽)
echo   3. demucs       (AI 深度人聲分離，抗重金屬/重伴奏)
echo ====================================================
echo.
python -m pip install PyQt6 sounddevice
echo.
echo 正在安裝 Demucs 人聲分離相依套件...
python -m pip install demucs --no-deps
python -m pip install dora-search einops julius lameenc openunmix pyyaml tqdm safetensors sphn
echo.
echo 安裝完成！請按任意鍵關閉視窗，再雙擊「啟動_DreamerStudio.bat」。
pause
