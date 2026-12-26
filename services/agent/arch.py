"""One architecture for the project and for DevOps.

The Architecture tab (board cards) and the DevOps tab (docker containers) describe the same system. Here they are tied together:
- every docker service is matched with a board card (by name, image or role);
- a service that has no card yet gets one (and its links), so the Architecture tab always shows what really runs;
- a part without a container of its own (a library, a job, SQLite) is shown inside the container of the app;
- what the cards and risks say about the deploy follows the real server, not the day the text was written (settle);
- live state (running, health, CPU, memory) is read from the server on demand.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from shared.client import call
from shared.schemas import CAT_LAYER, clean_id, normalize_board

from . import devtool as DT
from . import oracle as O

DB = ("postgres", "mysql", "mariadb", "mongo", "redis", "valkey", "clickhouse", "cassandra", "couchdb", "memcached")
PROXY = ("caddy", "nginx", "traefik", "haproxy", "envoy")
STORE = ("minio", "seaweedfs", "garage")
TOOLS = ("mailpit", "mailhog", "adminer", "pgadmin", "grafana", "prometheus", "kuma", "beszel", "portainer", "dozzle", "redisinsight")
FRONT = ("web", "frontend", "front", "ui", "client", "site", "www", "next", "vite")
BACK = ("api", "backend", "back", "server", "app", "worker", "service", "core", "gateway")
INPROC = ("engine", "auth", "backend", "ai", "other", "platform", "tools", "module")  # things that live inside the app container: libraries, jobs, scripts, integrations
PRETTY = {"postgres": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB", "mongo": "MongoDB", "redis": "Redis", "minio": "MinIO",
          "mailpit": "Mailpit", "mailhog": "MailHog", "caddy": "Caddy", "nginx": "Nginx", "traefik": "Traefik", "pgadmin": "pgAdmin"}


def _repo(image: str) -> str:
    img = (image or "").split("@")[0]
    img = img.split(":")[0] if ":" in img.rsplit("/", 1)[-1] else img
    return img.rsplit("/", 1)[-1].lower()


def classify(node: dict) -> str:
    name, repo = node["id"].lower(), _repo(node.get("image") or "")
    both = f"{name} {repo}"
    for cat, words in (("database", DB), ("hosting", PROXY), ("assets", STORE), ("tools", TOOLS)):
        if any(w in both for w in words):
            return cat
    if name in FRONT or any(name.startswith(w + "-") or name.endswith("-" + w) for w in FRONT):
        return "frontend"
    if name in BACK or any(name.startswith(w + "-") or name.endswith("-" + w) for w in BACK):
        return "backend"
    return "other"


def pretty(node: dict) -> str:
    repo = _repo(node.get("image") or "")
    for k, v in PRETTY.items():
        if k in repo or k == node["id"].lower():
            return v
    return node["id"].replace("-", " ").replace("_", " ").title()


def match_cards(nodes: list[dict], cards: list[dict]) -> dict[str, str]:
    """service id → card id (each card is used once)."""
    used: set[str] = set()
    out: dict[str, str] = {}

    def text(c):
        return f"{c['id']} {c.get('name', '')}".lower()

    for n in nodes:  # 1) exact id, 2) service name / image name appears in the card name
        sid, repo = n["id"].lower(), _repo(n.get("image") or "")
        for c in cards:
            if c["id"] in used:
                continue
            t = text(c)
            if c["id"] == clean_id(sid) or (len(sid) > 2 and sid in t) or (len(repo) > 2 and repo in t):
                out[n["id"]] = c["id"]
                used.add(c["id"])
                break
    for n in nodes:  # 3) the only free card of the same role
        if n["id"] in out:
            continue
        cat = classify(n)
        free = [c for c in cards if c["id"] not in used and c.get("category") == cat]
        if cat != "other" and len(free) == 1:
            out[n["id"]] = free[0]["id"]
            used.add(free[0]["id"])
    return out


# ---------- which parts live inside the container of the app ----------
# keyword stem in the card name / id → words that show it is implemented (library names, file names, imports)
EVIDENCE = {
    "jwt": ("pyjwt", "jwt", "python-jose", "jose", "jsonwebtoken"),
    "токен": ("jwt", "jose", "token"), "авториз": ("jwt", "passlib", "bcrypt", "oauth", "authlib", "fastapi-users", "next-auth", "login"),
    "auth": ("jwt", "passlib", "bcrypt", "oauth", "authlib", "fastapi-users", "next-auth", "login"),
    "embed": ("embedding", "sentence-transformers", "sentence_transformers", "fastembed", "text-embedding", "openai"),
    "эмбед": ("embedding", "sentence-transformers", "sentence_transformers", "fastembed", "text-embedding", "openai"),
    "vector": ("pgvector", "faiss", "qdrant", "chroma", "pinecone", "weaviate", "milvus", "vector"),
    "вектор": ("pgvector", "faiss", "qdrant", "chroma", "pinecone", "weaviate", "milvus", "vector"),
    "schedul": ("apscheduler", "celery", "schedule", "node-cron", "bullmq", "crontab"),
    "планировщ": ("apscheduler", "celery", "schedule", "node-cron", "bullmq", "crontab"),
    "справочн": ("reference", "lookup", "dictionary", "catalog", "directory", "справочник", "dicts", "interests", "categories", "cities"),
    "reference": ("reference", "lookup", "dictionary", "catalog", "справочник", "dicts"),
    "cache": ("redis", "memcached", "cachetools", "lru_cache", "aiocache"), "кэш": ("redis", "memcached", "cachetools", "lru_cache"),
    "queue": ("celery", "rq", "bullmq", "rabbit", "kafka", "arq", "dramatiq"), "очеред": ("celery", "rq", "bullmq", "rabbit", "kafka", "arq"),
    "search": ("elasticsearch", "meilisearch", "typesense", "whoosh", "opensearch"), "поиск": ("elasticsearch", "meilisearch", "typesense", "whoosh", "tsvector"),
    "mail": ("smtplib", "fastapi-mail", "nodemailer", "sendgrid", "aiosmtplib", "smtp"), "почт": ("smtplib", "fastapi-mail", "nodemailer", "sendgrid", "aiosmtplib", "smtp"),
    "websocket": ("websocket", "socket.io", "websockets"), "payment": ("stripe", "yookassa", "liqpay"), "платеж": ("stripe", "yookassa", "liqpay"),
    "notif": ("notification", "webpush", "pywebpush", "firebase"), "уведомл": ("notification", "webpush", "pywebpush", "firebase"),
    "rate": ("slowapi", "ratelimit", "limiter"), "upload": ("boto3", "minio", "multipart", "multer"), "geo": ("geopy", "geoip", "haversine", "postgis", "geo"),
    "recommend": ("recommend", "implicit", "surprise", "lightfm"), "рекоменд": ("recommend", "implicit", "surprise", "lightfm"),
    "moderat": ("moderat", "profanity", "nsfw"), "модерац": ("moderat", "profanity", "nsfw"),
    "chat": ("websocket", "socket.io", "chat"), "чат": ("websocket", "socket.io", "chat"),
}
SRC_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rb", ".php", ".java", ".kt", ".rs", ".cs"}
DEP_FILES = ("requirements", "pyproject", "pipfile", "package.json", "go.mod", "gemfile", "composer.json", "docker-compose", "compose.y", "dockerfile", "poetry.lock")
SKIP_DIRS = {"node_modules", ".git", ".immersa_cache", "venv", ".venv", "__pycache__", "dist", "build", ".next", "data", "backups", ".idea", "target"}
_VERIFY_CACHE: dict[str, tuple[float, str, tuple]] = {}


def _corpus(w: Path) -> tuple[list[tuple[str, str, bool]], str]:
    """[(relative path, lowercase text, is_dependency_file)] of the project's code + a signature that changes when files change."""
    import os
    files, sig, total = [], 0.0, 0
    for root, dirs, names in os.walk(w):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for nm in names:
            low = nm.lower()
            dep = any(low.startswith(x) or low == x for x in DEP_FILES) or low.endswith((".lock", "requirements.txt"))
            if not dep and os.path.splitext(low)[1] not in SRC_EXT:
                continue
            fp = Path(root) / nm
            try:
                st = fp.stat()
            except OSError:
                continue
            if st.st_size > 400_000 or len(files) >= 1500 or total > 12_000_000:
                continue
            sig += st.st_mtime + st.st_size
            try:
                txt = fp.read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            if not dep:  # a word in a comment ("# TODO add jwt") is not an implementation
                txt = "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith(("#", "//", "*", "/*")))
            total += len(txt)
            files.append((str(fp.relative_to(w)).replace("\\", "/"), txt, dep))
    return files, f"{len(files)}:{sig:.0f}"


