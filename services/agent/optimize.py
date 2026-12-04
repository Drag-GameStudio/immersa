"""Server optimization: one shared Postgres / Redis for every app on a server instead of one copy per app.

scan()    — read-only look at a server: memory, disk, containers per app, what is duplicated, what a change would save.
ensure_*  — start the shared containers (network vrsb-shared, container vrsb-pg / vrsb-redis); safe to repeat.
db_create / db_import — give one app its own database + login inside the shared Postgres and copy its data over.
The admin password of the shared Postgres lives only on the server (~/vrsb-shared/pg.env, mode 600). Per-app logins are
saved in the app's secret store (Immersa → DevOps → Secrets) — Claude sees their names only.
"""
from __future__ import annotations

import re
import secrets
import shlex

from . import hosting as H
from . import servers as S

NET, PG, REDIS = "vrsb-shared", "vrsb-pg", "vrsb-redis"
KINDS = (("postgres", r"postgres|postgis|timescale|pgvector"), ("mysql", r"mysql|mariadb"), ("redis", r"redis|valkey"),
         ("mongo", r"mongo"), ("rabbitmq", r"rabbitmq"))
BASE_MB = {"postgres": 120, "redis": 15}  # what the shared one costs by itself, roughly
AUTOMATED = ("postgres", "redis")


class OptError(RuntimeError):
    pass


def kind_of(image: str) -> str:
    img = image.lower().split("/")[-1]
    for k, rx in KINDS:
        if re.search(rx, img):
            return k
    return ""


