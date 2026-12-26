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
_NUGET = "https://api.nuget.org/v3-flatcontainer/{0}/{1}/{0}.{1}.nupkg"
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
    # ---- the tools that put changes back
    "roslyn": {"title": "C# compiler (Roslyn)", "version": "5.13.0", "about": "compiles changed C# code", "license": "MIT", "home": "https://github.com/dotnet/roslyn", "check": "csc.dll", "strip": 3, "mb": 22, "needs": "dotnet", "for": "change",
               "any": (_NUGET.format("microsoft.net.compilers.toolset", "5.13.0"), "972d6829f790377de74906976fccb1b4bc360c14ea450c0eff8c72d4e0398a6c"), "only": "tasks/netcore/bincore/", "keep": r"[^/]+$"},
    "apktool": {"title": "Apktool", "version": "3.0.3", "about": "opens and builds Android programs", "license": "Apache-2.0", "home": "https://apktool.org", "check": "apktool.jar", "strip": 0, "mb": 15, "needs": "jdk", "for": "change",
                "any": (_GH + "/iBotPeaches/Apktool/releases/download/v3.0.3/apktool_3.0.3.jar", "dbf930b076c6b9be08d57c449cacefc3bdd6b71ebd59b3066fc0e1f5b14f9423"), "single": True},
    "apksigner": {"title": "Uber APK Signer", "version": "1.3.0", "about": "signs Android programs", "license": "Apache-2.0", "home": "https://github.com/patrickfav/uber-apk-signer", "check": "signer.jar", "strip": 0, "mb": 3, "needs": "jdk", "for": "change",
                  "any": (_GH + "/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar", "e1299fd6fcf4da527dd53735b56127e8ea922a321128123b9c32d619bba1d835"), "single": True},
    "zig": {"title": "C compiler (Zig)", "version": "0.17.1", "about": "compiles new functions for machine code", "license": "MIT", "home": "https://ziglang.org", "check": f"zig{EXE}", "strip": 1, "mb": 96, "for": "change",
            "win": ("https://ziglang.org/download/0.17.1/zig-x86_64-windows-0.17.1.zip", "b03f477a1943673e02aca0f570e8030dffd536ce1f45cbc4d3326ec31159562e"),
            "linux": ("https://ziglang.org/download/0.17.1/zig-x86_64-linux-0.17.1.tar.xz", "3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a"), "keep": r"(zig(\.exe)?$|LICENSE$|lib/include/|lib/std/std\.zig$)"}  # only what compiles one file: no system libraries,
}
ORDER = ("rizin", "dotnet", "ilspy", "jdk", "jadx", "ghidra", "roslyn", "apktool", "apksigner", "zig")

# ---- brought only when a program needs them: the interpreter whose byte code the program has, and the reference assemblies of its .NET version
_PBS = _GH + "/astral-sh/python-build-standalone/releases/download/{0}/cpython-{1}%2B{0}-x86_64-{2}-install_only_stripped.tar.gz"
_PY = {  # minor version: (release, full version, SHA-256 for Windows, for Linux)
    8: ("20241002", "3.8.20", "ec2f723dcfbf09581578a716c05cc67823a43d77111e6dd9e0d1557ccc6dcbf3", "a3a75094545912d4e9413673441b3f0d2e58ce9b264477f910800148801ccf11"),
    9: ("20251031", "3.9.25", "6898722ab4242e304daf1490e2545bee7e7befacef82a9362f9496c0ee616ece", "fe04e8b27bd69ca2144fc542428f8b9b5287b6a2e45516a4acfe2c2bc3102773"),
    10: ("20260901", "3.10.21", "423464e7b3951317c7888fb890a9fa5f6a9d4e0ff71eb1b865b316eaaf63717d", "a85d82bf451beea4605cecf0ad3e6cfdab833f146da8f1f82c7b7786f3ff3e3a"),
    11: ("20261215", "3.11.18", "6d08094757f2f7a0dc7bd6f64bdbd4cab2210c4ba203344cd496b1d506c0379e", "5f30d27b1b62ad31d6a229d8da25a8d331fecde5ee64f8aef0ed53be0dadd0a3"),
    12: ("20261215", "3.12.16", "51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da", "482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"),
    13: ("20261215", "3.13.18", "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932", "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"),
    14: ("20261215", "3.14.11", "2f672c11688b2da2978d8cdad544ae6b8260e015a913f0890b57855da0d7a69d", "af8720bd1e0d71d84f3da6cbf0d8ac93fc1bc381e868f173c880a3f134bd0b19"),
}
for _m, (_r, _v, _w, _l) in _PY.items():
    TOOLS[f"python3{_m}"] = {"title": f"Python {_v}", "version": _v, "about": f"compiles changed code of a Python 3.{_m} program", "license": "PSF-2.0", "home": "https://github.com/astral-sh/python-build-standalone", "check": "python.exe" if WIN else f"bin/python3.{_m}", "strip": 1, "mb": 30, "for": "demand",
                              "win": (_PBS.format(_r, _v, "pc-windows-msvc"), _w), "linux": (_PBS.format(_r, _v, "unknown-linux-gnu"), _l), "skip": r"(^share/|/test/|/idlelib/|/tkinter/|^tcl/|^include/|^libs/)"}
