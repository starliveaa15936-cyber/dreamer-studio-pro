# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 硬體與 CUDA / VRAM / cuBLAS 執行庫自動偵測模組。
確保：
1. 若使用者有安裝 nvidia-cublas-cu12 / nvidia-cudnn-cu12，自動加入 Windows DLL 搜尋路徑。
2. 啟動前即實際探測 cublas64_12.dll 是否可載入：若缺少執行庫則直接回報 has_cuda=False，
   絕不誤把模型送到會於辨識階段崩潰的 CUDA 裝置。
3. 高顯存 NVIDIA 顯卡自動啟用 cuda + float16 + large-v3-turbo；低顯存顯卡防呆避免 OOM。
"""

import ctypes
import importlib.util
import os
import subprocess
import sys
from typing import Dict, Optional, Tuple

from core.logging_utils import get_logger

logger = get_logger("hardware")

_GPU_INFO_CACHE: Optional[Dict] = None
_DLL_DIRS_ADDED = False


def _register_nvidia_pip_dll_dirs() -> None:
    """若環境中有透過 pip 安裝 nvidia-cublas-cu12 / nvidia-cudnn-cu12，將其 bin 目錄加入 DLL 與 PATH 搜尋路徑。"""
    global _DLL_DIRS_ADDED
    if _DLL_DIRS_ADDED or os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    _DLL_DIRS_ADDED = True
    path_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    path_lower = {os.path.normcase(p) for p in path_entries}
    added_bins = []
    for mod_name in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime", "nvidia.cuda_nvrtc"):
        try:
            spec = importlib.util.find_spec(mod_name)
            if spec and spec.submodule_search_locations:
                for base in spec.submodule_search_locations:
                    bin_dir = os.path.join(base, "bin")
                    if os.path.isdir(bin_dir):
                        os.add_dll_directory(bin_dir)
                        norm_b = os.path.normcase(bin_dir)
                        if norm_b not in path_lower:
                            added_bins.append(bin_dir)
                            path_lower.add(norm_b)
        except Exception:
            pass
    if added_bins:
        os.environ["PATH"] = os.pathsep.join(added_bins + path_entries)


def _probe_cuda_runtime_dlls() -> bool:
    """驗證 CUDA 推論所需的 cuBLAS 動態函式庫是否真的可被作業系統載入。"""
    if os.name != "nt":
        return True
    _register_nvidia_pip_dll_dirs()
    for dll_name in ("cublas64_12.dll", "cublas64_11.dll"):
        try:
            ctypes.WinDLL(dll_name)
            return True
        except OSError:
            continue
    return False


def detect_gpu_info(force_refresh: bool = False) -> Dict:
    """偵測本機 NVIDIA GPU 名稱、VRAM（GB）、ctranslate2 CUDA 裝置數與 CUDA DLL 可用性。"""
    global _GPU_INFO_CACHE
    if _GPU_INFO_CACHE is not None and not force_refresh:
        return dict(_GPU_INFO_CACHE)

    info = {
        "has_cuda": False,
        "gpu_name": "",
        "vram_gb": 0.0,
        "ct2_cuda_count": 0,
        "cuda_runtime_ok": False,
    }

    nvsmi_gpu_count = 0
    try:
        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            gpu_lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
            nvsmi_gpu_count = len(gpu_lines)
            parts = [p.strip() for p in gpu_lines[0].split(",")]
            if len(parts) >= 2:
                info["gpu_name"] = parts[0]
                info["vram_gb"] = round(float(parts[1]) / 1024.0, 2)
    except Exception:
        pass

    # 不主動 import ctranslate2：它會連帶載入 torch + transformers（約 2 萬個檔案、8 秒以上），
    # 在背景執行緒載入時若使用者馬上關閉程式，Python 結束時會直接崩潰。
    # 已載入（例如對齊過）才向 ctranslate2 查詢；否則以驅動回報的 GPU 數代替。
    # 實際能否用 CUDA 由對齊載入模型時的推論探針把關，失敗自動退回 CPU。
    ct2 = sys.modules.get("ctranslate2")
    if ct2 is not None:
        try:
            info["ct2_cuda_count"] = int(ct2.get_cuda_device_count() or 0)
        except Exception:
            info["ct2_cuda_count"] = 0
    else:
        info["ct2_cuda_count"] = nvsmi_gpu_count

    if info["ct2_cuda_count"] > 0 and info["vram_gb"] > 0.0:
        info["cuda_runtime_ok"] = _probe_cuda_runtime_dlls()

    info["has_cuda"] = info["ct2_cuda_count"] > 0 and info["vram_gb"] > 0.0 and info["cuda_runtime_ok"]
    _GPU_INFO_CACHE = dict(info)
    return info


def choose_align_device_and_compute(model_size: str, gpu_info: Optional[Dict] = None) -> Tuple[str, str, str]:
    """
    依所選模型、實體 VRAM 與 CUDA DLL 可用性決定最安全且最快的推論裝置：
      - 無可用 CUDA 執行庫（例如未裝 cuBLAS 12 DLL）：直接走 cpu + int8 並誠實標示
      - VRAM >= 5.5 GB：全部模型（含 large-v3-turbo / large-v3）啟用 cuda + float16
      - 2.0 <= VRAM < 5.5 GB：base / small 嘗試 cuda + int8；medium / large-* 防呆走 cpu + int8
      - 無 CUDA 或 VRAM < 2 GB：一律 cpu + int8
    回傳 (device, compute_type, ui_badge_text)。
    """
    info = gpu_info if gpu_info is not None else detect_gpu_info()
    m = str(model_size or "small").strip().lower()
    has_cuda = bool(info.get("has_cuda"))
    vram_gb = float(info.get("vram_gb") or 0.0)
    gpu_name = str(info.get("gpu_name") or "NVIDIA GPU").replace("NVIDIA GeForce ", "")

    if not has_cuda:
        if info.get("ct2_cuda_count", 0) > 0 and vram_gb > 0.0 and not info.get("cuda_runtime_ok", True):
            return "cpu", "int8", f"⚙️ CPU int8（偵測到 {gpu_name}，缺 CUDA 執行庫已自動改用 CPU）"
        return "cpu", "int8", "⚙️ CPU int8"

    if vram_gb >= 5.5:
        return "cuda", "float16", f"⚡ GPU CUDA ({gpu_name} {vram_gb:.0f}GB)"

    if vram_gb >= 2.0 and m in ("tiny", "base", "small"):
        return "cuda", "int8", f"⚡ GPU CUDA int8 ({gpu_name} {vram_gb:.0f}GB)"

    return "cpu", "int8", f"⚙️ CPU int8（{gpu_name} {vram_gb:.0f}GB VRAM 不足防呆）"
