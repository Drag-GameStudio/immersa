"""Cloudflare Pages by script (no AI): find the static frontend → build it → upload it with wrangler.
Needs Node on this PC, or Docker (then Node runs in a container)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import httpx

from . import addons as AD
from . import hosting as H

SKIP = {"node_modules", ".git", "dist", "build", "out", "venv", ".venv", "__pycache__", ".immersa_cache", "data", "projects", ".next", ".nuxt", "vendor"}
PREFER = ("frontend", "client", "web", "app", "ui", "site", "www", "front")
FRONT_DEPS = ("vite", "react-scripts", "@vue/cli-service", "astro", "parcel", "@angular/cli", "svelte", "gatsby", "next", "nuxt", "@sveltejs/kit", "webpack", "solid-js", "preact", "react", "vue")
SERVER_DEPS = ("express", "fastify", "koa", "@nestjs/core", "hapi", "@hapi/hapi")
OUT_DIRS = ("dist", "build", "out", "public", ".output/public", "docs")
WRANGLER = "wrangler@3"


class PagesError(RuntimeError):
    pass


def slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (title or "app").lower()).strip("-")[:50].strip("-")
    return s or "app"


def _pkg(d: Path) -> dict | None:
    try:
        return json.loads((d / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _next_static(d: Path) -> bool:
    for n in ("next.config.js", "next.config.mjs", "next.config.ts"):
        try:
            if re.search(r"output\s*:\s*['\"]export['\"]", (d / n).read_text(encoding="utf-8", errors="ignore")):
                return True
        except OSError:
            pass
    return False


def find_frontend(root: Path) -> dict:
    """The directory that holds a static frontend: {dir, kind: npm|static, framework, note}."""
    cands: list[tuple[int, dict]] = []

    def walk(d: Path, depth: int) -> None:
        try:
            names = sorted(x for x in d.iterdir() if x.is_dir() and x.name not in SKIP and not x.name.startswith("."))
        except OSError:
            return
        here(d, depth)
        if depth < 3:
            for x in names:
                walk(x, depth + 1)

    def here(d: Path, depth: int) -> None:
        score = 10 - depth * 2 + (6 if d.name.lower() in PREFER else 0)
        pk = _pkg(d)
        if pk:
            deps = {**(pk.get("dependencies") or {}), **(pk.get("devDependencies") or {})}
            fw = next((x for x in FRONT_DEPS if x in deps), None)
            if not fw or "build" not in (pk.get("scripts") or {}):
                return
            if any(x in deps for x in SERVER_DEPS) and fw in ("react", "vue", "svelte") and not any(x in deps for x in ("vite", "react-scripts", "@vue/cli-service", "parcel", "webpack")):
                return  # a Node server, not a frontend build
            note = ""
            if fw == "next" and not _next_static(d):
                cands.append((score - 20, {"dir": d, "kind": "npm", "framework": "next", "ssr": True}))
                return
            if fw == "nuxt":
                note = "nuxt generate"
            cands.append((score + 4, {"dir": d, "kind": "npm", "framework": fw, "note": note}))
        elif (d / "index.html").exists():
            cands.append((score, {"dir": d, "kind": "static", "framework": "static"}))

    walk(root, 0)
    if not cands:
        raise PagesError("No static frontend found in this project (a folder with a package.json that has a build script, or an index.html). "
                         "Server-rendered sites and APIs stay on your own server.")
    cands.sort(key=lambda x: -x[0])
    best = cands[0][1]
    if best.get("ssr"):
        raise PagesError("This is a Next.js app that renders on a server (SSR) — Cloudflare Pages cannot host it as static files. Keep it on your server, "
                         "or set `output: 'export'` in next.config if the site is fully static.")
    return best


def find_output(d: Path) -> Path:
    for o in OUT_DIRS:
        p = d / o
        if (p / "index.html").exists():
            return p
    for p in sorted(d.glob("dist/*/browser")):  # Angular
        if (p / "index.html").exists():
            return p
    raise PagesError("The build finished, but I could not find the built site (a folder with index.html: dist, build, out, public).")


def _node() -> tuple[str, str | None]:
    """(mode, npm path): local Node first, otherwise Docker."""
    npm = shutil.which("npm")
    if npm and shutil.which("npx"):
        return "node", npm
    if H.docker_exe():
        return "docker", None
    raise PagesError("Node.js is not installed on this PC and Docker is not available. Install Node.js (https://nodejs.org) or Docker Desktop once, then try again.")


def redact(s: str, secrets: list[str]) -> str:
    for x in secrets:
        if x:
            s = s.replace(x, "•••")
    return s


async def build(run, fe: dict, say) -> Path:
    d: Path = fe["dir"]
    if fe["kind"] == "static":
        say("build", "Building", "ok", "plain static files — nothing to build")
        return d
    pk = _pkg(d) or {}
    script = "generate" if fe.get("note") == "nuxt generate" and "generate" in (pk.get("scripts") or {}) else "build"
    mode, npm = _node()
    say("build", "Building the site", "run", f"npm {'ci' if (d / 'package-lock.json').exists() else 'install'} → npm run {script}")
    lines: list[str] = []
    on = lambda l: (lines.append(l), say("build", "Building the site", "run", "\n".join(lines[-6:])))  # noqa: E731
    install = "ci" if (d / "package-lock.json").exists() else "install"
    if mode == "node":
        code, out = await H.sh(run, [npm, install, "--no-audit", "--no-fund"], d, timeout=900, on_line=on, clean=True)
        if code != 0:
            raise PagesError("npm " + install + " failed:\n" + out[-500:])
        code, out = await H.sh(run, [npm, "run", script], d, timeout=900, on_line=on, clean=True)
    else:
        sh = f"npm {install} --no-audit --no-fund && npm run {script}"
        code, out = await H.sh(run, [H.docker_exe(), "run", "--rm", "-v", f"{d}:/app", "-w", "/app", "node:20-alpine", "sh", "-c", sh], d, timeout=1500, on_line=on)
    if code != 0:
        raise PagesError("The build failed:\n" + out[-700:])
    out_dir = find_output(d)
    say("build", "Building the site", "ok", f"built into {out_dir.relative_to(d) if out_dir != d else '.'}")
    return out_dir


async def _wrangler(run, out_dir: Path, args: list[str], env: dict, say, title: str, secrets: list[str], *, upload: bool) -> tuple[int, str]:
    mode, _ = _node()
    lines: list[str] = []
    on = lambda l: (lines.append(redact(l, secrets)), say("upload", title, "run", "\n".join(lines[-5:])))  # noqa: E731
    if mode == "node":
        return await H.sh(run, [shutil.which("npx"), "--yes", WRANGLER, *args], out_dir, env=env, timeout=900, on_line=on, clean=True)
    exe = H.docker_exe()
    cmd = [exe, "run", "--rm", "-e", "CLOUDFLARE_API_TOKEN", "-e", "CLOUDFLARE_ACCOUNT_ID", "-v", f"{out_dir}:/site", "-w", "/site", "node:20-alpine", "npx", "--yes", WRANGLER, *args]
    return await H.sh(run, cmd, out_dir, env=env, timeout=900, on_line=on)


async def deploy(run, pid: str, title: str, root: Path, api_url: str, say) -> dict:
    token = AD.cloudflare_token()
    if not token:
        raise PagesError("Connect Cloudflare first (Add-ons → Cloudflare → API token).")
    say("find", "Looking for the frontend", "run")
    fe = find_frontend(root)
    rel = fe["dir"].relative_to(root) if fe["dir"] != root else Path(".")
    say("find", "Looking for the frontend", "ok", f"{fe['framework']} in {rel}")
    out_dir = await build(run, fe, say)
    account = AD.cloudflare_account() or await AD.cf_find_account(token)
    if not account:
        raise PagesError("Could not tell which Cloudflare account to use. Create the token with “Account → Cloudflare Pages: Edit” and “Account Settings: Read”, then connect it again.")
    name = slug(title)
    if api_url and not (out_dir / "_redirects").exists():
        (out_dir / "_redirects").write_text(f"/api/*  {api_url.rstrip('/')}/api/:splat  200\n", encoding="utf-8")  # the API stays on your server
    env = {"CLOUDFLARE_API_TOKEN": token, "CLOUDFLARE_ACCOUNT_ID": account}
    secrets = [token]
    say("upload", "Uploading to Cloudflare Pages", "run", f"project {name}")
    code, out = await _wrangler(run, out_dir, ["pages", "project", "create", name, "--production-branch", "main"], env, say, "Uploading to Cloudflare Pages", secrets, upload=False)
    if code != 0 and not re.search(r"already exists|8000002|A project with this name", out, re.I):
        raise PagesError("Cloudflare would not create the Pages project:\n" + redact(out, secrets)[-500:])
    code, out = await _wrangler(run, out_dir, ["pages", "deploy", ".", "--project-name", name, "--branch", "main", "--commit-dirty=true"], env, say, "Uploading to Cloudflare Pages", secrets, upload=True)
    if code != 0:
        raise PagesError("The upload failed:\n" + redact(out, secrets)[-600:])
    m = re.findall(r"https://[a-z0-9.-]+\.pages\.dev", out)
    url = (m[-1] if m else f"https://{name}.pages.dev")
    say("upload", "Uploading to Cloudflare Pages", "ok", url)
    return {"url": f"https://{name}.pages.dev", "last": url, "name": name, "dir": str(rel), "api": bool(api_url)}