_REFS = {  # .NET version: (NETCore, WindowsDesktop, AspNetCore), each (version, SHA-256)
    "3.1": (("3.1.0", "9ee02f1f0989dacdce6f5a8d0c7d7eb95ddac0e65a5a5695dc57a74e63d45b23"), ("3.1.0", "1212898d020577de460d6ebdf8c388c0cf07c2ade286315db74a468a816bc44f"), ("3.1.10", "e750f55e4a8530f1c9cce9add4743405fd67f4ad1abb0132c5326ea80ffcc476")),
    "5.0": (("5.0.0", "910f30a51e1cad6a2acbf8ebb246addf863736bde76f1a12a443cc9f1c9cc2dc"), ("5.0.0", "5d0cd43ce4783347951e0e476b8f33fb94ef6693bbd3a72f259bc148eda93183"), ("5.0.0", "cf6d990e57682250d461e17d4637b46953e560018a229763e700f39f5096fa34")),
    "6.0": (("6.0.36", "f4b66056820517ca8dc94bbc91d26b6062eeb4c17f70bd8af361cddb2c30971f"), ("6.0.36", "2bc97651082b10e26deb0dd0e09cbb749957008d601baa3ed8d1018261bc746e"), ("6.0.36", "f630e459b8f0fe777ccaa7735536a00aeaabea8c09fc350c8b80655194f88565")),
    "7.0": (("7.0.20", "5bd454ddb8dae0140b01bb1a22100d40f24987a0f270388147e599de62ba66bb"), ("7.0.20", "5b00a010bebf0542d0d2cfd3079ca3ccf3f71b38ff39d9761a7141acdf06cdac"), ("7.0.20", "3840d75e34351c344f880e18d733ebd7151e1fac25cd3089a6db3e0d92fad702")),
    "8.0": (("8.0.34", "accb7df24a176a7f0489ecaaa000bd8c70d535401d6d1af226212792875ec74a"), ("8.0.34", "5989566e437b7f1b1d9bb3c3ff4118a6b7306de6e58edff6d342afa9bfe032c0"), ("8.0.34", "2deadd234f1a00ed1aaa16c50a10b96484d86f524b1c150015ff1b86b310f965")),
    "9.0": (("9.0.23", "3c0154c2b9f39e94d4735474b48e574485db325fa9160d052ba163a782763e57"), ("9.0.23", "dc7e82e2e22de62a15194bd347dc26fc0d4f8c791717a4558e139a1053f11cbc"), ("9.0.23", "a0b462512a220baa0030e121cba1a2bef04548a5d049729f1ede95ca129ded81")),
    "10.0": (("10.0.16", "a77bf9e3cd00f9872931e4bc510edf7130a9cbb9c1975cfadcd83c66c3d95819"), ("10.0.16", "7601700b5f0201328a4f33d572607ae70c1a041a75d618cbd7344031780175ec"), ("10.0.16", "c362c367dec550214adb7303e0a1fc687af0016efd732a6a60c22a57e2647cc5")),
}


def _refs(name: str, title: str, package: str, version: str, sha: str, only: str, check: str) -> None:
    TOOLS[name] = {"title": title, "version": version, "about": "describes the system libraries to the C# compiler", "license": "MIT", "home": "https://www.nuget.org/packages/" + package, "check": check, "strip": only.count("/"), "mb": 21 if "NETFramework" in package else 7, "for": "demand",
                   "any": (_NUGET.format(package.lower(), version), sha), "only": only, "keep": r"(?!.*\.xml$)"}


