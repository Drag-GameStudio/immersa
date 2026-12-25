"""How good the saved tests are, measured by code and not by what the tests say about themselves.

  coverage(suite, endpoints)  how much of the app's FUNCTIONALITY the tests really use: an endpoint counts only when a test sends it a request that is expected
                              to SUCCEED ("401 without a token" proves the gate, not the feature). The "covers" labels written by the AI are not trusted.
  audit(suite)                tests that look green without proving anything: no steps, "success or failure, both fine", only a status code, a mock instead of the
                              real service, switched off, test data that nothing removes.
  parity(w)                   differences between the stack the tests run against and production (debug mode, a dev server, mocks): tests must check what users get.
  gate(...)                   the verdict shown in the Tests tab and used to send Claude back to work: at least MIN_COVERAGE percent and no serious finding.
"""
from __future__ import annotations

import re
from pathlib import Path

MIN_COVERAGE = 80
WRITES = ("POST", "PUT", "PATCH", "DELETE")
OFF_KEYS = ("skip", "skipped", "disabled", "todo", "fixme", "xfail")
MOCK_RE = re.compile(r"(?:^|[/_.\-])(mock|mocks|mocked|fake|stub|stubs|dummy)(?:$|[/_.\-?])", re.I)
# a POST that does not leave data behind: it needs no clean-up
READONLY_POST = re.compile(r"/(login|log-in|signin|sign-in|logout|log-out|signout|sign-out|token|refresh|session|sessions|search|query|validate|verify|check|preview|calculate|estimate|graphql)(/|$)", re.I)


def _segs(path: str) -> list[str]:
    return [x for x in str(path).split("?")[0].split("#")[0].strip("/").split("/") if x]


def _is_param(seg: str) -> bool:
    return seg.startswith((":", "{", "[", "<"))


def key_of(method: str, path: str) -> str:
    """One spelling for "GET /items/{id}", "get /items/:item_id/" and "GET /items/<int:pk>"."""
    return f"{str(method or 'GET').upper()} /" + "/".join("*" if _is_param(x) else x.lower() for x in _segs(path))


def _codes(expect) -> list[int]:
    return [int(x) for x in (expect if isinstance(expect, list) else [expect]) if str(x).strip().isdigit()]


def succeeds(step: dict) -> bool:
    """The step expects the feature to work (2xx/3xx) and nothing else: [200, 404] does not prove that it works."""
    codes = _codes(step.get("expect", 200))
    return bool(codes) and all(200 <= c < 400 for c in codes)


def _steps(tc: dict) -> list[dict]:
    return [s for s in tc.get("steps") or [] if isinstance(s, dict)]


def spec_endpoints(spec: dict | None) -> list[dict]:
    out = []
    for path, ops in ((spec or {}).get("paths") or {}).items():
        for m, o in (ops or {}).items():
            if m.lower() in ("get", "post", "put", "patch", "delete") and isinstance(o, dict):
                out.append({"method": m.upper(), "path": path})
    return out


def _match(method: str, path: str, table: dict[str, dict]) -> str | None:
    """The endpoint a real request goes to. A literal segment wins over a parameter: /users/me is not /users/{id}."""
    want, best, score = _segs(path), None, -1
    for k, e in table.items():
        if e["method"] != method or len(e["segs"]) != len(want):
            continue
        n = 0
        for a, b in zip(e["segs"], want):
            if _is_param(a):
                continue
            if a.lower() != b.lower():
                n = -1
                break
            n += 1
        if n > score:
            best, score = k, n
    return best


