"""gateway — единственный вход из сети: PIN, фронтенд, API для VR/ПК, шина событий (SSE)."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import subprocess
import secrets
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from shared.app import AppError, make_app
from shared.client import ServiceError, activity, call
from shared.config import DATA, FROZEN, FULL_ACCESS, HOME, HTTP_PORT, HTTPS_PORT, INTERNAL_TOKEN, KEYS, RES, ROOT, VERSION, WEB, env_value, set_env

DEFAULT_REPO = "Drag-GameStudio/immersa"
from shared.util import lan_ips, now_ms

app = make_app("gateway", internal_only=False)

# Реестр Windows часто отдаёт .js как text/plain — тогда браузер не запускает модули. Задаём типы явно.
for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"), (".html", "text/html"),
                    (".json", "application/json"), (".svg", "image/svg+xml"), (".wav", "audio/wav"), (".woff2", "font/woff2")):
    mimetypes.add_type(_type, _ext)

# ---------------- PIN ----------------
PIN_FILE = DATA / "pin.txt"
PIN = PIN_FILE.read_text(encoding="utf-8").strip() if PIN_FILE.exists() else ""
if not PIN:
    PIN = str(secrets.randbelow(900000) + 100000)
    PIN_FILE.write_text(PIN, encoding="utf-8")
_fails: dict[str, list] = {}


def is_local(req: Request) -> bool:
    return (req.client.host if req.client else "") in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def pin_ok(req: Request) -> bool:
    if is_local(req):
        return True
    ip = req.client.host if req.client else "?"
    n, until = _fails.get(ip, [0, 0])
    if until > time.time():
        raise AppError(429, "Too many wrong PINs — wait 10 minutes")
    pin = req.headers.get("x-pin") or req.query_params.get("pin")
    if pin and secrets.compare_digest(pin, PIN):
        _fails.pop(ip, None)
        return True
    if pin:
        n += 1
        _fails[ip] = [0, time.time() + 600] if n >= 10 else [n, 0]
    return False


@app.middleware("http")
async def auth(request: Request, call_next):
    p = request.url.path
    if p.startswith("/internal/"):
        if request.headers.get("x-internal-token") != INTERNAL_TOKEN:
            return JSONResponse({"error": "forbidden"}, status_code=403)
    elif p.startswith("/api/") and p != "/api/auth":
        try:
            if not pin_ok(request):
                return JSONResponse({"error": "pin"}, status_code=401)
        except AppError as e:
            return JSONResponse({"error": e.message}, status_code=e.status)
    return await call_next(request)


@app.post("/api/auth")
async def api_auth(request: Request):
    b = await request.json()
    pin = str(b.get("pin") or "")
    ok = pin_ok(_FakeReq(request, pin))
    return {"ok": True} if ok else JSONResponse({"error": "Wrong PIN"}, status_code=401)


class _FakeReq:
    """Запрос с подставленным PIN (для /api/auth)."""
    def __init__(self, req: Request, pin: str):
        self.client, self.headers, self.query_params = req.client, {"x-pin": pin}, {}


# ---------------- шина событий ----------------
clients: set[asyncio.Queue] = set()
activity_log: list[dict] = []
seq = 0


def broadcast(obj: dict) -> None:
    data = json.dumps(obj, ensure_ascii=False)
    for q in list(clients):
        if q.qsize() < 1000:
            q.put_nowait(data)


@app.post("/internal/events")
async def internal_events(request: Request):
    global seq
    e = await request.json()
    if e.get("type") == "activity":
        seq += 1
        ev = {"seq": seq, "pid": e.get("pid"), "job": e.get("job"), "kind": e.get("kind"), "text": str(e.get("text", ""))[:800], "ts": now_ms()}
        activity_log.append(ev)
        del activity_log[:-3000]
        broadcast({"type": "activity", "ev": ev})
    else:
        broadcast(e)
    return {"ok": True}


@app.get("/api/events")
async def events(request: Request):
    q: asyncio.Queue = asyncio.Queue()
    clients.add(q)

    async def gen():
        try:
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            clients.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


# ---------------- API для VR и ПК (контракт прежней версии) ----------------
def client_id(req: Request) -> str | None:
    return req.headers.get("x-client")


async def runs() -> dict:
    try:
        return await call("agent", "GET", "/runs")
    except ServiceError:
        return {}


@app.get("/api/info")
async def info(request: Request):
    settings, speech, git = await asyncio.gather(call("projects", "GET", "/settings"), _safe(call("speech", "GET", "/info")),
                                                 _safe(call("vcs", "GET", "/health/git")))
    return {"engine": "Claude Code", "fullAccess": FULL_ACCESS, "stt": (speech or {}).get("model"), "hasKey": bool((speech or {}).get("ready")),
            "ips": lan_ips(), "httpPort": HTTP_PORT, "httpsPort": HTTPS_PORT, "pin": PIN if is_local(request) else None, "home": str(HOME),
            "git": bool((git or {}).get("git")), "architecture": "FastAPI · 5 services", **settings}


async def _safe(coro):
    try:
        return await coro
    except ServiceError:
        return None


@app.get("/api/projects")
async def projects():
    r, active = await asyncio.gather(call("projects", "GET", "/projects"), runs())
    for p in r["projects"]:
        p["busy"] = p["id"] in active
    return r


@app.post("/api/projects")
async def create_project(request: Request):
    b = await request.json()
    title = " ".join(str(b.get("title") or "").split())
    if not title:
        raise AppError(400, "Give the project a name")
    p = await call("projects", "POST", "/projects", json={"title": title})
    await _safe(call("vcs", "POST", f"/repos/{p['id']}/ensure", timeout=120))
    return {"id": p["id"]}


@app.post("/api/current")
async def set_current(request: Request):
    return await call("projects", "POST", "/current", json=await request.json())


@app.post("/api/stt")
async def stt(request: Request):
    return await call("speech", "POST", "/stt", json=await request.json(), timeout=90)


@app.get("/api/fs/dirs")
async def fs_dirs(request: Request, path: str | None = None):
    if not is_local(request) and not FULL_ACCESS:  # с полным доступом Claude и так видит весь ПК — выбор папки из шлема не расширяет права
        raise AppError(403, "Folder selection is only available on the PC itself")
    return await call("projects", "GET", "/fs/dirs", params={"path": path} if path else None)


@app.post("/api/import")
async def import_project(request: Request):
    """Импорт готового проекта: папка подключается ТОЛЬКО ДЛЯ ЧТЕНИЯ, Claude сам разбирает архитектуру и логику."""
    b = await request.json()
    if not is_local(request) and not FULL_ACCESS:
        raise AppError(403, "Import is only available on the PC itself")
    p = await call("projects", "POST", "/projects/import", json={"path": b.get("path") or "", "title": b.get("title"), "kind": b.get("kind") or None, "compiled": bool(b.get("compiled"))})
    if p.get("compiled"):
        if p.get("created") or not p.get("cards"):
            await _safe(call("agent", "POST", "/runs", json={"pid": p["id"], "kind": "compiled"}))
        return p
    if b.get("analyze", True) and not p.get("restored") and (p.get("created") or not p.get("cards")):
        await _safe(call("agent", "POST", "/runs", json={"pid": p["id"], "kind": "analyze"}))
    return p


@app.get("/api/import/detect")
async def import_detect(request: Request, path: str):
    """What the folder looks like (web app, bot, script, tests...), for the Import dialog."""
    if not is_local(request) and not FULL_ACCESS:
        raise AppError(403, "Import is only available on the PC itself")
    return await call("projects", "GET", "/detect-kind", params={"path": path})


@app.get("/api/re/tools")
async def re_tools():
    return await call("agent", "GET", "/re/tools")


@app.get("/api/models")
async def models_get():
    return await call("agent", "GET", "/models")


@app.put("/api/models")
async def models_put(request: Request):
    return await call("agent", "PUT", "/models", json=await request.json())


@app.get("/api/deploy/tools")
async def deploy_tools(force: bool = False):
    return await call("agent", "GET", "/deploy/tools", params={"force": str(force).lower()}, timeout=90)


@app.get("/api/p/{pid}/hosting")
async def hosting_status(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/status", timeout=30)


@app.post("/api/p/{pid}/hosting/down")
async def hosting_down(pid: str):
    return await call("agent", "POST", f"/deploy/{pid}/down", timeout=240)


@app.get("/api/p/{pid}/volumes")
async def volumes_list(pid: str, target: str = "local"):
    return await call("agent", "GET", f"/deploy/{pid}/volumes", params={"target": target}, timeout=120)


@app.post("/api/p/{pid}/volumes/{action}")
async def volumes_action(pid: str, action: str, request: Request):
    if action not in ("adopt", "dismiss", "delete"):
        raise AppError(404, "unknown action")
    b = await request.json()
    return await call("agent", "POST", f"/deploy/{pid}/volumes/{action}", timeout=180,
                      json={k: str(b.get(k) or "")[:200] for k in ("target", "project", "name")})


@app.post("/api/p/{pid}/test/{target}")
async def test_deployed(pid: str, target: str):
    if target not in ("local", "oracle"):
        raise AppError(400, "target: local or oracle")
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "test", "text": target})


@app.get("/api/p/{pid}/test-settings")
async def test_settings_get(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/test-settings", timeout=15)


@app.put("/api/p/{pid}/test-settings")
async def test_settings_put(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/test-settings", json={k: b[k] for k in ("preDeploy", "local", "public") if k in b}, timeout=15)


@app.post("/api/p/{pid}/suite/{target}")
async def run_saved_suite(pid: str, target: str):
    """Run only the saved scenario tests (tests.json): no Claude, no tokens."""
    if target not in ("local", "oracle", "auto"):
        raise AppError(400, "target: local, oracle or auto")
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "suite", "text": target})


@app.post("/api/p/{pid}/tests/ignore")
async def ignore_tests(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/tests-ignore", json={"names": [str(x) for x in b.get("names") or []][:200], "on": bool(b.get("on", True))}, timeout=15)


@app.post("/api/p/{pid}/tests/sweep")
async def sweep_tests(pid: str, b: dict):
    """Delete the leftover test data (rows with the tests' unique markers) from the database of this PC / the server."""
    return await call("agent", "POST", f"/deploy/{pid}/sweep", json={"target": "oracle" if b.get("target") == "oracle" else "local"}, timeout=120)


@app.post("/api/p/{pid}/tests/fix")
async def fix_tests(pid: str, b: dict):
    """Claude fixes the failed tests on this PC (all of them, or only the named ones), then the tests run again."""
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "fixtests", "text": "\n".join(str(x) for x in (b.get("names") or [])[:60])})