# ---- the compilers of a port to another language (rev/port.py)
_RUST = "https://static.rust-lang.org/dist/2026-12-24/{}-1.101.0-x86_64-{}.tar.xz"
TOOLS["cpp"] = {**{k: v for k, v in TOOLS["zig"].items() if k != "keep"}, "title": "C++ compiler (Zig, with the system libraries)", "about": "compiles a program ported to C++", "for": "demand", "skip": r"^(doc|lib/(docs|init|libtsan|build-web|fuzzer))"}
TOOLS["pyport"] = {**{k: v for k, v in TOOLS["python312"].items() if k != "skip"}, "title": "Python 3.12", "about": "runs a program ported to Python", "skip": r"(^share/|/test/|/idlelib/|^include/|^libs/)"}
TOOLS["rust"] = {
    "title": "Rust", "version": "1.101.0", "about": "compiles a program ported to Rust", "license": "MIT or Apache-2.0", "home": "https://www.rust-lang.org", "check": f"bin/rustc{EXE}", "strip": 2, "mb": 200, "for": "demand", "skip": r"(^share/|^manifest\.in$|^etc/)",
    "win": (_RUST.format("rustc", "pc-windows-gnu"), "c6014908d7ac053a3255c2dc84b2e5ca610f025e2e2fde61ee355d207847a790"),
    "linux": (_RUST.format("rustc", "unknown-linux-gnu"), "e4b015cbd2cc8abd44ab79e97f813e9f6053069ef1cb3093829d2f25e1a6baed"),
    "more_win": [(_RUST.format("cargo", "pc-windows-gnu"), "df31a4240697a3b3adb281080b880a2077d35de599e3f8810130a07efcae01e3"), (_RUST.format("rust-std", "pc-windows-gnu"), "5ea6ae34ad54afa4a0c1a754777b1158672b4dba4e6f903f50c8e4d4616b306d"), (_RUST.format("rust-mingw", "pc-windows-gnu"), "e7c3d3faa0fe5a80b1b8014e9b27ec1a91af83793c10e0320833164939bd989a")],
    "more_linux": [(_RUST.format("cargo", "unknown-linux-gnu"), "3e345d27736d3fd84da125f6d9023c493bceaa3a8a6d5007cb3988a28fbca20e"), (_RUST.format("rust-std", "unknown-linux-gnu"), "6114df92459b012144a6cdefd7779549344a115cb145d55541a51cba7719b3b4")],
}

for _v, _packs in _REFS.items():
    for _k, _p, (_n, _s), _c in zip(("", "desktop", "web"), ("Microsoft.NETCore.App.Ref", "Microsoft.WindowsDesktop.App.Ref", "Microsoft.AspNetCore.App.Ref"), _packs, ("System.Runtime.dll", "WindowsBase.dll", "Microsoft.AspNetCore.dll")):
        _refs(f"net{_v}{_k}", f".NET {_v} reference {_k}".strip(), _p, _n, _s, f"ref/{'netcoreapp' if _v == '3.1' else 'net'}{_v}/", _c)
_refs("net48", ".NET Framework 4.8 reference", "Microsoft.NETFramework.ReferenceAssemblies.net48", "1.0.3", "8a7e348538e7eb91351696911689f49e3d4f63f8bab517432bbe159b8b1104a2", "build/.NETFramework/v4.8/", "mscorlib.dll")
_refs("netstandard", ".NET Standard 2.1 reference", "NETStandard.Library.Ref", "2.1.0", "46ea2fcbd10a817685b85af7ce0c397d12944bdc81209e272de1e05efd33c78a", "ref/netstandard2.1/", "netstandard.dll")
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
    if t.get("single"):  # the download is the tool itself
        os.makedirs(base, exist_ok=True)
        shutil.copyfile(arc, os.path.join(base, t["check"]))
        return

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
                for url, sha in t.get("more_win" if WIN else "more_linux") or []:  # a tool that comes in several archives
                    _download(url, sha, arc, (lambda x, t=t: say(f"{t['title']}: {x}")) if say else None, stop)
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
