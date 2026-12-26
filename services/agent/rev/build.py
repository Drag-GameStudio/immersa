"""From a folder with a program to its architecture: recovered source, parts and their links, the board, the logic, a report.

Everything here is found by code, without the AI. Claude then reads the result (with the immersa-re command at hand) and gives the parts their real names and meaning."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import native as N
from . import scan as S
from . import tools as T
from . import unpack as U

OUT = "recovered"           # restored code, in the project folder; not in Git
FACTS = "recovered/facts.json"
JAVA_LIB = re.compile(r"^(android|androidx|kotlin|kotlinx|java|javax|jakarta|sun|org\.(apache|json|slf4j|w3c|xml|intellij|jetbrains|bouncycastle|springframework|hibernate|junit|objectweb|eclipse|lwjgl|ow2|checkerframework)|"
                      r"com\.(google|android|squareup|fasterxml|sun|oracle|facebook|bumptech|airbnb|mysql|zaxxer)|ch\.qos|io\.(netty|reactivex|grpc)|okhttp3|okio|retrofit2|dagger|scala|groovy|lombok|net\.(java|sf|bytebuddy))(\.|$)")
NET_LIB = re.compile(r"^(System|Microsoft|Windows|Newtonsoft|MS|FxResources|Internal|Mono|Unity(Engine|Editor)?|TMPro|Serilog|NLog|log4net|Dapper|AutoMapper|Costura|JetBrains|Interop|Properties|ControlzEx|MahApps|MaterialDesign\w*)(\.|$)")


class BuildError(RuntimeError):
    pass


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:36].strip("-") or "part"


# ---------------- source code that came back (C#, Java, Python, JavaScript) ----------------
NS = re.compile(r"^\s*namespace\s+([\w.]+)", re.M)
USING = re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?([\w.]+)\s*;", re.M)
PKG = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
JIMP = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+?)(?:\.\*)?\s*;", re.M)
TYPE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|internal|private|protected|static|sealed|abstract|partial|final|readonly|unsafe|open|data|ref)\s+)*(?:class|struct|interface|enum|record|object)\s+([A-Za-z_]\w*)", re.M)
METHOD = re.compile(r"^[ \t]+(?:(?:public|internal|protected|private|static|virtual|override|async|final|synchronized|abstract|sealed|extern|unsafe|native|new)\s+)+(?!class|struct|interface|enum|record|delegate|event|const|readonly)([\w.<>\[\],? ]+?)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)", re.M)


def group_names(names: Counter, low: int = 4, high: int = 16) -> dict[str, str]:
    """Dotted names -> groups. The depth is chosen so that there are neither two giant parts nor a hundred tiny ones."""
    if not names:
        return {}
    split = {n: n.split(".") for n in names}
    lists = [p for n, p in split.items() if not n.startswith("(")] or list(split.values())
    common = 0
    while all(len(x) > common + 1 for x in lists) and len({x[common] for x in lists}) == 1:
        common += 1
    best = None
    for d in range(1, 6):
        g = {n: ".".join(p[:common + d]) for n, p in split.items()}
        k = len(set(g.values()))
        best = g
        if k >= low + any(n.startswith("(") for n in names) or k == len(names):  # deep enough; the biggest groups stay, the small ones become “Other”
            break
    sizes: Counter = Counter()
    for n, c in names.items():
        sizes[best[n]] += c
    for _ in range(3):  # one part that holds more than half of everything is split once more
        big, c = sizes.most_common(1)[0]
        if c * 2 <= sum(sizes.values()) or big.startswith("("):
            break
        for more in range(2, 6):
            deep = {n: ".".join(split[n][:big.count(".") + more]) for n, g in best.items() if g == big}
            if len(set(deep.values())) >= 3:
                break
        else:
            break
        best.update(deep)
        sizes = Counter()
        for n, x in names.items():
            sizes[best[n]] += x
    keep = {g for g, _ in sizes.most_common(high)}
    return {n: g if g in keep else "Other" for n, g in best.items()}


def read(f: Path, limit: int = 400_000) -> str:
    try:
        return f.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def typed_units(root: Path, sub: Path, lang: str, lib: re.Pattern, only: tuple = ()) -> dict:
    """Parts of decompiled C# or Java by namespace. `only`: the first words of the program's own packages, when its manifest names them; everything else is then a library. Files outside the program's own namespaces are counted as libraries and deleted, so the Code tab shows the program itself."""
    ext = ".cs" if lang == "cs" else ".java"
    rx_ns, rx_use = (NS, USING) if lang == "cs" else (PKG, JIMP)
    files, spaces, libs = [], Counter(), Counter()
    found = sorted(sub.rglob("*" + ext))
    mine = re.compile("^(" + "|".join(map(re.escape, only)) + r")(\.|$)") if only else None
    # the manifest may name another package than the code (a renamed or shrunk app): then it cannot be the measure
    strict = bool(mine) and sum(bool(mine.match(f.relative_to(sub).as_posix().replace("/", "."))) for f in found) >= 5
    for f in found:
        t = read(f)
        m = rx_ns.search(t)
        ns = m.group(1) if m else ""
        types = [x for x in TYPE.findall(t)]
        if not mine.match(ns) if strict else lib.match(ns) and not (mine and mine.match(ns)):
            libs[_java_lib(ns) if lang == "java" else ".".join(ns.split(".")[:2])] += 1
            f.unlink(missing_ok=True)
            continue
        if not types or re.search(r"AssemblyInfo|GlobalUsings|PrivateImplementationDetails", f.name):
            continue
        ns = ns or "(no namespace)"
        spaces[ns] += 1
        files.append((f, ns, types, set(rx_use.findall(t)), t))
    groups = group_names(spaces)
    owner = {}  # full type name -> group (Java imports name the class)
    for f, ns, types, _, _ in files:
        for x in types:
            owner[f"{ns}.{x}"] = groups[ns]
    units: dict[str, dict] = {}
    edges: Counter = Counter()
    for f, ns, types, uses, t in files:
        g = groups[ns]
        u = units.setdefault(g, {"name": g, "lib": False, "count": 0, "size": 0, "files": [], "types": [], "functions": [], "api": [], "strings": [], "about": ""})
        u["count"] += len(types)
        u["size"] += len(t)
        u["files"].append(f.relative_to(root).as_posix())
        u["types"] += types[:3]
        if len(u["functions"]) < 400:
            for m in list(METHOD.finditer(t))[:12]:
                args = " ".join(m.group(3).split())[:80]
                u["functions"].append({"name": f"{types[0]}.{m.group(2)}", "signature": f"{m.group(1).strip()} {m.group(2)}({args})"})
        if len(u["strings"]) < 25:
            u["strings"] += [S.hide(s)[:100] for s in re.findall(r'"([^"\n\\]{12,120})"', t) if " " in s or "/" in s][:2]
        for x in uses:
            to = groups.get(x) or owner.get(x)
            if to and to != g:
                edges[(g, to)] += 1
    for u in units.values():
        u["files"].sort(key=lambda x: -(root / x).stat().st_size)
        u["functions"] = u["functions"][:60]
        u["types"] = u["types"][:40]
    for d in sorted((x for x in sub.rglob("*") if x.is_dir()), key=lambda x: -len(x.parts)):
        try:
            d.rmdir()  # only empty folders go
        except OSError:
            continue
    return {"units": sorted(units.values(), key=lambda u: -u["size"]), "edges": dict(edges), "libs": dict(libs)}


