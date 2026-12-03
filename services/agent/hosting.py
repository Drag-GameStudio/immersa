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


GITIGNORE = ".env\nsecrets.json\ntunnel.log\ntunnel.pid\n"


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


def project_name(pid: str) -> str:
    return "vrsb-" + re.sub(r"[^a-z0-9-]", "", pid.lower())[-40:]


# ---------------- Claude пишет файлы ----------------
def compose_prompt(p: dict, w: Path, report: str = "", target: str = "") -> str:
    """Промпт DevOps. Учтено всё, на чём уже спотыкались: блокировка сложных Bash-команд, ARM и 1 ГБ на Oracle,
    один внешний порт, свой TLS не нужен, относительные адреса API, именованные тома, секреты через __GEN__."""
    cards = ", ".join(f"{c['id']} ({c['name']})" for c in p["board"]["cards"])
    again = f"""
ПРОШЛАЯ ПОПЫТКА НЕ ПРОШЛА ФИНАЛЬНУЮ ПРОВЕРКУ ПРИЛОЖЕНИЯ:
```
{report[-6000:]}
```
Начни с `vrsb-devops logs`, найди причину, исправь и доведи до зелёного `vrsb-devops test`.
""" if report else ""
    return f"""[VR Stack Builder · DevOps] Отвечай по-русски, коротко. Модель — ты, DevOps-инженер.
Задача: поднять проект «{p['title']}» в контейнерах и довести до зелёного теста. Компоненты: {cards}
Куда: {target}
Текущая папка: {w} — это .immersa_cache/deploy внутри проекта. Код проекта — в корне проекта (../..): читай, но НЕ меняй.
Писать можно только в эту папку. Всё прочее делает инструмент.
{again}
ИНСТРУМЕНТ — команда `vrsb-devops` (Bash). Правило: ОДНА команда за вызов, без &&, ;, |, перенаправлений и переменных перед командой.
  vrsb-devops info     — куда разворачиваем, порт, память
  vrsb-devops config   — проверить docker-compose.yml
  vrsb-devops up       — собрать и запустить (может идти 10–30 минут — это нормально, просто жди)
  vrsb-devops ps | logs [сервис] [--tail N] | restart <сервис> | exec <сервис> <команда> | http <путь> | graph | down
  vrsb-devops test     — полная проверка: контейнеры и health, HTTP по checks.json, ошибки в логах, память
Docker и docker compose напрямую не запускай — только через vrsb-devops.

ПОРЯДОК
1. Изучи код (../..): сервисы, порты, переменные окружения, команды сборки и запуска, миграции, куда фронт ходит за API.
2. Напиши файлы (ниже). 3. vrsb-devops config → up → test. 4. Пока test не зелёный: logs → исправь файлы → up → test (до 6 циклов).
5. Обнови раздел «## Тонкости» в DEVOPS.md (блок между <!-- AUTO:START --> и <!-- AUTO:END --> не трогай).

ФАЙЛЫ (все — в текущей папке)
- Dockerfile.<сервис>; в compose: build: {{context: ../.., dockerfile: .immersa_cache/deploy/Dockerfile.<сервис>}}.
  Рядом Dockerfile.<сервис>.dockerignore: исключи .immersa_cache, .git, node_modules, .venv, .env*, тесты, мусор.
  Многоступенчатая сборка, маленькие образы, запуск не от root, если это просто.
- docker-compose.yml:
  • наружу РОВНО ОДИН порт: у входного сервиса ports: ["${{VRSB_PORT:-18080}}:<порт контейнера>"], у остальных ports нет;
  • если наружу смотрят несколько сервисов (фронт + API и т.п.) — входной сервис caddy:2-alpine с Caddyfile, слушающим
    ТОЛЬКО http на :80 (адрес сайта `:80 {{ … }}`, без своего TLS и без доменов): /api/* → api, остальное → web;
  • фронт ходит на API по ОТНОСИТЕЛЬНОМУ пути (/api): адрес сайта заранее неизвестен. Для Next.js/Vite переменные вида
    NEXT_PUBLIC_*/VITE_* зашиваются при сборке — передай их через build args (пустые или "/api"), код не меняй;
  • всё нужное — внутри compose и бесплатно: postgres, redis, minio, mailpit вместо платных облаков; тяжёлое и
    необязательное (ML-модели на гигабайты, отдельные эмбеддеры) — выключи переменными, если сайт работает без них;
  • healthcheck у баз и API, depends_on с condition: service_healthy, restart: unless-stopped;
  • данные — только в именованных томах (volumes:), без папок с диска; миграции — при старте API или отдельной разовой задачей;
  • админки (mailpit UI, minio console, pgadmin) наружу не открывай.
- .env — ВСЕ переменные с рабочими значениями; секреты (пароли, JWT, ключи) пиши как __GEN__ — подставятся случайные и
  запомнятся. Внутренние адреса — по именам сервисов (postgres:5432). Секретов в Dockerfile и compose не пиши.
- checks.json — что проверять после запуска: {{"health":"/","checks":[{{"name":"API","path":"/api/health","expect":200}}]}}
  (главная страница + здоровье API + 1–3 важных GET-адреса, которые отвечают без входа).
- DEVOPS.md — раздел «## Тонкости»: как устроен запуск, что пришлось обойти и почему, переменные, известные проблемы.

ОСОБЕННОСТИ ЦЕЛИ
- Архитектура образов должна совпадать с целью (на ARM — только образы с linux/arm64, без amd64-only бинарников).
- Если памяти мало (1 ГБ): никаких лишних сервисов, NODE_OPTIONS=--max-old-space-size=512 для сборки Node, без dev-режимов,
  prod-сборки, по одному воркеру (uvicorn/gunicorn --workers 1).
- Порты 80/443 и HTTPS на сервере, публичную ссылку на ПК делает приложение — тебе это настраивать не нужно.

ОТВЕТ: 2–4 предложения (что поднято, что выключено и почему) и блок:
```deploy-json
{{"entry":"caddy","entryPort":80,"health":"/","services":[{{"name":"api","card":"id карточки","port":8000}}],"notes":["…"]}}
```"""


