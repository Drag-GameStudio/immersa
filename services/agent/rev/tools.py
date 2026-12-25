"""Open-source reverse-engineering tools Claude and Immersa use: fixed versions, official addresses, checked by SHA-256 before anything is unpacked.

They live in data/re-tools and are not put on the PATH of the PC. install.ps1 brings them; whatever is missing is brought at the first analysis."""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

from shared.config import DATA

DIR = DATA / "re-tools"
WIN = sys.platform == "win32"
EXE = ".exe" if WIN else ""
_GH = "https://github.com"
_JDK = _GH + "/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_{}_hotspot_25.0.5.1_2.{}"  # Ghidra 12.2 needs Java 25

# strip: folders of the archive to drop; keep: only these paths are unpacked (a regular expression over the path after strip); skip: never unpacked
TOOLS: dict[str, dict] = {
    "rizin": {"title": "Rizin", "version": "0.9.1", "about": "machine code: functions and calls", "license": "LGPL-3.0", "home": "https://rizin.re", "check": f"bin/rizin{EXE}", "strip": 1, "mb": 115,
              "win": (_GH + "/rizinorg/rizin/releases/download/v0.9.1/rizin-windows-static-v0.9.1.zip", "2d14e0a6ecba1196dcd742d63de83bbaffed2a7a78ef5a0a9b4e92a0f73d1d28"),
              "linux": (_GH + "/rizinorg/rizin/releases/download/v0.9.1/rizin-v0.9.1-static-x86_64.tar.xz", "9102249a9f0b6319c5334a2e5cf8d9cc3f2035e1d3def027c41f6a90f647e8cf"),
              "keep": r"(bin/rizin(\.exe)?$|share/(?!man|doc))", "strip_linux": 0},
    "dotnet": {"title": ".NET runtime", "version": "10.0.16", "about": "runs ILSpy", "license": "MIT", "home": "https://dotnet.microsoft.com", "check": f"dotnet{EXE}", "strip": 0, "mb": 37,
               "win": ("https://builds.dotnet.microsoft.com/dotnet/Runtime/10.0.16/dotnet-runtime-10.0.16-win-x64.zip", "d1259eddbd6dcbceee3ec848373bbd22dffc49961807fea1912e2da29ce61e74"),
               "linux": ("https://builds.dotnet.microsoft.com/dotnet/Runtime/10.0.16/dotnet-runtime-10.0.16-linux-x64.tar.gz", "44eba45968ab7c657bb4eed34de8833c0e682703ab86d0748bb837f0e349f123")},
    "ilspy": {"title": "ILSpy", "version": "10.1.1", "about": "C# / .NET programs back to C#", "license": "MIT", "home": "https://github.com/icsharpcode/ILSpy", "check": "ilspycmd.dll", "strip": 3, "mb": 5, "needs": "dotnet",
              "any": ("https://api.nuget.org/v3-flatcontainer/ilspycmd/10.1.1.8388/ilspycmd.10.1.1.8388.nupkg", "17a8baf571c889516bf8c268e3089156ba4cdfc2192a814206a3233581c9ae77"), "only": "tools/"},
    "jdk": {"title": "Java (Temurin)", "version": "25.0.5", "about": "runs jadx and Ghidra", "license": "GPL-2.0 with the Classpath exception", "home": "https://adoptium.net", "check": f"bin/java{EXE}", "strip": 1, "mb": 134,
            "win": (_JDK.format("windows", "zip"), "849d380ab0a64d9098e7d3a2de28beb73841c3b255c8284f019ccd8748c5eb5b"),
            "linux": (_JDK.format("linux", "tar.gz"), "760f91b22c3efc9bd1b64ff950598231be82928cc807e30691a0e7a2995a62c0"), "skip": r"(^jmods/|^man/|^lib/src\.zip$|^demo/)"},
    "jadx": {"title": "jadx", "version": "1.5.7", "about": "Java and Android programs back to Java", "license": "Apache-2.0", "home": "https://github.com/skylot/jadx", "check": "lib", "strip": 0, "mb": 71, "needs": "jdk",
             "any": (_GH + "/skylot/jadx/releases/download/v1.5.7/jadx-1.5.7.zip", "1755e4242ade71a077438723689f404079592ec7764a3a0572f98fef94ebcbf3"), "keep": r"(lib/|LICENSE)"},
    "ghidra": {"title": "Ghidra", "version": "12.2", "about": "machine code back to C-like pseudo-code", "license": "Apache-2.0", "home": "https://ghidra-sre.org", "check": "Ghidra/Framework/Utility/lib/Utility.jar", "strip": 1, "mb": 543, "needs": "jdk",
               "any": (_GH + "/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/ghidra_12.2_PUBLIC_20261016.zip", "2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67"),
               "skip": r"(^docs/|-src\.zip$|^Extensions/|/help/|^server/|/data/languages/old/|^GPL/DMG)"},
}
ORDER = ("rizin", "dotnet", "ilspy", "jdk", "jadx", "ghidra")
_lock = threading.Lock()


