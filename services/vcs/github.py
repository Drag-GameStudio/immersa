"""GitHub for the projects: publish, push, pull, pull requests, clone, the state of the last check run.

Sign-in, in this order: the token saved in Settings → Keys; the GitHub CLI when the user is signed in there; for push / pull also the credentials Git itself has (Git for Windows keeps them).
Rules that are never broken:
  - the token is given to Git through the environment of that one process: it is never in a command line, in .git/config, in a remote address, in a log or in a message;
  - nothing is ever force-pushed and no history is rewritten; when both sides changed, a normal merge is made, and a conflict is undone and reported;
  - a repository is created private unless the user says otherwise; the chat with Claude does not go to a PUBLIC repository without an explicit yes.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from shared.winpath import which
from shared.config import env_value

KEY = "IMMERSA_GITHUB_TOKEN"
API = os.getenv("IMMERSA_GITHUB_API", "https://api.github.com").rstrip("/")
NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}")
URL_RE = re.compile(r"(?:https?://(?:[^/@\s]+@)?(?:www\.)?github\.com/|git@github\.com:|ssh://git@github\.com/)?([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?/?(?:#.*)?")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_gh: tuple[float, str] = (0.0, "")


class GitHubError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def parse_repo(text: str) -> str:
    """owner/name from an address or a short name; an error for anything else (another host, an option for git, a path)."""
    m = URL_RE.fullmatch(str(text or "").strip())
    if not m or m.group(2) in (".", "..") or m.group(2).startswith("-"):
        raise GitHubError("This is not a GitHub repository. Paste its address, for example https://github.com/owner/name")
    return f"{m.group(1)}/{m.group(2)}"


def repo_name(title: str) -> str:
    """A repository name from a project title. GitHub itself would replace every other sign with a dash."""
    n = re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9_.-]+", "-", str(title or "").strip())).strip("-.")[:100]
    return n if NAME.fullmatch(n or "") and n not in (".", "..") else "project"


def _cli_token() -> str:
    """The token of the GitHub CLI, when the user is signed in there (asked at most once in five minutes)."""
    global _gh
    if time.time() - _gh[0] < 300:
        return _gh[1]
    exe, tok = which("gh"), ""
    if exe:
        try:
            r = subprocess.run([exe, "auth", "token", "--hostname", "github.com"], capture_output=True, timeout=10, creationflags=NOWIN)
            tok = r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            tok = ""
    _gh = (time.time(), tok if re.fullmatch(r"[A-Za-z0-9_]{20,255}", tok) else "")
    return _gh[1]


def token() -> tuple[str, str]:
    """(token, where it comes from: key | cli | "")."""
    t = env_value(KEY).strip()
    if t:
        return t, "key"
    t = _cli_token()
    return (t, "cli") if t else ("", "")


def scrub(text: str, tok: str = "") -> str:
    """No secret may reach a message, whatever Git or GitHub printed."""
    t = str(text or "")
    if tok:
        t = t.replace(tok, "•••").replace(base64.b64encode(f"x-access-token:{tok}".encode()).decode(), "•••")
    t = re.sub(r"(https?://)[^/@\s]+@", r"\1", t)
    return re.sub(r"\b(gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})", "•••", t)


def git_env(tok: str) -> dict:
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"}
    e.pop(KEY, None)
    if tok:
        n = int(e.get("GIT_CONFIG_COUNT") or 0)
        e.update({"GIT_CONFIG_COUNT": str(n + 1), f"GIT_CONFIG_KEY_{n}": "http.https://github.com/.extraHeader",
                  f"GIT_CONFIG_VALUE_{n}": "Authorization: Basic " + base64.b64encode(f"x-access-token:{tok}".encode()).decode()})
    return e


async def net_git(cwd: str | Path, *args: str, tok: str = "", timeout: int = 600) -> tuple[int, str]:
    """A Git command that talks to GitHub. -> (code, clean output)."""
    exe = which("git")
    if not exe:
        raise GitHubError("Git is not installed", 501)

    def go():
        return subprocess.run([exe, "-c", "core.quotepath=off", "-c", "core.autocrlf=false", *args], cwd=cwd, env=git_env(tok), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=NOWIN)
    try:
        r = await asyncio.to_thread(go)
    except subprocess.TimeoutExpired:
        return 124, "GitHub did not answer in time"
    except OSError as e:
        return 127, str(e)
    return r.returncode, scrub((r.stdout + b"\n" + r.stderr).decode("utf-8", "replace").strip(), tok)


def explain(out: str) -> str:
    """The last words of Git as something a person can act on."""
    low = out.lower()
    for marks, text in (
        (("could not resolve host", "failed to connect", "couldn't connect", "network is unreachable", "timed out", "in time"), "No connection to GitHub. Check the internet and try again."),
        (("gh013", "push protection", "secret scanning"), "GitHub refused the push: it found a secret (a key or a password) in the code. Remove it from the files AND from the history, replace the key, then push again."),
        (("gh001", "exceeds github's file size limit", "large files detected"), "GitHub refused the push: a file is larger than 100 MB. Take it out of the project (or use Git LFS) and push again."),
        (("workflow` scope", "without `workflow` scope", "workflows` permission"), "The token may not change the files in .github/workflows. Give it the “Workflows” permission and try again."),
        (("protected branch", "gh006", "repository rule violations"), "This branch is protected on GitHub. Make a pull request instead."),
        (("authentication failed", "could not read username", "invalid username or", "401", "bad credentials"), "GitHub did not accept the sign-in. Save a valid token in Settings → Keys (it needs “Contents: read and write”)."),
        (("permission to", "403", "write access to repository not granted"), "This GitHub account may not write to the repository. Give the token access to it (“Contents: read and write”)."),
        (("repository not found", "404", "does not exist"), "The repository was not found: it does not exist, or the token has no access to it."),
        (("non-fast-forward", "fetch first", "[rejected]"), "GitHub has newer commits. Press Pull first, then push again."),
    ):
        if any(m in low for m in marks):
            return text
    return "Git: " + (" ".join(out.split())[-300:] or "unknown error")


async def api(method: str, path: str, *, json: dict | None = None, params: dict | None = None, tok: str | None = None) -> tuple[int, object]:
    t = token()[0] if tok is None else tok
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Immersa"}
    if t:
        h["Authorization"] = f"Bearer {t}"
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.request(method, API + path, json=json, params=params, headers=h)
    except httpx.HTTPError as e:
        raise GitHubError(f"No connection to GitHub ({e.__class__.__name__}). Check the internet and try again.", 503) from None
    try:
        return r.status_code, r.json() if r.content else {}
    except ValueError:
        return r.status_code, {}


def api_error(code: int, body: object, what: str) -> GitHubError:
    b = body if isinstance(body, dict) else {}
    msg = str(b.get("message") or "")
    det = "; ".join(str(e.get("message") or e.get("code") or "") if isinstance(e, dict) else str(e) for e in b.get("errors") or [])
    if code == 401:
        return GitHubError("GitHub did not accept the token: it is wrong or has expired. Save a new one in Settings → Keys.", 409)  # not 401: for the UI that means "Immersa's own PIN is wrong"
    if code in (403, 429) and "rate limit" in msg.lower():
        return GitHubError("GitHub's request limit is used up for now. Try again in some minutes.", 429)
    if code == 403:
        return GitHubError(f"The token may not {what}. Give it the permission on GitHub and try again.", 403)
    if code == 404:
        return GitHubError("Not found on GitHub: it does not exist, or the token has no access to it.", 404)
    return GitHubError(f"GitHub could not {what}: " + (scrub("; ".join(x for x in (msg, det) if x)) or f"HTTP {code}")[:300], 400 if code < 500 else 502)


async def account() -> dict:
    t, src = token()
    if not t:
        return {"signedIn": False, "source": "", "login": ""}
    code, u = await api("GET", "/user", tok=t)
    if code != 200 or not isinstance(u, dict):
        return {"signedIn": False, "source": src, "login": "", "error": str(api_error(code, u, "read the account"))}
    return {"signedIn": True, "source": src, "login": str(u.get("login") or ""), "url": str(u.get("html_url") or "")}


async def repo_info(repo: str) -> dict | None:
    """None: not visible with this sign-in."""
    code, r = await api("GET", f"/repos/{repo}")
    if code == 404:
        return None
    if code != 200 or not isinstance(r, dict):
        raise api_error(code, r, "read the repository")
    return {"private": bool(r.get("private")), "default": str(r.get("default_branch") or "main"), "url": str(r.get("html_url") or f"https://github.com/{repo}"), "archived": bool(r.get("archived")),
            "canPush": bool((r.get("permissions") or {}).get("push", True))}


async def create_repo(name: str, private: bool, description: str) -> str:
    code, r = await api("POST", "/user/repos", json={"name": name, "private": bool(private), "description": " ".join(str(description or "").split())[:300], "auto_init": False})
    if code == 422:
        raise GitHubError(f"You already have a repository named “{name}”. Choose another name, or link the existing one.", 409)
    if code != 201 or not isinstance(r, dict) or not r.get("full_name"):
        raise api_error(code, r, "create a repository")
    return str(r["full_name"])


async def last_check(repo: str, branch: str) -> dict | None:
    """The newest run of GitHub Actions on the branch."""
    code, r = await api("GET", f"/repos/{repo}/actions/runs", params={"branch": branch, "per_page": 1})
    runs = r.get("workflow_runs") if code == 200 and isinstance(r, dict) else None
    if not runs:
        return None
    x = runs[0]
    return {"name": str(x.get("name") or "checks"), "state": str(x.get("conclusion") or x.get("status") or ""), "url": str(x.get("html_url") or ""), "sha": str(x.get("head_sha") or "")[:7]}


async def pulls(repo: str) -> list[dict]:
    code, r = await api("GET", f"/repos/{repo}/pulls", params={"state": "open", "per_page": 10})
    return [{"number": x.get("number"), "title": str(x.get("title") or ""), "url": str(x.get("html_url") or ""), "head": str((x.get("head") or {}).get("ref") or "")} for x in r] if code == 200 and isinstance(r, list) else []


async def open_pr(repo: str, head: str, base: str, title: str, body: str) -> dict:
    code, r = await api("POST", f"/repos/{repo}/pulls", json={"title": title[:250], "head": head, "base": base, "body": body[:20000]})
    if code == 422 and "already exists" in str(r):
        old = next((x for x in await pulls(repo) if x["head"] == head), None)
        if old:
            return {**old, "existed": True}
    if code == 422 and "no commits between" in str(r).lower():
        raise GitHubError(f"There is nothing to propose: “{head}” has no commits that “{base}” does not have.", 409)
    if code != 201 or not isinstance(r, dict):
        raise api_error(code, r, "open a pull request")
    return {"number": r.get("number"), "title": str(r.get("title") or ""), "url": str(r.get("html_url") or ""), "head": head}
