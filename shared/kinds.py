"""What KIND of code a project is, so Immersa can work on any code and show only what fits it.

Immersa started as a builder of web apps (a board of technologies, endpoints, hosting, load tests). A bot, a script, a command-line tool, a library,
a background worker, an ML project or a desktop app has no HTTP address and no hosting plan, but it still has an architecture (what it is made of),
logic (how the parts call each other) and a code hierarchy (files and imports). So:

  * every project has a kind; the AI states it in the architecture JSON ("kind"), and until it did, this module guesses it from the folder;
  * the tabs and panels that only make sense for web apps (DevOps, Servers, Optimize, request map, load test, hosting cost) are shown for "web"
    and for projects whose kind is not known yet - never for the others;
  * a kind someone picked by hand is never overwritten by a guess.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

KINDS: dict[str, dict] = {
    "web": {"title": "Web app / API", "web": True, "hint": "has HTTP routes, a front end and a place to run"},
    "bot": {"title": "Bot", "web": False, "hint": "long-running process that reacts to chat / platform events (Telegram, Discord, Slack...)"},
    "script": {"title": "Script or job", "web": False, "hint": "starts, does its work, exits; may run on a schedule"},
    "cli": {"title": "Command-line tool", "web": False, "hint": "commands with arguments and options, prints results"},
    "lib": {"title": "Library / package", "web": False, "hint": "code other programs import: public API, no entry point of its own"},
    "worker": {"title": "Worker / pipeline", "web": False, "hint": "takes jobs from a queue, a stream or files and processes them"},
    "ml": {"title": "ML / data science", "web": False, "hint": "data in, trained model or analysis out; notebooks and training scripts"},
    "tests": {"title": "Autotests", "web": False, "hint": "automated tests for another system (UI / API / load / e2e): show suites, test cases, fixtures and helpers, the system under test as an external card, and reports as output"},
    "app": {"title": "Desktop, mobile or game", "web": False, "hint": "has its own window or screen and an event loop; also browser extensions and plug-ins of other programs"},
    "other": {"title": "Other", "web": False, "hint": "anything else"},
}
WEB_ONLY_WORLDS = ("devops", "servers", "optimize")  # tabs that exist for web apps only

SKIP = {".git", "node_modules", "venv", ".venv", "env", "__pycache__", "dist", "build", ".idea", ".vscode", "target", "vendor", ".immersa_cache",
        ".next", ".gradle", "bin", "obj", "site-packages", ".tox", ".mypy_cache", "coverage"}
MANIFESTS = ("package.json", "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "go.mod", "Cargo.toml", "composer.json",
             "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "pubspec.yaml", "environment.yml", "Dockerfile")
CODE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".cs", ".cpp", ".cc", ".c", ".h", ".php", ".rb", ".swift", ".lua", ".sh", ".ps1",
            ".ipynb", ".gd", ".dart", ".scala", ".r", ".jl", ".mjs", ".cjs", ".vue", ".svelte", ".fs", ".vb", ".hs", ".ex", ".exs", ".erl", ".clj", ".pl", ".pm", ".zig", ".nim", ".cr",
            ".m", ".mm", ".hpp", ".cxx", ".pas", ".ino", ".sol", ".groovy", ".bat", ".cmd", ".bash", ".zsh", ".fish", ".vbs", ".ahk", ".au3", ".tcl", ".ml", ".sql", ".tf"}

# words in manifests (dependency names) -> kind. Checked as whole words, case-insensitive.
TEST_DEPS = ("pytest", "unittest2", "nose", "robotframework", "robotframework-seleniumlibrary", "selenium", "playwright", "@playwright/test", "cypress", "puppeteer", "jest",
             "mocha", "vitest", "testcafe", "webdriverio", "locust", "k6", "behave", "pytest-bdd", "gatling", "newman", "supertest", "karate")
SIGNALS: dict[str, tuple[str, ...]] = {
    "app": ("pygame", "pyqt5", "pyqt6", "pyside2", "pyside6", "kivy", "tkinter", "wxpython", "electron", "tauri", "flutter", "react-native", "expo", "libgdx",
            "raylib", "sdl2", "arcade", "panda3d", "ursina"),
    "bot": ("aiogram", "python-telegram-bot", "pytelegrambotapi", "telebot", "telethon", "pyrogram", "discord", "discord.py", "nextcord", "disnake", "py-cord",
            "slack-bolt", "slack_bolt", "slack-sdk", "grammy", "telegraf", "discord.js", "node-telegram-bot-api", "nonebot", "botbuilder", "twitchio", "irc",
            "matrix-nio", "tweepy", "praw", "mineflayer"),
    "web": ("fastapi", "flask", "django", "starlette", "aiohttp", "tornado", "sanic", "bottle", "quart", "falcon", "uvicorn", "gunicorn", "express", "koa",
            "fastify", "nestjs", "@nestjs/core", "next", "nuxt", "react", "react-dom", "vue", "svelte", "@angular/core", "vite", "spring-boot", "rails", "laravel",
            "gin", "gin-gonic", "echo", "fiber", "actix-web", "axum", "rocket", "streamlit", "gradio", "dash", "asp.net", "sinatra", "hapi"),
    "ml": ("torch", "tensorflow", "keras", "scikit-learn", "sklearn", "transformers", "xgboost", "lightgbm", "catboost", "jax", "pytorch-lightning", "opencv-python",
           "pandas", "numpy", "scipy", "jupyter", "notebook", "matplotlib", "seaborn", "statsmodels", "spacy", "nltk", "langchain", "llama-index", "datasets"),
    "worker": ("celery", "rq", "dramatiq", "huey", "apscheduler", "kafka-python", "confluent-kafka", "pika", "aio-pika", "kombu", "bullmq", "bull", "agenda",
               "node-cron", "sidekiq", "resque", "airflow", "apache-airflow", "prefect", "dagster", "luigi", "schedule", "arq", "faust"),
    "cli": ("click", "typer", "docopt", "fire", "argcomplete", "cobra", "clap", "structopt", "commander", "yargs", "oclif", "inquirer", "rich-click", "urfave/cli"),
}
# ordering matters: the first kind with enough evidence wins (a bot that also has a webhook server is still a bot)
ORDER = ("app", "bot", "web", "ml", "worker", "cli")


def _words(text: str) -> set[str]:
    """Dependency names in a manifest. A path-like name (github.com/spf13/cobra, @nestjs/core) counts both whole and by its parts."""
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9@./_-]+", text.lower()):
        out.add(w)
        out.update(x for x in w.split("/") if x)
    return out


def _scan(root: Path, limit: int = 600) -> tuple[list[str], str, dict]:
    """File names (relative), the text of the manifests, and a few facts about the folder. Cheap: manifests only, no source parsing beyond a peek."""
    names: list[str] = []
    manifest = ""
    facts = {"tests": 0, "html": False, "main_py": False, "dockerfile_expose": False, "notebooks": 0, "code": 0, "scripts_bin": False, "lib_pkg": False}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        depth = len(Path(dirpath).relative_to(root).parts)
        if depth > 4:
            dirs[:] = []
        for f in files:
            if len(names) >= limit:
                break
            rel = (Path(dirpath) / f).relative_to(root).as_posix()
            names.append(rel)
            ext = os.path.splitext(f)[1].lower()
            if ext in CODE_EXT:
                facts["code"] += 1
                if re.search(r"(^|/)(test_[^/]*|[^/]*_test|[^/]*\.(test|spec))\.[a-z]+$|(^|/)(tests?|specs?|e2e|cypress|__tests__)/", rel.lower()):
                    facts["tests"] += 1
            if ext == ".ipynb":
                facts["notebooks"] += 1
            if f.lower() == "index.html":
                facts["html"] = True
            if ext in (".csproj", ".fsproj", ".vbproj") and depth <= 3:
                try:
                    facts["dotnet"] = facts.get("dotnet", "") + (Path(dirpath) / f).read_text(encoding="utf-8", errors="ignore")[:20000]
                except OSError:
                    pass
            if f == "manifest.json" and depth <= 2:
                try:
                    facts["extension"] = facts.get("extension") or '"manifest_version"' in (Path(dirpath) / f).read_text(encoding="utf-8", errors="ignore")[:20000]
                except OSError:
                    pass
            if ext in (".sh", ".bash", ".ps1", ".bat", ".cmd", ".ahk", ".vbs"):
                facts["shell"] = facts.get("shell", 0) + 1
            if depth <= 2 and f in MANIFESTS:
                try:
                    t = (Path(dirpath) / f).read_text(encoding="utf-8", errors="ignore")[:20000]
                except OSError:
                    continue
                manifest += "\n" + t
                if f == "Dockerfile" and re.search(r"^\s*EXPOSE\s+\d+", t, re.M):
                    facts["dockerfile_expose"] = True
                if f == "package.json":
                    try:
                        j = json.loads(t)
                        facts["scripts_bin"] = facts["scripts_bin"] or bool(j.get("bin"))
                        facts["lib_pkg"] = facts["lib_pkg"] or bool((j.get("main") or j.get("exports") or j.get("module")) and not (j.get("scripts") or {}).get("start"))
                    except ValueError:
                        pass
                if f == "pyproject.toml" and re.search(r"\[project\.scripts\]|\[tool\.poetry\.scripts\]", t):
                    facts["scripts_bin"] = True
                if f in ("setup.py", "setup.cfg") and re.search(r"console_scripts|entry_points", t):
                    facts["scripts_bin"] = True
                if f in ("pyproject.toml", "setup.py", "setup.cfg") and re.search(r"build-system|setup\(|packages\s*=", t):
                    facts["lib_pkg"] = facts["lib_pkg"] or True
            if f in ("main.py", "__main__.py", "app.py", "run.py", "bot.py", "main.go", "main.rs"):
                facts["main_py"] = True
    return names, manifest, facts


def detect(root: Path | str) -> tuple[str, str]:
    """(kind, reason) guessed from the folder; ("", "") when there is nothing to judge from (an empty project)."""
    root = Path(root)
    if not root.is_dir():
        return "", ""
    names, manifest, f = _scan(root)
    low = [n.lower() for n in names]
    if not f["code"] and not manifest.strip():
        return "", ""
    # game engines and mobile / desktop projects are recognised by their project files
    for marker, why in (("project.godot", "Godot project"), ("projectsettings/projectversion.txt", "Unity project"), ("androidmanifest.xml", "Android app"),
                        ("pubspec.yaml", "Flutter / Dart app"), ("package.swift", "Swift package")):
        if any(n.endswith(marker) for n in low):
            if marker == "pubspec.yaml" and "flutter" not in manifest.lower():
                continue
            return "app", why
    if any(n.endswith(".uproject") for n in low):
        return "app", "Unreal project"
    if f.get("extension"):
        return "app", "a browser extension (manifest.json)"
    if any(n.endswith((".ino", "platformio.ini")) for n in low):
        return "app", "firmware for a microcontroller"
    if any(n.endswith("assets/bundles") or n.endswith(".pck") or n == "main.lua" for n in low) and any(n == "conf.lua" for n in low):
        return "app", "a LÖVE game"
    net = f.get("dotnet", "")
    if net:  # .NET says what it is in the project file
        if re.search(r"Microsoft\.NET\.Sdk\.(Web|BlazorWebAssembly)|Microsoft\.AspNetCore", net):
            return "web", "an ASP.NET project"
        if re.search(r"<UseWPF>\s*true|<UseWindowsForms>\s*true|<OutputType>\s*WinExe|<UseMaui>\s*true|Avalonia|MonoGame", net, re.I):
            return "app", "a .NET desktop application"
        if re.search(r"Microsoft\.NET\.Sdk\.Worker", net):
            return "worker", "a .NET worker service"
        if re.search(r"Telegram\.Bot|Discord\.Net|DSharpPlus", net):
            return "bot", "a .NET bot library"
        if f["code"] and f["tests"] / f["code"] >= 0.6 or re.search(r"Selenium|Microsoft\.Playwright|RestSharp", net) and re.search(r"xunit|nunit|MSTest", net, re.I):
            return "tests", "a .NET test project"
        if re.search(r"<OutputType>\s*Exe", net, re.I):
            return "cli", "a .NET console program"
        return "lib", "a .NET class library"
    words = _words(manifest)
    for kind in ORDER:
        hits = sorted({w for w in SIGNALS[kind] if w in words})
        if kind == "ml" and len(hits) < 2 and not (f["notebooks"] >= 2):
            continue  # one pandas import does not make an ML project
        if kind == "web" and not hits and (f["html"] and f["dockerfile_expose"]):
            return "web", "a Dockerfile that exposes a port and an index.html"
        if hits:
            return kind, "uses " + ", ".join(hits[:4])
    if f["notebooks"] >= 2:
        return "ml", "Jupyter notebooks"
    tdeps = sorted({w for w in TEST_DEPS if w in words})
    if f["code"] and (f["tests"] / f["code"] >= 0.6 or (tdeps and f["tests"] / f["code"] >= 0.3)):
        return "tests", "mostly test files" + (" (" + ", ".join(tdeps[:3]) + ")" if tdeps else "")
    if f["scripts_bin"]:
        return "cli", "declares a command in its package file"
    if f["lib_pkg"] and not f["main_py"]:
        return "lib", "a package without an entry point"
    if f["html"]:
        return "web", "has an index.html"
    if f["code"]:
        return "script", "source files without a framework"
    return "", ""


def valid(kind) -> str:
    k = str(kind or "").strip().lower()
    return k if k in KINDS else ""


def is_web(kind) -> bool:
    """Web-only tabs and panels are for web apps and for projects whose kind is not known yet (never hide features from a project we cannot judge)."""
    k = valid(kind)
    return not k or KINDS[k]["web"]


_cache: dict[str, tuple[float, tuple[str, str]]] = {}


def resolve(board: dict | None, work_dir: Path | str, ttl: float = 60.0) -> dict:
    """The kind to use for a project: what the board says (the AI's answer or a hand-picked one), else a guess from the folder, else unknown."""
    k = valid((board or {}).get("kind"))
    if k:
        return {"kind": k, "source": "board", "reason": ""}
    key = str(work_dir)
    now = time.time()
    hit = _cache.get(key)
    if not hit or now - hit[0] > ttl:
        try:
            g = detect(work_dir)
        except OSError:
            g = ("", "")
        _cache[key] = (now, g)
        hit = _cache[key]
    kind, why = hit[1]
    if not kind and ((board or {}).get("endpoints") or any(c.get("category") in ("backend", "frontend", "hosting") for c in (board or {}).get("cards") or [])):
        return {"kind": "web", "source": "board", "reason": "the architecture has a backend, a front end or hosting"}
    return {"kind": kind, "source": "guess" if kind else "", "reason": why}