class ToolError(RuntimeError):
    pass


def supported() -> str:
    """"" when the tools exist for this PC, otherwise why not."""
    import platform
    if sys.platform not in ("win32", "linux"):
        return "The tools are set up for Windows and Linux only."
    if platform.machine().lower() not in ("amd64", "x86_64") and not WIN:  # Windows on ARM runs x64 programs itself
        return "The tools are set up for 64-bit Intel / AMD processors."
    return ""


def folder(name: str) -> Path:
    return DIR / f"{name}-{TOOLS[name]['version']}"


def ready(name: str) -> bool:
    return (folder(name) / ".ok").is_file() and (folder(name) / TOOLS[name]["check"]).exists()


def path(name: str) -> Path:
    return folder(name) / TOOLS[name]["check"]


def missing(names=None) -> list[str]:
    names = ORDER if names is None else names
    want: list[str] = []
    for n in names:
        for x in (TOOLS[n].get("needs"), n):
            if x and x not in want and not ready(x):
                want.append(x)
    return want


def status() -> dict:
    return {"tools": [{"id": n, "title": t["title"], "version": t["version"], "about": t["about"], "license": t["license"], "home": t["home"], "mb": t["mb"], "ready": ready(n)} for n, t in ((n, TOOLS[n]) for n in ORDER)],
            "problem": supported(), "folder": str(DIR)}


def _long(p: Path) -> str:
    """Windows refuses paths over 260 characters unless they are written like this; the tools have deep folders."""
    s = str(p.resolve())
    return "\\\\?\\" + s if WIN and not s.startswith("\\\\") else s


def source(name: str) -> tuple[str, str]:
    t = TOOLS[name]
    return t.get("any") or t["win" if WIN else "linux"]


def _download(url: str, sha: str, dst: Path, say, stop) -> None:
    import httpx
    err = ""
    for attempt in range(3):
        if attempt:
            time.sleep(2 * attempt)
        h, done, last = hashlib.sha256(), 0, 0.0
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60, connect=20)) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                with open(dst, "wb") as f:
                    for part in r.iter_bytes(1 << 20):
                        if stop and stop():
                            raise ToolError("Stopped")
                        f.write(part)
                        h.update(part)
                        done += len(part)
                        if say and time.time() - last > 2:
                            last = time.time()
                            say(f"{done >> 20} of {total >> 20} MB" if total else f"{done >> 20} MB")
        except (httpx.HTTPError, OSError) as e:
            err = str(e)[:200] or e.__class__.__name__
            continue
        if h.hexdigest() == sha:
            return
        err = "the file is not the one its makers published (wrong checksum)"
    dst.unlink(missing_ok=True)
    raise ToolError(f"Could not download {url.rsplit('/', 1)[-1]}: {err}")


