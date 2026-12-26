"""Changes in a compiled program. The original is never touched.

    recovered/      what was restored from the program (the base line; it is made again by “Take apart again”)
    changes/        only the changed and new files, under the same paths; saved in the versions of the project
    build/          the changed copy of the program

Only the changed methods are compiled and put into the original files (helpers/NetPatch.cs, JavaPatch.java, py_patch.py, machine.py, pack.py); everything else stays as its makers built it,
and every builder checks that at the end. A failed build leaves the last good copy where it is."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from shared.config import RES

from . import machine as M
from . import native as N
from . import pack as P
from . import scan as S
from . import tools as T
from . import unpack as U

BASE, CHANGES, OUT = "recovered", "changes", "build"
HELPERS = RES / "services" / "agent" / "rev" / "helpers"
STATE = f"{BASE}/build.json"
KEYS = ("changed", "added", "removed", "warnings", "doubts", "errors")


class ChangeError(RuntimeError):
    pass


def facts(project: Path) -> dict:
    try:
        f = json.loads((project / BASE / "facts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ChangeError("The program was not taken apart yet. Press “Take apart again” in the Code world.") from e
    if "where" not in f:
        raise ChangeError("The program was taken apart by an older version of Immersa. Press “Take apart again” in the Code world, then the changes can be built.")
    return f


def _cache(project: Path) -> Path:
    return project / BASE / ".base"


def base_file(project: Path, rel: str) -> Path:
    """The restored file a changed file is compared with. Android: the unpacked program; machine code has none."""
    a, _, b = rel.partition("/")
    return _cache(project) / a / b if (_cache(project) / a / b).is_file() else project / BASE / rel


def files(project: Path) -> list[str]:
    """Changed and new files, as paths inside changes/."""
    d = project / CHANGES
    out = []
    for f in sorted(d.rglob("*")) if d.is_dir() else []:
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(d).as_posix()
        b = base_file(project, rel)
        if not b.is_file() or b.read_bytes().replace(b"\r\n", b"\n") != f.read_bytes().replace(b"\r\n", b"\n"):
            out.append(rel)
    return out


def print_of(project: Path) -> str:
    h = hashlib.sha256()
    for r in files(project):
        h.update(r.encode() + b"\0" + (project / CHANGES / r).read_bytes() + b"\0")
    return h.hexdigest()[:24]


def state(project: Path) -> dict:
    """For the page: what is changed, and is the built copy up to date."""
    try:
        st = json.loads((project / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    ch = files(project)
    out = Path(st["folder"]) if st.get("folder") else None
    return {"files": ch, "last": st or None, "built": bool(out and out.exists()), "fresh": bool(st.get("ok") and st.get("print") == print_of(project) and out and out.exists())}


def told(project: Path, mark: str) -> None:
    """The report of this build was shown to the user."""
    try:
        st = json.loads((project / STATE).read_text(encoding="utf-8"))
        (project / STATE).write_text(json.dumps({**st, "told": mark}, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _ignore(project: Path) -> None:
    """The copy of somebody's program does not belong into the versions."""
    f = project / ".gitignore"
    t = f.read_text(encoding="utf-8") if f.is_file() else ""
    add = [x for x in (f"{BASE}/", f"{OUT}/") if x not in t.split()]
    if add:
        f.write_text(t + ("" if not t or t.endswith("\n") else "\n") + "\n".join(add) + "\n", encoding="utf-8")


def _place(f: dict, rel: str) -> dict:
    top = rel.split("/")[0]
    w = f["where"].get(top)
    if not w:
        raise ChangeError(f"changes/{rel}: there is no program part “{top}”. The first folder must be one of: {', '.join(f['where'])}")
    return w


def edit(project: Path, rel: str, program: Path, say=print) -> list[str]:
    """Copies a restored file to changes/, where it is edited. -> the files that were copied"""
    rel = rel.replace("\\", "/").removeprefix("./").removeprefix(BASE + "/").removeprefix(CHANGES + "/").strip("/")
    if ".." in rel.split("/") or not rel:
        raise ChangeError("Give the path of a file from recovered/")
    w = _place(facts(project), rel)
    todo = [rel]
    if w["how"] == "android":
        todo = _smali(project, rel, w, program, say)
    elif w["how"] == "native":
        raise ChangeError(_NATIVE.format(d=rel.split("/")[0]))
    done = []
    for r in todo:
        src, dst = base_file(project, r), project / CHANGES / r
        if not src.is_file():
            raise ChangeError(f"There is no such file: recovered/{r}")
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        done.append(f"{CHANGES}/{r}")
    return done


