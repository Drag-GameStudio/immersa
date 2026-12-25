"""Hygiene: nothing left over, ever.
Layer 1 (script, free, runs after every task and at start): finds leftovers.
Layer 2 (AI, one short tool-less call): decides which findings are real rudiments and which are kept on purpose.
It works by itself after every task. Immersa's own leftovers are removed; what the AI calls a rudiment inside the user's project is MOVED to the project's trash (.immersa_cache/trash, kept
for 30 days) and can be restored from the chat with one click. Saved secrets are never touched: DevOps -> Secrets only says that nothing uses them.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from . import cleanup as CL

SKIP_DIRS = {".git", "node_modules", ".immersa_cache", ".immersa", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".idea", ".vscode"}
TEMP = re.compile(r"(\.(bak|orig|tmp|old|swp|rej)|~)$|^(\.DS_Store|Thumbs\.db|desktop\.ini|npm-debug\.log|yarn-error\.log)$", re.I)
REMOVED_META = {"addons"}  # settings of features that were removed — always safe to drop
KNOWN_META = {"sessions", "codeTests", "logic", "devops", "prompt", "plan", "readonly", "deploy", "summary", "ctx", "imported", "hygiene", "icon", "color"}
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
                              "No code, compose or .env.example mentions it.", fix="none"))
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


AUTO_KINDS = ("temp", "emptydir", "dockerfile")  # what may leave the project without a question: always reversible
TRASH_DAYS = 30


def _trash(root: Path) -> Path:
    d = root / ".immersa_cache" / "trash"
    d.mkdir(parents=True, exist_ok=True)
    (d / ".gitignore").write_text("*\n", encoding="utf-8")
    return d


def to_trash(p: dict, items: list[dict]) -> dict:
    """Moves files into the trash of the project. -> {"id", "items": [finding], "failed": [...]}; the id restores them. A folder is removed only when it is (still) empty."""
    root = Path(p["workDir"]).resolve()
    base = _trash(root)
    tid = time.strftime("%Y%m%d-%H%M%S")
    k = 2
    while (base / tid).exists():
        tid, k = f"{tid.split('_')[0]}_{k}", k + 1
    done, failed = [], []
    for f in items:
        src = root / f["target"]
        try:
            if f["kind"] not in AUTO_KINDS or src.is_symlink() or root not in src.resolve().parents:
                raise ValueError("outside the project")
            if src.is_dir():
                src.rmdir()
            elif src.is_file():
                dst = base / tid / "files" / f["target"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
            else:
                continue
            done.append(f)
        except (OSError, ValueError) as e:
            failed.append(f"{f['title']}: {e}")
    if done:
        (base / tid).mkdir(exist_ok=True)
        (base / tid / "items.json").write_text(json.dumps([{k_: x[k_] for k_ in ("id", "kind", "title", "target")} for x in done], ensure_ascii=False), encoding="utf-8")
    return {"id": tid if done else "", "items": done, "failed": failed}


def restore(p: dict, tid: str) -> tuple[list[dict], list[str]]:
    """Puts everything of one cleaning back. A file that exists again is not overwritten. -> (restored, problems)."""
    root = Path(p["workDir"]).resolve()
    if not re.fullmatch(r"\d{8}-\d{6}(_\d+)?", tid or ""):
        raise ValueError("unknown cleaning")
    d = root / ".immersa_cache" / "trash" / tid
    try:
        items = json.loads((d / "items.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("it is not in the trash any more (it is kept for 30 days)") from None
    back, bad = [], []
    for f in items:
        dst, src = (root / str(f["target"])), d / "files" / str(f["target"])
        if root not in dst.resolve().parents:
            bad.append(f"{f['title']}: outside the project")
        elif f["kind"] == "emptydir":
            dst.mkdir(parents=True, exist_ok=True)
            back.append(f)
        elif dst.exists():
            bad.append(f"{f['target']} exists again and was not overwritten")
        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            back.append(f)
    if not bad:
        shutil.rmtree(d, ignore_errors=True)
    return back, bad


def empty_trash(p: dict) -> int:
    """Cleanings older than 30 days are gone for good."""
    d, n = Path(p["workDir"]) / ".immersa_cache" / "trash", 0
    for x in d.iterdir() if d.is_dir() else ():
        if re.fullmatch(r"\d{8}-\d{6}(_\d+)?", x.name) and time.time() - x.stat().st_mtime > TRASH_DAYS * 86400:
            shutil.rmtree(x, ignore_errors=True)
            n += 1
    return n


def apply(p: dict | None, f: dict, drop_meta=None) -> str:
    """Do one fix. File paths are checked to stay inside the project (or Immersa's own data/web)."""
    fx, t = f["fix"], f["target"]
    if fx == "delete_abs":
        path = Path(t).resolve()
        if not any(str(path).startswith(str(b.resolve())) for b in (CL.DATA, CL.WEB)):
            raise ValueError("outside Immersa folders")
        path.unlink(missing_ok=True)
        return "removed"
    if fx == "drop_meta" and drop_meta:
        drop_meta(t)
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
