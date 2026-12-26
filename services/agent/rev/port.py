"""Carries a compiled program over to another language: C++, Python or Rust.

    analyze()    can it be done, for each of the three languages, and why (no AI, a second)
    steps()      the restored code, divided into pieces Claude can carry over one after another
    check()      compiles the new program, runs its tests, counts what was carried over
    port/<lang>/ the new program; .immersa-port.json in it says how far it is, so the work can stop and go on

A port is written anew after the restored code: it does the same, it is not the same file. Nothing is called done that is not:
every function of the original is found again in the new code by a mark (“from: <name>”) or stands in skipped.txt with the reason."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from shared import models as MD
from shared.config import DATA

from . import build as B
from . import native as N
from . import scan as S
from . import tools as T

DIR, STATE = "port", ".immersa-port.json"
LANGS = {"cpp": {"title": "C++", "tool": "cpp", "ext": (".cpp", ".cc", ".cxx", ".h", ".hpp")},
         "python": {"title": "Python", "tool": "pyport", "ext": (".py",)},
         "rust": {"title": "Rust", "tool": "rust", "ext": (".rs",)}}
CODE = {".cs", ".java", ".kt", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".py"}
STEP = 45_000  # characters of restored code Claude gets in one step


class PortError(RuntimeError):
    pass


def facts(project: Path) -> dict:
    try:
        return json.loads((project / B.FACTS).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PortError("The program was not taken apart yet. Press “Take apart again” in the Code world.") from e


def folder(project: Path, lang: str) -> Path:
    if lang not in LANGS:
        raise PortError("Choose C++, Python or Rust")
    return project / DIR / lang


# ---------------- what there is to carry over ----------------
FN = re.compile(r"^// (\S.*?)  at 0x([0-9a-f]+), (\d+) bytes, called \d+ times$", re.M)


def inventory(project: Path, f: dict) -> list[dict]:
    """The program's own code: functions of machine code, files of everything else. -> [{"id", "group", "file", "size", "code"}]; code: False when only the name is known"""
    out: list[dict] = []
    root = project / B.OUT
    for top, w in (f.get("where") or {}).items():
        base = root / top
        if not base.is_dir():
            continue
        if w["how"] == "native":
            for c in sorted(base.glob("*.c")):
                t = c.read_text(encoding="utf-8", errors="replace")
                hits = list(FN.finditer(t))
                for k, m in enumerate(hits):
                    body = t[m.end():hits[k + 1].start() if k + 1 < len(hits) else len(t)]
                    code = bool(re.search(r"^[^/\s].*\n?\{|^\{", body, re.M))
                    out.append({"id": m[1] if len(f["where"]) == 1 else f"{top}:{m[1]}", "group": f"{top}/{c.name}", "file": f"{B.OUT}/{top}/{c.name}", "size": len(body) if code else 0, "code": code})
            continue
        for c in sorted(base.rglob("*")):
            if not c.is_file() or c.suffix.lower() not in CODE or c.name.endswith((".min.js", ".d.ts")) or "Properties/AssemblyInfo" in c.as_posix():
                continue
            rel = c.relative_to(root).as_posix()
            extra = c.with_name(c.stem + ".bytecode.txt")
            size = c.stat().st_size + (extra.stat().st_size // 3 if extra.is_file() else 0)
            out.append({"id": rel, "group": rel.rpartition("/")[0], "file": f"{B.OUT}/{rel}", "size": size, "code": w["how"] != "python" or extra.is_file()})
    return out


def _order(groups: list[str], f: dict) -> list[str]:
    """What others use comes first, so that a step finds what it needs."""
    unit = {}
    for p in f.get("parts") or []:
        for u in p["units"]:
            for x in u.get("files") or []:
                rel = x.removeprefix(B.OUT + "/")
                unit.setdefault(rel, u["id"])
                unit.setdefault(rel.rpartition("/")[0], u["id"])
    needs: dict[str, set] = {}
    for p in f.get("parts") or []:
        for a, b, _n in p["links"]:
            needs.setdefault(a, set()).add(b)
    left, out, done = list(groups), [], set()
    while left:
        mine = {unit.get(g) for g in left}
        g = min(left, key=lambda g: (len((needs.get(unit.get(g), set()) & mine) - {unit.get(g)} - done), left.index(g)))
        left.remove(g)
        out.append(g)
        if unit.get(g) not in {unit.get(x) for x in left}:
            done.add(unit.get(g))
    return out


def steps(project: Path, f: dict) -> list[dict]:
    """[{"name", "ids", "files", "size"}]: whole parts, small ones together, big ones divided."""
    items: dict[str, list[dict]] = {}
    for x in inventory(project, f):
        if x["code"]:
            items.setdefault(x["group"], []).append(x)
    out: list[dict] = []

    def add(name: str, xs: list[dict]) -> None:
        out.append({"name": name, "ids": [x["id"] for x in xs], "files": list(dict.fromkeys(x["file"] for x in xs)), "size": sum(x["size"] for x in xs)})
    small: list[dict] = []
    names: list[str] = []

    def flush() -> None:
        if small:
            add(", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else ""), list(small))
            small.clear()
            names.clear()
    for g in _order(sorted(items), f):
        xs, title = items[g], (g.rsplit("/", 1)[-1].removesuffix(".c") if g.endswith(".c") else g.partition("/")[2] or g)
        if sum(x["size"] for x in xs) <= STEP // 3:
            if sum(x["size"] for x in small) + sum(x["size"] for x in xs) > STEP:
                flush()
            small += xs
            names.append(title)
            continue
        flush()
        packs, cur = [], []
        for x in xs:
            if cur and sum(y["size"] for y in cur) + x["size"] > STEP:
                packs.append(cur)
                cur = []
            cur.append(x)
        packs.append(cur)
        for k, c in enumerate(packs):
            add(title + (f" ({k + 1} of {len(packs)})" if len(packs) > 1 else ""), c)
    flush()
    return out


# ---------------- can it be done ----------------
# what a program uses -> how it is done in each language, and how much harder it makes the work
KNOWN = {
    "Qt": ("Qt windows are drawn again", {"cpp": (6, "Win32 windows or Qt, when you install it"), "python": (8, "PySide6"), "rust": (18, "egui; Qt has no good Rust binding")}),
    "wxWidgets": ("wxWidgets windows are drawn again", {"cpp": (8, "Win32 windows"), "python": (8, "wxPython or PySide6"), "rust": (18, "egui")}),
    "SQLite": ("SQLite database", {"cpp": (3, "the SQLite source file is added"), "python": (0, "built in"), "rust": (2, "rusqlite")}),
    "OpenSSL": ("encryption", {"cpp": (6, "Windows CNG"), "python": (2, "cryptography"), "rust": (3, "rustls, RustCrypto")}),
    "libcurl": ("network", {"cpp": (3, "WinHTTP"), "python": (0, "urllib or requests"), "rust": (2, "ureq")}),
    "zlib": ("compression", {"cpp": (2, "a small library is added"), "python": (0, "built in"), "rust": (1, "flate2")}),
    "FFmpeg": ("sound and video by FFmpeg", {"cpp": (10, "the FFmpeg libraries stay"), "python": (8, "PyAV"), "rust": (14, "ffmpeg-next, hard to build")}),
    "OpenCV": ("computer vision", {"cpp": (10, "the OpenCV libraries stay"), "python": (0, "opencv-python"), "rust": (14, "opencv, hard to build")}),
    "PyTorch": ("machine learning", {"cpp": (15, "LibTorch"), "python": (0, "torch"), "rust": (14, "tch")}),
    "ONNX Runtime": ("machine learning", {"cpp": (6, "ONNX Runtime"), "python": (0, "onnxruntime"), "rust": (5, "ort")}),
    "SDL": ("windows and sound by SDL", {"cpp": (4, "SDL"), "python": (5, "pygame"), "rust": (5, "sdl2 or winit")}),
    "WebView2": ("pages inside the window", {"cpp": (8, "WebView2"), "python": (4, "pywebview"), "rust": (4, "wry")}),
    "Chromium (CEF)": ("pages inside the window", {"cpp": (10, "WebView2"), "python": (6, "pywebview"), "rust": (6, "wry")}),
}
VERDICT = {"good": "Possible", "partly": "Possible in part", "hard": "Very hard", "no": "Not possible"}
QUALITY = {  # what the restored code is worth: base points and words
    "source": (92, "The code comes back almost as it was written, with real names. This is the best case for a port."),
    "bytecode": (78, "The names come back exactly, the bodies as byte code: Claude writes them again from it."),
    "android": (66, "The code comes back as Java, but it is built around Android, which does not exist on a PC."),
    "pseudo": (62, "There is only pseudo-code made from machine code: no real names, no comments. The port does the same work, but it is a new program written after the old one, and mistakes are possible."),
}


def _quality(f: dict) -> str:
    how = {w["how"] for w in (f.get("where") or {}).values()}
    main = next((w["how"] for w in (f.get("where") or {}).values() if w["binary"] == f.get("main")), next(iter(how), "native"))
    return {"net": "source", "java": "source", "asar": "source", "loose": "source", "python": "bytecode", "android": "android"}.get(main, "pseudo")


def _gui(f: dict, project: Path) -> str:
    sysd, how = {x.lower() for x in f.get("system") or []}, _quality(f)
    if f["engine"] == "Electron":
        return "html"
    if how == "source":
        t = " ".join(u["name"] for p in f["parts"] for u in p["units"]) + " ".join(x["name"] for x in f["libs"])
        for w in list((f.get("where") or {}))[:3]:
            for c in list((project / B.OUT / w).rglob("*"))[:3000]:
                if c.suffix == ".xaml":
                    return "wpf"
                if c.suffix in (".cs", ".java"):
                    s = B.read(c, 3000)
                    for k, rx in (("winforms", "System.Windows.Forms"), ("wpf", "System.Windows.Controls|System.Windows.Media"), ("swing", r"javax\.swing|java\.awt"), ("javafx", "javafx")):
                        if re.search(rx, s):
                            return k
        return "other" if f["gui"] and "PresentationFramework" in t else "" if not f["gui"] else "other"
    if any(x["name"] in ("Qt", "wxWidgets") for x in f["libs"]):
        return ""  # counted as a library
    if any(re.match(r"mfc\d", x) for x in sysd):
        return "mfc"
    return "win32" if f["gui"] else ""


GUI = {
    "html": ("The window is a web page, and the page can stay as it is: only the code behind it is written anew.", {"cpp": (14, "WebView2"), "python": (5, "pywebview"), "rust": (5, "wry (as in Tauri)")}),
    "wpf": ("The WPF windows must be drawn again: this toolkit exists only for .NET.", {"cpp": (18, "Win32 windows"), "python": (10, "PySide6"), "rust": (18, "egui")}),
    "winforms": ("The WinForms windows must be drawn again: this toolkit exists only for .NET.", {"cpp": (10, "Win32 windows"), "python": (8, "tkinter or PySide6"), "rust": (15, "egui")}),
    "swing": ("The Java windows must be drawn again.", {"cpp": (14, "Win32 windows"), "python": (8, "tkinter or PySide6"), "rust": (15, "egui")}),
    "javafx": ("The JavaFX windows must be drawn again.", {"cpp": (16, "Win32 windows"), "python": (9, "PySide6"), "rust": (16, "egui")}),
    "mfc": ("The windows are made with MFC.", {"cpp": (6, "Win32 windows"), "python": (12, "tkinter or PySide6"), "rust": (14, "egui or Win32")}),
    "win32": ("The program draws its windows itself, through Windows. How they look can be seen only in the running program.", {"cpp": (4, "Win32 windows, as in the original"), "python": (12, "tkinter or PySide6"), "rust": (11, "Win32 or egui")}),
    "other": ("The windows must be drawn again.", {"cpp": (14, "Win32 windows"), "python": (10, "PySide6"), "rust": (16, "egui")}),
}


def analyze(project: Path, f: dict | None = None) -> dict:
    """What the user reads before he chooses. Everything comes from the facts of the program; nothing is started and no AI is asked."""
    f = f or facts(project)
    inv, st = inventory(project, f), steps(project, f)
    q = _quality(f)
    base, text = QUALITY[q]
    main = next((b for b in f["binaries"] if b["path"] == f["main"]), {})
    traces = [t for b in f["binaries"] if b.get("role") in ("main", "own") for t in b.get("traces") or []]
    why, lose, cut = [], {k: 0 for k in LANGS}, {k: [] for k in LANGS}
    how: dict[str, list[str]] = {k: [] for k in LANGS}
    no: dict[str, str] = {}
    against: dict[str, list] = {k: [] for k in LANGS}  # (points, what makes this language harder)

    def note(t: str, points: dict | int = 0) -> None:
        why.append(t)
        for k in LANGS:
            n = points if isinstance(points, int) else points.get(k, 0)
            lose[k] += n
            if n > 0:
                against[k].append((n, re.split(r"(?<=[.])\s|: ", t)[0].rstrip(".") + "."))
    inst = next((t for t in main.get("traces") or [] if t.startswith("installer")), "")
    shut = next((t for t in main.get("traces") or [] if t.startswith(("packed", "protected"))), "")
    stop = ("This file is an installer, not the program itself. Install the program and take the installed folder apart." if inst
            else f"The program is {shut}: its real code is hidden on purpose. Immersa does not remove such protection, so there is nothing to carry over." if shut
            else "No code of the program itself was found, so there is nothing to carry over." if not inv else "")
    if stop:
        no = {k: stop for k in LANGS}
    # the program as such
    if f["engine"] and f["engine"] not in ("Electron",) or any("Unreal" in t for t in traces):
        note(f"This is a game made with an engine ({f['engine'] or 'Unreal Engine'}). The engine, the scenes and the models cannot be carried over, only single rules of the game.", 45)
    if q == "android":
        note("Screens, notifications and permissions belong to Android. What can be carried over is the logic: network, data, calculations. The result is a program for the PC.", 14)
    if main.get("dll") or f["main"].lower().endswith((".dll", ".so")):
        note("This is a library that other programs load.", {"python": 0, "rust": 4})
        no.setdefault("python", "Other programs load this library, and Python cannot make such a file.")
    if f["main"].lower().endswith(".sys"):
        note("This is a driver: it runs inside Windows itself and must be signed by Microsoft.", 30)
        no.setdefault("python", "A driver cannot be written in Python.")
    drv = [b["path"] for b in f["binaries"] if b["path"].lower().endswith(".sys") and b["path"] != f["main"]]
    if drv or f["types"].get(".sys") or f["types"].get("sys"):
        note("The program comes with a driver (.sys). The driver stays the original file, only the program that talks to it is written anew.", 4)
    sysd = {x.lower() for x in f.get("system") or []}
    if sysd & {"hid.dll", "winusb.dll", "setupapi.dll"} or any("HidD_" in a for p in f["parts"] for u in p["units"] for a in u.get("api") or []):
        note("The program talks to a device (USB / HID). Its commands can be carried over from the code, but a wrong command can disturb the device: try the port only with a device you can do without. Firmware updates are left out on purpose.", {"cpp": 3, "python": 4, "rust": 4})
        for k, x in (("cpp", "Windows HID functions"), ("python", "hidapi"), ("rust", "hidapi or Windows HID functions")):
            how[k].append(f"device: {x}")
    # windows
    g = _gui(f, project)
    if g:
        t, per = GUI[g]
        note(t, {k: v[0] for k, v in per.items()})
        for k, v in per.items():
            how[k].append(f"windows: {v[1]}")
    # speed
    heavy = [x["name"] for x in f["libs"] if x["group"] in ("graphics", "audio and video", "physics", "game engine")] + [x for x in sysd if re.match(r"d3d|opengl|vulkan|dsound|xaudio|mfplat", x)]
    if heavy:
        note(f"Graphics, sound or video ({', '.join(dict.fromkeys(heavy))[:80]}) must be fast.", {"cpp": 2, "python": 16, "rust": 5})
    # libraries
    others = []
    for x in f["libs"]:
        if x["group"] in ("runtime", "store service") or x["name"] in ("Python", "language runtime", ".NET libraries"):
            continue
        if x["name"] in KNOWN:
            t, per = KNOWN[x["name"]]
            for k, (p, w) in per.items():
                lose[k] += p
                if p > 0:
                    against[k].append((p, f"{t}: {w}."))
                how[k].append(f"{t}: {w}")
        else:
            others.append(x["name"])
    if others:
        note(f"Uses {len(others)} other librar{'ies' if len(others) != 1 else 'y'} ({', '.join(others[:6])}{'…' if len(others) > 6 else ''}). {'In Python they stay the same; for C++ and Rust' if q == 'bytecode' else 'For each one'} a replacement must be found or its work written anew.", {"cpp": min(18, 2 * len(others)), "python": 0 if q == "bytecode" else min(10, len(others)), "rust": min(15, int(1.5 * len(others)))})
    # the code itself
    names = [t for p in f["parts"] for u in p["units"] for t in u.get("types") or []]
    if q == "source" and len(names) >= 8 and sum(len(n) <= 2 or not n.isascii() for n in names) > len(names) / 2:
        note("The names in the code were scrambled on purpose (obfuscation). The code can be read, but what it is for must be guessed.", 25)
    bare = [x for x in inv if not x["code"]]
    if q in ("pseudo", "bytecode"):
        for k, p in (({"cpp": -8, "python": 6, "rust": 2} if q == "pseudo" else {"cpp": 6, "python": -10, "rust": 6})).items():
            lose[k] += p
            if p > 0:
                against[k].append((p, "The restored code has another form than this language, so it is written anew."))
    n, chars, count = len(inv), sum(x["size"] for x in inv), len(st)
    sizes = [min(x["size"], 4 * STEP) for x in st]
    rough = not f.get("full") and (q in ("pseudo", "bytecode") or sum(b.get("role") in ("main", "own") for b in f["binaries"]) > 12)
    if rough and not stop:  # only a part is restored so far: the rest is estimated from the size of the machine code
        if q == "pseudo":
            units = [u for p in f["parts"] for u in p["units"]]
            n = max(n, sum(u["count"] for u in units))
            chars = max(chars, int(sum(u["size"] or 0 for u in units) * 4.5))
        elif q == "bytecode":
            chars *= 8
        count = max(count, -(-chars // STEP))
        sizes = [chars // count] * count if count else []
    if count > 12:
        note(f"The program is big: {n:,} {'functions' if q == 'pseudo' else 'files'}, {count} steps of work. Start with a few steps and look at the result.", 6 if count <= 40 else 16 if count <= 120 else 28)
    elif count <= 3 and inv and not stop:
        note("The program is small, so the whole port can be read and tried by hand.", -8)
    if any(x["size"] > 3 * STEP for x in inv):
        note("Some files are very long (code packed into one file), which is hard to carry over whole.", 8)
    good = {"cpp": "Closest to the original: the same speed, one .exe without anything to install.", "python": "Easiest to read and to change afterwards. Slower, and Python must be on the PC.", "rust": "As fast as C++ and safer with memory, one .exe. The strictest compiler, so the most work."}
    price = (MD.find(MD.pick(MD.CLAUDE_MODEL_FAST)) or MD.NEWEST["sonnet"])["price"]
    big = (MD.find(MD.pick(MD.CLAUDE_MODEL_SMART)) or MD.NEWEST["opus"])["price"]
    ins = [x / 3.2 for x in sizes]
    one = lambda p, t: ((2 * t + 25_000) * p[2] + (12 * t + 500_000) * p[1] + (1.3 * t + 8_000) * p[3]) / 1e6  # noqa: E731 - read twice, many turns from the cache, new code and tests
    cost = sum(one(price, t) for t in ins) + 2 * one(big, 15_000)
    langs = []
    for k, v in LANGS.items():
        score = max(5, min(97, base - lose[k]))
        verdict = "no" if k in no else "good" if score >= 62 else "partly" if score >= 38 else "hard"
        langs.append({"id": k, "title": v["title"], "verdict": verdict, "label": VERDICT[verdict], "score": 0 if k in no else score, "why": no.get(k) or good[k],
                      "against": [] if k in no or verdict == "good" else list(dict.fromkeys(t for _, t in sorted(against[k], key=lambda x: -x[0])))[:3] or [text], "how": list(dict.fromkeys(how[k]))[:7]})
    open_ = [x for x in langs if x["verdict"] != "no"]
    return {"name": f["name"], "main": f["main"], "quality": q, "about": text, "notes": why, "stop": stop, "langs": langs, "best": max(open_, key=lambda x: x["score"])["id"] if open_ else "",
            "size": {"sources": n, "unit": "functions" if q == "pseudo" else "files", "without_code": len(bare), "chars": chars}, "steps": count, "full": bool(f.get("full")), "needs_full": rough,
            "cost": [round(cost * 0.5, 2), round(cost * 2, 2)]}


# ---------------- the state of a port ----------------
def load(project: Path, lang: str) -> dict:
    try:
        return json.loads((folder(project, lang) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(project: Path, lang: str, st: dict) -> None:
    d = folder(project, lang)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (STATE + ".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, d / STATE)


def create(project: Path, lang: str, f: dict) -> dict:
    """The folder of the new program and the list of steps. A port that was begun goes on where it stopped."""
    st = load(project, lang)
    todo = steps(project, f)
    if not todo:
        raise PortError("There is no restored code to carry over.")
    if st.get("steps"):
        have = {i for s in st["steps"] for i in s["ids"]}
        fresh = [{**s, "ids": [i for i in s["ids"] if i not in have]} for s in todo]
        st["steps"] += [{**s, "status": "open"} for s in fresh if s["ids"]]
        save(project, lang, st)
        return st
    st = {"lang": lang, "program": f["name"], "created": int(time.time() * 1000), "planned": False, "finished": False, "steps": [{**s, "status": "open"} for s in todo]}
    d = folder(project, lang)
    d.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z0-9]+", "_", f["name"].lower()).strip("_") or "program"
    name = name if name[0].isalpha() else "p_" + name
    files = {".gitignore": "out/\ntarget/\n.venv/\n__pycache__/\n*.pyc\n", "skipped.txt": "# What was not carried over, one per line: name | reason\n"}
    if lang == "cpp":
        files |= {"src/main.cpp": "int main() {\n    return 0;\n}\n", "build.txt": f"# name of the program; “lib x” links a system library, “gui” makes a program without a console\nname {name}\n"}
    elif lang == "rust":
        files |= {"Cargo.toml": f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n', "src/main.rs": "fn main() {}\n", "src/lib.rs": ""}
        files["src/main.rs"] = f"#[allow(unused_imports)]\nuse {name}::*;\n\nfn main() {{}}\n"
    else:
        files |= {"main.py": "def main():\n    pass\n\n\nif __name__ == \"__main__\":\n    main()\n", "requirements.txt": "", "app/__init__.py": ""}
    for rel, t in files.items():
        x = d / rel
        x.parent.mkdir(parents=True, exist_ok=True)
        if not x.exists():
            x.write_text(t, encoding="utf-8")
    save(project, lang, st)
    return st


SKIP_DIRS = {"out", "target", ".venv", "__pycache__", "node_modules"}


def sources(d: Path, lang: str) -> list[Path]:
    return [x for x in sorted(d.rglob("*")) if x.is_file() and x.suffix in LANGS[lang]["ext"] and not SKIP_DIRS & set(x.relative_to(d).parts)]


STUB = re.compile(r"\b(todo!|unimplemented!)\s*\(|raise NotImplementedError|(?://|#)\s*(TODO|FIXME|stub|not implemented|placeholder)\b", re.I)


def coverage(project: Path, lang: str, st: dict | None = None) -> dict:
    """What of the original is in the new program. Marks that name nothing real are shown: they would make the count prettier than it is."""
    d, st = folder(project, lang), st or load(project, lang)
    want = {i: k for k, s in enumerate(st.get("steps") or []) for i in s["ids"]}
    got, stubs = set(), []
    for x in sources(d, lang):
        t = x.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"(?://+|#+|/?\*+)\s*from:\s*(.+)", t):
            got |= {i.strip().strip("`").removesuffix("*/").strip().removeprefix(B.OUT + "/") for i in re.split(r",\s*", m[1])}
        stubs += [f"{x.relative_to(d).as_posix()}:{t[:m.start()].count(chr(10)) + 1}" for m in STUB.finditer(t)]
    skip = {}
    try:
        for line in (d / "skipped.txt").read_text(encoding="utf-8").splitlines():
            i, _, r = line.partition("|")
            if i.strip() and not i.startswith("#"):
                skip[i.strip().strip("`").removeprefix(B.OUT + "/")] = r.strip()
    except OSError:
        pass
    done = {i for i in want if i in got}
    skipped = {i: r for i, r in skip.items() if i in want and i not in done}
    return {"total": len(want), "done": len(done), "skipped": skipped, "missing": [i for i in want if i not in done and i not in skipped], "unknown": sorted(i for i in got | set(skip) if i not in want)[:50], "stubs": stubs[:60], "step": want}


def thin(project: Path, lang: str, st: dict, c: dict) -> str:
    """The marks are Claude's own word. When the new code is far too short for what it claims to carry over, that is said."""
    size = sum(s.get("size") or 0 for s in st.get("steps") or [])
    old = size * c["done"] / c["total"] if c["total"] else 0
    if old < 3000:
        return ""
    d, new = folder(project, lang), 0
    for x in sources(d, lang):
        if "tests" not in x.relative_to(d).parts:
            new += sum(len(t.strip()) for t in x.read_text(encoding="utf-8", errors="replace").splitlines() if not t.strip().startswith(("//", "#", "*", "/*")))
    pct = 100 * new / old
    return f"The new code is very short for what is marked as carried over ({pct:.1f}% of the restored code). Compare it with the original: something may be missing." if pct < 5 else ""


def view(project: Path) -> dict:
    """For the page: every port that was begun."""
    out = {}
    for k in LANGS:
        st = load(project, k)
        if not st:
            continue
        c = coverage(project, k, st)
        steps_ = st["steps"]
        out[k] = {"title": LANGS[k]["title"], "planned": st["planned"], "finished": st["finished"], "steps": [{"name": s["name"], "status": s["status"], "count": len(s["ids"])} for s in steps_], "done": sum(s["status"] == "done" for s in steps_),
                  "coverage": {"total": c["total"], "done": c["done"], "skipped": len(c["skipped"]), "missing": len(c["missing"]), "reasons": [f"{i}: {r}" for i, r in list(c["skipped"].items())[:40]]},
                  "check": st.get("check"), "folder": str(folder(project, k)), "runs": bool((st.get("check") or {}).get("ok"))}
    return out


# ---------------- compiling and testing ----------------
def _print(d: Path, lang: str) -> str:
    h = hashlib.sha256()
    for x in [*sources(d, lang), d / "build.txt", d / "Cargo.toml", d / "requirements.txt"]:
        if x.is_file():
            h.update(x.relative_to(d).as_posix().encode() + b"\0" + x.read_bytes() + b"\0")
    return h.hexdigest()[:24]


def _settings(d: Path) -> dict:
    r = {"name": "program", "libs": [], "gui": False}
    try:
        lines = (d / "build.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return r
    for x in lines:
        a = x.split("#")[0].split()
        if len(a) == 2 and a[0] == "name" and re.fullmatch(r"[\w.-]{1,60}", a[1]):
            r["name"] = a[1]
        elif len(a) == 2 and a[0] == "lib" and re.fullmatch(r"[\w.+-]{1,60}", a[1]):
            r["libs"].append(a[1])
        elif a == ["gui"]:
            r["gui"] = True
    return r


class _Check:
    def __init__(self, d: Path, work: Path, stop, hold):
        self.d, self.work, self.stop, self.hold = d, work, stop, hold
        self.env = {**{k: v for k, v in os.environ.items() if not k.upper().startswith(("IMMERSA_", "ANTHROPIC", "CLAUDE", "GEMINI", "PYTHON", "VIRTUAL_ENV", "RUST", "CARGO"))},
                    "ZIG_GLOBAL_CACHE_DIR": str(DATA / "zig-cache"), "ZIG_LOCAL_CACHE_DIR": str(DATA / "zig-cache"), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
                    "CARGO_HOME": str(DATA / "cargo"), "CARGO_TERM_COLOR": "never", "CARGO_NET_GIT_FETCH_WITH_CLI": "false"}

    def run(self, cmd: list, timeout: int = 1200, cwd: Path | None = None, env: dict | None = None) -> tuple[int, str]:
        if self.stop():
            raise PortError("Stopped")
        try:
            p = subprocess.Popen([str(c) for c in cmd], cwd=cwd or self.d, env={**self.env, **(env or {})}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            return -2, str(e)
        if self.hold:
            self.hold(p)
        try:
            out = p.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            return -1, f"it did not end within {timeout} s"
        finally:
            if self.hold:
                self.hold(None)
        if self.stop():
            raise PortError("Stopped")
        return p.returncode, out.decode("utf-8", "replace").replace("\r\n", "\n")


def _lines(log: str, rx: str, root: Path, most: int = 40) -> list[str]:
    log = log.replace(str(root) + os.sep, "").replace(root.as_posix() + "/", "")
    hit = [x.strip()[:400] for x in log.splitlines() if re.search(rx, x)]
    return list(dict.fromkeys(hit))[:most] or [log.strip()[-1500:] or "no message"]


def _cpp(c: _Check, tests: bool, rep: dict) -> None:
    d, s, out = c.d, _settings(c.d), c.d / "out"
    out.mkdir(exist_ok=True)
    src = [x for x in sources(d, "cpp") if x.suffix not in (".h", ".hpp") and "tests" not in x.relative_to(d).parts]
    if not src:
        rep["errors"].append("there are no .cpp files in src/")
        return
    zig = [T.path("cpp"), "c++", "-target", "x86_64-windows-gnu" if T.WIN else "x86_64-linux-musl", "-std=c++20", "-O1", "-g0", "-fno-sanitize=all", "-Wall", "-Wno-unused", "-I", d / "include", "-I", d / "src"]
    libs = [f"-l{x}" for x in s["libs"]]
    exe = out / (s["name"] + T.EXE)
    new = c.work / exe.name
    code, log = c.run([*zig, *src, "-o", new, *libs, *(["-Wl,--subsystem,windows"] if s["gui"] and T.WIN else [])])
    if code:
        rep["errors"] += _lines(log, r"error:|undefined symbol|unable to find", d)
        return
    try:
        os.replace(new, exe)
    except OSError:
        try:
            exe.unlink(missing_ok=True)
            shutil.move(new, exe)
        except OSError as e:
            raise PortError("The ported program is running now. Close it and try again.") from e
    rep["exe"] = str(exe)
    if tests:
        plain = [x for x in src if x.name != "main.cpp"]
        for t in [x for x in sources(d, "cpp") if x.suffix not in (".h", ".hpp") and "tests" in x.relative_to(d).parts]:
            te = c.work / (t.stem + T.EXE)
            code, log = c.run([*zig, t, *plain, "-o", te, *libs])
            if code:
                rep["errors"] += _lines(log, r"error:|undefined symbol|unable to find", d)
                continue
            code, log = c.run([te], 120)
            _tested(rep, t.relative_to(d).as_posix(), code, log)


def _tested(rep: dict, name: str, code: int, log: str) -> None:
    rep["tests"]["run"] += 1
    if code:
        rep["tests"]["failed"] += 1
        rep["errors"].append(f"test {name} failed (code {code}): {S.hide(log.strip())[-1200:]}")


def _rust(c: _Check, tests: bool, rep: dict) -> None:
    d, bin_ = c.d, T.path("rust").parent
    env = {"PATH": str(bin_) + os.pathsep + os.environ.get("PATH", ""), "CARGO_TARGET_DIR": str(d / "target"), "RUSTC": str(T.path("rust"))}
    code, log = c.run([bin_ / ("cargo" + T.EXE), "build", "--message-format", "short"], 3000, env=env)
    if code:
        if "Access is denied" in log or "os error 5" in log:
            raise PortError("The ported program is running now. Close it and try again.")
        rep["errors"] += _lines(log, r"error(\[E\d+\])?:|error: ", d)
        return
    m = re.search(r'^name\s*=\s*"([^"]+)"', (d / "Cargo.toml").read_text(encoding="utf-8"), re.M)
    exe = d / "target" / "debug" / ((m[1] if m else "program") + T.EXE)
    rep["exe"] = str(exe) if exe.is_file() else ""
    if tests:
        code, log = c.run([bin_ / ("cargo" + T.EXE), "test", "--message-format", "short"], 3000, env=env)
        for a, b in re.findall(r"^test result: \w+\. (\d+) passed; (\d+) failed", log, re.M):
            rep["tests"]["run"] += int(a) + int(b)
            rep["tests"]["failed"] += int(b)
        if code:
            rep["errors"] += _lines(log, r"error(\[E\d+\])?:|error: |panicked|^\s+(left|right):|^test .* FAILED", d)


def _py(c: _Check, tests: bool, rep: dict) -> None:
    d = c.d
    bad = "import sys, ast\nfor f in sys.argv[1:]:\n    try:\n        ast.parse(open(f, encoding='utf-8-sig').read(), f)\n    except (SyntaxError, ValueError) as e:\n        print('%s(%s): error: %s' % (f, getattr(e, 'lineno', '?'), getattr(e, 'msg', e)))\n"
    files = sources(d, "python")
    for k in range(0, len(files), 200):
        _code, log = c.run([T.path("pyport"), "-I", "-c", bad, *files[k:k + 200]], 300)
        if log.strip():
            rep["errors"] += _lines(log, "error:", d)
    if rep["errors"]:
        return
    venv = d / ".venv"
    py = venv / ("Scripts/python.exe" if T.WIN else "bin/python3")
    req = (d / "requirements.txt").read_text(encoding="utf-8") if (d / "requirements.txt").is_file() else ""
    mark = venv / ".immersa"
    want = hashlib.sha256((req + T.TOOLS["pyport"]["version"]).encode()).hexdigest()
    if not py.is_file() or not mark.is_file() or mark.read_text() != want:
        shutil.rmtree(venv, ignore_errors=True)
        code, log = c.run([T.path("pyport"), "-m", "venv", venv], 300)
        if code:
            raise PortError("The Python environment was not made: " + log.strip()[-300:])
        if [x for x in req.splitlines() if x.strip() and not x.strip().startswith("#")]:
            code, log = c.run([py, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary", ":all:", "-r", d / "requirements.txt"], 1500)  # ready-made packages only: nothing of theirs runs while installing
            if code:
                rep["errors"] += ["requirements.txt: " + x for x in _lines(log, r"ERROR", d, 6)]
                shutil.rmtree(venv, ignore_errors=True)
                return
        mark.write_text(want)
    look = ("import sys, importlib, pkgutil, traceback\nsys.path.insert(0, '.')\nfor m in sys.argv[1:]:\n    try:\n        importlib.import_module(m)\n    except BaseException as e:\n"
            "        t = traceback.extract_tb(e.__traceback__)[-1]\n        print('%s(%s): error: %s: %s' % (t.filename, t.lineno, type(e).__name__, e))\n")
    mods = [".".join(x.relative_to(d).with_suffix("").parts).removesuffix(".__init__") for x in files if "tests" not in x.relative_to(d).parts]
    code, log = c.run([py, "-c", look, *mods], 300)
    if "error:" in log or code:
        rep["errors"] += _lines(log, "error:", d)
        return
    rep["exe"] = str(d / "main.py") if (d / "main.py").is_file() else ""
    if tests and (d / "tests").is_dir():
        code, log = c.run([py, "-m", "unittest", "discover", "-s", "tests", "-t", "."], 600)
        n = re.search(r"^Ran (\d+) test", log, re.M)
        rep["tests"]["run"] += int(n[1]) if n else 0
        f = re.search(r"FAILED \((.*?)\)", log)
        rep["tests"]["failed"] += sum(map(int, re.findall(r"(?:failures|errors)=(\d+)", f[1]))) if f else 0
        if code and code != 5:  # 5: there are no tests
            rep["errors"].append("tests failed: " + S.hide(log.strip())[-2500:])


def check(project: Path, lang: str, say=lambda t: None, stop=lambda: False, hold=None, tests: bool = True) -> dict:
    """-> {"ok", "errors", "warnings", "tests": {"run", "failed"}, "coverage", "exe", "seconds", "print"}"""
    d, t0 = folder(project, lang), time.time()
    if not load(project, lang):
        raise PortError(f"There is no port to {LANGS[lang]['title']} yet.")
    tool = LANGS[lang]["tool"]
    rep = {"ok": False, "errors": [], "warnings": [], "tests": {"run": 0, "failed": 0}, "exe": ""}
    work = Path(tempfile.mkdtemp(prefix="immersa-port-"))
    try:
        if T.missing([tool]):
            T.install([tool], say, stop)
        {"cpp": _cpp, "rust": _rust, "python": _py}[lang](_Check(d, work, stop, hold), tests, rep)
    except (T.ToolError, OSError) as e:
        raise PortError(str(e)) from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    c = coverage(project, lang)
    if c["stubs"]:
        rep["warnings"].append(f"{len(c['stubs'])} unfinished place(s): " + ", ".join(c["stubs"][:12]))
    short = thin(project, lang, load(project, lang), c)
    if short:
        rep["warnings"].append(short)
    if c["unknown"]:
        rep["warnings"].append("marks that name nothing in the original: " + ", ".join(c["unknown"][:12]))
    rep.update(ok=not rep["errors"], coverage={"total": c["total"], "done": c["done"], "skipped": len(c["skipped"]), "missing": len(c["missing"])}, seconds=round(time.time() - t0), print=_print(d, lang), at=int(time.time() * 1000))
    st = load(project, lang)
    st["check"] = rep
    save(project, lang, st)
    return rep


def report(r: dict, lang: str) -> str:
    c, t = r["coverage"], r["tests"]
    L = [f"The {LANGS[lang]['title']} program " + ("compiles." if r["ok"] and lang != "python" else "loads without errors." if r["ok"] else "HAS ERRORS:")]
    L += [f"  {x}" for x in r["errors"][:30]]
    if t["run"]:
        L.append(f"Tests: {t['run'] - t['failed']} of {t['run']} passed.")
    pct = round(100 * c["done"] / c["total"]) if c["total"] else 0
    L.append(f"Marked as carried over: {c['done']} of {c['total']} ({pct}%)" + (f", left out with a reason: {c['skipped']}" if c["skipped"] else "") + (f", still missing: {c['missing']}" if c["missing"] else "") + ".")
    L += [f"⚠ {x}" for x in r["warnings"]]
    return "\n".join(L)


def start(project: Path, lang: str, seconds: float = 6) -> dict:
    """Starts the new program: only when the user presses the button."""
    from . import change as CH
    st, d = load(project, lang), folder(project, lang)
    r = st.get("check") or {}
    if not r.get("ok") or not r.get("exe") or not Path(r["exe"]).is_file():
        raise PortError("The new program does not compile yet.")
    exe = Path(r["exe"])
    cmd = [str(d / ".venv" / ("Scripts/python.exe" if T.WIN else "bin/python3")), str(exe)] if lang == "python" else [str(exe)]
    gui = _settings(d)["gui"] if lang == "cpp" else False
    return CH.launch(cmd, d if lang == "python" else exe.parent, not gui, seconds, "The new program")


# ---------------- what Claude is told ----------------
GUIDE = {
    "cpp": """C++20, compiled by Zig (clang, libc++) for Windows x64 with the MinGW headers (windows.h, hidsdi.h, winhttp.h … are there). Layout: src/*.cpp, include/*.h, tests/*.cpp (each one a program of its own with main() that returns 0 when all is right; it is linked with everything from src/ but main.cpp).
build.txt: “name x”, one “lib x” per system library (user32, gdi32, hid, setupapi, winhttp …), “gui” for a program without a console. No package manager: other libraries only as source files you write or as system libraries. Use RAII, std::string, std::vector, std::span; no raw new/delete.""",
    "python": """Python 3.12. Layout: main.py (only starts the program), app/ (the code), tests/test_*.py (unittest), requirements.txt (exact versions; only well-known packages with ready wheels for Windows). Importing a module must not start anything. Type hints everywhere; bytes, struct and dataclasses for binary data; mind that integers do not overflow by themselves (use & 0xFFFFFFFF where the original relies on it).""",
    "rust": """Rust 2021, stable, target x86_64-pc-windows-gnu, no C compiler: only crates of pure Rust (for HID: hidapi with default-features = false and the feature windows-native; for Windows: windows-sys). Layout: src/lib.rs with the modules, src/main.rs only starts the program, tests/*.rs. Exact versions in Cargo.toml. Result and the ? operator instead of panics; wrapping_add and friends where the original relies on overflow; unsafe only at system calls, with a comment.""",
}


def tools(lang: str) -> list[str]:
    """Reading, the immersa-re command, and writing in the folder of this port only."""
    from . import claude as RC
    return [*RC.TOOLS, f"Edit(./{DIR}/{lang}/**)"]


def _common(lang: str, d: str) -> str:
    return f"""You carry a compiled program over to {LANGS[lang]['title']}. The new program lies in {d}/ and you can write ONLY there. The restored code of the original is in {B.OUT}/ (read-only); more of it: `immersa-re decompile|function|strings|code`.
{GUIDE[lang]}

RULES
- The new program must do what the original does: the same order, the same limits, the same formats, texts and numbers. Take constants, tables and protocol bytes exactly from the code, never from memory.
- Write good {LANGS[lang]['title']}, not a word-for-word copy: real names by meaning, clear types, small functions.
- Above everything that comes from the original stands a comment `from: <name>` with the exact name from the list (several: separated by commas). It is the proof of what was carried over: never set it over a stub or a thing you did not read.
- What cannot or should not be carried over goes to {d}/skipped.txt as `name | reason`: code of the compiler's own libraries, things the new language does itself, licence checks, activation and copy protection, updaters that load programs, firmware updates of devices.
- Where the restored code is not clear, look deeper. What stays a guess has a comment “GUESS: …” and is told to the user.
- No TODO, no empty functions, no invented results.
- Tests cover the logic that needs no device, network or window: parsers, protocols, calculations, formats. Expected values come from the original code, worked out by hand. Tests never touch a device, the network, the registry or files outside a temporary folder.
- `immersa-re port-check {lang}` compiles everything, runs the tests and says what is missing. Run it before you finish and repair what it names."""


def plan_prompt(p: dict, f: dict, st: dict, a: dict, head: str) -> str:
    lang = st["lang"]
    d = f"{DIR}/{lang}"
    todo = "\n".join(f"{k + 1}. {s['name']} — {len(s['ids'])} pieces, {s['size'] // 1000 + 1}k characters: {', '.join(s['files'][:4])}{' …' if len(s['files']) > 4 else ''}" for k, s in enumerate(st["steps"][:150]))
    lg = next(x for x in a["langs"] if x["id"] == lang)
    return f"""{head}

{_common(lang, d)}

NOW: THE GROUNDWORK. Do not carry the functions over yet; this happens afterwards, one step after another, by you in new conversations that know only the files. So everything they need must stand in the files.
1. Read enough of the restored code to know how the program works: its start, its main loop, the data it shares, how the parts talk to each other.
2. Write {d}/PORT.md (at most 200 lines): what the program does; the architecture of the new one; a table “part of the original → file of the new program”; the shared types and their fields; which library or system function replaces what; the conventions (names, errors, logging, threads); what will not be carried over and why.
3. Write the shared ground: the types, constants and interfaces several parts need, and the project files. Everything must compile.
4. Run `immersa-re port-check {lang}`.
Answer in at most 8 sentences for the user: how the new program is built, what will be different, what is risky.

WHAT A SCRIPT FOUND OUT ABOUT THE PORT: {a['about']} {' '.join(a['notes'])} Suggested: {'; '.join(lg['how']) or 'nothing special'}.

THE STEPS THAT FOLLOW
{todo}

FACTS
{B.brief(f, 18000)}"""


def step_prompt(st: dict, k: int, left: list[str] | None = None) -> str:
    lang, s = st["lang"], st["steps"][k]
    d = f"{DIR}/{lang}"
    ids = left or s["ids"]
    return f"""{_common(lang, d)}

NOW: STEP {k + 1} of {len(st['steps'])}: {s['name']}.
1. Read {d}/PORT.md and the files of the new program this step touches.
2. Read these restored files: {', '.join(s['files'][:60])}. For Python the real bodies are in the .bytecode.txt next to the outline.
3. Carry over {'what is still missing' if left else 'all of these'}: {', '.join(ids[:400])}
   Put the code into the files PORT.md names. When PORT.md turns out to be wrong, correct it.
4. Write tests for the logic of this step.
5. Run `immersa-re port-check {lang}` until it names no errors and none of the names above is missing.
Answer in at most 5 sentences: what is carried over, what is a guess, what was left out and why."""


def fix_prompt(st: dict, rep: dict) -> str:
    lang = st["lang"]
    return f"""{_common(lang, f"{DIR}/{lang}")}

NOW: the new program has errors. Repair their cause; do not delete a test or a function to make an error go away.
{chr(10).join(rep['errors'][:30])}

Run `immersa-re port-check {lang}` until it names no errors. Answer in one or two sentences what was wrong."""


def finish_prompt(st: dict, c: dict) -> str:
    lang = st["lang"]
    d = f"{DIR}/{lang}"
    return f"""{_common(lang, d)}

NOW: THE END. All steps are done; make one working program of them.
1. Read PORT.md and the whole new program. Follow the way of the original from its start: does the new main() do the same, in the same order? Connect what is not connected yet.
2. Compare the most important behaviour with the restored code once more, function by function: limits, error cases, order of the bytes, signs of the numbers.
3. Still missing: {', '.join(c['missing'][:200]) or 'nothing'}. Unfinished places: {', '.join(c['stubs'][:40]) or 'none'}. Carry them over or give the reason in skipped.txt.
4. Write {d}/README.md: what it is, how to build and start it, what is different from the original, what was not carried over.
5. Run `immersa-re port-check {lang}` until all is right.
Answer in at most 10 sentences, in plain words: what the new program can do, what it cannot, what is a guess, and what the user must try himself, because you could not start it."""