@app.get("/api/catalog")
async def catalog():
    return await call("agent", "GET", "/catalog", timeout=10)


@app.post("/api/p/{pid}/cleanup")
async def deploy_cleanup(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/cleanup", json=b, timeout=900)


@app.post("/api/servers/prune")
async def servers_prune(b: dict):
    return await call("agent", "POST", "/servers/prune", json=b, timeout=900)


@app.get("/api/servers")
async def servers():
    return await call("agent", "GET", "/servers", timeout=90)


@app.get("/api/p/{pid}/deploy-arch")
async def deploy_arch(pid: str, live: int = 0):
    return await call("agent", "GET", f"/deploy/{pid}/arch", params={"live": live}, timeout=90)


@app.post("/api/p/{pid}/deploy-arch/sync")
async def deploy_arch_sync(pid: str):
    return await call("agent", "POST", f"/deploy/{pid}/arch/sync")


@app.post("/api/p/{pid}/loadtest")
async def loadtest_start(pid: str, request: Request):
    return await call("agent", "POST", f"/deploy/{pid}/loadtest", json=await request.json(), timeout=30)


@app.get("/api/p/{pid}/loadtest")
async def loadtest_status(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/loadtest", timeout=15)


@app.post("/api/p/{pid}/loadtest/stop")
async def loadtest_stop(pid: str):
    return await call("agent", "POST", f"/deploy/{pid}/loadtest/stop", timeout=15)


@app.post("/api/p/{pid}/deploy-arch/verify")
async def deploy_arch_verify(pid: str):
    return await call("agent", "POST", f"/deploy/{pid}/arch/verify", timeout=30)


@app.get("/api/p/{pid}/secrets")
async def secrets_list(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/secrets", timeout=20)


@app.put("/api/p/{pid}/secrets")
async def secrets_put(pid: str, request: Request):
    return await call("agent", "PUT", f"/deploy/{pid}/secrets", json=await request.json(), timeout=20)


@app.post("/api/p/{pid}/secrets/bulk")
async def secrets_bulk(pid: str, request: Request):
    return await call("agent", "POST", f"/deploy/{pid}/secrets/bulk", json=await request.json(), timeout=20)


@app.delete("/api/p/{pid}/secrets/{name}")
async def secrets_delete(pid: str, name: str):
    return await call("agent", "DELETE", f"/deploy/{pid}/secrets/{name}", timeout=20)


@app.post("/api/p/{pid}/secrets/{name}/generate")
async def secrets_generate(pid: str, name: str):
    return await call("agent", "POST", f"/deploy/{pid}/secrets/{name}/generate", timeout=20)


@app.get("/api/p/{pid}/secrets/{name}/reveal")
async def secrets_reveal(pid: str, name: str):
    return await call("agent", "GET", f"/deploy/{pid}/secrets/{name}/reveal", timeout=20)


@app.post("/api/p/{pid}/probe")
async def deploy_probe(pid: str, request: Request):
    return await call("agent", "POST", f"/deploy/{pid}/probe", json=await request.json(), timeout=60)


@app.get("/api/p/{pid}/deploy-logs")
async def deploy_logs(pid: str, service: str = "", tail: int = 120):
    return await call("agent", "GET", f"/deploy/{pid}/logs", params={"service": service, "tail": tail}, timeout=90)


@app.post("/api/server/cleanup")
async def server_cleanup(b: dict):
    return await call("agent", "POST", "/server/cleanup", json=b, timeout=700)


@app.get("/api/server/stats")
async def server_stats():
    return await call("agent", "GET", "/server/stats", timeout=60)


@app.get("/api/server/status")
async def oracle_status():
    return await call("agent", "GET", "/server/status", timeout=30)


@app.post("/api/p/{pid}/oracle/down")
async def oracle_down(pid: str):
    return await call("agent", "POST", f"/oracle/{pid}/down", timeout=240)


@app.post("/api/deploy/tools/{key}/{action}")
async def deploy_tool_action(key: str, action: str):
    """Вход в облако/установка CLI открывает окно на ПК — пользователь подтверждает вход в браузере."""
    return await call("agent", "POST", f"/deploy/tools/{key}/{action}")


@app.post("/api/tts")
async def tts(request: Request):
    return await call("speech", "POST", "/tts", json=await request.json(), timeout=60)


@app.post("/api/settings")
async def settings(request: Request):
    if not is_local(request):
        raise AppError(403, "Settings can only be changed on the PC itself")
    b = await request.json()
    if not b.get("projectsRoot"):
        raise AppError(400, "Enter the full folder path")
    r = await call("projects", "POST", "/settings/projects-root",
                   json={"projectsRoot": b["projectsRoot"], "moveExisting": bool(b.get("moveExisting")), "busy": list((await runs()).keys())},
                   timeout=600)
    plist = await call("projects", "GET", "/projects")
    for p in plist["projects"]:
        if not p["missing"]:
            await _safe(call("vcs", "POST", f"/repos/{p['id']}/ensure", timeout=120))
    return r


@app.get("/api/p/{pid}")
async def get_project(pid: str):
    p, active = await asyncio.gather(call("projects", "GET", f"/projects/{pid}"), runs())
    wd = p["workDirAbs"]
    p["busy"] = active.get(pid)
    p["resumeCmd"] = f'cd /d "{wd}" && claude --resume {p["sessionId"]}' if p.get("sessionId") else None
    return p


@app.patch("/api/p/{pid}")
async def patch_project(pid: str, request: Request):
    b = await request.json()
    return await call("projects", "PATCH", f"/projects/{pid}", json={"title": b.get("title")}, params={"by": client_id(request) or ""})


@app.put("/api/p/{pid}/board")
async def put_board(pid: str, request: Request):
    return await call("projects", "PUT", f"/projects/{pid}/board", json=await request.json(), params={"by": client_id(request) or ""})


@app.post("/api/p/{pid}/chat")
async def chat(pid: str, request: Request):
    b = await request.json()
    text = str(b.get("text") or "").strip()
    if not text and b.get("audio"):
        await activity(pid, "stt", "info", "transcribing speech…")
        text = (await call("speech", "POST", "/stt", json={"audio": b["audio"]}, timeout=90))["text"]
    images = [i for i in (b.get("images") or []) if isinstance(i, dict) and str(i.get("data") or "").startswith("data:image/")][:4]
    if not text and not images:
        raise AppError(400, "Empty message")
    if text:  # an API key typed or dictated into the chat is saved as a secret and never reaches the history, Claude or Git
        try:
            text = (await call("agent", "POST", f"/deploy/{pid}/secrets/extract", json={"text": text}, timeout=20))["text"]
        except Exception:  # noqa: BLE001 — if the check is down, do not lose the message
            pass
    await call("agent", "POST", "/runs", json={"pid": pid, "kind": "chat", "text": text, "cardId": b.get("cardId"), "images": images or None, "ch": b.get("ch") if b.get("ch") in ("devops", "tests") else "arch"}, timeout=60)
    return {"ok": True, "text": text}


@app.post("/api/p/{pid}/spec")
async def spec(pid: str):
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "spec"})


@app.get("/api/p/{pid}/spec")
async def get_spec(pid: str):
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(await call("projects", "GET", f"/projects/{pid}/spec"))


@app.post("/api/p/{pid}/implement")
async def implement(pid: str):
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "implement"})