def find_in_code(cards: list[dict], w: Path) -> tuple[dict[str, str], str, int]:
    """(card id → where its trace was found in the code, code signature, number of files looked at). Cards with no trace are left out."""
    import time as _t
    key = str(w)
    now = _t.time()
    hit = _VERIFY_CACHE.get(key)
    ids = ",".join(sorted(c["id"] + "|" + c.get("name", "") for c in cards))
    if hit and now - hit[0] < 20 and hit[1] == ids:
        return hit[2]
    files, sig = _corpus(w)
    out: dict[str, str] = {}
    for c in cards:
        label = f"{c['id']} {c.get('name', '')}".lower()
        words: list[str] = []
        for stem, ws in EVIDENCE.items():
            if stem in label:
                words += list(ws)
        generic = {"with", "python", "service", "server", "engine", "layer", "data", "base", "tool", "tools", "library", "module", "other", "http", "https", "rest",
                   "json", "node", "react", "async", "client", "backend", "frontend", "database", "scripts", "script", "task", "tasks"}
        words += [t for t in re.findall(r"[a-z][a-z0-9_-]{3,}", label) if t not in generic]
        words += [t for t in re.findall(r"[a-z0-9_-]+\.(?:py|js|ts|tsx|jsx|sql|sh|json|yml|yaml)", label)]
        words += [t.replace("_", "-") for t in words if "_" in t] + [t.replace("-", "_") for t in words if "-" in t]
        words = list(dict.fromkeys(words))
        found = ""
        for wd in words:
            for rel, txt, dep in files:
                if wd in rel.lower() or wd in txt:
                    found = f"{wd} · {rel}"
                    break
            if found:
                break
        if found:
            out[c["id"]] = found
    res = (out, sig, len(files))
    _VERIFY_CACHE[key] = (now, ids, res)
    return res


