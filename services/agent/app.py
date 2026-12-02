"""agent — мозг: задачи Claude Code по проектам.

Любое изменение проходит через план: Claude сначала (только чтение) пишет план, пользователь подтверждает — и лишь тогда выполняется.
Без плана идут только задачи «на чтение»: анализ импорта, логика, цены DevOps."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import ServiceError, activity, call, publish
from shared.config import SPECS
from shared.util import new_id, stamp

from .prompts import (analyze_prompt, build_prompt, deploy_plan_prompt, deploy_prompt, devops_prompt, exec_prompt, extract_blocks, implement_plan_prompt,
                      implement_prompt, is_ro, logic_prompt, plan_prompt, spec_prompt)
from .runner import ClaudeError, Run, kill_tree, run_claude, running, set_busy

app = make_app("agent")
_tasks: set[asyncio.Task] = set()


async def message(pid: str, role: str, text: str, extra: dict | None = None) -> None:
    await call("projects", "POST", f"/projects/{pid}/messages", json={"role": role, "text": text, "extra": extra})


async def commit(pid: str, msg: str) -> None:
    try:
        await call("vcs", "POST", f"/repos/{pid}/commit", json={"message": msg}, timeout=180)
    except ServiceError as e:
        if e.status not in (409, 501):  # папки нет / только чтение / git не установлен — молча пропускаем
            await activity(pid, "git", "error", "git: " + e.message)


def short(t: str) -> str:
    return " ".join(str(t or "").split())[:70]


async def project(pid: str) -> dict:
    return await call("projects", "GET", f"/projects/{pid}", params={"chat": 0})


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
        p = await project(pid)
        if kind == "chat":
            await message(pid, "user", b.text or "")
            res = await run_claude(run, p, plan_prompt(p, b.text or "", b.cardId), "read")
            display, blocks, errs, plan = extract_blocks(res)
            if plan or blocks:
                if not plan:  # Claude сразу прислал изменения — превращаем их в план, применим после подтверждения
                    plan = "Применить предложенные изменения: " + ", ".join({"stack": "архитектура", "logic": "логика", "devops": "цены"}[k] for k in blocks)
                plan_id = await save_plan(pid, "chat", b.text or "", plan, b.cardId, blocks or None)
                await message(pid, "assistant", (display + "\n\n" if display else "") + plan, {"plan": plan_id})
            else:
                await message(pid, "assistant", display or "(пустой ответ)")
        elif kind == "approve":
            pl = (p.get("meta") or {}).get("plan")
            if not pl or pl.get("id") != b.planId:
                raise ClaudeError("Этот план уже выполнен или отменён")
            await set_meta(pid, "plan", None)
            await message(pid, "user", "✅ План подтверждён — выполняй")
            if pl.get("blocks"):
                done = await apply_blocks(pid, pl["blocks"])
                await message(pid, "assistant", "✅ Применено: " + ", ".join(done), {"boardChanged": "stack" in pl["blocks"]})
                await commit(pid, f"План: {short(pl.get('request'))}")
            elif pl.get("kind") == "deploy":
                if is_ro(p):
                    raise ClaudeError("Проект открыт только для чтения — разреши изменения в мире «Код»")
                await commit(pid, "Перед подготовкой развёртывания (автосохранение)")
                res = await run_claude(run, p, deploy_prompt(p, pl), "edit")
                await message(pid, "assistant", res or "✅ Готово", {"codeChanged": True})
                await commit(pid, f"DevOps: конфиги развёртывания\n\n{res[:1500]}")
            elif pl.get("kind") == "implement":
                if is_ro(p):
                    raise ClaudeError("Проект открыт только для чтения — включи «Разрешить изменения» в мире «Код»")
                await commit(pid, "Перед реализацией (автосохранение)")
                try:
                    res = await run_claude(run, p, implement_prompt(p, pl, spec_text(p)), "edit")
                except ClaudeError as e:
                    await commit(pid, "Реализация прервана: " + short(str(e)))
                    raise
                await message(pid, "assistant", res or "✅ Готово", {"codeChanged": True})
                await commit(pid, f"Реализация: {short(res.splitlines()[0] if res else '') or 'код от Claude'}\n\n{res[:1500]}")
            else:
                res = await run_claude(run, p, exec_prompt(p, pl), mode(p))
                display, blocks, errs, _ = extract_blocks(res)
                done = await apply_blocks(pid, blocks)
                if errs:
                    display += "\n\n⚠ Не смог разобрать JSON: " + "; ".join(errs)
                extra = {"boardChanged": True} if "stack" in blocks else None
                await message(pid, "assistant", (display or "✅ Готово") + (f"\n\n📦 Обновлено: {', '.join(done)}" if done else ""), extra)
                await commit(pid, f"{'Архитектура' if 'stack' in blocks else 'Claude'}: {short(pl.get('request'))}\n\n{display[:1500]}")
        elif kind in ("analyze", "logic", "devops"):
            prompts = {"analyze": analyze_prompt, "logic": logic_prompt, "devops": devops_prompt}
            labels = {"analyze": "🔍 Разбери импортированный проект", "logic": "🧠 Распиши логику кода", "devops": "💰 Подбери хостинг и посчитай цены"}
            await message(pid, "user", labels[kind])
            res = await run_claude(run, p, prompts[kind](p), "read")
            display, blocks, errs, _ = extract_blocks(res)
            want = {"analyze": ("stack", "logic"), "logic": ("logic",), "devops": ("devops",)}[kind]
            done = await apply_blocks(pid, {k: v for k, v in blocks.items() if k in want})
            if errs:
                display += "\n\n⚠ Не смог разобрать JSON: " + "; ".join(errs)
            if not done:
                display += "\n\n⚠ Claude не прислал данные — попробуй ещё раз."
            await message(pid, "assistant", (display or "✅ Готово") + (f"\n\n📦 Обновлено: {', '.join(done)}" if done else ""),
                          {"boardChanged": "stack" in blocks} if done else None)
            await commit(pid, f"{labels[kind][2:]}")
        elif kind == "implement":
            if is_ro(p):
                raise ClaudeError("Проект открыт только для чтения — включи «Разрешить изменения» в мире «Код»")
            await message(pid, "user", "🤖 Напиши код проекта")
            res = await run_claude(run, p, implement_plan_prompt(p, spec_text(p)), "read")
            display, _, _, plan = extract_blocks(res)
            plan = plan or display
            plan_id = await save_plan(pid, "implement", "Реализация проекта", plan)
            await message(pid, "assistant", "План реализации — подтверди, и я начну писать код:\n\n" + plan, {"plan": plan_id})
        elif kind == "deploy":
            if is_ro(p):
                raise ClaudeError("Проект открыт только для чтения — разреши изменения в мире «Код»")
            await message(pid, "user", "🚀 Подготовь проект к развёртыванию")
            res = await run_claude(run, p, deploy_plan_prompt(p), "read")
            display, _, _, plan = extract_blocks(res)
            plan = plan or display
            plan_id = await save_plan(pid, "deploy", "Развёртывание проекта", plan)
            await message(pid, "assistant", "План развёртывания — подтверди, и я подготовлю конфиги:\n\n" + plan, {"plan": plan_id})
        elif kind == "spec":
            await message(pid, "user", "📄 Составь полное ТЗ")
            md = (await run_claude(run, p, spec_prompt(p), "read")).strip()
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
            await message(pid, "assistant", f"📄 ТЗ готово ({len(md)} символов):\n{where}", {"spec": True})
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
          "analyze": "Изучаю импортированный проект", "deploy": "Готовлю план развёртывания", "logic": "Расписываю логику кода", "devops": "Ищу цены и считаю DevOps"}


def deploy_block(p: dict) -> str | None:
    """Почему развёртывание пока недоступно (None — можно)."""
    m = p.get("meta") or {}
    if not p["board"]["cards"]:
        return "Сначала создай архитектуру — расскажи идею Claude"
    if not p.get("codeFiles"):
        return "В папке проекта ещё нет кода — сначала «Написать код» в мире «Код»"
    if not (m.get("devops") or {}).get("tiers"):
        return "Сначала посчитай цены — нужен выбранный уровень хостинга"
    if m.get("readonly"):
        return "Проект открыт только для чтения — разреши изменения в мире «Код»"
    return None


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
    if b.kind == "deploy":
        reason = deploy_block(p)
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
    if b.kind == "approve" and pk in ("implement", "deploy"):
        title = "Пишу код" if pk == "implement" else "Готовлю развёртывание"
    run = Run(b.pid, b.kind, title)
    running[b.pid] = run
    t = asyncio.create_task(execute(run, b))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"ok": True, "busy": run.info()}


@app.post("/plans/{pid}/reject")
async def reject(pid: str):
    p = await project(pid)
    if (p.get("meta") or {}).get("plan"):
        await set_meta(pid, "plan", None)
        await message(pid, "system", "✖ План отменён")
    return {"ok": True}


@app.post("/prompt/{pid}")
async def make_prompt(pid: str):
    p = await project(pid)
    if not p["board"]["cards"]:
        raise AppError(400, "Архитектуры пока нет — сначала расскажи идею")
    text = build_prompt(p)
    await set_meta(pid, "prompt", {"text": text, "ts": int(time.time() * 1000)})
    path = None
    if not is_ro(p) and Path(p["workDir"]).exists():
        d = Path(p["workDir"]) / ".vrsb"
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
    if r and r.proc:
        r.stopped = True
        await asyncio.to_thread(kill_tree, r.proc)
        await activity(pid, r.kind, "error", "⏹ остановлено пользователем")
    return {"ok": True}
