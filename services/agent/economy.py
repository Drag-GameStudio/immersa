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
    return "12000" if level == "medium" else "8000"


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
def record(pid: str, kind: str, usage: dict) -> None:
    if not usage.get("in") and not usage.get("out"):
        return
    row = {"ts": int(time.time()), "pid": pid, "kind": kind, "model": usage.get("model", ""), "in": int(usage.get("in") or 0),
           "out": int(usage.get("out") or 0), "cost": usage.get("cost")}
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
    return {"runs": len(runs), "in": tot_in, "out": tot_out, "cost": round(cost, 3), "byModel": by_model, "last": runs[-1] if runs else None}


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
