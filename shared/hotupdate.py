"""Update of the INSTALLED program without a new installer.

Why it works: the installed Immersa.exe carries Python and every library, but the program itself (services, shared code, the UI in web/, tools)
is plain files. A release also publishes a small "update payload" (Immersa-update.zip + update.json). The app downloads it, checks it and
puts it in  <home>/app/<version>-<sha>/ ; from then on Immersa.exe loads that folder in front of its built-in files (see packaging/immersa_entry.py).
Your projects, chats and keys live outside and are never touched.

Only when something the exe itself is made of changes (a new Python library, the entry point) does an update need the full installer;
the payload carries an "engine" id for that, and the app picks the right way by itself.

plan()           what the version badge shows (pure: the network calls are made by the caller)
install_payload  verify, unpack, self-check, switch (atomic) - the previous version stays for a rollback
rollback         go back to the previous payload / to the files built into the exe
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

MANIFEST = "update.json"       # published next to the installer: {version, sha, engine, asset, sha256, size}
ASSET = "Immersa-update.zip"
INSTALLER = "Immersa-Setup.exe"
CURRENT = "current.json"
REQUIRED = ("VERSION", "manifest.json", "services/gateway/app.py", "shared/config.py", "launcher.py", "web/index.html")
NOWIN = 0x08000000 if os.name == "nt" else 0


class HotError(Exception):
    """Something the person should read: the update was not applied and nothing changed."""


def app_dir(root: Path | str) -> Path:
    return Path(root) / "app"


def build_info(web: Path | str) -> dict:
    """web/build-info.json written by CI: the commit, the version and the engine id this copy was built from."""
    try:
        d = json.loads((Path(web) / "build-info.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sha256_of(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ver(t: str) -> tuple:
    import re
    return tuple(int(x) for x in re.findall(r"\d+", str(t))[:3]) or (0,)


def plan(manifest: dict | None, cmp: dict | None, build: dict, version: str, repo: str) -> dict:
    """What to show for the installed program. manifest = update.json of release "latest" (None: not published / offline),
    cmp = GitHub's compare answer (build commit ... main), build = this copy's build-info.json."""
    from shared import updates
    sha = str(build.get("sha") or "").lower()
    base = f"https://github.com/{repo}/releases/download/latest/"
    if not (isinstance(manifest, dict) and manifest.get("sha") and manifest.get("asset")):
        out = updates.build_update(cmp, repo)  # an older release without the payload: the installer is the only way
        if out.get("update"):
            out["mode"] = "installer"
        return out
    msha = str(manifest["sha"]).lower()
    if sha and msha[:7] == sha[:7]:
        return {"update": False}
    mv = str(manifest.get("version") or "")
    extra = updates.build_update(cmp, repo) if isinstance(cmp, dict) else {}
    newer_version = bool(mv) and _ver(mv) > _ver(version)
    eng = str(build.get("engine") or "")
    hot = bool(eng) and eng == str(manifest.get("engine") or "")
    label = f"v{mv}" if newer_version else (extra.get("latest") or "a new build")
    return {
        "update": True, "mode": "hot" if hot else "installer", "latest": label, "toVersion": mv,
        "behind": extra.get("behind", 0), "commits": extra.get("commits", []),
        "url": f"https://github.com/{repo}/releases/" + (f"tag/v{mv}" if newer_version else "tag/latest"),
        "download": base + INSTALLER, "asset": base + str(manifest["asset"]),
        "sha256": str(manifest.get("sha256") or ""), "size": int(manifest.get("size") or 0), "notes": str(manifest.get("notes") or "")[:600],
    }


def _safe_extract(z: zipfile.ZipFile, dest: Path) -> None:
    base = dest.resolve()
    for n in z.namelist():
        t = (dest / n).resolve()
        if n.startswith(("/", "\\")) or (t != base and base not in t.parents):
            raise HotError("The update file contains an unsafe path, it was not applied.")
    z.extractall(dest)


def default_selftest(folder: Path) -> tuple[bool, str]:
    """Starts the program with the new files and lets it import every module of every service (the build's own --selftest)."""
    env = {**os.environ, "IMMERSA_OVERLAY_TRY": str(folder)}
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--selftest"]
    else:  # a source copy (tests): the same check through the entry script
        src = Path(__file__).resolve().parents[1]
        cmd = [sys.executable, str(src / "packaging" / "immersa_entry.py"), "--selftest"]
        env["PYTHONPATH"] = os.pathsep.join([str(src), str(src / "packaging"), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env, creationflags=NOWIN, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, ((r.stdout or "") + (r.stderr or "")).strip()


def current(root: Path | str) -> dict:
    try:
        d = json.loads((app_dir(root) / CURRENT).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_current(root: Path, data: dict) -> None:
    ad = app_dir(root)
    tmp = ad / (CURRENT + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, ad / CURRENT)  # atomic: a process starting right now sees the old or the new payload, never half


def install_payload(zip_path: Path | str, root: Path | str, *, sha256: str = "", engine: str = "", running: Path | None = None,
                    selftest=default_selftest) -> dict:
    """Verifies and unpacks the payload, runs the self-check and switches to it. Raises HotError with nothing changed on any problem."""
    root = Path(root)
    zp = Path(zip_path)
    if sha256 and sha256_of(zp) != sha256.lower():
        raise HotError("The downloaded update is damaged (its checksum differs). Try again in a minute.")
    ad = app_dir(root)
    ad.mkdir(parents=True, exist_ok=True)
    tmp = ad / f".incoming-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        try:
            with zipfile.ZipFile(zp) as z:
                _safe_extract(z, tmp)
        except zipfile.BadZipFile:
            raise HotError("The downloaded update is not a valid file. Try again in a minute.")
        missing = [n for n in REQUIRED if not (tmp / n).is_file()]
        if missing:
            raise HotError("The update is incomplete (" + ", ".join(missing[:3]) + " missing), it was not applied.")
        try:
            man = json.loads((tmp / "manifest.json").read_text(encoding="utf-8"))
            version, sha = str(man["version"]), str(man["sha"]).lower()
        except (OSError, ValueError, KeyError):
            raise HotError("The update has no readable manifest, it was not applied.")
        if engine and str(man.get("engine") or "") != engine:
            raise HotError("This update changes the program itself, it needs the full installer.")
        if selftest is not None:
            ok, out = selftest(tmp)
            if not ok:
                raise HotError("The new files did not pass the self-check, so the current version stays. " + out[-300:])
        name = f"{version}-{sha[:7]}"
        dest = ad / name
        shutil.rmtree(dest, ignore_errors=True)
        tmp.rename(dest)
        prev = current(root)
        _write_current(root, {"dir": name, "version": version, "sha": sha, "engine": man.get("engine"), "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                              "previous": prev.get("dir") if prev.get("dir") != name else prev.get("previous")})
        _prune(root)
        launcher_changed = bool(running) and _differs(Path(running) / "launcher.py", dest / "launcher.py")
        return {"ok": True, "version": version, "sha": sha[:7], "dir": name, "launcherChanged": launcher_changed, "files": sum(1 for _ in dest.rglob("*") if _.is_file())}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _differs(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() != b.read_bytes()
    except OSError:
        return True


def _prune(root: Path) -> None:
    """Keeps the active payload and the previous one, removes the rest."""
    cur = current(root)
    keep = {cur.get("dir"), cur.get("previous")} - {None}
    for p in app_dir(root).iterdir():
        if p.is_dir() and not p.name.startswith(".") and p.name not in keep:
            shutil.rmtree(p, ignore_errors=True)


def rollback(root: Path | str) -> str:
    """Back to the previous payload; without one - to the files built into the exe. Returns what is active now ('' = built-in)."""
    root = Path(root)
    cur = current(root)
    prev = cur.get("previous")
    if prev and (app_dir(root) / prev / "VERSION").is_file():
        _write_current(root, {**cur, "dir": prev, "previous": None})
        return str(prev)
    try:
        (app_dir(root) / CURRENT).unlink()
    except OSError:
        pass
    return ""
