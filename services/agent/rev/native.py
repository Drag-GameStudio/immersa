"""Machine code (C, C++, Rust, Go, Delphi...). Rizin finds the functions and who calls whom; this module says which part of the program each function belongs to.

A function is placed by the best evidence there is: its real name (Go, symbols), the source file its error messages name (Rust, C++ asserts), the system functions it calls
(network, files, windows...), and at last by its neighbours. Ghidra then turns the most important functions of every part into C-like pseudo-code."""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import tools as T
from .scan import hide

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
API = [  # (part, what it does, regular expression over “dll:function” of the system calls)
    ("Network", "talks to other computers", r"^(ws2_32|wininet|winhttp|dnsapi|iphlpapi|wsock32|urlmon|secur32|websocket|libcurl)[.\w]*:|:(socket|connect|getaddrinfo|recv|recvfrom|send|sendto|accept|listen|bind|gethostbyname|curl_\w+|SSL_\w+)$"),
    ("Encryption", "keys, hashes, encryption", r"^(bcrypt|ncrypt|crypt32|cryptbase|libcrypto)[.\w-]*:|:(Crypt\w+|BCrypt\w+|EVP_\w+|RAND_bytes)$"),
    ("3D graphics", "draws with the graphics card", r"^(d3d\d+\w*|dxgi|opengl32|vulkan-1|glu32|d2d1|dwrite|dcomp)[.\w]*:|:(gl[A-Z]\w+|vk[A-Z]\w+)$"),
    ("Sound", "plays and records sound", r"^(winmm|dsound|xaudio\w*|mmdevapi|avrt|openal32)[.\w]*:|:(snd_\w+|alBuffer\w*)$"),
    ("Controllers and input", "game pads, keyboard, mouse", r"^(xinput\w*|dinput8?|hid)[.\w]*:|:(GetAsyncKeyState|GetRawInput\w*|SetWindowsHookEx\w*|SendInput|GetKeyboardState)$"),
    ("Windows and controls", "windows, dialogs, menus", r"^(comctl32|comdlg32|uxtheme|dwmapi|shcore|libgtk[-\w.]*|libx11[-\w.]*):|:(CreateWindow\w*|DefWindowProc\w*|DialogBox\w*|MessageBox\w*|SendMessage\w*|SetWindow\w+|ShowWindow|GetDlgItem\w*|TrackPopupMenu\w*|LoadCursor\w*|RegisterClass\w*|XCreateWindow)$"),
    ("Drawing", "text, pictures, printing", r"^(gdi32|gdiplus|msimg32|windowscodecs|winspool)[.\w]*:|:(BeginPaint|EndPaint|GetDC|InvalidateRect|DrawText\w*|cairo_\w+)$"),
    ("Registry", "settings in the Windows registry", r":(Reg[A-Z]\w+|SHGetValue\w*|SHSetValue\w*)$"),
    ("Services and rights", "Windows services, accounts, access rights", r":(OpenSCManager\w*|CreateService\w*|StartService\w*|ControlService\w*|AdjustTokenPrivileges|OpenProcessToken|LookupPrivilege\w*|SetSecurity\w*|setuid|setgid)$"),
    ("Processes", "starts and controls programs", r":(CreateProcess\w*|ShellExecute\w*|OpenProcess|TerminateProcess|CreateToolhelp32Snapshot|Process32\w+|WaitForSingleObjectEx|fork|execv\w*|posix_spawn\w*|waitpid|kill)$"),
    ("Files and folders", "reads and writes files", r":(CreateFile\w*|ReadFile\w*|WriteFile\w*|FindFirstFile\w*|FindNextFile\w*|DeleteFile\w*|MoveFile\w*|CopyFile\w*|CreateDirectory\w*|RemoveDirectory\w*|GetFileAttributes\w*|SetFile\w+|MapViewOfFile\w*|GetTempPath\w*|fopen(64)?|fread|fwrite|open(at|64)?|opendir|readdir(64)?|unlink(at)?|rename(at)?|mkdir(at)?|f?stat(64)?|mmap)$"),
    ("Console", "reads and prints in the terminal", r":(WriteConsole\w*|ReadConsole\w*|SetConsole\w*|GetConsole\w*|ioctl|tcsetattr)$"),
    ("Components (COM)", "uses parts of Windows and other programs", r":(CoCreateInstance\w*|CoInitialize\w*|CoRegister\w+|CoGetClassObject|OleInitialize|OleRun|RegisterDragDrop|DoDragDrop|CreateBindCtx|StgOpen\w+)$"),
    ("Threads", "work in parallel", r":(CreateThread|_beginthreadex|CreateThreadpool\w*|pthread_create|QueueUserWorkItem|CreateIoCompletionPort)$"),
]
_API = [(n, d, re.compile(rx)) for n, d, rx in API]
ABOUT = {n: d for n, d, _ in API}
GO_STD = re.compile(r"^(runtime|internal|sync|syscall|reflect|fmt|os|io|bufio|bytes|strings|strconv|sort|slices|maps|math|time|unicode|errors|context|encoding|crypto|net|path|regexp|text|html|hash|compress|archive|container|log|flag|mime|embed|iter|unique|go|type|vendor|debug|database|image|testing|expvar|index|plugin|weak|cmp|main\.init)([./]|$|:)")


