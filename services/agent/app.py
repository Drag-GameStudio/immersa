"""agent — мозг: очередь задач Claude Code по проектам (чат, ТЗ, реализация)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import BaseModel

from shared.app import AppError, make_app
from shared.client import ServiceError, activity, call
from shared.config import SPECS
from shared.util import stamp

from .prompts import chat_prompt, extract_board, implement_prompt, spec_prompt
from .runner import ClaudeError, Run, kill_tree, run_claude, running, set_busy

app = make_app("agent")
_tasks: set[asyncio.Task] = set()


async def message(pid: str, role: str, text: str, extra: dict | None = None) -> None:
    await call("projects", "POST", f"/projects/{pid}/messages", json={"role": role, "text": text, "extra": extra})


async def commit(pid: str, msg: str) -> None:
    try:
        await call("vcs", "POST", f"/repos/{pid}/commit", json={"message": msg}, timeout=180)
    except ServiceError as e:
        if e.status not in (409, 501):  # папки нет / git не установлен — молча пропускаем
            await activity(pid, "git", "error", "git: " + e.message)


def short(t: str) -> str:
    return " ".join(str(t or "").split())[:70]


async def project(pid: str) -> dict:
    return await call("projects", "GET", f"/projects/{pid}", params={"chat": 0})


async def execute(run: Run, text: str | None, card_id: str | None) -> None:
    pid, kind = run.pid, run.kind
    await set_busy(pid, run)
    try:
        p = await project(pid)
        if kind == "chat":
            await message(pid, "user", text or "")
            res = await run_claude(run, p, chat_prompt(p, text or "", card_id), edits=True)
            display, board, err = extract_board(res)
            if board is not None:
                await call("projects", "POST", f"/projects/{pid}/board/apply", json=board)
            if err:
                display = (display + "\n\n" if display else "") + "⚠ Не смог разобрать JSON архитектуры: " + err
            await message(pid, "assistant", display or "(пустой ответ)", {"boardChanged": True} if board is not None else None)
            await commit(pid, f"{'Архитектура' if board is not None else 'Claude'}: {short(text)}\n\n{display[:1500]}")
        elif kind == "spec":
            await message(pid, "user", "📄 Составь полное ТЗ")
            md = await run_claude(run, p, spec_prompt(p), edits=False)
            md = md.strip()
            if md.startswith("```"):
                md = md.split("\n", 1)[1] if "\n" in md else md
                md = md[: md.rfind("```")] if md.rstrip().endswith("```") else md
            spec = Path(p["workDir"]) / "SPEC.md"
            spec.write_text(md, encoding="utf-8")
            copy = SPECS / f"{stamp()}-{pid}.md"
            copy.write_text(md, encoding="utf-8")
            await call("projects", "POST", f"/projects/{pid}/touch")
            await commit(pid, "ТЗ: SPEC.md обновлён")
            await message(pid, "assistant", f"📄 ТЗ готово ({len(md)} символов) и сохранено:\n{spec}\nКопия: specs/{copy.name}", {"spec": True})
        elif kind == "implement":
            await message(pid, "user", "🤖 Реализуй проект по SPEC.md")
            await commit(pid, "Перед реализацией (автосохранение)")
            try:
                res = await run_claude(run, p, implement_prompt(p), edits=True)
            except ClaudeError as e:
                await commit(pid, "Реализация прервана: " + short(str(e)))
                raise
            await message(pid, "assistant", res or "✅ Готово")
            await commit(pid, f"Реализация: {short(res.splitlines()[0] if res else '') or 'код от Claude'}\n\n{res[:1500]}")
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
    kind: str  # chat | spec | implement
    text: str | None = None
    cardId: str | None = None


TITLES = {"chat": "Claude отвечает", "spec": "Пишу ТЗ", "implement": "Пишу код"}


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
    if b.kind == "spec" and not p["board"]["cards"]:
        raise AppError(400, "Архитектуры пока нет — сначала расскажи идею")
    if b.kind == "implement" and not p.get("hasSpec"):
        raise AppError(400, "Сначала сформируй ТЗ (SPEC.md)")
    run = Run(b.pid, b.kind, TITLES[b.kind])
    running[b.pid] = run
    t = asyncio.create_task(execute(run, b.text, b.cardId))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"ok": True, "busy": run.info()}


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