def _py_functions(t: str, limit: int = 8) -> list[dict]:
    """Functions and methods of an outline, with the first line of their docstrings."""
    out, cls = [], ""
    for m in re.finditer(r'^(?:class\s+(\w+)|(    )?(?:async )?def\s+(\w+)\((.*)\):(?:\n\s+"""(.+?)(?:"""|\n))?)', t, re.M):
        if m.group(1):
            cls = m.group(1)
            continue
        name = m.group(3)
        if name.startswith("_") and name != "__init__":
            continue
        full = f"{cls}.{name}" if m.group(2) and cls else name
        out.append({"name": full, "signature": f"{full}({m.group(4)[:80]})", "purpose": (m.group(5) or "").strip()[:140]})
    return out[:limit]


IMPORTS = re.compile(r"^(?:from\s+(\w[\w.]*)\s+import|import\s+(\w[\w., ]*))|(?:require\(|\bfrom\s+|\bimport\s+)['\"]((?:@[\w.-]+/)?[\w][\w.-]*)", re.M)


def file_units(root: Path, sub: Path, libs: dict | None = None) -> dict:
    """Parts of Python outlines and JavaScript by folder (a small program: by file); links are the imports, also those of `libs`."""
    from services.projects.codemap import scan as cm_scan
    cm = cm_scan(str(sub))
    files = [f for f in cm["files"] if f["l"] in ("py", "js", "ts", "vue", "html")]
    dotted = {f["p"]: re.sub(r"\.(py|m?js|cjs|jsx?|tsx?|vue|html)$", "", f["p"]).replace("/", ".") for f in files}
    small = len(files) <= 40 and len({d.rpartition(".")[0] for d in dotted.values()}) < 4
    if small:  # an empty __init__ is not a part
        files = [f for f in files if not (f["p"].endswith("__init__.py") and not re.search(r"^(def|class|from|import)\s", read(sub / f["p"]), re.M))] or files
    where = {f["p"]: dotted[f["p"]].removesuffix(".__init__") if small else dotted[f["p"]].rpartition(".")[0] or dotted[f["p"]] for f in files}
    names = Counter(where.values())
    groups = {n: n for n in names} if small and len(names) <= 16 else group_names(names)
    of = {p: groups[w] for p, w in where.items()}
    pre = sub.relative_to(root).as_posix() + "/"
    units: dict[str, dict] = {}
    edges: Counter = Counter()
    seen = {n: "" for n in libs or {}}
    from services.agent.scripted import _functions
    for f in files:
        g = of[f["p"]]
        u = units.setdefault(g, {"name": g, "lib": False, "count": 0, "size": 0, "files": [], "types": [], "functions": [], "api": [], "strings": [], "about": ""})
        t = read(sub / f["p"])
        u["count"] += 1
        u["size"] += f["s"]
        u["files"].append(pre + f["p"])
        u["types"] += re.findall(r"^class\s+(\w+)", t, re.M)[:4]
        if len(u["functions"]) < 60:
            u["functions"] += _py_functions(t) if f["l"] == "py" else [{"name": x["name"], "signature": x["signature"], "purpose": x["purpose"]} for x in _functions(t, f["l"], 6)]
        for name in {x for m in IMPORTS.findall(t) for x in ([m[2]] if m[2] else [y.strip().split(".")[0].split(" ")[0] for y in (m[0] or m[1]).split(",")])}:
            name = "SQLite" if name in ("sqlite3", "better-sqlite3") else name
            if name in seen or name == "SQLite":
                seen.setdefault(name, "")
                edges[(g, name)] += 1
    for a, b in cm["edges"]:
        x, y = of.get(cm["files"][a]["p"]), of.get(cm["files"][b]["p"])
        if x and y and x != y:
            edges[(x, y)] += 1
    for u in units.values():
        u["files"].sort(key=lambda x: -(root / x).stat().st_size)
        u["types"] = u["types"][:40]
    return {"units": sorted(units.values(), key=lambda u: -u["size"]), "edges": dict(edges), "libs": {**seen, **(libs or {})}}


