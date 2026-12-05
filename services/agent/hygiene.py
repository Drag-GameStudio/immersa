"""Hygiene: nothing left over, ever.
Layer 1 (script, free, runs after every task and at start): finds leftovers.
Layer 2 (AI, one short tool-less call): decides which findings are real rudiments and which are kept on purpose.
Safe findings (Immersa's own leftovers) are removed automatically; everything in the user's project is removed only on his click.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from . import cleanup as CL

SKIP_DIRS = {".git", "node_modules", ".immersa_cache", ".immersa", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".idea", ".vscode"}
TEMP = re.compile(r"(\.(bak|orig|tmp|old|swp|rej)|~)$|^(\.DS_Store|Thumbs\.db|desktop\.ini|npm-debug\.log|yarn-error\.log)$", re.I)
REMOVED_META = {"addons"}  # settings of features that were removed — always safe to drop
KNOWN_META = {"logic", "devops", "prompt", "plan", "readonly", "deploy", "summary", "ctx", "imported", "hygiene", "icon", "color"}
MAX_FILES = 6000
MAX_READ = 400_000


def _id(kind: str, target: str) -> str:
    return kind + "-" + hashlib.sha1(target.encode()).hexdigest()[:8]


def _f(kind: str, title: str, target: str, detail: str = "", safe: bool = False, fix: str = "delete") -> dict:
    return {"id": _id(kind, target), "kind": kind, "title": title, "target": target, "detail": detail, "safe": safe, "fix": fix}


def _walk(root: Path):
    n = 0
    for d, dirs, files in __import__("os").walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        yield Path(d), dirs, files
        n += len(files)
        if n > MAX_FILES:
            return


def _project_files(p: dict) -> list[Path]:
    root = Path(p["workDir"])
    if not root.is_dir():
        return []
    out = []
    for d, _, files in _walk(root):
        out += [d / x for x in files]
    return out


def scan_project(p: dict, secret_names: list[str] | None = None, compose_services: set[str] | None = None) -> list[dict]:
    """Leftovers inside the user's project and its saved data. Nothing is deleted here."""
    out: list[dict] = []
    root = Path(p["workDir"])
    meta = p.get("meta") or {}
    for k in meta:
        if k not in KNOWN_META:
            out.append(_f("meta", f"Old project setting “{k}”", k, "No feature reads it any more.", safe=k in REMOVED_META, fix="drop_meta"))
    if root.is_dir() and not (meta.get("readonly")):
        for d, dirs, files in _walk(root):
            for x in files:
                if TEMP.search(x):
                    rel = (d / x).relative_to(root).as_posix()
                    out.append(_f("temp", f"Temporary file {rel}", rel, "Backup / temp file, nothing uses it."))
            for x in dirs:
                try:
                    if not any((d / x).iterdir()):
                        rel = (d / x).relative_to(root).as_posix()
                        out.append(_f("emptydir", f"Empty folder {rel}", rel, "Folder with nothing inside."))
                except OSError:
                    pass
        dep = root / ".immersa_cache" / "deploy"
        if dep.is_dir() and compose_services is not None:
            for f in dep.glob("Dockerfile.*"):
                svc = f.name.split(".", 1)[1]
                if svc not in compose_services:
                    out.append(_f("dockerfile", f"Dockerfile for a service that is gone: {f.name}", f".immersa_cache/deploy/{f.name}",
                                  "docker-compose.yml has no such service."))
    if secret_names and root.is_dir():
        blob = ""
        for f in _project_files(p):
            if f.suffix.lower() in {".py", ".js", ".jsx", ".ts", ".tsx", ".yml", ".yaml", ".json", ".env", ".example", ".md", ".toml", ".sh", ".go", ".rb", ".php", ".java", ".cs"} or f.name.startswith(".env"):
                try:
                    if f.stat().st_size < MAX_READ:
                        blob += f.read_text(encoding="utf-8", errors="ignore") + "\n"
                except OSError:
                    pass
        dep = root / ".immersa_cache" / "deploy"
        for f in (dep.glob("docker-compose*.yml") if dep.is_dir() else []):
            try:
                blob += f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                pass
        for n in secret_names:
            if n not in blob:
                out.append(_f("secret", f"Saved secret {n} is not used anywhere", n,
                              "No code, compose or .env.example mentions it. Remove it only if you are sure.", fix="delete_secret"))
    return out