def static(p: dict, w: Path) -> dict:
    """Containers from the last saved service map + the project's cards, without touching the server."""
    g = DT.load(w).get("graph") or {}
    nodes = [dict(n) for n in g.get("nodes") or []]
    cards = (p.get("board") or {}).get("cards") or []
    cmap = match_cards(nodes, cards)
    for n in nodes:
        n["kind"] = classify(n)
        n["card"] = cmap.get(n["id"])
        n["label"] = next((c["name"] for c in cards if c["id"] == n["card"]), None) or pretty(n)
    linked = set(cmap.values())
    # Libraries and logic (JWT, scheduler, embeddings…) live inside the backend container, not in their own one
    host = next((n for n in nodes if n["kind"] == "backend"), None)
    if host:
        free = [c for c in cards if c["id"] not in linked and (c.get("category") in INPROC or re.search(r"sqlite|duckdb", c.get("name", ""), re.I))]
        code = Path(p["workDir"]) if p.get("workDir") and Path(p["workDir"]).is_dir() else w
        traces = find_in_code(free, code)[0] if free else {}
        host["modules"] = [{"id": c["id"], "name": c["name"], "category": c.get("category"), "proof": traces[c["id"]]} for c in free if c["id"] in traces]
    od = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {})
    return {"nodes": nodes, "edges": g.get("edges") or [], "entry": g.get("entry"),
            "deployed": bool(nodes) and bool(od.get("ok") and not od.get("deleted")), "endpoints": (p.get("board") or {}).get("endpoints") or []}


# ---------- the words follow the server ----------
NOT_YET = re.compile(r"not (?:yet )?(?:deployed|published|hosted)|(?:runs?|running|works?) (?:only )?(?:on|from) (?:the|your|this|a) (?:own )?(?:pc|computer|laptop)|\blocal(?:ly)?\b[^.]{0,12}\b(?:run|only|for now)|localhost"
                     r"|не (?:задепло|развёрн|развер|опубликован|розгорн)|локальн|на (?:этом |цьому |вашем )?(?:пк|компьютер|комп.ютер)", re.I)
