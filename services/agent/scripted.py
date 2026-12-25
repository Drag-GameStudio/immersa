"""Things that used to be done by Claude but need no AI: plain code, instant, zero tokens.

spec_md(p)            — the technical specification (SPEC.md) from the architecture, logic and pricing already in the project
devops_tiers(p)       — three hosting tiers (min / mid / max) from the architecture: memory estimate → VPS size → price
analyze(p, codemap)   — quick scan of an imported project: technologies from dependency files, routes, modules, simple risk checks
logic_from_code(...)  — code logic modules from the file map (names, files, functions) when the project already has code
Claude is still used where judgement is needed (deep analysis, writing code, deploying); these are only the mechanical parts.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from . import arch as AR
from .catalog import CHECKED

# ---------------- VPS sizes (typical monthly prices of mainstream providers; an estimate, shown as such) ----------------
SIZES = [
    {"id": "s", "label": "1 vCPU / 2 GB / 40 GB", "ram": 2048, "usd": 6, "users": "up to ~2,000 a month", "rps": 25, "p95": 350},
    {"id": "m", "label": "2 vCPU / 4 GB / 80 GB", "ram": 4096, "usd": 15, "users": "up to ~20,000 a month", "rps": 80, "p95": 250},
    {"id": "l", "label": "4 vCPU / 8 GB / 160 GB", "ram": 8192, "usd": 30, "users": "up to ~100,000 a month", "rps": 200, "p95": 200},
    {"id": "xl", "label": "8 vCPU / 16 GB / 320 GB", "ram": 16384, "usd": 60, "users": "up to ~500,000 a month", "rps": 450, "p95": 180},
]
OS_MB = 450  # system + Docker + Caddy + swap headroom
# rough memory of one container by what it is
MEM = [(r"postgres|mysql|maria", 160), (r"mongo", 300), (r"redis|valkey|memcache", 40), (r"elastic|opensearch", 900), (r"kafka", 700), (r"rabbit", 150),
       (r"embedding|torch|tensorflow|sentence|llm|whisper|ollama|vector", 900), (r"next|nuxt|ssr", 250), (r"nginx|caddy|static", 25),
       (r"react|vue|svelte|vite|angular|frontend", 40), (r"fastapi|flask|django|express|nest|spring|backend|api|python|node", 180)]


def _mem_of(card: dict) -> int:
    t = f"{card.get('name', '')} {card.get('id', '')} {card.get('category', '')}".lower()
    for rx, mb in MEM:
        if re.search(rx, t):
            return mb
    return {"database": 160, "frontend": 40, "backend": 180, "ai": 300, "hosting": 25}.get(card.get("category"), 100)


def devops_tiers(p: dict) -> dict:
    cards = p["board"]["cards"]
    need = OS_MB + sum(_mem_of(c) for c in cards if c.get("category") not in ("hosting", "platform", "tools"))
    need = int(need * 1.4)  # peaks, caches, builds
    fit = next((s for s in SIZES if s["ram"] >= need), SIZES[-1])
    up = SIZES[min(SIZES.index(fit) + 1, len(SIZES) - 1)]
    mid = fit if fit["usd"] >= 6 else SIZES[0]
    paid_api = [c for c in cards if c.get("category") == "ai" or re.search(r"openai|anthropic|claude|gpt|stripe|twilio|sendgrid|brevo", c.get("name", "").lower())]

    def tier(tid: str, title: str, host: dict, size: dict | None, notes: list[str]) -> dict:
        svcs = [host]
        for c in paid_api:
            svcs.append({"card": c["id"], "kind": "api", "provider": c["name"], "plan": "pay per use", "priceUsd": 0, "limits": "usage-based — depends on how much the app calls it"})
        total = sum(float(s.get("priceUsd") or 0) for s in svcs)
        return {"id": tid, "title": title, "monthlyUsd": total, "users": (size or {}).get("users", "a few people at once"), "rps": (size or {}).get("rps", 15),
                "p95Ms": (size or {}).get("p95", 450), "uptime": "while the PC is on" if not size else "~99% (single server)", "coldStart": "none", "services": svcs, "notes": notes}
    local = {"card": "vm", "kind": "host", "target": "local", "provider": "This PC", "plan": "Docker + Cloudflare Quick Tunnel", "priceUsd": 0,
             "limits": "online only while the PC is on; the link changes on restart"}

    def vps(size: dict, extra: str = "") -> dict:
        return {"card": "vm", "kind": "host", "target": "server", "provider": "Your server", "plan": f"VPS {size['label']}", "priceUsd": size["usd"],
                "limits": f"{size['label']} ≈ ${size['usd']} / month (typical price of mainstream VPS providers; yours may differ){extra}"}
    min_notes = [f"Estimated memory the app needs: ~{need} MB — fine for a demo or a small test group.", "Not for real users: the link dies when the PC sleeps."]
    if need > 3000:
        min_notes.append("This app is heavy for a PC that is also used for other things.")
    tiers = [tier("min", "Free", local, None, min_notes),
             tier("mid", "Standard", vps(mid), mid, [f"Chosen so that the estimated {need} MB of memory fits with headroom.", "One server: no automatic failover. Back up before every update (Immersa does)."]),
             tier("max", "Scale", vps(up), up, ["One bigger server — no automatic failover.", "Beyond this size split the database onto its own server."])]
    return {"currency": "USD", "updated": time.strftime("%Y-%m-%d"), "tiers": tiers, "pipeline": [],
            "sources": [], "scripted": True, "estimate": f"Estimated by a script from the architecture ({len(cards)} components, ~{need} MB). Prices are typical, checked {CHECKED}.",
            }


# ---------------- spec ----------------
def spec_md(p: dict) -> str:
    b, m = p["board"], p.get("meta") or {}
    cards = {c["id"]: c for c in b["cards"]}
    act = b.get("activeSetup", "mid")
    L = [f"# {p['title']}", "", "## Idea and goal", "", b.get("summary") or "(no summary yet)", "",
         "## Platform and constraints", ""]
    L += [f"- {c['name']} ({c.get('category', '')}) — {c.get('why', '')}" for c in b["cards"] if c.get("category") in ("platform", "hosting")] or ["- Web application in containers (docker compose)."]
    L += ["", "## Stack", "", "| Component | Technology | Why | Layer |", "|---|---|---|---|"]
    L += [f"| {c['id']} | {c['name']} | {c.get('why', '')} | {c.get('layer', '')} |" for c in b["cards"]]
    L += ["", "## Architecture", "", "```mermaid", "flowchart LR"]
    L += [f"  {l['from'].replace('-', '_')}[\"{cards[l['from']]['name']}\"] -->|{(l.get('label') or l.get('kind') or '').replace('|', '/')}| {l['to'].replace('-', '_')}[\"{cards[l['to']]['name']}\"]" for l in b["links"] if l["from"] in cards and l["to"] in cards]
    L += ["```", ""]
    if b.get("setups"):
        L += ["## Setups and pricing", "", "| Setup | Users | Cost | RPS | Latency |", "|---|---|---|---|---|"]
        L += [f"| {s['title']}{' (selected)' if s['id'] == act else ''} | {s.get('users', '')} | {s.get('monthlyCost', '')} | {s.get('capacityRps', '')} | {s.get('baseLatencyMs', '')} ms |" for s in b["setups"]]
        L.append("")
    tiers = (m.get("devops") or {}).get("tiers") or []
    if tiers:
        L += ["### Hosting tiers", "", "| Tier | $/mo | Users | RPS | p95 |", "|---|---|---|---|---|"]
        L += [f"| {t.get('title', t.get('id'))} | {t.get('monthlyUsd')} | {t.get('users', '')} | {t.get('rps', '')} | {t.get('p95Ms', '')} ms |" for t in tiers]
        L.append("")
    if b.get("endpoints"):
        L += ["## API", ""]
        groups: dict[str, list] = {}
        for e in b["endpoints"]:
            groups.setdefault(e.get("group") or "Other", []).append(e)
        for g, es in groups.items():
            L += [f"### {g}"] + [f"- `{e['method']} {e['path']}` — {e.get('desc', '')}{' (sign-in required)' if e.get('auth') else ''}" for e in es] + [""]
    mods = (m.get("logic") or {}).get("modules") or []
    if mods:
        L += ["## Module logic", ""]
        for x in mods:
            L += [f"### {x.get('name')} ({x.get('kind', '')}) — {cards.get(x.get('card'), {}).get('name', x.get('card'))}", x.get("purpose") or ""]
            if x.get("files"):
                L.append("Files: " + ", ".join(f"`{f}`" for f in x["files"]))
            for f in x.get("functions") or []:
                L.append(f"- **{f.get('signature') or f.get('name')}** — {f.get('purpose', '')}")
                L += [f"  {i + 1}. {s}" for i, s in enumerate(f.get("steps") or [])]
            L.append("")
        data = sorted({d for x in mods for d in x.get("data") or []})
        if data:
            L += ["## Data model", ""] + [f"- {d}" for d in data] + [""]
        files = sorted({f for x in mods for f in x.get("files") or []})
        if files:
            L += ["## Project structure", "", "```"] + files + ["```", ""]
    if b.get("warnings"):
        L += ["## Security and risks", ""] + [f"- **[{w['severity']}] {w['title']}** — {w.get('detail', '')} → {w.get('fix', '')}" for w in b["warnings"]] + [""]
    L += ["## Functional requirements", ""]
    L += [f"- {c['name']}: {c.get('why', '')}" + (" **(MVP)**" if c.get("layer", 9) <= 2 else "") for c in b["cards"] if c.get("category") not in ("hosting", "platform")]
    L += ["", "## Non-functional requirements", "", "- Configuration through environment variables; secrets never in the repository.",
          "- `GET /health` on the API; the app runs in containers without manual steps.", "- Data lives in the database or storage, not in local files.", "",
          "## Stages", "", "1. **MVP** — the components of layers 0–2 above, one happy path end to end.", "2. **v1** — remaining components, tests, monitoring, backups.",
          "3. **Later** — scale-out, extra integrations, performance work.", "", "## Instructions for the AI developer", "",
          "Build in stages, verify after each (run / tests), keep the structure above, address every item in Security and risks, and finish with README.md."]
    return "\n".join(L)


# ---------------- quick scan of an existing project ----------------
TECH = [  # (regex over dependency files + code, id, category, name, why, layer)
    (r"\bfastapi\b", "fastapi", "backend", "FastAPI", "Python API framework", 1), (r"\bflask\b", "flask", "backend", "Flask", "Python web framework", 1),
    (r"\bdjango\b", "django", "backend", "Django", "Python web framework with ORM and admin", 1),
    (r"[\"']express[\"']|require\(['\"]express", "express", "backend", "Express", "Node.js web framework", 1), (r"@nestjs/", "nestjs", "backend", "NestJS", "Node.js framework", 1),
    (r"[\"']next[\"']\s*:", "nextjs", "frontend", "Next.js", "React framework with server rendering", 0), (r"[\"']react[\"']\s*:", "react", "frontend", "React", "UI library", 0),
    (r"[\"']vue[\"']\s*:", "vue", "frontend", "Vue", "UI framework", 0), (r"[\"']svelte[\"']\s*:", "svelte", "frontend", "Svelte", "UI framework", 0),
    (r"[\"']vite[\"']\s*:", "vite", "frontend", "Vite", "frontend build tool", 0), (r"tailwindcss", "tailwind", "frontend", "Tailwind CSS", "utility-first styling", 0),
    (r"psycopg|asyncpg|[\"']pg[\"']\s*:|postgres", "postgres", "database", "PostgreSQL", "relational database", 3), (r"mysql|mariadb", "mysql", "database", "MySQL", "relational database", 3),
    (r"pymongo|mongoose|motor", "mongodb", "database", "MongoDB", "document database", 3), (r"sqlite", "sqlite", "database", "SQLite", "file database", 3),
    (r"prisma|sequelize|typeorm|knex|sqlalchemy|sqlmodel|tortoise-orm|peewee", "sqldb", "database", "SQL database (via an ORM)", "tables and queries through an ORM; the engine is set in the settings", 3),
    (r"\bredis\b|ioredis", "redis", "database", "Redis", "cache / queue / sessions", 3), (r"celery|\bbullmq\b|\barq\b|dramatiq|apscheduler", "jobs", "backend", "Background jobs", "scheduled and queued work", 2),
    (r"rabbitmq|pika|amqplib", "rabbitmq", "backend", "RabbitMQ", "message broker", 3), (r"kafka", "kafka", "backend", "Kafka", "event streaming", 3),
    (r"pyjwt|python-jose|jsonwebtoken|passlib|bcrypt|authlib|next-auth|oauth", "auth", "auth", "Authentication", "sign-in, tokens, password hashing", 1),
    (r"\bopenai\b|anthropic|sentence-transformers|transformers|langchain|ollama", "ai", "ai", "AI / ML models", "model calls or local inference", 2),
    (r"stripe|yookassa|liqpay", "payments", "other", "Payments", "online payments", 2), (r"smtplib|nodemailer|sendgrid|brevo|aiosmtplib|fastapi-mail", "mail", "other", "E-mail sending", "transactional e-mail", 2),
    (r"boto3|minio|multer|\bs3\b", "files", "assets", "File storage", "uploads and files", 3), (r"websockets?\b|socket\.io", "realtime", "backend", "WebSockets", "real-time channel", 1),
    (r"playwright|selenium|puppeteer", "browser", "tools", "Browser automation", "headless browser", 2),
]
LINKS = [("frontend", "backend", "REST", "http"), ("backend", "database", "SQL / queries", "sql"), ("backend", "ai", "SDK calls", "sdk"), ("backend", "assets", "files", "file")]


def _kind(path: str) -> str:
    low = path.lower()
    for rx, k in ((r"route|controller|view|api|endpoint|handler", "controller"), (r"model|schema|entit", "model"), (r"service|usecase|logic", "service"), (r"repo|dao|crud|db", "repo"),
                  (r"job|task|worker|cron|schedul", "job"), (r"component|page|screen|ui|widget", "ui"), (r"config|settings|env", "config"), (r"util|lib|helper|common", "lib")):
        if re.search(rx, low):
            return k
    return "lib"


FN_PY = re.compile(r'^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?:->\s*([^:]+))?:\s*(?:\n\s*(?:"""|\'\'\')(.*?)(?:"""|\'\'\'))?', re.M | re.S)
FN_JS = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)|^(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>", re.M)


def _functions(text: str, lang: str, limit: int = 6) -> list[dict]:
    out = []
    if lang == "py":
        for m in FN_PY.finditer(text):
            if m.group(1).startswith("_"):
                continue
            doc = (m.group(4) or "").strip().splitlines()[0][:140] if m.group(4) else ""
            out.append({"name": m.group(1), "signature": f"{m.group(1)}({' '.join((m.group(2) or '').split())[:80]})" + (f" -> {m.group(3).strip()}" if m.group(3) else ""), "purpose": doc, "steps": [], "calls": [], "errors": []})
    elif lang in ("js", "ts"):
        for m in FN_JS.finditer(text):
            n = m.group(1) or m.group(3)
            out.append({"name": n, "signature": f"{n}({' '.join((m.group(2) or m.group(4) or '').split())[:80]})", "purpose": "", "steps": [], "calls": [], "errors": []})
    return out[:limit]


def logic_from_code(codemap: dict, root: str, cards: list[dict]) -> dict:
    """Modules = source files grouped by their folder; functions are read from the code (names, signatures, first docstring line)."""
    files = [f for f in codemap.get("files") or [] if f["l"] in ("py", "js", "ts", "vue", "svelte") and not re.search(r"(^|/)(tests?|__tests__|migrations?|node_modules)(/|$)|\.(test|spec)\.", f["p"].lower())]
    groups: dict[str, list[dict]] = {}
    for f in files:
        d = os.path.dirname(f["p"]) or "(root)"
        groups.setdefault(d, []).append(f)
    front = next((c["id"] for c in cards if c.get("category") == "frontend"), None)
    back = next((c["id"] for c in cards if c.get("category") == "backend"), None) or (cards[0]["id"] if cards else "")
    mods = []
    for d, fs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:40]:
        fs = fs[:12]
        fns, data = [], []
        for f in fs[:6]:
            try:
                txt = (Path(root) / f["p"]).read_text(encoding="utf-8", errors="ignore")[:60000]
            except OSError:
                continue
            fns += _functions(txt, f["l"])
            data += re.findall(r"^class\s+([A-Z]\w+)", txt, re.M)[:4]
        ui = any(f["l"] in ("vue", "svelte") or f["p"].endswith(("x",)) for f in fs) and front
        mods.append({"id": re.sub(r"[^a-z0-9]+", "-", d.lower()).strip("-") or "root", "card": (front if ui else back) or back, "name": os.path.basename(d) or "root",
                     "kind": _kind(d), "purpose": f"{len(groups[d])} file(s) in {d}", "files": [f["p"] for f in fs], "data": list(dict.fromkeys(data))[:6], "functions": fns[:8]})
    return {"modules": mods}


