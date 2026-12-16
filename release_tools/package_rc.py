"""Create or verify a portable candidate using a hash manifest and offline secret checks."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import marshal
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_secrets import PRIVATE_FILE, RULES


VENDOR_SOUNDS = {
    "_internal/IPython/lib/tests/test.wav": "cba3bce8287c39fcc17d789c3bcc86df50f26227c6a5830f2609fe3538f5392e",
    "_internal/remotion_renderer/node_modules/@remotion/studio-server/web/beep.wav": "3cf5b39164b9f8282b10705ecff18d5c73d4e2efb8193a1e6e7ad8f53fc34d24",
}


def guard(path, data):
    p = Path(path)
    if (PRIVATE_FILE.fullmatch(p.name) and p.name != "cacert.pem") or p.name.startswith("_job_"):
        raise ValueError(f"Private file type: {path}")
    if p.suffix.lower() in {".sqlite", ".log", ".dsp", ".db", ".wav", ".mp4", ".srt"}:
        raise ValueError(f"Local data: {path}")
    for label, rule in RULES.items():
        if rule.search(data):
            raise ValueError(f"Review {label} in {path}")


def inspect(root, p):
    if p.is_symlink():
        raise ValueError("Symlink in distribution")
    name = p.relative_to(root).as_posix()
    data = p.read_bytes()
    if name in VENDOR_SOUNDS:
        if hashlib.sha256(data).hexdigest() != VENDOR_SOUNDS[name]:
            raise ValueError("Unexpected vendor sound file")
    elif p.suffix.lower() in {".ts", ".tsx", ".css", ".txt", ".py", ".ini", ".toml", ".json", ".yaml",
                            ".js", ".mjs", ".cjs", ".cmd", ".bat", ".ps1", ".md", ".pem", ".html"}:
        guard(name, data)
    else:
        guard(name, b"")
    return name, hashlib.sha256(data).hexdigest()


def audit(root):
    from PyInstaller.archive.readers import CArchiveReader
    pkg = CArchiveReader(str(root / "DreamerStudioPro.exe"))
    pyz = pkg.open_embedded_archive("PYZ.pyz")
    guard("app", pkg.extract("app"))
    for key in pyz.toc:
        if key.startswith(("core.", "studio", "ui_", "lyrics_", "mv_renderer")):
            guard(key, marshal.dumps(pyz.extract(key)))
    paths = sorted(p for p in root.rglob("*") if p.is_file())
    with ThreadPoolExecutor(max_workers=8) as pool:
        records = dict(pool.map(lambda p: inspect(root, p), paths))
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--zip", type=Path)
    args = parser.parse_args()
    root = args.folder.resolve()
    if args.manifest.resolve().is_relative_to(root) or (args.zip and args.zip.resolve().is_relative_to(root)):
        parser.error("Manifest and archive must be outside the package")
    records = audit(root)
    if args.manifest.exists():
        if json.loads(args.manifest.read_text("utf8")) != records:
            raise ValueError("Distribution changed since manifest was created")
    else:
        args.manifest.write_text(json.dumps(records, indent=2), "utf8")
    print("Checked files", len(records), flush=True)
    if args.zip:
        with zipfile.ZipFile(args.zip, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for name, expected in records.items():
                data = (root / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError("Distribution changed while archiving")
                z.writestr(root.name + "/" + name, data)
        with zipfile.ZipFile(args.zip) as z:
            for name, expected in records.items():
                if hashlib.sha256(z.read(root.name + "/" + name)).hexdigest() != expected:
                    raise ValueError("Archive verification failed")
        with args.zip.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        args.zip.with_suffix(".sha256").write_text(f"{digest}  {args.zip.name}\n", "ascii")
        print("Verified", digest)


if __name__ == "__main__":
    main()
