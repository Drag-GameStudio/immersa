"""What the tests cover and what is newly covered: the data behind the coverage map in the Tests tab and the card in the chat.

Every time the saved tests change (written, added, repaired, edited in a chat), the coverage before and after is compared item by item:
  new   covered now, was not before        kept  was covered and still is        up / down  a file is covered more / less than before
  lost  was covered, is not any more       open  no test uses it
Web apps: an item is an endpoint. Every other kind of project: an item is a source file. No AI: everything is measured (quality.py, codetests.py).
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from . import quality as Q

MAX_ITEMS = 500
ORDER = {"lost": 0, "new": 1, "up": 2, "down": 3, "open": 4, "kept": 5}


def fingerprint(suite: dict) -> str:
    return hashlib.sha1(json.dumps({k: suite.get(k) for k in ("setup", "teardown", "tests", "vars", "env")}, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12] if suite.get("tests") else ""


def group_of(path: str) -> str:
    """The section of the app an endpoint belongs to: /api/v1/orders/{id} -> Orders."""
    segs = [s for s in str(path).split("?")[0].split("/") if s and not s.startswith(("{", ":", "<", "["))]
    while segs and re.fullmatch(r"api|rest|v\d+", segs[0], re.I):
        segs.pop(0)
    return segs[0].replace("-", " ").replace("_", " ").capitalize()[:30] if segs else "Main page"


def web_map(suite: dict, endpoints: list[dict]) -> list[dict]:
    """[{"key", "title", "group", "ok": a test uses it successfully, "neg": a test checks that it refuses, "tests": [names]}] for every endpoint."""
    table: dict[str, dict] = {}
    items: dict[str, dict] = {}
    for e in endpoints or []:
        if e.get("path"):
            m = str(e.get("method") or "GET").upper()
            m = "GET" if m == "ANY" else m
            k = Q.key_of(m, e["path"])
            if k not in table:
                table[k] = {"method": m, "segs": Q._segs(e["path"])}
                items[k] = {"key": k, "title": f"{m} {e['path']}", "group": group_of(e["path"]), "ok": False, "neg": False, "tests": []}

    def use(steps, name, strict=False):
        for s in steps or []:
            if not isinstance(s, dict) or not s.get("path"):
                continue
            k = Q._match(str(s.get("method") or "GET").upper(), str(s["path"]), table)
            if not k:
                continue
            good, codes = Q.succeeds(s), Q._codes(s.get("expect"))
            neg = bool(codes) and all(c >= 400 for c in codes)
            if strict and not good:
                continue
            items[k]["ok"] |= good
            items[k]["neg"] |= neg
            if (good or neg) and name not in items[k]["tests"] and len(items[k]["tests"]) < 8:
                items[k]["tests"].append(name)
    use(suite.get("setup"), "shared test account")
    for i, tc in enumerate(suite.get("tests") or []):
        if isinstance(tc, dict):
            n = str(tc.get("name") or f"test {i + 1}")[:140]
            use(tc.get("steps"), n)
            use(tc.get("cleanup"), n, True)
    use(suite.get("teardown"), "shared test account")
    return list(items.values())[:MAX_ITEMS]


def _pct(a: int, b: int) -> int | None:
    return round(100 * a / b) if b else None


def _names(old: list, new: list) -> tuple[list[str], list[str]]:
    a, b = set(old or []), set(new or [])
    return [x for x in new or [] if x not in a], [x for x in old or [] if x not in b]


def _finish(kind: str, items: list[dict], before: int | None, after: int | None, old_names: list, new_names: list, why: str) -> dict:
    added, removed = _names(old_names, new_names)
    cnt = {s: sum(x["state"] == s for x in items) for s in ORDER}
    return {"kind": kind, "at": int(time.time() * 1000), "why": why, "before": before or 0, "after": after or 0, "measured": after is not None, "target": Q.MIN_COVERAGE, "counts": cnt,
            "items": sorted(items, key=lambda x: ORDER[x["state"]])[:MAX_ITEMS], "tests": {"now": len(new_names or []), "added": len(added), "removed": len(removed), "addedNames": added[:60], "removedNames": removed[:30]}}


def web_update(old: dict, new: dict, why: str = "") -> dict | None:
    """None: the tests are the same as the last time, or this is the first look at tests that existed before this feature (a baseline, not a change)."""
    if old.get("hash", "") == new.get("hash", "") and ("hash" in old or not new.get("count")):
        return None
    if "map" not in old and old.get("count"):
        return None
    was = {x["key"]: x for x in old.get("map") or []}
    items = []
    for x in new.get("map") or []:
        o = was.get(x["key"])
        b = bool(o and o["ok"])
        items.append({"title": x["title"], "group": x["group"], "state": ("kept" if b else "new") if x["ok"] else ("lost" if b else "open"), "tests": x["tests"], "neg": x["neg"],
                      "negNew": x["neg"] and not (o and o["neg"]), "fresh": bool(was) and o is None})
    om = old.get("map") or []
    return _finish("web", items, _pct(sum(x["ok"] for x in om), len(om)), _pct(sum(x["ok"] for x in new.get("map") or []), len(new.get("map") or [])), old.get("names"), new.get("names"), why)


def code_update(old: dict | None, new: dict, why: str = "") -> dict | None:
    """old / new: records of codetests.run."""
    old = old or {}
    if old.get("testsHash", "") == new.get("testsHash", "") and ("testsHash" in old or not new.get("total")):
        return None
    if "testsHash" not in old and old.get("total"):
        return None
    was, now = old.get("cov") or {}, new.get("cov") or {}
    items = []
    for f, (c, t) in now.items():
        b = was.get(f)
        p0, p1 = (b[0] / b[1] if b and b[1] else 0), c / t if t else 0
        st = "open" if not c and not p0 else "new" if not p0 else "lost" if not c else "up" if p1 > p0 + 0.005 else "down" if p1 < p0 - 0.005 else "kept"
        items.append({"title": f, "group": f.rsplit("/", 1)[0] if "/" in f else "(project folder)", "state": st, "before": round(100 * p0), "after": round(100 * p1), "lines": t, "fresh": bool(was) and b is None})
    return _finish("code", items, (old.get("coverage") or {}).get("pct"), (new.get("coverage") or {}).get("pct"), old.get("names"), new.get("names"), why)


def baseline(kind: str, new: dict) -> dict | None:
    """The map of tests that were there before there was a map: nothing is new, nothing is announced."""
    return web_update({**new, "hash": "-"}, new, "baseline") if kind == "web" else code_update({**new, "testsHash": "-"}, new, "baseline")


def text(up: dict) -> str:
    """The same in words, for the chat (and for a reader without the picture)."""
    c, t = up["counts"], up["tests"]
    unit = ("function", "functions") if up["kind"] == "web" else ("file", "files")
    n = lambda k: f"{k} {unit[k != 1]}"   # noqa: E731
    head = f"Tests updated: {t['now']} test{'' if t['now'] == 1 else 's'}" + (f" (+{t['added']}" + (f", −{t['removed']}" if t["removed"] else "") + ")" if t["added"] or t["removed"] else "") + "."
    cov = f" Coverage {up['before']}% → {up['after']}% (minimum {up['target']}%)." if up["measured"] else " Coverage was not measured."
    parts = [f"newly covered: {n(c['new'])}" if c["new"] else "", f"covered more: {n(c['up'])}" if c["up"] else "", f"covered less: {n(c['down'])}" if c["down"] else "",
             f"⚠ no longer covered: {n(c['lost'])}" if c["lost"] else "", f"still without a test: {n(c['open'])}" if c["open"] else ""]
    body = "; ".join(x for x in parts if x)
    return head + cov + (" " + body[0].upper() + body[1:] + "." if body else "")


def card(up: dict) -> dict:
    """The small version that is stored with the chat message."""
    pick = lambda s, k: [x["title"] for x in up["items"] if x["state"] in s][:k]   # noqa: E731
    return {"kind": up["kind"], "before": up["before"], "after": up["after"], "measured": up["measured"], "target": up["target"], "counts": up["counts"],
            "new": pick(("new", "up"), 12), "lost": pick(("lost", "down"), 8), "tests": {k: up["tests"][k] for k in ("now", "added", "removed")}}
