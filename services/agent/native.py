"""The main chat as a real Claude Code conversation: one live `claude` process per project.

The old chat started a new `claude -p` process for every message and rebuilt the conversation around it (plan mode, approval cards, a prompt assembled from the
database). Here the conversation is native: the process stays alive between messages, so the history, the prompt cache, the slash commands (/compact, /cost,
/context …) and the tools behave exactly as in a normal Claude Code chat. Immersa only stands around it:
  • before a message goes in, it intercepts it and adds what lives in the database: the rules + the project header + recent chat (only when the session is new),
    the architecture / logic / pricing (only when they changed since the previous message);
  • after the answer, it saves it to the chat of the project and applies stack-json / logic-json / devops-json blocks to the board;
  • the session id is saved in the project, so the same conversation continues after a restart (`--resume`); "New chat" ends it."""
from __future__ import annotations

import asyncio
import atexit
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

from shared import models as MD
from shared.client import activity, call
from shared.config import CLAUDE_CMD, CLAUDE_EXTRA, HOME, LOGS
from shared.util import stamp
from shared.winpath import claude_exe

from . import economy as EC
from . import knowledge as K
from . import runner as R

IDLE_SECONDS = int(os.getenv("NATIVE_IDLE_SECONDS", "3600"))  # a quiet process is closed after this (the conversation stays in Claude's session file)
# A live conversation reads its history from the cache for ~10% of the price, while compacting is a full extra call over the whole context: compact late.
NATIVE_RESET_TOKENS = int(os.getenv("NATIVE_RESET_TOKENS", "150000"))
NATIVE_ON = os.getenv("IMMERSA_NATIVE_CHAT", "1").strip().lower() not in ("0", "false", "no")


@dataclass
class Live:
    pid: str
    proc: subprocess.Popen
    q: asyncio.Queue
    mode: str
    sid: str = ""
    model: str = ""
    asked: str | None = None  # the model it was started with
    last: float = field(default_factory=time.time)
    log: object = None

    def alive(self) -> bool:
        return self.proc.poll() is None


SESSIONS: dict[str, Live] = {}
CHANS = ("arch", "devops", "tests")  # the three chats of a project: each one is its own live conversation


def key_of(pid: str, chan: str = "arch") -> str:
    return pid if chan in ("", "arch") else f"{pid}:{chan}"


def saved_sid(p: dict, chan: str = "arch") -> str:
    """The Claude session of a chat: the architecture chat keeps it in the project, the DevOps / Tests chats in meta.sessions."""
    if chan in ("", "arch"):
        return p.get("sessionId") or ""
    return (((p.get("meta") or {}).get("sessions")) or {}).get(chan) or ""


async def store_sid(p: dict, chan: str, sid: str | None) -> None:
    """Saves (or, with None, forgets) the Claude session of a chat, so the conversation continues after a restart."""
    pid = p["id"]
    if chan in ("", "arch"):
        await call("projects", "PATCH", f"/projects/{pid}", json={"sessionId": sid} if sid else {"clearSession": True})
        return
    ss = {k: v for k, v in (((p.get("meta") or {}).get("sessions")) or {}).items() if k != chan}
    if sid:
        ss[chan] = sid
    await call("projects", "PUT", f"/projects/{pid}/meta/sessions", json=ss or None)
    p["meta"] = {**(p.get("meta") or {}), "sessions": ss}


def close(pid: str) -> None:
    """Ends the live process of a project (New chat, a stopped run, idle). The conversation itself stays in Claude's session file."""
    lv = SESSIONS.pop(pid, None)
    if not lv:
        return
    try:
        lv.proc.stdin.close()
    except OSError:
        pass
    R.kill_tree(lv.proc)
    try:
        lv.log and lv.log.close()
    except OSError:
        pass


def close_all() -> None:
    for pid in list(SESSIONS):
        close(pid)


