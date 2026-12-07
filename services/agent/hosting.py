"""DevOps = поднять контейнеры. Бесплатно, без аккаунтов, без карты.

1. Claude (sonnet) только пишет Dockerfile'ы и docker-compose.yml в папке проекта .immersa_cache/deploy (код проекта не трогаем).
2. Само приложение (не Claude) запускает Docker Desktop, делает `docker compose up -d --build` и проверяет, что сайт отвечает.
   Не поднялось — логи уходят Claude, он чинит файлы, ещё попытка (до 3 раз).
3. Публичная ссылка — Cloudflare Quick Tunnel (trycloudflare.com): аккаунт не нужен, программа cloudflared
   скачивается сама. Ссылка живёт, пока работает ПК; после перезагрузки — «Поднять» ещё раз (ссылка будет новой).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx

from shared.config import DATA, IS_WIN

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BIN = DATA / "bin"
TUNNEL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CF_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/" + (
    "cloudflared-windows-amd64.exe" if IS_WIN else "cloudflared-linux-amd64")
DOCKER_DESKTOP = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe"]
WRITE_TOOLS = ["Read", "Glob", "Grep", "LS", "Write", "Edit", "MultiEdit", "TodoWrite"]  # Claude только пишет файлы


GITIGNORE = ".env\nsecrets.json\nuser-secrets.json\ntunnel.log\ntunnel.pid\n"


def deploy_dir(p: dict) -> Path:
    """Всё для запуска — в папке самого проекта, в .immersa_cache/deploy. Код проекта не трогаем, внутри VR Stack Builder ничего не создаём."""
    from shared import projcache as PC
    PC.ensure(p["workDir"])
    w = PC.cache_dir(p["workDir"]) / "deploy"
    w.mkdir(parents=True, exist_ok=True)
    gi = w / ".gitignore"
    if not gi.exists():
        gi.write_text(GITIGNORE, encoding="utf-8")  # секреты не уходят в историю версий
    return w


PINNED: dict[str, str] = {}  # pid -> compose name pinned in the project folder (see volumes.py): survives a changed project id


def derive_name(pid: str) -> str:
    return "vrsb-" + re.sub(r"[^a-z0-9-]", "", pid.lower())[-40:]


def project_name(pid: str) -> str:
    """Docker compose project name = prefix of the data volumes. Pinned per folder so a new project id never means a new empty database."""
    return PINNED.get(pid) or derive_name(pid)


# ---------------- Claude пишет файлы ----------------
def compose_prompt(p: dict, w: Path, report: str = "", target: str = "") -> str:
    """DevOps prompt. Lessons learned: compound Bash commands get blocked, ARM and 1 GB on Oracle, a single published port,
    no TLS inside the project, relative API URLs, named volumes, secrets via __GEN__."""
    cards = ", ".join(f"{c['id']} ({c['name']})" for c in p["board"]["cards"])
    again = f"""
THE PREVIOUS ATTEMPT FAILED IMMERSA'S FINAL CHECK:
```
{report[-6000:]}
```
Start with `immersa-devops logs`, find the cause, fix it and get `immersa-devops test` green.
""" if report else ""
    return f"""[Immersa · DevOps] Reply in English, briefly. You are the DevOps engineer.
Task: run the project “{p['title']}” in containers and get the test green. Components: {cards}
Target: {target}
Current folder: {w} — this is .immersa_cache/deploy inside the project. The project code is in the project root (../..): read it, do NOT change it.
You may only write in this folder. The tool does everything else.
{again}
TOOL — the `immersa-devops` command (Bash). Rule: ONE command per call — no &&, ;, |, redirects or env vars before the command.
  immersa-devops info     — where it deploys, port, memory
  immersa-devops config   — validate docker-compose.yml
  immersa-devops up       — build and start (can take 10–30 minutes — that is normal, just wait)
  immersa-devops ps | logs [service] [--tail N] | restart <service> | exec <service> <command> | http <path> | graph | down
  immersa-devops test     — full check: containers and health, HTTP via checks.json, errors in logs, memory
Never run docker or docker compose directly — only through immersa-devops.

