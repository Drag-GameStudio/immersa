"""What is in the folder of a program. Pure Python: works before any tool is installed."""
from __future__ import annotations

import mmap
import os
import re
import struct
from pathlib import Path

from shared.compiled import BIN_EXT, HELPER, magic, pick_main

from . import unpack as U

MAX_FILES, MAX_PARSED = 30000, 500

# file name -> (what it is, group). Libraries many programs ship; everything here is not the program's own code.
LIBS = [
    (r"qt[56]?\w*(core|gui|widgets|network|qml|quick)?d?\.dll|libqt[56]\w+\.so.*", "Qt", "window toolkit"), (r"libcef|chrome_elf|chrome_\d+", "Chromium (CEF)", "browser engine"),
    (r"(lib)?(ffmpeg|avcodec|avformat|avutil|avfilter|swscale|swresample)[-\d.]*", "FFmpeg", "audio and video"), (r"libvlc\w*", "VLC", "audio and video"), (r"(lib)?mpv[-\d]*", "mpv", "audio and video"),
    (r"(lib)?(ssl|crypto|ssleay32|libeay32)[-\w.]*", "OpenSSL", "encryption"), (r"(lib)?curl[-\w]*", "libcurl", "network"), (r"(lib)?sqlite3?[-\w]*|e_sqlite3", "SQLite", "database"),
    (r"(lib)?z(lib)?\d*(1|wapi)?", "zlib", "compression"), (r"(lib)?(png|jpeg|turbojpeg|webp|tiff|freetype|harfbuzz|skia\w*)[-\d.]*", "image and font libraries", "graphics"),
    (r"sdl[23]?(_\w+)?", "SDL", "window, input and sound"), (r"glfw3?", "GLFW", "window and input"), (r"openal\w*|fmod\w*|bass\w*|xaudio\w*|irrklang", "sound library", "sound"),
    (r"d3dcompiler_\d+|dxcompiler|dxil|d3dx\w+|vulkan-1|libegl|libglesv2|opengl32sw|vk_swiftshader", "graphics runtime", "graphics"), (r"steam_api(64)?|steamworks\.net|eossdk-\w+|galaxy(64)?", "store SDK (Steam / Epic / GOG)", "platform"),
    (r"physx\w*|nvtoolsext\w*|havok\w*", "PhysX", "physics"), (r"python3?\d*|libpython[\d.]+", "Python", "scripting"), (r"lua\d*|luajit", "Lua", "scripting"), (r"v8\w*|node", "V8 / Node.js", "scripting"),
    (r"onnxruntime\w*", "ONNX Runtime", "machine learning"), (r"torch\w*|c10\w*", "PyTorch", "machine learning"), (r"opencv_\w+", "OpenCV", "computer vision"), (r"cublas\w*|cudnn\w*|cudart\w*|nvcuda", "CUDA", "graphics card computing"),
    (r"boost_\w+|libboost_\w+.*", "Boost", "C++ library"), (r"webview2loader|microsoft\.web\.webview2\.\w+", "WebView2", "browser engine"), (r"wx(base|msw)\w*", "wxWidgets", "window toolkit"), (r"icu\w+", "ICU", "text"),
    (r"vcruntime\w*|msvcp\w*|msvcr\w*|ucrtbase|concrt\w*|vcomp\w*|mfc\w*|api-ms-win-.*|libgcc\w*|libstdc\+\+.*|libwinpthread.*|dbghelp|mscoree|hostfxr|hostpolicy|coreclr|clrjit|clrcompression|mscordaccore\w*|mscordbi|createdump|system\.private\.\w+", "language runtime", "runtime"),
    (r"newtonsoft\.json", "Newtonsoft.Json", "JSON"), (r"serilog.*|nlog.*|log4net", "logging library", "logs"), (r"dapper|entityframework.*|microsoft\.entityframeworkcore.*", "database access library", "database"),
    (r"(system|microsoft|windowsbase|presentation\w+|netstandard|mscorlib|accessibility|uiautomation\w*|reachframework|penimc\w*|wpfgfx\w*)(\..*)?", ".NET libraries", "runtime"),
    (r"unityengine.*|unity\..*|unityplayer|mono-2\.0\w*|monobleedingedge", "Unity engine", "game engine"),
]
_LIBS = [(re.compile(rx + (r"" if rx.endswith(".*") else r"(\.dll|\.so[.\d]*|\.exe|\.pyd|\.dylib)?") + "$", re.I), n, g) for rx, n, g in LIBS]

