"""Update check against the GitHub repository this copy was cloned from (git remote "origin", branch main).

check()  - fetches and compares: how many new changes there are and whether this copy can be updated safely.
apply()  - fast-forwards to origin/main. Nothing is lost:
           * a copy with changes in tracked files is never touched;
           * a copy managed by the installer whose history differs from GitHub (the history was rewritten) is moved to origin/main
             only after its old state is saved as the branch "immersa-backup-<date>";
           * your data (chats, keys, projects) is not in Git, so an update never touches it.
Only runs when the person presses "Update" in the app."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRANCH = "main"
NOWIN = 0x08000000 if os.name == "nt" else 0
_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"}
_cache: dict = {"at": 0.0, "data": None}
CACHE_S = 300
# changes in these files cannot take effect until the launcher window is restarted (start.bat)
LAUNCHER_FILES = {"launcher.py", "start.ps1", "start.bat", "install.ps1", "install.bat"}


def _git(*args: str, timeout: float = 25) -> tuple[int, str, str]:
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout,
                           env=_ENV, creationflags=NOWIN, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def build_sha() -> str:
    """The commit the INSTALLED program was built from (CI writes web/build-info.json into every build). Empty for a source copy / a local build."""
    import json
    from shared.config import WEB
    try:
        s = str(json.loads((WEB / "build-info.json").read_text(encoding="utf-8")).get("sha") or "").strip().lower()
    except (OSError, ValueError):
        return ""
    return s if len(s) >= 7 and all(c in "0123456789abcdef" for c in s) else ""


def build_update(cmp: dict | None, repo: str) -> dict:
    """GitHub's compare answer (build commit ... main) -> what the version badge shows. Pure: the network call is made by the caller."""
    if not isinstance(cmp, dict) or cmp.get("status") not in ("ahead", "diverged"):
        return {"update": False}
    n = int(cmp.get("ahead_by") or 0)
    if n <= 0:
        return {"update": False}
    rows = [(str(c.get("sha") or "")[:7], (str((c.get("commit") or {}).get("message") or "").splitlines() or [""])[0][:100]) for c in (cmp.get("commits") or [])[-12:]]
    commits = [{"sha": s, "title": t} for s, t in reversed(rows) if t and not t.startswith("Merge ")]  # newest first, like the git-based dialog
    return {"update": True, "latest": f"{n} new change{'s' if n != 1 else ''}", "behind": n, "commits": commits[:8],
            "url": f"https://github.com/{repo}/releases/tag/latest", "download": f"https://github.com/{repo}/releases/download/latest/Immersa-Setup.exe"}


def managed() -> bool:
    """Installed by the Immersa installer (not a developer's working copy)."""
    return (ROOT / ".immersa-install.json").exists()


def check(force: bool = False) -> dict:
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < CACHE_S:
        return _cache["data"]
    info = _check()
    _cache["at"], _cache["data"] = now, info
    return info


def _check() -> dict:
    out: dict = {"ok": False, "canUpdate": False, "behind": 0}
    if not shutil.which("git") or not (ROOT / ".git").exists():
        out["reason"] = "This copy is not a Git clone, so it cannot update itself."
        return out
    code, _, err = _git("fetch", "--quiet", "origin", BRANCH, timeout=40)
    if code:
        out["reason"] = "Could not reach GitHub (offline?): " + err[-120:]
        return out
    c1, head, _ = _git("rev-parse", "HEAD")
    c2, remote, _ = _git("rev-parse", f"origin/{BRANCH}")
    if c1 or c2:
        out["reason"] = "No history to compare with."
        return out
    _, b, _ = _git("rev-list", "--count", f"HEAD..origin/{BRANCH}")
    _, a, _ = _git("rev-list", "--count", f"origin/{BRANCH}..HEAD")
    behind, ahead = int(b or 0), int(a or 0)
    _, dirty, _ = _git("status", "--porcelain", "--untracked-files=no")
    _, log, _ = _git("log", f"HEAD..origin/{BRANCH}", "--pretty=%h%x09%s", "-n", "12")
    commits = [{"sha": l.split("\t")[0], "title": l.split("\t", 1)[1] if "\t" in l else ""} for l in log.splitlines() if l.strip()]
    mine = managed()
    reason = ""
    can = behind > 0 and not dirty and (ahead == 0 or mine)
    if behind > 0 and dirty:
        reason = "You have local changes in tracked files, so Immersa will not update this copy by itself."
    elif behind > 0 and ahead > 0 and not mine:
        reason = "This copy has its own commits that are not on GitHub (a developer copy): update it with git by hand."
    out.update({"ok": True, "behind": behind, "ahead": ahead, "dirty": bool(dirty), "canUpdate": can, "managed": mine,
                "mode": "ff" if ahead == 0 else "reset", "current": head[:7], "latest": remote[:7], "commits": commits, "reason": reason})
    return out


def apply() -> dict:
    info = check(force=True)
    if not info.get("canUpdate"):
        return {"ok": False, "error": info.get("reason") or "Nothing to update."}
    old = info["current"]
    backup = ""
    if info["mode"] == "reset":
        backup = "immersa-backup-" + time.strftime("%Y%m%d-%H%M%S")
        c, _, e = _git("branch", backup, "HEAD")
        if c:
            return {"ok": False, "error": "Could not save the current state first, so nothing was changed: " + e[-200:]}
        code, _, err = _git("reset", "--hard", f"origin/{BRANCH}", timeout=120)
    else:
        code, _, err = _git("merge", "--ff-only", f"origin/{BRANCH}", timeout=120)
    if code:
        return {"ok": False, "error": "Git could not apply the update: " + err[-300:]}
    _, new, _ = _git("rev-parse", "HEAD")
    _, names, _ = _git("diff", "--name-only", old, new)
    files = [n for n in names.splitlines() if n.strip()]
    pip = None
    if "requirements.txt" in files:
        try:
            r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt"],
                               cwd=str(ROOT), capture_output=True, text=True, timeout=600, creationflags=NOWIN)
            pip = r.returncode == 0 or (r.stderr or "")[-200:]
        except (OSError, subprocess.TimeoutExpired) as e:
            pip = str(e)[-200:]
    _cache["at"], _cache["data"] = 0.0, None
    return {"ok": True, "from": old, "to": new[:7], "files": len(files), "pip": pip, "backup": backup,
            "fullRestart": any(f in LAUNCHER_FILES for f in files)}
