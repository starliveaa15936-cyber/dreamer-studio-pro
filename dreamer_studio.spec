# -*- mode: python ; coding: utf-8 -*-
"""
Dreamer Studio Pro 4.0 Beta — PyInstaller 正式打包設定檔 (onedir 模式)。
自動收集 core/*、PyQt6、moderngl/glcontext、opencc、imageio_ffmpeg、sounddevice/_sounddevice_data、
ctranslate2、faster_whisper、stable_whisper、demucs 與（若有安裝）CUDA 12 執行庫。
"""

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

from pathlib import Path
import shutil

root = Path(SPECPATH)
renderer = root / "remotion_renderer"
if not (renderer / "node_modules/@remotion/cli").is_dir() or not shutil.which("node"):
    raise SystemExit("Install Node.js and run npm ci in remotion_renderer before packaging.")
import subprocess
node_exe = Path(shutil.which("node")).resolve()
node_version = subprocess.check_output([str(node_exe), "--version"], text=True).strip()
node_license = root / "third_party" / "node" / f"LICENSE-{node_version}.txt"
if not node_license.is_file():
    raise SystemExit(f"Provide the matching Node.js license at {node_license}")
# Loose recordings in the folder are local material. The app does not use any.
datas = [(str(p), "assets/cinematic") for p in sorted((root / "assets/cinematic").iterdir()) if p.suffix != ".wav"]
datas += [
         (str(root / "assets/fonts"), "assets/fonts"), (str(node_exe), "node"),
         (str(node_license), "node")]
import sys
tbb_paths = [Path(base) / "Library/bin/tbb12.dll" for base in [sys.prefix, *sys.path]]
tbb = next((path for path in tbb_paths if path.is_file()), None)
if not tbb:
    raise SystemExit("Missing TBB runtime. Install requirements.txt before building.")
binaries = [(str(tbb.parent / dll), ".") for dll in ("tbb12.dll", "tcm.dll", "tbbmalloc.dll")]
hiddenimports = [
    "moderngl",
    "requests", "ui_tools", "ui_theme", "studio.gen_dialog", "core.gen_media",
    "glcontext",
    "opencc",
    "sounddevice",
    "imageio_ffmpeg",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageFont",
]

_REQUIRED_PACKAGES = (
    "opencc",
    "pypinyin",
    "glcontext",
    "moderngl",
    "imageio_ffmpeg",
    "av",
)
_OPTIONAL_PACKAGES = (
    "_sounddevice_data",
    "ctranslate2",
    "nvidia.cublas",
    "nvidia.cudnn",
)

for pkg in _REQUIRED_PACKAGES:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:
        raise SystemExit(f"Required package collection failed for '{pkg}': {exc}") from exc

for pkg in _OPTIONAL_PACKAGES:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:
        print(f"[WARN] Optional package '{pkg}' not bundled: {exc}")

for sub_pkg in ("core", "studio", "faster_whisper", "ctranslate2", "stable_whisper", "demucs"):
    try:
        hiddenimports += collect_submodules(sub_pkg)
    except Exception as exc:
        if sub_pkg in ("core", "studio"):
            raise SystemExit(f"Required submodule collection failed for '{sub_pkg}': {exc}") from exc
        print(f"[WARN] Optional submodules '{sub_pkg}' skipped: {exc}")

for data_pkg in ("faster_whisper", "stable_whisper", "demucs"):
    try:
        datas += collect_data_files(data_pkg)
    except Exception as exc:
        print(f"[WARN] Optional data files '{data_pkg}' skipped: {exc}")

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

# Copy the renderer as a standalone Node project, excluding caches and user jobs.
target = Path(DISTPATH) / "DreamerStudioPro" / "_internal" / "remotion_renderer"
target.mkdir(parents=True, exist_ok=True)
for name in ("package.json", "package-lock.json", "remotion.config.ts", "tsconfig.json"):
    shutil.copy2(renderer / name, target / name)
def exclude_local_data(directory, entries):
    ignore = shutil.ignore_patterns(".cache", ".env", ".env.*", ".npmrc", "*.log", "*.pem",
                                    "*.key", "*.p12", "*.pfx", "*secret*.json", "*credentials*.json",
                                    "projects.json", "*.sqlite*")(directory, entries)
    if Path(directory).name == "dotenv":
        # The optional README examples contain private-key delimiters.
        ignore.update(("README.md", "README-es.md"))
    return ignore


for name in ("src", "node_modules"):
    shutil.copytree(renderer / name, target / name, ignore=exclude_local_data, dirs_exist_ok=True)
(target / "public").mkdir(exist_ok=True)
for doc in ("LICENSE", "THIRD_PARTY.md", "MANUAL.md", "SECURITY.md", "release_tools/Verify-RC.ps1"):
    shutil.copy2(root / doc, Path(DISTPATH) / "DreamerStudioPro")
shutil.copytree(root / "docs/manual", Path(DISTPATH) / "DreamerStudioPro/docs/manual", dirs_exist_ok=True)