_NATIVE = ("This part is machine code: its pseudo-code cannot be compiled again as a whole. Write into changes/{d}/ instead:\n"
           "native.json  {{\"texts\": [{{\"old\": \"...\", \"new\": \"...\"}}], \"bytes\": [{{\"at\": \"0x401234\", \"old\": \"75 10\", \"new\": \"90 90\"}}]}}\n"
           "patch.c      a function written anew in C, with “// replace 0x401000” on the line in front of it; functions and variables of the program it uses are declared with “// original 0x402000” in front")


def undo(project: Path, rel: str) -> bool:
    f = (project / CHANGES / rel.replace("\\", "/").removeprefix(CHANGES + "/")).resolve()
    if (project / CHANGES).resolve() not in f.parents or not f.is_file():
        return False
    f.unlink()
    for d in f.parents:
        if d == (project / CHANGES).resolve() or any(d.iterdir()):
            break
        d.rmdir()
    return True


# ---------------- building ----------------
class _Job:
    def __init__(self, project, base, work, say, stop, hold):
        self.project, self.base, self.work, self.say, self.stop, self.hold = project, base, work, say, stop, hold
        self.rep: dict = {k: [] for k in KEYS} | {"same": 0}
        self.out: dict[str, Path] = {}  # changed files of the program: path in it -> new file

    def current(self, binary: str) -> Path:
        """One file may get several changes (a one-file .NET program has many assemblies)."""
        return self.out.get(binary, self.base / binary)

    def new(self, binary: str) -> Path:
        d = self.work / f"out{len(list(self.work.glob('out*')))}"
        d.mkdir()
        return d / Path(binary).name

    def take(self, r: dict, pre: str = "") -> bool:
        for k in KEYS:
            self.rep[k] += [pre + x for x in r.get(k) or []]
        self.rep["same"] += int(r.get("same") or 0)
        return not r.get("errors")

    def need(self, *names: str) -> None:
        if T.missing(names):
            T.install(names, self.say, self.stop)

    def run(self, cmd: list, timeout: int = 1200) -> tuple[int, str]:
        if self.stop():
            raise ChangeError("Stopped")
        return N._run([str(c) for c in cmd], self.work, timeout, self.hold)


