"""The architecture follows the code, version by version.

Every saved version (Git commit) is compared with the version the architecture was last synced with. What changed in the code changes in the architecture, in the same commit, so a version
always holds the code together with ITS architecture, and going back to an old version brings its architecture back too:
  - a technology appeared in / disappeared from the dependencies  -> its card and links;
  - an HTTP route was added / removed                             -> the endpoint;
  - a file was added / deleted / renamed / changed                -> the files and functions of the code-logic modules;
  - a known risk (debug mode, open CORS...) appeared / was fixed  -> the warning.
Only the DIFFERENCE between two scans is applied: cards, texts, positions and links made by a person or by Claude stay as they are. No AI, no tokens.
This file is pure (data in, data out); the service (app.py) does the Git and network part.
"""
from __future__ import annotations

import copy
import os
import re

from services.agent import scripted as SC

CODE = {"py", "js", "ts", "vue", "svelte", "go", "rs", "java", "kt", "cs", "rb", "php", "dart", "swift", "c", "cpp", "sh", "lua", "gd", "ex", "r", "jl", "hs", "clj", "pl", "zig", "nim", "pas", "sol"}
NOT_LOGIC = re.compile(r"(^|/)(tests?|__tests__|specs?|e2e|migrations?|docs?|examples?|fixtures)(/|$)|\.(test|spec)\.|(^|/)(test_[^/]*|conftest)\.py$|_test\.go$", re.I)
MAX_FN = 12


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def ep_key(method: str, path: str) -> str:
    p = "/" + str(path).split("?")[0].strip("/")
    return f"{'GET' if method == 'ANY' else str(method).upper()} " + re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|<[^>]*>|\[[^\]]*\]", "*", p).lower()


def facts(p: dict, codemap: dict, root: str) -> dict:
    """What the code says about itself now: small enough to be stored and compared with the next version."""
    st = SC.analyze(p, codemap, root)["stack"]
    routes = {}
    for r in codemap.get("routes") or []:
        path = r["path"] if r["path"].startswith("/") else "/" + r["path"]
        m = "GET" if r["method"] == "ANY" else r["method"]
        routes.setdefault(ep_key(m, path), [m, path[:120]])
    return {"tech": {c["id"]: {k: c[k] for k in ("category", "name", "why", "layer")} for c in st["cards"]}, "routes": routes,
            "links": [[x["from"], x["to"], x["label"], x["kind"]] for x in st["links"]],
            "risks": {w["title"]: {k: w[k] for k in ("severity", "type", "detail", "fix", "cards")} for w in st["warnings"]},
            "truncated": bool(codemap.get("truncated"))}


def find_card(cards: list[dict], tid: str, tech: dict) -> dict | None:
    """The card that already stands for this technology, whoever made it ("Redis cache" is Redis)."""
    c = next((c for c in cards if c["id"] == tid), None)
    if c:
        return c
    want = _norm(tech["name"])
    if len(want) < 3:
        return None
    pat = re.compile(r"\b" + r"[\s._-]*".join(re.escape(x) for x in re.findall(r"[a-z0-9]+", tech["name"].lower())) + r"\b")
    return next((c for c in cards if pat.search(str(c.get("name", "")).lower())), None)


def _sync_cards(b: dict, old: dict, new: dict, log: list[str]) -> None:
    alias: dict[str, str] = {}
    for tid, t in new["tech"].items():
        c = find_card(b["cards"], tid, t)
        if c:
            alias[tid] = c["id"]
    for tid, t in new["tech"].items():
        if tid in old["tech"] or tid in alias:
            continue
        b["cards"].append({"id": tid, **t, "alternatives": []})
        alias[tid] = tid
        log.append(f"+ {t['name']}")
        have = {(x["from"], x["to"]) for x in b["links"]}
        for a, z, label, kind in new["links"]:
            if tid in (a, z):
                a2, z2 = alias.get(a, a), alias.get(z, z)
                if a2 != z2 and (a2, z2) not in have and {a2, z2} <= {c["id"] for c in b["cards"]}:
                    b["links"].append({"from": a2, "to": z2, "label": label, "kind": kind})
                    have.add((a2, z2))
    if new["truncated"] or old["truncated"]:
        return  # a part of a huge project was not read: "not found" does not mean "gone"
    for tid, t in old["tech"].items():
        if tid in new["tech"]:
            continue
        c = find_card(b["cards"], tid, t)
        if not c or c["id"] in alias.values():
            continue
        b["cards"] = [x for x in b["cards"] if x["id"] != c["id"]]
        b["links"] = [x for x in b["links"] if c["id"] not in (x["from"], x["to"])]
        log.append(f"− {c['name']}")


