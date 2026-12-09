# -*- mode: python ; coding: utf-8 -*-
"""
Dreamer Studio Pro v3.5.0 — PyInstaller 正式打包設定檔 (onedir 模式)。
自動收集 core/*、PyQt6、moderngl/glcontext、opencc、imageio_ffmpeg、sounddevice/_sounddevice_data、
ctranslate2、faster_whisper、stable_whisper、demucs 與（若有安裝）CUDA 12 執行庫。
"""

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = []
binaries = []
hiddenimports = [
    "moderngl",
    "glcontext",
    "opencc",
    "sounddevice",
    "imageio_ffmpeg",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageFont",
]

for pkg in (
    "opencc",
    "pypinyin",
    "glcontext",
    "moderngl",
    "imageio_ffmpeg",
    "_sounddevice_data",
    "ctranslate2",
    "nvidia.cublas",
    "nvidia.cudnn",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

for sub_pkg in ("core", "studio", "faster_whisper", "ctranslate2", "stable_whisper", "demucs"):
    try:
        hiddenimports += collect_submodules(sub_pkg)
    except Exception:
        pass

for data_pkg in ("faster_whisper", "stable_whisper", "demucs"):
    try:
        datas += collect_data_files(data_pkg)
    except Exception:
        pass

block_cipher = None

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest"],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DreamerStudioPro",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="DreamerStudioPro",
)
