"""A map of the code without AI: the symbols (functions, classes, routes) of the files that matter for a request, with line numbers.

Claude then opens a file only for the part it needs (Read with offset/limit) instead of reading whole files to find where something is. Regular expressions, no model, cached by file time."""
from __future__ import annotations

import os
import re
from pathlib import Path

MAX_FILE = 400_000  # bytes; bigger files are generated or data
_PY = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+(\w+)|^\s*@\w+\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)", re.I)
_JS = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s*\*?\s*(\w+)|class\s+(\w+)|const\s+(\w+)\s*=\s*(?:async\s*)?(?:\(|function))"
                 r"|^\s*(?:app|router|api)\.(get|post|put|delete|patch)\(\s*[\"'`]([^\"'`]+)", re.I)
_GO = re.compile(r"^func\s+(?:\([^)]*\)\s*)?(\w+)|^type\s+(\w+)\s+(?:struct|interface)")
_CACHE: dict[str, tuple[float, list[str]]] = {}


def outline(path: str, per_file: int = 14) -> list[str]:
    """['L12 GET /users', 'L20 def list_users', ...] for one file ([] for anything that is not a known source file)."""
    ext = os.path.splitext(path)[1].lower()
    rx = _PY if ext == ".py" else _JS if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs") else _GO if ext == ".go" else None
    if rx is None:
        return []
    try:
        st = os.stat(path)
    except OSError:
        return []
    if st.st_size > MAX_FILE:
        return []
    hit = _CACHE.get(path)
    if hit and hit[0] == st.st_mtime:
        return hit[1][:per_file]
    out: list[str] = []
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for n, line in enumerate(f, 1):
                m = rx.match(line)
                if not m:
                    continue
                g = m.groups()
                if rx is _PY:
                    out.append(f"L{n} {g[1].upper()} {g[2]}" if g[1] else f"L{n} {'class' if line.lstrip().startswith('class') else 'def'} {g[0]}")
                elif rx is _JS:
                    out.append(f"L{n} {g[3].upper()} {g[4]}" if g[3] else f"L{n} {g[0] or g[1] or g[2]}")
                else:
                    out.append(f"L{n} {g[0] or g[1]}")
    except OSError:
        return []
    _CACHE[path] = (st.st_mtime, out)
    return out[:per_file]


def hint(root: str | None, files: list[str], limit_chars: int = 3500, per_file: int = 14) -> str:
    """The outline of the given project files (relative paths), as a short text for the prompt."""
    if not root or not files:
        return ""
    lines, used = [], 0
    for rel in files[:10]:
        syms = outline(str(Path(root) / rel), per_file)
        if not syms:
            continue
        row = f"- {rel}: " + " · ".join(syms)
        if used + len(row) > limit_chars:
            break
        lines.append(row)
        used += len(row)
    if not lines:
        return ""
    return ("\n\nMap of the files that most likely matter (symbol with line number): open a file only for the part you need, with Read offset/limit, "
            "instead of reading it whole:\n" + "\n".join(lines))