ORDER
1. Study the code (../..): services, ports, env vars, build and run commands, migrations, how the frontend reaches the API.
2. Write the files (below). 3. immersa-devops config → up → test. 4. Until test is green: logs → fix the files → up → test (up to 6 rounds).
5. Update the “## Notes” section in DEVOPS.md (do not touch the block between <!-- AUTO:START --> and <!-- AUTO:END -->).

FILES (all in the current folder)
- Dockerfile.<service>; in compose: build: {{context: ../.., dockerfile: .immersa_cache/deploy/Dockerfile.<service>}}.
  Next to it Dockerfile.<service>.dockerignore: exclude .immersa_cache, .git, node_modules, .venv, .env*, tests, junk.
  Multi-stage builds, small images, non-root user when easy.
- docker-compose.yml:
  • EXACTLY ONE published port: the entry service gets ports: ["${{VRSB_PORT:-18080}}:<container port>"], no other service has ports;
  • if several services face the outside (frontend + API, etc.), the entry service is caddy:2-alpine with a Caddyfile that listens
    ONLY on plain http :80 (site address `:80 {{ … }}`, no TLS, no domains): /api/* → api, everything else → web;
  • the frontend calls the API by a RELATIVE path (/api): the site address is not known in advance. For Next.js/Vite, NEXT_PUBLIC_*/VITE_*
    variables are baked in at build time — pass them as build args (empty or "/api"), do not change the code;
  • everything the project needs lives inside compose and is free: postgres, redis, minio, mailpit instead of paid clouds; turn off heavy
    optional parts (multi-GB ML models, separate embedders) via env vars if the site works without them;
  • healthchecks for databases and the API, depends_on with condition: service_healthy, restart: unless-stopped;
  • data only in named volumes (volumes:), no host folders; migrations run on API start or as a one-off job;
  • NEVER delete, rename or recreate data volumes, never set a top-level `name:` in docker-compose.yml and never run `docker volume rm`/`down -v`:
    Immersa pins the compose project name (it is the volume prefix) so the database survives; `immersa-devops volumes` shows what exists;
  • never expose admin UIs (mailpit UI, minio console, pgadmin).
- .env — ALL variables with working values; write secrets (passwords, JWT, keys) as __GEN__ — they are replaced with random values and
  remembered. Internal addresses use service names (postgres:5432). No secrets in Dockerfiles or compose.
- checks.json — what to check after start: {{"health":"/","checks":[{{"name":"API","path":"/api/health","expect":200}}]}}
  (home page + API health + 1–3 important GET endpoints that work without sign-in).
- DEVOPS.md — the “## Notes” section: how the deployment works, what had to be worked around and why, variables, known issues.

TARGET SPECIFICS
- Image architecture must match the target (on ARM only images with linux/arm64, no amd64-only binaries).
- If memory is small (1 GB): no extra services, NODE_OPTIONS=--max-old-space-size=512 for Node builds, no dev modes,
  production builds, one worker (uvicorn/gunicorn --workers 1).
- Ports 80/443 and HTTPS on the server, and the public link on the PC, are handled by Immersa — you do not configure them.

