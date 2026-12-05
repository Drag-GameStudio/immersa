"""vcs — контроль версий (Git): репозиторий на каждый проект, автокоммиты, история, откат."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import activity, call, publish
from shared.schemas import for_ai

app = make_app("vcs")
GIT = shutil.which("git")
GITIGNORE = "\n".join(["node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc", ".env", ".env.*", "!.env.example",
                       "dist/", "build/", ".next/", ".cache/", "*.log", ".DS_Store", "Thumbs.db"]) + "\n"
_locks: dict[str, asyncio.Lock] = {}
HASH_RE = re.compile(r"^[0-9a-f]{4,40}$", re.I)


def lock(pid: str) -> asyncio.Lock:
    return _locks.setdefault(pid, asyncio.Lock())


def _git(cwd: str, args: list[str], inp: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([GIT, "-c", "core.quotepath=off", "-c", "core.autocrlf=false", *args], cwd=cwd,
                          input=(inp or "").encode("utf-8"), capture_output=True, timeout=120)


async def git(cwd: str, *args: str, inp: str | None = None) -> tuple[int, str, str]:
    r = await asyncio.to_thread(_git, cwd, list(args), inp)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


async def project(pid: str) -> dict:
    return await call("projects", "GET", f"/projects/{pid}", params={"chat": 0})


async def ensure(p: dict) -> str:
    if not GIT:
        raise AppError(501, "Git is not installed")
    if (p.get("meta") or {}).get("readonly"):
        raise AppError(409, "The project is read-only — Immersa does not write to its Git")
    cwd = p["workDir"]
    if not Path(cwd).exists():
        raise AppError(409, f"Project folder not found: {cwd}")
    if not (Path(cwd) / ".git").exists():
        await git(cwd, "init", "-q")
        await git(cwd, "config", "user.name", "Immersa")
        await git(cwd, "config", "user.email", "immersa@localhost")
        gi = Path(cwd) / ".gitignore"
        if not gi.exists():
            gi.write_text(GITIGNORE, encoding="utf-8")
        await snapshot_now(p, "History start")
    return cwd


def write_architecture(p: dict) -> None:
    d = Path(p["workDir"]) / ".immersa_cache"
    d.mkdir(parents=True, exist_ok=True)
    (d / "architecture.json").write_text(json.dumps({"title": p["title"], **for_ai(p["board"]),
                                                     "activeSetup": p["board"].get("activeSetup", "mid")},
                                                    ensure_ascii=False, indent=2), encoding="utf-8")


async def _keep_secrets_out(p: dict) -> None:
    """A stored API key must never reach the history (and so GitHub): a staged file that contains one is left out and the user is told."""
    from services.agent import secrets_store as SS
    cwd = p["workDir"]
    _, names, _ = await git(cwd, "diff", "--cached", "--name-only", "-z")
    files = [x for x in names.split("\0") if x]
    bad = await asyncio.to_thread(SS.leaks, cwd, files)
    if not bad:
        return
    for rel in bad:
        await git(cwd, "reset", "-q", "--", rel)
    lines = "; ".join(f"{f} ({', '.join(k)})" for f, k in list(bad.items())[:5])
    await activity(p["id"], "git", "info", f"⚠ a secret is written inside: {lines} — kept out of the saved version")
    try:
        await call("projects", "POST", f"/projects/{p['id']}/messages",
                   json={"role": "system", "text": f"⚠ A stored secret is written inside {lines}. I left that file out of the saved version so the key does not reach Git/GitHub. "
                                                   "Replace the value in the code with an environment variable (the name is already in the deploy .env)."})
    except Exception:  # noqa: BLE001
        pass


async def snapshot_now(p: dict, message: str) -> str | None:
    cwd = p["workDir"]
    write_architecture(p)
    await git(cwd, "add", "-A")
    await _keep_secrets_out(p)
    _, st, _ = await git(cwd, "status", "--porcelain")
    if not st.strip():
        return None
    code, _, err = await git(cwd, "commit", "-q", "-F", "-", inp=message[:2000])
    if code != 0:
        print("  git commit:", err.strip(), flush=True)
        return None
    _, h, _ = await git(cwd, "rev-parse", "--short", "HEAD")
    h = h.strip()
    await activity(p["id"], "git", "done", f"version {h}: {message.splitlines()[0][:120]}")
    await publish({"type": "history", "pid": p["id"]})
    return h


@app.get("/health/git")
async def health_git():
    return {"git": bool(GIT)}


@app.post("/repos/{pid}/ensure")
async def ensure_repo(pid: str):
    async with lock(pid):
        await ensure(await project(pid))
    return {"ok": True}


class CommitIn(BaseModel):
    message: str = "Saved manually"


@app.post("/repos/{pid}/commit")
async def commit(pid: str, b: CommitIn):
    async with lock(pid):
        p = await project(pid)
        await ensure(p)
        h = await snapshot_now(p, b.message.strip() or "Saved manually")
    return {"hash": h, "nothing": not h}


@app.get("/repos/{pid}/history")
async def history(pid: str):
    if not GIT:
        return {"available": False, "commits": []}
    p = await project(pid)
    if not Path(p["workDir"]).exists():
        return {"available": True, "commits": [], "missing": True}
    async with lock(pid):
        await ensure(p)
        _, out, _ = await git(p["workDir"], "log", "-n", "150", "--pretty=format:@@%H|%h|%ct|%s", "--shortstat")
    commits = []
    for chunk in filter(None, out.split("@@")):
        head, *rest = chunk.split("\n")
        parts = head.split("|")
        if len(parts) < 4:
            continue
        stat = " ".join(rest)

        def n(rx: str) -> int:
            m = re.search(rx, stat)
            return int(m.group(1)) if m else 0
        commits.append({"hash": parts[0], "short": parts[1], "ts": int(parts[2]) * 1000, "subject": "|".join(parts[3:]),
                        "files": n(r"(\d+) files? changed"), "plus": n(r"(\d+) insertion"), "minus": n(r"(\d+) deletion")})
    return {"available": True, "commits": commits}


@app.get("/repos/{pid}/show")
async def show(pid: str, hash: str):
    if not HASH_RE.match(hash):
        raise AppError(400, "Invalid version")
    p = await project(pid)
    _, out, err = await git(p["workDir"], "show", "--stat", "--format=%h  %ci%n%n%B", hash)
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse((out or err)[:20000])


class RestoreIn(BaseModel):
    hash: str


@app.post("/repos/{pid}/restore")
async def restore(pid: str, b: RestoreIn):
    if not HASH_RE.match(b.hash):
        raise AppError(400, "Invalid version")
    runs = await call("agent", "GET", "/runs")
    if pid in runs:
        raise AppError(409, "Claude is working — wait or stop it")
    async with lock(pid):
        p = await project(pid)
        cwd = await ensure(p)
        await snapshot_now(p, "Autosave before restore")
        _, info, _ = await git(cwd, "log", "-1", "--pretty=format:%h|%s", b.hash)
        short, _, subj = info.partition("|")
        code, _, err = await git(cwd, "restore", f"--source={b.hash}", "--staged", "--worktree", "--", ".")
        if code != 0:
            raise AppError(400, "git: " + err.strip())
        arch = Path(cwd) / ".immersa_cache" / "architecture.json"
        if arch.exists():
            try:
                await call("projects", "POST", f"/projects/{pid}/board/apply", json=json.loads(arch.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass
        await call("projects", "POST", f"/projects/{pid}/messages",
                   json={"role": "system", "text": f"⏪ Project restored to version {short}: {subj}"})
        h = await snapshot_now(await project(pid), f"Restore to {short}: {subj}")
    return {"hash": h}