def _net_tool(j: _Job) -> Path:
    """The C# helper, compiled once."""
    src = HELPERS / "NetPatch.cs"
    out = T.DIR / f"netpatch-{hashlib.sha256(src.read_bytes() + T.TOOLS['dotnet']['version'].encode() + T.TOOLS['roslyn']['version'].encode()).hexdigest()[:12]}"
    if (out / "ok").is_file():
        return out / "NetPatch.dll"
    j.say("Preparing the C# compiler…")
    part = T.DIR / "netpatch.part"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    ros, ils = T.folder("roslyn"), T.folder("ilspy")
    core = next((T.folder("dotnet") / "shared" / "Microsoft.NETCore.App").iterdir())
    use = [ros / "Microsoft.CodeAnalysis.dll", ros / "Microsoft.CodeAnalysis.CSharp.dll", ils / "Mono.Cecil.dll", ils / "Mono.Cecil.Rocks.dll"]
    frame = [f for f in core.glob("*.dll") if re.match(r"(System\.|Microsoft\.(CSharp|Win32)|mscorlib|netstandard)", f.name) and "Native" not in f.name]
    rsp = part / "a.rsp"
    rsp.write_text("\n".join(["-nologo", "-unsafe", "-optimize", "-langversion:preview", "-nowarn:1701", f'-out:"{part / "NetPatch.dll"}"', *(f'-r:"{f}"' for f in [*frame, *use]), f'"{src}"']), encoding="utf-8")
    code, log = j.run([T.path("dotnet"), T.path("roslyn"), "-noconfig", f"@{rsp}"])
    if code:
        raise ChangeError("The C# helper was not built: " + log.strip()[-600:])
    for f in use:
        shutil.copy2(f, part / f.name)
    (part / "NetPatch.runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {"tfm": "net10.0", "framework": {"name": "Microsoft.NETCore.App", "version": "10.0.0"}, "rollForward": "Major"}}), encoding="utf-8")
    (part / "ok").write_text("1")
    shutil.rmtree(out, ignore_errors=True)
    os.replace(part, out)
    return out / "NetPatch.dll"


def net_refs(binary: Path) -> list[str]:
    """The reference assemblies of the .NET version a program was built for (names of tools)."""
    kind, ver = S.net_target(binary.read_bytes())
    if kind == "core":
        major = int(ver.split(".")[0])
        v = "3.1" if major <= 3 else f"{min(max(major, 5), 10)}.0"
        return [f"net{v}", f"net{v}desktop", f"net{v}web"]
    return ["netstandard"] if kind == "standard" else ["net48"]


def _net(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    j.need("dotnet", "ilspy", "roslyn")
    binary, inside = w["binary"], w.get("inside")
    cur = j.current(binary)
    if inside:
        data = cur.read_bytes()
        d = j.work / "bundle"
        d.mkdir(exist_ok=True)
        for n in P.bundle_files(data):
            if n.lower().endswith((".dll", ".exe")) and "/" not in n:
                (d / n).write_bytes(P.bundle_read(data, n))
        orig, near = d / Path(inside).name, [str(d)]
    else:
        orig, near = cur, [str((j.base / binary).parent), str(j.base)]
    bad = [r for r in group if not r.endswith((".cs", ".resx"))]
    if bad:
        raise ChangeError(f"changes/{bad[0]}: only .cs files and the texts in .resx files of a .NET program can be changed")
    refs = net_refs(orig)
    unity = "UnityEngine" in "".join(f.stem for f in Path(near[0]).glob("UnityEngine*.dll"))
    if unity:
        refs = []  # Unity brings its own system libraries, next to the program's code
    else:
        j.need(*refs)
    tool = _net_tool(j)
    out = j.new(inside or binary)
    rq, rep = j.work / "net.json", j.work / "net-report.json"
    rep.unlink(missing_ok=True)
    rq.write_text(json.dumps({"original": str(orig), "output": str(out), "report": str(rep), "refs": [str(T.folder(r)) for r in refs] + [str(T.folder(r) / "Facades") for r in refs if r == "net48"], "near": near,
                              "files": [{"name": f"{CHANGES}/{r}", "old": _text(base_file(j.project, r)), "new": f.read_text(encoding="utf-8-sig")} for r, f in group.items()]}), encoding="utf-8")
    _code, log = j.run([T.path("dotnet"), tool, rq])
    r = _report(rep, log)
    if not j.take(r) or not out.is_file():
        return
    if not inside:
        j.out[binary] = out
        return
    name = next(n for n in P.bundle_files(data) if Path(n).name == Path(inside).name)
    one = j.new(binary)
    one.write_bytes(P.bundle(data, {name: out.read_bytes()}))
    if P.bundle_read(one.read_bytes(), name) != out.read_bytes():
        raise ChangeError("the program was not written correctly")
    shutil.copymode(cur, one)
    j.out[binary] = one


def _text(f: Path) -> str | None:
    return f.read_text(encoding="utf-8-sig", errors="replace") if f.is_file() else None


def _report(f: Path, log: str) -> dict:
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"errors": ["the compiler stopped: " + (log.strip()[-500:] or "no message")]}


def _java(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    j.need("jdk")
    bad = [r for r in group if not r.endswith(".java")]
    if bad:
        raise ChangeError(f"changes/{bad[0]}: only .java files of a Java program can be changed")
    src = HELPERS / "JavaPatch.java"
    tool = T.DIR / f"javapatch-{hashlib.sha256(src.read_bytes() + T.TOOLS['jdk']['version'].encode()).hexdigest()[:12]}"
    java = T.path("jdk")
    if not (tool / "ok").is_file():
        j.say("Preparing the Java compiler…")
        shutil.rmtree(tool, ignore_errors=True)
        code, log = j.run([java.with_name("javac" + T.EXE), "-Xlint:none", "-d", tool, src])
        if code:
            raise ChangeError("The Java helper was not built: " + log.strip()[-600:])
        (tool / "ok").write_text("1")
    cur = j.current(w["binary"])
    jar, cp, pre = cur, [x for x in (j.base / w["binary"]).parent.rglob("*.jar") if x != j.base / w["binary"]][:400], ""
    with zipfile.ZipFile(cur) as z:
        names = z.namelist()
        pre = next((p for p in ("BOOT-INF/classes/", "WEB-INF/classes/") if any(n.startswith(p) for n in names)), "")
        if pre:  # Spring Boot and web archives: the classes and the libraries lie deeper
            jar, lib = j.work / "app.jar", j.work / "libs"
            lib.mkdir(exist_ok=True)
            with zipfile.ZipFile(jar, "w") as o:
                for n in names:
                    if n.startswith(pre) and not n.endswith("/"):
                        o.writestr(n[len(pre):], z.read(n))
                    elif n.startswith(pre[:-len("classes/")]) and n.endswith(".jar"):
                        (lib / Path(n).name).write_bytes(z.read(n))
            cp = [*lib.glob("*.jar"), *cp]
    d, rep, rows = j.work / "java-new", j.work / "java-report.json", []
    shutil.rmtree(d, ignore_errors=True)
    rep.unlink(missing_ok=True)
    for i, (r, f) in enumerate(group.items()):
        b = base_file(j.project, r)
        rows.append(f"file\t{CHANGES}/{r}\t{b if b.is_file() else '-'}\t{f}")
    rq = j.work / "java.txt"
    rq.write_text("\n".join([f"original\t{jar}", f"out\t{d}", f"report\t{rep}", *(f"cp\t{x}" for x in cp), *rows]), encoding="utf-8")
    _code, log = j.run([java, "-Xmx2g", "-Dfile.encoding=UTF-8", "-cp", tool, "JavaPatch", rq])
    if not j.take(_report(rep, log)) or not d.is_dir():
        return
    out = j.new(w["binary"])
    ch = {pre + f.relative_to(d).as_posix(): f.read_bytes() for f in d.rglob("*.class")}
    _n, signed = P.jar(cur, out, ch)
    if signed:
        j.rep["warnings"].append("The digital signature of the maker was removed: it is not valid for a changed file.")
    with zipfile.ZipFile(out) as z:
        if z.testzip():
            raise ChangeError("the program was not written correctly")
    j.out[w["binary"]] = out


def _python(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    cur = j.current(w["binary"])
    data = cur.read_bytes()
    ver, scripts, mods = P.pyinstaller_code(data)
    name = f"python3{ver[1]}"
    if ver[0] != 3 or name not in T.TOOLS:
        raise ChangeError(f"The program was built with Python {ver[0]}.{ver[1]}. Changes can be compiled for Python 3.8 – 3.14.")
    j.need(name)
    at = {re.sub(r"[^\w.-]", "_", n) + ".py": (n, True) for n in scripts}
    for n in mods:
        parts = [re.sub(r"[^\w-]", "_", x) for x in n.split(".")]
        at.setdefault("/".join(parts) + ".py", (n, False))
        at.setdefault("/".join([*parts, "__init__.py"]), (n, False))
    rows, want = [], {}
    for i, (r, f) in enumerate(group.items()):
        rel = r.split("/", 1)[1]
        if rel not in at:
            raise ChangeError(f"changes/{r}: a new module cannot be added to this program. Put the new functions into an existing one.")
        n, script = at[rel]
        c, o = j.work / f"m{i}.bin", j.work / f"m{i}.out"
        c.write_bytes((scripts if script else mods)[n])
        rows.append({"name": f"{CHANGES}/{r}", "script": script, "code": str(c), "old": _text(base_file(j.project, r)) or "", "new": f.read_text(encoding="utf-8-sig"), "out": str(o)})
        want[n] = (script, o)
    rq, rep = j.work / "py.json", j.work / "py-report.json"
    rep.unlink(missing_ok=True)
    rq.write_text(json.dumps({"modules": rows, "report": str(rep)}), encoding="utf-8")
    _code, log = j.run([T.path(name), "-I", HELPERS / "py_patch.py", "patch", rq])
    if not j.take(_report(rep, log)):
        return
    new = {n: (s, o.read_bytes()) for n, (s, o) in want.items()}
    out = j.new(w["binary"])
    out.write_bytes(P.pyinstaller(data, {n: b for n, (s, b) in new.items() if s}, {n: b for n, (s, b) in new.items() if not s}))
    _v, s2, m2 = P.pyinstaller_code(out.read_bytes())
    for a, b in ((scripts, s2), (mods, m2)):
        for n, code in a.items():
            if b.get(n) != (new[n][1] if n in new and (a is scripts) == new[n][0] else code):
                raise ChangeError(f"changed by accident while writing: {n}")
    j.rep["same"] += len(scripts) + len(mods) - len(new)
    shutil.copymode(cur, out)
    j.out[w["binary"]] = out


def _asar(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    ch = {r.split("/", 1)[1]: f.read_bytes() for r, f in group.items()}
    node = shutil.which("node")
    for n, b in ch.items():
        if n.endswith(".json"):
            try:
                json.loads(b.decode("utf-8-sig"))
            except ValueError as e:
                j.rep["errors"].append(f"{CHANGES}/{top}/{n}: {e}")
        elif n.endswith((".js", ".cjs", ".mjs")) and node:
            f = j.work / ("check" + (".mjs" if n.endswith(".mjs") else ".cjs"))
            f.write_bytes(b)
            code, log = j.run([node, "--check", f], 120)
            if code and f.suffix == ".cjs" and re.search(r"import|export", log):
                f = f.rename(f.with_suffix(".mjs"))
                code, log = j.run([node, "--check", f], 120)
            if code:
                m = re.search(r":(\d+)\n(.*)", log)
                e = re.search(r"SyntaxError.*", log)
                j.rep["errors"].append(f"{CHANGES}/{top}/{n}({m[1] if m else '?'}): {e[0] if e else log.strip()[-200:]}")
    if any(n.endswith(("js", ".cjs", ".mjs")) for n in ch) and not node:
        j.rep["warnings"].append("Node.js is not installed, so the syntax of the changed JavaScript was not checked before the start.")
    if j.rep["errors"]:
        return
    was = {r.split("/", 1)[1] for r in group if base_file(j.project, r).is_file()}
    j.rep["changed"] += sorted(was)
    j.rep["added"] += sorted(set(ch) - was)
    if w["how"] == "loose":
        for n, b in ch.items():
            o = j.new(n)
            o.write_bytes(b)
            j.out[f"{w['binary']}/{n}"] = o
        return
    cur = j.current(w["binary"])
    out = j.new(w["binary"])
    old_hash, new_hash = P.asar(cur, out, ch)
    j.rep["same"] += P.asar_same(cur, out, set(ch))
    j.out[w["binary"]] = out
    # Electron may refuse an archive whose list of files has another checksum than the one written into the .exe
    for exe in [*j.base.glob("*.exe"), *(f for f in j.base.iterdir() if f.is_file() and not f.suffix and f.stat().st_size > 1 << 20)]:
        rel = exe.relative_to(j.base).as_posix()
        data = bytearray(j.current(rel).read_bytes())
        a, b = old_hash.encode(), new_hash.encode()
        if a not in data:
            continue
        P.unsign(data)
        o = j.new(rel)
        o.write_bytes(bytes(data).replace(a, b))
        shutil.copymode(exe, o)
        j.out[rel] = o


def functions_of(binary: Path, work: Path, hold=None) -> dict[int, int]:
    """{address: length} of the functions; the analysis of a file is kept."""
    st = binary.stat()
    cache = Path(os.environ.get("IMMERSA_RE_CACHE") or tempfile.gettempdir()) / f"re-{binary.name}-{st.st_size}-{int(st.st_mtime)}.json"
    try:
        rz = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rz = N.rizin(binary, work, hold=hold)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(rz), encoding="utf-8")
    return {int(f.get("offset") or f.get("addr") or 0): int(f.get("realsz") or f.get("size") or 0) for f in rz["functions"]}


def _native(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    bad = [r for r in group if not (r.endswith("/native.json") or r.endswith(".c")) or base_file(j.project, r).is_file()]
    if bad:
        raise ChangeError(f"changes/{bad[0]}: " + _NATIVE.format(d=top))
    cur = j.current(w["binary"])
    csrc = {f"{CHANGES}/{r}": f.read_text(encoding="utf-8-sig") for r, f in group.items() if r.endswith(".c")}
    if csrc:
        j.need("rizin", "zig")
        j.say("Finding the functions…")
        size = functions_of(j.base / w["binary"], j.work / "rz", j.hold)
    spec = next((f.read_text(encoding="utf-8-sig") for r, f in group.items() if r.endswith("/native.json")), "")
    out = j.new(w["binary"])
    data, rep = M.patch(cur.read_bytes(), S.marks(cur), spec, csrc, lambda a: size.get(a, 0), j.work, j.hold)
    j.take(rep)
    out.write_bytes(data)
    i = S.info(out)
    if i.get("error"):
        raise ChangeError(f"the changed file cannot be read: {i['error']}")
    shutil.copymode(cur, out)
    j.out[w["binary"]] = out


# ---- Android
def _decoded(project: Path, top: str, apk: Path, run, say) -> Path:
    d = _cache(project) / top
    mark = _cache(project) / f"{top}.ok"
    stamp = f"{apk.stat().st_size}-{T.TOOLS['apktool']['version']}"
    if mark.is_file() and mark.read_text() == stamp:
        return d
    say("Opening the Android program…")
    shutil.rmtree(d, ignore_errors=True)
    d.parent.mkdir(parents=True, exist_ok=True)
    code, log = run([T.path("jdk"), "-Xmx2g", "-jar", T.path("apktool"), "d", "-f", "-p", _cache(project) / "frames", "-o", d, apk])
    if code or not (d / "apktool.yml").is_file():
        raise ChangeError("Apktool could not open the program: " + S.hide(log.strip()[-400:]))
    mark.write_text(stamp)
    return d


def _smali(project: Path, rel: str, w: dict, program: Path, say) -> list[str]:
    """Android code is changed as smali (the assembler of Android): Java restored from it cannot be compiled back reliably."""
    top, _, inner = rel.partition("/")
    apk = (program if program.is_dir() else program.parent) / w["binary"]
    if T.missing(["apktool"]):
        T.install(["apktool"], say)
    with tempfile.TemporaryDirectory(prefix="immersa-apk-") as t:
        d = _decoded(project, top, apk, lambda c: N._run([str(x) for x in c], Path(t), 1200), say)
    if not inner.endswith(".java"):
        return [rel]
    cls = inner[:-5]
    hits = [f for s in sorted(d.glob("smali*")) for f in [*s.glob(cls + ".smali"), *s.glob(cls + "$*.smali")]]
    if not hits:
        raise ChangeError(f"The class {cls} was not found in the program under this name (the decompiler renamed it). Look for it: Grep in {BASE}/.base/{top}")
    main = [f for f in hits if "$" not in f.name]
    say("Its inner classes, if you need them: " + ", ".join(f"{BASE}/{top}/" + f.relative_to(d).as_posix() for f in hits if "$" in f.name)[:1500]) if len(hits) > len(main) else None
    return [f"{top}/{f.relative_to(d).as_posix()}" for f in main or hits]


def _android(j: _Job, w: dict, group: dict[str, Path], top: str) -> None:
    j.need("jdk", "apktool", "apksigner")
    apk = j.current(w["binary"])
    d = _decoded(j.project, top, apk, j.run, j.say)
    java = [r for r in group if r.endswith(".java")]
    if java:
        raise ChangeError(f"changes/{java[0]}: the code of an Android program is changed as .smali: `immersa-re edit {BASE}/{java[0]}` gives the right file")
    t = j.work / "apk"
    shutil.copytree(d, t)
    res = False
    for r, f in group.items():
        inner = r.split("/", 1)[1]
        res |= not inner.startswith(("smali", "assets/", "lib/", "unknown/"))
        (j.rep["changed"] if (t / inner).is_file() else j.rep["added"]).append(inner)
        (t / inner).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, t / inner)
    j.say("Building the Android program…")
    raw = j.work / "raw.apk"
    code, log = j.run([T.path("jdk"), "-Xmx2g", "-jar", T.path("apktool"), "b", "-f", "-p", j.work / "frames", "-o", raw, t])
    if code or not raw.is_file():
        err = [re.sub(r"^.*?apk[/\\]", f"{CHANGES}/{top}/", x.strip()) for x in log.splitlines() if re.search(r"error|\[\d+,\d+\]|^W:.*\.xml", x)]
        j.rep["errors"] += err[:25] or [log.strip()[-500:]]
        return
    # only what was changed comes from the new build; the rest is taken from the original file
    new = {}
    with zipfile.ZipFile(raw) as z, zipfile.ZipFile(apk) as o:
        have = set(o.namelist())
        dex = {("classes.dex" if r.split("/")[1] == "smali" else r.split("/")[1].removeprefix("smali_") + ".dex") for r in group if r.split("/")[1].startswith("smali")}
        for n in z.namelist():
            own = n.startswith(("assets/", "lib/", "unknown/"))
            if n in dex or own and f"{top}/{n}" in group or res and not n.startswith("META-INF/") and not n.endswith(".dex") and not own or n not in have and n.endswith(".dex"):
                new[n] = z.read(n)
    mix = j.work / "mix.apk"
    same, _ = P.jar(apk, mix, new)
    j.rep["same"] += same
    keys, out = T.DIR.parent / "android", j.work / "signed"
    keys.mkdir(parents=True, exist_ok=True)
    ks, pw = keys / "immersa.keystore", "immersa"
    if not ks.is_file():
        code, log = j.run([T.path("jdk").with_name("keytool" + T.EXE), "-genkeypair", "-keystore", ks, "-storepass", pw, "-keypass", pw, "-alias", "immersa", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000", "-dname", "CN=Immersa local build"])
        if code:
            raise ChangeError("The key for signing was not made: " + log.strip()[-300:])
    code, log = j.run([T.path("jdk"), "-jar", T.path("apksigner"), "-a", mix, "-o", out, "--ks", ks, "--ksAlias", "immersa", "--ksPass", pw, "--ksKeyPass", pw, "--allowResign"])
    got = next(iter(out.glob("*.apk")), None) if out.is_dir() else None
    if code or not got:
        raise ChangeError("The Android program was not signed: " + log.strip()[-400:])
    f = j.new(w["binary"])
    shutil.move(got, f)
    j.rep["warnings"].append("The program is signed with a key of this PC. Android installs it only after the original one is removed from the phone, and its data goes with it.")
    j.out[w["binary"]] = f


BUILDERS = {"net": _net, "java": _java, "python": _python, "asar": _asar, "loose": _asar, "native": _native, "android": _android}


def build(program: Path, project: Path, say=lambda t: None, stop=lambda: False, hold=None) -> dict:
    """Builds the changed copy. -> {"ok", "folder", "main", "changed", "added", "removed", "warnings", "doubts", "errors", "same", "print", "seconds"}"""
    t0, f = time.time(), facts(project)
    base = program if program.is_dir() else program.parent
    ch = files(project)
    if not ch:
        raise ChangeError("Nothing is changed yet: there are no changed files in changes/")
    _ignore(project)
    groups: dict[str, dict[str, Path]] = {}
    for r in ch:
        _place(f, r)
        groups.setdefault(r.split("/")[0], {})[r] = project / CHANGES / r
    work = Path(tempfile.mkdtemp(prefix="immersa-build-"))
    j = _Job(project, base, work, say, stop, hold)
    folder = project / OUT / (program.name if program.is_dir() else program.stem)
    try:
        for top, g in groups.items():
            w = f["where"][top]
            if not (base / w["binary"]).exists():
                raise ChangeError(f"{w['binary']} is not in the program any more. Take it apart again.")
            say(f"{w['binary']}: putting the changes in ({len(g)} file{'s' if len(g) != 1 else ''})…")
            try:
                BUILDERS[w["how"]](j, w, g, top)
            except (P.PackError, M.MachineError, N.NativeError, ValueError, zipfile.BadZipFile) as e:
                j.rep["errors"] += str(e).split("\n")
            if stop():
                raise ChangeError("Stopped")
        ok = not j.rep["errors"]
        if ok:
            if (base / f["main"]).is_file() and f.get("size", 0) * 1.1 > shutil.disk_usage(project).free:
                raise ChangeError(f"Not enough free space for a copy of the program: {f['size'] >> 20} MB are needed.")
            say("Making the changed copy of the program…")
            part = project / OUT / ".part"
            if program.is_dir():
                P.copy_program(program, part)
            else:
                shutil.rmtree(part, ignore_errors=True)
                part.mkdir(parents=True)
                shutil.copy2(program, part / program.name)
            for rel, new in j.out.items():
                dst = part / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.unlink(missing_ok=True)
                shutil.move(new, dst)
            _swap(part, folder)
    except (T.ToolError, OSError, subprocess.SubprocessError) as e:
        raise ChangeError(str(e)) from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(project / OUT / ".part", ignore_errors=True)
    rep = {**{k: list(dict.fromkeys(v)) if isinstance(v, list) else v for k, v in j.rep.items()}, "ok": ok, "folder": str(folder), "main": f["main"], "print": print_of(project), "files": ch, "at": int(time.time() * 1000), "seconds": round(time.time() - t0)}
    (project / STATE).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def _swap(part: Path, folder: Path) -> None:
    """The new copy takes the place of the old one in one step."""
    old = folder.with_name(folder.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if folder.exists():
        try:
            os.replace(folder, old)
        except OSError as e:
            raise ChangeError("The changed copy is running now. Close it and build again.") from e
    folder.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, folder)
    shutil.rmtree(old, ignore_errors=True)


def report(r: dict) -> str:
    """For Claude and for the chat."""
    L = []
    if r["errors"]:
        L.append("NOT BUILT. The last good copy stays as it was. Errors:")
        L += [f"  {x}" for x in r["errors"][:40]]
    else:
        L.append(f"Built in {r['seconds']} s: {r['folder']}")
    for k, t in (("changed", "Changed"), ("added", "New"), ("removed", "Taken out of the restored code"), ("doubts", "CHECK THESE: the restored code differs from the original"), ("warnings", "Notes")):
        if r[k]:
            L += [f"{t}:", *(f"  {x}" for x in r[k][:40])]
    if r["ok"] and r["same"]:
        L.append(f"Compared with the original: {r['same']} " + "other parts are the same.")
    return "\n".join(L)


# ---------------- starting the changed copy ----------------
def show(project: Path, d: str = "") -> bool:
    """Opens the folder of the changed copy (or the one that is given)."""
    st = state(project) if not d else {}
    if not d and not st["built"]:
        raise ChangeError("The changed program is not built yet.")
    d = d or st["last"]["folder"]
    try:
        if T.WIN:
            os.startfile(d)  # noqa: S606 - a folder of ours
        else:
            subprocess.Popen(["xdg-open", d], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise ChangeError(f"The folder could not be opened: {d} ({e})") from e
    return True


def _as_admin(exe: Path | str, args: str = "", folder: Path | str = "", seconds: float = 6) -> dict:
    """Windows asks the user (“Do you want to allow this app to make changes?”) and starts the program with administrator rights. Its output cannot be read."""
    import ctypes
    from ctypes import wintypes as w

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("fMask", w.ULONG), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR), ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", w.HINSTANCE), ("lpIDList", w.LPVOID), ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE), ("hProcess", w.HANDLE)]
    shell, kernel = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes, shell.ShellExecuteExW.restype = [ctypes.POINTER(Info)], w.BOOL
    kernel.WaitForSingleObject.argtypes, kernel.WaitForSingleObject.restype = [w.HANDLE, w.DWORD], w.DWORD
    kernel.GetExitCodeProcess.argtypes, kernel.CloseHandle.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)], [w.HANDLE]
    i = Info(cbSize=ctypes.sizeof(Info), fMask=0x40 | 0x100 | 0x400, lpVerb="runas", lpFile=str(exe), lpParameters=args or None, lpDirectory=str(folder) or None, nShow=1)  # keep the process, wait for the start, no error windows
    if not shell.ShellExecuteExW(ctypes.byref(i)):
        e = ctypes.get_last_error()
        if e == 1223:
            return {"ok": False, "text": "The program needs administrator rights, and the Windows question was answered with “No”. Press Start again and choose “Yes”."}
        return {"ok": False, "text": f"The program did not start with administrator rights: {ctypes.FormatError(e)}"}
    if not i.hProcess:
        return {"ok": True, "text": "The changed program was started with administrator rights."}
    try:
        if kernel.WaitForSingleObject(i.hProcess, int(seconds * 1000)) == 0x102:
            return {"ok": True, "text": "The changed program is running (with administrator rights)."}
        code = w.DWORD()
        kernel.GetExitCodeProcess(i.hProcess, ctypes.byref(code))
        return {"ok": code.value == 0, "text": "The changed program ended without an error (it ran with administrator rights)." if code.value == 0 else f"The changed program ended with code {code.value} (it ran with administrator rights)."}
    finally:
        kernel.CloseHandle(i.hProcess)


def start(project: Path, seconds: float = 6) -> dict:
    """Starts the changed copy (only when the user presses the button) and looks whether it stays alive. -> {"ok", "text"}"""
    st = state(project)
    r = st["last"] or {}
    if not st["built"] or not r.get("ok"):
        raise ChangeError("The changed program is not built yet.")
    main = Path(r["folder"]) / r["main"]
    if not main.is_file():
        raise ChangeError(f"{r['main']} is not in the built copy.")
    ext = main.suffix.lower()
    if ext == ".apk":
        return {"ok": True, "text": f"This is an Android program: copy {main.name} to a phone and open it there."}
    cmd = [str(main)]
    if ext in (".jar", ".war"):
        if not T.ready("jdk"):
            raise ChangeError("Java is not installed.")
        cmd = [str(T.path("jdk")), "-jar", str(main)]
    elif ext == ".dll":
        raise ChangeError(f"{main.name} is a library: it is used by another program.")
    if ext == ".exe" and not T.WIN:
        raise ChangeError("This is a Windows program: it can be started on Windows only.")
    return launch(cmd, main.parent, S.info(main).get("gui") is False, seconds, "The changed program")


def launch(cmd: list[str], folder: Path, console: bool, seconds: float, what: str) -> dict:
    """Starts a program and looks whether it stays alive for some seconds. -> {"ok", "text"}"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("IMMERSA_", "ANTHROPIC", "CLAUDE", "GEMINI"))}
    log = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **({"creationflags": 0x00000010} if T.WIN and console else {}), **({} if T.WIN else {"start_new_session": True}))
    except OSError as e:
        if getattr(e, "winerror", 0) == 740:  # the program asks for administrator rights itself (drivers, installers)
            return _as_admin(Path(cmd[0]), subprocess.list2cmdline(cmd[1:]), folder, seconds)
        return {"ok": False, "text": f"The program did not start: {e}"}
    end = time.time() + seconds
    while time.time() < end and p.poll() is None:
        time.sleep(0.2)
    if p.poll() is None:
        return {"ok": True, "text": f"{what} is running."}
    log.seek(0)
    out = S.hide(log.read()[-3000:].decode("utf-8", "replace").strip())
    if p.returncode == 0:
        return {"ok": True, "text": f"{what} ran and ended without an error." + (f"\n{out[-1500:]}" if out else "")}
    return {"ok": False, "text": f"{what} ended with code {p.returncode}." + (f"\n{out[-2500:]}" if out else "")}
