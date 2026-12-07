"""DevOps: сначала Docker, потом облако. Готовый проект НЕ меняется.

Всё собирается в отдельной папке data/deploy/<проект>: туда копируется снимок проекта (src/), рядом — Dockerfile'ы,
docker-compose и конфиги облаков. Claude работает только в этой папке и только с заранее разрешёнными командами
(docker, CLI облаков) — никаких дополнительных разрешений на компьютер ему не нужно.

Входы в облака — через официальные CLI (fly, vercel, railway…): пользователь один раз входит в окне браузера,
дальше всё делается само. Регистрации и оплату ИИ не делает — это нельзя автоматизировать честно и безопасно."""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from shared.config import DATA, IS_WIN

WORK_ROOT = DATA / "deploy"
SKIP = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt", ".cache", ".idea",
        ".vscode", "target", "coverage", ".vrsb", ".immersa_cache", ".pytest_cache", ".mypy_cache", ".turbo", ".svelte-kit", ".expo", ".angular", ".tox"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Облака и их официальные CLI. match — как провайдер называется в ценах DevOps.
TOOLS: dict[str, dict] = {
    "docker": {"title": "Docker", "exe": ["docker"], "check": ["info", "--format", "{{.ServerVersion}}"], "login": None,
               "install": "winget install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements",
               "site": "https://www.docker.com/products/docker-desktop/", "match": ["docker"]},
    "fly": {"title": "Fly.io", "exe": ["flyctl", "fly"], "check": ["auth", "whoami"], "login": ["auth", "login"],
            "install": 'powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr https://fly.io/install.ps1 -useb | iex"',
            "site": "https://fly.io", "match": ["fly"]},
    "vercel": {"title": "Vercel", "exe": ["vercel"], "check": ["whoami"], "login": ["login"], "install": "npm i -g vercel",
               "site": "https://vercel.com", "match": ["vercel"]},
    "railway": {"title": "Railway", "exe": ["railway"], "check": ["whoami"], "login": ["login"], "install": "npm i -g @railway/cli",
                "site": "https://railway.com", "match": ["railway"]},
    "netlify": {"title": "Netlify", "exe": ["netlify"], "check": ["status"], "login": ["login"], "install": "npm i -g netlify-cli",
                "site": "https://netlify.com", "match": ["netlify"]},
    "cloudflare": {"title": "Cloudflare", "exe": ["wrangler"], "check": ["whoami"], "login": ["login"], "install": "npm i -g wrangler",
                   "site": "https://dash.cloudflare.com", "match": ["cloudflare", "workers", "pages", "r2"]},
    "neon": {"title": "Neon (Postgres)", "exe": ["neonctl"], "check": ["me"], "login": ["auth"], "install": "npm i -g neonctl",
             "site": "https://neon.tech", "match": ["neon"]},
    "render": {"title": "Render", "exe": ["render"], "check": ["whoami"], "login": ["login"], "install": None,
               "site": "https://render.com/docs/cli", "match": ["render"]},
    "github": {"title": "GitHub", "exe": ["gh"], "check": ["auth", "status"], "login": ["auth", "login", "--web"],
               "install": "winget install -e --id GitHub.cli --accept-package-agreements --accept-source-agreements",
               "site": "https://cli.github.com", "match": ["github"]},
}
CLOUD_BASH = ["docker", "docker-compose", "flyctl", "fly", "vercel", "railway", "netlify", "wrangler", "neonctl", "render", "gh", "git",
              "curl", "openssl", "ls", "cat", "cd", "pwd", "echo", "mkdir", "cp", "sleep"]
READ_WRITE = ["Read", "Glob", "Grep", "LS", "Write", "Edit", "MultiEdit", "TodoWrite"]


def work_dir(pid: str) -> Path:
    return WORK_ROOT / pid


def tools_for(cmds: list[str], web: bool = False) -> list[str]:
    return [*READ_WRITE, *(f"Bash({c}:*)" for c in cmds), *(["WebFetch", "WebSearch"] if web else [])]


DOCKER_TOOLS = tools_for(["docker", "docker-compose", "curl", "ls", "cat", "cd", "pwd", "echo", "mkdir", "sleep"])
CLOUD_TOOLS = tools_for(CLOUD_BASH, web=True)


def _exe(t: dict) -> str | None:
    for e in t["exe"]:
        p = shutil.which(e)
        if p:
            return p
    return None