# ---------------- one binary ----------------
def dotnet(binary: Path, out: Path, work: Path, hold=None, timeout: int = 900) -> None:
    from .change import net_refs
    out.mkdir(parents=True, exist_ok=True)
    try:
        refs = [r for r in net_refs(binary) if T.ready(r) or T.install([r])]  # without them the C# comes out much worse: no async, no LINQ, no foreach
    except T.ToolError:
        refs = []
    code, log = N._run([str(T.path("dotnet")), str(T.path("ilspy")), "--disable-updatecheck", "-p", "-lv", "CSharp11_0", *(x for r in refs for x in ("-r", str(T.folder(r)))), "-r", str(binary.parent), "-o", str(out), str(binary)], work, timeout, hold)
    if not any(out.rglob("*.cs")):
        raise BuildError(f"ILSpy could not read {binary.name}: " + ("it took too long" if code == -1 else S.hide(log.strip()[-250:])))


def bundle(binary: Path, out: Path, work: Path, hold=None) -> list[Path]:
    """A .NET program packed into one file: its .dll files."""
    out.mkdir(parents=True, exist_ok=True)
    N._run([str(T.path("dotnet")), str(T.path("ilspy")), "-d", "-o", str(out), str(binary)], work, 600, hold)
    return sorted(out.rglob("*.dll"))


def java(binary: Path, out: Path, work: Path, hold=None, timeout: int = 1200) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cp = str(T.path("jadx") / "*")
    code, log = N._run([str(T.path("jdk")), "-Xmx2g", f"-Djava.io.tmpdir={work}", "-cp", cp, "jadx.cli.JadxCLI", "-ds", str(out), "--no-res", "--show-bad-code", "-j", str(max(1, min(4, os.cpu_count() or 1))), str(binary)], work, timeout, hold)
    if not any(out.rglob("*.java")):
        raise BuildError(f"jadx could not read {binary.name}: " + ("it took too long" if code == -1 else S.hide(log.strip()[-250:])))


def need_tools(inv: dict) -> list[str]:
    """Which tools this program needs."""
    want: list[str] = []
    for b in inv["binaries"]:
        if b["role"] not in ("main", "own"):
            continue
        t = b.get("tech")
        want += {".NET": ["ilspy"], "Java": ["jadx"], "Android": ["jadx"], "C / C++": ["rizin", "ghidra"], "Rust": ["rizin", "ghidra"], "Go": ["rizin", "ghidra"], "Delphi": ["rizin", "ghidra"]}.get(t, [])
    if inv["engine"] == "Electron":
        want = [x for x in want if x != "rizin" and x != "ghidra"]
    return list(dict.fromkeys(want))


