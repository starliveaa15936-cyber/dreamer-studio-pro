"""Inventory shipped metadata and executable hashes. This does not grant redistribution rights."""
import argparse
from collections import Counter
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path


def inventory(root):
    packages = []
    for meta in sorted(root.glob("*.dist-info/METADATA")):
        with meta.open("rb") as src:
            info = BytesParser().parse(src, headersonly=True)
        license_id = info.get("License-Expression") or info.get("License", "")
        if not license_id:
            license_id = next((c for c in info.get_all("Classifier", []) if c.startswith("License ::")), "")
        packages.append(dict(type="python", name=info["Name"], version=info["Version"],
                             license=str(license_id).splitlines()[0][:120] if license_id else None))
    renderer = root / "remotion_renderer"
    lock = json.loads((renderer / "package-lock.json").read_text("utf8"))
    for rel, entry in sorted(lock["packages"].items()):
        if not rel or not rel.startswith("node_modules/"):
            continue
        meta = renderer / rel / "package.json"
        if not meta.is_file():
            continue
        if not meta.resolve().is_relative_to(renderer.resolve()):
            raise ValueError("Package outside renderer")
        info = json.loads(meta.read_text("utf-8-sig"))
        packages.append(dict(type="npm", name=info.get("name"), version=info.get("version"),
                             license=info.get("license") or entry.get("license"),
                             matches_lock=info.get("version") == entry.get("version")))
    files = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in {".exe", ".ttf", ".otf", ".dll", ".pyd"} or not path.is_file():
            continue
        with path.open("rb") as f:
            files[path.relative_to(root).as_posix()] = hashlib.file_digest(f, "sha256").hexdigest()
    summary = dict(Counter(pkg["type"] for pkg in packages))
    summary.update(binary_and_font_files=len(files),
                   missing_license_metadata=sum(not pkg["license"] for pkg in packages),
                   mismatched_versions=sum(pkg.get("matches_lock") is False for pkg in packages))
    return dict(summary=summary, packages=packages, files=files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    result = inventory(args.folder / "_internal")
    if not result["summary"].get("python") or not result["summary"].get("npm"):
        raise RuntimeError("Incomplete inventory")
    print(result["summary"])
    (args.folder / "component-inventory.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