class NativeError(RuntimeError):
    pass


def _run(cmd: list[str], work: Path, timeout: int, hold=None) -> tuple[int, str]:
    """Runs a tool. hold(proc) lets “Stop” reach it."""
    kw = {"start_new_session": True} if sys.platform != "win32" else {}
    p = subprocess.Popen(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=T.env(work), creationflags=NOWIN, **kw)
    if hold:
        hold(p)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/pid", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NOWIN)
        else:
            import os
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        p.communicate()
        return -1, "timeout"
    finally:
        if hold:
            hold(None)


def rizin(binary: Path, work: Path, timeout: int = 900, hold=None) -> dict:
    """{"functions", "imports", "sections", "symbols"} of a binary. A big one that takes too long is read again without the deep analysis."""
    work.mkdir(parents=True, exist_ok=True)
    big = binary.stat().st_size > (60 << 20)
    names = {"fn": "aflj", "im": "iij", "sec": "iSj", "ex": "iEj"}
    for level in (("aa",) if big else ("aaa", "aa")):
        for k in names:
            (work / f"{k}.json").unlink(missing_ok=True)
        script = ";".join([level, *(f"{c} > {k}.json" for k, c in names.items())])
        code, out = _run([str(T.path("rizin")), "-NN", "-e", "scr.color=0", "-e", "scr.interactive=false", "-qc", script, str(binary)], work, timeout, hold)
        got = {}
        for k in names:
            try:
                got[k] = json.loads((work / f"{k}.json").read_text(encoding="utf-8", errors="replace") or "[]")
            except (OSError, ValueError):
                got[k] = []
        if got["fn"]:
            return {"functions": got["fn"], "imports": got["im"], "sections": got["sec"], "exports": got["ex"], "level": level}
        if code == -1:
            timeout = max(120, timeout // 2)
    raise NativeError("Rizin found no functions" + (" (it took too long)" if code == -1 else ": " + out.strip()[-200:]))


class Memory:
    """Reads the file the way the program sees it: by address."""

    def __init__(self, path: Path, sections: list[dict], bits: int):
        self.d = path.read_bytes()
        self.s = sorted((int(x.get("vaddr") or 0), int(x.get("paddr") or 0), min(int(x.get("size") or 0), int(x.get("vsize") or x.get("size") or 0) or int(x.get("size") or 0))) for x in sections if x.get("size") and x.get("vaddr"))
        self.fmt, self.w = ("<Q", 8) if bits == 64 else ("<I", 4)

    def at(self, va: int, n: int) -> bytes:
        for v, p, size in self.s:
            if v <= va < v + size:
                return self.d[p + va - v:p + va - v + min(n, size - (va - v))]
        return b""

    def text(self, va: int, follow: bool = True) -> str:
        """The string at an address, or at the address that is written there (Rust and Go keep a pointer to the text)."""
        b = self.at(va, 260)
        m = re.match(rb"[\x20-\x7e]{4,}", b)
        if m:
            return m.group().decode("ascii")
        m = re.match(rb"(?:[\x20-\x7e]\x00){4,}", b)
        if m:
            return m.group().decode("utf-16-le")
        if follow and len(b) >= self.w:
            q = struct.unpack(self.fmt, b[:self.w])[0]
            return self.text(q, False) if q else ""
        return ""


SRC = re.compile(r"(?:[A-Za-z]:)?[\\/]?(?:[\w.+-]+[\\/])+[\w.+-]+?\.(?:rs|cpp|cxx|cc|c|hpp|h|pas)(?![\w])")


def source_part(s: str) -> tuple[str, str] | None:
    """("own", "src/net") or ("lib", "regex") for a source path in a message; None for the language's own library."""
    m = SRC.search(s)
    if not m:
        return None
    p = m.group(0).replace("\\", "/")
    if re.search(r"/rustc/|(^|/)library/(core|std|alloc)/|(core|std|alloc)/src/.*\.rs$|/vctools/|/crt/|minkernel|/gcc/|mingw", p, re.I):
        return None
    c = re.search(r"/(?:registry/src/[^/]+|checkouts|rust/deps)/([\w-]+?)-(?:\d[\w.+-]*|[0-9a-f]{16})/", p)
    if c:
        return "lib", c.group(1)
    top = re.search(r"(?:src|source|lib|crates|packages|app|core|engine|modules)/.*", p, re.I)  # from the first folder of the sources on
    parts = (top.group(0) if top else "/".join(p.split("/")[-3:])).split("/")
    if len(parts) > 3 and parts[0].lower() in ("crates", "packages", "modules"):  # crates/searcher/src/lines.rs -> crates/searcher
        return "own", "/".join(parts[:2])
    return "own", "/".join(parts[:-1] if len(parts) > 2 else parts)[-60:]


def _go_names(data: bytes, mod: str) -> dict[str, str]:
    """Rizin's safe names back to the real ones: Go keeps the full name of every function."""
    out = {}
    for m in re.finditer(rb"[A-Za-z_][\w.\-/]*[\w)]?(?:\.\(\*?[\w\[\].]+\))?(?:\.[\w\-\[\].]+)+(?=\x00)", data):
        s = m.group().decode("ascii", "replace")
        if len(s) < 200:
            out.setdefault(re.sub(r"\W", "_", s), s)
    return out


def go_package(name: str) -> str:
    """github.com/x/y/src.(*Terminal).Loop.func1 -> github.com/x/y/src"""
    head, _, tail = name.rpartition("/")
    return (head + "/" if head else "") + tail.split(".")[0]


def go_info(data: bytes) -> dict:
    """The module and its dependencies, written into the program by the Go compiler."""
    m = re.search(rb"path\t([^\n\x00]+)\n(?:mod\t([^\t\n]+)\t([^\t\n]*)[^\n]*\n)?((?:(?:dep|=>)\t[^\n]+\n)*)", data)
    if not m:
        return {}
    deps = {a.decode(): b.decode() for a, b in re.findall(rb"dep\t([^\t\n]+)\t([^\t\n]+)", m.group(4))}
    return {"path": m.group(1).decode("utf-8", "replace"), "module": (m.group(2) or m.group(1)).decode("utf-8", "replace"), "version": (m.group(3) or b"").decode("utf-8", "replace"), "deps": deps}


def analyze(binary: Path, info: dict, work: Path, hold=None, say=None, top: int = 60) -> dict:
    """The parts of a native program. -> {"units": [...], "edges": {(a, b): calls}, "libs": {name: version}, "stats"}"""
    rz = rizin(binary, work, hold=hold)
    return classify(rz, binary, info, say, top)


def classify(rz: dict, binary: Path, info: dict, say=None, top: int = 60) -> dict:
    mem = Memory(binary, rz["sections"], int(info.get("bits") or 64))
    go = go_info(mem.d) if "Go" in (info.get("traces") or []) else {}
    real = _go_names(mem.d, go.get("module", "")) if go else {}
    imp = {}
    for x in rz["imports"]:
        if x.get("plt"):
            imp[int(x["plt"])] = f"{str(x.get('libname') or '').lower()}:{x.get('name', '')}"
    F: dict[int, dict] = {}
    for f in rz["functions"]:
        a = int(f.get("offset") or 0)
        name = str(f.get("name") or "")
        if a in imp or name.startswith(("sub.", "sym.imp.", "loc.imp.")):
            continue
        F[a] = {"addr": a, "raw": name, "size": int(f.get("realsz") or f.get("size") or 0), "cc": int(f.get("cc") or 0), "in": int(f.get("indegree") or 0), "calls": Counter(), "api": set(), "str": [], "part": ""}
    for f in rz["functions"]:
        me = F.get(int(f.get("offset") or 0))
        if not me:
            continue
        for r in f.get("callrefs") or []:
            to = int(r.get("to") or 0)
            if to in imp:
                me["api"].add(imp[to])
            elif to in F and to != me["addr"] and r.get("type") == "CALL":
                me["calls"][to] += 1
        for r in (f.get("datarefs") or [])[:400]:
            to = int(r.get("to") or 0)
            if to in imp:
                me["api"].add(imp[to])
                continue
            s = mem.text(to)
            if s and s not in me["str"] and len(me["str"]) < 60:
                me["str"].append(s)
    libs: dict[str, str] = dict(go.get("deps") or {})
    lib_parts: set[str] = set()
    fixed = set()
    for f in F.values():
        n = re.sub(r"^(sym|dbg|fcn|loc|method|entry\d*)\.(go\.)?", "", f["raw"])
        f["name"] = n if not re.match(r"^(fcn|loc|case|int|unk|switch)\b", f["raw"]) and re.search(r"[A-Za-z]", n) else f"fn_{f['addr']:x}"
        if go:
            f["name"] = real.get(n) or real.get(re.sub(r"\W", "_", n)) or f["name"]
            pk = go_package(f["name"])
            if f["name"].startswith("fn_") or GO_STD.match(pk):
                f["part"] = "Go runtime"
                lib_parts.add("Go runtime")
            else:
                mod = go.get("module") or ""
                own = pk == "main" or (mod and (pk == mod or pk.startswith(mod + "/")))
                dep = next((d for d in libs if pk == d or pk.startswith(d + "/")), "")
                f["part"] = (pk[len(mod):].strip("/") or "main") if own and pk != "main" else "main" if own else dep or "/".join(pk.split("/")[:3])
                if not own:
                    lib_parts.add(f["part"])
            fixed.add(f["addr"])
            continue
        own = Counter()
        for s in f["str"]:
            sp = source_part(s)
            if sp:
                own[sp] += 1
        if own:
            (kind, part), _ = own.most_common(1)[0]
            f["part"] = part
            if kind == "lib":
                lib_parts.add(part)
                libs.setdefault(part, "")
            fixed.add(f["addr"])
            continue
        if "::" in f["name"]:  # C++ with symbols
            f["part"] = f["name"].split("(")[0].split("::")[0]
            fixed.add(f["addr"])
        if f["raw"].startswith(("flirt.", "sym.flirt.")) or f["name"].startswith("flirt."):  # recognised by its signature: the compiler's own code
            f["name"], f["part"] = f["name"].replace("flirt.", ""), "Compiler runtime"
            lib_parts.add("Compiler runtime")
            fixed.add(f["addr"])
    if go:
        _go_types(F, lib_parts)
    else:
        freq = Counter(n for f in F.values() for n in {p for a in f["api"] for p, _, rx in _API if rx.search(a)})
        for f in F.values():
            if f["part"]:
                continue
            votes = {p for a in f["api"] for p, _, rx in _API if rx.search(a)}
            if votes:
                f["part"] = min(votes, key=lambda p: (freq[p], p))
                fixed.add(f["addr"])
        few = {p for p, n in Counter(f["part"] for f in F.values() if f["part"] in ABOUT).items() if n < 3}
        for f in F.values():
            if f["part"] in few:  # one lonely function is not a part of the program
                f["part"] = ""
                fixed.discard(f["addr"])
        order = sorted(F)
        side = {a: [b for b in (order[i - 1] if i else 0, order[i + 1] if i + 1 < len(order) else 0) if b and abs(b - a) < 0x4000] for i, a in enumerate(order)}
        _spread(F, fixed, side)
        _core(F, side)
        _squash(F, lib_parts)
    units: dict[str, dict] = {}
    for f in F.values():
        u = units.setdefault(f["part"], {"name": f["part"], "lib": f["part"] in lib_parts, "fns": [], "api": Counter(), "size": 0})
        u["fns"].append(f)
        u["size"] += f["size"]
        u["api"].update(f["api"])
    edges: Counter = Counter()
    for f in F.values():
        for to, n in f["calls"].items():
            b = F[to]["part"]
            if b != f["part"]:
                edges[(f["part"], b)] += n
    out = []
    for u in units.values():
        fns = sorted(u["fns"], key=lambda f: -(min(f["in"], 60) * (3 if f["size"] > 60 else 1) + len(f["calls"]) + len(f["api"]) * 4 + min(f["size"], 6000) / 60))
        out.append({"name": u["name"], "lib": u["lib"], "count": len(fns), "size": u["size"], "about": ABOUT.get(u["name"], ""), "api": [a for a, _ in u["api"].most_common(25)],
                    "strings": _telling(fns), "functions": [_fn(f, F) for f in fns[:top]]})
    out.sort(key=lambda u: (u["lib"], -u["size"]))
    return {"units": out, "edges": dict(edges), "libs": libs, "go": go, "stats": {"functions": len(F), "named": sum(1 for f in F.values() if not f["name"].startswith("fn_")), "level": rz.get("level", "")}}


def _fn(f: dict, F: dict) -> dict:
    return {"name": f["name"], "addr": f["addr"], "size": f["size"], "callers": f["in"], "calls": [F[a]["name"] for a, _ in f["calls"].most_common(10)], "api": sorted(a.split(":")[1] for a in f["api"])[:12],
            "strings": [hide(s)[:100] for s in f["str"] if _good(s)][:5]}


def _good(s: str) -> bool:
    return len(s) >= 5 and bool(re.search(r"[A-Za-z]{4}", s)) and not SRC.fullmatch(s.strip())


def _telling(fns: list[dict]) -> list[str]:
    seen = dict.fromkeys(hide(s)[:120] for f in fns[:300] for s in f["str"] if _good(s) and (" " in s.strip() or "%" in s or "/" in s))
    return list(seen)[:30]


def _go_types(F: dict, lib_parts: set, share: float = 0.35) -> None:
    """A Go program is often one big package: it is divided by its types (the receivers of the methods)."""
    own = [f for f in F.values() if f["part"] not in lib_parts]
    for part, n in Counter(f["part"] for f in own).items():
        if n < 100 or n < share * len(own):
            continue
        typ = {f["addr"]: m.group(1) for f in own if f["part"] == part and (m := re.search(r"\.\(?\*?([A-Z_a-z]\w*)(?:\[[^\]]*\])?\)?\.\w", f["name"][f["name"].rfind("/") + 1:]))}
        for t in {t for t, k in Counter(typ.values()).items() if k >= 8 and not re.fullmatch(r"init|glob|func\d*", t)}:
            for a, x in typ.items():
                if x == t:
                    F[a]["part"] = f"{part}: {t}"


def _squash(F: dict, lib_parts: set, most: int = 22) -> None:
    """At most 22 own parts: folders that are too small join the folder above, the smallest ones are put together."""
    for _ in range(3):
        n = Counter(f["part"] for f in F.values() if f["part"] not in lib_parts)
        if len(n) <= most:
            return
        up = {p: "/".join(p.split("/")[:-1]) for p, _ in n.most_common()[most // 2:] if p.count("/") >= 2}
        if not up:
            break
        for f in F.values():
            f["part"] = up.get(f["part"], f["part"])
    keep = {p for p, _ in Counter(f["part"] for f in F.values() if f["part"] not in lib_parts).most_common(most - 1)}
    for f in F.values():
        if f["part"] not in keep and f["part"] not in lib_parts:
            f["part"] = "Small parts"


def _spread(F: dict, fixed: set, side: dict | None = None) -> None:
    """A function without evidence of its own belongs where most of its neighbours are (three rounds): the ones it calls, the ones that call it,
    and the ones next to it in the file, because a compiler keeps the functions of one source file together."""
    back = defaultdict(Counter)
    for f in F.values():
        for to, n in f["calls"].items():
            back[to][f["addr"]] += n
    for _ in range(3):
        new = {}
        for a, f in F.items():
            if a in fixed or f["part"]:
                continue
            v: Counter = Counter()
            for b, n in [*f["calls"].items(), *back[a].items()]:
                if F[b]["part"] and F[b]["in"] < 200:  # a helper everybody calls says nothing
                    v[F[b]["part"]] += min(n, 3)
            for b in (side or {}).get(a, ()):
                if F[b]["part"]:
                    v[F[b]["part"]] += 1
            total = sum(v.values())
            if total >= 2 and v.most_common(1)[0][1] / total >= 0.6:
                new[a] = v.most_common(1)[0][0]
        for a, p in new.items():
            F[a]["part"] = p
        if not new:
            break


def communities(near: dict[int, Counter], levels: int = 4) -> dict[int, int]:
    """Groups of functions that call each other more than the others (the Louvain method: move a node to the neighbour group where the modularity grows most, then join the groups and repeat)."""
    where = {a: a for a in near}
    graph = {a: Counter({b: n for b, n in v.items() if b in near and b != a}) for a, v in near.items()}
    inner: Counter = Counter()  # links inside a joined node
    for _ in range(levels):
        total = sum(sum(v.values()) for v in graph.values()) + sum(inner.values())
        if not total:
            break
        deg = {a: sum(v.values()) + inner[a] for a, v in graph.items()}
        com = {a: a for a in graph}
        weight = dict(deg)
        moved_any = False
        for _round in range(12):
            moved = 0
            for a in sorted(graph):
                old = com[a]
                weight[old] -= deg[a]
                v: Counter = Counter()
                for b, n in graph[a].items():
                    v[com[b]] += n
                best, gain = old, v[old] - deg[a] * weight[old] / total
                for c, n in sorted(v.items()):
                    g = n - deg[a] * weight[c] / total
                    if g > gain + 1e-9:
                        best, gain = c, g
                com[a] = best
                weight[best] += deg[a]
                moved += best != old
            moved_any |= moved > 0
            if moved <= len(graph) // 500:
                break
        if not moved_any:
            break
        where = {a: com[c] for a, c in where.items()}
        g2: dict[int, Counter] = {c: Counter() for c in set(com.values())}
        in2: Counter = Counter()
        for a, v in graph.items():
            in2[com[a]] += inner[a]
            for b, n in v.items():
                if com[a] == com[b]:
                    in2[com[a]] += n
                else:
                    g2[com[a]][com[b]] += n
        graph, inner = g2, in2
    return where


def _core(F: dict, side: dict | None = None, most: int = 8) -> None:
    """The rest is the program's own logic. A big rest is divided into groups of functions that mostly call each other."""
    rest = {a for a, f in F.items() if not f["part"]}
    if not rest:
        return
    near = defaultdict(Counter)
    hub = {a for a in rest if F[a]["in"] > max(40, len(rest) // 25)}
    for a in rest - hub:
        for b, n in F[a]["calls"].items():
            if b in rest and b not in hub:
                near[a][b] += n
                near[b][a] += n
        for b in (side or {}).get(a, ()):
            if b in rest and b not in hub:
                near[a][b] += 2
    label = communities({a: near[a] for a in rest - hub})
    sizes = Counter(label[a] for a in rest - hub)
    big = [k for k, n in sizes.most_common(most) if n >= max(15, len(rest) * 0.03)] if len(rest) > 150 else []
    for a in rest:
        F[a]["part"] = f"Logic {big.index(label[a]) + 1}" if label.get(a) in big else "Shared code" if a in hub else "Core logic"


# ---------------- pseudo-code (Ghidra) ----------------
SCRIPT = r'''// Immersa: decompiles the functions listed in a file (one address per line) into another file.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;

public class ImmersaDecompile extends GhidraScript {
    public void run() throws Exception {
        String[] a = getScriptArgs();
        DecompInterface d = new DecompInterface();
        d.openProgram(currentProgram);
        long end = System.currentTimeMillis() + Long.parseLong(a[2]) * 1000;
        try (Writer w = new OutputStreamWriter(new FileOutputStream(a[1]), StandardCharsets.UTF_8)) {
            for (String line : Files.readAllLines(Paths.get(a[0]))) {
                if (monitor.isCancelled() || System.currentTimeMillis() > end) break;
                Address at = toAddr(Long.parseUnsignedLong(line.trim(), 16));
                Function f = getFunctionAt(at);
                if (f == null) f = getFunctionContaining(at);
                if (f == null) { disassemble(at); f = createFunction(at, null); }
                if (f == null) continue;
                DecompileResults r = d.decompileFunction(f, 40, monitor);
                if (r.decompileCompleted()) w.write("\u0001" + line.trim() + "\n" + r.getDecompiledFunction().getC() + "\n");
                w.flush();
            }
        }
    }
}
'''


def ghidra(binary: Path, addresses: list[int], work: Path, budget: int = 900, hold=None) -> dict[int, str]:
    """{address: pseudo-code}. What was ready before the time ran out is kept."""
    if not addresses:
        return {}
    g = T.folder("ghidra")
    work.mkdir(parents=True, exist_ok=True)
    (work / "ImmersaDecompile.java").write_text(SCRIPT, encoding="utf-8")
    want, got = work / "want.txt", work / "got.txt"
    want.write_text("\n".join(f"{a:x}" for a in addresses), encoding="utf-8")
    got.unlink(missing_ok=True)
    proj = work / "project"
    import shutil
    shutil.rmtree(proj, ignore_errors=True)
    proj.mkdir()
    small = binary.stat().st_size < (12 << 20)
    cmd = [str(T.path("jdk")), "-Xmx2g", "-Djava.awt.headless=true", f"-Dapplication.settingsdir={work}", f"-Dapplication.cachedir={work}", f"-Dapplication.tempdir={work}", f"-Djava.io.tmpdir={work}", f"-Duser.home={work}",
           "-Djava.system.class.loader=ghidra.GhidraClassLoader", "-Dfile.encoding=UTF8", "-Duser.language=en", "-Duser.country=US", "--add-opens=java.base/java.lang=ALL-UNNAMED", "--add-opens=java.base/java.util=ALL-UNNAMED", "-cp", str(g / "Ghidra/Framework/Utility/lib/Utility.jar"), "ghidra.Ghidra", "ghidra.app.util.headless.AnalyzeHeadless",
           str(proj), "immersa", "-import", str(binary), "-scriptPath", str(work), "-postScript", "ImmersaDecompile.java", str(want), str(got), str(max(60, budget // 2)), "-deleteProject", "-analysisTimeoutPerFile", str(max(60, budget // 2)),
           *([] if small else ["-noanalysis"])]
    code, out = _run(cmd, work, budget + 120, hold)
    shutil.rmtree(proj, ignore_errors=True)
    res = {}
    if got.is_file():
        for part in got.read_text(encoding="utf-8", errors="replace").split("\u0001")[1:]:
            head, _, body = part.partition("\n")
            try:
                res[int(head, 16)] = re.sub(r"\bFUN_0*([0-9a-f]+)\b", r"fn_\1", hide(body.strip()))[:20000]
            except ValueError:
                continue
    if not res:
        raise NativeError("Ghidra gave no code: " + (" ".join(x for x in out.splitlines() if "ERROR" in x or "Exception" in x)[-300:] or ("it took too long" if code == -1 else out.strip()[-300:])))
    return res


def file_name(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", part).strip("_.")[:60] or "part"


def write(res: dict, binary: str, out: Path, code: dict[int, str] | None = None) -> dict[str, str]:
    """One .c file per own part: which parts it uses, its functions, pseudo-code when there is some. -> {part: file name}"""
    out.mkdir(parents=True, exist_ok=True)
    own = [u for u in res["units"] if not u["lib"]]
    names: dict[str, str] = {}
    for u in own:
        n = file_name(u["name"])
        while n.lower() + ".c" in {x.lower() for x in names.values()}:
            n += "_"
        names[u["name"]] = n + ".c"
    clean = lambda s: s.replace("*/", "* /").replace("/*", "/ *").replace("\\", "/")  # noqa: E731
    for u in own:
        uses = sorted(((b, n) for (a, b), n in res["edges"].items() if a == u["name"]), key=lambda x: -x[1])
        L = [f"/* {clean(u['name'])}: a part of {clean(binary)}, restored from machine code by Immersa.", f"   {u['count']} functions, {u['size']} bytes of code." + (f" It {u['about']}." if u["about"] else ""),
             "   This is pseudo-code for reading: it does not compile, and names like fn_401000 are addresses, not the author's names. */"]
        L += [f'#include "{names[b]}"  // {n} calls' for b, n in uses if b in names]
        lib = [f"{b} ({n})" for b, n in uses if b not in names]
        if lib:
            L.append("// libraries: " + ", ".join(lib[:12]))
        if u["api"]:
            L.append("// system calls: " + ", ".join(a.split(":")[1] for a in u["api"][:25]))
        L += [f"// text: {clean(s)}" for s in u["strings"][:12]]
        for f in u["functions"]:
            L += ["", f"// {clean(f['name'])}  at 0x{f['addr']:x}, {f['size']} bytes, called {f['callers']} times"]
            if f["calls"]:
                L.append("//   calls: " + clean(", ".join(f["calls"])))
            if f["api"]:
                L.append("//   system: " + ", ".join(f["api"]))
            L += [f"//   text: {clean(s)}" for s in f["strings"][:3]]
            body = (code or {}).get(f["addr"])
            if body:
                L.append(body)
        (out / names[u["name"]]).write_text("\n".join(L) + "\n", encoding="utf-8")
    return names


def worth(res: dict, per_part: int = 10, most: int = 140) -> list[int]:
    """Functions for the decompiler: the most important ones of every own part, the biggest parts first."""
    out: list[int] = []
    own = [u for u in res["units"] if not u["lib"]]
    for k in range(per_part):
        out += [u["functions"][k]["addr"] for u in own if len(u["functions"]) > k]
    return out[:most]


def since(t: float) -> str:
    s = int(time.time() - t)
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"
