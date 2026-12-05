"""Tidy-up at start: nothing left over from older versions.
- built web chunks no page loads any more (web/app/chunk-*.js)
- files of removed features (data/oracle/addons.json: the Add-ons store)
- memory files of projects that no longer exist
Only things Immersa itself created are touched, never user projects.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from shared.config import DATA, WEB

CHUNK = re.compile(r"chunk-[A-Za-z0-9]+\.js")
OLD_FILES = [DATA / "oracle" / "addons.json"]


def stale_chunks(web: Path = WEB, min_age: int = 300) -> list[Path]:
    """chunk files that are not reachable from any entry page/script."""
    app = web / "app"
    if not app.is_dir():
        return []
    seen: set[str] = set()
    todo = [p for p in list(web.glob("*.html")) + list(web.glob("*.js")) + list(app.glob("main*.js")) if p.is_file()]
    while todo:
        f = todo.pop()
        try:
            txt = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name in CHUNK.findall(txt):
            if name not in seen and (app / name).is_file():
                seen.add(name)
                todo.append(app / name)
    if not seen:  # no entry references anything: this is not a normal build, delete nothing
        return []
    now = time.time()
    out = []
    for f in app.glob("chunk-*.js"):
        try:
            if f.name not in seen and now - f.stat().st_mtime > min_age:
                out.append(f)
        except OSError:
            continue
    return out


def tidy_files(project_ids: set[str]) -> list[str]:
    done = []
    for f in stale_chunks():
        try:
            f.unlink()
            done.append(f"old build file {f.name}")
        except OSError:
            pass
    for f in OLD_FILES:
        if f.exists():
            try:
                f.unlink()
                done.append(f"{f.name} (Add-ons were removed)")
            except OSError:
                pass
    mem = DATA / "memory"
    if mem.is_dir() and project_ids:
        for f in mem.glob("*.md"):
            if f.stem not in project_ids:
                try:
                    f.unlink()
                    done.append(f"memory of a deleted project {f.stem}")
                except OSError:
                    pass
    return done