def scan_immersa(project_ids: set[str]) -> list[dict]:
    """Leftovers of Immersa itself — always safe to remove."""
    out = []
    for f in CL.stale_chunks():
        out.append(_f("immersa", f"Old build file {f.name}", str(f), "No page loads it.", safe=True, fix="delete_abs"))
    for f in CL.OLD_FILES:
        if f.exists():
            out.append(_f("immersa", f"File of a removed feature: {f.name}", str(f), "Add-ons were removed.", safe=True, fix="delete_abs"))
    mem = CL.DATA / "memory"
    if mem.is_dir():
        for f in mem.glob("*.md"):
            if f.stem not in project_ids:
                out.append(_f("immersa", f"Memory of a deleted project {f.name}", str(f), "The project no longer exists.", safe=True, fix="delete_abs"))
    return out


def apply(p: dict | None, f: dict, drop_meta=None, delete_secret=None) -> str:
    """Do one fix. File paths are checked to stay inside the project (or Immersa's own data/web)."""
    fx, t = f["fix"], f["target"]
    if fx == "delete_abs":
        path = Path(t).resolve()
        if not any(str(path).startswith(str(b.resolve())) for b in (CL.DATA, CL.WEB)):
            raise ValueError("outside Immersa folders")
        path.unlink(missing_ok=True)
        return "removed"
    if fx == "delete" and p:
        root = Path(p["workDir"]).resolve()
        path = (root / t).resolve()
        if root not in path.parents:
            raise ValueError("outside the project")
        if path.is_dir():
            if any(path.iterdir()):
                raise ValueError("folder is not empty any more")
            path.rmdir()
        else:
            path.unlink(missing_ok=True)
        return "removed"
    if fx == "drop_meta" and drop_meta:
        drop_meta(t)
        return "removed"
    if fx == "delete_secret" and delete_secret:
        delete_secret(t)
        return "removed"
    raise ValueError("unknown fix")


def ai_prompt(p: dict, items: list[dict], memory: str = "") -> str:
    short = [{"id": x["id"], "kind": x["kind"], "what": x["title"], "why": x["detail"]} for x in items[:40]]
    return (f"You are the cleaner of the project “{p['title']}”. A script found possible leftovers. For each one decide: "
            "\"remove\" (a real rudiment: temp/backup file, unused thing nobody needs) or \"keep\" (it looks like leftovers but is probably on purpose or risky to remove). "
            "Do not use tools, do not read files — judge by the description only; when unsure say keep.\n"
            f"Project memory (decisions of the owner):\n{memory[:1500] or '—'}\n\nFindings:\n{json.dumps(short, ensure_ascii=False)}\n\n"
            "Answer with ONLY a JSON block:\n```json\n{\"verdicts\":[{\"id\":\"...\",\"verdict\":\"remove|keep\",\"why\":\"max 12 words, in English\"}]}\n```")


def parse_verdicts(text: str) -> dict[str, dict]:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return {}
    return {str(v["id"]): {"verdict": v.get("verdict") if v.get("verdict") in ("remove", "keep") else "keep", "why": str(v.get("why", ""))[:120]}
            for v in data.get("verdicts", []) if isinstance(v, dict) and v.get("id")}


def rule() -> str:
    """Short rule for every task that edits code — prevention at the source."""
    return ("HYGIENE: leave nothing behind. Delete files, code, settings and dependencies that your change replaces or stops using. "
            "Never leave backups (*.bak, *.old, copies like file2.py), temp or debug files, commented-out old code, or unused config. "
            "If you create a scratch file, delete it before you finish.")
