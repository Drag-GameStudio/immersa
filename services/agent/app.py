"""agent — мозг: задачи Claude Code по проектам.

Любое изменение проходит через план: Claude сначала (только чтение) пишет план, пользователь подтверждает — и лишь тогда выполняется.
Без плана идут только задачи «на чтение»: анализ импорта, логика, цены DevOps."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import traceback
import time
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import ServiceError, activity, call, publish
from shared import models as MD
from . import runner as RN
from .rev import build as RB
from .rev import change as CH2
from .rev import port as PO
from .rev import claude as RC
from shared.config import CHEAP_FIRST, CLAUDE_MODEL_LIGHT as LIGHT, CLAUDE_MODEL_FAST as FAST, CLAUDE_MODEL_SMART as SMART, SPECS
from shared.util import new_id, stamp
from shared import kinds as KD

from .prompts import (TEST_SUPPORT, LOGIC_RULES, LOGIC_SCHEMA, DEVOPS_SCHEMA, blocks_help, header, native_rules, world_ctx, analyze_prompt, build_prompt, devops_prompt, exec_prompt, extract_blocks, implement_plan_prompt,
                      implement_prompt, is_ro, logic_prompt, plan_prompt, spec_prompt)
from .runner import CH, chan_of
from . import deploy as D
from . import hosting as H
from . import oracle as O
from . import release as R
from . import arch as AR
from . import volumes as V
from . import quick as Q
from . import knowledge as K
from . import repomap as RM
from . import rag as RAG
from . import loadtest as LT
from . import secrets_store as SS
from . import devtool as DT
from . import quality as QG
from . import codetests as CT
from . import ratelimit as RL
from . import covmap as CV
from .qaprompt import QA_PROMPT
from . import catalog as CAT
from . import servers as SV
from . import memory as MEM
from . import cleanup as CL
from . import hygiene as HY
from . import economy as EC
from . import optimize as OP
from . import scripted as SC
from . import domains as DM
from .runner import ClaudeError, Run, ask_readonly, kill_tree, run_claude, running, set_busy
from . import native as NT

app = make_app("agent")


@app.on_event("startup")
async def _docker_boot():
    """Opening Immersa also wakes Docker Desktop up (in the background): the data of the app, tests and deploy need it, and it takes a minute to start."""
    if os.environ.get("IMMERSA_NO_DOCKER_BOOT") == "1":
        return
    await asyncio.to_thread(H.boot_docker)


@app.on_event("startup")
async def _pin_all():
    """Every project's pinned docker name is known before any deploy/optimize code asks for it."""
    async def go():
        for _ in range(30):
            try:
                for r in await _rows():
                    await project(r["id"])
                return
            except Exception:
                await asyncio.sleep(2)
    _tasks.add(asyncio.create_task(go()))


@app.on_event("startup")
async def _diag_watch():
    from shared.config import LOGS
    t = asyncio.create_task(O.diag_watch(LOGS))
    _tasks.add(t)
    t2 = asyncio.create_task(_devops_watch(LOGS))
    _tasks.add(t2)
    t3 = asyncio.create_task(_alerts_watch())
    _tasks.add(t3)
    t4 = asyncio.create_task(_tidy())
    _tasks.add(t4)


async def _tidy() -> None:
    """Once at start: remove what older versions left behind (see cleanup.py) and old project settings of removed features."""
    await asyncio.sleep(10)  # let the projects service come up
    try:
        ps = await _all_projects()
        done = await asyncio.to_thread(CL.tidy_files, {p["id"] for p in ps})
        await asyncio.to_thread(EC.trim)  # token meter log: last 30 days only
        for p in ps:
            if "addons" in (p.get("meta") or {}):  # settings of the removed Add-ons feature
                await set_meta(p["id"], "addons", None)
                done.append(f"old add-on settings of {p.get('title') or p['id']}")
        for p in ps:  # periodic safety net: script scan of every project (no AI at start — it costs tokens)
            await _hy_scan(p, auto=True)
        if done:
            print("tidy: removed " + "; ".join(done), flush=True)
    except Exception as e:  # noqa: BLE001  — tidying must never stop the service
        print(f"tidy skipped: {e}", flush=True)


# ---------------- alerts: a container stopped, memory or disk almost full ----------------
_alert_seen: dict[str, bool] = {}
_alert_first = True
MEM_ALERT, MEM_OK, DISK_ALERT, DISK_OK = 85.0, 78.0, 90.0, 84.0


async def _alert(pid: str, key: str, bad: bool, text: str, ok_text: str) -> None:
    """Fires once when a condition becomes true, and once more when it is back to normal."""
    was = _alert_seen.get(key, False)
    if bad == was:
        return
    _alert_seen[key] = bad
    if _alert_first:  # first look after a restart: just remember the state, do not alarm about old news
        return
    msg = text if bad else ok_text
    try:
        await call("projects", "POST", f"/projects/{pid}/messages", json={"role": "system", "text": ("⚠ " if bad else "✓ ") + msg, **({"extra": {"ch": CH.get()}} if CH.get() != "arch" else {})})
        await publish({"type": "alert", "pid": pid, "level": "warn" if bad else "ok", "text": msg})
    except ServiceError:
        pass


async def _alerts_once() -> None:
    global _alert_first
    st = O.state()
    if not st.get("ip") or not st.get("hostId"):
        return
    lst = await call("projects", "GET", "/projects")
    projects = lst.get("projects", lst) if isinstance(lst, dict) else lst
    deployed = []
    for pr in projects or []:
        try:
            p = await project(pr["id"])
        except ServiceError:
            continue
        if not on_server(p) or pr["id"] in running:
            continue
        try:
            if DT.load(DT.target_of(p, "oracle").w).get("alerts", True):
                deployed.append(p)
        except OSError:  # the folder of this project is gone (an old PC): the others are still watched
            continue
    if not deployed:
        return
    for p in deployed:  # containers
        pid = p["id"]
        try:
            lv = await AR.live(pid)
        except (O.OracleError, ServiceError):
            continue
        for sv, x in lv.items():
            down = x.get("state") not in ("running",) or x.get("health") == "unhealthy"
            what = f"{x.get('state') or 'not running'}" + (", unhealthy" if x.get("health") == "unhealthy" else "")
            await _alert(pid, f"{pid}/{sv}", down, f"“{sv}” in “{p.get('title', pid)}” is not healthy ({what}). Open DevOps → Architecture on the server to restart it or read its logs.",
                         f"“{sv}” in “{p.get('title', pid)}” is running again.")
    try:  # the server itself — reported in the first project
        r = await read_stats()
    except (O.OracleError, ServiceError, AppError):
        r = None
    if r:
        pid = deployed[0]["id"]
        if r.get("mem"):
            pct = r["mem"]["used"] / r["mem"]["total"] * 100
            await _alert(pid, "srv/mem", pct >= MEM_ALERT if not _alert_seen.get("srv/mem") else pct >= MEM_OK,
                         f"Server memory is {pct:.0f}% full — containers may start being killed. Stop something or move to a bigger server.", "Server memory is back to normal.")
        if r.get("disk"):
            pct = r["disk"]["used"] / r["disk"]["total"] * 100
            await _alert(pid, "srv/disk", pct >= DISK_ALERT if not _alert_seen.get("srv/disk") else pct >= DISK_OK,
                         f"Server disk is {pct:.0f}% full. Use “Free up space” in DevOps → Server load.", "Server disk space is back to normal.")
    _alert_first = False


async def _alerts_watch() -> None:
    await asyncio.sleep(40)
    while True:
        try:
            await _alerts_once()
        except Exception as e:  # watching must never crash the service
            print("alerts:", e.__class__.__name__, str(e)[:120], flush=True)
        await asyncio.sleep(90)


async def _devops_watch(logs: Path) -> None:
    """Служебный канал проверки: data/devops.request = {"pid","target","args"} → logs/devops-op.txt (для отладки без экрана)."""
    from shared.config import DATA
    req = DATA / "devops.request"
    while True:
        await asyncio.sleep(3)
        if not req.exists():
            continue
        try:
            b = json.loads(req.read_text(encoding="utf-8"))
            req.unlink(missing_ok=True)
            p = await project(b["pid"])
            out = []
            for a in b.get("ops") or [b.get("args") or ["info"]]:
                code, text = await DT.op(p, b.get("target", "local"), a)
                out.append(f"$ vrsb-devops {' '.join(a)}  (exit {code})\n{text}\n")
            if b.get("docs"):
                DT.write_docs(p, Path(p["workDir"]) / ".immersa_cache" / "deploy")
                out.append("DEVOPS.md updated")
            text = "\n".join(out)
        except Exception as e:  # отладочный канал не должен ронять сервис
            req.unlink(missing_ok=True)
            text = f"error: {e.__class__.__name__}: {e}"
        (logs / "devops-op.txt").write_text(text, encoding="utf-8")
_tasks: set[asyncio.Task] = set()


async def message(pid: str, role: str, text: str, extra: dict | None = None, run: Run | None = None) -> None:
    if CH.get() != "arch":  # the devops / tests chats keep their own messages
        extra = {"ch": CH.get(), **(extra or {})}
    if run is not None and run.usage.get("model"):  # какая модель отвечала и сколько это стоило — видно в чате
        extra = {**(extra or {}), "usage": {k: run.usage.get(k) for k in ("model", "in", "out", "cost")}}
    await call("projects", "POST", f"/projects/{pid}/messages", json={"role": role, "text": text, "extra": extra})


def after_divider(msgs: list[dict]) -> list[dict]:
    """Messages of the current chat only (everything above the last “New chat” divider is a closed conversation)."""
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("divider"):
            return msgs[i + 1:]
    return msgs


def recent_chat(p: dict) -> str:
    """Если сессия Claude новая — короткая выжимка последних сообщений вместо всей истории (экономия токенов)."""
    if p.get("sessionId"):
        return ""
    msgs = [m for m in after_divider([x for x in (p.get("chat") or []) if x.get("ch", "arch") == "arch"]) if m["role"] in ("user", "assistant")][-8:]
    if not msgs:
        return ""
    return "\n\nRecent conversation (short):\n" + "\n".join(f"{'User' if m['role'] == 'user' else 'Claude'}: {m['text'][:400]}" for m in msgs)


async def commit(pid: str, msg: str) -> None:
    try:
        await call("vcs", "POST", f"/repos/{pid}/commit", json={"message": msg}, timeout=180)
    except ServiceError as e:
        if e.status not in (409, 501):  # папки нет / только чтение / git не установлен — молча пропускаем
            await activity(pid, "git", "error", "git: " + e.message)


def short(t: str) -> str:
    return " ".join(str(t or "").split())[:70]


async def project(pid: str, chat: int = 0) -> dict:
    p = await call("projects", "GET", f"/projects/{pid}", params={"chat": chat})
    try:
        await _pin(p)
    except Exception:
        pass
    return p


async def _rows() -> list[dict]:
    """All projects as short rows (id, workDir) — enough to tell which docker data belongs to whom."""
    lst = await call("projects", "GET", "/projects")
    rows = lst.get("projects", lst) if isinstance(lst, dict) else lst
    return [r for r in rows if isinstance(r, dict)]


async def _pin(p: dict) -> None:
    """The docker compose name is pinned in the project folder: a changed project id must never mean a new empty database (volumes.py)."""
    cur = await asyncio.to_thread(V.read_pin, p)
    others = await _rows() if cur and cur.get("pid") not in (None, p["id"]) else None  # only when the id differs from the pinned one
    await asyncio.to_thread(V.pin, p, others)


async def set_meta(pid: str, key: str, value) -> None:
    await call("projects", "PUT", f"/projects/{pid}/meta/{key}", json=value)


def is_program(p: dict) -> bool:
    return bool((p.get("meta") or {}).get("compiled"))


def mode(p: dict) -> str:
    if is_program(p):
        return "change"  # a compiled program: only in changes/ (rev/claude.py)
    return "read" if is_ro(p) else "edit"


# ---------------- применение результатов ----------------
def norm_logic(lg: dict) -> dict:
    mods = []
    for m in (lg or {}).get("modules") or []:
        if not isinstance(m, dict) or not m.get("name"):
            continue
        fns = [f for f in m.get("functions") or [] if isinstance(f, dict) and f.get("name")]
        mods.append({**m, "id": str(m.get("id") or m["name"]).strip()[:60], "functions": fns[:12],
                     "files": [str(x) for x in m.get("files") or []][:20]})
    return {"modules": mods[:80], "updatedAt": int(time.time() * 1000)}


def norm_devops(dv: dict) -> dict:
    tiers = []
    for t in (dv or {}).get("tiers") or []:
        if not isinstance(t, dict):
            continue
        svcs = [s for s in t.get("services") or [] if isinstance(s, dict)]
        for s in svcs:  # only catalog hosts are launchable; APIs are usage costs and pass through
            s["verified"] = s.get("kind") == "api" or CAT.is_verified(s.get("provider", ""))
        total = sum(float(s.get("priceUsd") or 0) for s in svcs)
        tiers.append({**t, "services": svcs, "monthlyUsd": round(float(t.get("monthlyUsd") if t.get("monthlyUsd") is not None else total), 2)})
    order = {"min": 0, "mid": 1, "max": 2}
    tiers.sort(key=lambda t: order.get(t.get("id"), 9))
    for t in tiers:
        host = next((s for s in t["services"] if s.get("target") in ("local", "server", "oracle")), None)
        tg = (host or {}).get("target")
        t["target"] = "oracle" if tg in ("server", "oracle") else tg  # internal key of the server target stays "oracle"
        t["unverified"] = [s.get("provider") for s in t["services"] if not s["verified"]]
    return {**dv, "tiers": tiers[:3], "catalog": CAT.CHECKED, "updatedAt": int(time.time() * 1000)}


async def apply_blocks(pid: str, blocks: dict) -> list[str]:
    done = []
    if "stack" in blocks:
        await call("projects", "POST", f"/projects/{pid}/board/apply", json=blocks["stack"])
        done.append("architecture")
    if "logic" in blocks:
        await set_meta(pid, "logic", norm_logic(blocks["logic"]))
        done.append("code logic")
    if "devops" in blocks:
        dv = norm_devops(blocks["devops"])
        await set_meta(pid, "devops", dv)
        p = await project(pid)  # цены и производительность → сетапы симуляции
        b = p["board"]
        for t in dv["tiers"]:
            s = next((x for x in b.get("setups") or [] if x.get("id") == t.get("id")), None)
            if not s:
                continue
            s["monthlyCost"] = "$0" if not t["monthlyUsd"] else f"${t['monthlyUsd']:g}/mo"
            if t.get("rps"):
                s["capacityRps"] = t["rps"]
            if t.get("p95Ms"):
                s["baseLatencyMs"] = max(20, round(float(t["p95Ms"]) * 0.55))
            if t.get("users"):
                s["users"] = t["users"]
        await call("projects", "PUT", f"/projects/{pid}/board", json=b)
        done.append("DevOps pricing")
    return done


def spec_text(p: dict) -> str:
    m = p.get("meta") or {}
    if m.get("prompt", {}).get("text"):
        return m["prompt"]["text"]
    f = Path(p["workDir"]) / "SPEC.md"
    if f.exists():
        return f.read_text(encoding="utf-8", errors="replace")
    return build_prompt(p)


async def set_deploy(pid: str, part: str, value: dict) -> None:
    p = await project(pid)
    d = dict((p.get("meta") or {}).get("deploy") or {})
    d[part] = {**value, "at": int(time.time() * 1000)}
    if part == "lastTest":  # the full test (after every deploy and by the Test button) also runs the saved scenarios: show them in DevOps -> Tests
        rows = [c for c in (value.get("checks") or []) if str(c.get("name", "")).startswith("scenario: ")]
        if rows:
            mode = "public" if value.get("target") == "oracle" else "local"
            DT.record_suite(d, mode, DT.suite_record(rows, value.get("target"), "", mode))
    await set_meta(pid, "deploy", d)


async def sync_url(pid: str, url: str) -> None:
    """The app's address changed (domain switched): update the saved deploy record so DevOps shows the new one (the deploy time stays as it was)."""
    p = await project(pid)
    d = dict((p.get("meta") or {}).get("deploy") or {})
    o = dict(d.get("oracle") or {})
    if o and url and o.get("url") != url:
        o["url"] = url
        d["oracle"] = o
        await set_meta(pid, "deploy", d)


class FrontendIn(BaseModel):
    url: str = ""


async def docker_run(run: Run, p: dict) -> None:
    await deploy_run(run, p, "local")


async def oracle_run(run: Run, p: dict) -> None:
    await deploy_run(run, p, "oracle")


