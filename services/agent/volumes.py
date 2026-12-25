"""Docker data volumes of a project: a STABLE compose name, a list of volumes (this PC / server) and protection against a lost database.

Why: docker compose names its volumes "<compose project>_<volume>". The compose project name used to be derived from the Immersa project id.
When a project was re-created or re-imported from the same folder the id changed, the name changed and the app started on a NEW EMPTY volume
while the old data stayed on the machine unused. Now the name is pinned in the project folder (.immersa_cache/deploy/compose-name.json) and
survives a changed id; before a deploy Immersa also looks for data volumes that belong to nobody and asks what to do with them."""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from . import hosting as H
from . import oracle as O

NAME_FILE = "compose-name.json"
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
PREFIX = "vrsb-"


def _dir(p: dict) -> Path:
    return Path(p["workDir"]) / ".immersa_cache" / "deploy"


def read_pin(p: dict) -> dict:
    try:
        d = json.loads((_dir(p) / NAME_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("name") else {}
    except (OSError, ValueError):
        return {}


def write_pin(p: dict, name: str, **extra) -> dict:
    d = {**read_pin(p), **extra, "name": name, "pid": p["id"]}
    f = _dir(p) / NAME_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    H.PINNED[p["id"]] = name
    return d


def pin(p: dict, all_projects: list[dict] | None = None) -> str:
    """Remember (and return) the compose name of a project. Called whenever a project is loaded.
    - the folder already has a pinned name -> use it, even if the project id is different now (the old id is gone);
    - the folder was COPIED (the old project still exists on another folder) -> a new own name, so two apps never share data;
    - nothing yet and the deploy folder exists -> pin the current name (the one the app has been using so far)."""
    pid = p["id"]
    cur = read_pin(p)
    if cur:
        old = cur.get("pid")
        if old and old != pid and all_projects is not None:
            other = next((x for x in all_projects if x.get("id") == old), None)
            if other and str(other.get("workDir")) != str(p.get("workDir")):
                try:
                    write_pin(p, H.derive_name(pid), copiedFrom=cur["name"])
                except OSError:
                    pass
                return H.project_name(pid)
        if old != pid:
            try:
                write_pin(p, cur["name"], previousId=old)
            except OSError:
                pass
        H.PINNED[pid] = cur["name"]
        return cur["name"]
    if _dir(p).exists():
        try:
            write_pin(p, H.derive_name(pid))
        except OSError:
            pass
        return H.project_name(pid)
    return H.derive_name(pid)


def owned_names(projects: list[dict]) -> set[str]:
    """Compose names that belong to the projects that exist now (pinned or derived)."""
    out = set()
    for x in projects:
        out.add(H.derive_name(x["id"]))
        try:
            d = json.loads((Path(x["workDir"]) / ".immersa_cache" / "deploy" / NAME_FILE).read_text(encoding="utf-8"))
            if d.get("name"):
                out.add(d["name"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return out


def declared(w: Path) -> list[str]:
    """Names of the volumes in the top-level `volumes:` block of the compose file (no YAML library needed)."""
    text = ""
    for n in COMPOSE_FILES:
        f = w / n
        if f.exists():
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
            break
    out, inside, indent = [], False, None
    for line in text.splitlines():
        if re.match(r"^volumes:\s*(#.*)?$", line):
            inside, indent = True, None
            continue
        if not inside:
            continue
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            break
        ind = len(line) - len(line.lstrip())
        indent = ind if indent is None else indent
        m = re.match(r"^\s+([A-Za-z0-9_.-]+)\s*:", line)
        if m and ind == indent:
            out.append(m.group(1))
    return out


# ---------------- reading docker ----------------
def _json(text: str, default):
    try:
        return json.loads(text.strip())
    except ValueError:
        return default


def parse(inspect_out: str, ps_out: str, df_out: str) -> list[dict]:
    """Merge `docker volume inspect`, `docker ps -a` and `docker system df -v` into one list."""
    vols = _json(inspect_out, [])
    vols = vols if isinstance(vols, list) else []
    sizes = {}
    df = _json(df_out, [])
    for r in df if isinstance(df, list) else []:
        if isinstance(r, dict) and r.get("Name"):
            sizes[r["Name"]] = str(r.get("Size") or "")
    used: dict[str, list[tuple[str, str]]] = {}
    for line in ps_out.splitlines():
        parts = line.strip().split("|")
        if len(parts) < 3:
            continue
        for m in (x for x in parts[1].split(",") if x):
            used.setdefault(m, []).append((parts[0], parts[2]))
    rows = []
    for v in vols:
        if not isinstance(v, dict) or not v.get("Name"):
            continue
        lab = v.get("Labels") or {}
        n = v["Name"]
        us = used.get(n, [])
        rows.append({"name": n, "key": lab.get("com.docker.compose.volume") or "", "project": lab.get("com.docker.compose.project") or "",
                     "created": str(v.get("CreatedAt") or "")[:19], "size": sizes.get(n, ""),
                     "usedBy": sorted({c for c, _ in us}), "running": any(s == "running" for _, s in us)})
    return rows


async def raw(target: str) -> tuple[int, str, str, str]:
    """(code, inspect, ps, df) of this PC or of the selected server."""
    if target == "oracle":
        cmd = ("ids=$(sudo docker volume ls -q); if [ -z \"$ids\" ]; then echo '[]'; else sudo docker volume inspect $ids; fi; echo __PS__; "
               "sudo docker ps -a --no-trunc --format '{{.Names}}|{{.Mounts}}|{{.State}}'; echo __DF__; "
               "sudo docker system df -v --format '{{json .Volumes}}' 2>/dev/null || true")
        code, out = await O.ssh(None, cmd, timeout=90, keep=200000)
        a, _, rest = out.partition("__PS__")
        b, _, c = rest.partition("__DF__")
        return code, a, b, c
    exe = H.docker_exe() or "docker"
    cwd = Path(".")
    code, ids = await H.sh(None, [exe, "volume", "ls", "-q"], cwd, timeout=40, keep=100000)
    if code != 0:
        return code, ids, "", ""
    names = [x.strip() for x in ids.splitlines() if x.strip()]
    ins = "[]"
    if names:
        code, ins = await H.sh(None, [exe, "volume", "inspect", *names], cwd, timeout=60, keep=200000)
    _, ps = await H.sh(None, [exe, "ps", "-a", "--no-trunc", "--format", "{{.Names}}|{{.Mounts}}|{{.State}}"], cwd, timeout=40, keep=100000)
    _, df = await H.sh(None, [exe, "system", "df", "-v", "--format", "{{json .Volumes}}"], cwd, timeout=60, keep=200000)
    return code, ins, ps, df


def classify(rows: list[dict], mine: str, owned: set[str], keys: list[str]) -> list[dict]:
    """owner: this (belongs to this project) | other (another Immersa project) | orphan (looks like this app's data, belongs to nobody) | foreign."""
    for r in rows:
        proj = r["project"]
        if proj == mine:
            r["owner"] = "this"
        elif proj in owned:
            r["owner"] = "other"
        elif proj.startswith(PREFIX) and (not keys or r["key"] in keys):
            r["owner"] = "orphan"
        else:
            r["owner"] = "foreign"
    return rows


def orphans(rows: list[dict], skip: list[str]) -> list[dict]:
    """Unowned volumes of this app that the app could be using instead of its own EMPTY ones: only when this project has no volume with that key yet."""
    have = {r["key"] for r in rows if r["owner"] == "this"}
    return [r for r in rows if r["owner"] == "orphan" and r["key"] not in have and r["project"] not in skip]


def group(cands: list[dict]) -> list[dict]:
    g: dict[str, dict] = {}
    for r in cands:
        x = g.setdefault(r["project"], {"project": r["project"], "volumes": [], "created": r["created"]})
        x["volumes"].append({"name": r["name"], "key": r["key"], "size": r["size"]})
        x["created"] = max(x["created"], r["created"])
    return sorted(g.values(), key=lambda x: x["created"], reverse=True)


def sets(rows: list[dict], mine: str) -> list[dict]:
    """The data sets one can switch between: the one this project uses now + every unclaimed one (a set = all volumes of one compose name)."""
    g: dict[str, dict] = {}
    for r in rows:
        if r["owner"] in ("this", "orphan"):
            x = g.setdefault(r["project"], {"project": r["project"], "current": r["owner"] == "this", "volumes": [], "created": ""})
            x["volumes"].append(r)
            x["created"] = max(x["created"], r["created"])
    g.setdefault(mine, {"project": mine, "current": True, "volumes": [], "created": ""})
    return sorted(g.values(), key=lambda x: (not x["current"], _neg(x["created"])))


def _neg(s: str) -> list[int]:
    return [-ord(c) for c in s]


async def listing(p: dict, target: str, projects: list[dict]) -> dict:
    """What the Volumes view shows: every data volume on the machine, who owns it, and the old data that could belong to this project."""
    mine = H.project_name(p["id"])
    code, a, b, c = await raw(target)
    if code != 0:
        return {"target": target, "ok": False, "error": (a or "docker did not answer")[-300:], "name": mine, "volumes": [], "found": []}
    keys = declared(_dir(p))
    rows = classify(parse(a, b, c), mine, owned_names(projects), keys)
    skip = list(read_pin(p).get("ignored") or [])
    return {"target": target, "ok": True, "name": mine, "keys": keys, "volumes": rows, "found": group(orphans(rows, skip)), "ignored": skip,
            "sets": sets(rows, mine)}


async def guard(p: dict, target: str, projects: list[dict]) -> str:
    """Before a deploy: "" = go ahead; otherwise a message that stops it (old data of this app exists but is not attached)."""
    if not declared(_dir(p)):
        return ""
    try:
        L = await listing(p, target, projects)
    except Exception:
        return ""
    if not L.get("ok") or not L["found"]:
        return ""
    f = L["found"][0]
    names = ", ".join(v["key"] + (" (" + v["size"] + ")" if v["size"] else "") for v in f["volumes"])
    return ("STOPPED before the deploy: data of this app was found that belongs to no project - " + names + " in \"" + f["project"] + "\" (" + f["created"][:10] + "). "
            "If you start now, the app gets a NEW EMPTY database. Open DevOps -> Containers -> Data and choose: \"Use this data\" (the app continues with it) "
            "or \"Start empty\" (keep the old data untouched).")


async def adopt(p: dict, project: str) -> dict:
    """Attach the project to an existing compose name: its volumes (database, files) are used again. Nothing is copied or deleted."""
    if not SAFE.match(project) or not project.startswith(PREFIX):
        raise ValueError("this is not a project name that Immersa created")
    return write_pin(p, project, adoptedAt=_now())


async def dismiss(p: dict, project: str) -> dict:
    """"Start empty": remember that this old data was seen and rejected, so the question does not come back."""
    cur = read_pin(p)
    ign = sorted(set(list(cur.get("ignored") or []) + [project]))
    return write_pin(p, cur.get("name") or H.project_name(p["id"]), ignored=ign)


def _now() -> int:
    import time
    return int(time.time() * 1000)


async def _docker(target: str, *args: str, timeout: float = 60) -> tuple[int, str]:
    if target == "oracle":
        return await O.ssh(None, "sudo docker " + " ".join(shlex.quote(a) for a in args) + " 2>&1", timeout=timeout)
    return await H.sh(None, [H.docker_exe() or "docker", *args], Path("."), timeout=timeout)


async def remove(p: dict, target: str, name: str) -> str:
    """Delete ONE volume. Docker refuses while ANY container (even a stopped one) still refers to it: stopped containers are removed first
    (containers only - never other volumes); a RUNNING container stops the deletion. Returns "" or the reason."""
    if not SAFE.match(name):
        return "bad volume name"
    code, out = await _docker(target, "volume", "rm", name)
    if code == 0:
        return ""
    if "in use" not in out:
        return out.strip()[-300:]
    code, ids = await _docker(target, "ps", "-a", "--filter", "volume=" + name, "--format", "{{.ID}}|{{.Names}}|{{.State}}")
    rows = [x.split("|") for x in ids.splitlines() if x.count("|") == 2]
    live = [r[1] for r in rows if r[2] == "running"]
    if live:
        return "Running now: " + ", ".join(live) + ". Stop the app first (DevOps -> Deploy -> Stop), then delete the data."
    if not rows:
        return out.strip()[-300:]
    code, out = await _docker(target, "rm", *[r[0] for r in rows])
    if code != 0:
        return out.strip()[-300:]
    code, out = await _docker(target, "volume", "rm", name)
    return "" if code == 0 else out.strip()[-300:]


def table(L: dict) -> str:
    """Plain text for Claude (`immersa-devops volumes`)."""
    if not L.get("ok"):
        return "could not read the volumes: " + L.get("error", "")
    out = ["compose name of this project: " + L["name"], "volumes declared in docker-compose.yml: " + (", ".join(L.get("keys") or []) or "none"), ""]
    for r in L["volumes"]:
        out.append(f"{r['name']}  [{r['owner']}]  {r['size'] or '?'}  " + ("in use by " + ", ".join(r["usedBy"]) if r["usedBy"] else "not used"))
    if L["found"]:
        out += ["", "OLD DATA found that belongs to nobody (the app may be running on a new empty database): " +
                "; ".join(f["project"] for f in L["found"]) + ". Do not delete it. The person decides in DevOps -> Containers -> Data."]
    return "\n".join(out)


async def stop_name(p: dict, target: str, name: str) -> str:
    """Remove the CONTAINERS of one compose name (never the volumes), so the app can start on the pinned name without a second copy fighting for the port."""
    if not SAFE.match(name):
        return ""
    sel = "label=com.docker.compose.project=" + name
    if target == "oracle":
        code, out = await O.ssh(None, "ids=$(sudo docker ps -aq --filter " + shlex.quote(sel) + "); [ -z \"$ids\" ] || sudo docker rm -f $ids 2>&1", timeout=120)
    else:
        exe = H.docker_exe() or "docker"
        code, ids = await H.sh(None, [exe, "ps", "-aq", "--filter", sel], Path("."), timeout=40)
        names = [x for x in ids.split() if x] if code == 0 else []
        code, out = (await H.sh(None, [exe, "rm", "-f", *names], Path("."), timeout=120)) if names else (0, "")
    return "The containers of the previous name were stopped; the data stayed." if code == 0 and out.strip() else ""


async def reconcile(p: dict) -> str:
    """The project got a NEW id but keeps its old data (pinned name). The server address, entry port, app folder and web-site file were saved under the
    OLD id, so a deploy would publish a second, empty copy next to the real one. Move them to the new id and remove the empty copy's containers
    (its volumes stay). Returns a note for the chat, "" when there is nothing to do. Safe to run again."""
    pid = p["id"]
    name = H.project_name(pid)
    wrong = H.derive_name(pid)
    if name == wrong:
        return ""
    s = O.state()
    ports, doms = dict(s.get("ports") or {}), dict(s.get("domains") or {})
    origin = next((k for k in [*ports, *doms] if k != pid and H.derive_name(k) == name), None)
    if not origin or not re.fullmatch(r"[a-z0-9-]+", origin) or not re.fullmatch(r"[a-z0-9-]+", pid):
        return ""
    if origin in ports:
        ports[pid] = ports.pop(origin)
    if origin in doms:
        doms[pid] = doms.pop(origin)
    O.save_state(ports=ports, domains=doms)
    note = "Address, port and server folder of the old project id (" + origin + ") now belong to this project."
    if not s.get("ip"):
        return note
    h = O.home()
    cmd = (f"ids=$(sudo docker ps -aq --filter label=com.docker.compose.project={wrong}); [ -z \"$ids\" ] || sudo docker rm -f $ids >/dev/null 2>&1; "
           f"cd {h}/apps 2>/dev/null && [ -d {origin} ] && rm -rf -- {pid} && mv {origin} {pid}; "
           f"cd {h}/vrsb-edge/sites 2>/dev/null && [ -f {origin}.caddy ] && mv -f {origin}.caddy {pid}.caddy; "
           f"sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; echo __OK__")
    code, out = await O.ssh(None, cmd, timeout=180)
    if "__OK__" not in out:
        return note + " (the server step did not confirm: " + out.strip()[-150:] + ")"
    return note + " The empty copy of the app (" + wrong + ") was stopped; its data volumes were kept."
