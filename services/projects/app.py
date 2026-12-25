"""projects — данные: проекты, архитектура, чат, настройки, папка проектов. Хранилище — SQLite."""
from __future__ import annotations

import json
import re
import os
import shutil
import sqlite3
import string
from contextlib import contextmanager
from pathlib import Path

from fastapi import Query, Request
from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import publish
from shared.config import DATA, HOME, IS_WIN, ROOT
from shared.schemas import empty_board, merge_positions, normalize_board
from shared.util import new_id, now_ms, slug
from shared import compiled as CO
from shared import kinds as KD
from shared import projcache as PC
import asyncio

app = make_app("projects")

# ---------------- .immersa_cache: всё о проекте — в папке самого проекта ----------------
DIRTY: set[str] = set()      # проекты, которые надо выгрузить в кэш
SEEN: dict[str, float] = {}  # время изменения project.json, которое мы уже знаем (записали или прочли)


def export_now(pid: str) -> None:
    try:
        p = load(pid)
    except AppError:
        return
    if PC.export(p, chat_of(pid, 5000)):
        SEEN[pid] = PC.mtime(p["workDir"])


async def _cache_loop() -> None:
    while True:
        await asyncio.sleep(1.5)
        for pid in list(DIRTY):
            DIRTY.discard(pid)
            try:
                await asyncio.to_thread(export_now, pid)
            except Exception as e:  # кэш не должен ронять сервис
                print("  .immersa_cache:", pid, e, flush=True)


@app.on_event("startup")
async def _cache_start():
    with db() as con:
        for r in con.execute("SELECT id FROM projects").fetchall():
            DIRTY.add(r["id"])  # у старых проектов появится папка, старые .vrsb и deploy/ переедут
    asyncio.get_running_loop().create_task(_cache_loop())


def restore_chat(pid: str, chat: list) -> int:
    with db() as con:
        have = {r["id"] for r in con.execute("SELECT id FROM messages WHERE project_id=?", (pid,)).fetchall()}
    n = 0
    for m in chat or []:
        if not isinstance(m, dict) or not m.get("role") or m.get("id") in have:
            continue
        extra = {k: v for k, v in m.items() if k not in ("id", "role", "text", "ts")} or None
        mid = m.get("id")
        if mid:
            with db() as con:  # такой id уже занят другим проектом (копия папки) — дадим новый
                if con.execute("SELECT 1 FROM messages WHERE id=?", (mid,)).fetchone():
                    mid = None
        add_message_row(pid, m["role"], m.get("text", ""), extra, m.get("ts"), mid)
        n += 1
    return n


def sync_in(p: dict) -> dict:
    """Если project.json в папке проекта новее базы (правили на другом ПК, перенесли папку) — берём оттуда."""
    mt = PC.mtime(p["workDir"])
    if not mt or SEEN.get(p["id"]) == mt:
        return p
    SEEN[p["id"]] = mt
    data = PC.read(p["workDir"])
    if not data or (data.get("updatedAt") or 0) <= (p.get("updatedAt") or 0):
        return p
    p["board"] = normalize_board(data["board"])
    p["meta"] = data.get("meta") or {}
    p["title"] = data.get("title") or p["title"]
    p["updatedAt"] = data["updatedAt"]
    with db() as con:
        con.execute("UPDATE projects SET title=?, updated_at=?, board=?, meta=? WHERE id=?",
                    (p["title"], p["updatedAt"], json.dumps(p["board"], ensure_ascii=False), json.dumps(p["meta"], ensure_ascii=False), p["id"]))
    restore_chat(p["id"], data.get("chat"))
    return p
DB = DATA / "vrsb.db"
LEGACY_ROOT = ROOT / "projects"


# ---------------- база ----------------
@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init_db() -> None:
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, work_dir TEXT NOT NULL,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, session_id TEXT, board TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL,
            ts INTEGER NOT NULL, extra TEXT);
        CREATE INDEX IF NOT EXISTS messages_project ON messages(project_id, ts);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        cols = {r[1] for r in con.execute("PRAGMA table_info(projects)")}
        if "meta" not in cols:  # миры: логика, DevOps, промпт, план; флаг «только чтение» для импортированных
            con.execute("ALTER TABLE projects ADD COLUMN meta TEXT")