def analyze(program: Path, project: Path, *, say=None, stop=None, hold=None, deep: bool = True, max_own: int = 12, full: bool = False) -> dict:
    """Reads the program, writes the recovered code into <project>/recovered and returns the facts. Problems with one file never stop the rest: they are listed in facts["notes"]."""
    say = say or (lambda s: None)
    stop = stop or (lambda: False)
    t0 = time.time()
    say("Looking at the files of the program…")
    inv = S.inventory(program)
    if not inv["main"]:
        raise BuildError("There is no program in this folder: no .exe, .dll, .jar, .apk or Linux program was found.")
    base = Path(inv["root"])
    root = project
    shutil.rmtree(root / OUT, ignore_errors=True)
    (root / OUT).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="immersa-re-"))  # not inside the project: Ghidra refuses folders whose name starts with a dot
    try:
        return _analyze(inv, base, root, work, say, stop, hold, deep, max_own, t0, full)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _analyze(inv: dict, base: Path, root: Path, work: Path, say, stop, hold, deep: bool, max_own: int, t0: float, full: bool = False) -> dict:
    """full: everything that can be restored, for a port to another language: all functions of machine code, the byte code of Python."""
    max_own = 200 if full else max_own
    main = next(b for b in inv["binaries"] if b["role"] == "main")
    notes: list[str] = []
    inst = next((t for t in main.get("traces", []) if t.startswith("installer")), "")
    if inst:
        notes.append(f"{main['path']} is an {inst}: what is described here is the installer. Install the program and choose the folder it was installed to.")
    for t in main.get("traces", []):
        if t.startswith(("packed", "protected")):
            notes.append(f"{main['path']} is {t}: its real code is hidden, so the parts below are incomplete.")
    bad = T.missing(need_tools(inv))
    if bad and not T.supported():
        try:
            T.install([x for x in bad if deep or x not in ("ghidra",)], say, stop)
        except T.ToolError as e:
            if stop():
                raise BuildError("Stopped") from e
            notes.append(f"Some tools could not be installed, so a part of the analysis is missing. {e}")
    elif bad:
        notes.append(T.supported())
    parts: list[dict] = []
    hosts: dict[str, str] = {}
    dirs: dict[str, str] = {}

    where: dict[str, dict] = {}  # folder in recovered/ -> the file of the program it came from: changes go back there

    def folder(name: str, how: str, binary: str = "") -> Path:
        n = base_n = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(name))[0]) or "program"
        k = 2
        while n.lower() in dirs:
            n, k = f"{base_n}_{k}", k + 1
        dirs[n.lower()] = name
        where[n] = {"binary": binary or name, "how": how, **({"inside": name} if binary else {})}
        return root / OUT / n

    def step(b: dict, what, *a) -> bool:
        if stop():
            raise BuildError("Stopped")
        try:
            what(*a)
            return True
        except (BuildError, N.NativeError, T.ToolError, OSError, ValueError, KeyError, subprocess.SubprocessError, MemoryError) as e:
            if stop():
                raise BuildError("Stopped") from e
            notes.append(f"{b['path']}: " + (str(e)[:300] if isinstance(e, (BuildError, N.NativeError, T.ToolError, OSError)) else f"could not be read ({e.__class__.__name__}: {str(e)[:120]})"))
            return False

    def add(b: dict, res: dict, how: str) -> None:
        parts.append({"binary": b["path"], "how": how, **res})
    own = [b for b in inv["binaries"] if b["role"] in ("main", "own")]
    if len(own) > max_own:
        notes.append(f"The program has {len(own)} files of its own; the {max_own} most important ones were taken apart.")
    if inv["engine"] == "Electron":
        for a in inv["asar"][:3] or [inv["loose"]]:
            out = folder("app" if a.endswith("app.asar") or a.endswith("app") else a, "asar" if a.endswith(".asar") else "loose")
            where[out.name]["binary"] = a

            def electron(a=a, out=out):
                r = U.write_asar(base / a, out) if a.endswith(".asar") else U.copy_code(base / a, out)
                res = file_units(root, out, r["libs"])
                add({"path": a}, {**res, "package": {k: r["package"].get(k) for k in ("name", "productName", "version", "description", "main") if r["package"].get(k)}}, "JavaScript from the app archive")
            say(f"{a}: taking the app out of its archive…")
            step({"path": a}, electron)
    else:
        natives = 0
        for b in own[:max_own]:
            f, tech = base / b["path"], b.get("tech")
            if b.get("starts"):
                continue  # a small starter: the program is in the .dll next to it
            traces = b.get("traces") or S.marks(f)
            b["traces"] = traces
            if ".NET (one file)" in traces and not b.get("dotnet"):
                say(f"{b['path']}: unpacking the .NET files inside…")

                def one(b=b, f=f):
                    got = bundle(f, work / "bundle", work, hold)
                    mine = [x for x in got if not S.library(x.name)][:6]
                    if not mine:
                        raise BuildError("no .NET code of its own was found inside")
                    for x in mine:
                        o = folder(x.name, "net", b["path"])
                        dotnet(x, o, work, hold)
                        add({"path": f"{b['path']} → {x.name}"}, typed_units(root, o, "cs", NET_LIB), "C# restored by ILSpy")
                step(b, one)
            elif tech == ".NET":
                say(f"{b['path']}: restoring the C# code…")
                o = folder(b["path"], "net")

                def net(b=b, f=f, o=o):
                    dotnet(f, o, work, hold)
                    add(b, typed_units(root, o, "cs", NET_LIB), "C# restored by ILSpy")
                step(b, net)
            elif tech in ("Java", "Android"):
                say(f"{b['path']}: restoring the Java code…")
                o = folder(b["path"], "android" if tech == "Android" else "java")

                def jar(b=b, f=f, o=o):
                    java(f, o, work, hold)
                    add(b, typed_units(root, o, "java", JAVA_LIB, _java_app(f)), "Java restored by jadx")
                step(b, jar)
            elif U.MEI and "Python (PyInstaller)" in traces:
                b["tech"] = "Python (PyInstaller)"
                say(f"{b['path']}: reading the Python modules inside…")
                o = folder(b["path"], "python")

                def py(b=b, f=f, o=o):
                    arc = U.pyinstaller(f.read_bytes())
                    if arc["encrypted"]:
                        raise BuildError("the Python code inside is encrypted")
                    r = U.write_python(arc, o)
                    if full:
                        listing(f, o, work, hold)
                    hosts.update(r["hosts"])
                    add(b, {**file_units(root, o, r["libs"]), "python": ".".join(map(str, arc["python"]))}, "outline of the Python code (names and arguments, without the bodies)")
                step(b, py)
            elif b.get("format") in ("pe", "elf", "macho") and not b.get("error"):
                if natives >= 4 or not T.ready("rizin"):
                    continue
                natives += 1
                say(f"{b['path']}: finding the functions and who calls whom…")
                o = folder(b["path"], "native")

                def nat(b=b, f=f, o=o, first=natives == 1):
                    res = N.analyze(f, b, work / "rz", hold, top=20000 if full else 60)
                    say(f"{b['path']}: {res['stats']['functions']} functions in {sum(not u['lib'] for u in res['units'])} parts")
                    code = {}
                    if deep and T.ready("ghidra") and T.ready("jdk") and not stop():
                        say(f"{b['path']}: turning {'all' if full else 'the most important'} functions into pseudo-code…" + (" A big program takes a while." if full else ""))
                        try:
                            code = N.ghidra(f, [x["addr"] for u in res["units"] if not u["lib"] for x in u["functions"]] if full else N.worth(res, most=140 if first else 40), work / "gh", 7200 if full else 900 if first else 400, hold)
                        except (N.NativeError, OSError) as e:
                            notes.append(f"{b['path']}: no pseudo-code. {str(e)[:250]}")
                    names = N.write(res, b["path"], o, code)
                    for u in res["units"]:
                        u["functions"] = u["functions"][:60]
                        if u["name"] in names:
                            u["files"] = [(o / names[u["name"]]).relative_to(root).as_posix()]
                    add(b, {**res, "decompiled": len(code)}, "machine code" + (f", {len(code)} functions as pseudo-code by Ghidra" if code else ""))
                step(b, nat)
    if stop():
        raise BuildError("Stopped")
    say("Reading the texts inside the program…")
    hints = S.hints(base / main["path"])
    if main.get("starts"):
        extra = S.hints(base / main["starts"])
        hints = {k: {**v, **extra[k]} if isinstance(v, dict) else sorted(set(v) | set(extra[k])) for k, v in hints.items()}
    hints["hosts"].update({h: s for h, s in hosts.items() if not S.NOISE_HOST.search(h)})
    if inv["engine"] == "Electron" or any(p["how"].startswith("C#") for p in parts):
        _source_hints(root / OUT, hints)
    facts = _facts(inv, main, parts, hints, notes)
    facts["where"] = {k: v for k, v in where.items() if (root / OUT / k).is_dir()}
    facts["full"] = full
    facts["seconds"] = round(time.time() - t0)
    (root / FACTS).write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    return facts