def _sync_routes(b: dict, old: dict, new: dict, log: list[str]) -> None:
    have = {ep_key(e["method"], e["path"]) for e in b["endpoints"]}
    ids = {}
    for cat in ("frontend", "backend", "database"):
        ids[cat] = next((c["id"] for c in b["cards"] if c["category"] == cat), None)
    client = ids["frontend"] or next((c["id"] for c in b["cards"] if c["category"] in ("platform", "entry")), None)
    flow = [x for x in (client, ids["backend"], ids["database"], ids["backend"], client) if x]
    for k, (m, path) in new["routes"].items():
        if k in old["routes"] or k in have:
            continue
        if len(flow) < 2:  # an endpoint needs at least two cards to go through
            continue
        seg = [s for s in path.split("/") if s and not s.startswith(("{", ":", "<", "["))]
        same = next((e for e in b["endpoints"] if e["path"].split("/")[:3] == path.split("/")[:3]), None)
        b["endpoints"].append({"group": same["group"] if same else (seg[1] if len(seg) > 1 and seg[0] == "api" else seg[0] if seg else "Root").title()[:24], "method": m, "path": path, "desc": "",
                               "auth": bool(same and same.get("auth")), "flow": list(same["flow"]) if same else flow})
        log.append(f"+ {m} {path}")
    if new["truncated"] or old["truncated"]:
        return
    gone = set(old["routes"]) - set(new["routes"])
    for e in [e for e in b["endpoints"] if ep_key(e["method"], e["path"]) in gone]:
        b["endpoints"].remove(e)
        log.append(f"− {e['method']} {e['path']}")


def _sync_risks(b: dict, old: dict, new: dict, log: list[str]) -> None:
    have = {w["title"] for w in b["warnings"]}
    ids = {c["id"] for c in b["cards"]}
    for t, w in new["risks"].items():
        if t not in old["risks"] and t not in have:
            b["warnings"].append({"title": t, **w, "cards": [c for c in w["cards"] if c in ids]})
            log.append(f"⚠ {t}")
    if new["truncated"] or old["truncated"]:
        return
    fixed = [t for t in old["risks"] if t not in new["risks"] and t in have]
    if fixed:
        b["warnings"] = [w for w in b["warnings"] if w["title"] not in fixed]
        log += [f"✓ fixed: {t}" for t in fixed]


def _fns(text: str, lang: str) -> dict[str, dict]:
    return {f["name"]: f for f in SC._functions(text or "", lang, 400)}


