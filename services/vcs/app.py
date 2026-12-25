"""vcs — контроль версий (Git): репозиторий на каждый проект, автокоммиты, история, откат."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import activity, call, publish
from shared.config import DATA
from shared.schemas import for_ai

from . import archsync as AS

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
        await snapshot_now(p, "History start", sync=False)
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


# ---------------- the architecture follows the code (archsync.py) ----------------
def _sync_file(pid: str) -> Path:
    return DATA / "archsync" / (re.sub(r"[^A-Za-z0-9_-]", "", pid)[:64] + ".json")


def load_sync(pid: str) -> dict:
    """The sync state lives in Immersa's own data folder: written into the project it would make every version look changed."""
    try:
        d = json.loads(_sync_file(pid).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_sync(pid: str, state: dict) -> None:
    f = _sync_file(pid)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


async def changed_since(cwd: str, base: str) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    """What differs between a version and the files in the folder now (new files too) and the old text of the source files. Read-only: the user's Git index is not touched."""
    from services.projects.codemap import lang_of
    _, out, _ = await git(cwd, "diff", "--name-status", "-z", "-M", base)
    ch = AS.parse_name_status(out)
    _, new, _ = await git(cwd, "ls-files", "--others", "--exclude-standard", "-z")
    known = {x[1] for x in ch}
    ch += [("A", f, "") for f in new.split("\0") if f and f not in known and not f.startswith(".immersa_cache/")]
    ch = ch[:400]
    texts: dict[str, str] = {}
    for st, path, before in ch:
        src = before or path
        if st != "A" and lang_of(src) in ("py", "js", "ts"):
            texts[src] = (await git(cwd, "show", f"{base}:{src}"))[1][:300_000]
    read, res, gone = _new_text(cwd), [], {x[1]: texts.get(x[1], "") for x in ch if x[0] == "D"}
    moved: dict[str, str] = {}
    for st, path, _b in ch:  # a file that was moved but not committed yet looks like "deleted" + "new"
        if st == "A":
            t = read(path)
            old = next((o for o, x in gone.items() if x.strip() and x == t and o not in moved.values()), None)
            if old:
                moved[path] = old
    for st, path, b in ch:
        if path in moved:
            res.append(("R", path, moved[path]))
        elif not (st == "D" and path in moved.values()):
            res.append((st, path, b))
    return res, texts


async def head(cwd: str) -> str:
    code, h, _ = await git(cwd, "rev-parse", "--verify", "-q", "HEAD")
    return h.strip() if code == 0 else ""


def _new_text(cwd: str):
    def read(rel: str) -> str:
        try:
            return (Path(cwd) / rel).read_text(encoding="utf-8", errors="replace")[:300_000]
        except OSError:
            return ""
    return read


async def sync_arch(p: dict, force: bool = False) -> tuple[dict, list[str], dict | None]:
    """Compares the code in the folder with the version the architecture was synced with. -> (project, what changed, state to store with set_sync when the version is saved).
    The state is None when there is nothing to store (switched off, no code, no architecture yet)."""
    from services.projects.codemap import lang_of
    cwd, meta = p["workDir"], p.get("meta") or {}
    st = load_sync(p["id"])
    if st.get("auto") is False and not force:
        return p, [], None
    if not (p.get("board") or {}).get("cards"):
        return p, [], None
    cm = await call("projects", "GET", f"/projects/{p['id']}/codemap", params={"force": True}, timeout=120)
    new = await asyncio.to_thread(AS.facts, p, cm, cwd)
    old, base = st.get("facts"), st.get("commit") or ""
    if not isinstance(old, dict) or not {"tech", "routes", "risks", "truncated"} <= set(old):
        return p, [], {**st, "facts": new, "changes": []}  # the first time: remember how the code looks now, the next version is compared with it
    known = bool(HASH_RE.match(base)) and (await git(cwd, "cat-file", "-e", base + "^{commit}"))[0] == 0  # after a rewritten history the old version may not exist any more
    changes, texts = await changed_since(cwd, base) if known else ([], {})
    b, lg, log = await asyncio.to_thread(AS.merge, p["board"], meta.get("logic"), old, new, changes, lang_of, lambda x: texts.get(x, ""), _new_text(cwd))
    if log:
        await call("projects", "POST", f"/projects/{p['id']}/board/apply", json=b)
        if lg != meta.get("logic"):
            await call("projects", "PUT", f"/projects/{p['id']}/meta/logic", json=lg)
        p = await project(p["id"])
    return p, log, {**st, "facts": new, "changes": log[:60]}


async def set_sync(p: dict, state: dict | None, log: list[str], commit: str) -> None:
    if state is None:
        return
    state = {**state, "commit": commit, "at": int(time.time() * 1000)}
    if not log:
        state["changes"] = load_sync(p["id"]).get("changes") or []  # keep showing the last real change
    else:
        state["changedAt"] = state["at"]
    await asyncio.to_thread(save_sync, p["id"], state)
    if log:
        await activity(p["id"], "git", "done", "architecture synced with the code: " + ", ".join(log[:6]) + (f" and {len(log) - 6} more" if len(log) > 6 else ""))


async def snapshot_now(p: dict, message: str, sync: bool = True) -> str | None:
    cwd = p["workDir"]
    log: list[str] = []
    state = None
    if sync:
        try:
            p, log, state = await sync_arch(p)
        except Exception as e:  # noqa: BLE001 — saving the user's work is more important than the picture of it
            await activity(p["id"], "git", "info", f"the architecture was not synced this time: {str(e)[:150]}")
    if log:
        message = message.rstrip() + "\n\nArchitecture synced with the code:\n" + "\n".join("  " + x for x in log[:30])
    h = await _commit_all(p, message)
    try:
        await set_sync(p, state, log, await head(cwd))
    except OSError as e:
        await activity(p["id"], "git", "info", f"the sync state was not saved: {str(e)[:150]}")
    return h


async def _commit_all(p: dict, message: str) -> str | None:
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
        await snapshot_now(p, "Autosave before restore", sync=False)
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
                   json={"role": "system", "text": f"Project restored to version {short}: {subj}"})
        p = await project(pid)  # code and architecture came back together: this pair is the new starting point, nothing is "changed"
        h = await _commit_all(p, f"Restore to {short}: {subj}")
        await rebase_sync(p)
    return {"hash": h}


