# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 硬體與 CUDA / VRAM 自動偵測模組。
確保高顯存 NVIDIA 顯卡自動滿血啟用 cuda + float16 + large-v3-turbo，
而低顯存顯卡（如 2GB MX550）自動防呆避免 OOM，缺 CUDA runtime 時無縫退回 CPU。
"""

import os
import subprocess
from typing import Dict, Optional, Tuple

from core.logging_utils import get_logger

logger = get_logger("hardware")

_GPU_INFO_CACHE: Optional[Dict] = None


def detect_gpu_info(force_refresh: bool = False) -> Dict:
    """偵測本機 NVIDIA GPU 名稱、VRAM（GB）與 ctranslate2 CUDA 可用狀態。"""
    global _GPU_INFO_CACHE
    if _GPU_INFO_CACHE is not None and not force_refresh:
        return dict(_GPU_INFO_CACHE)

    info = {
        "has_cuda": False,
        "gpu_name": "",
        "vram_gb": 0.0,
        "ct2_cuda_count": 0,
    }

    try:
        import ctranslate2
        info["ct2_cuda_count"] = int(ctranslate2.get_cuda_device_count() or 0)
    except Exception:
        info["ct2_cuda_count"] = 0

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
            first = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 2:
                info["gpu_name"] = parts[0]
                info["vram_gb"] = round(float(parts[1]) / 1024.0, 2)
    except Exception:
        pass

    info["has_cuda"] = info["ct2_cuda_count"] > 0 and info["vram_gb"] > 0.0
    _GPU_INFO_CACHE = dict(info)
    return info


def choose_align_device_and_compute(model_size: str, gpu_info: Optional[Dict] = None) -> Tuple[str, str, str]:
    """
    依所選模型與實體 VRAM 決定最安全且最快的推論裝置：
      - VRAM >= 5.5 GB：全部模型（含 large-v3-turbo / large-v3）皆啟用 cuda + float16
      - 2.0 <= VRAM < 5.5 GB：base / small 嘗試 cuda + int8；medium / large-* 防呆走 cpu + int8（避免 OOM）
      - 無 CUDA 或 VRAM < 2 GB：一律 cpu + int8
    回傳 (device, compute_type, ui_badge_text)。
    """
    info = gpu_info if gpu_info is not None else detect_gpu_info()
    m = str(model_size or "small").strip().lower()
    has_cuda = bool(info.get("has_cuda"))
    vram_gb = float(info.get("vram_gb") or 0.0)
    gpu_name = str(info.get("gpu_name") or "NVIDIA GPU").replace("NVIDIA GeForce ", "")

    if not has_cuda:
        return "cpu", "int8", "⚙️ CPU int8"

    if vram_gb >= 5.5:
        return "cuda", "float16", f"⚡ GPU CUDA ({gpu_name} {vram_gb:.0f}GB)"

    if vram_gb >= 2.0 and m in ("tiny", "base", "small"):
        return "cuda", "int8", f"⚡ GPU CUDA int8 ({gpu_name} {vram_gb:.0f}GB)"

    return "cpu", "int8", f"⚙️ CPU int8（{gpu_name} {vram_gb:.0f}GB VRAM 不足防呆）"
