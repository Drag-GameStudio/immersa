"""immersa-re — looks inside a compiled program. Claude uses it while he explains the program; install.ps1 uses `immersa-re setup`.

The program itself is never started and never changed: a changed copy is built from the files in changes/ (services/agent/rev/change.py).
The program is the one of the project (IMMERSA_PROGRAM, IMMERSA_PROJECT)."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
HELP = """immersa-re — look inside the compiled program of this project (the original is only read, never started; changes go into a copy).
  files [text]                    the program's files: what each one is, whose it is; [text] filters
  info <file>                     format, language, maker, libraries and system functions it uses, what it exports
  strings <file> <regex>          texts inside a file that match (case is ignored); at most 200
  functions <file> [regex]        functions of machine code: address, size, callers, texts (first call takes a minute, then it is quick)
  function <file> <name|0xaddr>   one function: who calls it, what it calls, system calls, texts
  decompile <file> <0xaddr>...    pseudo-code of functions (up to 20 addresses at once; it takes minutes, so ask for several together)
  code <file> <class> [method]    the real code: IL of .NET, byte code of Java; Python: code <file> <module> [function or Class.method]
  edit <recovered/file>           copy a restored file to changes/, where you change it
  changes                         which files are changed, and is the built copy up to date
  undo <changes/file>             take a changed file back
  build                           compile the changes, check them and make the changed copy of the program
  port-check <cpp|python|rust>    compile the port to another language, run its tests, say what is missing
  tools                           which open-source tools are installed
  setup [name...]                 install the missing tools
