"""What Immersa already knows about a project, kept between runs, without AI.

A normal chat with Claude is cheap because the conversation remembers: which files exist, what was changed, what was decided. Every Immersa run is a separate
Claude process (and sessions are reset when they grow), so each one used to start by exploring the repository again. This keeps a small log in the project
(`.immersa_cache/knowledge.json`): what each editing run changed (files from the file system, the first lines of Claude's own final answer) and which files
are touched most. The next run gets it in the prompt and goes straight to the right place."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

CODE_EXTS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rb", ".php", ".java", ".cs", ".kt", ".rs", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".md", ".sql")
SKIP = {"node_modules", "dist", "build", "__pycache__", "venv", "env", "target", "vendor", "coverage"}
KEEP = 14  # entries of the log
BIG = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml")


def _file(root: str) -> Path:
    return Path(root) / ".immersa_cache" / "knowledge.json"


def load(root: str | None) -> dict:
    if not root:
        return {"log": [], "hot": {}}
    try:
        d = json.loads(_file(root).read_text(encoding="utf-8"))
        return {"log": list(d.get("log") or []), "hot": dict(d.get("hot") or {})}
    except (OSError, ValueError):
        return {"log": [], "hot": {}}


def changed_since(root: str, since_ms: float, limit: int = 30) -> list[str]:
    """Project files modified after since_ms (newest first). Folders that start with '.' (.git, .immersa_cache) and dependency/build folders are skipped."""
    found: list[tuple[float, str]] = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP and not x.startswith(".")]
        for f in files:
            if not f.endswith(CODE_EXTS) or f in BIG:
                continue
            fp = os.path.join(d, f)
            try:
                m = os.path.getmtime(fp)
            except OSError:
                continue
            if m * 1000 > since_ms:
                found.append((m, os.path.relpath(fp, root).replace("\\", "/")))
    return [r for _, r in sorted(found, reverse=True)[:limit]]


def _note(result: str, width: int = 240) -> str:
    lines = [ln.strip(" -*#>\t") for ln in (result or "").splitlines() if ln.strip()]
    return " ".join(lines[:2])[:width]


def learn(root: str | None, kind: str, since_ms: float, result: str) -> None:
    """After an editing run: remember what it changed and how it described it. Never raises (memory is optional)."""
    if not root or not Path(root).is_dir():
        return
    try:
        files = changed_since(root, since_ms - 1000)
        if not files:  # nothing was written: nothing to remember
            return
        d = load(root)
        d["log"].append({"at": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "files": files[:12], "note": _note(result)})
        d["log"] = d["log"][-KEEP:]
        for f in files:
            d["hot"][f] = d["hot"].get(f, 0) + 1
        d["hot"] = dict(sorted(d["hot"].items(), key=lambda kv: -kv[1])[:40])
        p = _file(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def hint(root: str | None, limit_chars: int = 1800, entries: int = 6) -> str:
    """What earlier runs already did here, for the prompt (empty when there is nothing yet)."""
    d = load(root)
    if not d["log"]:
        return ""
    lines = []
    for e in reversed(d["log"][-entries:]):
        fs = ", ".join(e.get("files", [])[:6])
        lines.append(f"- {e.get('at', '')} {e.get('kind', '')}: {e.get('note', '')} [files: {fs}]")
    hot = [f for f, _ in sorted(d["hot"].items(), key=lambda kv: -kv[1])[:8]]
    out = ("\n\nWhat earlier work in this project already did (newest first) — you know this project: trust it, do not re-explore, go straight to the right file "
           "and open only the part you need:\n" + "\n".join(lines))
    if hot:
        out += "\nFiles changed most often: " + ", ".join(hot)
    return out[:limit_chars]