NO_HTTPS = re.compile(r"\b(?:no|without|missing|lacks?|not)\b[^.]{0,30}\b(?:https|tls|ssl)\b|\b(?:https|tls|ssl)\b[^.]{0,25}\b(?:missing|absent|not (?:set|enabled|configured|used))|\b(?:plain|unencrypted) http\b|unencrypted (?:traffic|connection|transport)"
                      r"|(?:нет|без|немає|отсутств\w*|відсутн\w*)[^.]{0,20}(?:https|tls|ssl)", re.I)
OTHER_TLS = re.compile(r"verif|validat|провер|перевір|database|postgres|mysql|mongo|redis|smtp|mail|\bбаз", re.I)  # another connection, or a mistake in the code: a certificate of the site does not cure it
OURS = "Runs on your server"


def settle(board: dict, url: str, https: bool) -> tuple[dict, list[str], bool]:
    """What the architecture says about the deploy, corrected by what is really there. -> (board, titles of the risks that are closed, changed)
    Only sentences that are proven wrong are touched. url: the public address that has just answered; https: with a valid certificate, and http leads to it."""
    if not url:
        return board, [], False
    now = OURS + (" over HTTPS: " if https else ": ") + re.sub(r"^https?://", "", url).rstrip("/")
    cards, changed = [], False
    for c in board.get("cards") or []:
        why = c.get("why") or ""
        if c.get("category") == "hosting" and (NOT_YET.search(why) or NOT_YET.search(c.get("name") or "") or why.startswith(OURS)):
            new = {**c, "why": now, "name": "VPS + Caddy" if NOT_YET.search(c.get("name") or "") else c.get("name")}
            changed |= new != c
            c = new
        cards.append(c)
    keep, closed = [], []
    for x in board.get("warnings") or []:
        t = x.get("title") or ""
        gone = re.search(r"not (?:yet )?deployed", t, re.I) or (https and NO_HTTPS.search(t) and not OTHER_TLS.search(t))
        (closed.append(t) if gone else keep.append(x))
    return {**board, "cards": cards, "warnings": keep}, closed, changed or bool(closed)


_SEEN: dict[str, tuple[float, bool, bool]] = {}


async def reach(url: str, fresh: bool = False) -> tuple[bool, bool]:
    """Does the site answer, and is it really HTTPS: (answers, valid certificate and http leads to https). Asked once in ten minutes."""
    import httpx
    hit = _SEEN.get(url)
    if hit and not fresh and time.time() - hit[0] < 600:
        return hit[1], hit[2]
    up = safe = False
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as c:  # the certificate is checked: a wrong one is an error here
            r = await c.get(url)
            up = r.status_code < 500
            if up and url.startswith("https://"):
                r = await c.get("http://" + url[8:])
                safe = r.status_code in (301, 302, 307, 308) and r.headers.get("location", "").startswith("https://")
    except (httpx.HTTPError, OSError, ValueError):
        pass
    _SEEN[url] = (time.time(), up, safe)
    return up, safe


def _stats_names(out: str) -> dict[str, dict]:
    res = {}
    for line in out.splitlines():
        a = line.strip().split("|")
        if len(a) >= 5:
            res[a[0]] = {"cpu": a[1], "mem": a[2], "memPct": a[3], "net": a[4]}
    return res


async def live(pid: str) -> dict[str, dict]:
    """service → {state, health, status, ports, cpu, mem, memPct, net} from the server."""
    code, out = await O.ssh(None, O.compose_cmd(pid, O.app_port(pid), "ps", "-a", "--format", "json") + " 2>/dev/null", timeout=60)
    rows = DT.parse_json_lines(out) if code == 0 else []
    res: dict[str, dict] = {}
    names: dict[str, str] = {}
    for r in rows:
        sv = r.get("Service") or r.get("Name")
        pubs = [f"{x.get('PublishedPort')}→{x.get('TargetPort')}" for x in (r.get("Publishers") or []) if x.get("PublishedPort")]
        res[sv] = {"state": (r.get("State") or "").lower(), "health": (r.get("Health") or "").lower(), "status": r.get("Status") or "",
                   "published": sorted(set(pubs))}
        names[r.get("Name") or ""] = sv
    if names:
        arg = " ".join(n for n in names if re.fullmatch(r"[A-Za-z0-9_.-]+", n))
        code, out = await O.ssh(None, f"sudo docker stats --no-stream --format '{{{{.Name}}}}|{{{{.CPUPerc}}}}|{{{{.MemUsage}}}}|{{{{.MemPerc}}}}|{{{{.NetIO}}}}' {arg} 2>/dev/null", timeout=40)
        for nm, st in _stats_names(out).items():
            if nm in names and names[nm] in res:
                res[names[nm]].update(st)
    return res