def coverage(suite: dict, endpoints: list[dict]) -> dict:
    """{"covered", "total", "pct", "target", "ok", "uncovered": [...], "negative": how many endpoints also have a refused request}."""
    table: dict[str, dict] = {}
    for e in endpoints or []:
        if e.get("path"):
            m = str(e.get("method") or "GET").upper()
            table.setdefault(key_of(m, e["path"]), {"method": "GET" if m == "ANY" else m, "segs": _segs(e["path"]), "title": f"{m} {e['path']}"})
    hit: set[str] = set()
    neg: set[str] = set()
    for tc in [{"steps": suite.get("setup") or []}, *[t for t in suite.get("tests") or [] if isinstance(t, dict)], {"steps": suite.get("teardown") or []}]:
        for s in _steps(tc):
            k = _match(str(s.get("method") or "GET").upper(), str(s.get("path") or "/"), table)
            if not k:
                continue
            if succeeds(s):
                hit.add(k)
            elif _codes(s.get("expect")) and all(c >= 400 for c in _codes(s.get("expect"))):
                neg.add(k)
        for s in tc.get("cleanup") or []:  # a delete that is only a clean-up still proves that the delete works, when it may only succeed
            if isinstance(s, dict) and s.get("path") and succeeds(s):
                k = _match(str(s.get("method") or "GET").upper(), str(s["path"]), table)
                if k:
                    hit.add(k)
    total = len(table)
    pct = round(100 * len(hit) / total) if total else None
    return {"covered": len(hit), "total": total, "pct": pct, "target": MIN_COVERAGE, "ok": total == 0 or len(hit) * 100 >= MIN_COVERAGE * total,
            "uncovered": [table[k]["title"] for k in table if k not in hit][:60], "negative": len(neg)}


def _asserts_content(s: dict) -> bool:
    return any(s.get(k) for k in ("contains", "notContains", "check", "types", "expectHeader", "save"))


def audit(suite: dict) -> list[dict]:
    """[{"test", "rule", "level": "bad"|"weak", "text"}]. "bad" = the test proves nothing or may hurt real data; "weak" = it proves less than it seems."""
    out: list[dict] = []

    def add(name, rule, level, text):
        out.append({"test": name, "rule": rule, "level": level, "text": text})
    seen: set[str] = set()
    for i, tc in enumerate(suite.get("tests") or []):
        if not isinstance(tc, dict):
            add(f"test {i + 1}", "broken", "bad", "is not a test object")
            continue
        name = str(tc.get("name") or f"test {i + 1}")
        steps = _steps(tc)
        if name in seen:
            add(name, "duplicate", "weak", "two tests have the same name, their results cannot be told apart")
        seen.add(name)
        off = [k for k in OFF_KEYS if tc.get(k)] + (["enabled"] if tc.get("enabled") is False else [])
        if off:
            add(name, "disabled", "bad", f"is switched off (\"{off[0]}\"): tests are never skipped, fix it or delete it")
        if not steps:
            add(name, "empty", "bad", "has no steps, so it checks nothing")
            continue
        if name.lower().startswith("auto "):  # generated by Immersa from the contract, with a fixed shape
            continue
        for s in steps:
            codes = _codes(s.get("expect", 200))
            if any(c >= 500 for c in codes):
                add(name, "accepts-crash", "bad", f"accepts a server error ({s.get('method') or 'GET'} {s.get('path')} → {codes})")
            elif any(c < 400 for c in codes) and any(c >= 400 for c in codes):
                add(name, "anything-goes", "bad", f"accepts both success and refusal ({s.get('method') or 'GET'} {s.get('path')} → {codes})")
            if MOCK_RE.search(str(s.get("path") or "")):
                add(name, "mock", "bad", f"talks to a mock ({s.get('path')}) instead of the real service")
        if any(succeeds(s) for s in steps) and not any(_asserts_content(s) for s in steps):
            add(name, "status-only", "weak", "checks only the status code, not what the answer contains")
        writes = [s for s in steps if str(s.get("method") or "GET").upper() in ("POST", "PUT", "PATCH") and succeeds(s) and not READONLY_POST.search(str(s.get("path") or ""))]
        if writes and not tc.get("mutates"):
            add(name, "unmarked-write", "bad", f"creates data ({writes[0].get('method')} {writes[0].get('path')}) but is not marked \"mutates\": nothing removes it on the real site")
        elif tc.get("mutates") and writes and not tc.get("cleanup") and not any(str(s.get("method") or "").upper() == "DELETE" for s in steps) \
                and not (tc.get("needsSetup") and suite.get("teardown")):
            add(name, "no-cleanup", "bad", "creates data and never removes it")
    if suite.get("setup") and not suite.get("teardown"):
        add("setup", "no-teardown", "bad", "the shared test account is created and never deleted (there is no \"teardown\")")
    return out