RISKS = [  # (regex over code, severity, type, title, detail, fix)
    (r"allow_origins\s*=\s*\[\s*[\"']\*[\"']|origin:\s*[\"']\*[\"']|cors\(\)", "medium", "security", "CORS allows every origin", "Any website can call the API from a visitor's browser.", "List the real front-end origins."),
    (r"debug\s*=\s*true|app\.run\([^)]*debug\s*=\s*true", "high", "security", "Debug mode is on", "Debug mode shows stack traces and can allow code execution.", "Turn it off in production (environment variable)."),
    (r"(secret|password|api_key|token)\w*\s*=\s*[\"'][^\"'\s]{6,}[\"']", "high", "security", "A secret looks hard-coded", "A key or password is written inside the source code.", "Move it to an environment variable (DevOps → Secrets) and replace the leaked one."),
    (r"f[\"']\s*(select|insert|update|delete)\b[^\"']*\{", "high", "security", "SQL built from strings", "A query is assembled with f-string — SQL injection risk.", "Use parameters / the ORM."),
    (r"verify\s*=\s*false", "medium", "security", "TLS verification disabled", "Requests accept any certificate.", "Remove verify=False."),
]


def analyze(p: dict, codemap: dict, root: str) -> dict:
    """{'stack': board-json, 'logic': logic-json, 'text': short human summary}. No AI: dependency files + the file map + a few risk patterns."""
    w = Path(root)
    files, _ = AR._corpus(w)
    dep_text = "\n".join(t for _, t, dep in files if dep)
    code_text = "\n".join(t for _, t, dep in files if not dep)[:6_000_000]
    cards = []
    for rx, cid, cat, name, why, layer in TECH:
        if cid == "nextjs" and not re.search(r"from ['\"]next/|require\(['\"]next|next\.config", code_text + " ".join(f for f, _, _ in files)):
            continue   # "next" as a word in a lock file is not the Next.js framework
        if re.search(rx, dep_text) or (cat in ("auth", "ai") and re.search(rx, code_text)) or (cid == "sqlite" and re.search(r"django\.db\.backends\.sqlite3|sqlite3\.connect", code_text)):
            if cid in ("vite", "tailwind") and any(c["id"] in ("nextjs",) for c in cards):
                continue
            cards.append({"id": cid, "category": cat, "name": name, "why": why, "layer": layer})
    if any(c["id"] in ("postgres", "mysql", "mongodb", "sqlite") for c in cards):
        cards = [c for c in cards if c["id"] != "sqldb"]   # the ORM card is only for projects where no concrete database was found
    has = lambda c: next((x for x in cards if x["category"] == c), None)
    if not has("backend") and codemap.get("routes"):
        cards.append({"id": "api", "category": "backend", "name": "API", "why": "HTTP routes found in the code", "layer": 1})
    if re.search(r"docker-compose|compose\.ya?ml|dockerfile", " ".join(f for f, _, _ in files)):
        cards.append({"id": "docker", "category": "hosting", "name": "Docker", "why": "Dockerfile / compose found in the project", "layer": 3})
    ids = {c["id"] for c in cards}
    links = []
    for a, b2, label, kind in LINKS:
        for x in [c for c in cards if c["category"] == a][:2]:
            for y in [c for c in cards if c["category"] == b2][:2]:
                links.append({"from": x["id"], "to": y["id"], "label": label, "kind": kind})
    for c in cards:
        if c["id"] in ("redis", "jobs", "auth", "mail", "payments", "realtime", "rabbitmq", "kafka") and (has("backend") or {}).get("id"):
            bk = has("backend")["id"]
            if c["id"] != bk:
                links.append({"from": bk, "to": c["id"], "label": {"redis": "cache / queue", "jobs": "schedules", "auth": "tokens", "mail": "SMTP / API", "payments": "payments API", "realtime": "WebSocket"}.get(c["id"], "messages"), "kind": "queue" if c["id"] in ("rabbitmq", "kafka", "jobs") else "sdk"})
    back = (has("backend") or {}).get("id"); front = (has("frontend") or {}).get("id"); db = (has("database") or {}).get("id")
    eps = []
    for r in (codemap.get("routes") or [])[:60]:
        path = r["path"] if r["path"].startswith("/") else "/" + r["path"]
        seg = [s for s in path.split("/") if s and not s.startswith(("{", ":", "<"))]
        flow = [x for x in (front, back, db, back, front) if x]
        eps.append({"group": (seg[1] if len(seg) > 1 and seg[0] == "api" else seg[0] if seg else "Root").title()[:24], "method": "GET" if r["method"] == "ANY" else r["method"],
                    "path": path[:120], "desc": "", "auth": False, "flow": flow})
    seen_ep, ep2 = set(), []
    for e in eps:
        k = (e["method"], e["path"])
        if k not in seen_ep:
            seen_ep.add(k); ep2.append(e)
    warnings = []
    for rx, sev, typ, title, detail, fix in RISKS:
        hit = next((f for f, t, dep in files if not dep and re.search(rx, t)), None)
        if hit:
            warnings.append({"severity": sev, "type": typ, "title": title, "detail": f"{detail} (found in {hit})", "fix": fix, "cards": [back] if back else []})
    if back and not any(re.search(r"/health|/healthz", e["path"]) for e in ep2):
        warnings.append({"severity": "low", "type": "reliability", "title": "No /health endpoint", "detail": "Deploy checks and monitoring need a cheap endpoint that says the app is alive.", "fix": "Add GET /health returning 200.", "cards": [back]})
    if any(c["id"] == "sqlite" for c in cards) and not db == "postgres":
        warnings.append({"severity": "medium", "type": "architecture", "title": "SQLite database", "detail": "A file database limits you to one server and one writer.", "fix": "Move to PostgreSQL before real traffic (Servers → Optimize can host a shared one).", "cards": ["sqlite"]})
    title = p["title"]
    names = ", ".join(c["name"] for c in cards) or "no known technologies"
    stack = {"title": title, "summary": f"Imported project “{title}”. Quick scan (no AI): found {names}; {len(ep2)} API routes; {len(codemap.get('files') or [])} files.", "cards": cards, "links": links,
             "endpoints": ep2[:60], "warnings": warnings[:8]}
    logic = logic_from_code(codemap, root, cards)
    return {"stack": stack, "logic": logic, "text": f"Quick scan done in {codemap.get('ms', 0)} ms — no AI used: {len(cards)} components ({names}), {len(ep2)} routes, {len(logic['modules'])} modules, {len(warnings)} risks."}