def get_setting(key: str, default=None):
    with db() as con:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    with db() as con:
        con.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)))


def projects_root() -> Path:
    r = get_setting("projectsRoot")
    return Path(r) if r else LEGACY_ROOT


def root_ok() -> bool:
    """The projects folder was chosen and can be used here. After a move to another PC the setting still names a folder of the old one (C:\\Users\\old-name\\...): then it has to be chosen again."""
    r = get_setting("projectsRoot")
    try:
        return bool(r) and (Path(r).is_dir() or Path(r).parent.is_dir())
    except OSError:
        return False


def row_project(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "title": r["title"], "workDir": r["work_dir"], "createdAt": r["created_at"],
            "updatedAt": r["updated_at"], "sessionId": r["session_id"], "board": json.loads(r["board"]),
            "meta": json.loads(r["meta"]) if "meta" in r.keys() and r["meta"] else {}}


def load(pid: str) -> dict:
    with db() as con:
        r = con.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not r:
        raise AppError(404, "No such project")
    return row_project(r)


def save(p: dict) -> dict:
    p["updatedAt"] = now_ms()
    with db() as con:
        con.execute("UPDATE projects SET title=?, work_dir=?, updated_at=?, session_id=?, board=?, meta=? WHERE id=?",
                    (p["title"], p["workDir"], p["updatedAt"], p.get("sessionId"), json.dumps(p["board"], ensure_ascii=False),
                     json.dumps(p.get("meta") or {}, ensure_ascii=False), p["id"]))
    DIRTY.add(p["id"])
    return p


async def changed(p: dict, by: str | None = None, list_too: bool = False) -> None:
    await publish({"type": "project", "pid": p["id"], "updatedAt": p["updatedAt"], "by": by})
    if list_too:
        await publish({"type": "projects"})


def chat_of(pid: str, limit: int = 300) -> list[dict]:
    with db() as con:
        rows = con.execute("SELECT * FROM (SELECT rowid AS rid, * FROM messages WHERE project_id=? ORDER BY ts DESC, rowid DESC LIMIT ?) ORDER BY ts, rid",
                           (pid, limit)).fetchall()
    out = []
    for r in rows:
        m = {"id": r["id"], "role": r["role"], "text": r["text"], "ts": r["ts"]}
        if r["extra"]:
            m.update(json.loads(r["extra"]))
        out.append(m)
    return out


def unique_id(title: str) -> str:
    base = slug(title)
    pid, k = base, 2
    with db() as con:
        while con.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            pid = f"{base}-{new_id(2)}"
            k += 1
    return pid