async def rebase_sync(p: dict) -> None:
    """The code and the architecture belong together right now: compare the next version with this one."""
    try:
        save_sync(p["id"], {k: v for k, v in load_sync(p["id"]).items() if k != "facts"})
        _, _, state = await sync_arch(p, force=True)
        await set_sync(p, state, [], await head(p["workDir"]))
    except Exception as e:  # noqa: BLE001
        await activity(p["id"], "git", "info", f"the sync state was not saved: {str(e)[:150]}")


class SyncIn(BaseModel):
    auto: bool | None = None  # switch the automatic sync on / off
    now: bool = False         # sync at once


def sync_view(p: dict, now_head: str) -> dict:
    st = load_sync(p["id"])
    return {"auto": st.get("auto", True) is not False, "commit": (st.get("commit") or "")[:7], "at": st.get("at"), "changedAt": st.get("changedAt"), "changes": st.get("changes") or [],
            "head": now_head[:7], "fresh": bool(st.get("commit")) and st.get("commit") == now_head}


@app.get("/repos/{pid}/arch-sync")
async def arch_sync_state(pid: str):
    p = await project(pid)
    return sync_view(p, await head(p["workDir"]) if GIT and Path(p["workDir"]).exists() else "")


@app.post("/repos/{pid}/arch-sync")
async def arch_sync(pid: str, b: SyncIn):
    async with lock(pid):
        p = await project(pid)
        await ensure(p)
        if b.auto is not None:
            st = {**load_sync(pid), "auto": b.auto}
            if b.auto:
                st.pop("facts", None)  # what happened while it was off is not applied behind the user's back; "Sync now" and "Rebuild" are there for that
            save_sync(pid, st)
        log: list[str] = []
        if b.now or b.auto:
            if pid in await call("agent", "GET", "/runs"):
                raise AppError(409, "Claude is working — wait or stop it")
            if not (p.get("board") or {}).get("cards"):
                raise AppError(409, "There is no architecture yet — describe the idea or analyze the project first")
            p, log, state = await sync_arch(p, force=True)
            await set_sync(p, state, log, await head(p["workDir"]))
            p = await project(pid)
            await publish({"type": "history", "pid": pid})
    return {**sync_view(p, await head(p["workDir"])), "applied": log}


_seen_head: dict[str, str] = {}


async def follow_once() -> str | None:
    """Versions made outside Immersa (a commit in the IDE, git pull, a merge, another branch): the open project's architecture follows them as well. Nothing is committed here:
    the updated architecture goes into the next saved version. -> the project that was synced, for the tests."""
    pid = (await call("projects", "GET", "/projects")).get("current")
    if not pid or lock(pid).locked():
        return None
    p = await project(pid)
    if (p.get("meta") or {}).get("readonly") or not (Path(p["workDir"]) / ".git").exists():
        return None
    h, st = await head(p["workDir"]), load_sync(pid)
    if not h or h == st.get("commit") or _seen_head.get(pid) == h or st.get("auto") is False or not st.get("facts"):
        return None
    if pid in await call("agent", "GET", "/runs"):
        return None  # Claude is changing files right now; his version is synced when it is saved
    async with lock(pid):
        _seen_head[pid] = h  # one try per version: a project that cannot be read does not get scanned every 15 seconds
        p, log, state = await sync_arch(p)
        await set_sync(p, state, log, h)
        await publish({"type": "history", "pid": pid})
    return pid if log else None


@app.on_event("startup")
async def _follow():
    async def loop():
        while True:
            await asyncio.sleep(15)
            try:
                await follow_once()
            except Exception as e:  # noqa: BLE001 — a background helper never stops the service
                print("  arch sync:", str(e)[:200], flush=True)
    if GIT:
        app.state.follow = asyncio.get_running_loop().create_task(loop())