def _sync_logic(mods: list[dict], cards: list[dict], changes: list[tuple[str, str, str]], lang_of, old_text, new_text, log: list[str]) -> list[dict]:
    """changes: [(A|M|D|R, path, old path)]."""
    n = {"files": 0, "fns": 0}

    def owner(path: str) -> dict | None:
        return next((m for m in mods if path in (m.get("files") or [])), None)

    def home(path: str) -> dict:
        d = os.path.dirname(path)
        m = next((m for m in mods if any(os.path.dirname(f) == d for f in m.get("files") or [])), None)
        if m:
            return m
        best, score = None, 0  # a new folder: the card of the nearest neighbour owns it
        for x in mods:
            for f in x.get("files") or []:
                s = len(os.path.commonprefix([os.path.dirname(f) + "/", d + "/"]).rsplit("/", 1)[0])
                if s > score:
                    best, score = x, s
        card = (best or {}).get("card") or next((c["id"] for c in cards if c["category"] in ("backend", "core", "module", "entry")), cards[0]["id"] if cards else "")
        mid = re.sub(r"[^a-z0-9]+", "-", (d or "root").lower()).strip("-") or "root"
        while any(x.get("id") == mid for x in mods):
            mid += "-2"
        m = {"id": mid, "card": card, "name": os.path.basename(d) or "root", "kind": SC._kind(d or path), "purpose": f"code in {d or 'the project folder'}", "files": [], "data": [], "functions": []}
        mods.append(m)
        log.append(f"+ module {m['name']}")
        return m
    for st, path, before in changes:
        src = before or path
        lang = lang_of(path)
        if (lang not in CODE and lang_of(src) not in CODE) or NOT_LOGIC.search(path if st != "D" else src):
            continue
        m = owner(src)
        if st == "D" and not m:
            continue
        if st == "R" and m:
            m["files"] = [path if f == src else f for f in m["files"]]
            n["files"] += 1
        elif st == "D":
            m["files"] = [f for f in m["files"] if f != src]
            n["files"] += 1
        elif not m:
            if not mods and not cards:
                continue
            if st == "M" and mods:  # never was in the logic: a deliberate short description by Claude, not a new file
                continue
            m = home(path)
            m.setdefault("files", []).append(path)
            n["files"] += 1
        if lang_of(src) not in ("py", "js", "ts"):
            continue
        a = _fns(old_text(src), lang_of(src)) if st != "A" else {}
        z = _fns(new_text(path), lang) if st != "D" else {}
        cur = m.setdefault("functions", [])
        for name in [x for x in a if x not in z]:
            k = next((f for f in cur if f.get("name") == name), None)
            if k:
                cur.remove(k)
                n["fns"] += 1
        for name, f in z.items():
            k = next((x for x in cur if x.get("name") == name), None)
            if k:
                if name in a and a[name]["signature"] != f["signature"]:
                    k["signature"] = f["signature"]
                    n["fns"] += 1
            elif name not in a and len(cur) < MAX_FN:
                cur.append(f)
                n["fns"] += 1
    keep = [m for m in mods if m.get("files") or m["id"] not in {x["id"] for x in mods if x.get("_had")}]
    for m in mods:
        if m not in keep:
            log.append(f"− module {m['name']}")
    if n["files"] or n["fns"]:
        log.append("logic: " + ", ".join(x for x in (f"{n['files']} file(s)" if n["files"] else "", f"{n['fns']} function(s)" if n["fns"] else "") if x))
    return keep


def merge(board: dict, logic: dict | None, old: dict, new: dict, changes: list[tuple[str, str, str]], lang_of, old_text=lambda p: "", new_text=lambda p: "") -> tuple[dict, dict | None, list[str]]:
    """(board, logic, what changed). The inputs are not modified; an empty list means that nothing has to be saved."""
    b, log = copy.deepcopy(board), []
    for k in ("cards", "links", "endpoints", "warnings"):
        b.setdefault(k, [])
    if not b["cards"]:
        return board, logic, []  # nothing is described yet: the first architecture is made by the analysis, not guessed from a diff
    _sync_cards(b, old, new, log)
    _sync_routes(b, old, new, log)
    _sync_risks(b, old, new, log)
    lg = copy.deepcopy(logic) if logic else None
    if lg and lg.get("modules"):
        for m in lg["modules"]:
            if m.get("files"):
                m["_had"] = True
        lg["modules"] = _sync_logic(lg["modules"], b["cards"], changes, lang_of, old_text, new_text, log)
        ids = {c["id"] for c in b["cards"]}
        for m in lg["modules"]:
            m.pop("_had", None)
            if m.get("card") not in ids:  # its card is gone together with the technology: the nearest living one takes it
                m["card"] = next((c["id"] for c in b["cards"] if c["category"] in ("backend", "core", "module")), b["cards"][0]["id"] if b["cards"] else "")
    return (b, lg, log) if log else (board, logic, [])


def parse_name_status(out: str) -> list[tuple[str, str, str]]:
    """git diff --name-status -z -M → [(A|M|D|R, path, old path)]."""
    parts, res, i = out.split("\0"), [], 0
    while i < len(parts) and parts[i]:
        st = parts[i][0]
        if st in ("R", "C"):
            if i + 2 >= len(parts) or not parts[i + 2]:
                break  # a cut output
            res.append(("R" if st == "R" else "A", parts[i + 2], parts[i + 1] if st == "R" else ""))
            i += 3
        elif i + 1 < len(parts):
            res.append(({"T": "M"}.get(st, st), parts[i + 1], ""))
            i += 2
        else:
            break
    return [x for x in res if not x[1].startswith(".immersa_cache/")]