def _unpack(name: str, arc: Path, out: Path) -> None:
    import re
    t = TOOLS[name]
    strip = t.get("strip_linux", t["strip"]) if not WIN else t["strip"]
    keep, skip = (re.compile(t[k]) if t.get(k) else None for k in ("keep", "skip"))
    base = _long(out)

    def target(member: str) -> str | None:
        parts = [x for x in member.replace("\\", "/").split("/") if x not in ("", ".")]
        if ".." in parts or (parts and ":" in parts[0]) or (t.get("only") and not member.startswith(t["only"])):
            return None
        rel = "/".join(parts[strip:])
        if not rel or (keep and not keep.match(rel)) or (skip and skip.search(rel)):
            return None
        return os.path.join(base, *rel.split("/"))
    if zipfile.is_zipfile(arc):
        with zipfile.ZipFile(arc) as z:
            for m in z.infolist():
                dst = target(m.filename)
                if not dst or m.is_dir():
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with z.open(m) as src, open(dst, "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
                if not WIN and (m.external_attr >> 16) & 0o111:
                    os.chmod(dst, 0o755)
        return
    with tarfile.open(arc) as z:
        for m in z:
            dst = target(m.name)
            if not dst:
                continue
            if m.issym() and not m.linkname.startswith("/") and ".." not in m.linkname.split("/"):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.symlink(m.linkname, dst)
            elif m.isfile():
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    shutil.copyfileobj(z.extractfile(m), f, 1 << 20)
                os.chmod(dst, 0o755 if m.mode & 0o111 else 0o644)


def install(names=None, say=None, stop=None) -> list[str]:
    """Brings what is missing. say(text) gets the progress. -> what was installed. A tool that is there is not touched."""
    why = supported()
    if why:
        raise ToolError(why)
    done = []
    with _lock:
        for n in missing(names):
            t, out = TOOLS[n], folder(n)
            free = shutil.disk_usage(DIR.parent if DIR.parent.exists() else DATA.parent).free >> 20
            if free < t["mb"] * 4:
                raise ToolError(f"Not enough free space for {t['title']}: about {t['mb'] * 4} MB are needed, {free} MB are free.")
            DIR.mkdir(parents=True, exist_ok=True)
            part, arc = DIR / f"{n}.part", DIR / f"{n}.download"
            shutil.rmtree(_long(part), ignore_errors=True)
            shutil.rmtree(_long(out), ignore_errors=True)
            try:
                url, sha = source(n)
                _download(url, sha, arc, (lambda x, t=t: say(f"{t['title']}: {x}")) if say else None, stop)
                if say:
                    say(f"{t['title']}: unpacking…")
                _unpack(n, arc, part)
                if not (part / t["check"]).exists():
                    raise ToolError(f"{t['title']}: the archive does not contain {t['check']}")
                (part / ".ok").write_text(t["version"], encoding="utf-8")
                for k in range(5):  # an antivirus may hold a fresh .exe for a moment
                    try:
                        os.replace(_long(part), _long(out))
                        break
                    except OSError:
                        if k == 4:
                            raise
                        time.sleep(2)
            except (OSError, zipfile.BadZipFile, tarfile.TarError) as e:
                raise ToolError(f"{t['title']}: {e}") from e
            finally:
                arc.unlink(missing_ok=True)
                shutil.rmtree(_long(part), ignore_errors=True)
            done.append(n)
            if say:
                say(f"{t['title']} {t['version']} is ready")
    return done


def env(work: Path) -> dict:
    """The environment of the tools: their settings and temporary files stay in our folder, nothing is reported home."""
    work.mkdir(parents=True, exist_ok=True)
    return {**{k: v for k, v in os.environ.items() if not k.upper().startswith(("IMMERSA_", "ANTHROPIC", "CLAUDE", "GEMINI"))}, "DOTNET_ROOT": str(folder("dotnet")), "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
            "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1", "JAVA_HOME": str(folder("jdk")), "XDG_CONFIG_HOME": str(work), "RZ_NOPLUGINS": "1", "JADX_CONFIG_DIR": str(work), "JADX_CACHE_DIR": str(work), "JADX_TMP_DIR": str(work)}
