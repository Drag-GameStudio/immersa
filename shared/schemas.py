"""Схема архитектуры проекта и её нормализация (общая для всех сервисов)."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from pydantic import BaseModel, Field

from .util import new_id

CAT_LAYER = {"platform": 0, "frontend": 0, "assets": 0, "engine": 1, "auth": 1, "backend": 1, "ai": 2, "other": 2,
             "database": 3, "hosting": 3, "tools": 3,
             # roles of code that is not a web app (see shared/kinds.py): what starts it, what it is made of, what it touches, what it produces
             "entry": 0, "core": 2, "module": 2, "data": 3, "external": 3, "config": 3, "output": 3}
SETUP_IDS = ["min", "mid", "max"]
SETUP_TITLES = {"min": "Free", "mid": "Standard", "max": "Scale"}
SEVS = ["critical", "high", "medium", "low"]


# ---------- Pydantic-модели (документация API и валидация запросов) ----------
class Card(BaseModel):
    id: str
    category: str = "other"
    name: str = "?"
    why: str = ""
    layer: int = 2
    alternatives: list[str] = Field(default_factory=list)
    pos: list[float] | None = None
    rot: list[float] | None = None
    pos2d: list[float] | None = None


class Link(BaseModel):
    from_: str = Field(alias="from")
    to: str
    label: str = ""
    kind: str = "http"


class Setup(BaseModel):
    id: str
    title: str
    summary: str = ""
    users: str = ""
    monthlyCost: str = ""
    capacityRps: float = 20
    baseLatencyMs: float = 300
    choices: dict[str, str] = Field(default_factory=dict)


class Endpoint(BaseModel):
    group: str = "Other"
    method: str = "GET"
    path: str = "/"
    desc: str = ""
    auth: bool = False
    flow: list[str] = Field(default_factory=list)


class Warning_(BaseModel):
    id: str
    severity: str = "medium"
    type: str = "architecture"
    title: str
    detail: str = ""
    fix: str = ""
    cards: list[str] = Field(default_factory=list)


class Board(BaseModel):
    title: str = ""
    summary: str = ""
    cards: list[Card] = Field(default_factory=list)
    links: list[Link] = Field(default_factory=list)
    setups: list[Setup] = Field(default_factory=list)
    endpoints: list[Endpoint] = Field(default_factory=list)
    warnings: list[Warning_] = Field(default_factory=list)
    activeSetup: str = "mid"


# ---------- нормализация «грязного» JSON (от Claude или клиента) ----------
def clean_id(s: Any) -> str:
    return re.sub(r"[^a-z0-9_-]", "", str(s if s is not None else "").lower())[:40]


def _num(v: Any, d: float) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) and f > 0 else d
    except (TypeError, ValueError):
        return d


def _nums(a: Any, n: int) -> list[float] | None:
    if not isinstance(a, list) or len(a) != n:
        return None
    try:
        out = [float(x) for x in a]
        return out if all(math.isfinite(x) for x in out) else None
    except (TypeError, ValueError):
        return None


def empty_board() -> dict:
    return {"title": "", "summary": "", "kind": "", "cards": [], "links": [], "setups": [], "endpoints": [], "warnings": [], "activeSetup": "mid"}


def normalize_board(b: dict | None) -> dict:
    b = b or {}
    seen: set[str] = set()
    cards = []
    for c in b.get("cards") or []:
        if not isinstance(c, dict):
            continue
        cid = clean_id(c.get("id")) or new_id()
        while cid in seen:
            cid += "-" + new_id(1)
        seen.add(cid)
        category = str(c.get("category") or "other")
        try:
            layer = max(0, min(5, round(float(c.get("layer")))))
        except (TypeError, ValueError):
            layer = CAT_LAYER.get(category, 2)
        cards.append({
            "id": cid, "category": category, "name": str(c.get("name") or "?"), "why": str(c.get("why") or ""), "layer": layer,
            "alternatives": [str(x) for x in (c.get("alternatives") or [])][:5] if isinstance(c.get("alternatives"), list) else [],
            "pos": _nums(c.get("pos"), 3), "rot": _nums(c.get("rot"), 4), "pos2d": _nums(c.get("pos2d"), 2),
        })
    ids = {c["id"] for c in cards}

    links = []
    for l in b.get("links") or []:
        if not isinstance(l, dict):
            continue
        f, t = clean_id(l.get("from")), clean_id(l.get("to"))
        if f in ids and t in ids and f != t:
            links.append({"from": f, "to": t, "label": str(l.get("label") or ""), "kind": str(l.get("kind") or "http")})
    links = links[:80]

    raw_setups = [s for s in (b.get("setups") or []) if isinstance(s, dict)]
    setups = []
    for i, sid in enumerate(SETUP_IDS):
        s = next((x for x in raw_setups if x.get("id") == sid), raw_setups[i] if i < len(raw_setups) else None)
        if not s:
            continue
        choices = {clean_id(k): str(v) for k, v in (s.get("choices") or {}).items() if clean_id(k) in ids} if isinstance(s.get("choices"), dict) else {}
        setups.append({
            "id": sid, "title": str(s.get("title") or SETUP_TITLES[sid]), "summary": str(s.get("summary") or ""),
            "users": str(s.get("users") or ""), "monthlyCost": str(s.get("monthlyCost") if s.get("monthlyCost") is not None else ""),
            "capacityRps": _num(s.get("capacityRps"), [20, 200, 2000][i]), "baseLatencyMs": _num(s.get("baseLatencyMs"), [300, 150, 80][i]),
            "choices": choices,
        })

    endpoints = []
    for e in b.get("endpoints") or []:
        if not isinstance(e, dict):
            continue
        flow = [clean_id(x) for x in (e.get("flow") or []) if clean_id(x) in ids]
        if len(flow) < 2:
            continue
        endpoints.append({
            "group": str(e.get("group") or "Other"), "method": str(e.get("method") or "GET").upper()[:7], "path": str(e.get("path") or "/"),
            "desc": str(e.get("desc") or ""), "auth": bool(e.get("auth")), "flow": flow,
        })
    endpoints = endpoints[:120]

    warnings = []
    for w in b.get("warnings") or []:
        if not isinstance(w, dict) or not w.get("title"):
            continue
        sev = w.get("severity") if w.get("severity") in SEVS else "medium"
        warnings.append({
            "id": hashlib.md5(str(w.get("title")).encode("utf-8")).hexdigest()[:8], "severity": sev,
            "type": str(w.get("type") or "architecture"), "title": str(w.get("title")), "detail": str(w.get("detail") or ""),
            "fix": str(w.get("fix") or ""), "cards": [clean_id(x) for x in (w.get("cards") or []) if clean_id(x) in ids],
        })
    warnings.sort(key=lambda w: SEVS.index(w["severity"]))

    from .kinds import valid as _valid_kind
    kind = _valid_kind(b.get("kind"))
    return {"title": str(b.get("title") or ""), "summary": str(b.get("summary") or ""), "kind": kind, "kindBy": ("user" if b.get("kindBy") == "user" else "ai") if kind else "",
            "cards": cards, "links": links,
            "setups": setups, "endpoints": endpoints, "warnings": warnings[:20],
            "activeSetup": b.get("activeSetup") if b.get("activeSetup") in SETUP_IDS else "mid"}


def for_ai(b: dict) -> dict:
    """Архитектура без координат — для промптов и для .vrsb/architecture.json."""
    return {
        "title": b.get("title", ""), "summary": b.get("summary", ""), "kind": b.get("kind", ""),
        "cards": [{k: c[k] for k in ("id", "layer", "category", "name", "why", "alternatives")} for c in b.get("cards", [])],
        "links": b.get("links", []), "setups": b.get("setups", []), "endpoints": b.get("endpoints", []),
        "warnings": [{k: v for k, v in w.items() if k != "id"} for w in b.get("warnings", [])],
    }


def merge_positions(new: dict, old: dict) -> dict:
    """Сохраняет координаты карточек (VR и ПК) при обновлении архитектуры."""
    prev = {c["id"]: c for c in old.get("cards", [])}
    for c in new.get("cards", []):
        o = prev.get(clean_id(c.get("id")))
        if o:
            c["pos"], c["rot"], c["pos2d"] = o.get("pos"), o.get("rot"), o.get("pos2d")
    if old.get("kindBy") == "user" and old.get("kind"):  # what the person chose (at import or in the top bar) is never changed by the AI's architecture
        new["kind"], new["kindBy"] = old["kind"], "user"
    return new
