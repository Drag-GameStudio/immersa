"""Папка .immersa_cache внутри каждого проекта — его «память»: всё, что программа знает о проекте.

  project.json      архитектура (доска), логика, цены DevOps, промпт, план, флаги — источник правды
  chat.json         переписка с Claude
  architecture.json архитектура для истории версий (git)
  BUILD_PROMPT.md   промпт сборки
  deploy/           Docker, compose, .env, тесты (tests.json), devops.json, DEVOPS.md
  README.md         что это за папка

Программа пишет сюда при каждом изменении и читает отсюда при импорте/открытии: если папка уже есть,
архитектура не генерируется заново. Секреты (deploy/.env, deploy/secrets.json) не попадают в git.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

NAME = ".immersa_cache"
FORMAT = 1
GITIGNORE = "deploy/.env\ndeploy/.release-copy/\ndeploy/secrets.json\ndeploy/user-secrets.json\ndeploy/tunnel.log\ndeploy/tunnel.pid\n*.tmp\n"
README = """# .immersa_cache

Everything Immersa knows about this project lives here: architecture, code logic, pricing and DevOps,
the build prompt, the plan, the chat with Claude, deploy files (deploy/) and tests.

- Don't delete this folder: the next time you import the project, everything is restored from here — no re-analysis.
- You can move it with the project and commit it to git — secrets (deploy/.env) are excluded via .gitignore.
- project.json and chat.json are rewritten by Immersa automatically.
"""


def cache_dir(work_dir: str | Path) -> Path:
    return Path(work_dir) / NAME


def ensure(work_dir: str | Path) -> Path | None:
    """Создать папку (и перенести старые .vrsb и deploy/, если они есть). None — если папки проекта нет."""
    wd = Path(work_dir)
    if not wd.is_dir():
        return None
    d = cache_dir(wd)
    fresh = not d.exists()
    d.mkdir(exist_ok=True)
    if fresh or not (d / "README.md").exists():
        (d / "README.md").write_text(README, encoding="utf-8")
    if not (d / ".gitignore").exists():
        (d / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    old = wd / ".vrsb"  # прежнее место
    if old.is_dir():
        for f in old.iterdir():
            if not (d / f.name).exists():
                try:
                    shutil.move(str(f), str(d / f.name))
                except OSError:
                    pass
        try:
            old.rmdir()
        except OSError:
            pass
    migrate_deploy(wd)
    return d


def migrate_deploy(wd: Path) -> None:
    """Старое место deploy/ в корне проекта → .immersa_cache/deploy (пути сборки в compose — поправить)."""
    old, new = wd / "deploy", cache_dir(wd) / "deploy"
    if not old.is_dir() or new.exists():
        return
    if not ((old / "docker-compose.yml").exists() or (old / "devops.json").exists() or (old / "DEVOPS.md").exists()):
        return  # чужая папка deploy — не трогаем
    try:
        shutil.move(str(old), str(new))
    except OSError:
        return
    for f in [new / "docker-compose.yml", *new.glob("*.dockerignore")]:
        if f.exists():
            t = f.read_text(encoding="utf-8", errors="replace")
            t = (t.replace("context: ..\n", "context: ../..\n").replace("context: ..\r\n", "context: ../..\r\n")
                 .replace('context: ".."', 'context: "../.."').replace("dockerfile: deploy/", f"dockerfile: {NAME}/deploy/")
                 .replace('dockerfile: "deploy/', f'dockerfile: "{NAME}/deploy/'))
            if f.suffix == ".dockerignore" and NAME not in t:
                t = t.rstrip() + f"\n{NAME}\n"
            f.write_text(t, encoding="utf-8")


def _write_json(f: Path, data) -> None:
    tmp = f.with_suffix(f.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def export(p: dict, chat: list[dict]) -> bool:
    d = ensure(p["workDir"])
    if not d:
        return False
    _write_json(d / "project.json", {"format": FORMAT, "app": "Immersa", "id": p["id"], "title": p["title"],
                                     "createdAt": p.get("createdAt"), "updatedAt": p.get("updatedAt"), "savedAt": int(time.time() * 1000),
                                     "sessionId": p.get("sessionId"), "board": p.get("board") or {}, "meta": p.get("meta") or {}})
    _write_json(d / "chat.json", chat)
    pr = ((p.get("meta") or {}).get("prompt") or {}).get("text")
    if pr:
        (d / "BUILD_PROMPT.md").write_text(pr, encoding="utf-8")
    return True


def read(work_dir: str | Path) -> dict | None:
    """project.json (+ chat из chat.json) или None, если кэша нет/он повреждён."""
    d = cache_dir(work_dir)
    try:
        data = json.loads((d / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("board"), dict):
        return None
    try:
        chat = json.loads((d / "chat.json").read_text(encoding="utf-8"))
        data["chat"] = chat if isinstance(chat, list) else []
    except (OSError, ValueError):
        data["chat"] = []
    return data


def mtime(work_dir: str | Path) -> float:
    try:
        return (cache_dir(work_dir) / "project.json").stat().st_mtime
    except OSError:
        return 0.0