@app.post("/api/p/{pid}/approve")
async def approve(pid: str, request: Request):
    b = await request.json()
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "approve", "planId": b.get("planId"), "strong": bool(b.get("strong"))})


@app.get("/api/p/{pid}/deploy-changes")
async def deploy_changes(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/changes", timeout=120)


@app.get("/api/usage")
async def usage(pid: str | None = None):
    return await call("agent", "GET", "/usage" + (f"?pid={pid}" if pid else ""))


@app.get("/api/usage/report")
async def usage_report(days: int = 30, pid: str | None = None):
    """Where the tokens and money go, per kind of run (count, total, average, steps per run, share served from the prompt cache)."""
    return await call("agent", "GET", "/usage/report", params={"days": days, **({"pid": pid} if pid else {})})


@app.post("/api/p/{pid}/reject")
async def reject(pid: str):
    return await call("agent", "POST", f"/plans/{pid}/reject")


@app.post("/api/p/{pid}/run/port")
async def run_port(pid: str, request: Request):
    """The program in another language: {"lang": "cpp" | "python" | "rust", "limit": how many steps now, 0 for all}"""
    b = await request.json()
    lang, limit = (b.get("lang"), b.get("limit") or 0) if isinstance(b, dict) else (None, 0)
    if lang not in ("cpp", "python", "rust") or not isinstance(limit, int) or not 0 <= limit <= 10000:
        raise AppError(400, "Choose C++, Python or Rust")
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": "port", "lang": lang, "limit": limit})


@app.post("/api/p/{pid}/run/{kind}")
async def run_kind(pid: str, kind: str):
    if kind not in ("compiled", "rebuild", "analyze", "analyze_ai", "logic", "devops", "deploy", "docker", "cloud", "oracle", "tests", "local", "moretests", "codetests", "codetests_write"):
        raise AppError(400, "Unknown task")
    return await call("agent", "POST", "/runs", json={"pid": pid, "kind": kind})


@app.post("/api/p/{pid}/prompt")
async def make_prompt(pid: str):
    return await call("agent", "POST", f"/prompt/{pid}")


@app.get("/api/p/{pid}/codemap")
async def codemap(pid: str, force: bool = False):
    return await call("projects", "GET", f"/projects/{pid}/codemap", params={"force": str(force).lower()}, timeout=120)


@app.get("/api/p/{pid}/testmap")
async def testmap(pid: str, force: bool = False):
    return await call("projects", "GET", f"/projects/{pid}/testmap", params={"force": str(force).lower()}, timeout=120)


@app.get("/api/p/{pid}/file")
async def project_file(pid: str, path: str):
    return await call("projects", "GET", f"/projects/{pid}/file", params={"path": path})


@app.get("/api/p/{pid}/program")
async def program_state(pid: str):
    """A compiled program: what is changed and whether the changed copy is up to date."""
    return await call("agent", "GET", f"/program/{pid}")


@app.get("/api/p/{pid}/program/port")
async def port_state(pid: str):
    return await call("agent", "GET", f"/program/{pid}/port", timeout=120)


@app.post("/api/p/{pid}/program/{action}")
async def program_action(pid: str, action: str, request: Request):
    if action not in ("start", "undo", "open", "port-start", "port-open"):
        raise AppError(404, "Unknown action")
    if not is_local(request):
        raise AppError(403, "The changed program can be started and opened only on the PC itself")
    b = await request.json() if action in ("undo", "port-start", "port-open") else {}
    return await call("agent", "POST", f"/program/{pid}/{action}", json=b if isinstance(b, dict) else {}, timeout=200)  # Windows may ask for administrator rights: the answer takes time


@app.put("/api/p/{pid}/readonly")
async def set_readonly(pid: str, request: Request):
    if not is_local(request):
        raise AppError(403, "Edit permissions can only be changed on the PC itself")
    b = await request.json()
    await call("projects", "PUT", f"/projects/{pid}/meta/readonly", json=bool(b.get("readonly")))
    return {"ok": True}


@app.post("/api/p/{pid}/stop")
async def stop(pid: str):
    return await call("agent", "POST", f"/runs/{pid}/stop")


@app.get("/api/p/{pid}/activity")
async def get_activity(pid: str, after: int = 0):
    return {"seq": seq, "events": [e for e in activity_log if e["pid"] == pid and e["seq"] > after][-300:]}


@app.get("/api/p/{pid}/history")
async def history(pid: str):
    return await call("vcs", "GET", f"/repos/{pid}/history", timeout=120)


@app.post("/api/p/{pid}/commit")
async def commit(pid: str, request: Request):
    b = await request.json()
    return await call("vcs", "POST", f"/repos/{pid}/commit", json={"message": str(b.get("message") or "Saved manually")[:300]}, timeout=180)


@app.post("/api/p/{pid}/restore")
async def restore(pid: str, request: Request):
    return await call("vcs", "POST", f"/repos/{pid}/restore", json=await request.json(), timeout=300)


@app.get("/api/github")
async def github_account():
    return await call("vcs", "GET", "/github", timeout=40)


@app.post("/api/github/clone")
async def github_clone(request: Request):
    if not is_local(request) and not FULL_ACCESS:
        raise AppError(403, "Import is only available on the PC itself")
    r = await call("vcs", "POST", "/github/clone", json=await request.json(), timeout=1600)
    if r.get("created") and not r.get("restored"):
        try:
            await call("agent", "POST", "/runs", json={"pid": r["id"], "kind": "analyze"})
        except ServiceError:
            pass
    return r


@app.get("/api/p/{pid}/github")
async def github_state(pid: str, fetch: bool = False):
    return await call("vcs", "GET", f"/repos/{pid}/github", params={"fetch": fetch}, timeout=120)


@app.post("/api/p/{pid}/github/{action}")
async def github_action(pid: str, action: str, request: Request):
    if action not in ("create", "link", "unlink", "push", "pull", "pr", "auto"):
        raise AppError(404, "Unknown action")
    return await call("vcs", "POST", f"/repos/{pid}/github/{action}", json=await request.json(), timeout=900)


@app.get("/api/p/{pid}/arch-sync")
async def arch_sync_get(pid: str):
    return await call("vcs", "GET", f"/repos/{pid}/arch-sync", timeout=60)


@app.post("/api/p/{pid}/arch-sync")
async def arch_sync_set(pid: str, request: Request):
    return await call("vcs", "POST", f"/repos/{pid}/arch-sync", json=await request.json(), timeout=300)


@app.get("/api/p/{pid}/show")
async def show(pid: str, hash: str):
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(await call("vcs", "GET", f"/repos/{pid}/show", params={"hash": hash}))


# ---------------- фронтенд ----------------
@app.get("/")
@app.get("/vr")
async def vr_page():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


# ---------------- Settings → Backup (export / import of Immersa's own settings as JSON) ----------------
def _local_only(request: Request) -> None:
    if not is_local(request):
        raise AppError(403, "Backup can only be made or restored on the PC itself")


@app.post("/api/backup/export")
async def backup_export(request: Request):
    _local_only(request)
    b = await request.json()
    from shared import backup as BK
    plist = (await call("projects", "GET", "/projects")).get("projects") or []
    st = await call("projects", "GET", "/settings")
    doc = BK.build(include_secrets=bool(b.get("includeSecrets")), ui=b.get("ui") or {}, projects=plist, projects_root=st.get("projectsRoot") if st.get("rootChosen") else "")
    out_dir = HOME / "Downloads"
    out_dir = out_dir if out_dir.is_dir() else HOME
    f = out_dir / f"immersa-settings-{time.strftime('%Y-%m-%d-%H%M')}.json"
    f.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        f.chmod(0o600)
    except OSError:
        pass
    return {"doc": doc, "savedTo": str(f)}


@app.post("/api/backup/inspect")
async def backup_inspect(request: Request):
    _local_only(request)
    from shared import backup as BK
    try:
        return BK.check((await request.json()).get("doc"))
    except BK.BackupError as e:
        raise AppError(400, str(e))


@app.post("/api/backup/import")
async def backup_import(request: Request):
    _local_only(request)
    from shared import backup as BK
    b = await request.json()
    doc, what = b.get("doc"), b.get("what") or {}
    try:
        BK.check(doc)
    except BK.BackupError as e:
        raise AppError(400, str(e))
    res: dict = {"servers": 0, "serversSkipped": 0, "sshKeys": 0, "keys": 0, "projects": 0, "projectsMissing": [], "projectsRoot": None, "ui": {}}
    if what.get("servers", True) or what.get("keys", True):
        sub = dict(doc)
        if not what.get("servers", True):
            sub["servers"] = []
        if not what.get("keys", True):
            sub["secrets"] = {"ssh": (doc.get("secrets") or {}).get("ssh") if what.get("servers", True) else {}, "keys": {}}
        res.update(BK.apply_local(sub))
    root = ((doc.get("general") or {}).get("projectsRoot") or "").strip()
    if what.get("general", True) and root:
        rp = Path(root)
        if rp.is_dir() or rp.parent.is_dir():
            await call("projects", "POST", "/settings/projects-root", json={"projectsRoot": root, "moveExisting": False, "busy": []}, timeout=120)
            res["projectsRoot"] = root
        else:
            res["projectsRootSkipped"] = root
    if what.get("projects", True):
        for pr in doc.get("projects") or []:
            path = str(pr.get("path") or "")
            if path and Path(path).is_dir():
                try:
                    await call("projects", "POST", "/projects/import", json={"path": path, "title": pr.get("title") or ""}, timeout=120)
                    res["projects"] += 1
                except ServiceError as e:
                    res["projectsMissing"].append(f"{pr.get('title') or path}: {e.message}")
            else:
                res["projectsMissing"].append(f"{pr.get('title') or path}: folder not found ({path})")
    if what.get("ui", True):
        res["ui"] = doc.get("ui") or {}
    return res


# ---------------- Settings → Keys ----------------
def _key_rows() -> list[dict]:
    out = []
    for k in KEYS:
        v = env_value(k["name"])
        out.append({**k, "set": bool(v), "hint": ("…" + v[-4:]) if len(v) > 8 else ("set" if v else "")})
    return out


@app.get("/api/keys")
async def keys_list():
    return {"keys": _key_rows()}


@app.put("/api/keys/{name}")
async def keys_set(name: str, b: dict):
    if name not in {k["name"] for k in KEYS}:
        raise AppError(404, "Unknown key")
    v = str(b.get("value") or "").strip().strip("\"'")
    if any(c.isspace() for c in v):
        raise AppError(400, "A key has no spaces — check what you pasted")
    set_env(name, v)
    return {"keys": _key_rows()}


@app.post("/api/keys/{name}/check")
async def keys_check(name: str):
    """Ask the provider whether the saved key works (no tokens spent)."""
    v = env_value(name)
    if not v:
        return {"ok": False, "text": "No key saved"}
    if name == "GEMINI_API_KEY":
        import httpx
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": v})
            if r.status_code == 200:
                return {"ok": True, "text": "Key works"}
            try:
                msg = (r.json().get("error") or {}).get("message") or f"HTTP {r.status_code}"
            except ValueError:
                msg = f"Google answered HTTP {r.status_code}"
            return {"ok": False, "text": msg[:160]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": f"Could not reach Google: {e.__class__.__name__}"}
    if name == "IMMERSA_GITHUB_TOKEN":
        a = await call("vcs", "GET", "/github", timeout=40)
        return {"ok": True, "text": f"Signed in as {a['login']}"} if a.get("signedIn") else {"ok": False, "text": str(a.get("error") or "GitHub did not accept the token")[:200]}
    return {"ok": True, "text": "Saved"}


# ---------------- version and update check ----------------
_upd: dict = {"at": 0.0, "latest": None, "url": None}


def _repo() -> str | None:
    """owner/name of the GitHub repository this copy came from (git remote origin)."""
    import re
    try:
        cfg = (ROOT / ".git" / "config").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*\S*github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?\s', cfg + "\n")
    return m.group(1) if m else None


def _ver(t: str) -> tuple:
    import re
    return tuple(int(x) for x in re.findall(r"\d+", t)[:3]) or (0,)


@app.get("/api/version")
async def version():
    """Current version and the newest tag on GitHub (checked at most every 6 hours; offline = no update shown)."""
    repo = _repo() or (DEFAULT_REPO if FROZEN else None)  # the installer build has no .git: it knows its repository by name
    if FROZEN and repo:  # the installed program: compare the commit it was built from with the newest published build (every push to main publishes one)
        from shared import hotupdate, updates
        sha = updates.build_sha()
        if sha and time.time() - _upd.get("build_at", 0) > 3600:
            _upd["build_at"] = time.time()
            try:
                import httpx
                async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
                    mr = await c.get(f"https://github.com/{repo}/releases/download/latest/{hotupdate.MANIFEST}")
                    try:
                        manifest = mr.json() if mr.status_code == 200 else None
                    except ValueError:
                        manifest = None
                    cmp = None
                    if not (isinstance(manifest, dict) and str(manifest.get("sha", ""))[:7] == sha[:7]):  # only when something is new: the list of changes
                        r = await c.get(f"https://api.github.com/repos/{repo}/compare/{sha}...main", headers={"Accept": "application/vnd.github+json"})
                        cmp = r.json() if r.status_code == 200 else None
                _upd["build"] = hotupdate.plan(manifest, cmp, hotupdate.build_info(WEB), VERSION, repo)
            except Exception:  # noqa: BLE001 — offline / rate limit: no badge
                _upd["build"] = {"update": False}
        b = _upd.get("build") or {}
        if b.get("update"):
            return {"version": VERSION, "build": sha[:7], **{k: v for k, v in b.items() if k not in ("asset", "sha256", "size")}}
    if repo and time.time() - _upd["at"] > 6 * 3600:
        _upd["at"] = time.time()
        try:
            import httpx
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as c:
                r = await c.get(f"https://api.github.com/repos/{repo}/tags", headers={"Accept": "application/vnd.github+json"})
            tags = [t["name"] for t in r.json()] if r.status_code == 200 else []
            if tags:
                best = max(tags, key=_ver)
                _upd["latest"], _upd["url"] = best, f"https://github.com/{repo}/releases/tag/{best}"
        except Exception:  # noqa: BLE001 — no internet / rate limit: just no update badge
            pass
    newer = bool(_upd["latest"] and _ver(_upd["latest"]) > _ver(VERSION))
    return {"version": VERSION, "latest": _upd["latest"], "update": newer, "url": _upd["url"] if newer else (f"https://github.com/{repo}" if repo else None)}


@app.get("/api/update")
async def update_info(force: int = 0):
    """Compares this copy with GitHub (git fetch): how many new changes and whether it can update safely."""
    from shared import updates
    return await asyncio.to_thread(updates.check, bool(force))


@app.post("/api/update/apply")
async def update_apply():
    """Pulls the new version (only when the person presses Update). Chats, keys and projects are not in Git and stay untouched."""
    from shared import updates
    return await asyncio.to_thread(updates.apply)


@app.post("/api/update/installer")
async def update_installer():
    """Installed program: download the newest installer from this project's own GitHub release and open it (Windows). The installer asks to close
    Immersa itself; projects, chats and keys live outside the program folder and stay untouched. Only when the person presses the button."""
    if not FROZEN or os.name != "nt":
        raise AppError(400, "This works in the installed Windows program only. A copy from source updates with the Update button (git).")
    b = _upd.get("build") or {}
    url = b.get("download")
    if not (b.get("update") and url):
        raise AppError(409, "No newer installer was found. Close this window and open Immersa again to check.")
    import httpx
    import tempfile
    dest = Path(tempfile.gettempdir()) / "Immersa-Setup-update.exe"
    try:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
            async with c.stream("GET", url) as r:
                if r.status_code != 200:
                    raise AppError(502, f"GitHub answered {r.status_code} for the installer. Open the release page and download it by hand.")
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(1 << 20):
                        f.write(chunk)
    except httpx.HTTPError as e:
        raise AppError(502, f"Could not download the installer: {e}")
    if dest.stat().st_size < 5_000_000:
        raise AppError(502, "The downloaded installer is too small to be real — open the release page and download it by hand.")
    subprocess.Popen([str(dest)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0), close_fds=True)
    return {"ok": True, "path": str(dest), "mb": round(dest.stat().st_size / 1e6, 1)}


@app.post("/api/update/hot")
async def update_hot():
    """Installed program: download the update files of the newest release, check them and switch to them (no installer). The services are
    restarted afterwards by the person (the Restart button). Projects, chats and keys are not part of it."""
    if not FROZEN:
        raise AppError(400, "This works in the installed Windows program only. A copy from source updates with the Update button (git).")
    b = _upd.get("build") or {}
    if not (b.get("update") and b.get("mode") == "hot" and b.get("asset")):
        raise AppError(409, "No update without an installer is available. Close this window and open Immersa again to check.")
    import httpx
    import tempfile
    from shared import hotupdate
    dest = Path(tempfile.gettempdir()) / "Immersa-update-download.zip"
    try:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
            async with c.stream("GET", b["asset"]) as r:
                if r.status_code != 200:
                    raise AppError(502, f"GitHub answered {r.status_code} for the update. Try again in a minute.")
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(1 << 20):
                        f.write(chunk)
    except httpx.HTTPError as e:
        raise AppError(502, f"Could not download the update: {e}")
    try:
        res = await asyncio.to_thread(hotupdate.install_payload, dest, ROOT, sha256=b.get("sha256", ""), engine=hotupdate.build_info(WEB).get("engine", ""), running=RES)
    except hotupdate.HotError as e:
        raise AppError(409, str(e))
    finally:
        dest.unlink(missing_ok=True)
    _upd["build_at"], _upd["build"] = 0.0, None
    return res


@app.post("/api/update/restart")
async def update_restart():
    """Restarts all services so the new code is loaded (the launcher window stays open)."""
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "restart.request").write_text("all", encoding="utf-8")
    return {"ok": True}


@app.get("/pc")
@app.get("/desk")
async def pc_page():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.endswith((".js", ".html", ".css")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------- Servers registry (agent) ----------------
@app.get("/api/hosts")
async def hosts_list():
    return await call("agent", "GET", "/hosts")


@app.post("/api/hosts")
async def hosts_add(b: dict):
    return await call("agent", "POST", "/hosts", json=b, timeout=60)


@app.post("/api/hosts/{sid}/trust")
async def hosts_trust(sid: str):
    return await call("agent", "POST", f"/hosts/{sid}/trust")


@app.post("/api/hosts/{sid}/check")
async def hosts_check(sid: str, b: dict):
    return await call("agent", "POST", f"/hosts/{sid}/check", json=b, timeout=300)


@app.post("/api/hosts/{sid}/setup")
async def hosts_setup(sid: str):
    return await call("agent", "POST", f"/hosts/{sid}/setup", timeout=60)


@app.post("/api/hosts/{sid}/harden")
async def hosts_harden(sid: str):
    return await call("agent", "POST", f"/hosts/{sid}/harden", timeout=120)


@app.post("/api/hosts/{sid}/activate")
async def hosts_activate(sid: str):
    return await call("agent", "POST", f"/hosts/{sid}/activate")


@app.delete("/api/p/{pid}")
async def delete_project(pid: str, server: int = 0):
    return await call("agent", "POST", f"/projects/{pid}/remove", json={"server": bool(server)}, timeout=900)


@app.post("/api/p/{pid}/newchat")
async def new_chat(pid: str, request: Request):
    try:
        ch = (await request.json()).get("ch")
    except Exception:  # noqa: BLE001 — no body = the architecture chat
        ch = None
    return await call("agent", "POST", f"/chat/{pid}/new", params={"ch": ch} if ch in ("devops", "tests") else None)


@app.put("/api/p/{pid}/frontend")
async def frontend_set(pid: str, b: dict):
    return await call("agent", "PUT", f"/deploy/{pid}/frontend", json=b)


@app.post("/api/hygiene/{pid}/restore/{tid}")
async def hygiene_restore(pid: str, tid: str):
    return await call("agent", "POST", f"/hygiene/{pid}/restore/{tid}", json={})


@app.get("/api/memory/{pid}")
async def memory_get(pid: str):
    return await call("agent", "GET", f"/memory/{pid}")


@app.put("/api/memory/{pid}")
async def memory_put(pid: str, b: dict):
    return await call("agent", "PUT", f"/memory/{pid}", json=b)


@app.get("/api/p/{pid}/domain")
async def domain_get(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/domain")


@app.post("/api/p/{pid}/domain/check")
async def domain_check(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/domain/check", json=b, timeout=60)


@app.post("/api/p/{pid}/domain")
async def domain_set(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/domain", json=b, timeout=180)


@app.delete("/api/p/{pid}/domain")
async def domain_reset(pid: str):
    return await call("agent", "DELETE", f"/deploy/{pid}/domain", timeout=120)


@app.get("/api/optimize/{sid}/scan")
async def opt_scan(sid: str):
    return await call("agent", "GET", f"/optimize/{sid}/scan", timeout=120)


@app.get("/api/optimize/{sid}/job")
async def opt_job(sid: str):
    return await call("agent", "GET", f"/optimize/{sid}/job")


@app.post("/api/optimize/{sid}/apply")
async def opt_apply(sid: str, b: dict):
    return await call("agent", "POST", f"/optimize/{sid}/apply", json=b, timeout=60)


@app.post("/api/optimize/{sid}/stop")
async def opt_stop(sid: str):
    return await call("agent", "POST", f"/optimize/{sid}/stop")


@app.delete("/api/hosts/{sid}")
async def hosts_remove(sid: str):
    return await call("agent", "DELETE", f"/hosts/{sid}")


@app.get("/api/p/{pid}/deploy-settings")
async def deploy_settings(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/settings")


@app.post("/api/p/{pid}/deploy-settings")
async def deploy_settings_set(pid: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/settings", json={k: bool(b[k]) for k in ("backupBeforeDeploy", "alerts") if k in b})


@app.post("/api/p/{pid}/backup")
async def backup_now(pid: str):
    return await call("agent", "POST", f"/deploy/{pid}/backup", timeout=1900)


@app.get("/api/p/{pid}/backups")
async def backups_list(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/backups", timeout=90)


@app.get("/api/p/{pid}/app")
async def app_state(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/app", timeout=90)


@app.post("/api/p/{pid}/app/{action}")
async def app_action(pid: str, action: str, b: dict):
    return await call("agent", "POST", f"/deploy/{pid}/app/{action}", json={"service": str(b.get("service") or "")}, timeout=330)


@app.get("/api/p/{pid}/deploy-plan")
async def deploy_plan(pid: str):
    return await call("agent", "GET", f"/deploy/{pid}/plan", timeout=90)


app.mount("/", StaticFiles(directory=str(WEB)), name="web")