# ---------------- the stack under test must be the production one ----------------
DEV_SIGNS = [
    (re.compile(r"\bNODE_ENV\s*[=:]\s*[\"']?(development|test)\b", re.I), "NODE_ENV is not “production”"),
    (re.compile(r"\b(?:FLASK_|DJANGO_|APP_)?DEBUG\s*[=:]\s*[\"']?(1|true|yes|on)\b", re.I), "debug mode is on"),
    (re.compile(r"\b(?:APP_ENV|ENVIRONMENT|FLASK_ENV|RAILS_ENV|ASPNETCORE_ENVIRONMENT)\s*[=:]\s*[\"']?(dev|development|test|testing|local)\b", re.I), "the app runs in a development or test environment"),
    (re.compile(r"\b(?:npm|pnpm|yarn)(?:\s+run)?\s+dev\b|\bnodemon\b|\bvite(?:\s+--host)?\s*$|\bnext\s+dev\b", re.I | re.M), "a development server is started instead of the built app"),
    (re.compile(r"\buvicorn\b[^\n]*--reload|\bflask\s+run\b|\bmanage\.py\"?,?\s*\"?runserver\b", re.I), "a development server is started instead of a production one"),
    (re.compile(r"\b(?:USE_)?(?:MOCKS?|FAKE|STUBS?)(?:_[A-Z]+)?\s*[=:]\s*[\"']?(1|true|yes|on)\b", re.I), "mocks are switched on"),
    (re.compile(r"sqlite:///?:memory:", re.I), "an in-memory database is used"),
]


def parity(w: Path) -> list[dict]:
    """[{"file", "line", "text"}] — signs of a development setup in the files the tested stack is started from."""
    out = []
    files = [w / "docker-compose.yml", w / ".env", *sorted(w.glob("Dockerfile*"))]
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, ln in enumerate(lines, 1):
            if ln.strip().startswith("#"):
                continue
            for rx, why in DEV_SIGNS:
                if rx.search(ln):
                    out.append({"file": f.name, "line": i, "text": why})  # the line itself is not shown: .env holds secrets
    return out[:20]


def gate(suite: dict, endpoints: list[dict], w: Path | None = None) -> dict:
    cov, found, env = coverage(suite, endpoints), audit(suite), parity(w) if w else []
    bad = [x for x in found if x["level"] == "bad"]
    return {"ok": bool(suite.get("tests")) and cov["ok"] and not bad and not env, "coverage": cov, "bad": len(bad), "weak": len(found) - len(bad),
            "findings": sorted(found, key=lambda x: x["level"] != "bad")[:40], "parity": env}


def todo_text(g: dict) -> str:
    """What is still wrong, for the prompt that sends Claude back to work. Empty when the suite is good enough."""
    out = []
    cov = g["coverage"]
    if not cov["ok"]:
        out.append(f"COVERAGE is {cov['pct']}% ({cov['covered']} of {cov['total']} endpoints), the minimum is {cov['target']}%. An endpoint counts only when a test calls it and expects "
                   "success (2xx/3xx only). Endpoints without a working request:\n" + "\n".join(f"  - {u}" for u in cov["uncovered"]))
    bad = [x for x in g["findings"] if x["level"] == "bad"]
    if bad:
        out.append("TESTS THAT PROVE NOTHING OR LEAVE DATA (fix each, never delete a check to silence this list):\n" + "\n".join(f"  - {x['test']}: {x['text']}" for x in bad[:25]))
    return "\n\n".join(out)