atexit.register(close_all)  # Immersa quits: no orphan Claude processes


def reap(now: float | None = None) -> list[str]:
    now = now or time.time()
    gone = [pid for pid, lv in SESSIONS.items() if not lv.alive() or now - lv.last > IDLE_SECONDS]
    for pid in gone:
        close(pid)
    return gone


def user_line(text: str) -> bytes:
    return (json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}, ensure_ascii=False) + "\n").encode("utf-8")


RESUMED = ("[Immersa: this conversation was restarted after an interruption or a restart of the program. Files may have changed on disk since you last read them, "
           "also by your own earlier edits: Read a file again before you Edit it, and do not assume an earlier edit was or was not applied - check.]")


def perms(mode: str, tools: list[str] | None = None) -> list[str]:
    """Permissions of the native chat. It is the user's own conversation on his own computer and nobody can answer a question in a background process, so everything
    is allowed (a command that "needs approval" would only fail). A read-only (imported) project keeps its read-only tools."""
    if tools is not None:  # the DevOps / Tests chats: exactly the tools of their folder (shell, edit, web), nothing else
        return R.perm_args("edit", tools)
    if mode == "read":
        return R.perm_args("read")
    return ["--permission-mode", "bypassPermissions", "--add-dir", str(HOME)]


def outgoing(text: str, *, fresh: bool, rules: str, world: str, recent: str, hint: str = "", knowledge: str = "", resumed: bool = False) -> str:
    """What is really sent. A slash command goes through untouched (it is Claude Code's own); anything else gets the database context in front."""
    if text.lstrip().startswith("/"):
        return text.strip()
    head = [RESUMED] if resumed else []
    if fresh and rules:
        head.append(rules)
    if fresh and knowledge:  # what earlier work already did (a running conversation remembers it by itself)
        head.append(knowledge.strip())
    if world:
        head.append(world)
    if recent:
        head.append(recent.strip())
    if hint:  # the files / symbols / passages that matter for THIS message: Claude goes straight there instead of searching
        head.append(hint.strip())
    return ("\n\n".join(head) + "\n\nUser message:\n" if head else "") + text