def listing(exe: Path, out: Path, work: Path, hold=None) -> None:
    """The byte code of the program's own Python modules, next to their outlines: from it the bodies can be written again."""
    from . import pack as P
    from .change import HELPERS
    ver, scripts, mods = P.pyinstaller_code(exe.read_bytes())
    tool = f"python3{ver[1]}"
    if ver[0] != 3 or tool not in T.TOOLS:
        raise BuildError(f"the byte code of Python {ver[0]}.{ver[1]} cannot be listed")
    if T.missing([tool]):
        T.install([tool])
    work.mkdir(parents=True, exist_ok=True)
    for name, blob in [*scripts.items(), *mods.items()]:
        base = out.joinpath(*[re.sub(r"[^\w-]", "_", x) for x in name.split(".")]) if name in mods else out / re.sub(r"[^\w.-]", "_", name)
        pack = (base / "__init__.py").is_file()
        if not pack and not base.with_name(base.name + ".py").is_file():
            continue  # a library
        m = work / "m.bin"
        m.write_bytes(blob)
        rc, text = N._run([str(T.path(tool)), "-I", str(HELPERS / "py_patch.py"), "show", str(m), "*"], work, 300, hold)
        if not rc:
            (base / "__init__.bytecode.txt" if pack else base.with_name(base.name + ".bytecode.txt")).write_text(S.hide(text), encoding="utf-8")


def _java_lib(ns: str) -> str:
    for start, name in (("androidx", "AndroidX"), ("android", "Android support"), ("kotlin", "Kotlin"), ("com.google.android", "Google Android libraries"), ("java", "Java extensions")):
        if ns.split(".")[0].startswith(start) or ns.startswith(start + "."):
            return name
    return ".".join(ns.split(".")[:2]) or "(no package)"