def _check(key: str) -> dict:
    t = TOOLS[key]
    exe = _exe(t)
    out = {"id": key, "title": t["title"], "installed": bool(exe), "logged": False, "account": "", "canInstall": bool(t["install"]),
           "canLogin": bool(t["login"]), "site": t["site"]}
    if not exe:
        return out
    try:
        r = subprocess.run([exe, *t["check"]], capture_output=True, timeout=20, creationflags=NOWIN,
                           env={**os.environ, "NO_COLOR": "1", "CI": "1"})
        text = ANSI.sub("", (r.stdout or b"").decode("utf-8", "replace") + "\n" + (r.stderr or b"").decode("utf-8", "replace"))
        ok = r.returncode == 0 and not re.search(r"not (logged|authenticated)|unauthori[sz]ed|login required|please (log|sign) ?in", text, re.I)
        out["logged"] = ok
        line = next((l.strip() for l in text.splitlines() if l.strip()), "")
        if ok:
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
            out["account"] = m.group(0) if m else line[:60]
        elif key == "docker":
            out["account"] = "Docker Desktop не запущен"
    except (OSError, subprocess.TimeoutExpired):
        out["account"] = "не отвечает"
    return out


_cache: tuple[float, list] | None = None


async def tools_status(force: bool = False) -> list[dict]:
    global _cache
    if _cache and not force and time.time() - _cache[0] < 25:
        return _cache[1]
    res = await asyncio.gather(*(asyncio.to_thread(_check, k) for k in TOOLS))
    _cache = (time.time(), list(res))
    return _cache[1]


def needed_tools(p: dict) -> list[str]:
    """Какие облака нужны для выбранного уровня (по названиям провайдеров в ценах) + Docker всегда."""
    act = p["board"].get("activeSetup", "mid")
    tier = next((t for t in ((p.get("meta") or {}).get("devops") or {}).get("tiers") or [] if t.get("id") == act), None)
    need = ["docker"]
    for s in (tier or {}).get("services") or []:
        name = f"{s.get('provider', '')} {s.get('plan', '')}".lower()
        for k, t in TOOLS.items():
            if k != "docker" and any(m in name for m in t["match"]) and k not in need:
                need.append(k)
    return need


def _console(cmd: str, title: str) -> None:
    """Открывает отдельное окно консоли (вход в облако открывает браузер — пользователь нажимает «Разрешить»)."""
    if IS_WIN:
        subprocess.Popen(f'start "{title}" cmd /k {cmd}', shell=True)
    else:
        subprocess.Popen(["sh", "-c", cmd])


def open_login(key: str) -> None:
    t = TOOLS[key]
    exe = _exe(t)
    if not exe:
        raise RuntimeError(f"{t['title']}: CLI не установлен")
    if not t["login"]:
        raise RuntimeError(f"{t['title']}: вход не нужен")
    global _cache
    _cache = None
    _console(subprocess.list2cmdline([exe, *t["login"]]), f"Вход: {t['title']}")


def open_install(key: str) -> None:
    t = TOOLS[key]
    if not t["install"]:
        raise RuntimeError(f"{t['title']}: установи вручную — {t['site']}")
    global _cache
    _cache = None
    _console(t["install"], f"Установка: {t['title']}")


def snapshot(p: dict) -> Path:
    """Копия проекта в data/deploy/<id>/src. Оригинал не трогаем никогда."""
    w = work_dir(p["id"])
    src = w / "src"
    if src.exists():
        shutil.rmtree(src, ignore_errors=True)
    w.mkdir(parents=True, exist_ok=True)
    shutil.copytree(p["workDir"], src, ignore=lambda d, names: [n for n in names if n in SKIP], dirs_exist_ok=True)
    return w


def tier_of(p: dict) -> dict:
    act = p["board"].get("activeSetup", "mid")
    return next((t for t in ((p.get("meta") or {}).get("devops") or {}).get("tiers") or [] if t.get("id") == act), {}) or {}


