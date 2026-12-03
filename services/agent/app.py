"""agent — мозг: задачи Claude Code по проектам.

Любое изменение проходит через план: Claude сначала (только чтение) пишет план, пользователь подтверждает — и лишь тогда выполняется.
Без плана идут только задачи «на чтение»: анализ импорта, логика, цены DevOps."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import ServiceError, activity, call, publish
from shared.config import CLAUDE_MODEL_FAST as FAST, CLAUDE_MODEL_SMART as SMART, SPECS
from shared.util import new_id, stamp

from .prompts import (analyze_prompt, build_prompt, devops_prompt, exec_prompt, extract_blocks, implement_plan_prompt,
                      implement_prompt, is_ro, logic_prompt, plan_prompt, spec_prompt)
from . import deploy as D
from . import hosting as H
from . import oracle as O
from . import devtool as DT
from .runner import ClaudeError, Run, kill_tree, run_claude, running, set_busy

app = make_app("agent")


@app.on_event("startup")
async def _diag_watch():
    from shared.config import LOGS
    t = asyncio.create_task(O.diag_watch(LOGS))
    _tasks.add(t)
    t2 = asyncio.create_task(_devops_watch(LOGS))
    _tasks.add(t2)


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
                out.append(f"$ vrsb-devops {' '.join(a)}  (код {code})\n{text}\n")
            if b.get("docs"):
                DT.write_docs(p, Path(p["workDir"]) / ".immersa_cache" / "deploy")
                out.append("DEVOPS.md обновлён")
            text = "\n".join(out)
        except Exception as e:  # отладочный канал не должен ронять сервис
            req.unlink(missing_ok=True)
            text = f"ошибка: {e.__class__.__name__}: {e}"
        (logs / "devops-op.txt").write_text(text, encoding="utf-8")
_tasks: set[asyncio.Task] = set()


async def message(pid: str, role: str, text: str, extra: dict | None = None, run: Run | None = None) -> None:
    if run is not None and run.usage.get("model"):  # какая модель отвечала и сколько это стоило — видно в чате
        extra = {**(extra or {}), "usage": {k: run.usage.get(k) for k in ("model", "in", "out", "cost")}}
    await call("projects", "POST", f"/projects/{pid}/messages", json={"role": role, "text": text, "extra": extra})


def recent_chat(p: dict) -> str:
    """Если сессия Claude новая — короткая выжимка последних сообщений вместо всей истории (экономия токенов)."""
    if p.get("sessionId"):
        return ""
    msgs = [m for m in p.get("chat") or [] if m["role"] in ("user", "assistant")][-8:]
    if not msgs:
        return ""
    return "\n\nНедавняя переписка (кратко):\n" + "\n".join(f"{'Пользователь' if m['role'] == 'user' else 'Claude'}: {m['text'][:400]}" for m in msgs)


async def commit(pid: str, msg: str) -> None:
    try:
        await call("vcs", "POST", f"/repos/{pid}/commit", json={"message": msg}, timeout=180)
    except ServiceError as e:
        if e.status not in (409, 501):  # папки нет / только чтение / git не установлен — молча пропускаем
            await activity(pid, "git", "error", "git: " + e.message)


def short(t: str) -> str:
    return " ".join(str(t or "").split())[:70]


async def project(pid: str, chat: int = 0) -> dict:
    return await call("projects", "GET", f"/projects/{pid}", params={"chat": chat})


async def set_meta(pid: str, key: str, value) -> None:
    await call("projects", "PUT", f"/projects/{pid}/meta/{key}", json=value)


def mode(p: dict) -> str:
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
        total = sum(float(s.get("priceUsd") or 0) for s in svcs)
        tiers.append({**t, "services": svcs, "monthlyUsd": round(float(t.get("monthlyUsd") if t.get("monthlyUsd") is not None else total), 2)})
    order = {"min": 0, "mid": 1, "max": 2}
    tiers.sort(key=lambda t: order.get(t.get("id"), 9))
    return {**dv, "tiers": tiers[:3], "updatedAt": int(time.time() * 1000)}


async def apply_blocks(pid: str, blocks: dict) -> list[str]:
    done = []
    if "stack" in blocks:
        await call("projects", "POST", f"/projects/{pid}/board/apply", json=blocks["stack"])
        done.append("архитектура")
    if "logic" in blocks:
        await set_meta(pid, "logic", norm_logic(blocks["logic"]))
        done.append("логика кода")
    if "devops" in blocks:
        dv = norm_devops(blocks["devops"])
        await set_meta(pid, "devops", dv)
        p = await project(pid)  # цены и производительность → сетапы симуляции
        b = p["board"]
        for t in dv["tiers"]:
            s = next((x for x in b.get("setups") or [] if x.get("id") == t.get("id")), None)
            if not s:
                continue
            s["monthlyCost"] = "$0" if not t["monthlyUsd"] else f"${t['monthlyUsd']:g}/мес"
            if t.get("rps"):
                s["capacityRps"] = t["rps"]
            if t.get("p95Ms"):
                s["baseLatencyMs"] = max(20, round(float(t["p95Ms"]) * 0.55))
            if t.get("users"):
                s["users"] = t["users"]
        await call("projects", "PUT", f"/projects/{pid}/board", json=b)
        done.append("DevOps и цены")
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
    await set_meta(pid, "deploy", d)


async def docker_run(run: Run, p: dict) -> None:
    await deploy_run(run, p, "local")


async def oracle_run(run: Run, p: dict) -> None:
    await deploy_run(run, p, "oracle")


async def deploy_run(run: Run, p: dict, target: str) -> None:
    """DevOps = поднять контейнеры и доказать тестом, что всё работает.
    1) подготовка цели (Docker Desktop / Oracle: вход, ВМ, файрвол) — делает приложение;
    2) Claude (Sonnet) пишет файлы в <проект>/.immersa_cache/deploy и сам гоняет vrsb-devops up/test/logs, пока тест не зелёный;
    3) приложение независимо пересобирает и тестирует; не прошло — вторая сессия Claude с отчётом;
    4) публичный адрес (туннель на ПК / HTTPS на сервере), итоговый тест, схема сервисов, .immersa_cache/deploy/DEVOPS.md."""
    pid, local = p["id"], target == "local"
    job = "docker" if local else "oracle"
    await message(pid, "user", "Подними проект на этом ПК" if local else "Подними проект в Oracle Cloud")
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
            raise ClaudeError("Остановлено")
    try:
        if local:
            try:
                await H.ensure_docker(say, stopped)
            except RuntimeError as e:
                raise ClaudeError(str(e))
        else:
            if not O.state().get("ip"):
                await O.ensure_cli(run, say)
                await O.ensure_login(run, say, stopped, D._console)
                st = await asyncio.to_thread(O.provision, say_sync)
                await say(f"ВМ готова: {st['shape']} · {st['ip']}")
            await say("проверяю ВМ, Docker и файрвол…")
            await O.wait_ready(say, stopped)
        t = DT.target_of(p, target)
        w = t.w
        DT.ensure_docs(p, w)
        await say(f"файлы запуска — в папке проекта: {w}")
        env = DT.tool_env(pid, target)
        report, display, dj, rep = "", "", {}, None
        for attempt in (1, 2):
            check_stop()
            await say("Claude пишет файлы и сам поднимает контейнеры через vrsb-devops…" if attempt == 1
                      else "Claude разбирает отчёт проверки и чинит…")
            res = await run_claude(run, p, H.compose_prompt(p, w, report, t.describe()), "tools", model=FAST, session=False,
                                   cwd=str(w), tools=DT.CLAUDE_TOOLS, env=env)
            d2, blocks, _, _ = extract_blocks(res)
            display, dj = d2 or display, blocks.get("deploy") or dj
            check_stop()
            if not (w / "docker-compose.yml").exists():
                report = "docker-compose.yml не создан"
                continue
            await say("независимая проверка приложением: сборка и запуск…")
            h = DT.Holder()
            run.subs.append(h)
            code, out = await DT.op(p, target, ["up"], h, on_line)
            check_stop()
            if code != 0:
                report = out
                continue
            await say("тестирую: контейнеры, health, адреса, логи, память…")
            live = LiveTest(pid, target)
            rep = None
            try:
                rep = await DT.test(t, public=False, progress=live)  # без эндпоинтов: их провал не повод пересобирать
            finally:
                await live.end(rep)
            await say(DT.report_text(rep).splitlines()[0])
            if rep["ok"]:
                break
            report = DT.report_text(rep) + "\n\nЛоги:\n" + (await DT.op(p, target, ["logs", "--tail", "60"]))[1][-4000:]
        if not rep or not rep["ok"]:
            DT.write_docs(p, w)
            key = "docker" if local else "oracle"
            await set_deploy(pid, key, {"ok": False, "error": report[-600:]})
            raise ClaudeError("Не удалось поднять и пройти тест. Последний отчёт:\n" + report[-900:])
        port = rep.get("port") or t.port
        url, note = "", ""
        if local:
            try:
                exe = await H.ensure_cloudflared(say)
                await say("открываю публичную ссылку (Cloudflare, без аккаунта)…")
                url = await H.start_tunnel(exe, port, w)
            except Exception as e:  # контейнеры работают и без ссылки
                note = f"публичную ссылку открыть не вышло: {e}"
        else:
            await O.ensure_firewall()
            url = await O.publish_site(None, pid, port)
            await say("получаю HTTPS-сертификат (Let's Encrypt)…")
        DT.save_target(w, target, port=port, url=url, deployedAt=int(time.time() * 1000),
                       server=("" if local else f"{O.state().get('shape')} · {O.state().get('ip')}"))
        if url:
            await H.wait_http(url, 150, stopped)
        await say("итоговый тест вместе с публичным адресом…")
        live = LiveTest(pid, target)
        rep = None
        try:
            rep = await DT.test(t, public=bool(url), endpoints=(p.get("board") or {}).get("endpoints") or [], progress=live)
        finally:
            await live.end(rep)
        await DT.graph(t)
        DT.write_docs(p, w)
        services = dj.get("services") or []
        if local:
            await set_deploy(pid, "docker", {"ok": True, "built": True, "running": True, "port": port, "local": f"http://localhost:{port}",
                                             "services": services, "notes": dj.get("notes") or [], "test": rep["ok"]})
            await set_deploy(pid, "cloud", {"urls": [{"service": "сайт", "provider": "Cloudflare Quick Tunnel", "url": url, "ok": True}] if url else [],
                                            "local": f"http://localhost:{port}", "mode": "tunnel"})
            head = f"Поднято на этом ПК: http://localhost:{port}" + (f"\n{url}" if url else f"\n⚠ {note}" if note else "")
        else:
            await set_deploy(pid, "oracle", {"ok": True, "running": True, "url": url, "ip": O.state()["ip"], "shape": O.state().get("shape"),
                                             "services": services, "notes": dj.get("notes") or [], "test": rep["ok"]})
            head = f"Работает в Oracle Cloud ({O.state().get('shape')}):\n{url}"
        await set_deploy(pid, "lastTest", {**rep, "target": target})
        await set_deploy(pid, "suite", DT.suite_info(w))
        test_txt = DT.report_text(rep)
        await message(pid, "assistant", (display + "\n\n" if display else "") + head + "\n\n" + test_txt +
                      "\n\nВсё описано в .immersa_cache/deploy/DEVOPS.md в папке проекта.", {"deploy": target}, run)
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
        raise ClaudeError(f"На «{where}» этот проект ещё не развёрнут — сначала «Поднять».")
    await message(pid, "user", f"Тест на «{where}»")
    eps = (p.get("board") or {}).get("endpoints") or []
    await activity(pid, "test", "info", f"проверяю контейнеры, {len(eps)} эндпоинтов, логи, память и HTTPS…")
    live = LiveTest(pid, target)
    rep = None
    try:
        rep = await DT.test(t, public=True, endpoints=eps, progress=live)
        live("phase", {"text": "обновляю схему сервисов…"})
        await DT.graph(t)
    except O.OracleError as e:
        raise ClaudeError(str(e))
    finally:
        await live.end(rep)
    DT.write_docs(p, t.w)
    await set_deploy(pid, "lastTest", {**rep, "target": target})
    await set_deploy(pid, "suite", DT.suite_info(t.w))
    n = rep.get("counts") or {}
    await message(pid, "assistant", f"Тест «{where}»: {'пройден ✓' if rep['ok'] else 'НЕ пройден ✗'} — ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · "
                  f"✗ {n.get('fail', 0)}. Полный отчёт — в мире DevOps (блок «Тесты») и в .immersa_cache/deploy/DEVOPS.md.", {"test": target}, run)


def deployed_target(p: dict) -> str | None:
    w = Path(p["workDir"]) / ".immersa_cache" / "deploy"
    tg = DT.load(w).get("targets") or {}
    if "oracle" in tg or p["id"] in (O.state().get("ports") or {}):
        return "oracle"
    return "local" if "local" in tg else None


async def tests_write_run(run: Run, p: dict) -> None:
    """Claude один раз пишет сценарные тесты в .immersa_cache/deploy/tests.json и сам их прогоняет; дальше они запускаются кнопкой без него."""
    pid = p["id"]
    target = deployed_target(p)
    if not target:
        raise ClaudeError("Сначала подними проект (на ПК или в Oracle) — тесты пишутся и проверяются на работающем сайте.")
    t = DT.target_of(p, target)
    await message(pid, "user", "Напиши сценарные тесты для сайта")
    eps = "\n".join(f"- {e.get('method')} {e.get('path')}{' (нужен вход)' if e.get('auth') else ''} — {e.get('desc', '')}"
                    for e in (p.get("board") or {}).get("endpoints") or [])
    prompt = f"""[VR Stack Builder · Тесты] Отвечай по-русски, коротко. Ты — QA-инженер.
