"""immersa-re — looks inside a compiled program. Claude uses it while he explains the program; install.ps1 uses `immersa-re setup`.

It only reads: the program is never started and never changed. The program is the one of the project (IMMERSA_PROGRAM)."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
HELP = """immersa-re — look inside the compiled program of this project (it is only read, never started).
  files [text]                    the program's files: what each one is, whose it is; [text] filters
  info <file>                     format, language, maker, libraries and system functions it uses, what it exports
  strings <file> <regex>          texts inside a file that match (case is ignored); at most 200
  functions <file> [regex]        functions of machine code: address, size, callers, texts (first call takes a minute, then it is quick)
  function <file> <name|0xaddr>   one function: who calls it, what it calls, system calls, texts
  decompile <file> <0xaddr>...    pseudo-code of functions (up to 20 addresses at once; it takes minutes, so ask for several together)
  tools                           which open-source tools are installed
  setup [name...]                 install the missing tools
<file> is a path from `files`. Restored source code is in the project folder under recovered/ : read it with your normal tools."""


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
    if cmd not in ("files", "info", "strings", "functions", "function", "decompile"):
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