def docker_prompt(p: dict, w: Path) -> str:
    cards = ", ".join(f"{c['id']} ({c['name']})" for c in p["board"]["cards"])
    return f"""[Immersa · DevOps, шаг 1 — Docker] Reply in English, briefly.
Задача: упаковать проект «{p['title']}» в Docker, НЕ ИЗМЕНЯЯ сам проект.
Текущая папка: {w}. В ./src — копия проекта: только читай её, ничего в ней не меняй.
Компоненты архитектуры: {cards}

Создай в текущей папке (не в src):
- Dockerfile.<сервис> для каждого запускаемого сервиса; контекст сборки — ./src (docker build -f Dockerfile.api src);
- Dockerfile.<сервис>.dockerignore (исключи .env*, .git, node_modules, тесты и мусор);
- docker-compose.yml (build.context: ./src, build.dockerfile: ../Dockerfile.<сервис>), с healthcheck и переменными окружения;
- .env.example — имена всех нужных переменных без значений;
- в environment API-сервиса добавь IMMERSA_TEST_TOKEN=${IMMERSA_TEST_TOKEN:-} (Immersa кладёт его в .env: с этим токеном автотесты проходят мимо rate limit; сам код проекта не меняй).
Многоступенчатые сборки, маленькие образы, запуск не от root, порт из переменной PORT, если это возможно без изменения кода.
Проверь: `docker compose build`, затем `docker compose up -d`, проверь сервисы через curl, `docker compose down`.
Если Docker не запущен — просто подготовь файлы и скажи об этом.
Ответ: 2–4 предложения и блок:
```deploy-json
{{"services":[{{"name":"api","card":"id карточки","dockerfile":"Dockerfile.api","port":8000,"public":true,"health":"/health","env":["DATABASE_URL"]}}],"built":true,"notes":["…"]}}
```"""


# =====================================================================
# Облако: Claude сам подбирает сервисы под задачу, программы ставятся сами, вход — одно подтверждение в браузере
# =====================================================================
SHELLS = {"cmd", "powershell", "pwsh", "bash", "sh", "zsh", "python", "python3", "py", "node", "deno", "bun", "rm", "del", "rmdir",
          "format", "reg", "sudo", "runas", "curl", "wget", "iex", "start", "explorer"}
CLI_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")
META = re.compile(r"[&|;<>`$\n\r]")
INSTALL_RE = [
    re.compile(r"^npm (i|install) (-g|--global) [@a-z0-9][\w@./-]*( [@a-z0-9][\w@./-]*)*$", re.I),
    re.compile(r"^(pip|pip3|pipx|python -m pip) install( -U| --upgrade| --user)* [\"']?[a-z0-9][\w.\[\]-]*[\"']?$", re.I),
    re.compile(r"^winget install( -e| --exact| --id [\w.-]+| --accept-package-agreements| --accept-source-agreements| --silent| [\w.-]+)+$", re.I),
    re.compile(r"^powershell -NoProfile -ExecutionPolicy Bypass -Command \"iwr https://[a-z0-9.-]+/[\w./-]+ -useb \| iex\"$", re.I),
    re.compile(r"^scoop install [\w/.-]+$", re.I),
]


def safe_install(cmd: str) -> bool:
    cmd = " ".join((cmd or "").split())
    return any(r.match(cmd) for r in INSTALL_RE)


def safe_cli_cmd(cmd: str, cli: str) -> bool:
    parts = (cmd or "").split()
    return bool(parts) and parts[0].lower().removesuffix(".exe") in (cli, cli + ".cmd") and not META.search(cmd)


def norm_providers(raw: list) -> list[dict]:
    """Проверка того, что предложил Claude: только понятные CLI, безопасные команды установки и входа."""
    out = []
    for x in raw or []:
        if not isinstance(x, dict):
            continue
        cli = str(x.get("cli") or "").strip().lower()
        if not CLI_RE.match(cli) or cli in SHELLS:
            continue
        inst = " ".join(str(x.get("install") or "").split())
        out.append({
            "id": re.sub(r"[^a-z0-9-]", "", str(x.get("id") or cli).lower())[:30] or cli, "title": str(x.get("title") or cli)[:40], "cli": cli,
            "install": inst if safe_install(inst) else "", "login": str(x.get("login") or "") if safe_cli_cmd(str(x.get("login") or ""), cli) else "",
            "whoami": str(x.get("whoami") or "") if safe_cli_cmd(str(x.get("whoami") or ""), cli) else "",
            "loginUrl": str(x.get("loginUrl") or "") if str(x.get("loginUrl") or "").startswith("https://") and not META.search(str(x.get("loginUrl"))) else "",
            "services": [str(v)[:40] for v in x.get("services") or []][:10], "plan": str(x.get("plan") or "")[:60],
            "priceUsd": x.get("priceUsd") if isinstance(x.get("priceUsd"), (int, float)) else None, "why": str(x.get("why") or "")[:200],
        })
    return out[:8]