async def local_run(run: Run, p: dict) -> None:
    """"Run on this PC": start the app in Docker here to try it. With the Docker files already in place it is a plain script (no AI, no tokens,
    no public tunnel, nothing goes to a server); the first time Claude writes the files (the normal local deploy)."""
    pid = p["id"]
    t = DT.target_of(p, "local")
    if not (t.w / "docker-compose.yml").exists():
        return await deploy_run(run, p, "local")
    await message(pid, "user", "Run the app on this PC")
    loop = asyncio.get_running_loop()
    say = lambda s: activity(pid, "docker", "info", s)
    last = [0.0]

    def on_line(line: str) -> None:
        if time.time() - last[0] > 0.7 or re.search(r"error|fail|ошиб", line, re.I):
            last[0] = time.time()
            asyncio.run_coroutine_threadsafe(say(line[:200]), loop)
    try:
        await H.ensure_docker(say, lambda: run.stopped)
    except RuntimeError as e:
        raise ClaudeError(str(e))
    DT.test_token(t.w)
    stop_msg = await V.guard(p, "local", await _rows())  # old data of this app that belongs to nobody: ask before starting on an empty database
    if stop_msg:
        raise ClaudeError(stop_msg)
    await say("building and starting the containers on this PC…")
    h = DT.Holder()
    run.subs.append(h)
    code, out = await DT.op(p, "local", ["up"], h, on_line)
    if run.stopped:
        raise ClaudeError("Stopped")
    if code != 0:
        raise ClaudeError("Could not start the app on this PC:\n" + out[-900:] + "\n\nPress Deploy on this PC (AI) to let Claude fix the Docker files.")
    await say("testing: containers, health, logs…")
    live = LiveTest(pid, "local")
    rep = None
    try:
        rep = await DT.test(t, public=False, progress=live)
    finally:
        await live.end(rep)
    port = rep.get("port") or t.port
    old = ((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}
    await set_deploy(pid, "docker", {**old, "ok": True, "built": True, "running": True, "port": port, "local": f"http://localhost:{port}", "test": rep["ok"]})
    await set_deploy(pid, "lastTest", {**rep, "target": "local"})
    await message(pid, "assistant", f"Running on this PC: http://localhost:{port}\n\n" + DT.report_text(rep) +
                  "\n\nThis copy has its own data (Docker volumes on this PC) — the server's database is not touched.", {"deploy": "local"}, run)


async def predeploy_gate(run: Run, p: dict, w: Path, say, stopped, on_line, force: bool = False) -> None:
    """Before anything goes to the server: start the project in Docker on THIS PC and run the saved tests there (data-creating tests allowed,
    their cleanup per the "local" run settings). A failure stops the deploy: nothing is sent. Skipped on the first deploy (no tests yet) and when
    the check is switched off in DevOps → Tests."""
    pid = p["id"]
    ts = DT.test_settings(w)
    suite = DT.suite_cfg(w)
    if (not ts["preDeploy"] and not force) or not suite or not (w / "docker-compose.yml").exists():
        return
    n = len(DT.tests_for(suite, "local"))
    await say(f"pre-deploy check: starting the project in Docker on this PC and running {n} saved tests before anything goes to the server…")
    await message(pid, "assistant", f"Step 1 of the deploy: testing on this PC first. I start the project in Docker here and run your {n} saved tests. "
                  "If one fails, nothing is sent to the server.", {"test": "local"}, run)
    try:
        await H.ensure_docker(say, stopped)
    except RuntimeError as e:
        raise ClaudeError("The pre-deploy tests need Docker on this PC, and it is not ready: " + str(e) +
                          "\n\nStart Docker Desktop, or switch the check off in DevOps → Tests. Nothing was sent to the server.")
    t = DT.target_of(p, "local")
    rows0 = DT.parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
    was_up = bool(DT.published_ports(rows0))
    h = DT.Holder()
    run.subs.append(h)
    code, out = await DT.op(p, "local", ["up"], h, on_line)
    if run.stopped:
        raise ClaudeError("Stopped")
    live = LiveTest(pid, "local")
    res: list[dict] = []
    base = ""
    try:
        if code != 0:
            raise ClaudeError("The project does not start in Docker on this PC, so it was not sent to the server:\n" + out[-900:])
        rows = DT.parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
        ports = DT.published_ports(rows)
        base = DT.suite_base(t, t.port if t.port in ports else (ports[0] if ports else None))
        if not base:
            raise ClaudeError("The project started on this PC but publishes no port, so the tests cannot reach it. Nothing was sent to the server.")
        live("phase", {"text": f"pre-deploy tests: 0/{n}…", "total": n})
        done = [0]

        def one(row: dict) -> None:
            done[0] += 1
            live("check", {"i": done[0] - 1, "check": {"name": row["name"], "ok": row["ok"], "detail": row["detail"], "level": row["level"]}})
            live("phase", {"text": f"pre-deploy tests: {done[0]}/{n}…"})
        res = await DT.run_suite(base, suite, one, mode="local", settings=ts["local"], exec_fn=DT.exec_in(t), headers=DT.test_headers(w), ignored=DT.ignored_set(w))
    finally:
        ran = [r for r in res if not r.get("skipped") and not r.get("na")]
        await live.end({"ok": bool(res) and all(r["ok"] for r in ran), "counts": {"ok": sum(1 for r in ran if r["ok"]), "fail": sum(1 for r in ran if not r["ok"])}})
        if not was_up:  # leave this PC as it was
            await DT.op(p, "local", ["down"])
    rec = DT.suite_record(res, "local", base, "local")
    await set_suite_run(pid, "local", rec)
    await save_suite(run, p, w)  # groups and coverage for the Tests tab
    ran_ = [r for r in rec["rows"] if not r["skipped"] and not r.get("na")]
    bad = [r for r in rec["rows"] if not r["ok"] and not r.get("ignored")]
    await set_deploy(pid, "preDeploy", {"ok": rec["ok"], "passed": sum(1 for r in ran_ if r["ok"] or r.get("ignored")), "ran": len(ran_), "skipped": len(rec["rows"]) - len(ran_),
                                       "ignored": sum(1 for r in ran_ if r.get("ignored")), "failed": [r.get("tname") or r["name"] for r in bad][:40], "at": int(time.time() * 1000)})
    if not ran_:
        raise ClaudeError("No saved test can run on this PC (all of them are marked “only: public”), so nothing was checked and nothing was sent to the server. Write tests that also run here, "
                          "or switch the check off in DevOps → Tests.")
    if bad:
        raise ClaudeError(f"Pre-deploy tests failed on this PC ({len(bad)} of {len(res)}), so nothing was sent to the server:\n" +
                          "\n".join(f"✗ {r['name']}: {r['detail'].splitlines()[0]}" for r in bad[:6]) +
                          "\n\nPress “Fix all with Claude” or “Ignore” in DevOps → Deploy, then deploy again.")
    await say(f"pre-deploy tests passed on this PC ({len(ran_)} ran) — deploying to the server")
    await message(pid, "assistant", f"✓ Tests before deploy passed on this PC (Docker): {len(ran_)}/{len(ran_)}" +
                  ". Now deploying to the server. Details: DevOps → Tests.", {"test": "local"}, run)


async def deploy_run(run: Run, p: dict, target: str) -> None:
    """DevOps = поднять контейнеры и доказать тестом, что всё работает.
    1) подготовка цели (Docker Desktop / сервер: проверка, файрвол) — делает приложение;
    2) Claude (Sonnet) пишет файлы в <проект>/.immersa_cache/deploy и сам гоняет vrsb-devops up/test/logs, пока тест не зелёный;
    3) приложение независимо пересобирает и тестирует; не прошло — вторая сессия Claude с отчётом;
    4) публичный адрес (туннель на ПК / HTTPS на сервере), итоговый тест, схема сервисов, .immersa_cache/deploy/DEVOPS.md."""
    pid, local = p["id"], target == "local"
    job = "docker" if local else "oracle"
    await message(pid, "user", "Deploy the project on this PC" if local else f"Deploy the project to your server ({O.state().get('shape') or 'selected server'})")
    loop = asyncio.get_running_loop()
    say = lambda t: activity(pid, job, "info", t)
    say_sync = lambda t: asyncio.run_coroutine_threadsafe(say(t), loop)
    stopped = lambda: run.stopped
    last = [0.0]

    def on_line(line: str) -> None:
        if time.time() - last[0] > 0.7 or re.search(r"error|fail|ошиб", line, re.I):
            last[0] = time.time()
            say_sync(line[:200])

    def check_stop():
        if run.stopped:
            raise ClaudeError("Stopped")
    try:
        if local:
            try:
                await H.ensure_docker(say, stopped)
            except RuntimeError as e:
                raise ClaudeError(str(e))
        else:
            ost = O.state()
            if not ost.get("ip"):
                raise ClaudeError("No server is set up yet. Open Servers → Add server, run Check, then Set up. Deploy works only on a server in the Ready state.")
            if ost.get("hostId") and (SV._all().get(ost["hostId"]) or {}).get("status") != "ready":
                raise ClaudeError("The selected server is not Ready. Open Servers, run Check and Set up first.")
            await say("checking the VM, Docker and firewall…")
            await O.wait_ready(say, stopped)
        t = DT.target_of(p, target)
        w = t.w
        DT.ensure_docs(p, w)
        await say(f"deploy files go to the project folder: {w}")
        DT.test_token(w)
        if not local:
            note = await V.reconcile(p)  # a new project id must not publish a second empty copy of an app that is already on the server
            if note:
                await say(note)
        stop_msg = await V.guard(p, target, await _rows())  # old data of this app that belongs to nobody -> never silently start on an empty database
        if stop_msg:
            await set_deploy(pid, "volumes", {"found": True, "target": target})
            raise ClaudeError(stop_msg)
        if not local:
            await predeploy_gate(run, p, w, say, stopped, on_line)
        if not local and DT.load(w).get("backupBeforeDeploy", True) and (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}).get("ok"):
            await say("backing up the app's data before the update…")
            okb, msgb = await R.backup(pid, "predeploy")
            if not okb:
                raise ClaudeError(msgb + "\n\nNothing was changed. Fix the problem or switch off “Back up before deploy” to continue without a backup.")
            await say(msgb)
        env = DT.tool_env(pid, target)
        report, display, dj, rep = "", "", {}, None
        quick = None
        if not local:
            od0 = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {})
            prev_rel = ((DT.load(w).get("targets") or {}).get("oracle") or {}).get("release")
            quick = await asyncio.to_thread(R.plan, p, w, prev_rel, bool(od0.get("ok") and not od0.get("deleted")))
            if quick["ai"]:
                quick = None
        if quick:
            await say(f"Update plan: {quick['title']}")
            for st in quick["steps"]:
                await say("• " + st)
            h = DT.Holder()
            run.subs.append(h)
            code, out = await DT.oracle_up(p, t, [], h, on_line, build=quick["kind"] in ("rebuild",))
            check_stop()
            if code == 0:
                await say("testing: containers, health, endpoints, logs, memory…")
                live = LiveTest(pid, target)
                try:
                    rep = await DT.test(t, public=False, progress=live)
                finally:
                    await live.end(rep)
                await say(DT.report_text(rep).splitlines()[0])
            if code != 0 or not rep["ok"]:
                report = out if code != 0 else DT.report_text(rep)
                await say("the update script failed — handing the problem to Claude…")
                rep = None
            else:
                dj = {"services": od0.get("services") or [], "notes": od0.get("notes") or []}
        for attempt in (1, 2) if rep is None else ():
            check_stop()
            await say("Claude is writing the files and starting the containers with immersa-devops…" if attempt == 1
                      else "Claude is reading the test report and fixing…")
            res = await run_claude(run, p, H.compose_prompt(p, w, report, t.describe()), "tools", model=FAST, session=False,
                                   cwd=str(w), tools=DT.CLAUDE_TOOLS, env=env)
            d2, blocks, _, _ = extract_blocks(res)
            display, dj = d2 or display, blocks.get("deploy") or dj
            check_stop()
            if not (w / "docker-compose.yml").exists():
                report = "docker-compose.yml was not created"
                continue
            await say("independent check by Immersa: build and start…")
            h = DT.Holder()
            run.subs.append(h)
            code, out = await DT.op(p, target, ["up"], h, on_line)
            check_stop()
            if code != 0:
                report = out
                continue
            await say("testing: containers, health, endpoints, logs, memory…")
            live = LiveTest(pid, target)
            rep = None
            try:
                rep = await DT.test(t, public=False, progress=live)  # без эндпоинтов: их провал не повод пересобирать
            finally:
                await live.end(rep)
            await say(DT.report_text(rep).splitlines()[0])
            if rep["ok"]:
                break
            report = DT.report_text(rep) + "\n\nLogs:\n" + (await DT.op(p, target, ["logs", "--tail", "60"]))[1][-4000:]
        if not rep or not rep["ok"]:
            DT.write_docs(p, w)
            key = "docker" if local else "oracle"
            await set_deploy(pid, key, {"ok": False, "error": report[-600:]})
            raise ClaudeError("Could not deploy and pass the test. Last report:\n" + report[-900:])
        port = rep.get("port") or t.port
        url, note = "", ""
        if local:
            try:
                exe = await H.ensure_cloudflared(say)
                await say("opening a public link (Cloudflare, no account)…")
                url = await H.start_tunnel(exe, port, w)
            except Exception as e:  # контейнеры работают и без ссылки
                note = f"could not open a public link: {e}"
        else:
            await O.ensure_firewall()
            url = await O.publish_site(None, pid, port)
            await say("getting an HTTPS certificate (Let's Encrypt)…")
        DT.save_target(w, target, port=port, url=url, deployedAt=int(time.time() * 1000),
                       server=("" if local else f"{O.state().get('shape')} · {O.state().get('ip')}"))
        if not local:
            DT.save_target(w, target, release=await asyncio.to_thread(R.manifest, p, w, True))
        if url:
            await H.wait_http(url, 150, stopped)
        await say("final test including the public address…")
        live = LiveTest(pid, target)
        rep = None
        try:
            rep = await DT.test(t, public=bool(url), endpoints=(p.get("board") or {}).get("endpoints") or [], progress=live, scenarios=True)
        finally:
            await live.end(rep)
        await DT.graph(t)
        if not local:  # the Architecture tab must show what really runs: add cards for containers that have none
            try:
                nb, added = await AR.sync_cards(pid, p, w)
                if added:
                    p["board"] = nb
                    await message(pid, "assistant", "Architecture updated from the running containers: " + ", ".join(added[:8]) + ".", {"boardChanged": True})
                    DT.save_target(w, target, release=await asyncio.to_thread(R.manifest, p, w, True))
                await _report_done(pid, p, w)
            except Exception as e:  # never fail a finished deploy because of the sync
                await activity(pid, "oracle", "info", f"architecture sync skipped: {str(e)[:150]}")
        DT.write_docs(p, w)
        services = dj.get("services") or []
        if local:
            await set_deploy(pid, "docker", {"ok": True, "built": True, "running": True, "port": port, "local": f"http://localhost:{port}",
                                             "services": services, "notes": dj.get("notes") or [], "test": rep["ok"]})
            await set_deploy(pid, "cloud", {"urls": [{"service": "site", "provider": "Cloudflare Quick Tunnel", "url": url, "ok": True}] if url else [],
                                            "local": f"http://localhost:{port}", "mode": "tunnel"})
            head = f"Running on this PC: http://localhost:{port}" + (f"\n{url}" if url else f"\n⚠ {note}" if note else "")
        else:
            await set_deploy(pid, "oracle", {"ok": True, "running": True, "url": url, "ip": O.state()["ip"], "shape": O.state().get("shape"),
                                             "services": services, "notes": dj.get("notes") or [], "test": rep["ok"]})
            head = f"Running on your server ({O.state().get('shape')}):\n{url}"
        await set_deploy(pid, "lastTest", {**rep, "target": target})
        await save_suite(run, p, w)
        test_txt = DT.report_text(rep)
        await message(pid, "assistant", (display + "\n\n" if display else "") + head + "\n\n" + test_txt +
                      "\n\nEverything is documented in .immersa_cache/deploy/DEVOPS.md inside the project.", {"deploy": target}, run)
    except O.OracleError as e:
        raise ClaudeError(str(e))


class LiveTest:
    """Живой прогресс теста в интерфейс: события по порядку через одну очередь."""

    def __init__(self, pid: str, target: str):
        self.pid, self.target = pid, target
        self.q: asyncio.Queue = asyncio.Queue()
        self.task = asyncio.create_task(self._pump())
        self("start", {"startedAt": int(time.time() * 1000)})

    def __call__(self, kind: str, data: dict) -> None:
        self.q.put_nowait({"type": "testprogress", "pid": self.pid, "target": self.target, "kind": kind, **data})

    async def _pump(self) -> None:
        while True:
            ev = await self.q.get()
            try:
                await publish(ev)
            except Exception:  # интерфейс — не повод ронять тест
                pass
            if ev["kind"] == "end":
                return

    async def end(self, rep: dict | None) -> None:
        self("end", {"ok": bool(rep and rep.get("ok")), "counts": (rep or {}).get("counts") or {}})
        try:
            await asyncio.wait_for(self.task, 10)
        except asyncio.TimeoutError:
            pass


async def test_run(run: Run, p: dict, target: str) -> None:
    """Тест того, что уже развёрнуто: без Claude и без токенов. Контейнеры, health, эндпоинты из архитектуры, логи, память, HTTPS."""
    pid = p["id"]
    t = DT.target_of(p, target)
    where = DT.TITLES.get(target, target)
    deployed = bool((DT.load(t.w).get("targets") or {}).get(target)) or (target == "oracle" and pid in (O.state().get("ports") or {}))
    if not deployed:
        raise ClaudeError(f"This project is not deployed on {where} yet — press Deploy first.")
    await message(pid, "user", f"Test on {where}")
    eps = (p.get("board") or {}).get("endpoints") or []
    await activity(pid, "test", "info", f"checking containers, {len(eps)} endpoints, logs, memory and HTTPS…")
    live = LiveTest(pid, target)
    rep = None
    try:
        rep = await DT.test(t, public=True, endpoints=eps, progress=live)
        live("phase", {"text": "updating the service map…"})
        await DT.graph(t)
    except O.OracleError as e:
        raise ClaudeError(str(e))
    finally:
        await live.end(rep)
    DT.write_docs(p, t.w)
    await set_deploy(pid, "lastTest", {**rep, "target": target})
    await save_suite(run, p, t.w)
    n = rep.get("counts") or {}
    await message(pid, "assistant", f"Test on {where}: {'passed ✓' if rep['ok'] else 'FAILED ✗'} — ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · "
                  f"✗ {n.get('fail', 0)}. Full report: DevOps world → Tests, and .immersa_cache/deploy/DEVOPS.md.", {"test": target}, run)


async def set_suite_run(pid: str, mode: str, rec: dict) -> None:
    p = await project(pid)
    d = dict((p.get("meta") or {}).get("deploy") or {})
    DT.record_suite(d, mode, rec)
    if mode == "local" and not on_server(p):  # results of a site that was never deployed (written by 1.1 and before) say nothing
        (d.get("suiteRuns") or {}).pop("public", None)
    await set_meta(pid, "deploy", d)


async def suite_run(run: Run, p: dict, target: str | None) -> None:
    """Только сохранённые сценарные тесты (tests.json): без Claude, без токенов, за секунды. Результат по каждому тесту сохраняется."""
    pid = p["id"]
    target = target if target in ("local", "oracle") else deployed_target(p)
    if not target:
        raise ClaudeError("Deploy the project first (PC or your server) — the tests run against the running site.")
    t = DT.target_of(p, target)
    suite = DT.suite_cfg(t.w)
    if not suite:
        raise ClaudeError("There are no saved tests yet. Press “Write tests with Claude” first — he writes them once, then you can run them any time.")
    where = DT.TITLES.get(target, target)
    await message(pid, "user", f"Run saved tests on {where}")
    rows = DT.parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
    ports = DT.published_ports(rows)
    base = DT.suite_base(t, t.port if t.port in ports else (ports[0] if ports else None))
    if not base:
        raise ClaudeError(f"The site is not running on {where} (no published port or public address). Deploy it first.")
    why = await site_answers(base)
    if why:
        raise ClaudeError(f"The site does not open ({base}), so the tests were not run: they would all fail for this one reason. "
                          + (f"Press Deploy, then run the tests again.\n{why}" if target == "oracle" else f"Start it on this PC first (Deploy → This PC).\n{why}"))
    n = len(DT.tests_for(suite, "public" if target == "oracle" else "local"))
    live = LiveTest(pid, target)
    live("phase", {"text": f"saved tests: 0/{n}…", "total": n})
    done = [0]
    out: list[dict] = []

    def one(row: dict) -> None:
        done[0] += 1
        out.append(row)
        live("check", {"i": len(out) - 1, "check": {"name": row["name"], "ok": row["ok"], "detail": row["detail"], "level": row["level"]}})
        live("phase", {"text": f"saved tests: {done[0]}/{n}…"})
    rep = None
    try:
        mode = "public" if target == "oracle" else "local"
        res = await DT.run_suite(base, suite, one, mode=mode, settings=DT.test_settings(t.w)[mode], exec_fn=DT.exec_in(t), headers=DT.test_headers(t.w), ignored=DT.ignored_set(t.w))
        ran = [r for r in res if not r.get("skipped") and not r.get("na")]
        good = sum(1 for r in ran if r["ok"])
        rep = {"ok": bool(ran) and good == len(ran), "counts": {"ok": good, "fail": len(ran) - good, "warn": 0}}
    finally:
        await live.end(rep)
    last = DT.suite_record(res, target, base, mode)
    await set_suite_run(pid, mode, last)
    await save_suite(run, p, t.w)
    bad = [r for r in last["rows"] if not r["ok"] and not r.get("ignored")]
    await message(pid, "assistant", f"Saved tests on {where} ({'public site' if mode == 'public' else 'this PC'}): {'all passed ✓' if rep['ok'] else 'FAILED ✗'} — "
                  f"{len(ran) - len(bad)}/{len(ran)} passed."
                  + ("".join(f"\n✗ {r['name']}: {r['detail'].splitlines()[0]}" for r in bad[:5])), {"test": target}, run)