Проект «{p['title']}» уже работает: {DT.TITLES[target]} ({t.describe()}).
Текущая папка: {t.w} (.immersa_cache/deploy внутри проекта). Код проекта — в ../.. : читай, НЕ меняй. Писать можно только в эту папку.
Задача: написать сценарные HTTP-тесты в файл tests.json, которые потом будут запускаться кнопкой БЕЗ тебя.

{DT.TESTS_HELP}

Эндпоинты из архитектуры:
{eps or '(нет — найди маршруты в коде)'}

Что покрыть (по коду проекта, а не наугад — сверь пути, поля запросов и ответов):
1. Главная и /health. 2. Каждую группу эндпоинтов: основной «счастливый» путь (регистрация → вход → действия под токеном).
3. Защиту: закрытые адреса без входа отвечают 401/403. 4. Валидацию: неверные данные → 4xx, а не 500.
Правила: тестовые пользователи только с {{{{rand}}}} в почте/имени (каждый запуск — новые); тесты, создающие данные, помечай "mutates": true;
ничего не удаляй и не трогай чужие данные; админские и платные действия, письма реальным адресам — не делай; 8–25 тестов.

Инструмент (одна команда за вызов Bash): vrsb-devops suite — прогнать tests.json; vrsb-devops http <путь>; vrsb-devops logs api.
Прогоняй suite и исправляй ТЕСТЫ, пока они не отражают реальное поведение. Если упало из-за настоящей ошибки сайта —
оставь тест падающим и напиши об этом. Добавь в DEVOPS.md раздел «## Тесты» (что покрыто, как запускать, известные провалы).
Ответ: 2–4 предложения: сколько тестов, что покрыто, какие падают и почему."""
    res = await run_claude(run, p, prompt, "tools", model=FAST, session=False, cwd=str(t.w), tools=DT.CLAUDE_TOOLS,
                           env=DT.tool_env(pid, target))
    display, _, _, _ = extract_blocks(res)
    info = DT.suite_info(t.w)
    await set_deploy(pid, "suite", info)
    if not info["count"]:
        raise ClaudeError("Claude не записал .immersa_cache/deploy/tests.json — попробуй ещё раз.")
    await activity(pid, "test", "info", f"тестов: {info['count']} — прогоняю полный тест…")
    live = LiveTest(pid, target)
    rep = None
    try:
        rep = await DT.test(t, public=True, endpoints=(p.get("board") or {}).get("endpoints") or [], progress=live)
    finally:
        await live.end(rep)
    await set_deploy(pid, "lastTest", {**rep, "target": target})
    DT.write_docs(p, t.w)
    n = rep.get("counts") or {}
    await message(pid, "assistant", (display + "\n\n" if display else "") +
                  f"Тестов записано: {info['count']} (.immersa_cache/deploy/tests.json). Теперь они запускаются кнопкой «Запустить тесты» без Claude.\n"
                  f"Первый прогон: {'пройден ✓' if rep['ok'] else 'НЕ пройден ✗'} — ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · ✗ {n.get('fail', 0)}.",
                  {"test": target}, run)


async def cloud_run(run: Run, p: dict, pl: dict) -> None:
    pid = p["id"]
    docker = ((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}
    providers = (pl.get("blocks") or {}).get("providers") or []
    w = D.work_dir(pid)
    if not (w / "src").exists():
        w = await asyncio.to_thread(D.snapshot, p)

    async def say(text: str) -> None:
        await activity(pid, "cloud", "info", text)
        if text.startswith("Подтверди"):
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
    await message(pid, "assistant", (display or "Готово") + (f"\n\n{urls}" if urls else ""), {"deploy": "cloud"}, run)


async def save_plan(pid: str, kind: str, request: str, plan: str, card_id: str | None = None, blocks: dict | None = None) -> str:
    plan_id = new_id(6)
    await set_meta(pid, "plan", {"id": plan_id, "kind": kind, "request": request, "plan": plan, "cardId": card_id,
                                 "blocks": blocks or None, "ts": int(time.time() * 1000)})
    return plan_id


# ---------------- выполнение ----------------
async def execute(run: Run, b: "RunIn") -> None:
    pid, kind = run.pid, run.kind
    await set_busy(pid, run)
    try:
        p = await project(pid, chat=10 if kind == "chat" else 0)
        if kind == "chat":
            await message(pid, "user", b.text or "")
            res = await run_claude(run, p, plan_prompt(p, b.text or "", b.cardId) + recent_chat(p), "read", model=FAST)
            display, blocks, errs, plan = extract_blocks(res)
            if plan or blocks:
                if not plan:  # Claude сразу прислал изменения — превращаем их в план, применим после подтверждения
                    plan = "Применить предложенные изменения: " + ", ".join({"stack": "архитектура", "logic": "логика", "devops": "цены"}[k] for k in blocks)
                plan_id = await save_plan(pid, "chat", b.text or "", plan, b.cardId, blocks or None)
                await message(pid, "assistant", (display + "\n\n" if display else "") + plan, {"plan": plan_id}, run)
            else:
                await message(pid, "assistant", display or "(пустой ответ)", None, run)
        elif kind == "approve":
            pl = (p.get("meta") or {}).get("plan")
            if not pl or pl.get("id") != b.planId:
                raise ClaudeError("Этот план уже выполнен или отменён")
            await set_meta(pid, "plan", None)
            await message(pid, "user", "План подтверждён — выполняй")
            if pl.get("kind") == "cloud":
                await cloud_run(run, p, pl)
            elif pl.get("blocks"):
                done = await apply_blocks(pid, pl["blocks"])
                await message(pid, "assistant", "Применено: " + ", ".join(done), {"boardChanged": "stack" in pl["blocks"]})
                await commit(pid, f"План: {short(pl.get('request'))}")
            elif pl.get("kind") == "cloud":
                await cloud_run(run, p, pl)
            elif pl.get("kind") == "implement":
                if is_ro(p):
                    raise ClaudeError("Проект открыт только для чтения — включи «Разрешить изменения» в мире «Код»")
                await commit(pid, "Перед реализацией (автосохранение)")
                try:
                    res = await run_claude(run, p, implement_prompt(p, pl, spec_text(p)), "edit", model=SMART)
                except ClaudeError as e:
                    await commit(pid, "Реализация прервана: " + short(str(e)))
                    raise
                await message(pid, "assistant", res or "Готово", {"codeChanged": True}, run)
                await commit(pid, f"Реализация: {short(res.splitlines()[0] if res else '') or 'код от Claude'}\n\n{res[:1500]}")
            else:
                res = await run_claude(run, p, exec_prompt(p, pl), mode(p), model=FAST)  # архитектура: sonnet справляется
                display, blocks, errs, _ = extract_blocks(res)
                done = await apply_blocks(pid, blocks)
                if errs:
                    display += "\n\n⚠ Не смог разобрать JSON: " + "; ".join(errs)
                extra = {"boardChanged": True} if "stack" in blocks else None
                await message(pid, "assistant", (display or "Готово") + (f"\n\nОбновлено: {', '.join(done)}" if done else ""), extra, run)
                await commit(pid, f"{'Архитектура' if 'stack' in blocks else 'Claude'}: {short(pl.get('request'))}\n\n{display[:1500]}")
        elif kind in ("analyze", "logic", "devops"):
            prompts = {"analyze": analyze_prompt, "logic": logic_prompt, "devops": devops_prompt}
            labels = {"analyze": "Разбери импортированный проект", "logic": "Распиши логику кода", "devops": "Подбери хостинг и посчитай цены"}
            await message(pid, "user", labels[kind])
            res = await run_claude(run, p, prompts[kind](p), "read", model=FAST, session=False)
            display, blocks, errs, _ = extract_blocks(res)
            want = {"analyze": ("stack", "logic"), "logic": ("logic",), "devops": ("devops",)}[kind]
            done = await apply_blocks(pid, {k: v for k, v in blocks.items() if k in want})
            if errs:
                display += "\n\n⚠ Не смог разобрать JSON: " + "; ".join(errs)
            if not done:
                display += "\n\n⚠ Claude не прислал данные — попробуй ещё раз."
            await message(pid, "assistant", (display or "Готово") + (f"\n\nОбновлено: {', '.join(done)}" if done else ""),
                          {"boardChanged": "stack" in blocks} if done else None, run)
            await commit(pid, f"{labels[kind][2:]}")
        elif kind == "implement":
            if is_ro(p):
                raise ClaudeError("Проект открыт только для чтения — включи «Разрешить изменения» в мире «Код»")
            await message(pid, "user", "Напиши код проекта")
            res = await run_claude(run, p, implement_plan_prompt(p, spec_text(p)), "read", model=FAST, session=False)
            display, _, _, plan = extract_blocks(res)
            plan = plan or display
            plan_id = await save_plan(pid, "implement", "Реализация проекта", plan)
            await message(pid, "assistant", "План реализации — подтверди, и я начну писать код:\n\n" + plan, {"plan": plan_id})
        elif kind in ("docker", "deploy"):
            await docker_run(run, p)
        elif kind == "oracle":
            await oracle_run(run, p)
        elif kind == "tests":
            await tests_write_run(run, p)
        elif kind == "test":
            await test_run(run, p, b.text if b.text in ("local", "oracle") else "oracle")
        elif kind == "cloud":
            m = p.get("meta") or {}
            docker = (m.get("deploy") or {}).get("docker") or {}
            w = D.work_dir(pid)
            if not (w / "src").exists():
                w = await asyncio.to_thread(D.snapshot, p)
            await message(pid, "user", "Подбери облака и разверни проект")
            res = await run_claude(run, p, D.cloud_plan_prompt(p, w, json.dumps(docker, ensure_ascii=False)), "tools",
                                   model=FAST, session=False, cwd=str(w), tools=D.PLAN_TOOLS)
            display, blocks, errs, _ = extract_blocks(res)
            providers = D.norm_providers((blocks.get("deploy-plan") or {}).get("providers"))
            if not providers:
                raise ClaudeError("Claude не смог подобрать сервисы — попробуй ещё раз" + (f" ({errs[0]})" if errs else ""))
            await set_deploy(pid, "plan", {"providers": providers})
            plan = D.plan_text(display, providers)
            plan_id = await save_plan(pid, "cloud", "Развёртывание в облаке", plan, blocks={"providers": providers})
            await message(pid, "assistant", "План развёртывания — подтверди, и дальше я всё сделаю сам:\n\n" + plan, {"plan": plan_id}, run)
        elif kind == "spec":
            await message(pid, "user", "Составь полное ТЗ")
            md = (await run_claude(run, p, spec_prompt(p), "read", model=FAST)).strip()
            if md.startswith("```"):
                md = md.split("\n", 1)[1] if "\n" in md else md
                md = md[: md.rfind("```")] if md.rstrip().endswith("```") else md
            copy = SPECS / f"{stamp()}-{pid}.md"
            copy.write_text(md, encoding="utf-8")
            where = f"Копия: specs/{copy.name}"
            if not is_ro(p):
                spec = Path(p["workDir"]) / "SPEC.md"
                spec.write_text(md, encoding="utf-8")
                where = f"{spec}\n" + where
                await commit(pid, "ТЗ: SPEC.md обновлён")
            await call("projects", "POST", f"/projects/{pid}/touch")
            await message(pid, "assistant", f"ТЗ готово ({len(md)} символов):\n{where}", {"spec": True})
    except (ClaudeError, ServiceError) as e:
        try:
            await message(pid, "system", "❌ " + str(e))
        except ServiceError:
            pass
    except Exception as e:  # чтобы задача никогда не «зависла» в занятом состоянии
        try:
            await message(pid, "system", f"❌ {e.__class__.__name__}: {e}")
        except ServiceError:
            pass
    finally:
        running.pop(pid, None)
        await set_busy(pid, None)


class RunIn(BaseModel):
    pid: str
    kind: str
    text: str | None = None
    cardId: str | None = None
    planId: str | None = None


TITLES = {"chat": "Claude думает над планом", "approve": "Выполняю план", "spec": "Пишу ТЗ", "implement": "Готовлю план реализации",
          "analyze": "Изучаю импортированный проект", "deploy": "Поднимаю в контейнерах", "docker": "Поднимаю в контейнерах",
          "cloud": "Подбираю облака под проект", "oracle": "Поднимаю в Oracle Cloud", "test": "Тестирую развёрнутый проект", "tests": "Claude пишет тесты", "logic": "Расписываю логику кода", "devops": "Ищу цены и считаю DevOps"}


def deploy_block(p: dict, kind: str = "docker") -> str | None:
    """Почему DevOps пока недоступен (None — можно). Проект при этом не меняется, поэтому «только чтение» не мешает."""
    m = p.get("meta") or {}
    if not p["board"]["cards"]:
        return "Сначала создай архитектуру — расскажи идею Claude"
    if not p.get("codeFiles"):
        return "В папке проекта ещё нет кода — сначала «Написать код» в мире «Код»"
    if kind == "cloud":
        if not ((m.get("deploy") or {}).get("docker") or {}).get("ok"):
            return "Сначала шаг 1 — «Собрать в Docker»"
    return None


class DevIn(BaseModel):
    target: str = "local"
    args: list[str] = []


@app.post("/devops/{pid}/run")
async def devops_run(pid: str, b: DevIn):
    """Команда vrsb-devops от Claude. Только операции из devtool.op, только с этим проектом."""
    if b.target not in ("local", "oracle"):
        raise AppError(400, "target: local или oracle")
    p = await project(pid)
    r = running.get(pid)
    if r and r.stopped:
        return {"code": 2, "text": "остановлено пользователем"}
    job = "oracle" if b.target == "oracle" else "docker"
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
    return {"code": code, "text": text[-15000:]}


@app.get("/servers")
async def servers():
    lst = await call("projects", "GET", "/projects")
    return await DT.servers(lst.get("projects", lst) if isinstance(lst, dict) else lst)


@app.get("/oracle/status")
async def oracle_status():
    return await asyncio.to_thread(O.public_status)


@app.post("/oracle/{pid}/down")
async def oracle_down(pid: str):
    if pid in running:
        raise AppError(409, "Claude сейчас работает — сначала «Стоп»")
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
    return {"tunnel": bool(await asyncio.to_thread(H.tunnel_pid, w))}


@app.post("/deploy/{pid}/down")
async def hosting_down(pid: str):
    if pid in running:
        raise AppError(409, "Claude сейчас работает — сначала «Стоп»")
    msg = await H.down(Path(p["workDir"]) / ".immersa_cache" / "deploy", pid) if (p := await project(pid)) else ""
    try:
        await set_deploy(pid, "cloud", {"urls": [], "mode": "off"})
        p = await project(pid)
        dk = ((p.get("meta") or {}).get("deploy") or {}).get("docker") or {}
        if dk:
            await set_deploy(pid, "docker", {**dk, "running": False})
    except ServiceError:
        pass
    await activity(pid, "docker", "info", "хостинг выключен: " + msg)
    return {"ok": True, "message": msg}


@app.get("/deploy/tools")
async def deploy_tools(force: bool = False):
    return {"tools": await D.tools_status(force)}


@app.post("/deploy/tools/{key}/{action}")
async def deploy_tool_action(key: str, action: str):
    if key not in D.TOOLS or action not in ("login", "install"):
        raise AppError(400, "Неизвестное действие")
    try:
        (D.open_login if action == "login" else D.open_install)(key)
    except RuntimeError as e:
        raise AppError(400, str(e))
    return {"ok": True}


@app.post("/runs")
async def start_run(b: RunIn):
    if b.kind not in TITLES:
        raise AppError(400, "Неизвестный тип задачи")
    if b.pid in running:
        raise AppError(409, "Claude уже работает над этим проектом — дождись или нажми «Стоп»")
    p = await project(b.pid)
    if p.get("missing"):
        raise AppError(409, f"Папка проекта не найдена: {p['workDir']}. Если ты её перенёс — выбери на ПК в ⚙ папку, куда перенёс.")
    if b.kind == "chat" and not (b.text or "").strip():
        raise AppError(400, "Пустое сообщение")
    if b.kind in ("docker", "deploy", "cloud", "oracle"):
        reason = deploy_block(p, b.kind)
        if reason:
            raise AppError(400, reason)
    if b.kind in ("spec", "logic", "devops") and not p["board"]["cards"]:
        raise AppError(400, "Архитектуры пока нет — сначала расскажи идею")
    if b.kind == "approve":
        pl = (p.get("meta") or {}).get("plan")
        if not pl or pl.get("id") != b.planId:
            raise AppError(409, "Этот план уже выполнен или отменён")
    title = TITLES[b.kind]
    pk = ((p.get("meta") or {}).get("plan") or {}).get("kind")
    if b.kind == "approve" and pk in ("implement", "cloud"):
        title = "Пишу код" if pk == "implement" else "Разворачиваю в облаке"
    run = Run(b.pid, b.kind, title)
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
        await message(pid, "system", "План отменён")
    return {"ok": True}


@app.post("/prompt/{pid}")
async def make_prompt(pid: str):
    p = await project(pid)
    if not p["board"]["cards"]:
        raise AppError(400, "Архитектуры пока нет — сначала расскажи идею")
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
    await activity(pid, r.kind, "error", "остановлено пользователем")
    return {"ok": True, "was": r.kind}
