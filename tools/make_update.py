"""Builds what a release publishes so the installed program can update itself without a new installer.

  python tools/make_update.py stamp --sha <commit>           writes web/build-info.json (commit, version, engine id); CI runs it BEFORE the exe is built
  python tools/make_update.py pack --out dist --sha <commit>  writes dist/Immersa-update.zip and dist/update.json

engine id = a hash of everything the exe itself is made of (Python libraries, the entry point, the PyInstaller recipe). While it is the same, an
update is only files and the app applies it by itself; when it changes, the app asks for the full installer instead.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE_FILES = ("requirements.txt", "packaging/requirements-gui.txt", "packaging/immersa_entry.py", "packaging/immersa_gui.py", "packaging/immersa.spec")
PAYLOAD_DIRS = ("services", "shared", "tools", "web")
PAYLOAD_FILES = ("launcher.py", "VERSION")
SKIP_DIRS = {"__pycache__", "node_modules", ".git", ".pytest_cache"}
SKIP_SUFFIX = (".pyc", ".pyo", ".log")


def read_version(root: Path = ROOT) -> str:
    return (root / "VERSION").read_text(encoding="utf-8").strip()


def engine_id(root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for rel in ENGINE_FILES:
        p = root / rel
        h.update(rel.encode())
        if p.is_file():
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))  # the same id on Windows and Linux checkouts
    return h.hexdigest()[:16]


def stamp(sha: str, root: Path = ROOT) -> dict:
    info = {"sha": sha, "version": read_version(root), "engine": engine_id(root), "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (root / "web" / "build-info.json").write_text(json.dumps(info), encoding="utf-8")
    return info


def _files(root: Path):
    for d in PAYLOAD_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS) and not p.name.endswith(SKIP_SUFFIX):
                yield p
    for f in PAYLOAD_FILES:
        if (root / f).is_file():
            yield root / f


def pack(out: Path, sha: str, root: Path = ROOT, notes: str = "") -> dict:
    out.mkdir(parents=True, exist_ok=True)
    info = stamp(sha, root) if not (root / "web" / "build-info.json").is_file() else json.loads((root / "web" / "build-info.json").read_text(encoding="utf-8"))
    if info.get("sha") != sha:
        info = stamp(sha, root)
    zp = out / "Immersa-update.zip"
    n = 0
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in _files(root):
            z.write(p, p.relative_to(root).as_posix())
            n += 1
        z.writestr("manifest.json", json.dumps({**info, "files": n}, indent=1))
    h = hashlib.sha256(zp.read_bytes()).hexdigest()
    meta = {"version": info["version"], "sha": sha, "engine": info["engine"], "asset": zp.name, "sha256": h, "size": zp.stat().st_size,
            "builtAt": info["builtAt"], "notes": notes}
    (out / "update.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("stamp", "pack"))
    ap.add_argument("--sha", default="local")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--notes", default="")
    a = ap.parse_args(argv)
    if a.cmd == "stamp":
        print(json.dumps(stamp(a.sha)))
    else:
        m = pack(Path(a.out), a.sha, notes=a.notes)
        print(f"{m['asset']}: {m['size'] / 1e6:.1f} MB, version {m['version']}, engine {m['engine']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