def deployed_target(p: dict) -> str | None:
    """Where the site really runs. A port kept on the server or a check that found nothing there is not a deploy: only a finished one counts."""
    w = Path(p["workDir"]) / ".immersa_cache" / "deploy"
    tg = DT.load(w).get("targets") or {}
    if on_server(p):
        return "oracle"
    if "local" in tg or (((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}).get("ok"):
        return "local"
    return "oracle" if (tg.get("oracle") or {}).get("url") else None  # deployed by an old version: only its address is known


def on_server(p: dict) -> bool:
    od = ((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}
    return bool(od.get("ok")) and not od.get("deleted")


async def site_answers(base: str, tries: int = 3) -> str:
    """"" when the site answers anything at all, otherwise why not. Asked before the tests: a site that is not there is ONE problem, not a failure of every test."""
    import httpx
    why = ""
    for i in range(tries):
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
                await c.get(base + "/")
            return ""
        except httpx.HTTPError as e:
            why = str(e)[:160] or e.__class__.__name__
            if i + 1 < tries:
                await asyncio.sleep(2)
    return why


async def ensure_test_key(run: Run, p: dict, target: str, seen: int = 0) -> str:
    """The rule for every server with a rate limiter: it must know the test key. The code is read first (free); Claude is called only when the key is missing or compared unsafely.
    The project is rebuilt on this PC; a real server is never touched by this: the user deploys. -> a line for the chat, "" when there was nothing to do."""
    if not p.get("workDir") or not Path(p["workDir"]).is_dir():
        return ""
    s = await asyncio.to_thread(RL.scan, p["workDir"])
    if s["key"] and not s["unsafe"] and not seen or not s["limited"] and not seen:
        return ""
    if s["key"] and not s["unsafe"] and target == "oracle":
        return "⚠ The site answers the tests with 429, although the code knows the test key: the version on the server is older. Press Deploy, then run the tests again."
    if is_ro(p):
        return "⚠ The server has a rate limiter without a test key, and the project is read-only: some tests will be answered with 429. Allow editing in the Code world, then I add the key."
    what = ", ".join(dict.fromkeys(x["what"] for x in s["places"])) or "a rate limiter"
    await activity(run.pid, run.kind, "info", f"the server limits requests ({what}) and does not know the test key — adding it…")
    await commit(run.pid, "Before the test key (autosave)")
    await run_claude(run, p, RL.prompt(header(p), s, TEST_SUPPORT, seen) + "\n" + TOOL_TIPS, "edit", model=FAST, session=False, env={**_chat_env(p), "MAX_THINKING_TOKENS": "4000"}, max_turns=30)
    s = await asyncio.to_thread(RL.scan, p["workDir"])
    if not s["key"]:
        return "⚠ Claude could not add the test key to the rate limiter. Tests that are answered with 429 will be shown as failed; ask in the chat to add it."
    DT.test_token(DT.target_of(p, target).w)
    await commit(run.pid, "The rate limiter knows the test key")
    where = ", ".join(s["keyFiles"][:3])
    if target == "oracle":
        return f"🔑 The rate limiter ({what}) now lets the tests through with a secret key ({where}). It works on the site after the next deploy; until then some tests may be answered with 429."
    h = DT.Holder()
    run.subs.append(h)
    try:
        await activity(run.pid, run.kind, "info", "rebuilding the project on this PC with the test key…")
        code, out = await DT.op(p, "local", ["up"], h, lambda _l: None)
    finally:
        run.subs.remove(h)
    if run.stopped:
        raise ClaudeError("Stopped")
    if code != 0:
        raise ClaudeError("The test key was added to the rate limiter, but the project does not start any more:\n" + out[-900:] + "\n\nThe version before is in Code → Versions.")
    return f"🔑 The rate limiter ({what}) now lets the tests through with a secret key ({where}). Everybody else is limited as before."


async def save_suite(run: Run | None, p: dict, w: Path, why: str = "") -> dict:
    """Saves what the tests are now. When they changed since the last time (whoever changed them), also WHAT changed in the coverage: the map in the Tests tab and a card in the chat."""
    pid = p["id"]
    eps = (p.get("board") or {}).get("endpoints") or []
    info = DT.suite_info(w, eps)
    old = (((await project(pid)).get("meta") or {}).get("deploy") or {}).get("suite") or {}
    info["map"] = CV.web_map(DT.suite_cfg(w), DT.known_endpoints(w, eps)) if info["count"] else []
    info["hash"] = CV.fingerprint(DT.suite_cfg(w))
    up = CV.web_update(old, info, why)
    info["update"] = up or old.get("update") or (CV.baseline("web", info) if info["count"] else None)
    await set_deploy(pid, "suite", info)
    if up:
        await message(pid, "assistant", CV.text(up), {"coverage": CV.card(up)}, run)
    return info


QUALITY_ROUNDS = 2  # how many times Claude is sent back to work when the saved tests are not good enough


def quality_line(info: dict) -> str:
    """One line for the chat: the measured coverage and what is still wrong."""
    q, c = info.get("quality") or {}, info.get("coverage") or {}
    out = []
    if c.get("total"):
        out.append(f"Functional coverage: {c['pct']}% ({c['covered']} of {c['total']} endpoints work in a test, minimum {c['target']}%) {'✓' if c['ok'] else '✗'}")
    if q.get("bad"):
        out.append(f"✗ {q['bad']} test problem{'' if q['bad'] == 1 else 's'} (see DevOps → Tests)")
    if q.get("parity"):
        out.append("✗ The tested stack is not like production: " + "; ".join(f"{x['text']} ({x['file']}:{x['line']})" for x in q["parity"][:3]))
    return "\n".join(out)


async def raise_quality(run: Run, p: dict, t, target: str, rounds: int = QUALITY_ROUNDS) -> str:
    """The code measures the saved tests (quality.py); while they cover less than 80% of the functionality or contain tests that prove nothing, Claude gets the exact list
    and improves them. No Claude run (no tokens) when they are good. -> the text of his last answer."""
    eps, last, before = (p.get("board") or {}).get("endpoints") or [], "", None
    for n in range(rounds):
        g = QG.gate(DT.suite_cfg(t.w), DT.known_endpoints(t.w, eps), t.w)
        todo = QG.todo_text(g)
        score = (g["coverage"]["covered"], -g["bad"])
        if not todo or run.stopped or score == before:  # good enough, stopped, or the last round changed nothing (another one would only burn tokens)
            break
        before = score
        await activity(run.pid, run.kind, "info", f"the tests are not good enough yet: coverage {g['coverage']['pct']}%, {g['bad']} problem(s) — improving, round {n + 1} of {rounds}…")
        code = await asyncio.to_thread(DT.code_snippets, p["workDir"], g["coverage"]["uncovered"], 12000) if g["coverage"]["uncovered"] else ""
        prompt = (f"{header(p)}\n\nThe saved HTTP tests of “{p['title']}” ({t.w / DT.SUITE_FILE}) did not pass Immersa's quality gate. Target: {DT.TITLES[target]} ({t.describe()}).\n\n{todo}\n\n"
                  + (f"Code of the endpoints without a test (already found for you):\n{code}\n" if code else "")
                  + "Rules: ADD tests for the endpoints and change ONLY the listed tests (Edit, never rewrite the file). Real requests to the running product with realistic data, checks of the CONTENT of the answer, "
                  "at least one negative test per new feature, clean-up for everything a test creates, no mocks, nothing skipped or switched off. Never make a test accept anything just to pass. "
                  "A feature that really cannot be tested (a paid third party) stays uncovered: name it in your answer.\n"
                  f"Check with `immersa-devops suite --only <text>`.\n{DT.TESTS_HELP}\n{TOOL_TIPS}\nFinal answer: max 5 lines.")
        res = await run_claude(run, p, prompt, "tools", model=FAST, session=False, cwd=str(t.w), tools=DT.CLAUDE_TOOLS,
                               env={**DT.tool_env(run.pid, target), "MAX_THINKING_TOKENS": "4000"}, add_dirs=[str(t.w.parent.parent), p["workDir"]], max_turns=40)
        last = extract_blocks(res)[0] or last
    return last


async def tests_write_run(run: Run, p: dict) -> None:
    """Claude один раз пишет сценарные тесты в .immersa_cache/deploy/tests.json и сам их прогоняет; дальше они запускаются кнопкой без него."""
    pid = p["id"]
    target = deployed_target(p)
    if not target:
        raise ClaudeError("Deploy the project first (PC or your server) — tests are written and checked against the running site.")
    t = DT.target_of(p, target)
    await message(pid, "user", "Write scenario tests for the site")
    key_note = await ensure_test_key(run, p, target)
    eps = "\n".join(f"- {e.get('method')} {e.get('path')}{' (requires sign-in)' if e.get('auth') else ''} — {e.get('desc', '')}"
                    for e in (p.get("board") or {}).get("endpoints") or [])
    eps_ = [f"{str(e.get('method') or 'GET').upper()} {e.get('path')}" for e in (p.get("board") or {}).get("endpoints") or [] if e.get("path")][:40]
    prompt = (QA_PROMPT.replace("@TITLE@", p["title"]).replace("@TARGET@", DT.TITLES[target]).replace("@DESC@", t.describe())
              .replace("@DIR@", str(t.w)).replace("@HELP@", DT.TESTS_HELP).replace("@EPS@", eps or "(none - find the routes in the code)"))
    base_ = ""
    try:
        rows_ = DT.parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
        pp = DT.published_ports(rows_)
        base_ = DT.suite_base(t, t.port if t.port in pp else (pp[0] if pp else None))
    except Exception:  # noqa: BLE001 — the digest is only a shortcut for Claude
        pass
    spec_ = (await DT.openapi_spec(base_, DT.test_headers(t.w))) if base_ else None
    if spec_:
        (t.w / DT.AUTO_FILE).write_text(json.dumps(spec_, ensure_ascii=False), encoding="utf-8")  # Immersa generates the routine tests from it
    sk_ = ""
    if spec_:  # a first tests.json written by Immersa itself: Claude completes it instead of writing everything
        try:
            skel = DT.skeleton_suite(spec_)
            (t.w / DT.SUITE_FILE).write_text(json.dumps(skel, ensure_ascii=False, indent=1), encoding="utf-8")
            sk_ = (f"A FIRST tests.json ALREADY EXISTS in the working folder: Immersa generated it from the contract ({len(skel['tests'])} tests"
                   f"{', shared account setup/teardown' if skel.get('setup') else ', NO shared account: it could not find register + login endpoints'}). Do NOT rewrite it. "
                   "1) `immersa-devops suite` 2) fix every failure with a small Edit (the real API differs from the contract: field names, status codes, auth) 3) then ADD the meaningful tests "
                   "(lifecycles with checks, other users' data, business rules, security specifics). If there is no shared account, add setup/teardown yourself.")
        except Exception:  # noqa: BLE001 — the skeleton is only a shortcut
            sk_ = ""
    prompt = prompt.replace("@SKELETON@", sk_ or "(no skeleton: write tests.json yourself)")
    if p.get("workDir") and eps_:  # the handlers of all endpoints, found once by Immersa: Claude otherwise spends 20+ turns on search/read (each turn pays for the whole context)
        code_ = await asyncio.to_thread(DT.code_snippets, p["workDir"], eps_, 14000)
        if code_:
            prompt += ("\n\nCODE OF THE ENDPOINTS (already found for you: do not open these files again, read more only when a snippet is not enough):\n" + code_)
    prompt += "\n\n" + TOOL_TIPS + " Run the whole suite as few times as possible: once after writing everything and once at the very end - Immersa repeats it a second time itself."
    api_ = (await DT.openapi_digest(base_, spec=spec_)) if spec_ else ""
    prompt = prompt.replace("@OPENAPI@", (api_ + "\n\nIMMERSA ALREADY WRITES THESE TESTS ITSELF FROM THE CONTRACT (do not write them, they are added automatically): "
                                          "for every AUTH endpoint 'refused without a token'; for every endpoint with an id in the path 'unknown id is a clean 4xx'; for every endpoint with a JSON body "
                                          "'empty body rejected' and 'broken JSON rejected'. They need the shared account: your setup must `save` the token as `token` (cookie apps need nothing). "
                                          "Write only what needs thinking: happy paths and lifecycles, field values, other users' data, business rules, sign-up/sign-in cases, pagination, security specifics.")
                            if api_ else "(the site has no /openapi.json: read the routes in the code)")
    DT.test_token(t.w)  # the secret that lets the tests past the rate limiter (also written to the deploy .env)
    res = await run_claude(run, p, prompt, "tools", model=FAST, session=False, cwd=str(t.w), tools=DT.CLAUDE_TOOLS,
                           env={**DT.tool_env(pid, target), "MAX_THINKING_TOKENS": "6000"}, add_dirs=[str(t.w.parent.parent)], max_turns=45)
    display, _, _, _ = extract_blocks(res)
    if DT.suite_cfg(t.w).get("tests"):
        extra_ = await raise_quality(run, p, t, target)
        display = "\n\n".join(x for x in (display, extra_) if x)
    info = await save_suite(run, p, t.w, "written")
    if not info["count"]:
        raise ClaudeError("Claude did not write .immersa_cache/deploy/tests.json — try again.")
    await activity(pid, "test", "info", f"{info['count']} tests — running the full test…")
    live = LiveTest(pid, target)
    rep = None
    try:
        rep = await DT.test(t, public=True, endpoints=(p.get("board") or {}).get("endpoints") or [], progress=live)
    finally:
        await live.end(rep)
    seen = RL.refused(rep["checks"])
    if seen:  # a limiter the script did not recognise in the code, or a key that does not work
        note = await ensure_test_key(run, p, target, seen)
        key_note = note or key_note
        if note.startswith("🔑") and target == "local":
            rep = await DT.test(t, public=True, endpoints=(p.get("board") or {}).get("endpoints") or [])
    flaky = ""
    try:  # the second run that proves "no flakiness / cleanup works" is made by Immersa (no tokens), not by Claude
        rep2 = await DT.test(t, public=True, endpoints=(p.get("board") or {}).get("endpoints") or [])
        bad1, bad2 = {c["name"] for c in rep["checks"] if c["level"] == "fail"}, {c["name"] for c in rep2["checks"] if c["level"] == "fail"}
        flaky = ("\n⚠ The second run gave a different result — flaky or leftovers from the first run: " + ", ".join(sorted(bad1 ^ bad2))[:300]) if bad1 != bad2 else "\nSecond run: identical ✓ (no flakiness, cleanup works)."
        rep = rep2
    except Exception as e:  # noqa: BLE001 — the first result stands
        flaky = f"\n(the second run could not be made: {str(e)[:120]})"
    await set_deploy(pid, "lastTest", {**rep, "target": target})
    DT.write_docs(p, t.w)
    n = rep.get("counts") or {}
    await message(pid, "assistant", (display + "\n\n" if display else "") +
                  f"{info['count']} tests saved (.immersa_cache/deploy/tests.json). From now on “Run tests” runs them without Claude.\n"
                  f"Result: {'passed ✓' if rep['ok'] else 'FAILED ✗'} — ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · ✗ {n.get('fail', 0)}." + flaky + "\n" + quality_line(info) + (f"\n{key_note}" if key_note else ""),
                  {"test": target}, run)


# Every wasted step is paid for again with the whole context. In the logs 13-20% of the tool calls of tests / deploy runs were errors of exactly these kinds.
TOOL_TIPS = ("Tool tips (they save steps): you already work in the right folder - never start a command with `cd`; one simple command per Bash call (no `&&`, `;`, pipes, `$()`); "
             "Grep/Glob: plain patterns (`*.py`), NEVER nested braces like {a,{b,c}}, and search the folder you need, not the whole project root (node_modules and venv make it time out); "
             "read a file once, with offset/limit for big ones. Do independent reads and searches in ONE message (parallel tool calls) and make several changes to one file with one MultiEdit: "
             "every extra step pays for the whole context again.")
TERSE = "Final answer: at most 6 lines - what was done, how to run it, what is left. Do not restate the diff or the plan."


async def moretests_run(run: Run, p: dict) -> None:
    """Claude ADDS tests for what the saved ones do not cover: endpoints without a test and code changed after the tests were written. Existing tests stay untouched."""
    pid = p["id"]
    target = deployed_target(p)
    if not target:
        raise ClaudeError("Deploy the project first (PC or your server) — new tests are checked against the running site.")
    t = DT.target_of(p, target)
    eps_all = (p.get("board") or {}).get("endpoints") or []
    before = DT.suite_info(t.w, eps_all)
    if not before["count"]:
        raise ClaudeError("There are no saved tests yet. Press “Write tests with Claude” first.")
    uncovered = (before.get("coverage") or {}).get("uncovered") or []
    changed = await asyncio.to_thread(DT.changed_files, p.get("workDir"), before.get("at"))
    await message(pid, "user", "Add tests for the latest changes")
    note = await ensure_test_key(run, p, target)
    if note:
        await message(pid, "assistant", note, {"test": target}, run)
    bad = QG.todo_text(QG.gate(DT.suite_cfg(t.w), DT.known_endpoints(t.w, eps_all), t.w))
    if bad and not changed:  # nothing new in the code, but the saved tests cover too little or prove nothing: only that is repaired
        text = await raise_quality(run, p, t, target)
        after = await save_suite(run, p, t.w, "improved")
        await message(pid, "assistant", (text + "\n\n" if text else "") + f"{after['count']} tests saved now.\n" + quality_line(after), {"test": target}, run)
        return
    if not uncovered and not changed:
        await message(pid, "assistant", f"Nothing new to cover: every known endpoint has a test and no code changed since the {before['count']} tests were written.", {"test": target}, run)
        return
    code = DT.code_snippets(p["workDir"], uncovered) if uncovered else ""
    names = "\n".join(f"- {n}" for n in before["names"][:80])
    rag_txt = await asyncio.to_thread(RAG.hint, p.get("workDir"), " ".join([*uncovered, *changed[:12]]), 4, 3500)
    prompt = (f"{header(p)}\n\nThe project “{p['title']}” has {before['count']} saved HTTP tests in {t.w / DT.SUITE_FILE}. Add tests ONLY for what they do not cover yet.\n"
              f"Target: {DT.TITLES[target]} ({t.describe()}).\n\n"
              + (f"Endpoints WITHOUT any test ({len(uncovered)}):\n" + "\n".join(f"- {u}" for u in uncovered) + "\n\n" if uncovered else "")
              + (f"Code files changed after the tests were written ({len(changed)}, newest first):\n" + "\n".join(f"- {c}" for c in changed[:30]) +
                 "\nRead what changed in them (Grep, Read) and test the new or changed behaviour: new fields, status codes, validation, permissions, business rules.\n\n" if changed else "")
              + f"Existing tests (do NOT duplicate them):\n{names}\n\n"
              + (f"Code of the uncovered endpoints (already found for you):\n{code}\n" if code else "") + rag_txt +
              "Rules: ADD tests with Edit (never rewrite the file, never change or delete existing tests), set \"covers\" on every new test, keep repetitive ones compact with \"each\", "
              "reuse the shared account setup of the file, add clean-up steps for any data a test creates. Then run only the new ones: `immersa-devops suite --only <text>` and fix your own tests until they pass "
              "(if one fails because the PROJECT is wrong, leave the test, and report it). Routine contract tests (auth gate, unknown id, empty body) are generated by Immersa: do not write them.\n"
              f"{DT.TESTS_HELP}\n{TOOL_TIPS}\nFinal answer: one line per added test group, max 8 lines.")
    DT.test_token(t.w)
    res = await run_claude(run, p, prompt, "tools", model=FAST, session=False, cwd=str(t.w), tools=DT.CLAUDE_TOOLS,
                           env={**DT.tool_env(pid, target), "MAX_THINKING_TOKENS": "4000"}, add_dirs=[str(t.w.parent.parent), p["workDir"]], max_turns=40)
    display, _, _, _ = extract_blocks(res)
    more_ = await raise_quality(run, p, t, target, 1)
    display = "\n\n".join(x for x in (display, more_) if x)
    after = await save_suite(run, p, t.w, "added")
    added = after["count"] - before["count"]
    left = (after.get("coverage") or {}).get("uncovered") or []
    await message(pid, "assistant", (display + "\n\n" if display else "") +
                  (f"{added} test{'' if added == 1 else 's'} added — {after['count']} saved now." if added > 0 else "No new tests were added.") +
                  (f" Still without a test: {len(left)} endpoint{'' if len(left) == 1 else 's'}." if left else "") + " “Run tests” runs all of them without Claude.\n" + quality_line(after), {"test": target}, run)


DEVOPS_CHAT = """[Immersa · DevOps chat] You are the DevOps engineer of the project “@TITLE@”. This is the user's DevOps conversation: deploy, servers, Docker, secrets, domains, logs, performance.
Working folder: @DIR@ (deploy files: docker-compose.yml, Dockerfile.*, .env, tests.json). The project code is in ../.. - read it when needed, change it ONLY if the user asks.
Run operations with the one command `immersa-devops <command>` (one simple command per Bash call, no pipes, no ';', no sleep). Commands:
@HELP@
You have FULL ACCESS to the server through `immersa-devops server "<command>"` (any shell command as the deploy user, sudo works; the whole command is ONE quoted argument; every command is logged).
Use it to investigate and fix server problems yourself (shared Caddy `vrsb-edge`, containers, disk, logs) instead of asking the user to run commands over SSH. The server is shared with other projects: read first, copy a file
before you change it, validate before you reload, and never delete or stop what belongs to other projects. Say in one line what you changed.
Deploying to a server or deleting data: do it only when the user clearly asked for it in this message. Prefer `immersa-devops search <words>` to find code before opening files; relevant passages are often already attached to the message.
Answer briefly (max 8 lines), in the user's language.
@TIPS@"""

TESTS_CHAT = """[Immersa · Tests chat] An answer 429 means that the server's rate limiter does not know the test key; adding it to the project code is always allowed: the limiter skips a request whose header X-Immersa-Test equals the non-empty env IMMERSA_TEST_TOKEN (constant-time comparison), and only the limiter.
 You maintain the saved HTTP tests of the project “@TITLE@”: the file @DIR@/tests.json. This is the user's conversation about tests: add, change, explain or
investigate tests; why one fails; what is not covered. The project code is in ../.. - read it when needed, change it ONLY if the user asks.
Rules: change single tests with Edit (never rewrite the whole file), keep repetitive tests compact with "each", the routine contract tests (auth gate, unknown id, empty body) are generated automatically
by Immersa ("auto" tests, not in the file). Immersa sends the X-Immersa-Test header itself. Re-run with `immersa-devops suite --only <text>` (one simple command per Bash call, no pipes, no sleep).
@HELP@
Answer briefly (max 8 lines), in the user's language.
@TIPS@"""


async def chan_chat_run(run: Run, p: dict, b: "RunIn") -> None:
    """A message typed in the DevOps or Tests chat: its own Claude session (kept between messages), tools for the deploy folder, only short context."""
    pid, ch = p["id"], CH.get()
    run.title = "Claude is working on DevOps" if ch == "devops" else "Claude is working on the tests"
    text = (b.text or "").strip()
    if not text and not b.images:
        raise AppError(400, "Empty message")
    target = deployed_target(p) or "local"
    t = DT.target_of(p, target)
    t.w.mkdir(parents=True, exist_ok=True)
    DT.test_token(t.w)
    paths = await asyncio.to_thread(save_images, p, b.images or [], t.w) if b.images else []  # photos / screenshots: Claude opens them with Read
    await message(pid, "user", text or ("📷" if paths else ""), {"images": [i.get("thumb") for i in (b.images or [])[:4] if str(i.get("thumb") or "").startswith("data:image/")]} if paths else None)
    if paths:
        text = (text or "Look at the attached photo(s) and tell me what you see that matters here.") + (
            "\n\n[The user attached " + str(len(paths)) + " photo(s). Open each with the Read tool and look at it before answering:\n" + "\n".join("- " + x for x in paths) + "]")
    q = Q.match(ch, text) if not paths else None
    if q:  # a plain command ("logs api", "run tests", "coverage"): answered by Immersa itself - no Claude, no tokens
        run.title = "Answering without AI"
        kindq, args = q
        if kindq == "coverage":
            await message(pid, "assistant", Q.coverage_text(DT.suite_info(t.w, (p.get("board") or {}).get("endpoints"))) + "\n\n(answered without AI — 0 tokens)", None, run)
            return
        if kindq == "suite":
            await message(pid, "assistant", "Running the saved tests (no AI, no tokens)…", None, run)
            return await suite_run(run, p, target if target in ("local", "oracle") else None)
        h = DT.Holder()
        run.subs.append(h)
        code, out = await DT.op(p, target, args, h, lambda l_: None)
        await message(pid, "assistant", f"`immersa-devops {' '.join(args)}` — {'ok' if code == 0 else 'failed (code ' + str(code) + ')'}\n\n```\n{RAG.mask(Q.tail(out))}\n```\n(answered without AI — 0 tokens)", None, run)
        return
    first = not (((p.get("meta") or {}).get("sessions") or {}).get(ch))
    ctx = (DEVOPS_CHAT if ch == "devops" else TESTS_CHAT).replace("@TITLE@", p["title"]).replace("@DIR@", str(t.w)).replace("@HELP@", DT.HELP if ch == "devops" else DT.TESTS_HELP).replace("@TIPS@", TOOL_TIPS)
    back = ""
    if first:  # a fresh session (new chat or reset after it grew): replay only the last few messages of THIS chat
        old = [m for m in after_divider([x for x in (p.get("chat") or []) if x.get("ch", "arch") == ch]) if m["role"] in ("user", "assistant")][-6:]
        if old:
            back = "\n\nRecent messages of this chat (short):\n" + "\n".join(f"{'User' if m['role'] == 'user' else 'Claude'}: {m['text'][:350]}" for m in old)
    env = {**DT.tool_env(pid, target), "MAX_THINKING_TOKENS": "4000"}
    if p.get("codeFiles") and len(text) > 25 and not re.match(r"^\s*(да|нет|ок|ok|yes|no|go|давай)\b", text, re.I):
        text += await asyncio.to_thread(RAG.hint, p.get("workDir"), text, 4, 3000)  # relevant project passages, so Claude does not have to open files one by one  # operations, not deep design: small thinking budget
    if NT.NATIVE_ON:  # the same live Claude Code conversation as the main chat, in the folder of the deployment
        res = await NT.ask(run, p, text, rules=ctx + back, world="", recent="", model=FAST, chan=ch, cwd=str(t.w), tools=DT.CLAUDE_TOOLS, env=env,
                           add_dirs=[str(t.w.parent.parent)])
    else:
        res = await run_claude(run, p, (ctx + back + "\n\nUser: " if first else "") + text, "tools", model=FAST, session=True, chan=ch, cwd=str(t.w),
                               tools=DT.CLAUDE_TOOLS, env=env, add_dirs=[str(t.w.parent.parent)], max_turns=30)
    display, _, _, _ = extract_blocks(res)
    await message(pid, "assistant", display or res or "Done.", None, run)
    if ch == "tests":
        await save_suite(run, p, t.w)


CODE_ROUNDS = 3  # write -> run -> repair: how many times Claude may work on the tests of a project in one go


async def codetests_measure(run: Run, p: dict, base: dict | None = None, card: bool = True, why: str = "") -> dict:
    """Runs the project's own tests on this PC (no Claude, no tokens) and saves the result for the Tests tab. When the tests changed, also what changed in the coverage:
    compared with `base`, or with the last saved result. card=False: a step in the middle of the work, nothing is announced yet."""
    pid, kind = p["id"], p.get("kind") or ""
    h = CT.Holder()
    run.subs.append(h)
    live = LiveTest(pid, "code")
    loop = asyncio.get_running_loop()
    seen = [0]
    last = [0.0]

    def say(line: str) -> None:
        now = time.time()
        if line.startswith(("preparing", "running")) or now - last[0] > 2:  # a line every two seconds is enough to see that it lives
            last[0] = now
            asyncio.run_coroutine_threadsafe(activity(pid, run.kind, "info", line[:300]), loop)
            loop.call_soon_threadsafe(live, "phase", {"text": line[:120]})

    def one(r: dict) -> None:
        i = seen[0]
        seen[0] += 1
        if i < 1500:
            loop.call_soon_threadsafe(live, "check", {"i": i, "check": {"name": r["name"], "ok": r["ok"], "detail": r["detail"][:300], "level": "ok" if r["ok"] else "fail"}})
    rec = None
    try:
        rec = await asyncio.to_thread(CT.run, p["workDir"], kind, say, one, h, lambda: run.stopped)
    except CT.TestError as e:
        raise ClaudeError(str(e))
    finally:
        run.subs.remove(h)
        await live.end({"ok": bool(rec["total"]) and rec["passed"] == rec["total"], "counts": {"ok": rec["passed"], "fail": rec["total"] - rec["passed"]}} if rec else None)
    if run.stopped:
        raise ClaudeError("Stopped")
    old = ((await project(pid)).get("meta") or {}).get("codeTests") or {}
    up = CV.code_update(base if base is not None else old, rec, why) if card else None
    rec["update"] = up or old.get("update") or (CV.baseline("code", rec) if card and rec["total"] else None)
    await set_meta(pid, "codeTests", rec)
    if up:
        await message(pid, "assistant", CV.text(up), {"coverage": CV.card(up)}, run)
    return rec


def codetests_line(rec: dict) -> str:
    c = rec["coverage"]
    if not rec["total"]:
        return "There are no tests yet."
    out = f"{'All ' + str(rec['total']) + ' tests passed ✓' if rec['passed'] == rec['total'] else str(rec['total'] - rec['passed']) + ' of ' + str(rec['total']) + ' tests failed ✗'} ({', '.join(rec['tools'])}, {rec['secs']} s)."
    if c["needed"]:
        out += f"\nCode covered by the tests: {c['pct']}% (minimum {c['target']}%) {'✓' if c['ok'] else '✗'}" if c["pct"] is not None else "\nCoverage could not be measured ✗"
        out += (" · not measured: " + "; ".join(f"{x} ({CT.COV_HINT.get(x, 'no coverage report')})" for x in c["unknown"])) if c["unknown"] else ""
    if rec["missing"]:
        out += "\n✗ No tests at all for: " + ", ".join(rec["missing"])
    bad = sum(1 for x in rec["findings"] if x["level"] == "bad")
    if bad:
        out += f"\n✗ {bad} place(s) where a test is switched off or proves nothing"
    return out + "".join(f"\n✗ {r['name']}: {(r['detail'].splitlines() or [''])[0][:160]}" for r in rec["rows"][:5] if not r["ok"])


async def codetests_run(run: Run, p: dict) -> None:
    await message(p["id"], "user", "Run the tests")
    rec = await codetests_measure(run, p)
    await message(p["id"], "assistant", codetests_line(rec), {"codeTests": True}, run)


async def codetests_write(run: Run, p: dict) -> None:
    """Claude writes (or repairs) the tests of a project that is not a web site; the code runs them, measures the coverage and sends him back until they are good."""
    pid, kind = p["id"], p.get("kind") or ""
    if is_ro(p):
        raise ClaudeError("The project is read-only — allow editing in the Code world")
    if not p.get("codeFiles"):
        raise ClaudeError("There is no code in the project yet, so there is nothing to test.")
    await message(pid, "user", "Write the tests and make them good")
    rec = start = await codetests_measure(run, p)  # what exists already, free of charge
    first, display, prev = not rec["total"], "", None
    for n in range(CODE_ROUNDS):
        todo = CT.problems_text(rec)
        score = (rec["passed"], rec["total"], rec["coverage"]["covered"], sum(1 for x in rec["findings"] if x["level"] == "bad"))
        if not todo or score == prev:  # good, or the last round changed nothing: another one would only burn tokens
            break
        prev = score
        await activity(pid, run.kind, "info", f"round {n + 1} of {CODE_ROUNDS}: " + ("writing the tests…" if first and n == 0 else "improving the tests…"))
        if n == 0:
            await commit(pid, "Before the tests (autosave)")
        res = await run_claude(run, p, CT.prompt(header(p), kind, rec, first and n == 0) + "\n" + TOOL_TIPS, "edit", model=FAST, session=False, env={**_chat_env(p), "MAX_THINKING_TOKENS": "6000"}, max_turns=70)
        display = extract_blocks(res)[0] or display
        rec = await codetests_measure(run, p, card=False)
    if rec is not start:  # one picture for all rounds: from the state before the first one to the state now
        up = CV.code_update(start, rec, "written" if first else "improved")
        if up:
            rec["update"] = up
            await set_meta(pid, "codeTests", rec)
            await message(pid, "assistant", CV.text(up), {"coverage": CV.card(up)}, run)
    await message(pid, "assistant", (display + "\n\n" if display else "") + codetests_line(rec), {"codeTests": True, "codeChanged": True}, run)
    await commit(pid, f"Tests: {rec['passed']} of {rec['total']} pass" + (f", {rec['coverage']['pct']}% of the code covered" if rec["coverage"]["pct"] is not None else ""))


async def fixtests_run(run: Run, p: dict, text: str) -> None:
    """The pre-deploy tests failed on this PC: Claude fixes the project (or a wrong test), then the tests are run again on this PC."""
    pid = p["id"]
    w = DT.target_of(p, "local").w
    d = ((p.get("meta") or {}).get("deploy") or {})
    last = ((d.get("suiteRuns") or {}).get("local") or {})
    only = {x for x in (text or "").split("\n") if x.strip()}
    bad = [r for r in last.get("rows") or [] if not r.get("ok") and not r.get("ignored") and not r.get("skipped")
           and (not only or (r.get("tname") or r["name"]) in only)]
    if not bad:
        raise ClaudeError("There are no failed tests to fix. Run the tests on this PC first.")
    await message(pid, "user", f"Fix {len(bad)} failed test(s)")
    seen = RL.refused(bad)
    note = await ensure_test_key(run, p, "local", seen) if seen else ""
    if note:
        await message(pid, "assistant", note, {"test": "local"}, run)
    cov = {str(t_.get("name")): t_.get("covers") or [] for t_ in DT.suite_cfg(w).get("tests") or []}
    items = "\n".join(f"- {r.get('tname') or r['name']} [covers: {', '.join(cov.get(r.get('tname') or r['name']) or []) or '-'}]\n    " +
                      "\n    ".join(str(r["detail"]).splitlines()[:6])[:900] for r in bad[:25])
    eps = sorted({c for r in bad for c in (cov.get(r.get("tname") or r["name"]) or [])})[:12]
    code = DT.code_snippets(p["workDir"], eps) if eps else ""
    rag_txt = await asyncio.to_thread(RAG.hint, p.get("workDir"), " ".join(f"{r.get('tname') or r['name']} {str(r['detail'])[:200]}" for r in bad[:6]), 4, 3500)
    prompt = (f"{header(p)}\n\nThe saved HTTP tests failed against the project running in Docker on this PC. Make them pass the RIGHT way.\n"
              f"Tests: {w / DT.SUITE_FILE}\nFailed ({len(bad)}):\n{items}\n\n"
              "For each failure decide first (read only the code of that endpoint, use Grep):\n"
              "  - a REAL DEFECT in the project (wrong status, 500 on bad input, data of another user readable, missing check): fix the project code;\n"
              "  - a WRONG TEST (wrong path/field/status that the API really never promised): fix only that test in tests.json with Edit.\n"
              "Tests whose name starts with \"auto\" are generated by Immersa from the OpenAPI contract and are not in tests.json: for them fix the project (a clean 4xx instead of a 500, a missing auth check).\n"
              "Never weaken a test just to turn it green, never delete a test, never touch other tests. A 429 means the rate limiter has no test switch: "
              f"{TEST_SUPPORT}\n"
              + (f"Code of the failing endpoints (already found for you; read more only if you must):\n{code}\n" if code else "") + rag_txt +
              "No need to run or deploy anything: Immersa rebuilds the project and re-runs the tests right after you. Final answer: one line per failure (what was wrong, what you changed), max 8 lines.")
    prompt += "\n" + TOOL_TIPS
    models = [LIGHT, FAST] if CHEAP_FIRST and LIGHT and LIGHT != FAST else [FAST]  # IMMERSA_CHEAP_FIRST=1: the light model tries first, the normal one only if the tests still fail
    for i, mdl in enumerate(models):
        res = await run_claude(run, p, prompt, "edit", model=mdl, session=False, env={**_chat_env(p), "MAX_THINKING_TOKENS": "6000"}, max_turns=45 if i == 0 else 60)
        display, _, _, _ = extract_blocks(res)
        await message(pid, "assistant", (display or "Done.") + "\n\nNow rebuilding the project on this PC and re-running the tests…", {"test": "local"}, run)
        try:
            await predeploy_gate(run, p, w, lambda t_: activity(pid, "fixtests", "info", t_), lambda: run.stopped, lambda l_: None, force=True)
        except ClaudeError as e:
            if i + 1 < len(models) and not run.stopped:
                await activity(pid, "fixtests", "info", f"The light model did not get it ({str(e).splitlines()[0][:120]}) — trying again with {FAST}")
                prompt += f"\n\nA first attempt by a lighter model was not enough, the tests still fail:\n{str(e)[:1200]}\nLook at what it changed (git diff) and finish the job."
                continue
            await message(pid, "assistant", f"Still failing after the fix:\n{e}\n\nPress “Fix all with Claude” again or “Ignore”.", {"test": "local"}, run)
            return
        break
    await message(pid, "assistant", "✓ Everything passes on this PC now. You can deploy.", {"test": "local"}, run)


async def cloud_run(run: Run, p: dict, pl: dict) -> None:
    pid = p["id"]
    docker = ((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}
    providers = (pl.get("blocks") or {}).get("providers") or []
    w = D.work_dir(pid)
    if not (w / "src").exists():
        w = await asyncio.to_thread(D.snapshot, p)

    async def say(text: str) -> None:
        await activity(pid, "cloud", "info", text)
        if text.startswith("Confirm"):
            await message(pid, "assistant", text)  # короткое — прочитается голосом

    accounts = {}
    for pv in providers:  # программы и входы — сами; от пользователя только «Разрешить» в браузере
        try:
            accounts[pv["id"]] = await D.ensure_provider(pv, say, lambda: run.stopped)
        except RuntimeError as e:
            raise ClaudeError(str(e))
    await set_deploy(pid, "plan", {"providers": [{**pv, "account": accounts.get(pv["id"], "")} for pv in providers]})
    res = await run_claude(run, p, D.cloud_prompt(p, w, pl.get("plan", ""), json.dumps(docker, ensure_ascii=False), providers), "tools",
                           model=FAST, session=False, cwd=str(w), tools=D.deploy_tools(providers))
    display, blocks, errs, _ = extract_blocks(res)
    dj = blocks.get("deploy") or {}
    await set_deploy(pid, "cloud", {"urls": dj.get("urls") or [], "resources": dj.get("resources") or [], "notes": dj.get("notes") or []})
    urls = "\n".join(f"• {u.get('service')}: {u.get('url')} {'✓' if u.get('ok') else '⚠'}" for u in dj.get("urls") or [])
    await message(pid, "assistant", (display or "Done") + (f"\n\n{urls}" if urls else ""), {"deploy": "cloud"}, run)


def save_images(p: dict, images: list[dict], base: Path | None = None) -> list[str]:
    """Фото из чата → <проект>/.immersa_cache/attach/*.jpg; Claude открывает их инструментом Read. Хранится не больше 40 последних."""
    import base64
    out = []
    d = (Path(base) if base else Path(p["workDir"]) / ".immersa_cache") / "attach"  # base: the folder Claude works in (DevOps / Tests chats), found by an absolute path
    for n, im in enumerate(images[:4]):
        data = str(im.get("data") or "")
        if not data.startswith("data:image/") or "," not in data:
            continue
        head, raw = data.split(",", 1)
        ext = "png" if "png" in head else "jpg"
        try:
            blob = base64.b64decode(raw, validate=False)
        except Exception:
            continue
        if not blob or len(blob) > 12_000_000:
            continue
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{int(time.time() * 1000)}-{n + 1}.{ext}"
        f.write_bytes(blob)
        out.append(str(f) if base else f".immersa_cache/attach/{f.name}")
    if d.exists():
        old = sorted(d.glob("*"), key=lambda x: x.stat().st_mtime)[:-40]
        for x in old:
            try: x.unlink()
            except OSError: pass
    return out


async def save_plan(pid: str, kind: str, request: str, plan: str, card_id: str | None = None, blocks: dict | None = None) -> str:
    plan_id = new_id(6)
    await set_meta(pid, "plan", {"id": plan_id, "kind": kind, "request": request, "plan": plan, "cardId": card_id,
                                 "blocks": blocks or None, "ts": int(time.time() * 1000)})
    return plan_id


# ---------------- выполнение ----------------
async def execute(run: Run, b: "RunIn") -> None:
    pid, kind = run.pid, run.kind
    CH.set(b.ch if kind == "chat" and b.ch in ("devops", "tests") else chan_of(kind))
    await set_busy(pid, run)
    try:
        p = await project(pid, chat=10 if kind == "chat" else 0)
        if kind == "chat" and CH.get() != "arch":
            await chan_chat_run(run, p, b)
        elif kind == "chat":
            if b.text:  # API keys in the message → saved as project secrets, the chat shows [🔑 NAME] instead
                try:
                    wsec = DT.target_of(p, "oracle").w
                    clean, found = SS.extract(b.text, SS.load_user(wsec))
                    for k, v in found:
                        SS.put(p["workDir"], wsec, k, v)
                    if found:
                        b.text = clean
                        MEM.add(p, "Saved secret(s) from the chat: " + ", ".join(k for k, _ in found))
                        await activity(pid, "secrets", "info", "key(s) saved as " + ", ".join(k for k, _ in found) + " — hidden from the chat and from Git")
                except (SS.SecretError, OSError) as e:
                    await activity(pid, "secrets", "info", f"could not save a key: {e}")
                mr = MEM.REMEMBER.match(b.text)
                if mr:
                    MEM.add(p, "User: " + mr.group(2).strip())
            paths = await asyncio.to_thread(save_images, p, b.images or [])
            shown = b.text or ("📷" if paths else "")
            await message(pid, "user", shown, {"images": [i.get("thumb") for i in (b.images or [])[:4] if str(i.get("thumb") or "").startswith("data:image/")]} if paths else None)
            p["_server"] = wants_server(b.text or "")
            ask = (b.text or "").strip() or "Look at the attached photo(s) and tell me what you see that matters for this project."
            if paths:
                ask += ("\n\n[The user attached " + str(len(paths)) + " photo(s). Open each with the Read tool and look at it before answering:\n"
                        + "\n".join("- " + x for x in paths) + "]")
            if NT.NATIVE_ON:  # the chat is a real Claude Code conversation (see native.py): no plan cards, Claude acts directly
                sel = next((c for c in p["board"]["cards"] if c["id"] == b.cardId), None)
                if sel:
                    ask = f"[The user selected the card {sel['id']} (“{sel['name']}”)]\n" + ask
                res = await NT.ask(run, p, ask, rules=native_rules(p) + "\n\n" + TOOL_TIPS + " " + TERSE, world=world_ctx(p), recent=recent_chat(p),
                                   hint=await _hint(p, ask, know=False), knowledge=K.hint(p.get("workDir")), model=FAST)
                display, blocks, errs, _plan = extract_blocks(res)
                done = await apply_blocks(pid, blocks) if blocks else []
                if errs:
                    display += "\n\n⚠ Could not parse JSON: " + "; ".join(errs)
                extra = {"boardChanged": True} if "stack" in blocks else None
                await message(pid, "assistant", (display or "(empty reply)") + (f"\n\nUpdated: {', '.join(done)}" if done else ""), extra, run)
                if done:
                    await commit(pid, f"{'Architecture' if 'stack' in blocks else 'Claude'}: {short(b.text)}")
                await after_change(run, p, b.text or "")
                return
            res = await run_claude(run, p, plan_prompt(p, ask, b.cardId) + await _hint(p, ask) + recent_chat(p), "read", model=FAST, max_turns=30)  # a question needs a few reads, not a hunt
            display, blocks, errs, plan = extract_blocks(res)
            if plan or blocks:
                if not plan:  # Claude сразу прислал изменения — превращаем их в план, применим после подтверждения
                    plan = "Apply the proposed changes: " + ", ".join({"stack": "architecture", "logic": "logic", "devops": "pricing"}[k] for k in blocks)
                plan_id = await save_plan(pid, "chat", b.text or "", plan, b.cardId, blocks or None)
                await message(pid, "assistant", (display + "\n\n" if display else "") + plan, {"plan": plan_id}, run)
            else:
                await message(pid, "assistant", display or "(empty reply)", None, run)
        elif kind == "approve":
            pl = (p.get("meta") or {}).get("plan")
            if not pl or pl.get("id") != b.planId:
                raise ClaudeError("This plan was already run or cancelled")
            await set_meta(pid, "plan", None)
            await message(pid, "user", "Plan approved — go ahead")
            first = ((pl.get("plan") or "").strip().splitlines() or [""])[0]
            MEM.add(p, "Approved: " + " ".join(str(pl.get("request") or "").split())[:200] + " → " + re.sub(r"[#*`]", "", first)[:200])
            if pl.get("kind") not in ("cloud",):  # a chat plan: the server only if the user asked for it in his words
                run.server_ok = wants_server(pl.get("request") or "")
                p["_server"] = run.server_ok
            if pl.get("kind") == "cloud":
                await cloud_run(run, p, pl)
            elif pl.get("blocks"):
                done = await apply_blocks(pid, pl["blocks"])
                await message(pid, "assistant", "Applied: " + ", ".join(done), {"boardChanged": "stack" in pl["blocks"]})
                await commit(pid, f"Plan: {short(pl.get('request'))}")
            elif pl.get("kind") == "cloud":
                await cloud_run(run, p, pl)
            elif pl.get("kind") == "implement":
                if is_ro(p):
                    raise ClaudeError("The project is read-only — allow editing in the Code world")
                await commit(pid, "Before implementation (autosave)")
                try:
                    mdl, lvl = await _pick(run, p, pl, b.strong, default_large=True)
                    res = await run_plan(run, p, implement_prompt(p, pl, spec_text(p)) + await _hint(p, f"{pl.get('request', '')}\n{pl.get('plan', '')}") + "\n\n" + TOOL_TIPS + " " + TERSE,
                                         "edit", mdl, lvl, _chat_env(p))
                except ClaudeError as e:
                    await commit(pid, "Implementation interrupted: " + short(str(e)))
                    raise
                await message(pid, "assistant", res or "Done", {"codeChanged": True}, run)
                if not KD.is_web(p.get("kind")):  # a site is tested before every deploy; everything else right here
                    try:
                        await message(pid, "assistant", codetests_line(await codetests_measure(run, p)) + "\nDetails: the Tests tab.", {"codeTests": True}, run)
                    except ClaudeError as e:  # the code is written and saved whatever the tests say
                        await message(pid, "system", f"The tests were not run: {e}")
                await commit(pid, f"Implementation: {short(res.splitlines()[0] if res else '') or 'code by Claude'}\n\n{res[:1500]}")
            else:
                mdl, lvl = await _pick(run, p, pl, b.strong)
                res = await run_plan(run, p, (RC.exec_prompt(p, pl, header(p)) if is_program(p) else exec_prompt(p, pl)) + await _hint(p, f"{pl.get('request', '')}\n{pl.get('plan', '')}"), mode(p), mdl, lvl, _chat_env(p))
                display, blocks, errs, _ = extract_blocks(res)
                done = await apply_blocks(pid, blocks)
                if errs:
                    display += "\n\n⚠ Could not parse JSON: " + "; ".join(errs)
                extra = {"boardChanged": True} if "stack" in blocks else None
                await message(pid, "assistant", (display or "Done") + (f"\n\nUpdated: {', '.join(done)}" if done else ""), extra, run)
                await commit(pid, f"{'Architecture' if 'stack' in blocks else 'Claude'}: {short(pl.get('request'))}\n\n{display[:1500]}")
                await after_change(run, p, pl.get("request") or "")
        elif kind == "compiled" or (kind in ("analyze", "analyze_ai") and (p.get("meta") or {}).get("compiled")):
            await compiled_run(run, p)
        elif kind == "port":
            await port_run(run, p, b.lang or "", b.limit or 0)
        elif kind == "rebuild":
            await after_change(run, p, "", button=True)
        elif kind in ("analyze", "logic", "devops") and await _scripted_kind(run, pid, p, kind):
            pass  # done by a script: no tokens spent (see scripted.py)
        elif kind in ("analyze", "analyze_ai", "logic", "devops"):
            prompts = {"analyze": analyze_prompt, "analyze_ai": analyze_prompt, "logic": logic_prompt, "devops": devops_prompt}
            labels = {"analyze": "Analyze the imported project", "analyze_ai": "Deep analysis of the imported project", "logic": "Map the code logic", "devops": "Find hosting and price it"}
            await message(pid, "user", labels[kind])
            res = await run_claude(run, p, prompts[kind](p), "read", model=FAST, session=False)
            display, blocks, errs, _ = extract_blocks(res)
            want = {"analyze": ("stack", "logic"), "analyze_ai": ("stack", "logic"), "logic": ("logic",), "devops": ("devops",)}[kind]
            done = await apply_blocks(pid, {k: v for k, v in blocks.items() if k in want})
            if errs:
                display += "\n\n⚠ Could not parse JSON: " + "; ".join(errs)
            if not done:
                display += "\n\n⚠ Claude did not return the data — try again."
            await message(pid, "assistant", (display or "Done") + (f"\n\nUpdated: {', '.join(done)}" if done else ""),
                          {"boardChanged": "stack" in blocks} if done else None, run)
            await commit(pid, f"{labels[kind][2:]}")
        elif kind == "implement":
            if is_ro(p):
                raise ClaudeError("The project is read-only — allow editing in the Code world")
            await message(pid, "user", "Write the project code")
            res = await run_claude(run, p, implement_plan_prompt(p, spec_text(p)), "read", model=FAST, session=False)
            display, _, _, plan = extract_blocks(res)
            plan = plan or display
            plan_id = await save_plan(pid, "implement", "Project implementation", plan)
            await message(pid, "assistant", "Implementation plan — approve it and I’ll start coding:\n\n" + plan, {"plan": plan_id})
        elif kind in ("docker", "deploy"):
            await docker_run(run, p)
        elif kind == "local":
            await local_run(run, p)
        elif kind == "oracle":
            await oracle_run(run, p)
        elif kind == "tests":
            await tests_write_run(run, p)
        elif kind == "test":
            await test_run(run, p, b.text if b.text in ("local", "oracle") else "oracle")
        elif kind == "suite":
            await suite_run(run, p, b.text)
        elif kind == "fixtests":
            await fixtests_run(run, p, b.text)
        elif kind == "moretests":
            await moretests_run(run, p)
        elif kind == "codetests":
            await codetests_run(run, p)
        elif kind == "codetests_write":
            await codetests_write(run, p)
        elif kind == "cloud":
            m = p.get("meta") or {}
            docker = (m.get("deploy") or {}).get("docker") or {}
            w = D.work_dir(pid)
            if not (w / "src").exists():
                w = await asyncio.to_thread(D.snapshot, p)
            await message(pid, "user", "Pick clouds and deploy the project")
            res = await run_claude(run, p, D.cloud_plan_prompt(p, w, json.dumps(docker, ensure_ascii=False)), "tools",
                                   model=FAST, session=False, cwd=str(w), tools=D.PLAN_TOOLS)
            display, blocks, errs, _ = extract_blocks(res)
            providers = D.norm_providers((blocks.get("deploy-plan") or {}).get("providers"))
            if not providers:
                raise ClaudeError("Claude could not pick services — try again" + (f" ({errs[0]})" if errs else ""))
            await set_deploy(pid, "plan", {"providers": providers})
            plan = D.plan_text(display, providers)
            plan_id = await save_plan(pid, "cloud", "Cloud deployment", plan, blocks={"providers": providers})
            await message(pid, "assistant", "Deployment plan — approve it and I’ll do the rest:\n\n" + plan, {"plan": plan_id}, run)
        elif kind == "spec":
            await message(pid, "user", "Write the full spec")
            md = SC.spec_md(p)  # the script gathers everything; Claude only words it (no tools, one short call)
            try:
                md = (await run_claude(run, p, SC.spec_polish(header(p), md), "none", model=FAST, session=False)).strip() or md
            except ClaudeError:
                pass  # the script's version is kept
            if md.startswith("```"):
                md = md.split("\n", 1)[1] if "\n" in md else md
                md = md[: md.rfind("```")] if md.rstrip().endswith("```") else md
            copy = SPECS / f"{stamp()}-{pid}.md"
            copy.write_text(md, encoding="utf-8")
            where = f"Copy: specs/{copy.name}"
            if not is_ro(p):
                spec = Path(p["workDir"]) / "SPEC.md"
                spec.write_text(md, encoding="utf-8")
                where = f"{spec}\n" + where
                await commit(pid, "Spec: SPEC.md updated")
            await call("projects", "POST", f"/projects/{pid}/touch")
            await message(pid, "assistant", f"Spec ready ({len(md)} characters):\n{where}", {"spec": True})
    except (ClaudeError, ServiceError) as e:
        try:
            await message(pid, "system", "✗ " + str(e))
        except ServiceError:
            pass
    except Exception as e:  # чтобы задача никогда не «зависла» в занятом состоянии
        import traceback; traceback.print_exc()
        try:
            await message(pid, "system", f"✗ {e.__class__.__name__}: {e}")
        except ServiceError:
            pass
    finally:
        running.pop(pid, None)
        await set_busy(pid, None)
        if kind in ("chat", "approve", "implement", "build", "deploy"):  # after every task: look for leftovers (script, then AI)
            t = asyncio.create_task(_hy_after(pid))
            _tasks.add(t)
            t.add_done_callback(_tasks.discard)


# ---------------- token economy (see economy.py) ----------------
async def _hint(p: dict, text: str, know: bool = True) -> str:
    """Files that most likely matter, from the code map + Logic world — Claude opens them first instead of searching."""
    if not p.get("codeFiles"):
        return ""
    try:
        cm = await call("projects", "GET", f"/projects/{p['id']}/codemap", timeout=60)
        rel = await asyncio.to_thread(EC.relevant_files, p, cm, text)
        files = EC.files_hint(rel)
        return (K.hint(p.get("workDir")) if know else "") + files + RM.hint(p.get("workDir"), rel) + await asyncio.to_thread(RAG.hint, p.get("workDir"), text)  # symbols with lines + the passages themselves: fewer tool turns, fewer tokens
    except Exception:  # noqa: BLE001 — a hint is optional
        return ""


async def compiled_run(run: Run, p: dict) -> None:
    """The architecture of a compiled program: a script takes it apart with open-source tools (rev/), then Claude reads the result and gives the parts their meaning.
    Without Claude the script's architecture stays."""
    pid, root = p["id"], Path(p["workDir"])
    prog = RC.program(p)
    if not prog or not Path(prog).exists():
        raise ClaudeError(f"The program is not there any more: {prog or 'no folder is saved'}. Import it again from where it is now.")
    await message(pid, "user", "Take the program apart and build its architecture")
    loop, h = asyncio.get_running_loop(), DT.Holder()
    run.subs.append(h)

    def say(text: str) -> None:
        asyncio.run_coroutine_threadsafe(activity(pid, run.kind, "info", text), loop)
    try:
        facts = await asyncio.to_thread(RB.analyze, Path(prog), root, say=say, stop=lambda: run.stopped, hold=lambda proc: setattr(h, "proc", proc))
    except (RB.BuildError, OSError) as e:
        raise ClaudeError("Stopped" if run.stopped else str(e))
    finally:
        if h in run.subs:
            run.subs.remove(h)
    b, lg = RB.board(facts), RB.logic(facts)
    await call("projects", "POST", f"/projects/{pid}/board/apply", json=b)
    await set_meta(pid, "logic", norm_logic(lg))
    (root / "REPORT.md").write_text(RB.report(facts), encoding="utf-8")
    n = sum(len(x["units"]) for x in facts["parts"])
    await set_meta(pid, "compiled", {"program": prog, "main": facts["main"], "tech": facts["engine"] or facts["tech"], "parts": n, "files": facts["files"], "at": int(time.time() * 1000)})
    notes = "".join(f"\n⚠ {x}" for x in facts["notes"][:4])
    await message(pid, "assistant", f"{b['summary']} It took {facts['seconds']} s. The restored code is in the Code world, the overview in REPORT.md.{notes}\nClaude is now reading the parts to say what each one does…\nTo change the program, write in this chat what should be different: the original stays as it is, a changed copy is built.", {"boardChanged": True}, run)
    await commit(pid, f"The program was taken apart: {n} parts")
    if not n:  # nothing for Claude to read: an installer, a protected file, tools that are missing
        return
    p = await project(pid)
    try:
        res = await run_claude(run, p, RC.prompt(p, facts, header(p), blocks_help()), "read", model=SMART, session=False, max_turns=90)
    except ClaudeError as e:
        if run.stopped:
            raise
        await message(pid, "system", f"Claude could not describe the parts: {e}. The architecture made by the script is kept; press “Take apart again” later.")
        return
    display, blocks, errs, _ = extract_blocks(res)
    good, note = RC.check(blocks, facts, root)
    done = await apply_blocks(pid, good)
    if errs:
        display += "\n\n⚠ Could not parse JSON: " + "; ".join(errs)
    await message(pid, "assistant", (display or "Done") + (f"\n\n⚠ {note}" if note else "") + (f"\n\nUpdated: {', '.join(done)}" if done else ""), {"boardChanged": "stack" in good} if done else None, run)
    await commit(pid, "Claude described the parts of the program")


async def build_program(run: Run, p: dict) -> dict:
    """The changed copy of the program (rev/change.py). -> its report; ClaudeError when it could not even start"""
    pid, root = p["id"], Path(p["workDir"])
    loop, h = asyncio.get_running_loop(), DT.Holder()
    run.subs.append(h)

    def say(text: str) -> None:
        asyncio.run_coroutine_threadsafe(activity(pid, run.kind, "info", text), loop)
    try:
        return await asyncio.to_thread(CH2.build, Path(RC.program(p)), root, say, lambda: run.stopped, lambda proc: setattr(h, "proc", proc))
    except CH2.ChangeError as e:
        raise ClaudeError("Stopped" if run.stopped else str(e))
    finally:
        if h in run.subs:
            run.subs.remove(h)


async def _work(run: Run, p: dict, fn, *a, **k):
    """A long piece of script work in a thread: its progress goes to the page, Stop ends it."""
    loop, h = asyncio.get_running_loop(), DT.Holder()
    run.subs.append(h)

    def say(text: str) -> None:
        asyncio.run_coroutine_threadsafe(activity(p["id"], run.kind, "info", text), loop)
    try:
        return await asyncio.to_thread(fn, *a, say=say, stop=lambda: run.stopped, hold=lambda proc: setattr(h, "proc", proc), **k)
    except (PO.PortError, RB.BuildError, CH2.ChangeError, OSError) as e:
        raise ClaudeError("Stopped" if run.stopped else str(e))
    finally:
        if h in run.subs:
            run.subs.remove(h)


async def port_run(run: Run, p: dict, lang: str, limit: int) -> None:
    """The program in another language (rev/port.py): everything is restored first, then Claude lays the ground, carries over one step after another and joins them.
    After every step the compiler has the last word. Whatever stops the work, the finished steps stay, and the next press goes on from there."""
    if not is_program(p):
        raise ClaudeError("Only a program that was taken apart can be carried over")
    if lang not in PO.LANGS:
        raise ClaudeError("Choose C++, Python or Rust")
    pid, root, title = p["id"], Path(p["workDir"]), PO.LANGS[lang]["title"]
    prog = RC.program(p)
    try:
        f = await asyncio.to_thread(PO.facts, root)
        a = await asyncio.to_thread(PO.analyze, root, f)
    except PO.PortError as e:
        raise ClaudeError(str(e))
    mine = next(x for x in a["langs"] if x["id"] == lang)
    if mine["verdict"] == "no":
        raise ClaudeError(f"{title}: {mine['why']}")
    old = await asyncio.to_thread(PO.load, root, lang)
    await message(pid, "user", f"{'Go on with the port' if old else 'Carry the program over'} to {title}" + (f" ({limit} steps now)" if limit else ""))
    if a["needs_full"]:  # the first analysis restores the most important functions only
        if not Path(prog).exists():
            raise ClaudeError(f"The program is not there any more: {prog}. Import it again from where it is now.")
        await activity(pid, run.kind, "info", "full reverse engineering: every function is restored now")
        f = await _work(run, p, RB.analyze, Path(prog), root, full=True)
        a = await asyncio.to_thread(PO.analyze, root, f)
    try:
        st = await asyncio.to_thread(PO.create, root, lang, f)
    except PO.PortError as e:
        raise ClaudeError(str(e))
    tools, dirs = PO.tools(lang), RC.dirs(p)

    async def claude(prompt: str, model: str, turns: int = 120) -> str:
        r = await run_claude(run, p, prompt, "change", model=model, session=False, tools=tools, add_dirs=dirs, max_turns=turns)
        return extract_blocks(r)[0] or "Done"

    async def right(tests: bool) -> dict:
        """The compiler says yes, after two repairs at most."""
        rep = await _work(run, p, PO.check, root, lang, tests=tests)
        for _ in range(2):
            if rep["ok"]:
                break
            await activity(pid, run.kind, "info", f"{len(rep['errors'])} error(s) — Claude repairs them")
            await claude(PO.fix_prompt(st, rep), SMART, 80)
            rep = await _work(run, p, PO.check, root, lang, tests=tests)
        return rep

    async def tell(text: str, rep: dict | None = None) -> None:
        await message(pid, "assistant", text + (f"\n\n{PO.report(rep, lang)}" if rep else ""), {"port": lang}, run)
        await publish({"type": "program", "pid": pid})
    if not st["planned"]:
        await activity(pid, run.kind, "info", f"the groundwork of the {title} program")
        said = await claude(PO.plan_prompt(p, f, st, a, header(p)), SMART)
        rep = await right(False)
        if not (PO.folder(root, lang) / "PORT.md").is_file():
            raise ClaudeError("Claude did not write the plan (PORT.md). Press “Go on” to try again.")
        st = PO.load(root, lang)
        st["planned"] = True
        PO.save(root, lang, st)
        await tell(said, rep)
        await commit(pid, f"Port to {title}: the groundwork")
    now = 0
    for k, s in enumerate(st["steps"]):
        if s["status"] == "done":
            continue
        if limit and now >= limit:
            break
        now += 1
        await activity(pid, run.kind, "info", f"step {k + 1} of {len(st['steps'])}: {s['name']}")
        said = await claude(PO.step_prompt(st, k), FAST)
        cov = await asyncio.to_thread(PO.coverage, root, lang)
        left = [i for i in s["ids"] if i in set(cov["missing"])]
        if left:  # once more for what was forgotten; what is missing after that is shown, not hidden
            said = await claude(PO.step_prompt(st, k, left), FAST)
        rep = await right(True)
        st = PO.load(root, lang)
        st["steps"][k]["status"] = "done" if rep["ok"] else "errors"
        PO.save(root, lang, st)
        await tell(f"Step {k + 1} of {len(st['steps'])}, {s['name']}: {said}", rep)
        await commit(pid, f"Port to {title}: step {k + 1} of {len(st['steps'])}" + ("" if rep["ok"] else " (has errors)"))
        if not rep["ok"]:
            raise ClaudeError(f"Step {k + 1} does not work yet: {rep['errors'][0][:300]}. The steps before it are saved. Press “Go on” to try this step again, or write in the chat what should be done.")
    open_ = sum(s["status"] != "done" for s in st["steps"])
    if open_:
        await tell(f"{len(st['steps']) - open_} of {len(st['steps'])} steps are done. Look at the result in port/{lang}/ and press “Go on” in the Code world when you want the rest.")
        return
    if not st["finished"]:
        await activity(pid, run.kind, "info", "joining the parts into one program")
        said = await claude(PO.finish_prompt(st, await asyncio.to_thread(PO.coverage, root, lang)), SMART)
        rep = await right(True)
        st = PO.load(root, lang)
        st["finished"] = rep["ok"]
        PO.save(root, lang, st)
        await tell(said, rep)
        await commit(pid, f"Port to {title}: " + ("one program" if rep["ok"] else "joined, has errors"))
        return
    await tell("Everything is carried over already. This is how the program stands:", await right(True))


async def after_change(run: Run, p: dict, request: str, button: bool = False) -> None:
    """After Claude worked on a compiled program (or the user pressed Build): the changed copy is built by Immersa itself, whatever Claude said about it. Errors go back to Claude, twice at most."""
    if not is_program(p):
        return
    pid, root = p["id"], Path(p["workDir"])
    st = await asyncio.to_thread(CH2.state, root)
    if not button and (not st["files"] or st["fresh"]):
        if st["fresh"] and st["last"].get("told") != st["last"]["print"]:  # Claude has built it himself: the user still gets the report of the check
            await _told(run, p, st["last"])
        return
    await message(pid, "user", "Build the changed program") if button else None
    rep = await build_program(run, p)
    for _ in range(2):
        if not rep["errors"] or run.stopped:
            break
        await activity(pid, run.kind, "info", f"the build found {len(rep['errors'])} error(s) — Claude repairs them")
        try:
            await run_claude(run, p, RC.fix_prompt(rep, header(p)), "change", model=SMART, session=False, max_turns=60)
        except ClaudeError as e:
            if run.stopped:
                raise
            await activity(pid, run.kind, "info", f"Claude could not repair it: {e}")
            break
        rep = await build_program(run, p)
    await _told(run, p, rep)
    await commit(pid, (f"Changed: {short(request)}" if request else "The changed program was built") + ("" if rep["ok"] else " (does not build yet)"))


async def _told(run: Run, p: dict, rep: dict) -> None:
    await message(p["id"], "assistant" if rep["ok"] else "system", CH2.report(rep) + ("\n\nTry it: Code → Start." if rep["ok"] else ""), {"program": True}, run)
    await asyncio.to_thread(CH2.told, Path(p["workDir"]), rep["print"])
    await publish({"type": "program", "pid": p["id"]})


@app.get("/program/{pid}")
async def program_state(pid: str):
    p = await project(pid)
    if not is_program(p):
        raise AppError(400, "This is not a compiled program")
    return await asyncio.to_thread(CH2.state, Path(p["workDir"]))


@app.get("/program/{pid}/port")
async def port_state(pid: str):
    """Can the program be carried over to C++, Python, Rust (no AI, nothing is started), and how far the begun ports are."""
    p = await project(pid)
    if not is_program(p):
        raise AppError(400, "This is not a compiled program")
    root = Path(p["workDir"])
    try:
        return {"analysis": await asyncio.to_thread(PO.analyze, root), "ports": await asyncio.to_thread(PO.view, root)}
    except PO.PortError as e:
        raise AppError(409, str(e))


@app.post("/program/{pid}/{action}")
async def program_action(pid: str, action: str, b: dict | None = None):
    p = await project(pid)
    if not is_program(p):
        raise AppError(400, "This is not a compiled program")
    root = Path(p["workDir"])
    if action not in ("start", "undo", "open", "port-start", "port-open"):
        raise AppError(404, "Unknown action")
    if action.startswith("port-"):
        lang = str((b or {}).get("lang") or "")
        try:
            d = PO.folder(root, lang)
            if not d.is_dir():
                raise PO.PortError("This port was not begun yet")
            return await asyncio.to_thread(PO.start, root, lang) if action == "port-start" else {"ok": await asyncio.to_thread(CH2.show, root, str(d))}
        except (PO.PortError, CH2.ChangeError) as e:
            raise AppError(409, str(e))
    if pid in running:
        raise AppError(409, "Claude is working on this project — wait or press Stop")
    try:
        if action == "start":
            return await asyncio.to_thread(CH2.start, root)
        if action == "open":
            return {"ok": await asyncio.to_thread(CH2.show, root)}
        if not await asyncio.to_thread(CH2.undo, root, str((b or {}).get("path") or "")):
            raise AppError(404, "There is no such changed file")
    except CH2.ChangeError as e:
        raise AppError(409, str(e))
    await commit(pid, f"Taken back: {(b or {}).get('path')}")
    await publish({"type": "program", "pid": pid})
    return await asyncio.to_thread(CH2.state, root)


@app.get("/re/tools")
async def re_tools():
    from .rev import tools as RT
    return await asyncio.to_thread(RT.status)


async def _pick(run: Run, p: dict, pl: dict, strong: bool, default_large: bool = False) -> tuple[str | None, str]:
    """Model for an approved plan. Quality first: anything big, risky or unclear goes to the strongest model."""
    if strong:
        level, why = "large", "you chose the strongest model"
    else:
        level, why = EC.plan_size(pl.get("plan") or "")
        if level == "unclear":
            try:
                r = Run(p["id"], "router", "Sizing the task")
                ans = await run_claude(r, p, EC.router_prompt(pl.get("request") or "", pl.get("plan") or ""), "none", model=LIGHT, session=False)
                level, why = EC.parse_level(ans) or ("large", "could not size it — playing safe")
            except ClaudeError:
                level, why = "large", "could not size it — playing safe"
        if default_large and level == "medium":
            level = "large"  # building a whole app from the architecture: keep the strongest model unless it is clearly small
    mdl = MD.strongest() if strong else SMART if level == "large" else FAST
    cheap = CHEAP_FIRST and level == "small" and bool(LIGHT) and LIGHT != FAST and not EC.BIG_WORDS.search(f"{pl.get('request') or ''} {pl.get('plan') or ''}")
    if cheap:  # IMMERSA_CHEAP_FIRST=1: a small, non-sensitive plan goes to the light model first (see run_plan: it escalates when that does not work)
        mdl = LIGHT
    await activity(p["id"], run.kind, "info", f"model: {MD.title(MD.pick(mdl) if not strong else mdl)}{' (tries first)' if cheap else ''} — {level} task ({why})")
    return (mdl or None), level


async def run_plan(run: Run, p: dict, prompt: str, edits, mdl: str | None, lvl: str, env: dict) -> str:
    """Runs an approved plan. If the light model was tried first and failed, the same task is run once more with the normal model."""
    try:
        return await run_claude(run, p, prompt, edits, model=mdl, level=lvl, env=env)
    except ClaudeError as e:
        if mdl and mdl == LIGHT and not run.stopped and not run.budget_hit:
            await activity(p["id"], run.kind, "info", f"the light model could not finish ({str(e)[:100]}) — running it again with {FAST}")
            return await run_claude(run, p, prompt, edits, model=FAST, level=lvl, env=env)
        raise


class RunIn(BaseModel):
    pid: str
    kind: str
    strong: bool = False  # approve: the user asked for the strongest model
    text: str | None = None
    cardId: str | None = None
    planId: str | None = None
    images: list[dict] | None = None
    lang: str | None = None  # port: cpp, python, rust
    limit: int | None = None  # port: how many steps now (0: all)
    ch: str = "arch"  # which chat typed it (chat kind): arch / devops / tests


TITLES = {"compiled": "Taking the program apart", "port": "Carrying the program over to another language", "rebuild": "Building the changed program", "chat": "Claude is planning", "approve": "Running the plan", "spec": "Writing the spec", "implement": "Preparing an implementation plan",
          "analyze": "Scanning the imported project", "analyze_ai": "Deep analysis of the imported project", "deploy": "Deploying containers", "docker": "Deploying containers", "local": "Starting the app on this PC",
          "cloud": "Choosing clouds", "oracle": "Deploying to your server", "test": "Testing the deployment", "tests": "Claude is writing tests", "moretests": "Claude is adding tests for the latest changes", "codetests": "Running the tests of the project", "codetests_write": "Claude is writing the tests of the project", "suite": "Running the saved tests", "fixtests": "Claude is fixing failed tests", "logic": "Mapping the code logic", "devops": "Pricing hosting"}


def deploy_block(p: dict, kind: str = "docker") -> str | None:
    """Почему DevOps пока недоступен (None — можно). Проект при этом не меняется, поэтому «только чтение» не мешает."""
    m = p.get("meta") or {}
    if not p["board"]["cards"]:
        return "Create an architecture first — describe your idea to Claude"
    if not p.get("codeFiles"):
        return "No code in the project yet — use “Write the code” in the Code world first"
    if kind == "cloud":
        if not ((m.get("deploy") or {}).get("docker") or {}).get("ok"):
            return "Deploy to Docker first"
    return None


class DevIn(BaseModel):
    target: str = "local"
    args: list[str] = []


@app.post("/devops/{pid}/run")
async def devops_run(pid: str, b: DevIn):
    """Команда vrsb-devops от Claude. Только операции из devtool.op, только с этим проектом."""
    if b.target not in ("local", "oracle"):
        raise AppError(400, "target: local or oracle")
    p = await project(pid)
    r = running.get(pid)
    if r and r.stopped:
        return {"code": 2, "text": "stopped by the user"}
    job = "oracle" if b.target == "oracle" else "docker"
    READ_ONLY = {"info", "ps", "logs", "http", "test", "config", "check", "volumes"}
    if r and not r.server_ok and b.target == "oracle" and (b.args[:1] or [""])[0] not in READ_ONLY:
        return {"code": 3, "text": "Not allowed in this task: the user did not ask to deploy. Change only the code — "
                                   "the user ships it with the Deploy button in DevOps."}
    h = DT.Holder()
    if r:
        r.subs.append(h)
    loop = asyncio.get_running_loop()
    last = [0.0]

    def on_line(line: str) -> None:
        if time.time() - last[0] > 0.8:
            last[0] = time.time()
            asyncio.run_coroutine_threadsafe(activity(pid, job, "info", line[:200]), loop)
    await activity(pid, job, "tool", "vrsb-devops " + " ".join(b.args)[:200])
    try:
        code, text = await DT.op(p, b.target, b.args, h, on_line)
    except (O.OracleError, RuntimeError, OSError) as e:
        code, text = 2, f"{e.__class__.__name__}: {e}"
    finally:
        if r and h in r.subs:
            r.subs.remove(h)
    await activity(pid, job, "info" if code == 0 else "error", (text.splitlines() or [""])[0][:200])
    if code == 0 and b.target == "oracle" and (b.args[:1] or [""])[0] == "up":
        try:  # shipped from the chat: DevOps must show it is deployed (fresh release snapshot → “Nothing changed since the last release”)
            p = await project(pid)
            w = DT.target_of(p, "oracle").w
            DT.save_target(w, "oracle", release=await asyncio.to_thread(R.manifest, p, w, True), deployedAt=int(time.time() * 1000))
            dep = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {})
            await set_deploy(pid, "oracle", {**dep, "ok": True, "running": True, "by": "chat"})
            await message(pid, "system", "Deployed from the chat — DevOps is up to date")
        except Exception as e:  # noqa: BLE001
            await activity(pid, job, "info", f"could not refresh DevOps: {str(e)[:150]}")
    return {"code": code, "text": text[-15000:]}


@app.get("/servers")
async def servers():
    lst = await call("projects", "GET", "/projects")
    return await DT.servers(lst.get("projects", lst) if isinstance(lst, dict) else lst)


@app.get("/server/status")
async def oracle_status():
    return await asyncio.to_thread(O.public_status)


@app.post("/oracle/{pid}/down")
async def oracle_down(pid: str):
    if pid in running:
        raise AppError(409, "Claude is working — press Stop first")
    try:
        msg = await O.take_down(pid)
    except O.OracleError as e:
        raise AppError(400, str(e))
    try:
        p = await project(pid)
        od = ((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}
        await set_deploy(pid, "oracle", {**od, "running": False})
    except ServiceError:
        pass
    await activity(pid, "oracle", "info", "" + msg)
    return {"ok": True, "message": msg}


@app.get("/deploy/{pid}/status")
async def hosting_status(pid: str):
    """Жива ли публичная ссылка (после перезагрузки ПК её нет — нужно «Поднять» ещё раз)."""
    p = await project(pid)
    w = Path(p["workDir"]) / ".immersa_cache" / "deploy"
    up = None  # real container state, not the saved one (the PC may have restarted)
    if (w / "docker-compose.yml").exists() and H.docker_exe() and await H.docker_ready():
        code, out = await H.sh(None, H.compose_args(w, pid, "ps", "-q"), w, timeout=30)
        up = code == 0 and bool(out.strip())
    return {"tunnel": bool(await asyncio.to_thread(H.tunnel_pid, w)), "running": up}


@app.post("/deploy/{pid}/down")
async def hosting_down(pid: str):
    if pid in running:
        raise AppError(409, "Claude is working — press Stop first")
    msg = await H.down(Path(p["workDir"]) / ".immersa_cache" / "deploy", pid) if (p := await project(pid)) else ""
    try:
        await set_deploy(pid, "cloud", {"urls": [], "mode": "off"})
        p = await project(pid)
        dk = ((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}
        if dk:
            await set_deploy(pid, "docker", {**dk, "running": False})
    except ServiceError:
        pass
    await activity(pid, "docker", "info", "hosting stopped: " + msg)
    return {"ok": True, "message": msg}


class VolIn(BaseModel):
    target: str = "local"
    project: str = ""
    name: str = ""


@app.get("/deploy/{pid}/volumes")
async def volumes_list(pid: str, target: str = "local"):
    """Data volumes on this PC or the server: owner, size, who uses them, and old data that may belong to this project."""
    p = await project(pid)
    if target == "oracle" and not O.state().get("ip"):
        return {"target": target, "ok": False, "error": "No server is selected", "name": H.project_name(pid), "volumes": [], "found": []}
    if target != "oracle" and not (H.docker_exe() and await H.docker_ready()):
        return {"target": target, "ok": False, "error": "Docker Desktop is not running on this PC", "name": H.project_name(pid), "volumes": [], "found": []}
    return await V.listing(p, "oracle" if target == "oracle" else "local", await _rows())


@app.post("/deploy/{pid}/volumes/adopt")
async def volumes_adopt(pid: str, b: VolIn):
    """"Use this data": the project continues with the old compose name, so its database and files are the old ones. Nothing is copied or deleted."""
    if pid in running:
        raise AppError(409, "Claude is working — press Stop first")
    p = await project(pid)
    prev = H.project_name(pid)
    if b.project in V.owned_names([r for r in await _rows() if r["id"] != pid]):
        raise AppError(409, "This data belongs to another project of yours — one project must not use another one's database")
    try:
        await V.adopt(p, b.project)
    except ValueError as e:
        raise AppError(400, str(e))
    msg = await V.stop_name(p, "oracle" if b.target == "oracle" else "local", prev) if prev != b.project else ""
    if b.target == "oracle":
        msg = (await V.reconcile(p) + " " + msg).strip()
    await activity(pid, "oracle" if b.target == "oracle" else "docker", "info", f"data volumes: the project now uses {b.project}. {msg}")
    return {"ok": True, "name": b.project, "message": "Done. Press Deploy to start the app on the old data. " + msg}


@app.post("/deploy/{pid}/volumes/dismiss")
async def volumes_dismiss(pid: str, b: VolIn):
    p = await project(pid)
    if not V.SAFE.match(b.project or ""):
        raise AppError(400, "bad name")
    await V.dismiss(p, b.project)
    return {"ok": True}


@app.post("/deploy/{pid}/volumes/delete")
async def volumes_delete(pid: str, b: VolIn):
    """Delete ONE volume that no container uses. A volume in use is refused by Docker itself."""
    p = await project(pid)
    why = await V.remove(p, "oracle" if b.target == "oracle" else "local", b.name)
    if why:
        raise AppError(409, why)
    await activity(pid, "oracle" if b.target == "oracle" else "docker", "info", f"data volume {b.name} deleted")
    return {"ok": True}


class CleanIn(BaseModel):
    target: str
    mode: str  # free | delete


@app.get("/catalog")
async def catalog():
    return CAT.public()


class SweepIn(BaseModel):
    target: str = "local"


@app.post("/deploy/{pid}/sweep")
async def deploy_sweep(pid: str, b: SweepIn):
    """"Clean test data" button: delete the rows the saved tests left behind (their own unique markers) from the Postgres of this PC / the server."""
    if b.target not in ("local", "oracle"):
        raise AppError(400, "target: local or oracle")
    p = await project(pid)
    try:
        code, text = await DT.op(p, b.target, ["sweep"])
    except O.OracleError as e:
        raise AppError(409, str(e))
    except OSError as e:
        raise AppError(500, f"Could not run the cleanup: {e}")
    await activity(pid, "docker" if b.target == "local" else "oracle", "info", "test data: " + text.splitlines()[0][:200])
    return {"ok": code == 0, "message": text[:500]}


@app.post("/deploy/{pid}/cleanup")
async def deploy_cleanup(pid: str, b: CleanIn):
    """Free up space ("free": containers + images, data kept) or delete the deployment ("delete": data too).
    Project files and .immersa_cache are never touched."""
    if b.target not in ("local", "oracle") or b.mode not in ("free", "delete"):
        raise AppError(400, "Unknown target or mode")
    if pid in running:
        raise AppError(409, "Claude is working — press Stop first")
    p = await project(pid)
    try:
        if b.target == "local":
            msg = await H.cleanup(Path(p["workDir"]) / ".immersa_cache" / "deploy", pid, b.mode)
        else:
            msg = await O.cleanup(pid, b.mode)
    except O.OracleError as e:
        raise AppError(400, str(e))
    d = (p.get("meta") or {}).get("deploy") or {}
    if b.target == "local":
        await set_deploy(pid, "docker", {**(d.get("docker") or {}), "running": False, **({"url": "", "publicUrl": ""} if b.mode == "delete" else {})})
        await set_deploy(pid, "cloud", {"urls": [], "mode": "off"})
    else:
        od = d.get("oracle") or {}
        await set_deploy(pid, "oracle", {**od, "running": False, **({"url": "", "deleted": True} if b.mode == "delete" else {})})
    await activity(pid, b.target if b.target == "oracle" else "docker", "info", msg)
    return {"ok": True, "message": msg}


class PruneIn(BaseModel):
    target: str


@app.post("/servers/prune")
async def servers_prune(b: PruneIn):
    """Server-wide cleanup of unused images, stopped containers and build cache. Running apps keep working."""
    try:
        if b.target == "oracle":
            return {"ok": True, "message": await O.prune_all()}
        exe = H.docker_exe()
        if not exe or not await H.docker_ready():
            return {"ok": True, "message": "Docker isn't running — nothing to free"}
        out = ""
        for args in ([exe, "container", "prune", "-f"], [exe, "image", "prune", "-af"], [exe, "builder", "prune", "-af"]):
            _, o = await H.sh(None, args, Path.home(), timeout=600)
            out += "\n" + o
        return {"ok": True, "message": "freed " + H._reclaimed(out)}
    except O.OracleError as e:
        raise AppError(400, str(e))


@app.get("/models")
async def models_get():
    return await models_view()


async def models_view() -> dict:
    """The list plus which models the installed Claude Code is too old for."""
    ver = await asyncio.to_thread(lambda: RN.claude_version(RN.claude_exe(RN.CLAUDE_CMD)))
    v = MD.view()
    num = lambda s: tuple(int(x) for x in s.split("."))
    return {**v, "claude": ver, "models": [{**m, "old": bool(ver and m["needs"] and num(ver) < num(m["needs"]))} for m in v["models"]]}


@app.put("/models")
async def models_put(b: dict):
    try:
        MD.save(b)
    except ValueError as e:
        raise AppError(400, str(e))
    await publish({"type": "models"})
    return await models_view()


@app.get("/deploy/tools")
async def deploy_tools(force: bool = False):
    return {"tools": await D.tools_status(force)}


@app.post("/deploy/tools/{key}/{action}")
async def deploy_tool_action(key: str, action: str):
    if key not in D.TOOLS or action not in ("login", "install"):
        raise AppError(400, "Unknown action")
    try:
        (D.open_login if action == "login" else D.open_install)(key)
    except RuntimeError as e:
        raise AppError(400, str(e))
    return {"ok": True}


@app.post("/runs")
async def start_run(b: RunIn):
    if b.kind not in TITLES:
        raise AppError(400, "Unknown task type")
    if b.pid in running:
        raise AppError(409, "Claude is already working on this project — wait or press Stop")
    p = await project(b.pid)
    if p.get("missing"):
        raise AppError(409, f"Project folder not found: {p['workDir']}. If you moved it, choose the new location in ⚙ on the PC.")
    if b.kind == "chat" and not (b.text or "").strip() and not b.images:
        raise AppError(400, "Empty message")
    if b.kind == "cloud":  # old multi-cloud flow used unverified providers — only your own server is launchable
        b.kind = "oracle"
    if b.kind in ("docker", "deploy", "cloud", "oracle", "local"):
        reason = deploy_block(p, b.kind)
        if reason:
            raise AppError(400, reason)
    if b.kind in ("spec", "logic", "devops") and not p["board"]["cards"]:
        raise AppError(400, "No architecture yet — describe your idea first")
    if b.kind == "approve":
        pl = (p.get("meta") or {}).get("plan")
        if not pl or pl.get("id") != b.planId:
            raise AppError(409, "This plan was already run or cancelled")
    title = TITLES[b.kind]
    pk = ((p.get("meta") or {}).get("plan") or {}).get("kind")
    if b.kind == "approve" and pk in ("implement", "cloud"):
        title = "Writing code" if pk == "implement" else "Deploying to the cloud"
    run = Run(b.pid, b.kind, title)
    run.ch = b.ch if b.kind == "chat" and b.ch in ("devops", "tests") else ""
    running[b.pid] = run
    t = asyncio.create_task(execute(run, b))
    run.task = t
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"ok": True, "busy": run.info()}


@app.post("/plans/{pid}/reject")
async def reject(pid: str):
    p = await project(pid)
    if (p.get("meta") or {}).get("plan"):
        await set_meta(pid, "plan", None)
        await message(pid, "system", "Plan cancelled")
    return {"ok": True}


@app.post("/prompt/{pid}")
async def make_prompt(pid: str):
    p = await project(pid)
    if not p["board"]["cards"]:
        raise AppError(400, "No architecture yet — describe your idea first")
    text = build_prompt(p)
    await set_meta(pid, "prompt", {"text": text, "ts": int(time.time() * 1000)})
    path = None
    if Path(p["workDir"]).exists():  # .immersa_cache пишется и для проектов «только чтение» — код не трогаем
        d = Path(p["workDir"]) / ".immersa_cache"
        d.mkdir(parents=True, exist_ok=True)
        (d / "BUILD_PROMPT.md").write_text(text, encoding="utf-8")
        path = str(d / "BUILD_PROMPT.md")
    await publish({"type": "project", "pid": pid, "updatedAt": int(time.time() * 1000)})
    return {"text": text, "path": path, "chars": len(text)}


@app.get("/runs")
async def list_runs():
    return {pid: r.info() for pid, r in running.items()}


@app.post("/runs/{pid}/stop")
async def stop(pid: str):
    r = running.get(pid)
    if not r:
        await set_busy(pid, None)  # подчистить «зависший» индикатор занятости
        return {"ok": True, "was": None}
    r.stopped = True
    for h in list(r.subs):  # команды vrsb-devops (сборка, ssh)
        if getattr(h, "proc", None):
            await asyncio.to_thread(kill_tree, h.proc)
    if r.proc:
        await asyncio.to_thread(kill_tree, r.proc)
    elif r.task and not r.task.done():
        r.task.cancel()  # ждём вход/установку CLI — процесса нет, отменяем саму задачу
    await activity(pid, r.kind, "error", "stopped by the user")
    return {"ok": True, "was": r.kind}


# ---------------- Servers: add → check → set up → ready ----------------
class HostIn(BaseModel):
    name: str = ""
    host: str
    port: int = 22
    user: str = "root"
    keyPath: str = ""


class HostCheckIn(BaseModel):
    password: str = ""


def _sv(fn):
    async def inner(*a, **k):
        try:
            r = fn(*a, **k)
            return await r if asyncio.iscoroutine(r) else r
        except SV.ServerError as e:
            raise AppError(400, str(e))
    return inner


@app.get("/hosts")
async def hosts_list():
    return {"hosts": SV.listing()}


@app.post("/hosts")
async def hosts_add(b: HostIn):
    return await _sv(SV.add)(b.name, b.host, b.port, b.user, b.keyPath)


@app.post("/hosts/{sid}/trust")
async def hosts_trust(sid: str):
    return await _sv(SV.trust)(sid)


@app.post("/hosts/{sid}/check")
async def hosts_check(sid: str, b: HostCheckIn):
    return await _sv(SV.check)(sid, b.password)


@app.post("/hosts/{sid}/setup")
async def hosts_setup(sid: str):
    return await _sv(SV.start_setup)(sid)


@app.post("/hosts/{sid}/harden")
async def hosts_harden(sid: str):
    return await _sv(SV.harden)(sid)


@app.post("/hosts/{sid}/activate")
async def hosts_activate(sid: str):
    return await _sv(SV.activate)(sid)


@app.delete("/hosts/{sid}")
async def hosts_remove(sid: str):
    await _sv(SV.remove)(sid)
    return {"ok": True}


# ---------------- backups and release settings (selected server) ----------------
class DeploySettingsIn(BaseModel):
    backupBeforeDeploy: bool | None = None
    alerts: bool | None = None


def _need_server() -> None:
    st = O.state()
    if not st.get("ip") or not st.get("hostId"):
        raise AppError(400, "No server is selected. Set one up in DevOps first.")


@app.get("/deploy/{pid}/settings")
async def deploy_settings(pid: str):
    p = await project(pid)
    d = DT.load(DT.target_of(p, "oracle").w)
    return {"backupBeforeDeploy": bool(d.get("backupBeforeDeploy", True)), "alerts": bool(d.get("alerts", True))}


@app.post("/deploy/{pid}/settings")
async def deploy_settings_set(pid: str, b: DeploySettingsIn):
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    w.mkdir(parents=True, exist_ok=True)
    kv = {k: v for k, v in (("backupBeforeDeploy", b.backupBeforeDeploy), ("alerts", b.alerts)) if v is not None}
    d = DT.save(w, **kv)
    return {"backupBeforeDeploy": bool(d.get("backupBeforeDeploy", True)), "alerts": bool(d.get("alerts", True))}


class TestSettingsIn(BaseModel):
    preDeploy: bool | None = None
    local: dict | None = None
    public: dict | None = None


class IgnoreIn(BaseModel):
    names: list[str]
    on: bool = True


@app.post("/deploy/{pid}/tests-ignore")
async def tests_ignore(pid: str, b: IgnoreIn):
    p = await project(pid)
    w = DT.target_of(p, "local").w
    w.mkdir(parents=True, exist_ok=True)
    cur = DT.set_ignored(w, b.names, b.on)
    await set_deploy(pid, "ignored", cur)
    # the last results are re-marked so the pre-deploy card and the table update at once
    d = ((p.get("meta") or {}).get("deploy") or {})
    runs = dict(d.get("suiteRuns") or {})
    if runs.get("local"):
        loc = dict(runs["local"])
        rows = [{**r, "ignored": (r.get("tname") or r["name"]) in cur and not r.get("ok") and not r.get("skipped")} for r in loc.get("rows") or []]
        ran = [r for r in rows if not r.get("skipped") and not r.get("na")]
        loc.update(rows=rows, ok=all(r["ok"] or r.get("ignored") for r in ran))
        runs["local"] = loc
        await set_deploy(pid, "suiteRuns", runs)
        pre = dict(d.get("preDeploy") or {})
        if pre:
            bad = [r for r in rows if not r.get("ok") and not r.get("ignored") and not r.get("skipped")]
            pre.update(ok=not bad, failed=[r.get("tname") or r["name"] for r in bad][:40], ignored=sum(1 for r in ran if r.get("ignored")),
                       passed=sum(1 for r in ran if r["ok"] or r.get("ignored")))
            await set_deploy(pid, "preDeploy", pre)
    return {"ignored": cur}


@app.get("/deploy/{pid}/test-settings")
async def test_settings_get(pid: str):
    p = await project(pid)
    return DT.test_settings(DT.target_of(p, "oracle").w)


@app.post("/deploy/{pid}/test-settings")
async def test_settings_set(pid: str, b: TestSettingsIn):
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    w.mkdir(parents=True, exist_ok=True)
    cur = DT.test_settings(w)
    if b.preDeploy is not None:
        cur["preDeploy"] = b.preDeploy
    for m in ("local", "public"):
        for k, v in (getattr(b, m) or {}).items():
            if k in ("mutate", "cleanup"):
                cur[m][k] = bool(v)
    DT.save(w, testSettings=cur)
    return cur


@app.post("/deploy/{pid}/backup")
async def deploy_backup(pid: str):
    _need_server()
    if pid in running:
        raise AppError(409, "A deploy is running — wait until it finishes")
    ok, msg = await R.backup(pid, "manual")
    if not ok:
        raise AppError(400, msg)
    await activity(pid, "oracle", "info", msg)
    return {"ok": True, "message": msg}


@app.get("/deploy/{pid}/backups")
async def deploy_backups(pid: str):
    _need_server()
    return {"backups": await R.backups(pid), "where": f"{O.home()}/backups/{pid} on the server"}


# ---------------- control of ONE app on the server: status, start / stop / restart (whole app or one service) ----------------
class AppActIn(BaseModel):
    service: str = ""


@app.put("/deploy/{pid}/frontend")
async def frontend_set(pid: str, b: FrontendIn):
    """Where the frontend lives if it is not on the server. Set by the user, so it beats whatever old deploy notes mention; empty = no separate frontend."""
    u = b.url.strip()
    if u and not re.match(r"^https?://[^\s/]+\.[^\s/]+", u):
        raise AppError(400, "Enter the full address, e.g. https://my-site.pages.dev")
    p = await project(pid)
    d = dict((p.get("meta") or {}).get("deploy") or {})
    d["frontend"] = {"url": u.rstrip("/"), "manual": True}
    await set_meta(pid, "deploy", d)
    return {"ok": True}


@app.get("/deploy/{pid}/app")
async def app_state(pid: str):
    _need_server()
    code, out = await O.ssh(None, O.compose_cmd(pid, O.app_port(pid), "ps", "-a", "--format", "json") + " 2>/dev/null", timeout=60)
    rows = DT.parse_json_lines(out) if code == 0 else []
    try:  # self-heal: the saved address must match the current domain (it could have been switched before this fix)
        if O.state().get("ip"):
            await sync_url(pid, "https://" + O.site_host(pid))
    except Exception:  # noqa: BLE001
        pass
    return {"services": [{"service": r.get("Service") or r.get("Name"), "state": (r.get("State") or "").lower(),
                          "health": (r.get("Health") or "").lower(), "status": r.get("Status") or "", "image": r.get("Image") or ""}
                         for r in rows]}


@app.post("/deploy/{pid}/app/{action}")
async def app_action(pid: str, action: str, b: AppActIn):
    if action not in ("start", "stop", "restart"):
        raise AppError(400, "Unknown action")
    _need_server()
    if pid in running:
        raise AppError(409, "A deploy is running — wait until it finishes or press Stop")
    if b.service and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", b.service):
        raise AppError(400, "Bad service name")
    args = [action] + ([shlex.quote(b.service)] if b.service else [])
    code, out = await O.ssh(None, O.compose_cmd(pid, O.app_port(pid), *args) + " 2>&1", timeout=300)
    if code != 0:
        raise AppError(400, (out or "failed")[-300:])
    what = b.service or "the app"
    if not b.service:
        try:
            p = await project(pid)
            od = ((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}
            if od:
                await set_deploy(pid, "oracle", {**od, "running": action != "stop"})
        except ServiceError:
            pass
    msg = {"start": "started", "stop": "stopped", "restart": "restarted"}[action] + f": {what}"
    await activity(pid, "oracle", "info", msg)
    return {"ok": True, "message": msg}


STATS_SH = r"""
echo "up=$(cut -d' ' -f1 /proc/uptime)"
echo "load=$(cut -d' ' -f1-3 /proc/loadavg)"
echo "cpus=$(nproc)"
echo "cpu=$(top -bn2 -d 0.6 2>/dev/null | awk '/^%Cpu/{l=$0} END{print l}')"
free -b | awk '/^Mem:/{print "mem="$2" "$3" "$7} /^Swap:/{print "swap="$2" "$3}'
df -B1 / | awk 'NR==2{print "disk="$2" "$3}'
sudo docker system df --format 'dfs={{.Type}}|{{.Size}}|{{.Reclaimable}}' 2>/dev/null
sudo docker stats --no-stream --format 'ct={{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}|{{.NetIO}}' 2>/dev/null
"""


def _num(x: str) -> float:
    try:
        return float(x)
    except ValueError:
        return 0.0


@app.get("/server/stats")
async def server_stats():
    """Live numbers of the selected server: CPU, memory, disk, load, Docker disk use and every container's usage."""
    _need_server()
    return await read_stats()


async def read_stats() -> dict:
    code, out = await O.ssh(None, STATS_SH, timeout=45)
    if code != 0 and not out.strip():
        raise AppError(502, "Could not read the server — is it online?")
    r: dict = {"containers": [], "docker": []}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        v = v.strip()
        if k == "up":
            r["uptime"] = int(_num(v))
        elif k == "load":
            r["load"] = [_num(x) for x in v.split()[:3]]
        elif k == "cpus":
            r["cpus"] = int(_num(v))
        elif k == "cpu":
            m = re.search(r"([\d.,]+)\s*id", v)
            r["cpuPct"] = round(max(0.0, 100 - _num(m.group(1).replace(",", "."))), 1) if m else None
        elif k in ("mem", "swap", "disk"):
            n = [_num(x) for x in v.split()]
            if k == "mem" and len(n) >= 3:
                r["mem"] = {"total": n[0], "used": n[1], "avail": n[2]}
            elif k == "swap" and len(n) >= 2:
                r["swap"] = {"total": n[0], "used": n[1]}
            elif k == "disk" and len(n) >= 2:
                r["disk"] = {"total": n[0], "used": n[1]}
        elif k == "dfs":
            a = v.split("|")
            if len(a) >= 3:
                r["docker"].append({"type": a[0], "size": a[1], "reclaimable": a[2]})
        elif k == "ct":
            a = v.split("|")
            if len(a) >= 5:
                r["containers"].append({"name": a[0], "cpu": a[1], "mem": a[2], "memPct": a[3], "net": a[4]})
    return r


class ProbeIn(BaseModel):
    method: str = "GET"
    path: str = "/"
    body: str | None = None
    headers: dict | None = None


_verifying: set[str] = set()
_verify_ts: dict[str, float] = {}


async def _ai_verify(pid: str, p: dict, w: Path, cards: list[dict], sig: str) -> None:
    """Claude reads the project's code (read-only) and says which planned cards are really implemented; the answer is saved and used by the map."""
    _verifying.add(pid)
    _verify_ts[pid] = time.time()
    try:
        txt = await ask_readonly(AR.ai_prompt(cards), p["workDir"], model=LIGHT, timeout=420)
        res = AR.parse_ai(txt, {c["id"] for c in cards})
        old = (DT.load(w).get("ai_verify") or {}).get("cards") or {}
        DT.save(w, ai_verify={"sig": sig, "ts": int(time.time()), "cards": {**old, **res}})
        if res:
            await _report_done(pid, await project(pid), w)
        else:
            await activity(pid, "oracle", "info", "code check: no usable answer")
    except Exception as e:  # noqa: BLE001 — a failed check only means the tiles stay as they are
        await activity(pid, "oracle", "info", f"code check skipped: {str(e)[:160]}")
    finally:
        _verifying.discard(pid)
        await publish({"type": "projects"})


def _want_verify(pid: str, st: dict, w: Path, force: bool = False) -> list[dict]:
    """Planned in-app cards that still have no trace by keywords and were not judged for this version of the code."""
    if pid in _verifying or not st["nodes"]:
        return []
    ids = set(st["scan"].get("free") or [])
    if not ids:
        return []
    ai = DT.load(w).get("ai_verify") or {}
    if not force and (ai.get("sig") == st["scan"].get("sig") or time.time() - _verify_ts.get(pid, 0) < 600):
        return []
    return [c for c in st["notDeployed"] if c["id"] in ids]


async def _report_done(pid: str, p: dict, w: Path) -> None:
    """After a release: which planned cards now have a trace in the running app. They leave the “planned” list; say so once."""
    cards = (p.get("board") or {}).get("cards") or []
    st = AR.static(p, w)
    done = {m["id"]: m for n in st["nodes"] for m in n.get("modules") or []}
    seen = set(DT.load(w).get("verified") or [])
    new = [m for i, m in done.items() if i not in seen]
    if new:
        await message(pid, "assistant", "✓ No longer “planned” — already in the code of the app: " + ", ".join(m["name"] for m in new[:8]) + ".", {})
    if set(done) != seen:
        DT.save(w, verified=sorted(done))
    left = [c["name"] for c in st["notDeployed"] if c["id"] in {x["id"] for x in cards}]
    if left and st["nodes"]:
        await activity(pid, "oracle", "info", "still planned (nothing in the code yet): " + ", ".join(left[:6]))


@app.get("/deploy/{pid}/arch")
async def deploy_arch(pid: str, live: int = 0):
    """Containers of this app matched with the architecture cards. live=1 also reads state and usage from the server."""
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    a = AR.static(p, w)
    # the AI check of "planned" tiles runs only when the user presses “Check code” (it costs tokens); the keyword scan above is free
    a["verifying"] = pid in _verifying
    a["url"] = AR.public_url(pid) if O.state().get("ip") else ""
    if live and a["nodes"]:
        _need_server()
        st = await AR.live(pid)
        for n in a["nodes"]:
            n["live"] = st.get(n["id"]) or {"state": "missing"}
    return a


@app.post("/deploy/{pid}/arch/verify")
async def deploy_arch_verify(pid: str):
    """“Check the code”: Claude reads the project and judges every planned card again, whatever happened before."""
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    st = AR.static(p, w)
    if pid in _verifying:
        return {"started": False, "verifying": True}
    want = _want_verify(pid, st, w, force=True) or [c for c in st["notDeployed"] if c.get("category") in AR.INPROC]
    if not want:
        left = [c["name"] for c in st["notDeployed"]]
        return {"started": False, "verifying": False,
                "note": ("Nothing planned." if not left else f"{len(left)} item(s) are still planned, but they are not code the check can look for (hosting, external services, things outside the app): " + ", ".join(left[:5]) + ".")}
    cards = [c for c in (p.get("board") or {}).get("cards") or [] if c["id"] in {x["id"] for x in want}]
    asyncio.create_task(_ai_verify(pid, p, w, cards, st["scan"].get("sig", "")))
    _verifying.add(pid)
    return {"started": True, "verifying": True}


@app.post("/deploy/{pid}/arch/sync")
async def deploy_arch_sync(pid: str):
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    nb, added = await AR.sync_cards(pid, p, w)
    if added:
        await message(pid, "assistant", "Architecture updated from the containers: " + ", ".join(added[:8]) + ".", {"boardChanged": True})
    return {"added": added}


@app.post("/deploy/{pid}/probe")
async def deploy_probe(pid: str, b: ProbeIn):
    m = b.method.upper()
    if m not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        raise AppError(400, "Unknown method")
    _need_server()
    return await AR.probe(pid, m, b.path.strip()[:500] or "/", (b.body or "")[:20000] or None, b.headers)


# ---------- secrets (API keys): only on this PC, never in git or in the chat ----------
DEPLOY_ASK = re.compile(r"депло|задепл|запуш|пушни|выкат|залей на|залить на|на сервер|на прод|опубликуй|опублікуй|релизни|выпусти релиз|розгорн|"
                        r"\bdeploy|\bredeploy|push (it|to|the changes)|git push|\bship it|to the server|to prod", re.I)


def wants_server(text: str) -> bool:
    """Did the user ask, in his own words, to deploy / push / change the server?"""
    return bool(DEPLOY_ASK.search(text or ""))


def _chat_env(p: dict) -> dict:
    """Chat tasks get the server tool (immersa-devops) ONLY when the user asked to deploy (p["_server"])."""
    env: dict = {}
    if p.get("_server") is False:
        return env
    if (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}).get("ok"):
        env.update(DT.tool_env(p["id"], "oracle"))
    elif (p.get("meta") or {}).get("deploy", {}).get("docker", {}).get("ok"):
        env.update(DT.tool_env(p["id"], "local"))  # only this PC: Claude can still look into / run commands in the local containers
    return env


# ---------------- server optimization (shared Postgres / Redis) ----------------
OPT_JOBS: dict[str, dict] = {}


class OptIn(BaseModel):
    variants: list[str]
    projects: dict[str, list[str]] = {}  # pid → variants the user allows Claude to apply to this app


async def _all_projects() -> list[dict]:
    lst = await call("projects", "GET", "/projects")
    rows = lst.get("projects", lst) if isinstance(lst, dict) else lst
    out = await asyncio.gather(*(project(r["id"]) for r in rows), return_exceptions=True)
    return [p for p in out if isinstance(p, dict)]


@app.get("/optimize/{sid}/scan")
async def optimize_scan(sid: str):
    try:
        s = SV.get(sid)
        if s.get("status") != "ready":
            raise AppError(409, "The server is not Ready yet (Servers → Check → Set up)")
        return await OP.scan(s, await _all_projects())
    except (SV.ServerError, OP.OptError) as e:
        raise AppError(400, str(e))


@app.get("/optimize/{sid}/job")
async def optimize_job(sid: str):
    return OPT_JOBS.get(sid) or {"status": "none", "steps": []}


@app.post("/optimize/{sid}/apply")
async def optimize_apply(sid: str, b: OptIn):
    j = OPT_JOBS.get(sid)
    if j and j.get("status") == "running":
        raise AppError(409, "Optimization is already running on this server")
    try:
        s = SV.get(sid)
    except SV.ServerError as e:
        raise AppError(400, str(e))
    if s.get("status") != "ready":
        raise AppError(409, "The server is not Ready")
    if O.state().get("hostId") != sid:
        raise AppError(409, "Make this server the active one first (it is the target of Deploy), then start again")
    vs = [v for v in b.variants if v in ("postgres", "redis", "cleanup")]
    if not vs:
        raise AppError(400, "Nothing selected")
    OPT_JOBS[sid] = {"status": "running", "steps": [], "startedAt": int(time.time() * 1000), "stop": False}
    t = asyncio.create_task(_opt_job(sid, vs, {k: [v for v in x if v in ("postgres", "redis")] for k, x in b.projects.items()}))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"ok": True}


@app.post("/optimize/{sid}/stop")
async def optimize_stop(sid: str):
    j = OPT_JOBS.get(sid)
    if j and j.get("status") == "running":
        j["stop"] = True
        for pid in j.get("pids", []):
            r = running.get(pid)
            if r:
                r.stopped = True
                kill_tree(r.proc) if r.proc else None
    return {"ok": True}


async def _opt_job(sid: str, vs: list[str], allow: dict[str, list[str]]) -> None:
    job = OPT_JOBS[sid]
    steps = job["steps"]

    def step(id_: str, title: str, state: str = "wait", detail: str = "") -> dict:
        x = next((q for q in steps if q["id"] == id_), None)
        if not x:
            x = {"id": id_, "title": title}
            steps.append(x)
        x.update(title=title, state=state, detail=detail[-600:])
        return x

    def stopped() -> bool:
        return bool(job.get("stop"))
    try:
        s = SV.get(sid)
        projects = await _all_projects()
        by = {p["id"]: p for p in projects}
        todo = [(pid, [v for v in x if v in vs]) for pid, x in allow.items() if pid in by and any(v in vs for v in x)]
        job["pids"] = [pid for pid, _ in todo]
        step("scan", "Reading the server", "run")
        an = await OP.scan(s, projects)
        step("scan", "Reading the server", "ok", f"{len(an['apps'])} apps, memory {an['totals']['memUsed']} of {an['totals']['memTotal']} MB")
        for v in ("postgres", "redis"):
            if v in vs:
                title = "Starting the shared PostgreSQL" if v == "postgres" else "Starting the shared Redis"
                step("infra-" + v, title, "run")
                imgs = [c["image"] for a in an["apps"] for c in a["containers"] if c["kind"] == "postgres"]
                msg = await (OP.ensure_pg(s, imgs) if v == "postgres" else OP.ensure_redis(s))
                step("infra-" + v, title, "ok", msg)
        for pid, pv in todo:
            p = by[pid]
            title = p["title"]
            if stopped():
                step("app-" + pid, title, "skip", "stopped")
                continue
            if pid in running:
                step("app-" + pid, title, "bad", "Claude is already working on this project — skipped. Run the optimization again later.")
                continue
            step("app-" + pid, title, "run", "backing up the app's data first…")
            okb, msgb = await R.backup(pid, "optimize")
            if not okb:
                step("app-" + pid, title, "bad", msgb + " — the app was not touched")
                continue
            found = [c for a in an["apps"] if a["pid"] == pid for c in a["containers"] if c["kind"] in pv]
            run = Run(pid, "oracle", "Moving to shared services")
            running[pid] = run
            await set_busy(pid, run)
            try:
                step("app-" + pid, title, "run", "Claude is moving the app to the shared services…")
                await message(pid, "user", "Optimize the server: move this app to the shared " + " and ".join("Postgres" if v == "postgres" else "Redis" for v in pv))
                t = DT.target_of(p, "oracle")
                res = await run_claude(run, p, OP.project_prompt(p, pv, found), "tools", model=SMART, session=False, cwd=str(t.w),
                                       tools=DT.CLAUDE_TOOLS, env=DT.tool_env(pid, "oracle"))
                display, _, _, _ = extract_blocks(res)
                step("app-" + pid, title, "run", "checking that the app works…")
                rep = await DT.test(t, endpoints=(p.get("board") or {}).get("endpoints") or [])
                await set_deploy(pid, "lastTest", {**rep, "target": "oracle"})
                await message(pid, "assistant", (display + "\n\n" if display else "") + DT.report_text(rep) +
                              "\n\nThe old database volume was NOT deleted — it can be removed once you are sure everything works.", {"deploy": "oracle"}, run)
                step("app-" + pid, title, "ok" if rep["ok"] else "bad",
                     (display or "done")[:300] + ("" if rep["ok"] else "\nThe test failed — look at the chat of this project. The old data is untouched; a backup was taken before the change."))
            except (ClaudeError, OP.OptError) as e:
                step("app-" + pid, title, "bad", str(e)[:400] + "\nThe old data is untouched.")
            finally:
                running.pop(pid, None)
                await set_busy(pid, None)
        if "cleanup" in vs and not stopped():
            step("cleanup", "Cleaning up unused Docker data", "run")
            step("cleanup", "Cleaning up unused Docker data", "ok", await O.prune_all())
        job["status"] = "done"
    except (OP.OptError, SV.ServerError, O.OracleError, ServiceError) as e:
        job["status"] = "error"
        job["error"] = str(e)
    except Exception as e:  # never leave the job hanging
        job["status"] = "error"
        job["error"] = f"{e.__class__.__name__}: {e}"
    job["endedAt"] = int(time.time() * 1000)


@app.post("/chat/{pid}/new")
async def chat_new(pid: str, ch: str = "arch"):
    if pid in running:
        raise AppError(409, "Claude is working — press Stop first, then start a new chat")
    NT.close(NT.key_of(pid, ch))  # the live Claude conversation of this chat ends together with the chat
    await call("projects", "POST", f"/projects/{pid}/newchat", params={"ch": ch if ch in ("devops", "tests") else "arch"})
    return {"ok": True}


async def _polish(run: Run, p: dict, prompt: str, want: tuple[str, ...], pid: str, what: str) -> None:
    """Claude only words what the script found: one short call without tools (no exploring the folder → fast and cheap).
    The script's result is already saved, so if Claude fails nothing is lost."""
    try:
        res = await run_claude(run, p, prompt, "none", model=FAST, session=False)
    except ClaudeError as e:
        await message(pid, "system", f"Claude could not polish the {what}: {e}. The script's result is kept.")
        return
    display, blocks, errs, _ = extract_blocks(res)
    done = await apply_blocks(pid, {k: v for k, v in blocks.items() if k in want})
    if errs:
        display += "\n\n⚠ Could not parse JSON: " + "; ".join(errs)
    await message(pid, "assistant", (display or "Done") + (f"\n\nUpdated: {', '.join(done)}" if done else ""), {"boardChanged": "stack" in blocks} if done else None, run)


async def _scripted_kind(run: Run, pid: str, p: dict, kind: str) -> bool:
    """Script first (finds everything, instantly), Claude second (words it nicely, without tools). False → nothing to scan, the old Claude flow runs."""
    wd = p["workDir"]
    if kind == "devops":
        if not p["board"]["cards"]:
            return False
        await message(pid, "user", "Find hosting and price it")
        draft = SC.devops_tiers(p)
        await set_meta(pid, "devops", norm_devops(draft))
        await _polish(run, p, SC.devops_polish(header(p), draft, p, DEVOPS_SCHEMA), ("devops",), pid, "hosting tiers")
        await commit(pid, "Hosting tiers")
        return True
    if not Path(wd).exists() or not p.get("codeFiles"):
        return False
    cm = await call("projects", "GET", f"/projects/{pid}/codemap", timeout=120)
    if kind == "analyze":
        await message(pid, "user", "Analyze the imported project")
        res = await asyncio.to_thread(SC.analyze, p, cm, wd)
        await call("projects", "POST", f"/projects/{pid}/board/apply", json=res["stack"])
        await set_meta(pid, "logic", norm_logic(res["logic"]))
        await message(pid, "assistant", res["text"] + " Claude is now wording it…", {"boardChanged": True})
        code = await asyncio.to_thread(SC.excerpts, res["logic"]["modules"], wd)
        await _polish(run, p, SC.analyze_polish(header(p), blocks_help(), res["stack"], res["logic"], code), ("stack", "logic"), pid, "analysis")
        await commit(pid, "Analysis of the imported project")
        return True
    if kind == "logic" and p["board"]["cards"]:
        await message(pid, "user", "Map the code logic")
        lg = SC.logic_from_code(cm, wd, p["board"]["cards"])
        if not lg["modules"]:
            return False
        await set_meta(pid, "logic", norm_logic(lg))
        code = await asyncio.to_thread(SC.excerpts, lg["modules"], wd)
        await _polish(run, p, SC.logic_polish(header(p), lg, p["board"]["cards"], code, LOGIC_SCHEMA, LOGIC_RULES), ("logic",), pid, "code logic")
        await commit(pid, "Code logic")
        return True
    return False


class RemoveIn(BaseModel):
    server: bool = False  # also remove the app's containers and data from the server


@app.post("/projects/{pid}/remove")
async def project_remove(pid: str, b: RemoveIn):
    if pid in running:
        raise AppError(409, "Claude is working on this project — press Stop first")
    msg = ""
    if b.server and O.state().get("ip") and pid in (O.state().get("ports") or {}):
        try:
            msg = await O.cleanup(pid, "delete")
            await O.take_down(pid)
        except O.OracleError as e:
            raise AppError(400, "Could not remove it from the server, so the project was NOT deleted: " + str(e))
        DM.reset(pid)
    r = await call("projects", "DELETE", f"/projects/{pid}")
    try:
        (MEM.DATA_DIR / "memory" / f"{pid}.md").unlink(missing_ok=True)  # the memory kept outside the project folder
    except OSError:
        pass
    return {"ok": True, "server": msg, "workDir": r.get("workDir", "")}


class DomainIn(BaseModel):
    mode: str = "sslip"
    name: str = ""
    token: str = ""


async def _domain_view(pid: str) -> dict:
    s = O.state()
    ip = s.get("ip") or ""
    port = (s.get("ports") or {}).get(pid)
    try:
        title = (await call("projects", "GET", f"/projects/{pid}", params={"chat": 0})).get("title") or pid
    except ServiceError:
        title = pid
    suggest = re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")[:30].strip("-") or "myapp"
    cur = DM.current(pid)
    return {"providers": DM.PROVIDERS, "ip": ip, "url": ("https://" + O.site_host(pid)) if ip else "", "current": cur,
            "suggest": cur["name"] or suggest, "deployed": bool(port)}


@app.get("/deploy/{pid}/domain")
async def domain_get(pid: str):
    return await _domain_view(pid)


@app.post("/deploy/{pid}/domain/check")
async def domain_check(pid: str, b: DomainIn):
    if not O.state().get("ip"):
        raise AppError(400, "Make a server active first (Servers)")
    try:
        return await DM.check(b.mode, b.name)
    except DM.DomainError as e:
        raise AppError(400, str(e))


@app.post("/deploy/{pid}/domain")
async def domain_set(pid: str, b: DomainIn):
    s = O.state()
    if not s.get("ip"):
        raise AppError(400, "Make a server active first (Servers)")
    try:
        host = DM.host_for(b.mode, b.name)
        if b.mode == "duckdns":
            token = b.token.strip()
            if not token:
                raise DM.DomainError("Paste your DuckDNS token (duckdns.org → your account).")
            await DM.duckdns_set(b.name.strip().lower(), token)
            try:  # kept on this PC with the other secrets, so the address can be re-pointed later
                p, w = await _secret_ctx(pid)
                SS.put(p["workDir"], w, "DUCKDNS_TOKEN", token)
            except (SS.SecretError, AppError, ServiceError):
                pass
        elif b.mode == "own":
            chk = await DM.check("own", b.name)
            if not chk["ok"]:
                raise DM.DomainError(chk["why"])
    except DM.DomainError as e:
        raise AppError(400, str(e))
    DM.save(pid, b.mode, b.name.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0] if b.mode == "own" else b.name.strip().lower(), host)
    port = (s.get("ports") or {}).get(pid)
    if not port:
        await publish({"type": "project", "pid": pid})
        return {"ok": True, "url": "https://" + host, "note": "Saved — the address will be used at the first deploy."}
    try:
        url = await O.publish_site(None, pid, port)
    except O.OracleError as e:
        raise AppError(400, str(e))
    await sync_url(pid, url)
    ok, note = await DM.wait_https(host)
    await activity(pid, "domain", "info", f"address switched to {url}")
    await publish({"type": "project", "pid": pid})
    return {"ok": ok, "url": url, "note": note}


@app.delete("/deploy/{pid}/domain")
async def domain_reset(pid: str):
    DM.reset(pid)
    port = (O.state().get("ports") or {}).get(pid)
    if port and O.state().get("ip"):
        try:
            await sync_url(pid, await O.publish_site(None, pid, port))
        except O.OracleError as e:
            raise AppError(400, str(e))
    await publish({"type": "project", "pid": pid})
    return {"ok": True}


class SecretIn(BaseModel):
    name: str
    value: str


class BulkIn(BaseModel):
    text: str


class ExtractIn(BaseModel):
    text: str


async def _secret_ctx(pid: str) -> tuple[dict, Path]:
    p = await project(pid)
    return p, DT.target_of(p, "oracle").w


def _secret_view(p: dict, w: Path, extra: dict | None = None) -> dict:
    return {**SS.list_all(p["workDir"], w), **(extra or {})}


@app.get("/deploy/{pid}/secrets")
async def secrets_list(pid: str):
    p, w = await _secret_ctx(pid)
    return _secret_view(p, w)


@app.put("/deploy/{pid}/secrets")
async def secrets_put(pid: str, b: SecretIn):
    p, w = await _secret_ctx(pid)
    try:
        SS.put(p["workDir"], w, b.name, b.value)
    except SS.SecretError as e:
        raise AppError(400, str(e))
    await activity(pid, "secrets", "info", f"secret {b.name.strip()} saved (value hidden) — it reaches the server on the next deploy")
    return _secret_view(p, w)


@app.post("/deploy/{pid}/secrets/bulk")
async def secrets_bulk(pid: str, b: BulkIn):
    p, w = await _secret_ctx(pid)
    items = SS.parse_bulk(b.text)
    if not items:
        raise AppError(400, "No NAME=value lines found.")
    for k, v in items.items():
        try:
            SS.put(p["workDir"], w, k, v)
        except SS.SecretError:
            continue
    await activity(pid, "secrets", "info", f"{len(items)} secret(s) saved: {', '.join(list(items)[:8])} (values hidden)")
    return _secret_view(p, w, {"added": list(items)})


@app.delete("/deploy/{pid}/secrets/{name}")
async def secrets_delete(pid: str, name: str):
    p, w = await _secret_ctx(pid)
    try:
        SS.remove(p["workDir"], w, name)
    except SS.SecretError as e:
        raise AppError(400, str(e))
    return _secret_view(p, w)


@app.post("/deploy/{pid}/secrets/{name}/generate")
async def secrets_generate(pid: str, name: str):
    p, w = await _secret_ctx(pid)
    try:
        SS.generate(p["workDir"], w, name)
    except SS.SecretError as e:
        raise AppError(400, str(e))
    return _secret_view(p, w)


@app.get("/deploy/{pid}/secrets/{name}/reveal")
async def secrets_reveal(pid: str, name: str):
    _, w = await _secret_ctx(pid)
    try:
        return {"value": SS.reveal(w, name)}
    except SS.SecretError as e:
        raise AppError(400, str(e))


@app.post("/deploy/{pid}/secrets/extract")
async def secrets_extract(pid: str, b: ExtractIn):
    """A chat message goes through here first: API keys in it are saved as secrets and replaced by `[🔑 NAME]`."""
    p, w = await _secret_ctx(pid)
    clean, found = SS.extract(b.text, SS.load_user(w))
    for k, v in found:
        try:
            SS.put(p["workDir"], w, k, v)
        except SS.SecretError:
            pass
    if found:
        await activity(pid, "secrets", "info", "key(s) in your message saved as " + ", ".join(k for k, _ in found) + " — hidden from the chat and from Git")
    return {"text": clean, "saved": [k for k, _ in found]}


class LoadIn(BaseModel):
    targets: list[dict] | None = None
    method: str = "GET"
    path: str = "/"
    body: str | None = None
    headers: dict | None = None
    users: int = 10
    duration: int = 20
    rps: int = 0
    ramp: int = 0
    timeout: float = 10
    stopErr: int = 50


@app.post("/deploy/{pid}/loadtest")
async def loadtest_start(pid: str, b: LoadIn):
    _need_server()
    try:
        return await LT.start(pid, AR.public_url(pid), b.model_dump(), read_stats)
    except LT.LoadError as e:
        raise AppError(e.code, e.msg)


@app.get("/deploy/{pid}/loadtest")
async def loadtest_status(pid: str):
    return LT.current(pid)


@app.post("/deploy/{pid}/loadtest/stop")
async def loadtest_stop(pid: str):
    return await LT.stop(pid)


@app.get("/deploy/{pid}/logs")
async def deploy_logs(pid: str, service: str = "", tail: int = 120):
    _need_server()
    if service and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", service):
        raise AppError(400, "Bad service name")
    args = ["logs", "--no-color", "--tail", str(max(10, min(500, tail)))] + ([shlex.quote(service)] if service else [])
    code, out = await O.ssh(None, O.compose_cmd(pid, O.app_port(pid), *args) + " 2>&1", timeout=60, keep=30000)
    return {"log": out[-20000:]}


CLEAN_SH = r"""
keep=$(cat $HOME/apps/*/.immersa_cache/deploy/prev-images.txt 2>/dev/null | awk '{print $2}' | sort -u)
used=$(sudo docker ps -aq | xargs -r sudo docker inspect -f '{{.Image}}' | sort -u)
for id in $(sudo docker images -aq --no-trunc | sort -u); do
  if echo "$keep $used" | grep -q "$id"; then continue; fi
  info=$(sudo docker image inspect -f '{{.Size}}|{{if .RepoTags}}{{index .RepoTags 0}}{{else}}(untagged){{end}}' "$id" 2>/dev/null)
  echo "img=$info"
  [ "$DRY" = "1" ] || sudo docker rmi -f "$id" >/dev/null 2>&1
done
if [ "$DRY" = "1" ]; then
  echo "cache=$(sudo docker system df --format '{{.Type}}|{{.Reclaimable}}' 2>/dev/null | grep -i '^Build' | head -1)"
else
  sudo docker builder prune -af 2>&1 | tail -1 | sed 's/^/cache=/'
  sudo docker container prune -f >/dev/null 2>&1
fi
df -B1 / | awk 'NR==2{print "disk="$2" "$3}'
"""


class CleanIn(BaseModel):
    dry: bool = True


@app.post("/server/cleanup")
async def server_cleanup(b: CleanIn):
    """Remove Docker images nothing uses (the running version and the previous one for rollback are kept) and the build cache.
    dry=true only lists what would go."""
    _need_server()
    code, out = await O.ssh(None, f"DRY={'1' if b.dry else '0'}\n{CLEAN_SH}", timeout=600, keep=40000)
    imgs, cache, disk = [], "", None
    for line in out.splitlines():
        k, _, v = line.partition("=")
        if k == "img":
            sz, _, nm = v.partition("|")
            imgs.append({"name": nm.strip(), "size": _num(sz)})
        elif k == "cache":
            cache = v.strip()
        elif k == "disk":
            n = [_num(x) for x in v.split()]
            disk = {"total": n[0], "used": n[1]} if len(n) >= 2 else None
    return {"dry": b.dry, "images": imgs, "total": sum(i["size"] for i in imgs), "cache": cache, "disk": disk}


@app.get("/deploy/{pid}/plan")
async def deploy_plan(pid: str):
    """Mini plan of the next update on the selected server: what changed and whether a script or the AI will run."""
    p = await project(pid)
    t = DT.target_of(p, "oracle")
    od = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {})
    prev = ((DT.load(t.w).get("targets") or {}).get("oracle") or {}).get("release")
    return await asyncio.to_thread(R.plan, p, t.w, prev, bool(od.get("ok") and not od.get("deleted")))