# ---------------- script first, Claude second ----------------
def excerpts(modules: list[dict], root: str, budget: int = 28000) -> str:
    """Short pieces of the real code for the modules (heads of their first files) — all Claude needs to describe them without opening the folder."""
    out, used = [], 0
    for m in modules[:30]:
        for rel in m.get("files", [])[:2]:
            try:
                txt = (Path(root) / rel).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lines = [l for l in txt.splitlines() if l.strip()][:70]
            piece = "\n".join(l[:160] for l in lines)[:2200]
            if used + len(piece) > budget:
                return "\n".join(out)
            out.append(f"--- {rel}\n{piece}")
            used += len(piece)
    return "\n".join(out)


def _j(x) -> str:
    import json
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def analyze_polish(head: str, blocks_help: str, stack: dict, logic: dict, code: str) -> str:
    return f"""{head}

The user imported an existing project. A SCRIPT has already scanned it: the facts below (technologies, routes, files, functions, risk findings) are reliable.
Do NOT explore the folder and do NOT use any tools — everything you need is here. Work only from this data.
Write the final result in the same quality as a full manual analysis: 3–6 sentences on what the project is and how it is built, and BOTH blocks.
- stack-json: keep the card ids; give every card its real product name, a meaningful "why" and alternatives; add the 3 setups (min/mid/max); give endpoints a real "desc",
  "auth" and "flow"; keep the script's warnings and make their detail/fix precise; add any architecture/security risks you can see in the excerpts.
- logic-json: keep the module ids and files; write each module's "purpose", the "data" entities, and for the key functions the real "steps", "calls" and "errors" from the code excerpts.
{blocks_help}

SCRIPT RESULT — architecture draft:
{_j(stack)}

SCRIPT RESULT — code modules draft:
{_j(logic)}

CODE EXCERPTS (heads of the main files):
{code}"""


