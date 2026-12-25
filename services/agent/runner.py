"""Запуск Claude Code (claude -p --output-format stream-json) с трансляцией каждого шага в шину.

Процесс читается в отдельном потоке (subprocess.Popen), поэтому работает при любом цикле событий
asyncio на Windows (Selector или Proactor)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from shared.client import activity, call, publish
from . import economy as EC
from . import knowledge as K
from shared import models as MD
from shared.config import CHAN_RESET_TOKENS, CLAUDE_CMD, CLAUDE_EXTRA, FULL_ACCESS, HOME, IS_WIN, LOGS, SESSION_RESET_TOKENS
from shared.util import stamp
from shared.winpath import claude_exe

LEAD = "Follow the task given on stdin exactly."
# A tool result is paid for again on every later turn of the run. Claude Code's Bash output limit is 30000 characters by default: long logs and test output are cut to the useful part.
ECON_ENV = {"BASH_MAX_OUTPUT_LENGTH": "10000"}
# Prompt-cache lifetime (Claude Code >= 2.1.242: CLAUDE_CODE_PROMPT_CACHE_TTL). A 1-hour cache costs MORE to write (2x the input price instead of 1.25x) and only pays off when the same
# session is used again after more than 5 minutes: the resumed chats (architecture, DevOps, Tests) and runs that wait on long builds. A one-shot run (write tests, fix tests, analyze)
# is never read again after it ends, so it gets the cheap 5-minute cache. IMMERSA_CACHE_TTL=1h|5m forces one value for everything.
LONG_WAIT_KINDS = {"oracle", "docker", "deploy", "local", "cloud", "test", "suite"}


# --- a lean Claude process: no foreign MCP servers / plugins / user settings, only the built-in tools that are needed, a system prompt that is the same for every run (so runs can share one cache) ---
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FLAGS: set[str] | None = None
LEAN_OFF = False  # set when this Claude Code refused a lean flag: the run is repeated without them and they stay off


def probe_flags(exe: str) -> set[str]:
    """Which of the lean flags this Claude Code knows (one `--help` call per Immersa start; an old version simply gets fewer flags)."""
    global _FLAGS
    if _FLAGS is None:
        try:
            out = subprocess.run([exe, "--help"], capture_output=True, timeout=25, creationflags=NOWIN).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            out = ""
        _FLAGS = {f for f in ("--strict-mcp-config", "--setting-sources", "--tools", "--exclude-dynamic-system-prompt-sections") if f in out}
    return _FLAGS


_VERSION: dict[str, str] = {}


def claude_version(exe: str) -> str:
    """“2.1.354”, or "" when Claude Code does not answer. Asked once."""
    if exe not in _VERSION:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            m = re.search(r"\d+\.\d+\.\d+", r.stdout.decode("utf-8", "replace"))
            _VERSION[exe] = m.group(0) if m else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    return _VERSION[exe]


def builtin_tools(edits, tools: list[str] | None) -> list[str]:
    """The built-in tools a run can use. Every tool that is not listed is also left out of the request (its description is paid for on every run)."""
    if tools is not None:
        names = list(dict.fromkeys(t.split("(")[0] for t in tools))
        if any(t.startswith("Edit(") for t in tools):  # the right to write in one folder covers every tool that writes files, but the tools themselves must be there too: without Write no new file can be made
            names += [n for n in ("Write", "MultiEdit") if n not in names]
    elif edits is True or edits == "edit":
        names = ["Read", "Glob", "Grep", "LS", "Edit", "Write", "MultiEdit", "Bash", "TodoWrite", "WebSearch", "WebFetch"]
    elif edits == "read":
        names = ["Read", "Glob", "Grep", "LS", "WebSearch", "WebFetch"]
    else:
        return []
    if IS_WIN and "Bash" in names:
        names.append("PowerShell")
    return names


def lean_args(edits, tools: list[str] | None, exe: str) -> list[str]:
    if LEAN_OFF or os.getenv("IMMERSA_LEAN", "1").strip().lower() in ("0", "false", "no"):
        return []
    fl = probe_flags(exe)
    a: list[str] = []
    if "--strict-mcp-config" in fl:
        a.append("--strict-mcp-config")  # without --mcp-config: none of the user's MCP servers (Telegram, CRM...) is loaded into an Immersa run
    if "--setting-sources" in fl:
        a += ["--setting-sources", "project,local"]  # the project's own settings and CLAUDE.md stay; the user's global plugins, skills, hooks and instructions do not
    if "--exclude-dynamic-system-prompt-sections" in fl:
        a.append("--exclude-dynamic-system-prompt-sections")  # machine/folder details move out of the system prompt: identical prefix = shared cache
    names = builtin_tools(edits, tools) if "--tools" in fl else []
    if names:
        a += ["--tools", ",".join(names)]
    return a


def cache_ttl(kind: str, session: bool) -> str:
    forced = os.getenv("IMMERSA_CACHE_TTL", "").strip().lower()
    if forced in ("1h", "5m"):
        return forced
    return "1h" if (session or kind in LONG_WAIT_KINDS) else "5m"

import contextvars

# The chats of a project: "arch" (architecture, code, plans), "devops" (deploy, servers, secrets), "tests". Every message and every Claude session belongs to one.
CH = contextvars.ContextVar("immersa_chat_channel", default="arch")
CHANNELS = ("arch", "devops", "tests")
_CH_OF = {"docker": "devops", "deploy": "devops", "oracle": "devops", "cloud": "devops", "devops": "devops", "test": "devops",
          "tests": "tests", "suite": "tests", "fixtests": "tests", "moretests": "tests"}  # code tests (codetests*) belong to the project chat: they are about the code itself


def chan_of(kind: str) -> str:
    return _CH_OF.get(kind, "arch")


@dataclass
class Run:
    pid: str
    kind: str
    title: str
    started: float = field(default_factory=time.time)
    proc: subprocess.Popen | None = None
    stopped: bool = False
    task: object = None
    subs: list = field(default_factory=list)  # процессы инструмента immersa-devops — «Стоп» убивает и их  # asyncio-задача запуска — чтобы «Стоп» работал и без процесса Claude
    server_ok: bool = True  # False → a chat task: only code changes, the server is not touched
    ch: str = ""  # the chat the run belongs to (typed messages: devops / tests)
    usage: dict = field(default_factory=dict)  # модель, токены и стоимость последнего запуска
    budget_hit: bool = False  # stopped because the run reached its cost cap (economy.BUDGETS)

    def info(self) -> dict:
        return {"kind": self.kind, "title": self.title, "startedAt": int(self.started * 1000), "ch": self.ch or chan_of(self.kind)}


running: dict[str, Run] = {}


class ClaudeError(Exception):
    pass


READ_TOOLS = "Read,Glob,Grep,LS,WebSearch,WebFetch,TodoWrite,Task"
WRITE_TOOLS = "Edit,Write,MultiEdit,NotebookEdit,Bash,KillShell"
DENY_ALWAYS = ["Bash(rm -rf /*)", "Bash(rm -rf ~*)", "Bash(rm -rf C:*)", "Bash(format *)", "Bash(shutdown *)", "Bash(del /s *)", "Bash(rd /s *)", "Bash(git push --force*)"]  # refused, never asked


def perm_args(mode, tools: list[str] | None = None) -> list[str]:
    if tools is not None:  # точный список разрешённых инструментов (DevOps): всё остальное запрещено без вопросов к пользователю
        return ["--permission-mode", "default", "--allowedTools", ",".join(tools),
                "--disallowedTools", ",".join(["NotebookEdit", "KillShell", *DENY_ALWAYS])]
    """mode: "edit" — может менять файлы; "read" — только чтение и веб-поиск (план, анализ, цены, импорт)."""
    if mode is True:
        mode = "edit"
    if mode == "none":  # pure text in → text out: nothing to explore, nothing to wait for
        return ["--permission-mode", "default", "--disallowedTools", "Read,Glob,Grep,LS,WebSearch,WebFetch,Task,Edit,Write,MultiEdit,NotebookEdit,Bash,KillShell"]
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


def _think(edits: str, level: str | None) -> dict:
    cap = EC.thinking_cap(edits, level)
    return {"MAX_THINKING_TOKENS": cap} if cap else {}


_AUTH_MARKS = ("failed to authenticate", "oauth session expired", "could not be refreshed", "please run /login", "invalid api key", "authentication_error",
               "not logged in", "credit balance is too low")
_login_at = 0.0


def is_auth_error(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in _AUTH_MARKS)


def open_claude_login() -> bool:
    """Opens a console window with the Claude sign-in (the browser opens; the user taps Allow). At most once per 2 minutes."""
    global _login_at
    if time.time() - _login_at < 120:
        return False
    _login_at = time.time()
    exe = claude_exe(CLAUDE_CMD)
    cmd = subprocess.list2cmdline([exe, "auth", "login"])
    try:
        if IS_WIN:
            subprocess.Popen(f'start "Claude sign-in" cmd /k {cmd}', shell=True)
        else:
            subprocess.Popen(["sh", "-c", cmd])
        return True
    except OSError:
        return False



async def run_claude(run: Run, project: dict, prompt: str, edits="read", *, model: str | None = None, session: bool = True,
                     cwd: str | None = None, tools: list[str] | None = None, env: dict | None = None, level: str | None = None,
                     add_dirs: list[str] | None = None, max_turns: int | None = None, chan: str | None = None, _retried: bool = False) -> str:
    """model — псевдоним модели Claude Code (sonnet/opus/haiku; пусто — модель по умолчанию).
    session=False — отдельная короткая сессия (задачам «на чтение» не нужна вся переписка: в разы меньше токенов)."""
    pid, kind, title = run.pid, run.kind, run.title
    if (project.get("meta") or {}).get("compiled"):  # a compiled program: reading plus the immersa-re command
        from .rev import claude as RC
        env = {**RC.env(project), **(env or {})}
        if edits in ("read", "change") and tools is None:
            tools, add_dirs = RC.CHANGE_TOOLS if edits == "change" else RC.TOOLS, [*(add_dirs or []), *RC.dirs(project)]
    if not _retried:  # a retry already has its model
        model = MD.pick(model)
    t0 = time.time() * 1000  # when this run started: files changed after it are what the run did (see knowledge.py)
    cwd = cwd or project["workDir"]
    if not Path(cwd).exists():
        raise ClaudeError(f"Project folder not found: {cwd}. If you moved it, choose the new location in ⚙ on the PC.")
    exe = claude_exe(CLAUDE_CMD)
    lean = await asyncio.to_thread(lean_args, edits, tools, exe)
    sid0 = ((project.get("meta") or {}).get("sessions") or {}).get(chan) if chan else project.get("sessionId")  # each chat has its own Claude session
    args = [exe, "-p", LEAD, "--output-format", "stream-json", "--verbose",
            *(["--resume", sid0] if session and sid0 else []),
            *perm_args(edits, tools), *lean, *(x for d_ in (add_dirs or []) for x in ("--add-dir", d_)), *(["--model", model] if model else []), *(["--max-turns", str(max_turns)] if max_turns else []), *CLAUDE_EXTRA]
    log = open(LOGS / f"{stamp()}-{pid}-{kind}.log", "a", encoding="utf-8")
    if not _retried:
        await activity(pid, kind, "start", f"▶ {title}")

    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    try:
        proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8", **ECON_ENV, "CLAUDE_CODE_PROMPT_CACHE_TTL": cache_ttl(kind, bool(session)), **_think(edits, level), **(env or {})},
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        log.close()
        await activity(pid, kind, "error", f"Could not start Claude Code ({exe}): {e}. Is it installed? Open a terminal, run `claude --version`, and if it works there, restart Immersa.")
        raise ClaudeError("Claude Code did not start: " + str(e))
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
    is_err = no_session = bad_model = False
    session_saved = sid0
    open_streams = 2

    async def act(k: str, t: str):
        if len(t) > 3000:
            t = t[:3000] + " …"
        log.write(f"[{time.strftime('%H:%M:%S')}] {k}: {t}\n")
        await activity(pid, kind, k, t)

    try:
        tool = {"name": "", "t": 0.0, "n": 0}
        while open_streams:
            try:
                tag, line = await asyncio.wait_for(q.get(), 20)
            except asyncio.TimeoutError:  # долгий шаг: пишем в живой ленте, что он ещё идёт (а не «зависло молча»)
                waited = time.time() - tool["t"]
                if tool["name"] and waited >= 40:
                    hint = " — looks stuck; press Stop and ask again" if waited >= 150 and tool["name"] == "Bash" else ""
                    await act("info", f"{tool['name']} is still running ({int(waited)} s){hint}")
                continue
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
            if session and sid and sid != session_saved:
                session_saved = sid
                if chan:
                    ss = {**(((project.get("meta") or {}).get("sessions")) or {}), chan: sid}
                    await call("projects", "PUT", f"/projects/{pid}/meta/sessions", json=ss)
                    project = {**project, "meta": {**(project.get("meta") or {}), "sessions": ss}}
                else:
                    await call("projects", "PATCH", f"/projects/{pid}", json={"sessionId": sid})
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                run.usage["model"] = ev.get("model", "")
                await act("info", f"Claude connected · {ev.get('model', '')}")
            elif t == "assistant":
                mu = (ev.get("message") or {}).get("usage") or {}  # ONE turn: the real size of the conversation (the result's usage is the sum over all turns)
                if mu:
                    EC.count_turn(run.usage, mu, (ev.get("message") or {}).get("id"))
                    run.usage["ctx"] = sum(int(mu.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                for c in (ev.get("message") or {}).get("content") or []:
                    ct = c.get("type")
                    if ct == "text" and c.get("text", "").strip():
                        txt = c["text"].strip()
                        if "```stack-json" in txt:
                            txt = txt.split("```stack-json")[0].strip() + "\n[architecture update]"
                        await act("text", txt)
                    elif ct == "tool_use":
                        tool.update(name=c.get("name") or "tool", t=time.time())
                        await act("tool", describe_tool(c, cwd)[:300])
                    elif ct == "thinking":
                        await act("think", "thinking…")
            elif t == "user":
                tool["name"] = ""
                for c in (ev.get("message") or {}).get("content") or []:
                    if c.get("type") == "tool_result" and c.get("is_error"):
                        await act("error", "tool: " + _text(c.get("content"))[:300])
            elif t == "result":
                result = ev.get("result") if isinstance(ev.get("result"), str) else ""
                is_err = bool(ev.get("is_error")) or (ev.get("subtype") not in (None, "success"))
                u = ev.get("usage") or {}
                ctx = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                run.usage.update({"in": ctx, "out": int(u.get("output_tokens") or 0), "cost": ev.get("total_cost_usd"),
                                  "cache_read": int(u.get("cache_read_input_tokens") or 0), "cache_write": int(u.get("cache_creation_input_tokens") or 0),
                                  "cache_1h": int((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0),
                                  "cache_5m": int((u.get("cache_creation") or {}).get("ephemeral_5m_input_tokens") or 0)})
                if is_err and "no conversation found" in result.lower():
                    no_session = True
                elif is_err and model and ("model" in result.lower() and ("not" in result.lower() or "invalid" in result.lower())):
                    bad_model = True
                elif is_err:
                    await act("error", f"Error — {ev.get('subtype') or 'error'}: {result[:300]}")
                    if is_auth_error(result) and await asyncio.to_thread(open_claude_login):
                        await act("info", "Claude is signed out — the sign-in window is open. Finish it in the browser, then ask again.")
                else:
                    await act("done", f"✓ {title} — {round((ev.get('duration_ms') or 0) / 1000)} s")
        code = await asyncio.to_thread(proc.wait)
    finally:
        log.close()

    if no_session and not _retried:
        if chan:
            ss = {k: v for k, v in (((project.get("meta") or {}).get("sessions")) or {}).items() if k != chan}
            await call("projects", "PUT", f"/projects/{pid}/meta/sessions", json=ss or None)
            project = {**project, "meta": {**(project.get("meta") or {}), "sessions": ss}}
        else:
            await call("projects", "PATCH", f"/projects/{pid}", json={"clearSession": True})
            project = {**project, "sessionId": None}
        await activity(pid, kind, "info", "previous session not found — starting a new one")
        return await run_claude(run, project, prompt, edits, model=model, session=session, cwd=cwd, tools=tools, env=env, level=level, add_dirs=add_dirs, max_turns=max_turns, chan=chan, _retried=True)
    if bad_model and not _retried:  # модель недоступна на этом тарифе — повторяем с моделью по умолчанию
        await activity(pid, kind, "info", f"model “{model}” is unavailable (not in your plan, or Claude Code is too old: run `claude update`) — using the default model")
        return await run_claude(run, project, prompt, edits, model=None, session=session, cwd=cwd, tools=tools, env=env, level=level, add_dirs=add_dirs, max_turns=max_turns, chan=chan, _retried=True)
    EC.record(pid, kind, run.usage)  # token meter
    # сколько контекста занято (индикатор в чате) и, если переписка разрослась, — сжатие в выжимку и новая сессия
    ctx_now = run.usage.get("ctx") or run.usage.get("in", 0)
    if session and chan and ctx_now > CHAN_RESET_TOKENS and not run.stopped:
        # DevOps / Tests chats never compacted: every message re-read the whole history (200k+ tokens for one short answer).
        # Cheap reset: forget the session, the next message starts fresh with the last few messages of this chat.
        ss = {k: v for k, v in (((project.get("meta") or {}).get("sessions")) or {}).items() if k != chan}
        try:
            await call("projects", "PUT", f"/projects/{pid}/meta/sessions", json=ss or None)
        except Exception:
            pass
    if session and not chan and ctx_now:
        await set_ctx(pid, ctx_now)
    if session and not chan and session_saved and ctx_now > SESSION_RESET_TOKENS and not run.stopped:
        await compact_session(run, project, session_saved, model, cwd)
    if code == 0 and not is_err and result is not None:
        if (edits is True or edits == "edit") and cwd == project.get("workDir"):
            await asyncio.to_thread(K.learn, cwd, kind, t0, result)  # remembered for the next run: it will not have to explore again
        return result
    if is_err:
        raise ClaudeError(str(result or "error")[:300])
    global LEAN_OFF
    if lean and code != 0 and result is None and not run.usage.get("turns") and not run.stopped and not run.budget_hit:
        LEAN_OFF = True  # this Claude Code refused one of the lean flags: repeat the run the plain way, once, and keep them off
        await activity(pid, kind, "info", "this Claude Code version does not accept the lean start options — continuing without them")
        return await run_claude(run, project, prompt, edits, model=model, session=session, cwd=cwd, tools=tools, env=env, level=level, add_dirs=add_dirs, max_turns=max_turns, chan=chan, _retried=_retried)
    if result is None:
        raise ClaudeError(f"Claude exited (code {code}) without a reply" + (" — stopped" if run.stopped else " — are you signed in to Claude Code?"))
    raise ClaudeError(f"Claude exited with code {code}")


COMPACT_PROMPT = """Write a HANDOFF SUMMARY of this entire conversation so a brand-new session can continue seamlessly without the history.
Include, tersely and concretely (max ~800 words, plain text, no preamble):
- the product goal and the user's stated preferences / conventions (quote the user's exact wording for anything he insisted on);
- decisions already made (stack, architecture, deploy target) and why;
- what has been built or changed so far: exact file paths, modules, endpoints, env variable names;
- anything tried that did NOT work, so it is not repeated;
- known problems, open questions and the next steps.
Reply with the summary only."""


async def set_ctx(pid: str, tokens: int, compacting: bool = False, step: str = "") -> None:
    try:
        await call("projects", "PUT", f"/projects/{pid}/meta/ctx", json={"tokens": int(tokens), "limit": SESSION_RESET_TOKENS,
                                                                        "compacting": compacting, "step": step, "ts": int(time.time() * 1000)})
    except Exception:  # an indicator must never break a run
        pass


async def compact_session(run: Run, project: dict, sid: str, model: str | None, cwd: str) -> None:
    """Просим ту же сессию написать выжимку (она хранится в проекте и подставляется в начало новой сессии), затем сбрасываем сессию."""
    pid, kind = run.pid, run.kind
    before = run.usage.get("ctx") or run.usage.get("in", 0)
    await activity(pid, kind, "info", f"context is {before // 1000}k tokens — compacting the conversation…")
    run.title = "Compacting the conversation"
    await set_busy(pid, run)
    await set_ctx(pid, before, True, "Summarizing…")
    summary = ""
    try:
        exe = claude_exe(CLAUDE_CMD)
        args = [exe, "-p", LEAD, "--resume", sid, "--output-format", "json", "--permission-mode", "default",
                "--allowedTools", "Read", "--disallowedTools", WRITE_TOOLS, *(["--model", model] if model else []), *CLAUDE_EXTRA]
        r = await asyncio.to_thread(lambda: subprocess.run(
            args, input=COMPACT_PROMPT.encode("utf-8"), capture_output=True, cwd=cwd, timeout=240,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        data = json.loads(r.stdout.decode("utf-8", "replace") or "null")
        if isinstance(data, list):
            data = next((x for x in reversed(data) if isinstance(x, dict) and x.get("type") == "result"), {})
        if isinstance(data, dict) and not data.get("is_error") and isinstance(data.get("result"), str):
            summary = data["result"].strip()
    except Exception as e:
        await activity(pid, kind, "info", f"could not write a summary ({str(e)[:120]}) — starting a fresh session with the recent chat")
    if summary:
        await set_ctx(pid, before, True, "Saving…")
        await call("projects", "PUT", f"/projects/{pid}/meta/summary", json={"text": summary[:6000], "ts": int(time.time() * 1000)})
    await call("projects", "PATCH", f"/projects/{pid}", json={"clearSession": True})
    await set_ctx(pid, 0, False, "")
    note = (f"Conversation compacted ({before // 1000}k tokens → short summary). I keep working from the summary." if summary
            else f"Conversation was long ({before // 1000}k tokens) — continuing in a fresh session.")
    await call("projects", "POST", f"/projects/{pid}/messages", json={"role": "system", "text": note})
    await activity(pid, kind, "info", note)


async def ask_readonly(prompt: str, cwd: str, model: str | None = None, timeout: int = 300) -> str:
    """One short read-only question to Claude Code about the project's code (Read/Grep/Glob only, no chat session, nothing is written)."""
    if not Path(cwd).is_dir():
        raise ClaudeError(f"Project folder not found: {cwd}")
    exe = claude_exe(CLAUDE_CMD)
    args = [exe, "-p", LEAD, "--output-format", "json", "--permission-mode", "default",
            "--allowedTools", "Read,Grep,Glob", "--disallowedTools", WRITE_TOOLS, *(["--model", model] if (model := MD.pick(model)) else []), *CLAUDE_EXTRA]
    try:
        r = await asyncio.to_thread(lambda: subprocess.run(
            args, input=prompt.encode("utf-8"), capture_output=True, cwd=cwd, timeout=timeout,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ClaudeError(f"Claude Code did not answer: {str(e)[:150]}")
    data = json.loads(r.stdout.decode("utf-8", "replace") or "null")
    if isinstance(data, list):
        data = next((x for x in reversed(data) if isinstance(x, dict) and x.get("type") == "result"), {})
    if not isinstance(data, dict) or data.get("is_error") or not isinstance(data.get("result"), str):
        raise ClaudeError("Claude Code returned no answer")
    return data["result"]


async def set_busy(pid: str, run: Run | None) -> None:
    await publish({"type": "busy", "pid": pid, "busy": run.info() if run else None})
    await publish({"type": "projects"})