# ---------------- project memory file ----------------
class MemIn(BaseModel):
    text: str


async def _mem_names(p: dict) -> list[str]:
    try:
        w = DT.target_of(p, "oracle").w
        return [x["name"] for x in SS.list_all(p["workDir"], w)["secrets"] if x.get("sensitive") and x.get("state") in ("set", "auto")]
    except Exception:  # noqa: BLE001
        return []


# ---------------- hygiene: no leftovers, ever ----------------
def _compose_services(p: dict) -> set[str] | None:
    try:
        f = DT.target_of(p, "oracle").w / "docker-compose.yml"
        if not f.exists():
            return None
        txt = f.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"^services:\s*\n((?:[ \t]+.*\n?|\n)*)", txt, re.M)
        return set(re.findall(r"^  ([A-Za-z0-9_.-]+):\s*$", m.group(1), re.M)) if m else None
    except Exception:  # noqa: BLE001
        return None


async def _user_secret_names(p: dict) -> list[str]:
    try:
        return list(SS.load_user(DT.target_of(p, "oracle").w))
    except Exception:  # noqa: BLE001
        return []


async def _hy_scan(p: dict, auto: bool = False) -> dict:
    """Script layer. Safe Immersa leftovers are removed on the spot; the rest is saved as findings for the user (and the AI layer)."""
    pid = p["id"]
    ids = {x["id"] for x in await _all_projects()} if auto else None
    items = await asyncio.to_thread(HY.scan_project, p, await _user_secret_names(p), _compose_services(p))
    if auto:
        items += await asyncio.to_thread(HY.scan_immersa, ids)
    hy = dict((p.get("meta") or {}).get("hygiene") or {})
    ign = set(hy.get("ignore") or [])
    gone = []
    for f in list(items):
        if f["safe"] and f["id"] not in ign:  # Immersa's own leftovers and dead settings: removed automatically
            try:
                if f["fix"] == "drop_meta":
                    await set_meta(pid, f["target"], None)
                else:
                    await asyncio.to_thread(HY.apply, p, f)
                gone.append(f["title"])
                items.remove(f)
            except Exception:  # noqa: BLE001
                pass
    items = [f for f in items if f["id"] not in ign]
    verd = {k: v for k, v in (hy.get("verdicts") or {}).items() if k in {f["id"] for f in items}}
    new = {"ignore": sorted(ign), "verdicts": verd, "items": items, "at": int(time.time()), "removed": gone[-10:]}
    if any(new[k] != hy.get(k) for k in ("items", "verdicts", "ignore")) or gone:
        await set_meta(pid, "hygiene", new)
    return new