PEARL = bytes([0x8b, 0x12, 0x02, 0xb9, 0x6a, 0x61, 0x20, 0x38, 0x72, 0x7b, 0x93, 0x02, 0x14, 0xd7, 0xa0, 0x32, 0x13, 0xf5, 0xb9, 0xe6, 0xef, 0xae, 0x33, 0x18, 0xee, 0x3b, 0x2d, 0xce, 0x24, 0xb3, 0x6a, 0xae])  # a .NET single-file bundle
MARKS = [(U.MEI, "Python (PyInstaller)"), (b"Go build ID:", "Go"), (b"\xff Go buildinf:", "Go"), (b"/rustc/", "Rust"), (b"rust_panic", "Rust"), (b"AU3!EA06", "AutoIt"), (b"NUITKA_", "Python (Nuitka)"), (b"Embarcadero", "Delphi"), (b"Borland", "Delphi"),
         (b"Inno Setup", "installer (Inno Setup)"), (b"Nullsoft.NSIS", "installer (NSIS)"), (b"UnrealEngine", "Unreal Engine"), (b"UPX!", "packed with UPX"), (b"VMProtect", "protected with VMProtect"), (b".themida", "protected with Themida")]


def library(name: str) -> tuple[str, str] | None:
    base = name.rsplit("/", 1)[-1]
    return next(((n, g) for rx, n, g in _LIBS if rx.match(base)), None)


def _version(pe) -> dict:
    out = {}
    for fi in getattr(pe, "FileInfo", None) or []:
        for x in fi:
            for st in getattr(x, "StringTable", None) or []:
                for k, v in st.entries.items():
                    out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace").strip("\0 ")
    return {b: out[a][:120] for a, b in (("CompanyName", "company"), ("ProductName", "product"), ("FileDescription", "about"), ("ProductVersion", "version"), ("LegalCopyright", "copyright")) if out.get(a)}


