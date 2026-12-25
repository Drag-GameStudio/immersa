"""Is a folder (or a file) a compiled program rather than source code? A quick look, for the Import dialog and before the real analysis (services/agent/rev)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .kinds import MANIFESTS

BIN_EXT = {".exe", ".dll", ".so", ".dylib", ".jar", ".war", ".apk", ".dex", ".asar", ".pyd", ".node", ".ocx", ".sys", ".elf"}
START_EXT = {".exe", ".jar", ".war", ".apk"}
# programs that stand next to the main one and are not it
HELPER = re.compile(r"unins\d*|uninst|setup|install|updat|crash|report|helper|redist|vc_?redist|dxsetup|elevat|launcher_?stub|notification|squirrel|cefsub|webengineprocess|createdump|7z[ar]?\b|ffmpeg|ffprobe|aria2c|wget|curl", re.I)


def magic(path: Path | str) -> str:
    """pe / elf / macho / zip / dex / asar / "" by the first bytes: a file name proves nothing."""
    try:
        with open(path, "rb") as f:
            h = f.read(16)
    except OSError:
        return ""
    if h[:2] == b"MZ":
        return "pe"
    if h[:4] == b"\x7fELF":
        return "elf"
    if h[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe") and not str(path).endswith(".class"):
        return "macho"
    if h[:4] == b"PK\x03\x04":
        return "zip"
    if h[:4] == b"dex\n":
        return "dex"
    if h[:4] == b"\x04\x00\x00\x00" and str(path).lower().endswith(".asar"):
        return "asar"
    return ""


def pick_main(files: list[dict], folder: str = "") -> dict | None:
    """The program itself among {path, size}: named like its folder, near the top, not a helper, big."""
    want = re.sub(r"[^a-z0-9]", "", folder.lower())

    def score(f: dict) -> tuple:
        name = f["path"].rsplit("/", 1)[-1]
        stem = re.sub(r"[^a-z0-9]", "", os.path.splitext(name)[0].lower())
        return (not HELPER.search(name), bool(want) and bool(stem) and (stem in want or want in stem), -f["path"].count("/"), f["size"])
    return max(files, key=score) if files else None


def look(path: Path | str, limit: int = 4000) -> dict:
    """{"compiled", "main", "binaries", "reason"}. A project with its own manifest (package.json, pyproject.toml...) or a .git folder is source code, even with an .exe inside."""
    p = Path(path)
    no = {"compiled": False, "main": "", "binaries": 0, "reason": ""}
    if p.is_file():
        m = magic(p)
        return {"compiled": True, "main": p.name, "binaries": 1, "reason": "a compiled file"} if m and (m != "zip" or p.suffix.lower() in BIN_EXT) else no
    if not p.is_dir() or (p / ".git").exists() or any((p / m).is_file() for m in MANIFESTS):
        return no
    starts, n, seen = [], 0, 0
    for dp, dns, fns in os.walk(p):
        rel = os.path.relpath(dp, p).replace("\\", "/")
        rel = "" if rel == "." else rel + "/"
        if rel.count("/") >= 4:
            dns[:] = []
        dns[:] = sorted(d for d in dns if d not in (".git", "node_modules"))
        for fn in sorted(fns):
            seen += 1
            ext = os.path.splitext(fn)[1].lower()
            full = os.path.join(dp, fn)
            if ext in BIN_EXT or (not ext and rel.count("/") <= 1 and magic(full) in ("elf", "macho")):
                n += 1
                if rel.count("/") <= 2 and (ext in START_EXT or not ext) and magic(full):
                    try:
                        starts.append({"path": rel + fn, "size": os.path.getsize(full)})
                    except OSError:
                        continue
        if seen > limit:
            break
    main = pick_main(starts, p.name)
    return {"compiled": True, "main": main["path"], "binaries": n, "reason": f"{main['path']} and {n - 1} more compiled files" if n > 1 else main["path"]} if main else no
