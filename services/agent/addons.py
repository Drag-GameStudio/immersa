"""DevOps → Add-ons: free side services you can install on the active server (or connect from outside) — with what each one can take over."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx

from . import oracle as O
from . import optimize as OP
from . import servers as SV

RELOAD = "sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"
STORE = O.OCI_DIR / "addons.json"


class AddonError(RuntimeError):
    pass


def _load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def cloudflare_token() -> str:
    return (_load().get("cloudflare") or {}).get("token") or ""


# id, title, text, where, extra
CATALOG = [
    {"id": "caddy", "group": "server", "title": "Caddy", "text": "Automatic HTTPS and routing for every app on the server.", "auto": True},
    {"id": "postgres", "group": "server", "title": "PostgreSQL", "text": "One database server; every app gets its own database and user.", "container": "vrsb-pg", "optimize": True},
    {"id": "redis", "group": "server", "title": "Redis", "text": "One cache/queue server; every app gets its own database number and user.", "container": "vrsb-redis", "optimize": True},
    {"id": "kuma", "group": "server", "title": "Uptime Kuma", "text": "Is each app up? A dashboard with alerts (e-mail, Telegram…).", "container": "vrsb-kuma", "ram": 1500, "site": "kuma", "port": 13001},
    {"id": "beszel", "group": "server", "title": "Beszel", "text": "CPU, memory and disk metrics per container.", "container": "vrsb-beszel", "ram": 1500, "site": "beszel", "port": 18090},
    {"id": "backups", "group": "server", "title": "Backups (restic)", "text": "Every night: a PostgreSQL dump and all app volumes, kept as 7 daily + 4 weekly copies."},
    {"id": "cf_pages", "group": "outside", "title": "Cloudflare Pages", "text": "Static frontends (React/Vue/Svelte build, Astro, landing pages) with CDN and HTTPS.", "cf": True},
    {"id": "cf_dns", "group": "outside", "title": "Cloudflare DNS, SSL, DDoS protection", "text": "For your own domain: DNS, a free certificate and protection in front of the server.", "cf": True},
    {"id": "cf_r2", "group": "outside", "title": "Cloudflare R2", "text": "User files and media, or backups stored off the server.", "cf": True},
]
CF_LINKS = {"signup": "https://dash.cloudflare.com/sign-up", "login": "https://dash.cloudflare.com/login",
            "token": "https://dash.cloudflare.com/profile/api-tokens"}

BACKUP_SH = r"""#!/bin/bash
set -e
B="$HOME/vrsb-backups"; mkdir -p "$B/dump"
if sudo docker ps --format '{{.Names}}' | grep -qx vrsb-pg; then sudo docker exec vrsb-pg pg_dumpall -U postgres > "$B/dump/pg.sql"; fi
R="-v $B:/b -e RESTIC_REPOSITORY=/b/repo -e RESTIC_PASSWORD_FILE=/b/pw"
sudo docker run --rm $R -v /var/lib/docker/volumes:/data:ro restic/restic backup --tag vrsb -q --exclude /data/backingFsBlockDev --exclude /data/metadata.db /data /b/dump
sudo docker run --rm $R restic/restic forget --keep-daily 7 --keep-weekly 4 --prune -q
date +%s > "$B/last"; sudo du -sh "$B/repo" | cut -f1 > "$B/size"
"""


def server() -> dict:
    sid = O.state().get("hostId")
    if not sid:
        raise AddonError("Make a server active first (Servers → Check → Set up)")
    s = SV.get(sid)
    if s.get("status") != "ready":
        raise AddonError("The active server is not Ready yet (Servers → Check → Set up)")
    return s


SNAP = r"""sudo docker ps -a --format 'C|{{.Names}}|{{.State}}'
echo "V|$(sudo docker volume ls -q | wc -l)"
[ -f ~/vrsb-backups/backup.sh ] && echo "B|script"
crontab -l 2>/dev/null | grep -q vrsb-backups && echo "B|cron"
[ -f ~/vrsb-backups/last ] && echo "L|$(cat ~/vrsb-backups/last)|$(cat ~/vrsb-backups/size 2>/dev/null)"
true"""


async def snapshot(s: dict) -> dict:
    code, out = await OP.sh(s, SNAP, timeout=60)
    snap: dict = {"containers": {}, "volumes": 0, "backups": {"script": False, "cron": False, "last": 0, "size": ""}}
    for line in out.splitlines():
        p = line.strip().split("|")
        if p[0] == "C" and len(p) >= 3:
            snap["containers"][p[1]] = p[2]
        elif p[0] == "V" and len(p) >= 2 and p[1].isdigit():
            snap["volumes"] = int(p[1])
        elif p[0] == "B" and len(p) >= 2:
            snap["backups"][p[1]] = True
        elif p[0] == "L" and len(p) >= 2 and p[1].isdigit():
            snap["backups"]["last"] = int(p[1])
            snap["backups"]["size"] = p[2] if len(p) > 2 else ""
    return snap


def _site(s: dict, sub: str) -> str:
    return f"https://{sub}.{s['host'].replace('.', '-')}.sslip.io"


def _apps(projects: list[dict]) -> list[dict]:
    ports = O.state().get("ports") or {}
    out = []
    for p in projects:
        if p["id"] in ports:
            try:
                url = "https://" + O.site_host(p["id"])
            except (KeyError, AttributeError):
                url = ""
            out.append({"id": p["id"], "title": p.get("title") or p["id"], "url": url})
    return out


def _movable(a: dict, snap: dict, apps: list[dict], projects: list[dict]) -> list[str]:
    n = len(snap["containers"])
    if a["id"] == "caddy":
        return [f"HTTPS for {len(apps)} app(s) on this server"] if apps else []
    if a["id"] in ("postgres", "redis"):
        return ["Databases of apps that now run their own: Optimize finds them and moves them (with your permission)"]
    if a["id"] == "kuma":
        return [f"Watch {x['title']} — {x['url']}" for x in apps] or ["Watch every app's address once an app is deployed"]
    if a["id"] == "beszel":
        return [f"All {n} containers on this server (add this server inside Beszel)"]
    if a["id"] == "backups":
        pg = "vrsb-pg" in snap["containers"]
        return [f"{snap['volumes']} Docker volume(s) with all apps' data" + (" and the shared PostgreSQL" if pg else "")]
    if a["id"] == "cf_pages":
        fe = [p.get("title") or p["id"] for p in projects if any((c.get("category") or "") == "frontend" for c in (p.get("board") or {}).get("cards", []))]
        return [f"Frontend of {t}" for t in fe] or ["Static frontends — none of your apps has a separate one yet"]
    if a["id"] == "cf_dns":
        return ["The address of any app (Domain tab → your own domain)"]
    if a["id"] == "cf_r2":
        return ["Backups copied off the server, user uploads and media"]
    return []


async def listing(projects: list[dict]) -> dict:
    cf = _load().get("cloudflare") or {}
    base = {"cloudflare": {"connected": bool(cf.get("token")), "who": cf.get("who", ""), "links": CF_LINKS}}
    try:
        s = server()
    except (AddonError, SV.ServerError) as e:
        return {**base, "server": None, "why": str(e), "items": [_item(a, {"containers": {}, "volumes": 0, "backups": {}}, None, [], projects, cf) for a in CATALOG]}
    snap = await snapshot(s)
    apps = _apps(projects)
    return {**base, "server": {"id": s["id"], "name": s.get("name") or s["host"], "host": s["host"], "ram": s.get("ram") or 0}, "apps": apps,
            "items": [_item(a, snap, s, apps, projects, cf) for a in CATALOG]}


def _item(a: dict, snap: dict, s: dict | None, apps: list[dict], projects: list[dict], cf: dict) -> dict:
    cont = snap["containers"]
    it = {"id": a["id"], "group": a["group"], "title": a["title"], "text": a["text"], "movable": _movable(a, snap, apps, projects) if s or a.get("cf") else [],
          "status": "off", "url": "", "note": "", "optimize": bool(a.get("optimize")), "cf": bool(a.get("cf")), "canInstall": False, "canRemove": False}
    if a.get("cf"):
        it["status"] = "connected" if cf.get("token") else "needs-account"
        return it
    if a["id"] == "caddy":
        it["status"] = "on" if cont.get("vrsb-edge") == "running" else "off"
        it["note"] = "installed by Set up"
        return it
    if not s:
        it["note"] = "needs a Ready server"
        return it
    if a["id"] == "backups":
        b = snap["backups"]
        it["status"] = "on" if b.get("script") and b.get("cron") else "off"
        if b.get("last"):
            it["note"] = f"{b.get('size') or '?'} on this server"
            it["lastBackup"] = b["last"]
        it["canInstall"], it["canRemove"] = it["status"] == "off", it["status"] == "on"
        return it
    state = cont.get(a["container"])
    it["status"] = "on" if state == "running" else ("stopped" if state else "off")
    if a.get("site") and state:
        it["url"] = _site(s, a["site"])
    ram, need = s.get("ram") or 0, a.get("ram") or 0
    if need and ram and ram < need and not state:
        it["note"] = f"this server has {ram} MB RAM — it will be tight (recommended {need}+ MB)"
    it["canInstall"] = not state or state != "running"
    it["canRemove"] = bool(state) and a["id"] in ("kuma", "beszel")
    return it


# ---------------- install / remove ----------------
async def _site_on(s: dict, sub: str, port: int) -> None:
    host = f"{sub}.{s['host'].replace('.', '-')}.sslip.io"
    code, out = await OP.sh(s, f"printf '%s {{\\n\\treverse_proxy 127.0.0.1:{port}\\n}}\\n' '{host}' > ~/vrsb-edge/sites/{sub}.caddy && {RELOAD}", timeout=90)
    if code != 0:
        raise AddonError("Could not set up the HTTPS address:\n" + out[-300:])


async def install(aid: str, projects: list[dict]) -> str:
    s = server()
    a = next((x for x in CATALOG if x["id"] == aid), None)
    if not a or a.get("cf") or a.get("auto"):
        raise AddonError("This add-on is not installed on the server")
    try:
        if aid == "postgres":
            return await OP.ensure_pg(s)
        if aid == "redis":
            return await OP.ensure_redis(s)
        if aid == "kuma":
            cmd = (f"sudo docker rm -f vrsb-kuma >/dev/null 2>&1; sudo docker run -d --name vrsb-kuma --restart unless-stopped -p 127.0.0.1:{a['port']}:3001 "
                   "-v vrsb_kuma_data:/app/data louislam/uptime-kuma:1 2>&1 | tail -2; sleep 2; sudo docker ps --format '{{.Names}}' | grep -qx vrsb-kuma && echo UP")
            code, out = await OP.sh(s, cmd, timeout=420)
            if "UP" not in out:
                raise AddonError("Uptime Kuma did not start:\n" + out[-300:])
            await _site_on(s, "kuma", a["port"])
            return f"Uptime Kuma is running at {_site(s, 'kuma')} — open it NOW and create the admin account (until then anyone who opens it could)."
        if aid == "beszel":
            cmd = (f"sudo docker rm -f vrsb-beszel >/dev/null 2>&1; sudo docker run -d --name vrsb-beszel --restart unless-stopped -p 127.0.0.1:{a['port']}:8090 "
                   "-v vrsb_beszel_data:/beszel_data henrygd/beszel 2>&1 | tail -2; sleep 2; sudo docker ps --format '{{.Names}}' | grep -qx vrsb-beszel && echo UP")
            code, out = await OP.sh(s, cmd, timeout=420)
            if "UP" not in out:
                raise AddonError("Beszel did not start:\n" + out[-300:])
            await _site_on(s, "beszel", a["port"])
            return f"Beszel is running at {_site(s, 'beszel')} — open it NOW and create the admin account, then use “Add system” for this server."
        if aid == "backups":
            return await _install_backups(s)
    except OP.OptError as e:
        raise AddonError(str(e))
    raise AddonError("Unknown add-on")


async def _install_backups(s: dict) -> str:
    cmd = f"""set -e
