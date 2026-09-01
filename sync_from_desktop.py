from __future__ import annotations

import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
MANIFEST=HERE/"release_manifest.json"


def find_root(path: Path) -> Path:
    if (path/"app.py").exists():
        return path
    roots=[p for p in path.iterdir() if p.is_dir() and (p/"app.py").exists()]
    if len(roots)==1:
        return roots[0]
    raise RuntimeError("Could not identify the Desktop Swing Score Pro release folder.")


def main():
    if len(sys.argv)<2:
        raise SystemExit("Usage: python sync_from_desktop.py <desktop release folder or ZIP> [desktop version]")

    src=Path(sys.argv[1].strip('"')).expanduser().resolve()
    if not src.exists():
        raise RuntimeError(f"Release not found: {src}")

    manifest=json.loads(MANIFEST.read_text(encoding="utf-8"))
    files=list(manifest.get("shared_core_files",[]))
    temp=None
    try:
        if src.is_file() and src.suffix.lower()==".zip":
            temp=Path(tempfile.mkdtemp(prefix="ssp_mobile_sync_"))
            with zipfile.ZipFile(src,"r") as z:
                z.extractall(temp)
            desktop=find_root(temp)
        else:
            desktop=find_root(src)

        missing=[name for name in files if not (desktop/name).exists()]
        if missing:
            raise RuntimeError(f"Desktop release is missing shared core files: {missing}")

        backup=HERE/"_core_backup"
        backup.mkdir(exist_ok=True)
        for name in files:
            current=HERE/name
            if current.exists():
                shutil.copy2(current,backup/name)
            shutil.copy2(desktop/name,HERE/name)

        if len(sys.argv)>=3:
            manifest["desktop_core_version"]=sys.argv[2]
        MANIFEST.write_text(json.dumps(manifest,indent=2),encoding="utf-8")

        print(f"Synced {len(files)} shared core modules from: {desktop}")
        print("Mobile-specific files were left untouched:")
        print("  server.py, web/, Dockerfile, render.yaml, PWA settings/storage")
        print("Run the mobile test suite before deploying.")
    finally:
        if temp:
            shutil.rmtree(temp,ignore_errors=True)


if __name__=="__main__":
    main()