ANSWER: 2–4 sentences (what is running, what was turned off and why) and the block:
```deploy-json
{{"entry":"caddy","entryPort":80,"health":"/","services":[{{"name":"api","card":"card id","port":8000}}],"notes":["…"]}}
```"""


def fill_secrets(w: Path) -> None:
    """__GEN__ → случайный секрет. Значения запоминаются (secrets.json), иначе после пересборки база не пустит со старым паролем."""
    f, store = w / ".env", w / "secrets.json"
    from . import secrets_store as SS  # the values the user typed in always win over generated and placeholder ones
    SS.apply(w)
    if not f.exists():
        return
    try:
        saved = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    out = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        k = line.split("=", 1)[0].strip()
        if "__GEN__" in line:
            if k not in saved:
                saved[k] = secrets.token_urlsafe(24).replace("-", "x").replace("_", "y")
            line = line.replace("__GEN__", saved[k])
        out.append(line)
    f.write_text("\n".join(out) + "\n", encoding="utf-8")
    store.write_text(json.dumps(saved), encoding="utf-8")


def free_port(start: int = 18080) -> int:
    for port in range(start, start + 200):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free port")


# ---------------- команды ----------------
def _env(extra: dict | None = None, clean: bool = False) -> dict:
    e = {**os.environ, "NO_COLOR": "1", "DOCKER_CLI_HINTS": "false", "COMPOSE_PROGRESS": "plain", **(extra or {})}
    if clean:  # чужим программам на Python наш PYTHONPATH мешает: у нас своя папка services
        e.pop("PYTHONPATH", None)
    return e


async def sh(run, args: list[str], cwd: Path, *, env: dict | None = None, timeout: float = 1200, on_line=None,
             clean: bool = False, keep: int = 400) -> tuple[int, str]:
    """Запуск команды с построчным выводом. Процесс кладётся в run.proc — кнопка «Стоп» его убьёт."""
    def go() -> tuple[int, str]:
        proc = subprocess.Popen(args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_env(env, clean),
                                creationflags=NOWIN, text=True, encoding="utf-8", errors="replace")
        if run is not None:
            run.proc = proc
        tail: list[str] = []
        t0 = time.time()
        killer = threading.Timer(timeout, lambda: proc.poll() is None and proc.kill())  # сторож: убьёт даже «молчащий» процесс
        killer.daemon = True
        killer.start()
        try:
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    tail.append(line)
                    del tail[:-keep]
                    if on_line:
                        on_line(line)
                if time.time() - t0 > timeout:
                    proc.kill()
                    tail.append(f"(aborted: longer than {int(timeout)} s)")
                    break
            code = proc.wait()
            if time.time() - t0 >= timeout:
                tail.append(f"(aborted: longer than {int(timeout)} s — no response)")
            return code, "\n".join(tail)
        finally:
            killer.cancel()
            if run is not None:
                run.proc = None
    return await asyncio.to_thread(go)


def docker_exe() -> str | None:
    return shutil.which("docker")


async def docker_ready() -> bool:
    exe = docker_exe()
    if not exe:
        return False
    code, _ = await sh(None, [exe, "info", "--format", "{{.ServerVersion}}"], DATA, timeout=30)
    return code == 0


async def ensure_docker(say, stopped) -> None:
    if not docker_exe():
        raise RuntimeError("Docker Desktop is not installed. Install it once: https://www.docker.com/products/docker-desktop/ "
                           "(or in a terminal: winget install -e --id Docker.DockerDesktop), then press Deploy again.")
    if await docker_ready():
        return
    exe = next((x for x in DOCKER_DESKTOP if x.exists()), None)
    if IS_WIN and exe:
        await say("Starting Docker Desktop…")
        subprocess.Popen([str(exe)], creationflags=NOWIN)
    else:
        await say("Docker is not running — start Docker Desktop, I’ll wait")
    t0 = time.time()
    while time.time() - t0 < 240:
        if stopped():
            raise RuntimeError("Stopped")
        await asyncio.sleep(5)
        if await docker_ready():
            await say("Docker is running ✓")
            return
    raise RuntimeError("Docker Desktop did not start within 4 minutes. Open it manually and press Deploy again.")


def boot_docker() -> bool:
    """Start Docker Desktop without waiting when it is installed but its engine is not answering. True = a start was requested."""
    exe = docker_exe()
    app = next((x for x in DOCKER_DESKTOP if x.exists()), None)
    if not (IS_WIN and exe and app):
        return False
    try:
        if subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=25, creationflags=NOWIN).returncode == 0:
            return False
        subprocess.Popen([str(app)], creationflags=NOWIN)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def compose_args(w: Path, pid: str, *rest: str) -> list[str]:
    return [docker_exe() or "docker", "compose", "-p", project_name(pid), "--env-file", str(w / ".env"), *rest]


async def wait_http(url: str, timeout: float = 180, stopped=lambda: False) -> int | None:
    t0 = time.time()
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, verify=False) as c:
        while time.time() - t0 < timeout:
            if stopped():
                return None
            try:
                r = await c.get(url)
                if r.status_code < 500:
                    return r.status_code
            except httpx.HTTPError:
                pass
            await asyncio.sleep(3)
    return None


# ---------------- публичная ссылка ----------------
async def ensure_cloudflared(say) -> str:
    exe = shutil.which("cloudflared")
    if exe:
        return exe
    BIN.mkdir(parents=True, exist_ok=True)
    local = BIN / ("cloudflared.exe" if IS_WIN else "cloudflared")
    if local.exists() and local.stat().st_size > 1_000_000:
        return str(local)
    await say("Downloading cloudflared (once, ~60 MB)…")
    tmp = local.with_suffix(".part")
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), follow_redirects=True) as c:
        async with c.stream("GET", CF_URL) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                async for chunk in r.aiter_bytes(1 << 16):
                    f.write(chunk)
    tmp.replace(local)
    if not IS_WIN:
        local.chmod(0o755)
    return str(local)


def _pid_alive(n: int) -> bool:
    if IS_WIN:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {n}", "/NH"], capture_output=True, text=True, creationflags=NOWIN)
        return "cloudflared" in r.stdout.lower()
    try:
        os.kill(n, 0)
        return True
    except OSError:
        return False


def tunnel_pid(w: Path) -> int | None:
    f = w / "tunnel.pid"
    try:
        n = int(f.read_text().strip())
    except (OSError, ValueError):
        return None
    return n if _pid_alive(n) else None


def stop_tunnel(w: Path) -> None:
    n = tunnel_pid(w)
    if n:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(n), "/T", "/F"], capture_output=True, creationflags=NOWIN)
        else:
            try:
                os.kill(n, 15)
            except OSError:
                pass
    (w / "tunnel.pid").unlink(missing_ok=True)


async def start_tunnel(exe: str, port: int, w: Path) -> str:
    """Отдельный процесс, не дочерний для сервиса — переживает его перезапуск."""
    stop_tunnel(w)
    log, pidf = w / "tunnel.log", w / "tunnel.pid"
    log.unlink(missing_ok=True)
    args = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}", "--logfile", str(log), "--pidfile", str(pidf)]
    if IS_WIN:
        flags = NOWIN | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        try:
            subprocess.Popen(args, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        except OSError:  # нельзя выйти из job — запускаем без этого флага
            subprocess.Popen(args, creationflags=NOWIN | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    else:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    t0 = time.time()
    while time.time() - t0 < 60:
        await asyncio.sleep(1.5)
        try:
            m = TUNNEL_RE.search(log.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            m = None
        if m:
            return m.group(0)
    raise RuntimeError("cloudflared gave no link within a minute — see .immersa_cache/deploy/tunnel.log in the project")


async def down(w: Path, pid: str) -> str:
    stop_tunnel(w)
    if docker_exe() and (w / "docker-compose.yml").exists() and await docker_ready():
        code, out = await sh(None, compose_args(w, pid, "down"), w, timeout=180)
        return "containers stopped" if code == 0 else out[-300:]
    return "link closed"


# ---------------- free up / delete ----------------
_RECLAIM = re.compile(r"Total reclaimed space:\s*([\d.]+\s*[kKMGT]?B)")


def _reclaimed(text: str) -> str:
    units = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}
    total = 0.0
    for m in _RECLAIM.finditer(text):
        num = re.match(r"([\d.]+)\s*([kKMGT]?B)", m.group(1))
        if num:
            total += float(num.group(1)) * units.get(num.group(2).upper(), 1)
    return f"{total / 1e9:.2f} GB" if total >= 1e8 else f"{total / 1e6:.0f} MB"


async def cleanup(w: Path, pid: str, mode: str) -> str:
    """mode "free": remove containers + built images, keep data volumes and all files.
    mode "delete": also remove volumes (database data). Project files and .immersa_cache are never touched."""
    stop_tunnel(w)
    exe = docker_exe()
    if not exe or not await docker_ready():
        return "Docker isn't running — nothing to free"
    out = ""
    if (w / "docker-compose.yml").exists():
        extra = ["--remove-orphans", "--rmi", "all"] + (["-v"] if mode == "delete" else [])
        code, o = await sh(None, compose_args(w, pid, "down", *extra), w, timeout=300)
        out += o
    for args in ([exe, "image", "prune", "-f"], [exe, "builder", "prune", "-f"]):
        _, o = await sh(None, args, w, timeout=300)
        out += "\n" + o
    what = "containers and images removed, data kept" if mode == "free" else "containers, images and data volumes removed"
    return f"{what} · freed {_reclaimed(out)}"