async def _hy_ai(p: dict, hy: dict) -> dict:
    """AI layer: one short call without tools — real rudiment or kept on purpose. Only findings without a verdict yet are sent."""
    todo = [f for f in hy.get("items") or [] if f["kind"] in HY.AUTO_KINDS and f["id"] not in (hy.get("verdicts") or {})]
    if not todo:
        return hy
    run = Run(pid=p["id"], kind="hygiene", title="Checking for leftovers")
    try:
        res = await run_claude(run, p, HY.ai_prompt(p, todo, MEM.read(p)), "none", model=LIGHT, session=False)
    except ClaudeError:
        return hy
    verd = {**(hy.get("verdicts") or {}), **HY.parse_verdicts(res)}
    hy = {**hy, "verdicts": verd}
    await set_meta(p["id"], "hygiene", hy)
    return hy


async def _hy_after(pid: str) -> None:
    """After every task, by itself: the script finds leftovers, the AI says which are rudiments, those go to the trash of the project. The chat says what was moved and has the button to bring it back."""
    try:
        p = await project(pid)
        if (p.get("meta") or {}).get("readonly") or pid in running:  # another task has started: it may be using these files
            return
        await asyncio.to_thread(HY.empty_trash, p)
        hy = await _hy_scan(p)
        if not hy["items"]:
            return
        hy = await _hy_ai(p, hy)
        out = [f for f in hy["items"] if f["kind"] in HY.AUTO_KINDS and (hy["verdicts"].get(f["id"]) or {}).get("verdict") == "remove"]
        if not out or pid in running:
            return
        res = await asyncio.to_thread(HY.to_trash, p, out)
        if not res["items"]:
            return
        gone = {f["id"] for f in res["items"]}
        await set_meta(pid, "hygiene", {**hy, "items": [f for f in hy["items"] if f["id"] not in gone]})
        names = [f["target"] for f in res["items"]]
        await message(pid, "system", f"🧹 Tidied up: {len(names)} leftover{'' if len(names) == 1 else 's'} moved to the trash (kept for {HY.TRASH_DAYS} days): " + ", ".join(names[:6]) +
                      (f" and {len(names) - 6} more" if len(names) > 6 else ""), {"trash": res["id"]})
        await commit(pid, "Tidied up: " + ", ".join(names[:4]))
    except Exception as e:  # noqa: BLE001  — hygiene must never break a task
        print(f"hygiene skipped: {e}", flush=True)


