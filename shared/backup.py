"""Export / import of Immersa's own settings as one JSON file (to move to another PC or to survive a Windows reinstall).

Always in the file: the projects folder, the list of projects (title + folder), the connected servers (address, login, name) and the
interface preferences (voice on/off, last world, layouts...). Only when the user ticks "include keys": the API keys from Settings → Keys
and the SSH keys that give access to the servers. Passwords are never stored by Immersa, so they are never in the file.
The project files themselves are NOT in it - they stay in their folders (each carries its own .immersa_cache).
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from .config import DATA, KEYS, VERSION, env_value, set_env

FORMAT = "immersa-settings"
SCHEMA = 1
SERVERS = DATA / "servers" / "servers.json"
OCI = DATA / "oracle"
RUNTIME = ("status", "progress", "log", "report", "error", "checkedAt")   # state of the last check: recomputed on the new PC
UI_PREFIX = "vrsb-"
UI_SKIP = {"vrsb-pin"}                                                     # the PIN belongs to one PC
MAX_FILE = 64 * 1024


class BackupError(ValueError):
    pass


def _read(p: Path) -> str | None:
    try:
        if p.is_file() and p.stat().st_size <= MAX_FILE:
            return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        pass
    return None


def _servers() -> dict:
    try:
        d = json.loads(SERVERS.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def build(*, include_secrets: bool, ui: dict | None, projects: list[dict], projects_root: str | None) -> dict:
    servers, ssh = [], {}
    for sid, s in _servers().items():
        servers.append({k: v for k, v in s.items() if k not in RUNTIME and k != "keyPath"} | {"id": sid})
        if include_secrets:
            files = {}
            for f in (DATA / "servers" / sid).glob("*"):
                txt = _read(f)
                if txt is not None:
                    files[f.name] = txt
            kp = s.get("keyPath")
            if kp and Path(kp).is_file() and "id_ed25519" not in files:   # the user's own key file, kept outside Immersa's folder
                txt = _read(Path(kp))
                if txt is not None:
                    files["id_ed25519"] = txt
            if files:
                ssh[sid] = files
    doc = {
        "format": FORMAT, "schema": SCHEMA, "app": "Immersa", "appVersion": VERSION,
        "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "includesSecrets": bool(include_secrets),
        "general": {"projectsRoot": projects_root or ""},
        "projects": [{"title": p.get("title", ""), "path": p.get("workDir") or p.get("path") or ""} for p in projects if (p.get("workDir") or p.get("path"))],
        "servers": servers,
        "ui": {k: v for k, v in (ui or {}).items() if isinstance(k, str) and k.startswith(UI_PREFIX) and k not in UI_SKIP and isinstance(v, str)},
    }
    if include_secrets:
        doc["secrets"] = {
            "keys": {k["name"]: env_value(k["name"]) for k in KEYS if env_value(k["name"])},
            "ssh": ssh,
        }
    return doc


def check(doc) -> dict:
    """Raise BackupError for a file that is not an Immersa export; return a short description of what is in it."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise BackupError("This is not an Immersa settings file (export one from Settings → Backup).")
    if int(doc.get("schema") or 0) > SCHEMA:
        raise BackupError("This file was made by a newer Immersa. Update Immersa and try again.")
    sec = doc.get("secrets") or {}
    return {"projects": len(doc.get("projects") or []), "servers": len(doc.get("servers") or []),
            "ui": len(doc.get("ui") or {}), "keys": len(sec.get("keys") or {}), "sshKeys": len(sec.get("ssh") or {}),
            "includesSecrets": bool(doc.get("includesSecrets")), "exportedAt": doc.get("exportedAt"), "appVersion": doc.get("appVersion")}


def apply_local(doc: dict) -> dict:
    """Restore everything that lives in files on this PC (servers, SSH keys, API keys). Existing servers are kept, never overwritten."""
    check(doc)
    out = {"servers": 0, "serversSkipped": 0, "sshKeys": 0, "keys": 0}
    have = _servers()
    seen = {(s.get("host"), s.get("port"), s.get("user")) for s in have.values()}
    ssh = (doc.get("secrets") or {}).get("ssh") or {}
    for s in doc.get("servers") or []:
        sid = str(s.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", sid):
            continue
        if sid in have or (s.get("host"), s.get("port"), s.get("user")) in seen:
            out["serversSkipped"] += 1
            continue
        d = DATA / "servers" / sid
        d.mkdir(parents=True, exist_ok=True)
        entry = {k: v for k, v in s.items() if k not in RUNTIME}
        entry.update({"keyPath": "", "status": "new", "trusted": bool(s.get("trusted")), "log": [], "progress": None, "report": None})
        files = ssh.get(sid) or {}
        for name, txt in files.items():
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name) and isinstance(txt, str) and len(txt) <= MAX_FILE:
                f = d / name
                f.write_text(txt, encoding="utf-8", newline="\n")
                if name == "id_ed25519":
                    try:
                        f.chmod(0o600)
                    except OSError:
                        pass
                    entry["keyPath"] = str(f)
                    out["sshKeys"] += 1
        have[sid] = entry
        seen.add((s.get("host"), s.get("port"), s.get("user")))
        out["servers"] += 1
    if out["servers"]:
        SERVERS.parent.mkdir(parents=True, exist_ok=True)
        SERVERS.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, val in ((doc.get("secrets") or {}).get("keys") or {}).items():
        if name in {k["name"] for k in KEYS} and isinstance(val, str) and val and not any(c.isspace() for c in val):
            set_env(name, val)
            out["keys"] += 1
    return out