def spawn(p: dict, mode: str, model: str | None, loop: asyncio.AbstractEventLoop, *, chan: str = "arch", cwd: str | None = None,
          tools: list[str] | None = None, env: dict | None = None, add_dirs: list[str] | None = None) -> Live:
    exe = claude_exe(CLAUDE_CMD)
    sid = saved_sid(p, chan)
    args = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            *(["--resume", sid] if sid else []), *perms(mode, tools), *R.lean_args(mode, tools, exe), *(x for d_ in (add_dirs or []) for x in ("--add-dir", d_)),
            *(["--model", model] if model else []), *CLAUDE_EXTRA]
    proc = subprocess.Popen(args, cwd=cwd or p["workDir"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8", **R.ECON_ENV, "CLAUDE_CODE_PROMPT_CACHE_TTL": R.cache_ttl("chat", True),
                                 **({"MAX_THINKING_TOKENS": cap} if (cap := EC.thinking_cap(mode, "medium")) else {}), **(env or {})}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    q: asyncio.Queue = asyncio.Queue()

    def pump(stream, tag):
        try:
            for raw in iter(stream.readline, b""):
                loop.call_soon_threadsafe(q.put_nowait, (tag, raw.decode("utf-8", "replace").rstrip("\r\n")))
            loop.call_soon_threadsafe(q.put_nowait, (tag, None))
        except RuntimeError:  # Immersa is shutting down: the loop is closed, nobody is listening any more
            pass
    for s, tag in ((proc.stdout, "out"), (proc.stderr, "err")):
        threading.Thread(target=pump, args=(s, tag), daemon=True).start()
    return Live(p["id"], proc, q, mode, sid or "", log=open(LOGS / f"{stamp()}-{p['id']}{'' if chan in ('', 'arch') else '-' + chan}-native.log", "a", encoding="utf-8"))


async def ask(run: R.Run, p: dict, text: str, *, rules: str, world: str, recent: str, hint: str = "", knowledge: str = "", model: str | None = None,
              chan: str = "arch", cwd: str | None = None, tools: list[str] | None = None, env: dict | None = None, add_dirs: list[str] | None = None) -> str:
    """Sends one message into the live conversation of a chat of the project and returns the final answer.
    chan: arch (the main chat) / devops / tests — each is its own conversation; the last two work in their own folder with their own tools."""
    pid = run.pid
    key = key_of(pid, chan)
    arch = chan in ("", "arch")
    mode = "read" if arch and (p.get("meta") or {}).get("readonly") else "edit"
    saved = saved_sid(p, chan)
    reap()
    if arch and (p.get("meta") or {}).get("compiled"):  # a compiled program: reading plus the immersa-re command
        from .rev import claude as RC
        env = {**RC.env(p), **(env or {})}
        if mode == "read" and tools is None:
            tools, add_dirs = RC.CHANGE_TOOLS, RC.dirs(p)  # he may write in changes/ only
    model = MD.pick(model)
    lv = SESSIONS.get(key)
    if lv and (not lv.alive() or lv.mode != mode or lv.asked != model or (lv.sid and saved != lv.sid)):
        close(key)  # the process died, the access or the model changed, or the chat was reset ("New chat" / compacted): a new conversation
        lv = None
    fresh = lv is None and not saved
    resumed = lv is None and bool(saved)  # a conversation continued in a new process: Claude's memory of which files it read is gone
    if lv is None:
        try:
            lv = spawn(p, mode, model, asyncio.get_running_loop(), chan=chan, cwd=cwd, tools=tools, env=env, add_dirs=add_dirs)
        except OSError as e:
            await activity(pid, run.kind, "error", f"Could not start Claude Code: {e}. Is it installed? Run `claude --version` in a terminal.")
            raise R.ClaudeError("Claude Code did not start: " + str(e))
        lv.asked = model
        SESSIONS[key] = lv
        await activity(pid, run.kind, "info", "native chat: " + ("continuing the saved conversation" if saved else "a new conversation") + " · no cost limit")
    run.proc = lv.proc
    while not lv.q.empty():  # nothing from an earlier answer may leak into this one
        lv.q.get_nowait()
    try:
        lv.proc.stdin.write(user_line(outgoing(text, fresh=fresh, rules=rules, world=world, recent=recent, hint=hint, knowledge=knowledge, resumed=resumed)))
        lv.proc.stdin.flush()
    except OSError:
        close(key)
        raise R.ClaudeError("Claude Code is not running — send the message again")
    lv.last = time.time()
    t0 = time.time() * 1000  # files changed after this are what the answer did (knowledge.py)
    run.usage.setdefault("model", lv.model)

    async def act(k: str, t: str):
        t = t if len(t) <= 3000 else t[:3000] + " …"
        if not lv.log.closed:  # the process may be closed (stop, cost cap) while its last lines are still being read
            lv.log.write(f"[{time.strftime('%H:%M:%S')}] {k}: {t}\n")
            lv.log.flush()
        await activity(pid, run.kind, k, t)
    await act("start", "▶ " + run.title)
    tool = {"name": "", "t": 0.0}
    result, is_err = None, False
    while result is None:
        try:
            tag, line = await asyncio.wait_for(lv.q.get(), 20)
        except asyncio.TimeoutError:
            waited = time.time() - tool["t"]
            if tool["name"] and waited >= 40:
                await act("info", f"{tool['name']} is still running ({int(waited)} s)")
            continue
        if line is None:  # the stream ended: the process died or was stopped
            if tag == "out":
                close(key)
                raise R.ClaudeError("Stopped" if run.stopped else "Claude Code stopped unexpectedly — send the message again (the conversation is kept)")
            continue
        if not line.strip():
            continue
        if tag == "err":
            if "no conversation found" in line.lower():
                await store_sid(p, chan, None)
                close(key)
                raise R.ClaudeError("The saved conversation was not found — a new one starts with your next message")
            await act("error", line[:400])
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            await act("info", line[:400])
            continue
        sid = ev.get("session_id")
        if sid and sid != lv.sid:
            lv.sid = sid
            await store_sid(p, chan, sid)
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            lv.model = ev.get("model", "")  # the live process says it once, at its start: remembered for every later message
            run.usage["model"] = lv.model
        elif t == "assistant":
            mu = (ev.get("message") or {}).get("usage") or {}  # ONE turn: the real size of the conversation (the result's usage is the sum over every turn of the answer)
            if mu:
                run.usage["ctx"] = sum(int(mu.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                EC.count_turn(run.usage, mu, (ev.get("message") or {}).get("id"))
            for c in (ev.get("message") or {}).get("content") or []:
                ct = c.get("type")
                if ct == "text" and c.get("text", "").strip():
                    txt = c["text"].strip()
                    for tag_ in ("```stack-json", "```logic-json", "```devops-json"):
                        if tag_ in txt:
                            txt = txt.split(tag_)[0].strip() + "\n[board update]"
                    await act("text", txt)
                elif ct == "tool_use":
                    tool.update(name=c.get("name") or "tool", t=time.time())
                    await act("tool", R.describe_tool(c, p["workDir"])[:300])
                elif ct == "thinking":
                    await act("think", "thinking…")
        elif t == "user":
            tool["name"] = ""
            for c in (ev.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("is_error"):
                    await act("error", "tool: " + R._text(c.get("content"))[:300])
        elif t == "result":
            result = ev.get("result") if isinstance(ev.get("result"), str) else ""
            is_err = bool(ev.get("is_error")) or (ev.get("subtype") not in (None, "success"))
            denied = ev.get("permission_denials") or []
            if denied:  # should not happen with every permission granted; if it does, the log says exactly which tool and why
                await act("error", "denied: " + "; ".join(f"{d.get('tool_name')} {str(d.get('tool_input'))[:120]}" for d in denied[:5]))
            u = ev.get("usage") or {}
            ctx = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            run.usage.update({"in": ctx, "out": int(u.get("output_tokens") or 0), "cost": ev.get("total_cost_usd")})
            own = EC.own_totals(run.usage)
            if own:  # this message's own calls (the result's numbers may be totals of the whole live conversation)
                run.usage.update({"in": own[0], "out": own[1], "cost": own[2]})
            if is_err:
                await act("error", f"Error — {ev.get('subtype') or 'error'}: {result[:300]}")
                if R.is_auth_error(result) and await asyncio.to_thread(R.open_claude_login):
                    await act("info", "Claude is signed out — the sign-in window is open. Finish it in the browser, then ask again.")
            else:
                await act("done", f"✓ {run.title} — {round((ev.get('duration_ms') or 0) / 1000)} s")
    lv.last = time.time()
    EC.record(pid, run.kind, run.usage)  # the token meter sees native chat too
    ctx = run.usage.get("ctx") or run.usage.get("in", 0)
    if ctx:
        await R.set_ctx(pid, ctx)
    if is_err:
        raise R.ClaudeError(result[:300] or "error")
    if not run.stopped and arch:
        await asyncio.to_thread(K.learn, p["workDir"], run.kind, t0, result)  # remembered for the next conversation
    if ctx > NATIVE_RESET_TOKENS and not run.stopped:
        close(key)  # the live process must not hold the old session
        if arch:
            await R.compact_session(run, p, lv.sid, model, p["workDir"])  # writes a summary and starts a fresh session
        else:
            await store_sid(p, chan, None)  # DevOps / Tests: a fresh conversation, the last messages of the chat are replayed into it
    return result