def _java_app(jar: Path) -> tuple:
    """The first two words of the program's own packages, from its manifest."""
    import zipfile
    try:
        with zipfile.ZipFile(jar) as z:
            if "AndroidManifest.xml" in z.namelist():
                return tuple(sorted({".".join(n.split(".")[:2]) for n in U.apk_names(z.read("AndroidManifest.xml")) if n.count(".") >= 1 and not JAVA_LIB.match(n)}))
            m = re.search(r"(?:Start|Main)-Class:\s*([\w.$]+)", z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace"))
            return (".".join(m.group(1).split(".")[:2]),) if m and m.group(1).count(".") >= 2 else ()
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return ()


def _source_hints(root: Path, h: dict) -> None:
    for f in [*root.rglob("*.cs"), *root.rglob("*.js"), *root.rglob("*.java")][:3000]:
        for m in re.finditer(r"\b(https?|wss?)://([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,})", read(f)):
            if not S.NOISE_HOST.search(m.group(2)):
                h["hosts"].setdefault(m.group(2).lower(), m.group(1))


# ---------------- facts → board, logic, report ----------------
def _facts(inv: dict, main: dict, parts: list[dict], hints: dict, notes: list[str]) -> dict:
    libs: dict[str, dict] = {}

    def lib(name: str, group: str, note: str = "", files: int = 1) -> None:
        x = libs.setdefault(name, {"name": name, "group": group, "note": note, "files": 0})
        x["files"] += files
    for b in inv["binaries"]:
        if b["role"] == "lib":
            lib(b["lib"], b.get("group") or "library", b.get("version", ""))
    for p in parts:
        for n, v in (p.get("libs") or {}).items():
            known = S.library(n) or S.library(n + ".dll")
            lib(known[0] if known and known[1] != "runtime" else n, "runtime" if n.startswith("FxResources") else known[1] if known else "library", v if isinstance(v, str) else "")
    clean = []
    ids: set[str] = set()
    for p in parts:
        idmap = {}
        for u in p["units"]:
            if u["lib"]:
                continue
            i = base = slug(u["name"] if len(parts) == 1 else f"{os.path.splitext(os.path.basename(p['binary']))[0]}-{u['name']}")
            k = 2
            while i in ids:
                i, k = f"{base[:32]}-{k}", k + 1
            ids.add(i)
            idmap[u["name"]] = i
        clean.append({"binary": p["binary"], "how": p["how"], "units": [{**{k: u.get(k) for k in ("name", "count", "size", "about", "api", "strings", "files", "types", "functions")}, "id": idmap[u["name"]]} for u in p["units"] if not u["lib"]],
                      "links": sorted(([idmap[a], idmap[b], n] for (a, b), n in p["edges"].items() if a in idmap and b in idmap), key=lambda x: -x[2]),
                      "uses": sorted(([idmap[a], b, n] for (a, b), n in p["edges"].items() if a in idmap and b not in idmap), key=lambda x: -x[2])[:60],
                      **{k: p[k] for k in ("stats", "go", "python", "package", "decompiled") if p.get(k)}})
    sysd = sorted({d for b in inv["binaries"] if b["role"] == "main" for d in b.get("imports") or {} if d})
    keep = ("path", "size", "role", "format", "arch", "tech", "gui", "dll", "company", "product", "version", "about", "lib", "group", "pdb", "protect", "error", "starts", "traces")
    pkg = next((p["package"] for p in clean if p.get("package")), {})
    name = pkg.get("productName") or main.get("product") or inv["name"]
    return {"name": name[:60], "program": inv["root"], "main": inv["main"], "engine": inv["engine"], "tech": main.get("tech", ""), "files": inv["files"], "size": inv["size"], "types": inv["types"], "gui": bool(main.get("gui")),
            "about": pkg.get("description") or main.get("about", ""), "company": main.get("company", ""), "version": pkg.get("version") or main.get("version", ""), "binaries": [{k: b[k] for k in keep if b.get(k)} for b in inv["binaries"][:200]],
            "system": sysd, "parts": clean, "libs": sorted(libs.values(), key=lambda x: (x["group"] == "runtime", -x["files"], x["name"])), "hints": hints, "data": inv["data"], "notes": notes}


def kind_of(f: dict) -> str:
    return "app" if f["gui"] or f["engine"] or f["tech"] in ("Android", "Electron") else "cli"


def _role(u: dict) -> str:
    n = u["name"].lower()
    for rx, c in ((r"\b(ui|views?|windows?|forms?|dialogs?|controls?|pages?|screens?|widgets?|drawing|console|tui|gui|renderer|components?)\b", "frontend"), (r"\b(data|models?|database|db|storage|entit\w+|cache|repositor\w+|files)\b", "data"),
                  (r"\b(config\w*|settings|options|registry|preferences)\b", "config"), (r"\b(graphics|engine|sound|audio|physics|render\w*)\b", "engine"), (r"\b(main|program|startup|app)\b", "core"), (r"^(logic|core|shared)\b", "core")):
        if re.search(rx, n):
            return c
    return "module"


def size_text(n: int) -> str:
    return f"{n / (1 << 30):.1f} GB" if n >= 1 << 30 else f"{n / (1 << 20):.1f} MB" if n >= 1 << 20 else f"{max(1, n >> 10)} KB"


def board(f: dict) -> dict:
    """The architecture as the board JSON (see shared/schemas.py), from the facts alone."""
    cards, links, warn = [], [], []
    main = next(b for b in f["binaries"] if b["role"] == "main")
    what = " · ".join(x for x in (f["engine"] or f["tech"], main.get("arch", ""), size_text(main["size"])) if x)
    cards.append({"id": "program", "category": "entry", "name": os.path.basename(main["path"]), "why": f"{f['about'] or 'The program itself'}. {what}. Version {f['version']}." if f["version"] else f"{f['about'] or 'The program itself'}. {what}.", "layer": 0})
    first = next((p for p in f["parts"] if p["units"]), None)
    shown: set[str] = set()
    counts = "functions" if first and first["how"].startswith("machine") else "types" if first and ("C#" in first["how"] or "Java " in first["how"]) else "files"
    if first:
        for u in first["units"][:14]:
            shown.add(u["id"])
            bits = [u["about"][:1].upper() + u["about"][1:] if u["about"] else "", f"{u['count']} {counts if u['count'] != 1 else counts[:-1]}", ("System calls: " + ", ".join(dict.fromkeys(a.split(":")[1] for a in u["api"][:6]))) if u["api"] else "",
                    ("For example " + ", ".join(u["types"][:5])) if u.get("types") else ""]
            cards.append({"id": u["id"], "category": _role(u), "name": u["name"].rsplit(".", 1)[-1] if counts == "types" else u["name"], "why": ". ".join(b for b in bits if b) + ".", "layer": 1 if _role(u) in ("frontend", "core") else 2})
        for a, b, n in first["links"][:40]:
            if a in shown and b in shown:
                links.append({"from": a, "to": b, "label": f"{n} call{'s' if n != 1 else ''}" if counts == "functions" else f"{n} use{'s' if n != 1 else ''}", "kind": "sdk"})
        heads = [u["id"] for u in first["units"][:14] if re.search(r"\b(main|program|app|startup|cmd)\b", u["name"].lower())] or [max((u["id"] for u in first["units"][:14]), key=lambda i: sum(n for a, _, n in first["links"] if a == i) - sum(n for _, b, n in first["links"] if b == i) * 0.5)]
        links.append({"from": "program", "to": heads[0], "label": "starts", "kind": "sdk"})
    for p in f["parts"]:
        if p is first or not p["units"]:
            continue
        i = "file-" + slug(os.path.basename(p["binary"]))[:34]
        if len(cards) < 24 and i not in {c["id"] for c in cards}:
            cards.append({"id": i, "category": "module", "name": os.path.basename(p["binary"]), "why": f"Own file of the program: {', '.join(u['name'] for u in p['units'][:6])}.", "layer": 2})
            links.append({"from": "program", "to": i, "label": "loads", "kind": "sdk"})
    helpers = [b for b in f["binaries"] if b["role"] == "helper"]
    if helpers:
        cards.append({"id": "helpers", "category": "tools", "name": "Helper programs", "why": ", ".join(os.path.basename(b["path"]) for b in helpers[:8]) + ".", "layer": 3})
        links.append({"from": "program", "to": "helpers", "label": "starts", "kind": "sdk"})
    real = [x for x in f["libs"] if x["group"] != "runtime"]
    users: dict[str, list] = defaultdict(list)
    for p in f["parts"][:1]:
        for a, b, n in p.get("uses") or []:
            users[b].append((n, a))
    direct = [x for x in real if x["name"] in users]  # the program's own code calls them; the others came along with them
    if direct:
        real = direct + [x for x in real if x["name"] not in users]
    script = any(re.search("Python|JavaScript", p["how"]) for p in f["parts"][:1])
    top = min(8, len(direct) if direct and script else 8)
    for x in real[:top]:
        i = "lib-" + slug(x["name"])[:34]
        if i in {c["id"] for c in cards}:
            continue
        cards.append({"id": i, "category": "external", "name": x["name"], "why": f"Library ({x['group']})" + (f", version {x['note']}" if x["note"] else "") + ".", "layer": 3})
        by = max(users.get(x["name"], []), default=(0, ""))[1]
        links.append({"from": by if by in shown else "program", "to": i, "label": "uses", "kind": "sdk"})
    if len(real) > top:
        rest = len(real) - top
        cards.append({"id": "libs-more", "category": "external", "name": f"{rest} more librar{'ies' if rest > 1 else 'y'}", "why": ", ".join(x["name"] for x in real[top:top + 32]) + ".", "layer": 3})
        links.append({"from": "program", "to": "libs-more", "label": "uses", "kind": "sdk"})
    find = lambda rx: next((u["id"] for u in (first or {"units": []})["units"][:14] if re.search(rx, u["name"], re.I)), "program")  # noqa: E731
    hosts = list(f["hints"]["hosts"])
    if hosts:
        cards.append({"id": "internet", "category": "external", "name": "Internet", "why": f"{len(hosts)} address{'es' if len(hosts) != 1 else ''} in the program: " + ", ".join(hosts[:8]) + ".", "layer": 3})
        links.append({"from": find(r"network|http|net\b|api|client|download"), "to": "internet", "label": "HTTP" if "https" not in f["hints"]["hosts"].values() else "HTTPS", "kind": "http"})
    store = [x for x in ("registry" if f["hints"]["registry"] else "", "SQL database" if f["hints"]["sql"] else "") if x] + f["hints"]["configs"][:6]
    if store:
        cards.append({"id": "own-data", "category": "data", "name": "Settings and data", "why": "Named in the program: " + ", ".join(store) + ".", "layer": 3})
        links.append({"from": find(r"registry|config|settings|files|data|storage"), "to": "own-data", "label": "reads and writes", "kind": "db"})
    pr = main.get("protect") or {}
    off = [n for k, n in (("aslr", "ASLR"), ("dep", "DEP")) if main.get("format") == "pe" and k in pr and not pr[k]]
    if off:
        warn.append({"severity": "medium", "type": "security", "title": f"Built without {' and '.join(off)}", "detail": "These are standard Windows protections that make errors in memory harder to abuse.", "fix": "The maker can turn them on when building the program (/DYNAMICBASE, /NXCOMPAT).", "cards": ["program"]})
    plain = [h for h, s in f["hints"]["hosts"].items() if s in ("http", "ws", "ftp")]
    if plain:
        warn.append({"severity": "low", "type": "security", "title": "Addresses without encryption", "detail": "The program names servers with http:// — " + ", ".join(plain[:6]) + ". It may only be a link in a text.", "fix": "Check whether data is sent there.", "cards": ["internet"]})
    for n in f["notes"][:4]:
        warn.append({"severity": "low", "type": "architecture", "title": "Incomplete" if "hidden" in n or "missing" in n or "could not" in n else "Note", "detail": n[:300], "fix": "", "cards": ["program"]})
    units = sum(len(p["units"]) for p in f["parts"])
    return {"title": f["name"], "kind": kind_of(f), "summary": f"“{f['name']}”{' by ' + f['company'] if f['company'] else ''}, taken apart without its source code: {f['engine'] or f['tech']}, {len(f['binaries'])} compiled file{'s' if len(f['binaries']) != 1 else ''}, {units} own parts, {len(real)} libraries.",
            "cards": cards, "links": links, "endpoints": [], "setups": [], "warnings": warn[:8]}


def logic(f: dict) -> dict:
    mods = []
    first = next((p for p in f["parts"] if p["units"]), None)
    for p in f["parts"]:
        card_ids = {u["id"] for u in p["units"][:14]} if p is first else set()
        other = "program" if p is first else "file-" + slug(os.path.basename(p["binary"]))[:34]
        by_id = {u["id"]: u for u in p["units"]}
        for u in p["units"][:40]:
            uses = [by_id[b]["name"] for a, b, _ in p["links"] if a == u["id"] and b in by_id][:6]
            fns = [{"name": x["name"], "signature": x.get("signature") or f"{x['name']}()" + (f" at 0x{x['addr']:x}" if x.get("addr") else ""), "purpose": x.get("purpose") or ("Uses " + ", ".join(x["api"][:4]) if x.get("api") else ("Text: “" + x["strings"][0][:80] + "”") if x.get("strings") else ""),
                    "steps": [], "calls": x.get("calls", [])[:6], "errors": []} for x in u["functions"][:10]]
            mods.append({"id": u["id"], "card": u["id"] if u["id"] in card_ids else other, "name": u["name"], "kind": {"frontend": "ui", "data": "model", "config": "config"}.get(_role(u), "service"),
                         "purpose": (u["about"][:1].upper() + u["about"][1:] + ". " if u["about"] else "") + (f"Uses {', '.join(uses)}." if uses else "Uses no other part."), "files": (u["files"] or [])[:12], "data": (u.get("types") or [])[:8], "functions": fns})
    return {"modules": mods[:80]}


def report(f: dict) -> str:
    main = next(b for b in f["binaries"] if b["role"] == "main")
    L = [f"# {f['name']}: how it is built", "", f"Restored by Immersa from the compiled program, without its source code. Program folder: `{f['program']}` (it was only read).", "",
         "| | |", "|---|---|", f"| Main file | `{main['path']}`, {size_text(main['size'])}, {main.get('arch', '')} |", f"| Made with | {', '.join(x for x in (f['engine'], f['tech']) if x)} |"]
    L += [f"| {a} | {b} |" for a, b in (("Maker", f["company"]), ("Version", f["version"]), ("What it says about itself", f["about"])) if b]
    L += [f"| Files | {f['files']}, {size_text(f['size'])} |", ""]
    if f["notes"]:
        L += ["## What to keep in mind", "", *(f"- {n}" for n in f["notes"]), ""]
    for p in f["parts"]:
        L += [f"## {p['binary']}", "", f"Source of this section: {p['how']}." + (f" Python {p['python']}." if p.get("python") else "") + (f" Go module `{p['go'].get('module')}` {p['go'].get('version', '')}." if p.get("go") else ""), "", "| Part | Size | What is known | Files |", "|---|---|---|---|"]
        for u in p["units"][:40]:
            know = u["about"] or ", ".join((u.get("types") or [])[:5]) or "; ".join((u["strings"] or [])[:2])
            L.append(f"| {u['name']} | {u['count']} | {know[:160].replace('|', '/')} | {', '.join('`' + x + '`' for x in (u['files'] or [])[:2])} |")
        name = {u["id"]: u["name"] for u in p["units"]}
        if p["links"]:
            L += ["", "Strongest links: " + "; ".join(f"{name[a]} → {name[b]} ({n})" for a, b, n in p["links"][:15]) + "."]
        L.append("")
    if f["libs"]:
        L += ["## Libraries", "", *(f"- {x['name']}{' ' + x['note'] if x['note'] else ''} ({x['group']})" for x in f["libs"][:60]), ""]
    h = f["hints"]
    for t, xs in (("Servers named in the program", list(h["hosts"])), ("Registry", h["registry"]), ("Settings and data files", h["configs"]), ("Command-line options", h["options"][:60])):
        if xs:
            L += [f"## {t}", "", ", ".join(f"`{x}`" for x in xs[:60]), ""]
    return "\n".join(L) + "\n"


def brief(f: dict, limit: int = 26000) -> str:
    """The facts for Claude: small enough for one message."""
    d = {k: f[k] for k in ("name", "main", "engine", "tech", "gui", "about", "company", "version", "notes")}
    d["libraries"] = [f"{x['name']} {x['note']}".strip() + f" ({x['group']})" for x in f["libs"][:40]]
    d["hosts"], d["registry"], d["configs"], d["options"] = list(f["hints"]["hosts"])[:30], f["hints"]["registry"][:12], f["hints"]["configs"][:20], f["hints"]["options"][:40]
    d["classes"] = f["hints"]["classes"][:150]
    d["other_files"] = [f"{b['path']} ({b['role']}{', ' + b['about'] if b.get('about') else ''})" for b in f["binaries"][1:25] if b["role"] != "lib"]
    for many in (10, 6, 3, 1):
        d["parts"] = [{"binary": p["binary"], "how": p["how"], "units": [{"id": u["id"], "name": u["name"], "count": u["count"], "about": u["about"], "files": (u["files"] or [])[:3], "types": (u.get("types") or [])[:many * 2],
                                                                        "system": [a.split(":")[1] for a in (u["api"] or [])[:many]], "text": (u["strings"] or [])[:many], "functions": [x.get("signature") or x["name"] for x in u["functions"][:many]]} for u in p["units"][:30]],
                       "links": p["links"][:50]} for p in f["parts"]]
        s = json.dumps(d, ensure_ascii=False)
        if len(s) <= limit:
            return s
    return s[:limit]