def fill_secrets(w: Path) -> None:
    """__GEN__ → случайный секрет. Значения запоминаются (secrets.json), иначе после пересборки база не пустит со старым паролем."""
    f, store = w / ".env", w / "secrets.json"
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
    raise RuntimeError("Нет свободного порта")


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
                    tail.append(f"(прервано: дольше {int(timeout)} с)")
                    break
            code = proc.wait()
            if time.time() - t0 >= timeout:
                tail.append(f"(прервано: дольше {int(timeout)} с — сервер или программа не ответили)")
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
        raise RuntimeError("Docker Desktop не установлен. Поставь его один раз: https://www.docker.com/products/docker-desktop/ "
                           "(или в терминале: winget install -e --id Docker.DockerDesktop), потом нажми «Поднять» ещё раз.")
    if await docker_ready():
        return
    exe = next((x for x in DOCKER_DESKTOP if x.exists()), None)
    if IS_WIN and exe:
        await say("Запускаю Docker Desktop…")
        subprocess.Popen([str(exe)], creationflags=NOWIN)
    else:
        await say("Docker не запущен — запусти Docker Desktop, я подожду")
    t0 = time.time()
    while time.time() - t0 < 240:
        if stopped():
            raise RuntimeError("Остановлено")
        await asyncio.sleep(5)
        if await docker_ready():
            await say("Docker запущен ✓")
            return
    raise RuntimeError("Docker Desktop не запустился за 4 минуты. Открой его вручную и нажми «Поднять» ещё раз.")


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
    await say("Скачиваю cloudflared (один раз, ~60 МБ)…")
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
    raise RuntimeError("cloudflared не выдал ссылку за минуту — посмотри .immersa_cache/deploy/tunnel.log в проекте")


async def down(w: Path, pid: str) -> str:
    stop_tunnel(w)
    if docker_exe() and (w / "docker-compose.yml").exists() and await docker_ready():
        code, out = await sh(None, compose_args(w, pid, "down"), w, timeout=180)
        return "контейнеры остановлены" if code == 0 else out[-300:]
    return "ссылка выключена"