@app.post("/hygiene/{pid}/restore/{tid}")
async def hygiene_restore(pid: str, tid: str):
    p = await project(pid)
    if pid in running:
        raise AppError(409, "Claude is working — wait or stop it")
    try:
        back, bad = await asyncio.to_thread(HY.restore, p, tid)
    except ValueError as e:
        raise AppError(409, str(e))
    hy = dict((p.get("meta") or {}).get("hygiene") or {})
    hy["ignore"] = sorted(set(hy.get("ignore") or []) | {f["id"] for f in back})  # you wanted it: it is never proposed or moved again
    await set_meta(pid, "hygiene", hy)
    if back:
        await commit(pid, "Restored from the trash: " + ", ".join(f["target"] for f in back[:4]))
    return {"restored": [f["target"] for f in back], "problems": bad}


@app.get("/deploy/{pid}/changes")
async def deploy_changes(pid: str):
    """What changed since the last release on the server — shown before pressing Deploy."""
    p = await project(pid)
    w = DT.target_of(p, "oracle").w
    prev = ((DT.load(w).get("targets") or {}).get("oracle") or {}).get("release")
    return await asyncio.to_thread(R.changes, p, w, prev)


@app.get("/usage/report")
async def usage_report(days: int = 30, pid: str | None = None):
    return await asyncio.to_thread(EC.report, max(1, min(days, 90)), pid)


@app.get("/usage")
async def usage(pid: str | None = None):
    """Token meter: today for this project and for all projects."""
    return {"native": NT.NATIVE_ON, "project": await asyncio.to_thread(EC.summary, pid, 1) if pid else None, "today": await asyncio.to_thread(EC.summary, None, 1),
            "week": await asyncio.to_thread(EC.summary, None, 7)}


@app.get("/memory/{pid}")
async def memory_get(pid: str):
    p = await project(pid)
    txt = MEM.refresh(p, await _mem_names(p))
    return {"text": txt, "path": str(MEM.path(p))}


@app.put("/memory/{pid}")
async def memory_put(pid: str, b: MemIn):
    p = await project(pid)
    if len(b.text) > 200_000:
        raise AppError(400, "Too long")
    try:
        w = DT.target_of(p, "oracle").w
        vals = [v for v in SS.load_user(w).values() if len(v) >= 8]
    except Exception:  # noqa: BLE001
        vals = []
    if any(v in b.text for v in vals):
        raise AppError(400, "The text contains a secret's value — keep secrets in DevOps → Secrets, write only the name here")
    MEM._write(p, b.text)
    return {"text": MEM.refresh(p, await _mem_names(p))}