def refresh_path() -> None:
    """Windows: после установки программы подхватываем новый PATH из реестра (без перезапуска сервера)."""
    if not IS_WIN:
        return
    try:
        import winreg
        parts = []
        for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(root, key) as k:
                    parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
            except OSError:
                pass
        extra = [os.path.expandvars(r"%APPDATA%\npm"), os.path.expanduser(r"~\.fly\bin"), os.path.expanduser(r"~\scoop\shims")]
        os.environ["PATH"] = ";".join([*parts, *extra, os.environ.get("PATH", "")])
    except Exception:
        pass


def _run(cmd: list[str] | str, timeout: int = 600) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NOWIN, shell=isinstance(cmd, str),
                       env={**os.environ, "NO_COLOR": "1", "CI": "1"})
    return r.returncode, ANSI.sub("", (r.stdout or b"").decode("utf-8", "replace") + "\n" + (r.stderr or b"").decode("utf-8", "replace"))


NOT_LOGGED = re.compile(r"not (logged|authenticated|signed)|unauthori[sz]ed|login required|please (log|sign) ?in|no (api )?token|you are not", re.I)


def logged_in(pv: dict) -> tuple[bool, str]:
    exe = shutil.which(pv["cli"])
    if not exe or not pv["whoami"]:
        return (bool(exe) and not pv["whoami"]), ""
    try:
        code, text = _run([exe, *pv["whoami"].split()[1:]], timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False, ""
    ok = code == 0 and not NOT_LOGGED.search(text)
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    return ok, (m.group(0) if m else next((l.strip() for l in text.splitlines() if l.strip()), ""))[:60]


async def ensure_provider(pv: dict, say, stopped) -> str:
    """Установить CLI, если его нет, и дождаться входа. say(text) — сообщение пользователю; stopped() — нажали «Стоп»."""
    if not shutil.which(pv["cli"]):
        if not pv["install"]:
            raise RuntimeError(f"{pv['title']}: нет программы {pv['cli']}, и не знаю безопасной команды установки")
        await say(f"Ставлю {pv['title']}: {pv['install']}")
        code, out = await asyncio.to_thread(_run, pv["install"], 900)
        refresh_path()
        if not shutil.which(pv["cli"]):
            raise RuntimeError(f"{pv['title']}: установка не удалась — {out.strip()[-300:]}")
    ok, acc = await asyncio.to_thread(logged_in, pv)
    if ok:
        return acc
    if not pv["login"]:
        raise RuntimeError(f"{pv['title']}: не знаю, как войти — войди вручную ({pv['loginUrl'] or pv['cli']})")
    if pv["loginUrl"] and IS_WIN:
        subprocess.Popen(f'start "" "{pv["loginUrl"]}"', shell=True)
    _console(pv["login"].replace(pv["login"].split()[0], subprocess.list2cmdline([shutil.which(pv["cli"])]), 1), f"Вход: {pv['title']}")
    await say(f"Подтверди вход в {pv['title']} — на компьютере открылось окно входа и браузер.")
    t0 = time.time()
    while time.time() - t0 < 900:
        if stopped():
            raise RuntimeError("остановлено")
        await asyncio.sleep(5)
        ok, acc = await asyncio.to_thread(logged_in, pv)
        if ok:
            await say(f"{pv['title']}: вход выполнен{f' ({acc})' if acc else ''}.")
            return acc
    raise RuntimeError(f"{pv['title']}: не дождался входа за 15 минут")


def cloud_plan_prompt(p: dict, w: Path, docker: dict) -> str:
    t = tier_of(p)
    return f"""[Immersa · DevOps, шаг 2 — выбор облаков] Reply in English, briefly. Ничего не устанавливай и не разворачивай — только план.
Проект «{p['title']}». Папка: {w} (в ./src — копия проекта, рядом Dockerfile'ы и docker-compose.yml из шага 1).
Сервисы из Docker: {docker}
Бюджет (уровень из цен): {t or 'не посчитан — цель $0, только бесплатные тарифы'}

Подбери под задачу лучшие сервисы для каждого компонента — любые, не только популярные: Fly.io, Railway, Render, Koyeb, Vercel, Netlify,
Cloudflare (Workers/Pages/R2), Hugging Face Spaces / Inference (ML-модели, Gradio, Docker Spaces), Modal, Replicate, Neon, Supabase, Turso,
Upstash, MongoDB Atlas, Firebase, GitHub Pages и т.д. Проверь актуальные бесплатные лимиты через WebSearch. Предпочитай то, что разворачивается
из консоли (CLI) и даёт бесплатный тариф. Минимум сервисов: не дроби без нужды.
Ответ: 3–6 строк плана (что куда и почему) и блок:
```deploy-plan-json
{{"providers":[{{"id":"fly","title":"Fly.io","cli":"flyctl","install":"powershell -NoProfile -ExecutionPolicy Bypass -Command \\"iwr https://fly.io/install.ps1 -useb | iex\\"",
  "login":"flyctl auth login","whoami":"flyctl auth whoami","loginUrl":"","services":["api"],"plan":"Free","priceUsd":0,"why":"…"}},
 {{"id":"hf","title":"Hugging Face","cli":"hf","install":"pip install -U huggingface_hub[cli]","login":"hf auth login","whoami":"hf auth whoami",
  "loginUrl":"https://huggingface.co/settings/tokens","services":["model"],"plan":"Free CPU Space","priceUsd":0,"why":"…"}}],
 "steps":["…"]}}
```
Команды установки — только вида: npm i -g <пакет> · pip install <пакет> · winget install --id <Id> · powershell … iwr https://<официальный сайт>/install.ps1 -useb | iex.
login и whoami — команды самого CLI (первое слово — имя CLI). loginUrl — страница токена, если вход требует токен."""


def plan_text(display: str, providers: list[dict]) -> str:
    L = [display.strip(), ""] if display.strip() else []
    for pv in providers:
        cost = "бесплатно" if pv["priceUsd"] == 0 else f"${pv['priceUsd']}/мес" if pv["priceUsd"] is not None else ""
        L.append(f"• {pv['title']} — {', '.join(pv['services']) or '—'}{f' · {pv['plan']}' if pv['plan'] else ''}{f' · {cost}' if cost else ''}")
        if not shutil.which(pv["cli"]):
            L.append(f"   установлю: {pv['install'] or '— (нет безопасной команды, понадобится ручная установка)'}")
    L += ["", "Сам установлю нужные программы и открою вход — тебе останется один раз подтвердить вход в браузере.",
          "Потом создам приложения и базы, задам секреты, разверну и проверю адреса. Регистрацию и оплату не делаю."]
    return "\n".join(L)


def cloud_prompt(p: dict, w: Path, plan: str, docker: dict, providers: list[dict]) -> str:
    clis = ", ".join(f"{pv['cli']} ({pv['title']})" for pv in providers)
    return f"""[Immersa · DevOps, шаг 2 — облако] Reply in English, briefly.
Пользователь ПОДТВЕРДИЛ план развёртывания:
{plan}

Текущая папка: {w}. ./src — копия проекта (не меняй её), рядом — Dockerfile'ы и docker-compose.yml из шага 1:
{docker}
Программы облаков уже установлены, вход выполнен: {clis}.
Правила:
- Только неинтерактивные команды (--yes, --prod и т.п.); имена приложений — с префиксом «{p['id'][:20]}».
- Конфиги облаков (fly.toml, vercel.json, README Space и т.п.) клади в текущую папку, НЕ в src; путь к Dockerfile указывай явно.
- Секреты генерируй (openssl rand -hex 32) и задавай как секреты облака; значения не печатай.
- НЕ создавай аккаунты, НЕ вводи карты, НЕ включай платные тарифы сверх плана. Если что-то требует оплаты — остановись и напиши.
- После деплоя проверь каждый публичный адрес через curl.
Ответ: 3–6 предложений и блок:
```deploy-json
{{"urls":[{{"service":"api","provider":"Fly.io","url":"https://…","ok":true}}],"resources":[{{"provider":"Neon","name":"…","kind":"postgres"}}],"notes":["…"]}}
```"""


PLAN_TOOLS = ["Read", "Glob", "Grep", "LS", "TodoWrite", "WebSearch", "WebFetch"]


def deploy_tools(providers: list[dict]) -> list[str]:
    base = ["docker", "docker-compose", "git", "curl", "openssl", "ls", "cat", "cd", "pwd", "echo", "mkdir", "cp", "sleep"]
    return tools_for([*base, *(pv["cli"] for pv in providers)], web=True)