def _mb(txt: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", txt.strip())
    if not m:
        return 0.0
    v = float(m.group(1))
    return v / 1024 if m.group(2).startswith("K") else v * 1024 if m.group(2).startswith("G") else v


def ident(s: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", s.lower())[:40].strip("_") or "app"


def _user(s: dict) -> str:
    return s.get("deployUser") or s["user"]


async def sh(s: dict, cmd: str, inp: str | None = None, timeout: float = 120) -> tuple[int, str]:
    return await S.run(s, cmd, inp=inp, timeout=timeout, user=_user(s))


# ---------------- scan ----------------
SNAP = r"""echo '##MEM'; free -m | awk 'NR==2{print $2,$3} NR==3{print $2,$3}'
echo '##DISK'; df -m / | awk 'NR==2{print $2,$3}'
echo '##PS'; sudo docker ps -a --format '{{.Names}}|{{.Image}}|{{.State}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.service"}}'
echo '##STATS'; sudo docker stats --no-stream --format '{{.Name}}|{{.MemUsage}}|{{.CPUPerc}}'
echo '##VOL'; sudo docker system df --format '{{.Type}}|{{.Size}}|{{.Reclaimable}}'"""


def parse_snapshot(out: str) -> dict:
    sec: dict[str, list[str]] = {}
    cur = ""
    for line in out.splitlines():
        if line.startswith("##"):
            cur = line[2:].strip()
            sec[cur] = []
        elif cur and line.strip():
            sec[cur].append(line.strip())
    num = lambda l: [int(x) for x in re.findall(r"\d+", l)]
    mem = num(sec.get("MEM", [""])[0]) if sec.get("MEM") else []
    swap = num(sec["MEM"][1]) if len(sec.get("MEM", [])) > 1 else []
    disk = num(sec.get("DISK", [""])[0]) if sec.get("DISK") else []
    stats = {}
    for l in sec.get("STATS", []):
        p = l.split("|")
        if len(p) >= 3:
            stats[p[0]] = (_mb(p[1].split("/")[0]), float(p[2].strip("%") or 0) if re.match(r"[\d.]+%", p[2]) else 0.0)
    cons = []
    for l in sec.get("PS", []):
        p = l.split("|")
        if len(p) >= 5:
            mem_mb, cpu = stats.get(p[0], (0.0, 0.0))
            cons.append({"name": p[0], "image": p[1], "state": p[2], "project": p[3], "service": p[4], "memMb": round(mem_mb, 1),
                         "cpu": cpu, "kind": kind_of(p[1])})
    return {"memTotal": mem[0] if mem else 0, "memUsed": mem[1] if len(mem) > 1 else 0, "swapTotal": swap[0] if swap else 0,
            "swapUsed": swap[1] if len(swap) > 1 else 0, "diskTotal": disk[0] if disk else 0, "diskUsed": disk[1] if len(disk) > 1 else 0,
            "containers": cons}


def analyze(snap: dict, projects: list[dict], host: str) -> dict:
    """Group the containers by app and work out what could be shared. projects — the Immersa projects (meta.deploy.oracle.ip tells the server)."""
    names = {H.project_name(p["id"]): p for p in projects if (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}).get("ip") == host}
    apps: dict[str, dict] = {}
    other = []
    shared = {"postgres": False, "redis": False}
    for c in snap["containers"]:
        if c["name"] == PG:
            shared["postgres"] = c["state"] == "running"
            continue
        if c["name"] == REDIS:
            shared["redis"] = c["state"] == "running"
            continue
        p = names.get(c["project"])
        if not p:
            if c["project"] != "vrsb-edge" and c["name"] != "vrsb-edge":
                other.append(c)
            continue
        a = apps.setdefault(p["id"], {"pid": p["id"], "title": p["title"], "memMb": 0.0, "containers": []})
        a["containers"].append(c)
        a["memMb"] = round(a["memMb"] + c["memMb"], 1)
    variants = []
    for kind, title, text in (("postgres", "One shared PostgreSQL", "Every app keeps its own database and login, but they all run in one Postgres container instead of one each."),
                              ("redis", "One shared Redis", "Cache/queue server shared by all apps (each app gets its own database number).")):
        cands = []
        for a in apps.values():
            for c in a["containers"]:
                if c["kind"] == kind:
                    cands.append({"pid": a["pid"], "title": a["title"], "container": c["name"], "service": c["service"], "image": c["image"], "memMb": c["memMb"],
                                  "blocked": "uses extensions (PostGIS/Timescale/pgvector) that the shared PostgreSQL does not have" if re.search(r"postgis|timescale|pgvector", c["image"].lower()) else ""})
        used = sum(x["memMb"] for x in cands)
        saves = max(0, round(used - (0 if shared[kind] else BASE_MB[kind])))
        variants.append({"id": kind, "title": title, "text": text, "projects": cands, "running": shared[kind], "savesMb": saves,
                         "recommended": len(cands) >= 2 or saves > 0})
    variants.append({"id": "cleanup", "title": "Clean up unused Docker data", "text": "Removes stopped containers, unused images and build cache. Running apps are not touched.",
                     "projects": [], "running": False, "savesMb": 0, "recommended": True})
    notes = []
    for kind in ("mysql", "mongo", "rabbitmq"):
        n = [(a["title"], c["name"]) for a in apps.values() for c in a["containers"] if c["kind"] == kind]
        if len(n) >= 2:
            notes.append(f"{len(n)} apps run their own {kind} ({', '.join(t for t, _ in n)}). Sharing it is not automated yet — ask Claude in the chat if you want it done by hand.")
    return {"apps": list(apps.values()), "other": other, "variants": variants, "notes": notes, "shared": shared,
            "totals": {k: snap[k] for k in ("memTotal", "memUsed", "swapTotal", "swapUsed", "diskTotal", "diskUsed")}}


async def scan(s: dict, projects: list[dict]) -> dict:
    code, out = await sh(s, SNAP, timeout=90)
    if code != 0 and "##PS" not in out:
        raise OptError("Could not read the server: " + out[-300:])
    return analyze(parse_snapshot(out), projects, s["host"]) | {"serverId": s["id"], "name": s["name"], "host": s["host"]}


# ---------------- shared containers ----------------
def _pg_major(images: list[str]) -> int:
    best = 16
    for i in images:
        m = re.search(r":(\d{2})", i)
        if m:
            best = max(best, int(m.group(1)))
    return min(best, 17)


async def ensure_net(s: dict) -> None:
    code, out = await sh(s, f"sudo docker network inspect {NET} >/dev/null 2>&1 || sudo docker network create {NET}", timeout=60)
    if code != 0:
        raise OptError("Could not create the shared Docker network: " + out[-300:])


async def ensure_pg(s: dict, images: list[str] | None = None) -> str:
    await ensure_net(s)
    v = _pg_major(images or [])
    script = f"""set -e
if ! sudo docker ps -a --format '{{{{.Names}}}}' | grep -qx {PG}; then
  mkdir -p ~/vrsb-shared; chmod 700 ~/vrsb-shared
  [ -f ~/vrsb-shared/pg.env ] || (umask 077; echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" > ~/vrsb-shared/pg.env)
  sudo docker run -d --name {PG} --restart unless-stopped --network {NET} --env-file ~/vrsb-shared/pg.env \\
    -v vrsb_pg_data:/var/lib/postgresql/data --shm-size 128m postgres:{v}-alpine \\
    -c shared_buffers=64MB -c max_connections=80 -c work_mem=4MB >/dev/null
else
  sudo docker start {PG} >/dev/null 2>&1 || true
  sudo docker network connect {NET} {PG} >/dev/null 2>&1 || true
fi
for i in $(seq 1 40); do sudo docker exec {PG} pg_isready -U postgres >/dev/null 2>&1 && echo READY && exit 0; sleep 2; done
echo NOTREADY"""
    code, out = await sh(s, script, timeout=420)
    if "READY" not in out or "NOTREADY" in out:
        raise OptError("The shared PostgreSQL did not start:\n" + out[-400:])
    _save_shared(s["id"], pg=True)
    return f"shared PostgreSQL {v} is running (container {PG})"


async def ensure_redis(s: dict) -> str:
    await ensure_net(s)
    script = f"""set -e
if ! sudo docker ps -a --format '{{{{.Names}}}}' | grep -qx {REDIS}; then
  sudo docker run -d --name {REDIS} --restart unless-stopped --network {NET} -v vrsb_redis_data:/data redis:7-alpine \\
    redis-server --appendonly yes --maxmemory 128mb --maxmemory-policy noeviction >/dev/null
else
  sudo docker start {REDIS} >/dev/null 2>&1 || true
  sudo docker network connect {NET} {REDIS} >/dev/null 2>&1 || true
fi
for i in $(seq 1 20); do [ "$(sudo docker exec {REDIS} redis-cli ping 2>/dev/null)" = PONG ] && echo READY && exit 0; sleep 1; done
echo NOTREADY"""
    code, out = await sh(s, script, timeout=240)
    if "READY" not in out or "NOTREADY" in out:
        raise OptError("The shared Redis did not start:\n" + out[-400:])
    _save_shared(s["id"], redisOn=True)
    return f"shared Redis is running (container {REDIS})"


# ---------------- per app ----------------
def _shared(s: dict) -> dict:
    return (S.get(s["id"]).get("shared") or {})


def _save_shared(sid: str, **kv) -> None:
    S.update(sid, shared={**(S.get(sid).get("shared") or {}), **kv})


async def db_create(s: dict, pid: str, w, work_dir: str) -> dict:
    """Own database + login for one app in the shared Postgres. Idempotent. Returns variable names only (values go to the secret store)."""
    from . import secrets_store as SS
    name = ident(pid)
    have = SS.load_user(w)
    pw = have.get("SHARED_DB_PASSWORD") or secrets.token_hex(16)
    sql = (f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{name}') THEN CREATE ROLE \"{name}\" LOGIN PASSWORD '{pw}'; "
           f"ELSE ALTER ROLE \"{name}\" PASSWORD '{pw}'; END IF; END $$;\n"
           f"SELECT 'CREATE DATABASE \"{name}\" OWNER \"{name}\"' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='{name}')\\gexec\n")
    code, out = await sh(s, f"sudo docker exec -i {PG} psql -U postgres -v ON_ERROR_STOP=1 -q", inp=sql, timeout=90)
    if code != 0:
        raise OptError("Could not create the database in the shared Postgres: " + out[-300:].replace(pw, "***"))
    vals = {"SHARED_DB_HOST": PG, "SHARED_DB_PORT": "5432", "SHARED_DB_NAME": name, "SHARED_DB_USER": name, "SHARED_DB_PASSWORD": pw,
            "SHARED_DB_URL": f"postgresql://{name}:{pw}@{PG}:5432/{name}"}
    for k, v in vals.items():
        SS.put(work_dir, w, k, v)
    dbs = {**(_shared(s).get("dbs") or {}), pid: name}
    _save_shared(s["id"], dbs=dbs)
    return {"names": list(vals), "database": name}


async def _old_container(s: dict, project: str, service: str) -> str:
    code, out = await sh(s, f"sudo docker ps -a --filter label=com.docker.compose.project={shlex.quote(project)} "
                            f"--filter label=com.docker.compose.service={shlex.quote(service)} --format '{{{{.Names}}}}' | head -1", timeout=40)
    n = out.strip().splitlines()[0].strip() if out.strip() else ""
    if not n:
        raise OptError(f"No container found for service “{service}” of this app (is the old database still deployed?)")
    return n


async def db_import(s: dict, pid: str, service: str, old_db: str = "", old_user: str = "") -> str:
    """Copy the data of the app's own Postgres (compose service `service`) into its database in the shared Postgres."""
    name = ident(pid)
    old = await _old_container(s, H.project_name(pid), service)
    q = shlex.quote
    code, env = await sh(s, f"sudo docker exec {q(old)} printenv POSTGRES_USER POSTGRES_DB 2>/dev/null; true", timeout=40)
    ev = env.strip().splitlines()
    user = old_user or (ev[0].strip() if ev else "") or "postgres"
    db = old_db or (ev[1].strip() if len(ev) > 1 else "") or user
    # extensions are created by the superuser first (the app login may not be allowed to), then dropped from the dump
    code, ext = await sh(s, f"sudo docker exec {q(old)} psql -U {q(user)} -d {q(db)} -tA -c \"SELECT extname FROM pg_extension WHERE extname<>'plpgsql'\"", timeout=60)
    for e in [x.strip() for x in ext.splitlines() if re.fullmatch(r"[A-Za-z0-9_\-]+", x.strip())]:
        c2, o2 = await sh(s, f"sudo docker exec {PG} psql -U postgres -d {name} -c 'CREATE EXTENSION IF NOT EXISTS \"{e}\"'", timeout=60)
        if c2 != 0:
            raise OptError(f"The old database uses the extension “{e}”, which the shared PostgreSQL does not have. Nothing was copied.\n{o2[-200:]}")
    cmd = (f"set -o pipefail; sudo docker exec {q(old)} pg_dump -U {q(user)} -d {q(db)} --no-owner --no-privileges "
           f"| grep -v -E '^(CREATE EXTENSION|COMMENT ON EXTENSION)' "
           f"| sudo docker exec -i {PG} psql -U {name} -d {name} -v ON_ERROR_STOP=1 -q")
    code, out = await sh(s, f"bash -c {q(cmd)}", timeout=3600)
    if code != 0:
        raise OptError("Copying the data failed (the old database is untouched):\n" + out[-500:])
    cnt = "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')"
    _, a = await sh(s, f"sudo docker exec {q(old)} psql -U {q(user)} -d {q(db)} -tA -c {q(cnt)}", timeout=60)
    _, b = await sh(s, f"sudo docker exec {PG} psql -U {name} -d {name} -tA -c {q(cnt)}", timeout=60)
    a, b = a.strip().splitlines()[-1:] or ["?"], b.strip().splitlines()[-1:] or ["?"]
    if a[0] != b[0]:
        raise OptError(f"Tables in the old database: {a[0]}, in the new one: {b[0]} — the copy is incomplete. The old database is untouched.")
    return f"copied {a[0]} tables from {old} ({db}) into the shared database “{name}”. The old data volume is kept until you remove it."


async def redis_assign(s: dict, pid: str, w, work_dir: str) -> dict:
    from . import secrets_store as SS
    idx = (_shared(s).get("redis") or {})
    if pid not in idx:
        used = set(idx.values())
        idx = {**idx, pid: next((i for i in range(1, 16) if i not in used), 0)}
        _save_shared(s["id"], redis=idx)
    n = idx[pid]
    for k, v in {"SHARED_REDIS_HOST": REDIS, "SHARED_REDIS_PORT": "6379", "SHARED_REDIS_DB": str(n), "SHARED_REDIS_URL": f"redis://{REDIS}:6379/{n}"}.items():
        SS.put(work_dir, w, k, v)
    return {"names": ["SHARED_REDIS_HOST", "SHARED_REDIS_PORT", "SHARED_REDIS_DB", "SHARED_REDIS_URL"], "db": n}


def project_prompt(p: dict, variants: list[str], found: list[dict]) -> str:
    """Claude's task for one app. found — its own db/cache containers (from the scan)."""
    own = "\n".join(f"- compose service “{c['service']}” ({c['image']}, ~{c['memMb']:.0f} MB)" for c in found) or "- (none found — look in docker-compose.yml)"
    steps = []
    if "postgres" in variants:
        steps.append("""POSTGRES
 a) `immersa-devops shared-db create` — makes this app's database and login in the shared Postgres (container vrsb-pg, Docker network vrsb-shared)
    and saves SHARED_DB_HOST / SHARED_DB_PORT / SHARED_DB_NAME / SHARED_DB_USER / SHARED_DB_PASSWORD / SHARED_DB_URL in the app's secrets (names only here).
 b) `immersa-devops shared-db import <old-postgres-service>` — copies the data from the app's current Postgres (the old container must still be running).
    If it fails, STOP, report why and change nothing else.
 c) Only after a successful import: edit docker-compose.yml — remove the app's own Postgres service (but NOT its volume definition), remove depends_on/healthcheck links to it,
    add the external network to the services that need the database:
      networks: { default: {}, shared: {} }   and at top level   networks: { shared: { external: true, name: vrsb-shared } }
    Point the app to the new database through ${SHARED_DB_URL} (or ${SHARED_DB_HOST}/${SHARED_DB_NAME}/${SHARED_DB_USER}/${SHARED_DB_PASSWORD}) in compose environment —
    use whichever variables the app's code already reads (check the code; if it expects DATABASE_URL, set DATABASE_URL: ${SHARED_DB_URL}; mind the driver prefix, e.g. postgresql+asyncpg://).
    Remove the old POSTGRES_* variables that are not needed any more.""")
    if "redis" in variants:
        steps.append("""REDIS
 a) `immersa-devops shared-redis` — assigns this app its own Redis database number and saves SHARED_REDIS_URL / SHARED_REDIS_HOST / SHARED_REDIS_PORT / SHARED_REDIS_DB.
 b) edit docker-compose.yml the same way: remove the app's own Redis service, join the external network vrsb-shared, set the app's Redis URL variable to ${SHARED_REDIS_URL}.
    Redis data is treated as a cache — it is not copied.""")
    return f"""You are optimizing ONE app on a shared server. Goal: this app must stop running its own database/cache containers and use the shared ones instead,
with NO change in how the app behaves and NO data loss.

The app's own containers that are being replaced:
{own}

Do exactly this, in order (one command per Bash call):
{chr(10).join(steps)}
FINAL: `immersa-devops config`, then `immersa-devops up`, then `immersa-devops test`. If the test is not green: read `immersa-devops logs`, fix the compose/env files, `up` and `test` again (max 4 rounds).

Rules:
- NEVER delete volumes or data, never run docker directly, never touch other apps, never ssh to the server — only the immersa-devops command.
- Do not put passwords into files: use the ${{SHARED_*}} variables, their values are stored by Immersa.
- Only the deploy files in the folder shown by `immersa-devops info` and, if the code hardcodes hosts, the minimum code change needed (tell me which).
Answer in 3–6 sentences: what was changed, whether the test is green, how much memory was freed if you can tell, and anything the owner must know."""