<file> is a path from `files`. Restored source code is in the project folder under recovered/ : read it with your normal tools."""


def port_check(a: list[str]) -> int:
    from services.agent.rev import port as PO
    proj = Path(os.environ.get("IMMERSA_PROJECT", ""))
    if not os.environ.get("IMMERSA_PROJECT") or not proj.is_dir() or len(a) != 1 or a[0] not in PO.LANGS:
        print("Say which port: immersa-re port-check cpp|python|rust")
        return 2
    try:
        r = PO.check(proj, a[0], lambda s: None if " of " in s else print("  " + s, flush=True))
        print(PO.report(r, a[0]))
        c = PO.coverage(proj, a[0])
        st = PO.load(proj, a[0])
        begun = {k for k, s in enumerate(st["steps"]) if s["status"] != "open"} | {c["step"][i] for i in c["step"] if i not in c["missing"]}
        left = [i for i in c["missing"] if c["step"][i] in begun]  # of steps nobody has begun yet nothing can be missing
        if left:
            print("Missing in the steps that were begun: " + ", ".join(left[:300]))
        return 0 if r["ok"] else 1
    except PO.PortError as e:
        print(e)
        return 1


def changes(cmd: str, a: list[str]) -> int:
    from services.agent.rev import change as C
    prog, proj = Path(os.environ.get("IMMERSA_PROGRAM", "")), Path(os.environ.get("IMMERSA_PROJECT", ""))
    if not os.environ.get("IMMERSA_PROGRAM") or not os.environ.get("IMMERSA_PROJECT") or not prog.exists() or not proj.is_dir():
        print("This project has no compiled program, or its folder is not on this PC")
        return 2
    try:
        if cmd == "edit":
            if not a:
                print("Say which file: immersa-re edit recovered/...")
                return 2
            for x in a:
                print("\n".join(C.edit(proj, x, prog, print)))
        elif cmd == "undo":
            ok = [C.undo(proj, x) for x in a]
            print("done" if ok and all(ok) else "There is no such changed file")
            return 0 if ok and all(ok) else 1
        elif cmd == "changes":
            s = C.state(proj)
            print("\n".join(s["files"]) or "Nothing is changed")
            print("The built copy is up to date" if s["fresh"] else "Not built since the last change: immersa-re build" if s["files"] else "")
        else:
            r = C.build(prog, proj, lambda s: None if " of " in s else print("  " + s, flush=True))
            print(C.report(r))
            return 0 if r["ok"] else 1
        return 0
    except C.ChangeError as e:
        print(e)
        return 1


def code(f: Path, a: list[str]) -> int:
    """The code as it really is in the program: what a restored file is compared with."""
    from services.agent.rev import native as N
    from services.agent.rev import pack as P
    from services.agent.rev import scan as S
    from services.agent.rev import tools as T
    if not a:
        print("Say which class or module: immersa-re code <file> <class or module> [method]")
        return 2
    want, method = a[0], a[1] if len(a) > 1 else ""
    marks = S.marks(f)
    with tempfile.TemporaryDirectory(prefix="immersa-re-") as w:
        work = Path(w)
        if "Python (PyInstaller)" in marks:
            ver, scripts, mods = P.pyinstaller_code(f.read_bytes())
            blob = mods.get(want) or scripts.get(want)
            if not blob:
                print("There is no such module. Modules: " + ", ".join(sorted([*scripts, *(m for m in mods if want.split(".")[0] in m)])[:80]))
                return 1
            tool = f"python3{ver[1]}"
            if T.missing([tool]):
                T.install([tool])
            (work / "m.bin").write_bytes(blob)
            rc, out = N._run([str(T.path(tool)), "-I", str(Path(N.__file__).parent / "helpers" / "py_patch.py"), "show", str(work / "m.bin"), *([method] if method else [])], work, 120)
        elif f.suffix.lower() in (".jar", ".war"):
            if T.missing(["jdk"]):
                T.install(["jdk"])
            rc, out = N._run([str(T.path("jdk").with_name("javap" + T.EXE)), "-c", "-p", "-constants", "-cp", str(f), want], work, 120)
            if method and not rc:
                out = "\n\n".join(b for b in out.split("\n\n") if re.search(rf"[ .]{re.escape(method)}\(", b.split("Code:")[0])) or f"There is no method {method} in {want}"
        else:
            src = f
            if ".NET (one file)" in marks:
                data, host = f.read_bytes(), work / "one"
                host.mkdir()
                for n in P.bundle_files(data):
                    if n.lower().endswith(".dll") and not S.library(n):
                        (host / Path(n).name).write_bytes(P.bundle_read(data, n))
                files = sorted(host.glob("*.dll"), key=lambda x: (x.stem != f.stem, x.name))
                src = files[0]
            if T.missing(["ilspy"]):
                T.install(["ilspy"])
            rc, out = N._run([str(T.path("dotnet")), str(T.path("ilspy")), "--disable-updatecheck", "-il", "-t", want, str(src)], work, 300)
            if method and not rc:
                hit = re.findall(rf"^[ \t]*\.method(?:(?!\n[ \t]*\.method).)*?\b{re.escape(method)}\b[^\n]*\(.*?^[ \t]*\}} // end of method[^\n]*", out, re.S | re.M)
                out = "\n\n".join(x for x in hit if re.search(rf"end of method [^\n]*::'?{re.escape(method)}'?\s*$", x)) or f"There is no method {method} in {want}"
    print(S.hide(out)[:60000])
    return 0 if not rc else 1


def main(a: list[str]) -> int:
    from services.agent.rev import native as N
    from services.agent.rev import scan as S
    from services.agent.rev import tools as T
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    cmd, a = (a[0] if a else "help"), a[1:]
    if cmd == "tools":
        st = T.status()
        print("\n".join(f"{'ready  ' if t['ready'] else 'missing'} {t['title']} {t['version']} — {t['about']} ({t['license']})" for t in st["tools"]) + (f"\n{st['problem']}" if st["problem"] else ""))
        return 0
    if cmd == "setup":
        names = [x for x in a if x in T.TOOLS] or T.ORDER
        if a and any(x not in T.TOOLS for x in a):
            print("Unknown tool. Names: " + ", ".join(T.ORDER))
            return 2
        try:
            got = T.install(names, lambda s: print("  " + s, flush=True))
        except T.ToolError as e:
            print(f"  {e}")
            return 1
        print("  Installed: " + ", ".join(got) if got else "  Everything is already installed.")
        return 0
    if cmd == "port-check":
        return port_check(a)
    if cmd in ("edit", "changes", "undo", "build"):
        return changes(cmd, a)
    if cmd not in ("files", "info", "strings", "functions", "function", "decompile", "code"):
        print(HELP)
        return 0 if cmd in ("help", "-h", "--help") else 2
    prog = os.environ.get("IMMERSA_PROGRAM", "")
    if not prog or not Path(prog).exists():
        print("This project has no compiled program, or its folder is not on this PC: " + (prog or "-"))
        return 2
    base = Path(prog) if Path(prog).is_dir() else Path(prog).parent
    if cmd == "files":
        inv = S.inventory(prog)
        rows = [b for b in inv["binaries"] if not a or a[0].lower() in b["path"].lower()]
        print(f"{inv['files']} files, main: {inv['main']}, {inv['engine'] or ''}\n" + "\n".join(f"{b['role']:<6} {b['size'] >> 10:>8} KB  {b['path']}  {b.get('tech', '')} {b.get('lib', '')} {b.get('about', '')}".rstrip() for b in rows[:300]))
        return 0
    if not a:
        print("Say which file: immersa-re files")
        return 2
    f = (base / a[0]).resolve()
    if base.resolve() not in f.parents or not f.is_file():
        print(f"There is no such file in the program: {a[0]}")
        return 2
    if cmd == "info":
        i = S.info(f)
        i["traces"] = S.marks(f)
        imp = i.pop("imports", {})
        print("\n".join(f"{k}: {v}" for k, v in i.items() if v not in ("", [], None)) + "\nuses:\n" + "\n".join(f"  {d}: {', '.join(n[:40])}{' …' if len(n) > 40 else ''}" for d, n in imp.items()))
        return 0
    if cmd == "code":
        return code(f, a[1:])
    if cmd == "strings":
        try:
            rx = re.compile(a[1] if len(a) > 1 else r"\w{6}", re.I)
        except re.error as e:
            print(f"Bad regular expression: {e}")
            return 2
        n = 0
        for off, s in S.strings(f):
            if rx.search(s):
                print(f"0x{off:x} {S.hide(s)[:300]}")
                n += 1
                if n >= 200:
                    print("… more than 200: make the expression narrower")
                    break
        print("" if n else "nothing found")
        return 0
    if not T.ready("rizin"):
        print("Rizin is not installed: immersa-re setup rizin")
        return 1
    import json
    st = f.stat()
    cache = Path(os.environ.get("IMMERSA_RE_CACHE") or tempfile.gettempdir()) / f"re-{f.name}-{st.st_size}-{int(st.st_mtime)}.json"
    info = {**S.info(f), "traces": S.marks(f)}
    with tempfile.TemporaryDirectory(prefix="immersa-re-") as w:
        work = Path(w)
        if cmd == "decompile":
            if not (T.ready("ghidra") and T.ready("jdk")):
                print("Ghidra is not installed: immersa-re setup ghidra")
                return 1
            try:
                want = [int(x.replace("fn_", ""), 16) for x in a[1:21]]
            except ValueError:
                print("Addresses look like 0x401000")
                return 2
            for k, v in N.ghidra(f, want, work, 900).items():
                print(f"// 0x{k:x}\n{v}\n")
            return 0
        try:
            rz = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rz = N.rizin(f, work)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(rz), encoding="utf-8")
    res = N.classify(rz, f, info)
    rows = [(u["name"], x) for u in res["units"] for x in u["functions"]]
    if cmd == "functions":
        rx = re.compile(a[1] if len(a) > 1 else "", re.I)
        rows = [(u, x) for u, x in rows if rx.search(x["name"]) or rx.search(u) or any(rx.search(s) for s in [*x["strings"], *x["api"]])]
        print(f"{res['stats']['functions']} functions; shown: the most important ones of every part\n" + "\n".join(f"0x{x['addr']:x} {x['name']}  [{u}] {x['size']} B, callers {x['callers']}  {'; '.join(x['strings'][:2])}" for u, x in rows[:250]))
        return 0
    key = a[1] if len(a) > 1 else ""
    hit = [(u, x) for u, x in rows if x["name"] == key or f"0x{x['addr']:x}" == key.lower() or f"fn_{x['addr']:x}" == key.lower()]
    for u, x in hit[:3]:
        print(f"{x['name']} at 0x{x['addr']:x}, part: {u}, {x['size']} bytes, called {x['callers']} times\ncalls: {', '.join(x['calls']) or '-'}\nsystem: {', '.join(x['api']) or '-'}\ntexts: {'; '.join(x['strings']) or '-'}")
        print("called by: " + (", ".join(y["name"] for _, y in rows if x["name"] in y["calls"])[:1500] or "- (not among the important functions)"))
    if not hit:
        print("Not among the important functions. Try: immersa-re decompile " + a[0] + " " + (key or "0x..."))
    return 0 if hit else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError, ValueError) as e:
        print(f"immersa-re: {e}")
        sys.exit(1)
