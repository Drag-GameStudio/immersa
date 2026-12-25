"""Every Claude model a person can choose, and which one a run uses.

"auto" (the default) keeps Immersa's own routing: a model for everyday work, one for big and risky tasks, a cheap one for simple checks. A person can choose one model
for everything, or another model for each of the three roles. The choice lives in data/models.json and works for the next message, without a restart.
Retired models are not in the list: a request to them only returns an error."""
from __future__ import annotations

import json
import re

from .config import CLAUDE_MODEL_FAST, CLAUDE_MODEL_LIGHT, CLAUDE_MODEL_SMART, DATA

FILE = DATA / "models.json"
AUTO = "auto"
ROLES = {"everyday": "Everyday work", "hard": "Big and risky tasks", "simple": "Simple checks"}
# id, name, family, $ per million tokens (input, cache read, 5-minute cache write, output), needs Claude Code, note. Newest first inside a family.
# Prices: platform.claude.com/docs/en/about-claude/pricing (December 2026).
_ROWS = [
    ("claude-fable-5-2", "Fable 5.2", "fable", (8, 0.20, 10, 40), "2.1.321", ""),
    ("claude-fable-5-1", "Fable 5.1", "fable", (10, 0.25, 12.5, 50), "2.1.257", ""),
    ("claude-fable-5", "Fable 5", "fable", (10, 1, 12.5, 50), "2.1.170", ""),
    ("claude-opus-5-6", "Opus 5.6", "opus", (4, 0.20, 5, 20), "2.1.354", ""),
    ("claude-opus-5-5", "Opus 5.5", "opus", (4, 0.20, 5, 20), "2.1.280", ""),
    ("claude-opus-5", "Opus 5", "opus", (5, 0.50, 6.25, 25), "", ""),
    ("claude-opus-4-8", "Opus 4.8", "opus", (5, 0.50, 6.25, 25), "2.1.154", ""),
    ("claude-opus-4-7", "Opus 4.7", "opus", (5, 0.50, 6.25, 25), "", ""),
    ("claude-opus-4-6", "Opus 4.6", "opus", (5, 0.50, 6.25, 25), "", ""),
    ("claude-opus-4-5-20251101", "Opus 4.5", "opus", (5, 0.50, 6.25, 25), "", "retires on 22 January 2027"),
    ("claude-sonnet-5-6", "Sonnet 5.6", "sonnet", (2, 0.10, 2.5, 10), "2.1.354", ""),
    ("claude-sonnet-5-5", "Sonnet 5.5", "sonnet", (2, 0.10, 2.5, 10), "2.1.284", ""),
    ("claude-sonnet-5", "Sonnet 5", "sonnet", (2, 0.20, 2.5, 10), "2.1.197", ""),
    ("claude-sonnet-4-6", "Sonnet 4.6", "sonnet", (3, 0.30, 3.75, 15), "", ""),
    ("claude-haiku-5-5", "Haiku 5.5", "haiku", (0.10, 0.01, 0.125, 0.50), "2.1.293", ""),
    ("claude-haiku-4-5-20251001", "Haiku 4.5", "haiku", (1, 0.10, 1.25, 5), "", ""),
]
ALIASES = {"fable": "Fable, always the newest", "opus": "Opus, always the newest", "sonnet": "Sonnet, always the newest", "haiku": "Haiku, always the newest"}
MODELS = [{"id": i, "name": n, "family": f, "price": p, "needs": v, "note": note} for i, n, f, p, v, note in _ROWS]
BY_ID = {m["id"]: m for m in MODELS}
NEWEST = {f: next(m for m in MODELS if m["family"] == f) for f in ALIASES}


def valid(x) -> str:
    x = str(x or "").strip()
    return x if x == AUTO or x in BY_ID or x in ALIASES else ""


def find(model: str | None) -> dict | None:
    """The row of a model as Claude Code reports it: an alias, a full id, an id with a date or with [1m]."""
    m = re.sub(r"\[1m\]$", "", (model or "").lower())
    if m in ALIASES:
        return NEWEST[m]
    return BY_ID.get(m) or next((x for x in MODELS if re.fullmatch(re.escape(re.sub(r"-\d{8}$", "", x["id"])) + r"(-\d{8})?", m)), None)


def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"main": valid(d.get("main")) or AUTO, **{r: valid(d.get(r)) or AUTO for r in ROLES}}


def save(patch: dict) -> dict:
    cur = load()
    for k in ("main", *ROLES):
        if k in patch:
            v = valid(patch[k])
            if not v:
                raise ValueError(f"Unknown model: {patch[k]}")
            cur[k] = v
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    return cur


def role_of(model: str | None) -> str:
    """Which role the code asked for. Immersa's code names a role by its default model (FAST / LIGHT / SMART); any other name is a direct wish."""
    if not model or model == CLAUDE_MODEL_SMART:
        return "hard"
    return "everyday" if model == CLAUDE_MODEL_FAST else "simple" if model == CLAUDE_MODEL_LIGHT else ""


def pick(model: str | None) -> str | None:
    """The model a run really uses. One model for everything covers real work; simple checks stay on the cheap model unless a person changes that role too."""
    role = role_of(model)
    if not role:
        return model
    s = load()
    if s[role] != AUTO:
        return s[role]
    return s["main"] if s["main"] != AUTO and role != "simple" else model


def strongest() -> str:
    """“Run with strongest model”: what the person chose for hard tasks, else the default for them, else the newest Opus. Never the one model chosen for everything."""
    s = load()
    return s["hard"] if s["hard"] != AUTO else CLAUDE_MODEL_SMART or "opus"


def title(model: str | None) -> str:
    m = find(model)
    return m["name"] if m else (model or "Claude Code's default")


def view() -> dict:
    return {"models": MODELS, "aliases": [{"id": k, "name": v, "now": NEWEST[k]["name"]} for k, v in ALIASES.items()], "roles": ROLES, "chosen": load(),
            "defaults": {"everyday": title(CLAUDE_MODEL_FAST), "hard": title(CLAUDE_MODEL_SMART), "simple": title(CLAUDE_MODEL_LIGHT)}}
