"""Запуск Claude Code (claude -p --output-format stream-json) с трансляцией каждого шага в шину.

Процесс читается в отдельном потоке (subprocess.Popen), поэтому работает при любом цикле событий
asyncio на Windows (Selector или Proactor)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from shared.client import activity, call, publish
from shared.config import CLAUDE_CMD, CLAUDE_EXTRA, CLAUDE_MODEL, FULL_ACCESS, HOME, IS_WIN, LOGS
from shared.util import stamp

LEAD = "Follow the task given on stdin exactly."


@dataclass
class Run:
    pid: str
    kind: str
    title: str
    started: float = field(default_factory=time.time)
    proc: subprocess.Popen | None = None
    stopped: bool = False

    def info(self) -> dict:
        return {"kind": self.kind, "title": self.title, "startedAt": int(self.started * 1000)}


running: dict[str, Run] = {}


class ClaudeError(Exception):
    pass


READ_TOOLS = "Read,Glob,Grep,LS,WebSearch,WebFetch,TodoWrite,Task"
WRITE_TOOLS = "Edit,Write,MultiEdit,NotebookEdit,Bash,KillShell"


def perm_args(mode) -> list[str]:
    """mode: "edit" — может менять файлы; "read" — только чтение и веб-поиск (план, анализ, цены, импорт)."""
    if mode is True:
        mode = "edit"
    if mode == "edit":
        if FULL_ACCESS:
            return ["--permission-mode", "bypassPermissions", "--add-dir", str(HOME)]
        return ["--permission-mode", "acceptEdits"]
    extra = ["--add-dir", str(HOME)] if FULL_ACCESS else []
    return ["--permission-mode", "default", *extra, "--allowedTools", READ_TOOLS, "--disallowedTools", WRITE_TOOLS]


def describe_tool(t: dict, cwd: str) -> str:
    i = t.get("input") or {}
    arg = next((i[k] for k in ("file_path", "path", "notebook_path", "command", "pattern", "url", "query", "description", "prompt") if i.get(k)), "")
    arg = " ".join(str(arg).replace(cwd, ".").split())
    return f"{t.get('name', '?')} {arg}".strip()


def _text(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/pid", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()


async def run_claude(run: Run, project: dict, prompt: str, edits="read", _retried: bool = False) -> str:
    pid, kind, title = run.pid, run.kind, run.title
    cwd = project["workDir"]
    if not Path(cwd).exists():
        raise ClaudeError(f"Папка проекта не найдена: {cwd}. Если ты её перенёс — выбери на ПК в ⚙ папку, куда перенёс.")
    exe = shutil.which(CLAUDE_CMD) or CLAUDE_CMD
    args = [exe, "-p", LEAD, "--output-format", "stream-json", "--verbose",
            *(["--resume", project["sessionId"]] if project.get("sessionId") else []),
            *perm_args(edits), *(["--model", CLAUDE_MODEL] if CLAUDE_MODEL else []), *CLAUDE_EXTRA]
    log = open(LOGS / f"{stamp()}-{pid}-{kind}.log", "a", encoding="utf-8")
    if not _retried:
        await activity(pid, kind, "start", f"▶ {title}")

    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    try:
        proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        log.close()
        await activity(pid, kind, "error", f"Не удалось запустить «{CLAUDE_CMD}»: {e}. Установлен ли Claude Code и выполнен ли вход?")
        raise ClaudeError("Claude Code не запустился: " + str(e))
    run.proc = proc

    def pump(stream, tag):
        for raw in iter(stream.readline, b""):
            loop.call_soon_threadsafe(q.put_nowait, (tag, raw.decode("utf-8", "replace").rstrip("\r\n")))
        loop.call_soon_threadsafe(q.put_nowait, (tag, None))

    def feed():
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass

    for target, a in ((pump, (proc.stdout, "out")), (pump, (proc.stderr, "err")), (feed, ())):
        threading.Thread(target=target, args=a, daemon=True).start()

    result: str | None = None
    is_err = no_session = False
    session_saved = project.get("sessionId")
    open_streams = 2

    async def act(k: str, t: str):
        if len(t) > 3000:
            t = t[:3000] + " …"
        log.write(f"[{time.strftime('%H:%M:%S')}] {k}: {t}\n")
        await activity(pid, kind, k, t)

    try:
        while open_streams:
            tag, line = await q.get()
            if line is None:
                open_streams -= 1
                continue
            if not line.strip():
                continue
            if tag == "err":
                if "no conversation found" in line.lower():
                    no_session = True
                else:
                    await act("error", line[:400])
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                if "no conversation found" in line.lower():
                    no_session = True
                await act("info", line[:400])
                continue
            sid = ev.get("session_id")
            if sid and sid != session_saved:
                session_saved = sid
                await call("projects", "PATCH", f"/projects/{pid}", json={"sessionId": sid})
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                await act("info", f"Claude подключён · {ev.get('model', '')}{' · полный доступ к ПК' if FULL_ACCESS else ''}")
            elif t == "assistant":
                for c in (ev.get("message") or {}).get("content") or []:
                    ct = c.get("type")
                    if ct == "text" and c.get("text", "").strip():
                        txt = c["text"].strip()
                        if "```stack-json" in txt:
                            txt = txt.split("```stack-json")[0].strip() + "\n📦 [обновление архитектуры]"
                        await act("text", txt)
                    elif ct == "tool_use":
                        await act("tool", describe_tool(c, cwd)[:300])
                    elif ct == "thinking":
                        await act("think", "думает…")
            elif t == "user":
                for c in (ev.get("message") or {}).get("content") or []:
                    if c.get("type") == "tool_result" and c.get("is_error"):
                        await act("error", "инструмент: " + _text(c.get("content"))[:300])
            elif t == "result":
                result = ev.get("result") if isinstance(ev.get("result"), str) else ""
                is_err = bool(ev.get("is_error")) or (ev.get("subtype") not in (None, "success"))
                if is_err and "no conversation found" in result.lower():
                    no_session = True
                elif is_err:
                    await act("error", f"❌ {ev.get('subtype') or 'ошибка'}: {result[:300]}")
                else:
                    await act("done", f"✅ {title} — {round((ev.get('duration_ms') or 0) / 1000)} с")
        code = await asyncio.to_thread(proc.wait)
    finally:
        log.close()

    if no_session and not _retried:
        await call("projects", "PATCH", f"/projects/{pid}", json={"clearSession": True})
        await activity(pid, kind, "info", "старая сессия не найдена — начинаю новую")
        project = {**project, "sessionId": None}
        return await run_claude(run, project, prompt, edits, _retried=True)
    if code == 0 and not is_err and result is not None:
        return result
    if is_err:
        raise ClaudeError(str(result or "ошибка")[:300])
    if result is None:
        raise ClaudeError(f"Claude завершился (код {code}) без ответа" + (" — остановлен" if run.stopped else " — выполнен ли вход в Claude Code?"))
    raise ClaudeError(f"Claude завершился с кодом {code}")


async def set_busy(pid: str, run: Run | None) -> None:
    await publish({"type": "busy", "pid": pid, "busy": run.info() if run else None})
    await publish({"type": "projects"})