def logic_polish(head: str, logic: dict, cards: list[dict], code: str, schema: str, rules: str) -> str:
    return f"""{head}

A SCRIPT has mapped the real code into modules (below). Do NOT explore the folder and do NOT use any tools — work only from this data.
Return the final code logic: keep module ids, files and function names; write each module's purpose and data entities, and for each key function the real steps, calls and errors.
Answer: one short sentence and a ```logic-json``` block.
{schema}
{rules}

ARCHITECTURE CARDS: {_j([{"id": c["id"], "name": c["name"], "category": c.get("category")} for c in cards])}
SCRIPT RESULT — modules:
{_j(logic)}

CODE EXCERPTS:
{code}"""


def devops_polish(head: str, draft: dict, p: dict, schema: str) -> str:
    cards = [{"id": c["id"], "name": c["name"], "category": c.get("category")} for c in p["board"]["cards"]]
    return f"""{head}

A SCRIPT has already worked out three hosting tiers from the architecture (memory estimate → VPS size → typical price). Do NOT use tools or the web.
Keep its numbers unless they are clearly wrong for this architecture; improve the wording: tier "notes", "limits", "users", "coldStart", and add a sensible "pipeline" (CI/CD, backups, monitoring — free tools).
Answer: 2–4 sentences (what each tier costs and what limits the free one) and a ```devops-json``` block with the same structure.
{schema}

ARCHITECTURE: {_j(cards)}
SCRIPT RESULT:
{_j({k: v for k, v in draft.items() if k in ("currency", "updated", "tiers", "pipeline")})}"""


def spec_polish(head: str, draft_md: str) -> str:
    return f"""{head}

Below is a technical specification assembled by a script from the project's architecture, logic and pricing. Do NOT use tools.
Rewrite it into the complete, well-written specification (Markdown, English): keep every fact, table and the mermaid diagram; improve the prose; write richer
## Idea and goal, ## Functional requirements (MVP marked), ## Non-functional requirements, ## Data model, ## Stages MVP → v1 → later, ## Instructions for the AI developer.
Reply ONLY with the Markdown document.

{draft_md}"""
