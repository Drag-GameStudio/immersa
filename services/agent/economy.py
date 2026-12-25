"""Token economy without losing quality.

- pick_model(): the right model for a task. Small and medium plans go to Sonnet, big or risky ones to the strongest model.
  A cheap Haiku call decides when the plan size alone is not clear; the user can always force the strongest model.
- thinking_cap(): how much Claude may "think" for this kind of task (big tasks keep a high cap, so quality stays).
- relevant_files(): files that most likely matter for a request (from the code map and the Logic world), handed to Claude
  up front so it reads them directly instead of searching the whole project.
- record()/summary(): every run's tokens and cost, for the meter in the UI.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from shared import models as MD
from shared.config import DATA

USAGE = DATA / "usage.jsonl"
WORD = re.compile(r"[A-Za-zА-Яа-яЁёІіЇїЄєҐґ_][\wА-Яа-яЁёІіЇїЄєҐґ-]{3,}")
STOP = {"this", "that", "with", "from", "into", "have", "make", "need", "want", "please", "should", "would", "could", "also", "file",
        "files", "code", "change", "add", "remove", "update", "сделай", "чтобы", "нужно", "надо", "пожалуйста", "добавь", "убери",
        "поменяй", "которые", "который", "можно", "будет", "этот", "этого", "если", "когда", "where", "when", "then", "than"}

# ---------------- model choice ----------------
BIG_WORDS = re.compile(r"\b(refactor|rewrite|migrat|architecture|security|auth|payment|billing|database schema|concurren|"
                       r"переписа|рефактор|миграц|архитектур|безопасн|авторизац|оплат|платеж|схем[ау] баз)", re.I)


def plan_size(plan: str) -> tuple[str, str]:
    """Quick estimate without AI: small / medium / large / unclear."""
    steps = len(re.findall(r"^\s*(?:\d+[.)]|[-*•])\s+", plan, re.M))
    files = len(set(re.findall(r"[\w./-]+\.(?:py|js|jsx|ts|tsx|vue|go|rs|java|cs|rb|php|sql|yml|yaml|json|css|html)\b", plan)))
    risky = bool(BIG_WORDS.search(plan))
    if steps <= 3 and files <= 3 and not risky and len(plan) < 900:
        return "small", f"{steps} steps, {files} files"
    if steps >= 9 or files >= 10 or len(plan) > 4000:
        return "large", f"{steps} steps, {files} files"
    return "unclear", f"{steps} steps, {files} files" + (", touches a sensitive area" if risky else "")


def router_prompt(request: str, plan: str) -> str:
    return ("Rate how hard this coding task is for an AI coding agent. Answer ONLY with JSON: "
            '{"level":"small|medium|large","why":"max 10 words"}.\n'
            "large = many files or modules, tricky logic, security/payments/data migrations, or an easy-to-break change; "
            "medium = a normal feature in a few files; small = a local fix.\n\n"
            f"Request: {request[:800]}\n\nPlan:\n{plan[:3000]}")


def parse_level(text: str) -> tuple[str, str] | None:
    m = re.search(r"\{.*?\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    lv = d.get("level")
    return (lv, str(d.get("why", ""))[:80]) if lv in ("small", "medium", "large") else None


def thinking_cap(edits: str, level: str | None) -> str | None:
    """MAX_THINKING_TOKENS for Claude Code. None = no cap (large tasks think as much as they need)."""
    if level == "large":
        return None
    if edits in ("read", "none"):
        return "8000"
    return "10000" if level == "medium" else "4000" if level == "small" else "8000"  # a small local fix does not need a long think (output tokens are the dearest)


# ---------------- relevant files ----------------
def _words(text: str) -> set[str]:
    return {w.lower() for w in WORD.findall(text or "") if w.lower() not in STOP}


def relevant_files(p: dict, codemap: dict | None, text: str, limit: int = 10) -> list[str]:
    """Rank project files by how well their path and their Logic-world modules match the request. No AI, no file reads."""
    words = _words(text)
    if not words:
        return []
    score: dict[str, float] = {}
    for f in (codemap or {}).get("files") or []:
        path = f.get("p") or ""
        parts = _words(re.sub(r"[/._-]", " ", path)) | _words(path)
        hit = sum(1 for w in words if any(w in x or x in w for x in parts if len(x) > 3))
        if hit and f.get("l") not in ("md", "txt"):
            score[path] = score.get(path, 0) + hit * 2
    for m in ((p.get("meta") or {}).get("logic") or {}).get("modules") or []:
        blob = " ".join([m.get("name", ""), m.get("purpose", ""), " ".join(fn.get("name", "") for fn in m.get("functions") or [])])
        hit = len(words & _words(blob))
        for f in m.get("files") or []:
            if hit:
                score[f] = score.get(f, 0) + hit * 3
    root = Path(p.get("workDir") or ".")
    best = [f for f, _ in sorted(score.items(), key=lambda x: -x[1]) if (root / f).exists()]
    return best[:limit]


def files_hint(files: list[str]) -> str:
    if not files:
        return ""
    return ("\n\nFiles that most likely matter for this (found from the code map — open these first, search further only if needed):\n"
            + "\n".join("- " + f for f in files))


# ---------------- usage meter ----------------
# $ per million tokens: (fresh input, cache read, cache write, output). An ESTIMATE for the run-time cost cap; the real cost comes from Claude Code's result.
# Known models: shared/models.py. A model that is not in the list is priced as the newest of its family.
HAIKU_LONG = 100_000  # Haiku 5.5: a request with a longer prompt costs 5x
# Optional per-run cost cap in $ (a stuck or looping run is stopped). OFF by default: on a subscription the $ figure is only an estimate at API prices and does not match
# the plan's real limit. IMMERSA_RUN_BUDGET_SCALE=1 turns the caps on, 2 doubles every cap.
BUDGETS = {"tests": 3.0, "moretests": 2.0, "fixtests": 2.0, "codetests_write": 4.0, "approve": 5.0, "implement": 3.0, "chat": 2.0, "tools": 2.0, "oracle": 2.0, "docker": 2.0, "deploy": 2.0,
           "logic": 2.0, "analyze_ai": 3.0}
DEFAULT_BUDGET = 2.0


def family(model: str | None) -> str:
    m = (model or "").lower()
    return "haiku" if "haiku" in m else "fable" if ("fable" in m or "mythos" in m) else "opus" if "opus" in m else "sonnet"


def turn_cost(model: str | None, mu: dict) -> float:
    """Estimated $ of ONE API call from its usage block: fresh input, cache reads (0.1x), cache writes (1.25x for the 5-minute cache, 2x for the 1-hour one), output."""
    row = MD.find(model) or MD.NEWEST[family(model)]
    pi, pr, pw, po = row["price"]
    if row["id"] == "claude-haiku-5-5" and sum(int(mu.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")) > HAIKU_LONG:
        pi, pr, pw, po = (x * 5 for x in (pi, pr, pw, po))
    cc = mu.get("cache_creation") or {}
    w1h, w5m = int(cc.get("ephemeral_1h_input_tokens") or 0), int(cc.get("ephemeral_5m_input_tokens") or 0)
    writes = w5m * pw + w1h * pi * 2 if (w1h or w5m) else int(mu.get("cache_creation_input_tokens") or 0) * pw
    return (int(mu.get("input_tokens") or 0) * pi + int(mu.get("cache_read_input_tokens") or 0) * pr + writes + int(mu.get("output_tokens") or 0) * po) / 1e6


def count_turn(usage: dict, mu: dict, mid: str | None) -> float:
    """Adds one API call to a run's estimate and returns the total so far.

    Claude Code prints ONE API response as several `assistant` events (a thinking block, a text block, every parallel tool call - each carries the same usage).
    Counting every event charged the same call two or three times (parallel tool calls made it worse): a run was "stopped at the cost limit after 7 steps".
    A call is counted once, by its message id (the last event of a call has its final usage)."""
    seen = usage.setdefault("_seen", {})
    key = mid or f"anon{len(seen)}"
    seen[key] = turn_cost(usage.get("model"), mu)
    usage.setdefault("_tok", {})[key] = (sum(int(mu.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
                                         int(mu.get("output_tokens") or 0))
    usage["turns"] = len(seen)
    usage["est"] = sum(seen.values())
    return usage["est"]


def own_totals(usage: dict) -> tuple[int, int, float] | None:
    """(tokens in, tokens out, $ estimate) of this message from its own API calls. A live conversation's `result` event may carry the totals of the whole
    conversation so far, which would be recorded again with every message; the calls of THIS message are exact."""
    tok = usage.get("_tok")
    if not tok:
        return None
    return sum(i for i, _ in tok.values()), sum(o for _, o in tok.values()), round(usage.get("est", 0.0), 6)


def budget(kind: str) -> float:
    import os
    try:
        scale = float(os.getenv("IMMERSA_RUN_BUDGET_SCALE", "0"))
    except ValueError:
        scale = 0.0
    return BUDGETS.get(kind, DEFAULT_BUDGET) * scale if scale > 0 else 0.0  # 0 = no cap


def record(pid: str, kind: str, usage: dict) -> None:
    if not usage.get("in") and not usage.get("out"):
        return
    row = {"ts": int(time.time()), "pid": pid, "kind": kind, "model": usage.get("model", ""), "in": int(usage.get("in") or 0),
           "out": int(usage.get("out") or 0), "cost": usage.get("cost"), "turns": int(usage.get("turns") or 0),
           "cache_read": int(usage.get("cache_read") or 0), "cache_write": int(usage.get("cache_write") or 0),
           "cache_1h": int(usage.get("cache_1h") or 0), "cache_5m": int(usage.get("cache_5m") or 0)}  # which lifetime the cache writes really got (proof of the TTL setting)
    try:
        with USAGE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def summary(pid: str | None = None, days: int = 1) -> dict:
    since = time.time() - days * 86400
    runs: list[dict] = []
    try:
        lines = USAGE.read_text(encoding="utf-8").splitlines()[-5000:]
    except OSError:
        lines = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r["ts"] >= since and (pid is None or r["pid"] == pid):
            runs.append(r)
    tot_in, tot_out = sum(r["in"] for r in runs), sum(r["out"] for r in runs)
    cost = sum(r["cost"] or 0 for r in runs if isinstance(r.get("cost"), (int, float)))
    by_model: dict[str, int] = {}
    for r in runs:
        m = re.sub(r"^claude-", "", r.get("model") or "?").split("-")[0] or "?"
        by_model[m] = by_model.get(m, 0) + r["in"] + r["out"]
    return {"runs": len(runs), "in": tot_in, "out": tot_out, "cost": round(cost, 3), "byModel": by_model, "last": runs[-1] if runs else None,
            "estimates": {k: estimate(k) for k in ("tests", "moretests", "fixtests", "approve", "chat")}}


def _rows(days: int = 30) -> list[dict]:
    since = time.time() - days * 86400
    try:
        lines = USAGE.read_text(encoding="utf-8").splitlines()[-5000:]
    except OSError:
        return []
    out = []
    for ln in lines:
        d = _safe(ln)
        if d and d.get("ts", 0) >= since:
            out.append(d)
    return out


def report(days: int = 30, pid: str | None = None) -> dict:
    """Where the money goes: per kind of run - count, total and average $, average turns and the share of input served from the prompt cache."""
    by: dict[str, dict] = {}
    for r in _rows(days):
        if pid and r.get("pid") != pid:
            continue
        b = by.setdefault(r.get("kind") or "?", {"runs": 0, "cost": 0.0, "turns": 0, "turnRuns": 0, "in": 0, "cacheRead": 0, "w1h": 0, "w5m": 0})
        b["runs"] += 1
        b["cost"] += float(r.get("cost") or 0)
        b["in"] += int(r.get("in") or 0)
        if r.get("turns"):
            b["turns"] += int(r["turns"])
            b["turnRuns"] += 1
        b["cacheRead"] += int(r.get("cache_read") or 0)
        b["w1h"] += int(r.get("cache_1h") or 0)
        b["w5m"] += int(r.get("cache_5m") or 0)
    rows = []
    for k, b in sorted(by.items(), key=lambda x: -x[1]["cost"]):
        rows.append({"kind": k, "runs": b["runs"], "cost": round(b["cost"], 2), "avg": round(b["cost"] / b["runs"], 3),
                     "avgTurns": round(b["turns"] / b["turnRuns"], 1) if b["turnRuns"] else None,
                     "cacheHit": round(b["cacheRead"] / b["in"], 2) if b["in"] and b["cacheRead"] else None,
                     "write1h": round(b["w1h"] / (b["w1h"] + b["w5m"]), 2) if (b["w1h"] + b["w5m"]) else None})
    return {"days": days, "total": round(sum(x["cost"] for x in rows), 2), "kinds": rows}


def estimate(kind: str, last: int = 5) -> float | None:
    """What the next run of this kind will probably cost: the median of the last few (None until there is history)."""
    costs = sorted(float(r["cost"]) for r in _rows(60) if r.get("kind") == kind and isinstance(r.get("cost"), (int, float)))
    recent = [float(r["cost"]) for r in _rows(60) if r.get("kind") == kind and isinstance(r.get("cost"), (int, float))][-last:]
    if not recent or not costs:
        return None
    recent.sort()
    return round(recent[len(recent) // 2], 2)


def trim() -> None:
    """Keep the usage log small: drop rows older than 30 days."""
    try:
        rows = USAGE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    cut = time.time() - 30 * 86400
    keep = [r for r in rows if (lambda d: d and d.get("ts", 0) >= cut)(_safe(r))]
    if len(keep) < len(rows):
        USAGE.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")


def _safe(line: str) -> dict | None:
    try:
        return json.loads(line)
    except ValueError:
        return None