def previous_id(work_dir: Path) -> str | None:
    """The id this folder had when it was deployed (saved next to the deploy files). A project that is re-imported keeps it, so the app's
    server address, port, folder and data stay attached to it. None when the folder never was deployed or the id is taken by another project."""
    try:
        pid = json.loads((work_dir / ".immersa_cache" / "deploy" / "compose-name.json").read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", pid):
        return None
    with db() as con:
        return None if con.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone() else pid


def insert_project(title: str, work_dir: Path, board: dict | None = None, session_id: str | None = None, meta: dict | None = None) -> dict:
    pid = previous_id(work_dir) or unique_id(title)
    t = now_ms()
    p = {"id": pid, "title": title or "New project", "workDir": str(work_dir), "createdAt": t, "updatedAt": t,
         "sessionId": session_id, "board": normalize_board(board or empty_board()), "meta": meta or {}}
    with db() as con:
        con.execute("INSERT INTO projects(id, title, work_dir, created_at, updated_at, session_id, board, meta) VALUES(?,?,?,?,?,?,?,?)",
                    (pid, p["title"], p["workDir"], t, t, session_id, json.dumps(p["board"], ensure_ascii=False),
                     json.dumps(p["meta"], ensure_ascii=False)))
    DIRTY.add(pid)
    return p


def add_message_row(pid: str, role: str, text: str, extra: dict | None = None, ts: int | None = None, mid: str | None = None) -> dict:
    msg = {"id": mid or new_id(), "role": role, "text": str(text), "ts": ts or now_ms(), **(extra or {})}
    with db() as con:
        con.execute("INSERT OR IGNORE INTO messages(id, project_id, role, text, ts, extra) VALUES(?,?,?,?,?,?)",
                    (msg["id"], pid, role, msg["text"], msg["ts"], json.dumps(extra, ensure_ascii=False) if extra else None))
        con.execute("UPDATE projects SET updated_at=? WHERE id=?", (now_ms(), pid))
    DIRTY.add(pid)
    return msg


# ---------------- миграция со старой Node-версии ----------------
def migrate_legacy() -> None:
    with db() as con:
        if con.execute("SELECT COUNT(*) FROM projects").fetchone()[0]:
            return
    src = DATA / "projects"
    if not src.exists():
        return
    imported = 0
    for f in sorted(src.glob("*.json")):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        wd = Path(j.get("workDir") or "")
        if not wd.is_absolute():
            wd = ROOT / wd
        with db() as con:
            con.execute("INSERT OR IGNORE INTO projects(id, title, work_dir, created_at, updated_at, session_id, board) VALUES(?,?,?,?,?,?,?)",
                        (j["id"], j.get("title") or j["id"], str(wd), j.get("createdAt") or now_ms(), j.get("updatedAt") or now_ms(),
                         j.get("sessionId"), json.dumps(normalize_board(j.get("board")), ensure_ascii=False)))
        for m in j.get("chat") or []:
            extra = {k: v for k, v in m.items() if k not in ("id", "role", "text", "ts")}
            add_message_row(j["id"], m.get("role", "system"), m.get("text", ""), extra or None, m.get("ts"), m.get("id"))
        imported += 1
    old_settings = DATA / "settings.json"
    if old_settings.exists():
        try:
            s = json.loads(old_settings.read_text(encoding="utf-8"))
            if s.get("projectsRoot"):
                set_setting("projectsRoot", s["projectsRoot"])
        except (OSError, ValueError):
            pass
    cur = DATA / "current.txt"
    if cur.exists():
        set_setting("current", cur.read_text(encoding="utf-8").strip())
    if imported:
        print(f"  migration: projects moved from the old version — {imported}", flush=True)


init_db()
migrate_legacy()


# ---------------- API: проекты ----------------
def summary(p: dict) -> dict:
    m = p.get("meta") or {}
    tiers = (m.get("devops") or {}).get("tiers") or []
    return {"id": p["id"], "title": p["title"], "updatedAt": p["updatedAt"], "cards": len(p["board"]["cards"]),
            "warnings": len(p["board"]["warnings"]), "missing": not Path(p["workDir"]).exists(), "workDir": p["workDir"],
            "summary": p["board"].get("summary", "")[:200], "readonly": bool(m.get("readonly")), "imported": bool(m.get("imported")),
            "modules": len((m.get("logic") or {}).get("modules") or []), "prices": [t.get("monthlyUsd") for t in tiers],
            "categories": [c["category"] for c in p["board"]["cards"]][:14], "kind": KD.valid(p["board"].get("kind"))}


@app.get("/projects")
async def list_projects():
    with db() as con:
        rows = con.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
    return {"projects": [summary(row_project(r)) for r in rows], "current": get_setting("current")}


class CreateIn(BaseModel):
    title: str = "New project"


@app.post("/projects")
async def create_project(b: CreateIn):
    title = (b.title or "New project").strip()[:60]
    if get_setting("projectsRoot") and not root_ok():
        raise AppError(409, f"The projects folder is not on this PC: {projects_root()}. Choose another one in ⚙ first.")
    root = projects_root()
    base = root / slug(title)
    d, k = base, 2
    while d.exists() and any(d.iterdir()):
        d = root / f"{base.name}-{k}"
        k += 1
    d.mkdir(parents=True, exist_ok=True)
    p = insert_project(title, d)
    set_setting("current", p["id"])
    await publish({"type": "projects"})
    await publish({"type": "current", "pid": p["id"]})
    return summary(p) | {"workDirAbs": p["workDir"]}


@app.get("/projects/{pid}")
async def get_project(pid: str, chat: int = 300):
    p = await asyncio.to_thread(sync_in, load(pid))
    wd = Path(p["workDir"])
    from .codemap import count_code
    return p | {"chat": chat_of(pid, chat), "workDirAbs": str(wd), "missing": not wd.exists(), "hasSpec": (wd / "SPEC.md").exists(),
                "codeFiles": count_code(str(wd)), **{("kind" if k == "kind" else "kind" + k.capitalize()): v for k, v in (await asyncio.to_thread(KD.resolve, p["board"], wd)).items()}}


class PatchIn(BaseModel):
    title: str | None = None
    sessionId: str | None = None
    clearSession: bool = False
    workDir: str | None = None


@app.patch("/projects/{pid}")
async def patch_project(pid: str, b: PatchIn, by: str | None = None):
    p = load(pid)
    if b.title:
        p["title"] = b.title.strip()[:60]
    if b.sessionId:
        p["sessionId"] = b.sessionId
    if b.clearSession:
        p["sessionId"] = None
    if b.workDir:
        p["workDir"] = b.workDir
    save(p)
    await changed(p, by, list_too=bool(b.title))
    return {"ok": True}


@app.post("/projects/{pid}/touch")
async def touch(pid: str):
    p = save(load(pid))
    await changed(p, list_too=True)
    return {"ok": True}


@app.put("/projects/{pid}/board")
async def put_board(pid: str, board: dict, by: str | None = None):
    """Доска от клиента (VR/ПК): координаты, сетап, ручные правки."""
    p = load(pid)
    p["board"] = normalize_board(board)
    save(p)
    await changed(p, by)
    return {"updatedAt": p["updatedAt"]}


@app.post("/projects/{pid}/board/apply")
async def apply_board(pid: str, board: dict):
    """Архитектура от Claude или из версии Git: координаты карточек сохраняются, выбранный сетап — тоже."""
    p = load(pid)
    nb = normalize_board(board | {"activeSetup": p["board"].get("activeSetup", "mid")})
    p["board"] = merge_positions(nb, p["board"])
    if not p["title"] or p["title"] == "New project":
        p["title"] = p["board"]["title"] or p["title"]
    save(p)
    await changed(p, list_too=True)
    return {"ok": True, "cards": len(p["board"]["cards"])}


class MessageIn(BaseModel):
    role: str
    text: str
    extra: dict | None = None


@app.post("/projects/{pid}/messages")
async def add_message(pid: str, b: MessageIn):
    load(pid)
    msg = add_message_row(pid, b.role, b.text, b.extra)
    await publish({"type": "chat", "pid": pid, "msg": msg})
    return msg


@app.delete("/projects/{pid}")
async def delete_project(pid: str):
    """Forget the project: its chat, architecture and settings leave Immersa. The folder with the code (and its .immersa_cache) is never touched,
    so importing the folder again brings everything back."""
    p = load(pid)
    with db() as con:
        con.execute("DELETE FROM messages WHERE project_id=?", (pid,))
        con.execute("DELETE FROM projects WHERE id=?", (pid,))
    DIRTY.discard(pid)
    SEEN.pop(pid, None)
    if get_setting("current") == pid:
        with db() as con:
            r = con.execute("SELECT id FROM projects ORDER BY updated_at DESC LIMIT 1").fetchone()
        set_setting("current", r["id"] if r else "")
    await publish({"type": "projects"})
    if get_setting("current"):
        await publish({"type": "current", "pid": get_setting("current")})
    return {"ok": True, "workDir": p["workDir"]}


@app.post("/projects/{pid}/newchat")
async def new_chat(pid: str, ch: str = "arch"):
    """A fresh conversation: the Claude session, its summary and the context meter are reset; the old messages stay above a divider.
    ch = devops / tests: only that chat's own session is reset (the architecture chat is not touched)."""
    p = load(pid)
    if ch in ("devops", "tests"):
        m = p.get("meta") or {}
        ss = {k: v for k, v in (m.get("sessions") or {}).items() if k != ch}
        m["sessions"] = ss
        if not ss:
            m.pop("sessions", None)
        p["meta"] = m
        save(p)
        msg = add_message_row(pid, "system", "New chat", {"divider": True, "ch": ch})
        await publish({"type": "chat", "pid": pid, "msg": msg})
        await changed(p, None)
        return {"ok": True}
    p["sessionId"] = None
    m = p.get("meta") or {}
    m.pop("summary", None)
    m.pop("ctx", None)
    m.pop("plan", None)
    p["meta"] = m
    save(p)
    msg = add_message_row(pid, "system", "New chat", {"divider": True})
    await publish({"type": "chat", "pid": pid, "msg": msg})
    await changed(p, None)
    return {"ok": True}


@app.get("/projects/{pid}/spec")
async def get_spec(pid: str):
    f = Path(load(pid)["workDir"]) / "SPEC.md"
    if not f.exists():
        raise AppError(404, "No spec yet")
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(f.read_text(encoding="utf-8", errors="replace"))


# ---------------- миры: логика, DevOps, промпт, план ----------------
META_KEYS = {"sessions", "logic", "devops", "prompt", "plan", "readonly", "deploy", "summary", "ctx", "addons", "hygiene", "codeTests", "compiled"}


@app.put("/projects/{pid}/meta/{key}")
async def put_meta(pid: str, key: str, request: Request, by: str | None = None):
    body = await request.body()
    value = json.loads(body) if body.strip() else None
    if key not in META_KEYS:
        raise AppError(400, "Unknown section")
    p = load(pid)
    m = p.setdefault("meta", {})
    if value is None:
        m.pop(key, None)
    else:
        m[key] = value
    save(p)
    await changed(p, by, list_too=key in ("devops", "logic", "readonly"))
    return {"ok": True}


class ImportIn(BaseModel):
    path: str
    compiled: bool = False  # a finished program (.exe, .dll, .jar...), not source code
    title: str | None = None
    kind: str | None = None  # what the person says it is (web, bot, tests...); empty = Immersa decides from the folder and the AI confirms


@app.get("/detect-kind")  # not under /projects/: "/projects/{pid}" would swallow it
async def detect_kind(path: str):
    """A guess of what the folder is, shown in the Import dialog before anything is linked."""
    d = Path(path).expanduser()
    if not d.is_absolute() or not d.exists():
        raise AppError(400, f"Folder not found: {path}")
    comp = await asyncio.to_thread(CO.look, d)
    if not d.is_dir():
        if not comp["compiled"]:
            raise AppError(400, "This file is not a program. Choose a folder, or an .exe, .dll, .jar or .apk file.")
        return {"kind": "", "reason": "", "title": "", "codeFiles": 0, "compiled": comp}
    from .codemap import count_code
    k, why = await asyncio.to_thread(KD.detect, d)
    return {"kind": k, "reason": why, "title": KD.KINDS[k]["title"] if k else "", "codeFiles": await asyncio.to_thread(count_code, str(d.resolve())), "compiled": comp}


async def import_program(d: Path, title: str | None) -> dict:
    """A compiled program gets a project folder of its own: nothing is ever written next to the program (it may be in Program Files)."""
    if not d.is_absolute() or not d.exists():
        raise AppError(400, f"Folder not found: {d}")
    d = d.resolve()
    look = await asyncio.to_thread(CO.look, d)
    if not look["compiled"]:
        raise AppError(400, "There is no program here: no .exe, .jar, .apk or Linux program was found. Choose the folder the program is installed in.")
    with db() as con:
        rows = [row_project(r) for r in con.execute("SELECT * FROM projects").fetchall()]
    p = next((x for x in rows if ((x.get("meta") or {}).get("compiled") or {}).get("program") == str(d)), None)
    created = p is None
    if created:
        if get_setting("projectsRoot") and not root_ok():
            raise AppError(409, f"The projects folder is not on this PC: {projects_root()}. Choose another one in ⚙ first.")
        name = " ".join((title or (d.stem if d.is_file() else d.name)).split())[:60] or "Program"
        root = projects_root()
        if d.is_dir() and (root.resolve() == d or d in root.resolve().parents):
            raise AppError(400, "This folder contains your projects. Choose the folder of one program.")
        base = root / (slug(name) + "-architecture")
        w, k = base, 2
        while w.exists() and any(w.iterdir()):
            w, k = root / f"{base.name}-{k}", k + 1
        w.mkdir(parents=True, exist_ok=True)
        (w / ".gitignore").write_text("# code restored from somebody's program: it stays on this PC and is never published\nrecovered/\nbuild/\n", encoding="utf-8")
        p = insert_project(name, w, meta={"readonly": True, "compiled": {"program": str(d), "main": look["main"]}})
    set_setting("current", p["id"])
    await publish({"type": "projects"})
    await publish({"type": "current", "pid": p["id"]})
    return summary(p) | {"created": created, "restored": False, "compiled": True}


@app.post("/projects/import")
async def import_project(b: ImportIn):
    d = Path(b.path).expanduser()
    if b.compiled:
        return await import_program(d, b.title)
    if not d.is_absolute() or not d.is_dir():
        raise AppError(400, f"Folder not found: {b.path}")
    d = d.resolve()
    with db() as con:
        r = con.execute("SELECT * FROM projects WHERE work_dir=?", (str(d),)).fetchone()
    restored = False
    if r:
        p = sync_in(row_project(r))
        created = False
        m0 = p.get("meta") or {}
        if m0.get("imported") and m0.get("readonly") and not m0.get("roMigrated"):  # раньше импорт был только для чтения
            m0["readonly"] = False; m0["roMigrated"] = True; p["meta"] = m0; save(p)
    else:
        cached = PC.read(d)
        if cached:  # проект уже был у нас — берём всё из .immersa_cache, архитектуру заново не строим
            meta = {**(cached.get("meta") or {}), "imported": True}
            meta.setdefault("readonly", False)
            p = insert_project((cached.get("title") or b.title or d.name)[:60], d, board=cached["board"],
                               session_id=cached.get("sessionId"), meta=meta)
            restore_chat(p["id"], cached.get("chat"))
            add_message_row(p["id"], "system", "Project restored from .immersa_cache — architecture, logic, DevOps and chat are all back.")
            restored = True
        else:
            p = insert_project((b.title or d.name)[:60], d, meta={"readonly": False, "imported": True})
        created = True
    chosen = KD.valid(b.kind)
    if chosen and p["board"].get("kind") != chosen:  # the person said what it is: it is kept, whatever the AI's architecture says later
        p["board"]["kind"], p["board"]["kindBy"] = chosen, "user"
        save(p)
    set_setting("current", p["id"])
    await publish({"type": "projects"})
    await publish({"type": "current", "pid": p["id"]})
    return summary(p) | {"created": created, "restored": restored}


@app.get("/projects/{pid}/codemap")
async def codemap(pid: str, force: bool = False):
    import asyncio
    from .codemap import get_map
    wd = load(pid)["workDir"]
    if not Path(wd).exists():
        raise AppError(409, f"Project folder not found: {wd}")
    return await asyncio.to_thread(get_map, wd, force)


@app.get("/projects/{pid}/testmap")
async def testmap(pid: str, force: bool = False):
    """Every automated test and what it calls (static reading, nothing is run)."""
    import asyncio
    from .testmap import get_map as get_test_map
    wd = load(pid)["workDir"]
    if not Path(wd).exists():
        raise AppError(409, f"Project folder not found: {wd}")
    return await asyncio.to_thread(get_test_map, wd, force)


@app.get("/projects/{pid}/file")
async def project_file(pid: str, path: str):
    import asyncio
    from .codemap import read_file
    try:
        return await asyncio.to_thread(read_file, load(pid)["workDir"], path)
    except FileNotFoundError:
        raise AppError(404, "File not found")
    except ValueError as e:
        raise AppError(400, str(e))


# ---------------- API: текущий проект и настройки ----------------
class CurrentIn(BaseModel):
    pid: str


@app.post("/current")
async def set_current(b: CurrentIn):
    load(b.pid)
    set_setting("current", b.pid)
    await publish({"type": "current", "pid": b.pid})
    return {"ok": True}


@app.get("/settings")
async def get_settings():
    return {"projectsRoot": str(projects_root()), "rootChosen": root_ok(), "rootMissing": bool(get_setting("projectsRoot")) and not root_ok(),
            "suggestedRoot": str(HOME / "Projects")}


@app.get("/fs/dirs")
async def fs_dirs(path: str | None = Query(None)):
    d = Path(path).expanduser().resolve() if path else HOME
    try:
        dirs = sorted((e.name for e in os.scandir(d) if e.is_dir() and not e.name.startswith((".", "$"))), key=str.lower)
    except OSError as e:
        raise AppError(400, f"No access to the folder: {e.strerror or e}")
    drives = [f"{l}:\\" for l in string.ascii_uppercase if os.path.exists(f"{l}:\\")] if IS_WIN else ["/"]
    parent = str(d.parent) if d.parent != d else None
    return {"path": str(d), "parent": parent, "dirs": dirs, "drives": drives, "home": str(HOME)}


def session_dir(abs_path: str) -> Path:
    import re
    return HOME / ".claude" / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", abs_path)


def copy_session(p: dict, src_dir: str, dst_dir: str) -> None:
    """Сессия Claude Code привязана к папке — копируем её, чтобы чат продолжался после переноса."""
    if not p.get("sessionId"):
        return
    src = session_dir(src_dir) / f"{p['sessionId']}.jsonl"
    try:
        if src.exists():
            dst = session_dir(dst_dir)
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst / src.name)
    except OSError:
        pass