def pe_info(path: Path, deep: bool = True) -> dict:
    import pefile
    D = pefile.DIRECTORY_ENTRY
    pe = pefile.PE(str(path), fast_load=True)
    try:
        dirs = [D["IMAGE_DIRECTORY_ENTRY_IMPORT"], D["IMAGE_DIRECTORY_ENTRY_RESOURCE"], D["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"], *([D["IMAGE_DIRECTORY_ENTRY_EXPORT"], D["IMAGE_DIRECTORY_ENTRY_DEBUG"]] if deep else [])]
        pe.parse_data_directories(directories=dirs)
        clr = pe.OPTIONAL_HEADER.DATA_DIRECTORY[D["IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR"]]
        imports: dict[str, list[str]] = {}
        for e in [*(getattr(pe, "DIRECTORY_ENTRY_IMPORT", None) or []), *(getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", None) or [])]:
            imports.setdefault((e.dll or b"").decode("latin-1").lower(), []).extend(i.name.decode("latin-1") for i in e.imports if i.name)
        ch = pe.OPTIONAL_HEADER.DllCharacteristics
        pdb = ""
        for d in getattr(pe, "DIRECTORY_ENTRY_DEBUG", None) or []:
            n = getattr(d.entry, "PdbFileName", None) if d.entry else None
            if n:
                pdb = n.split(b"\0")[0].decode("utf-8", "replace")
        names = [s.Name.rstrip(b"\0").decode("latin-1") for s in pe.sections]
        ex = getattr(pe, "DIRECTORY_ENTRY_EXPORT", None)
        return {"format": "pe", "arch": {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64"}.get(pe.FILE_HEADER.Machine, hex(pe.FILE_HEADER.Machine)), "bits": 64 if pe.PE_TYPE == 0x20B else 32,
                "gui": pe.OPTIONAL_HEADER.Subsystem == 2, "dll": bool(pe.FILE_HEADER.Characteristics & 0x2000), "dotnet": bool(clr.VirtualAddress and clr.Size), "imports": imports,
                "exports": [s.name.decode("latin-1") for s in ex.symbols if s.name][:400] if ex else [], "pdb": pdb, "sections": names, "protect": {"aslr": bool(ch & 0x40), "dep": bool(ch & 0x100), "cfg": bool(ch & 0x4000)}, **_version(pe)}
    finally:
        pe.close()


def elf_info(path: Path) -> dict:
    from elftools.elf.elffile import ELFFile
    with open(path, "rb") as f:
        e = ELFFile(f)
        dyn = e.get_section_by_name(".dynamic")
        need = [t.needed.lower() for t in dyn.iter_tags() if t.entry.d_tag == "DT_NEEDED"] if dyn else []
        syms = e.get_section_by_name(".dynsym")
        und, exp = [], []
        for s in (syms.iter_symbols() if syms else ()):
            if s.name:
                (und if s["st_shndx"] == "SHN_UNDEF" else exp).append(s.name)
        return {"format": "elf", "arch": {"x64": "x64", "x86": "x86", "AArch64": "arm64"}.get(e.get_machine_arch(), e.get_machine_arch()), "bits": e.elfclass, "gui": False, "dll": e["e_type"] == "ET_DYN" and not e.get_section_by_name(".interp"),
                "dotnet": False, "imports": {n: [] for n in need} | ({"": und} if und else {}), "exports": exp[:400], "pdb": "", "sections": [s.name for s in e.iter_sections()][:60], "stripped": e.get_section_by_name(".symtab") is None}


def info(path: Path, deep: bool = True) -> dict:
    """Everything known about one binary. Never raises: a damaged file is {"format", "error"}."""
    m = magic(path)
    try:
        if m == "pe":
            return pe_info(path, deep)
        if m == "elf":
            return elf_info(path)
    except Exception as e:  # noqa: BLE001 — files of strangers: any damage is possible
        return {"format": m, "error": f"{e.__class__.__name__}: {str(e)[:100]}", "imports": {}, "exports": []}
    return {"format": m, "imports": {}, "exports": []}


def marks(path: Path) -> list[str]:
    """Languages, packers and engines that leave a trace in the file."""
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as d:
            out = list(dict.fromkeys(n for b, n in MARKS if d.find(b) >= 0))
            i = d.find(PEARL)
            if i >= 8 and 0 < struct.unpack("<q", d[i - 8:i])[0] < len(d):
                out.append(".NET (one file)")
            return out
    except (OSError, ValueError):
        return []


def tech_of(b: dict, traces: list[str]) -> str:
    if b.get("dotnet") or ".NET (one file)" in traces:
        return ".NET"
    for t in ("Python (PyInstaller)", "Python (Nuitka)", "Go", "Rust", "AutoIt", "Delphi"):
        if t in traces:
            return t
    if b.get("format") in ("zip", "dex"):
        return "Android" if b["path"].lower().endswith((".apk", ".dex")) else "Java"
    if b.get("format") == "asar":
        return "JavaScript"
    return "C / C++"


def net_target(data: bytes) -> tuple[str, str]:
    """("core" / "framework" / "standard", version) of a .NET file, from the note its compiler leaves."""
    m = re.search(rb"\.NET(CoreApp|Framework|Standard),Version=v(\d+\.\d+)", data)
    if not m:
        return "framework", "4.0"
    return {b"CoreApp": "core", b"Framework": "framework", b"Standard": "standard"}[m[1]], m[2].decode()


def inventory(root: Path | str) -> dict:
    """Every compiled file of the program and what it is."""
    p = Path(root).resolve()
    one = p.is_file()
    base = p.parent if one else p
    bins, exts, total, size, cut = [], {}, 0, 0, False
    walk = [(str(base), [], [p.name])] if one else os.walk(p)
    for dp, dns, fns in walk:
        dns[:] = sorted(dns)
        rel = os.path.relpath(dp, base).replace("\\", "/")
        rel = "" if rel == "." else rel + "/"
        for fn in sorted(fns):
            if total >= MAX_FILES:
                cut = True
                break
            full = Path(dp) / fn
            try:
                if full.is_symlink():
                    continue
                s = full.stat().st_size
            except OSError:
                continue
            total, size = total + 1, size + s
            ext = full.suffix.lower()
            exts[ext] = exts.get(ext, 0) + 1
            if ext in BIN_EXT or re.search(r"\.so\.\d", fn) or (not ext and s > 4096 and magic(full)):
                bins.append({"path": rel + fn, "size": s, "ext": ext})
    named = [b for b in bins if b["ext"] in (".exe", ".jar", ".war", ".apk", "") and magic(base / b["path"])] or bins
    main = pick_main(named, p.stem if one else p.name)
    for b in sorted(bins, key=lambda b: (b is not main, b["path"].count("/"), -b["size"]))[:MAX_PARSED]:
        b.update(info(base / b["path"], deep=b is main or not library(b["path"])))
    if not main:
        return {"root": str(base), "name": p.stem if one else p.name, "main": None, "binaries": [], "files": total, "size": size, "types": {}, "cut": cut, "engine": "", "asar": [], "data": []}
    lower = {b["path"].lower(): b for b in bins}
    main["traces"] = marks(base / main["path"])
    main["tech"] = tech_of(main, main["traces"])
    engine = ""
    unity = next((b for b in bins if b["path"].lower().endswith("/managed/assembly-csharp.dll")), None)
    if "unityplayer.dll" in lower or unity:
        engine = "Unity"
    elif "Unreal Engine" in main["traces"] or re.search(r"-(win64|linux)-shipping", " ".join(lower)):
        engine = "Unreal Engine"
    asar = [b["path"] for b in bins if b["ext"] == ".asar" and "electron.asar" not in b["path"]]
    loose = next((d for d in ("resources/app",) if (base / d / "package.json").is_file()), "")
    if asar or loose:
        engine = "Electron"
        main["tech"] = "Electron"
    # a small native starter with the real program in a .dll of the same name (.NET Core)
    stem = os.path.splitext(main["path"])[0]
    core = lower.get((stem + ".dll").lower())
    if core and core.get("dotnet") and not main.get("dotnet"):
        main["starts"], main["tech"] = core["path"], ".NET"
    company = (main.get("company") or (core or {}).get("company") or "").lower()
    for b in bins:
        lib = library(b["path"])
        if b is main:
            b["role"] = "main"
        elif b is core or b is unity or (unity and re.search(r"/managed/assembly-csharp[\w-]*\.dll$", b["path"].lower())):
            b["role"] = "own"
        elif lib and engine != lib[0]:
            b["role"], b["lib"], b["group"] = "lib", lib[0], lib[1]
        elif b["ext"] == ".asar":
            b["role"] = "own"
        elif HELPER.search(b["path"].rsplit("/", 1)[-1]):
            b["role"] = "helper"
        elif b.get("company") and company and b["company"].lower() != company:
            b["role"], b["lib"], b["group"] = "lib", b.get("product") or b["company"], b["company"]
        elif engine in ("Electron", "Unity"):
            b["role"], b["lib"], b["group"] = "lib", os.path.basename(b["path"]), "native module"
        else:
            b["role"] = "own"
        b.setdefault("tech", tech_of(b, []))
    data = [e for e in (".db", ".sqlite", ".json", ".ini", ".xml", ".cfg", ".yaml", ".yml", ".toml", ".pak", ".lang", ".resx", ".lua", ".py", ".js", ".onnx", ".gguf") if exts.get(e)]
    bins.sort(key=lambda b: (("main", "own", "helper", "lib").index(b["role"]), -b["size"]))
    return {"root": str(base), "name": main.get("product") or (p.stem if one else p.name), "main": main["path"], "binaries": bins, "files": total, "size": size, "types": dict(sorted(exts.items(), key=lambda x: -x[1])[:25]), "cut": cut,
            "engine": engine, "asar": asar, "loose": loose, "data": data}


# ---------------- strings ----------------
ASCII = re.compile(rb"[\x20-\x7e]{5,2000}")
WIDE = re.compile(rb"(?:[\x20-\x7e]\x00){5,1000}")
SECRET = re.compile(r"(?i)(sk-[\w-]{16,}|gh[pousr]_\w{20,}|AKIA[0-9A-Z]{12,}|AIza[\w-]{30,}|xox[abpr]-[\w-]{10,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY-----.*|((?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*[\"']?)[^\s\"'&]{6,}|://[^/\s:@]+:[^/\s@]+@)")


def hide(s: str) -> str:
    """Keys and passwords inside a program are never shown or sent to the AI."""
    return SECRET.sub(lambda m: (m.group(2) or "") + "[hidden]" + ("@" if m.group(0).endswith("@") else ""), s)


NOISE_HOST = re.compile(r"(^|\.)(w3\.org|xmlsoap\.org|openxmlformats\.org|purl\.org|digicert\.com|verisign\.com|symcb\.com|symcd\.com|sectigo\.com|usertrust\.com|comodoca\.com|globalsign\.(com|net)|thawte\.com|entrust\.net|letsencrypt\.org|"
                        r"go\.microsoft\.com|schemas\.microsoft\.com|certum\.pl|example\.(com|org|net)|localhost|adobe\.com|iana\.org|ietf\.org|unicode\.org|gnu\.org|certificates\.\w+|ocsp\..*|crl\d*\..*)$", re.I)


def strings(path: Path, limit: int = 200 << 20):
    """(offset, text) of every readable string, normal and wide."""
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as d:
        end = min(len(d), limit)
        for rx, enc in ((ASCII, "ascii"), (WIDE, "utf-16-le")):
            for m in rx.finditer(d, 0, end):
                yield m.start(), m.group().decode(enc, "replace")


def hints(path: Path) -> dict:
    """What the strings of a binary tell about it: servers, registry keys, source files, classes, SQL, settings."""
    hosts, reg, src, classes, sql, cfg, args = {}, set(), set(), set(), set(), set(), set()
    try:
        it = strings(path)
        for _, s in it:
            for m in re.finditer(r"(https?|wss?|ftp|mqtt|amqp)://([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}|\d+\.\d+\.\d+\.\d+)", s):
                if not NOISE_HOST.search(m.group(2)) and len(hosts) < 300:
                    hosts.setdefault(m.group(2).lower(), m.group(1).lower())
            if len(s) > 400:
                continue
            if re.match(r"(HKEY_|HKLM\\|HKCU\\|SOFTWARE\\)", s, re.I) and len(reg) < 80:
                reg.add(s[:120])
            m = re.match(r"\.\?A[VU]([\w@?$]+?)@@", s)
            if m and "?" not in m.group(1) and "$" not in m.group(1) and len(classes) < 6000:
                classes.add("::".join(reversed(m.group(1).split("@"))))
            for m in re.finditer(r"(?:[A-Za-z]:)?[\\/]?(?:[\w.+-]+[\\/])+[\w.+-]+\.(?:cpp|cxx|cc|c|h|hpp|rs|go|pas|swift|m|mm|zig|nim)\b", s):
                if len(src) < 4000:
                    src.add(m.group(0).replace("\\", "/"))
            if re.match(r"\s*(CREATE TABLE|SELECT .+ FROM|INSERT INTO|UPDATE \w+ SET)\b", s, re.I) and len(sql) < 60:
                sql.add(" ".join(s.split())[:160])
            if re.fullmatch(r"[\w%~./\\ -]{3,80}\.(ini|cfg|conf|json|ya?ml|toml|xml|db|sqlite3?|log|dat)", s) and len(cfg) < 80:
                cfg.add(s.strip())
            if re.fullmatch(r"--?[a-z][\w-]{2,30}(=\S{0,20})?", s) and len(args) < 120:
                args.add(s)
    except (OSError, ValueError):
        pass
    return {"hosts": dict(sorted(hosts.items())), "registry": sorted(hide(x) for x in reg)[:40], "sources": sorted(src), "classes": sorted(classes), "sql": sorted(hide(x) for x in sql)[:30], "configs": sorted(cfg)[:40], "options": sorted(args)}