command -v crontab >/dev/null || {{ echo NOCRON; exit 0; }}
B="$HOME/vrsb-backups"; mkdir -p "$B/dump"; chmod 700 "$B"
[ -f "$B/pw" ] || (umask 077; openssl rand -hex 24 > "$B/pw")
cat > "$B/backup.sh" <<'EOF_SCRIPT'
{BACKUP_SH}EOF_SCRIPT
chmod 700 "$B/backup.sh"
R="-v $B:/b -e RESTIC_REPOSITORY=/b/repo -e RESTIC_PASSWORD_FILE=/b/pw"
sudo docker run --rm $R restic/restic cat config >/dev/null 2>&1 || sudo docker run --rm $R restic/restic init 2>&1 | tail -1
(crontab -l 2>/dev/null | grep -v vrsb-backups; echo "30 3 * * * $B/backup.sh >> $B/log 2>&1 # vrsb-backups") | crontab -
"$B/backup.sh" && echo BACKUP_OK"""
    code, out = await OP.sh(s, cmd, timeout=900)
    if "NOCRON" in out:
        raise AddonError("This server has no cron. Install it first (sudo apt install cron), then press Install again.")
    if "BACKUP_OK" not in out:
        raise AddonError("The first backup failed:\n" + out[-400:])
    return "Backups are on: the first copy is made, then one every night at 03:30. They are stored on this same server (~/vrsb-backups) — copy them off the server too (Cloudflare R2) to survive losing it."


async def run_backup() -> str:
    s = server()
    code, out = await OP.sh(s, '"$HOME/vrsb-backups/backup.sh" && echo BACKUP_OK', timeout=900)
    if "BACKUP_OK" not in out:
        raise AddonError("The backup failed:\n" + out[-400:])
    return "A new backup copy is made."


async def remove(aid: str) -> str:
    s = server()
    if aid in ("kuma", "beszel"):
        code, out = await OP.sh(s, f"sudo docker rm -f vrsb-{aid} >/dev/null 2>&1; rm -f ~/vrsb-edge/sites/{aid}.caddy; {RELOAD} >/dev/null 2>&1; echo done", timeout=90)
        return "Removed. Its data volume is kept, so installing it again brings everything back."
    if aid == "backups":
        await OP.sh(s, "(crontab -l 2>/dev/null | grep -v vrsb-backups) | crontab - ; echo done", timeout=60)
        return "The nightly schedule is off. The copies already made stay in ~/vrsb-backups."
    raise AddonError("This add-on cannot be removed here")


# ---------------- Cloudflare (from outside) ----------------
async def cf_connect(token: str) -> dict:
    token = token.strip()
    if len(token) < 20 or re.search(r"\s", token):
        raise AddonError("That does not look like a Cloudflare API token")
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False) as c:
            r = await c.get("https://api.cloudflare.com/client/v4/user/tokens/verify", headers={"Authorization": f"Bearer {token}"})
        d = r.json()
    except (httpx.HTTPError, ValueError):
        raise AddonError("Could not reach Cloudflare to check the token")
    if not d.get("success") or (d.get("result") or {}).get("status") != "active":
        raise AddonError("Cloudflare says this token is not valid or not active")
    s = _load()
    s["cloudflare"] = {"token": token, "who": (d.get("result") or {}).get("id", "")[:8]}
    _save(s)
    return {"connected": True}


def cf_disconnect() -> None:
    s = _load()
    s.pop("cloudflare", None)
    _save(s)