def guess_links(nodes: list[dict], edges: list[dict], cmap: dict[str, str]) -> list[dict]:
    out = []
    kinds = {n["id"]: classify(n) for n in nodes}
    for e in edges:
        a, b = cmap.get(e["from"]), cmap.get(e["to"])
        if not a or not b or a == b:
            continue
        kind = "sql" if kinds.get(e["to"]) == "database" else "http"
        label = {"proxy": "proxies to", "depends": "needs", "env": "uses"}.get(e.get("kind"), "")
        out.append({"from": a, "to": b, "label": label, "kind": kind})
    return out


async def sync_cards(pid: str, p: dict, w: Path) -> tuple[dict, list[str]]:
    """Add a card (and its links) for every container that has none. Returns the board and the names that were added."""
    board = p.get("board") or {}
    g = DT.load(w).get("graph") or {}
    nodes = g.get("nodes") or []
    if not nodes:
        return board, []
    cards = list(board.get("cards") or [])
    cmap = match_cards(nodes, cards)
    added = []
    taken = {c["id"] for c in cards}
    for n in nodes:
        if n["id"] in cmap:
            continue
        cid = clean_id(n["id"]) or "svc"
        while cid in taken:
            cid += "-c"
        taken.add(cid)
        cat = classify(n)
        cards.append({"id": cid, "category": cat, "name": pretty(n), "layer": CAT_LAYER.get(cat, 2),
                      "why": f"Runs as the “{n['id']}” container" + (f" ({n['image']})" if n.get("image") else "") + " — added from docker-compose.",
                      "alternatives": [], "pos": None, "rot": None, "pos2d": None})
        cmap[n["id"]] = cid
        added.append(pretty(n))
    links = list(board.get("links") or [])
    have = {(l["from"], l["to"]) for l in links}
    for l in guess_links(nodes, g.get("edges") or [], cmap):
        if (l["from"], l["to"]) not in have and (l["to"], l["from"]) not in have:
            links.append(l)
            have.add((l["from"], l["to"]))
            added.append(f"link {l['from']}→{l['to']}")
    if not added:
        return board, []
    nb = normalize_board({**board, "cards": cards, "links": links[:80]})
    await call("projects", "PUT", f"/projects/{pid}/board", json=nb)
    return nb, added


def public_url(pid: str) -> str:
    try:
        return "https://" + O.site_host(pid)
    except Exception:
        return ""


async def probe(pid: str, method: str, path: str, body: str | None, headers: dict | None) -> dict:
    """One test request to the public address from this PC (the real route: DNS → HTTPS → Caddy → app)."""
    import httpx
    base = public_url(pid)
    if not base:
        return {"ok": False, "error": "No public address yet — deploy first."}
    if not path.startswith("/"):
        path = "/" + path
    hdrs = {str(k)[:60]: str(v)[:400] for k, v in (headers or {}).items() if re.fullmatch(r"[A-Za-z0-9-]{1,60}", str(k))}
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=False) as cx:
            r = await cx.request(method, base + path, content=(body or "").encode("utf-8") if body else None, headers=hdrs)
    except httpx.HTTPError as e:
        return {"ok": False, "url": base + path, "ms": int((time.time() - t0) * 1000), "error": f"{type(e).__name__}: {str(e)[:200]}"}
    txt = r.text[:2500]
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "location", "server", "set-cookie", "content-length", "cache-control")}
    return {"ok": r.status_code < 400, "status": r.status_code, "ms": int((time.time() - t0) * 1000), "url": base + path,
            "headers": keep, "body": txt, "truncated": len(r.text) > 2500}
