"""One architecture for the project and for DevOps.

The Architecture tab (board cards) and the DevOps tab (docker containers) describe the same system. Here they are tied together:
- every docker service is matched with a board card (by name, image or role);
- a service that has no card yet gets one (and its links), so the Architecture tab always shows what really runs;
- a card that has no container is reported as "not deployed yet" (the next update adds it);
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
INPROC = ("engine", "auth", "backend", "ai", "other", "platform")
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
        host["modules"] = [{"id": c["id"], "name": c["name"], "category": c.get("category")} for c in cards
                           if c["id"] not in linked and c.get("category") in INPROC]
        linked |= {m["id"] for m in host["modules"]}
    missing = [{"id": c["id"], "name": c["name"], "category": c.get("category")} for c in cards if c["id"] not in linked]
    od = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {})
    return {"nodes": nodes, "edges": g.get("edges") or [], "entry": g.get("entry"), "notDeployed": missing if nodes else [],
            "deployed": bool(nodes) and bool(od.get("ok") and not od.get("deleted")), "endpoints": (p.get("board") or {}).get("endpoints") or []}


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