def relink(p: dict, root: Path) -> bool:
    if (p.get("meta") or {}).get("imported"):
        return False
    cur = Path(p["workDir"])
    if cur.exists():
        return False
    cand = root / cur.name
    if not cand.exists():
        return False
    copy_session(p, str(cur), str(cand))
    p["workDir"] = str(cand)
    save(p)
    return True


def move(p: dict, root: Path) -> bool:
    if (p.get("meta") or {}).get("imported"):
        return False  # импортированный проект живёт там, где был
    src = Path(p["workDir"])
    if not src.exists():
        return relink(p, root)
    if src.parent.resolve() == root.resolve():
        return False
    dst, k = root / src.name, 2
    while dst.exists():
        dst = root / f"{src.name}-{k}"
        k += 1
    shutil.move(str(src), str(dst))
    copy_session(p, str(src), str(dst))
    p["workDir"] = str(dst)
    save(p)
    return True


class RootIn(BaseModel):
    projectsRoot: str
    moveExisting: bool = False
    busy: list[str] = []


@app.post("/settings/projects-root")
async def set_projects_root(b: RootIn):
    root = Path(b.projectsRoot).expanduser()
    if not root.is_absolute():
        raise AppError(400, "Enter the full folder path")
    root.mkdir(parents=True, exist_ok=True)
    set_setting("projectsRoot", str(root))
    moved, failed = [], []
    with db() as con:
        all_p = [row_project(r) for r in con.execute("SELECT * FROM projects").fetchall()]
    for p in all_p:
        try:
            if relink(p, root):
                moved.append(p["title"])
        except OSError as e:
            failed.append(f"{p['title']}: {e}")
    if b.moveExisting:
        for p in all_p:
            if p["id"] in b.busy:
                failed.append(f"{p['title']}: Claude is working")
                continue
            try:
                if move(p, root):
                    moved.append(p["title"])
            except OSError as e:
                failed.append(f"{p['title']}: {e.strerror or e}")
    await publish({"type": "projects"})
    cur = get_setting("current")
    if cur:
        await publish({"type": "project", "pid": cur, "updatedAt": now_ms()})
    return {"projectsRoot": str(root), "moved": moved, "failed": failed}
