"""Changes real programs and runs them. Not a unit test: it downloads compilers and builds the programs.

    python tests/real_changes.py [name...]       CI runs it on Windows and Linux (job "real changes")

Every case: a program is built from source and run; it is taken apart from its compiled file alone; the restored code is changed the way Claude does it;
the changed copy is built and run. Exactly the expected lines may differ, the original must stay untouched, and wrong changes must be refused with a clear message."""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-real-"))
from services.agent.rev import build as B  # noqa: E402
from services.agent.rev import change as C  # noqa: E402
from services.agent.rev import machine as M  # noqa: E402
from services.agent.rev import native as N  # noqa: E402
from services.agent.rev import tools as T  # noqa: E402

SAMPLES = ROOT / "tests" / "samples"
WIN = sys.platform == "win32"
GH = "https://github.com/"


def sh(*cmd, cwd=None, ok=True) -> str:
    env = {**os.environ, "DOTNET_ROOT": str(T.folder("dotnet")), "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if ok and p.returncode:
        raise RuntimeError(f"{Path(str(cmd[0])).name} ended with {p.returncode}: {(p.stdout + p.stderr)[-1500:]}")
    return p.stdout + (p.stderr if not ok else "")


def snapshot(d: Path) -> dict:
    return {str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest() for f in d.rglob("*") if f.is_file()}


class Case:
    """prog: the folder of the program; run(folder) starts it and returns what it printed."""

    def __init__(self, name: str, home: Path):
        self.name, self.prog, self.proj = name, home / name / "Program Files" / name, home / name / "project"
        self.work = home / name / "work"
        for d in (self.prog, self.proj, self.work):
            d.mkdir(parents=True)
        self.bad: list[str] = []

    def analyze(self, deep=False):
        self.before = snapshot(self.prog)
        self.first = self.run(self.prog)
        f = B.analyze(self.prog, self.proj, say=lambda *_: None, deep=deep)
        if f["notes"]:
            print("   notes:", f["notes"])
        return f

    def reset(self):
        shutil.rmtree(self.proj / "changes", ignore_errors=True)

    def put(self, rel: str, *reps, new: str | None = None):
        """Changes a restored file: pairs (old text, new text); or writes a new one."""
        f = self.proj / "changes" / rel
        if new is not None:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(new, encoding="utf-8")
            return
        for x in C.edit(self.proj, "recovered/" + rel, self.prog):
            f = self.proj / x
        s = f.read_text(encoding="utf-8")
        for a, b in reps:
            if a not in s:
                self.bad.append(f"the restored {rel} has no “{a}”")
            s = s.replace(a, b, 1)
        f.write_text(s, encoding="utf-8")

    def expect(self, what: str, changes: dict, keep=False):
        """Builds, runs and compares: {old line: new line}; every other line must stay."""
        t = time.time()
        r = C.build(self.prog, self.proj)
        if not r["ok"]:
            self.bad.append(f"{what}: not built: {r['errors'][:4]}")
            self.reset()
            return r
        out = self.run(Path(r["folder"]))
        want = [x for x in (changes.get(x, x) for x in self.first.splitlines()) if x is not None]
        if out.splitlines() != want:
            self.bad.append(f"{what}: printed {out.splitlines()}, expected {want}")
        print(f"   {what}: {len(r['changed'])} changed, {len(r['added'])} new, {r['same']} the same, {time.time() - t:.0f} s" + (f", doubts: {r['doubts']}" if r["doubts"] else ""), flush=True)
        if not keep:
            self.reset()
        return r

    def refuse(self, what: str, text: str):
        """A wrong change: no new copy, a message with this text; the last good copy stays."""
        good = snapshot(self.proj / "build") if (self.proj / "build").exists() else {}
        try:
            r = C.build(self.prog, self.proj)
            got = " | ".join(r["errors"])
        except C.ChangeError as e:
            got = str(e)
        if text.lower() not in got.lower():
            self.bad.append(f"{what}: expected “{text}”, got “{got[:300]}”")
        elif (snapshot(self.proj / "build") if (self.proj / "build").exists() else {}) != good:
            self.bad.append(f"{what}: the last good copy was changed")
        else:
            print(f"   {what}: refused: {got[:150]}", flush=True)
        self.reset()

    def end(self) -> list[str]:
        if snapshot(self.prog) != self.before:
            self.bad.append("THE ORIGINAL PROGRAM WAS CHANGED")
        return self.bad


# ---------------- .NET ----------------
def _csc(out: Path, refs: list[Path], *src, exe=True):
    sh(T.path("dotnet"), T.path("roslyn"), "-noconfig", "-nologo", "-unsafe", "-optimize", "-langversion:latest", "-nowarn:CS8632,CS0649,CS1701", "-target:" + ("exe" if exe else "library"), f"-out:{out}", *(f"-r:{f}" for r in refs for f in r.glob("*.dll") if "EnterpriseServices." not in f.name), *src)


def _net_changes(c: Case, top: str, framework: bool):
    f = c.analyze()
    if ".NET" not in f["tech"]:
        c.bad.append(f"technology: {f['tech']}")
    cart = f"{top}/Shop/Cart.cs"
    c.put(cart, ('return Title + ":"', 'return "NEW " + Title + ":"'), (">= 4", ">= 3"), ('"big"', '"huge"'))
    c.expect("three methods", {"Cart:c1:big/0": "NEW Cart:c1:huge/0"})
    c.put(cart, ("pre + ", 'pre + "*" + '), ("return s + count", "return s * 2 + count"), ("i.Price * rate", "i.Price * rate * 2m"))
    c.expect("iterator, async, lambda", {"total 13.75": "total 27.50", "- tea|- cup|- gum": "- *tea|- *cup|- *gum", "load 20": "load 30"})
    c.put(cart, ("private int count = 10;", 'private int count = 77;\n\tprivate string note = "n!";\n\tprivate static int made;'), ('{ "cup", 7 }', '{ "cup", 70 }'),
          ("public override string Who()\n\t{", 'public string Extra(int k, params string[] more) => note + k + more.Length + ++made;\n\tpublic int Prop { get; set; } = 5;\n\tpublic override string Who()\n\t{\n\t\tProp += 2; Func<int,int> f = q => q + Prop + count; var g = new { A = f(1), B = Helper.Mul<int>(3) };\n\t\treturn Extra(1, "a", "b") + g + Owner.Show2(this);'))
    c.put(f"{top}/Shop/Owner.cs", ("public static string Show(", 'public static string Show2(Cart c) { return "[" + c.Count + c.Extra(2) + "]"; }\n\tpublic static string Show('))
    c.put(f"{top}/Shop/Helper.cs", new='namespace Shop;\ninternal static class Helper { public static string Mul<T>(T x) where T : struct { var l = new System.Collections.Generic.List<T> { x, x }; int[] big = { 1, 2, 3, 4, 5, 6, 7, 8 }; return string.Join("-", l) + big[7] + (big.Length > 3 ? $"{x}" : ""); } }\n')
    c.expect("new fields, methods, property and class", {"load 20": "load 87", "Cart:c1:big/0": "n!121{ A = 85, B = 3-383 }[3n!202]/0", "stock 7 -1": "stock 70 -1", "secret 10 3 7": "secret 77 3 7"})
    c.put(f"{top}/Shop/Program.cs", ('"total "', '"TOTAL "'))
    c.put(f"{top}/Shop/Box.cs", ('"box("', '"BOX("'))
    c.expect("async Main and a generic class", {"total 13.75": "TOTAL 13.75", "box(4!)": "BOX(4!)"})
    for what, reps, text in (("unknown name", ('return Title + ":"', 'return Titel + ":"'), "Cart.cs("), ("wrong syntax", ("items.Add(i);", "items.Add(i)"), "; expected"), ("another return type", ("public decimal Total()", "public int Total()"), "cannot be changed"),
                             ("another base type", ("public class Cart : Base, IPrice", "public class Cart : Base"), "first line of a type")):
        c.put(cart, reps)
        c.refuse(what, text)
    c.put(f"{top}/Shop/Kind.cs", ("Small", "Tiny"))
    c.refuse("enum", "existing enum")
    c.put(f"{top}/notes.txt", new="x")
    c.refuse("a file that is not code", "only .cs files")


def net8(c: Case):
    T.install(["dotnet", "ilspy", "roslyn", "net8.0"])
    _csc(c.prog / "app.dll", [T.folder("net8.0")], SAMPLES / "Shop.cs")
    (c.prog / "app.runtimeconfig.json").write_text('{"runtimeOptions":{"tfm":"net8.0","rollForward":"Major","framework":{"name":"Microsoft.NETCore.App","version":"8.0.0"}}}')
    c.run = lambda d: sh(T.path("dotnet"), d / "app.dll")
    _net_changes(c, "app", False)


def net48(c: Case):
    """.NET Framework: started by Windows itself."""
    T.install(["dotnet", "ilspy", "roslyn", "net48"])
    src = c.work / "Shop48.cs"
    src.write_text((SAMPLES / "Shop.cs").read_text(encoding="utf-8").replace('".NETCoreApp,Version=v8.0"', '".NETFramework,Version=v4.8"').replace("where T:notnull", "").replace("where U:notnull ", "") + "\nnamespace System.Runtime.CompilerServices { internal static class IsExternalInit {} }\n", encoding="utf-8")
    _csc(c.prog / "shop.exe", [T.folder("net48"), T.folder("net48") / "Facades"], src)
    c.run = lambda d: sh(d / "shop.exe")
    _net_changes(c, "shop", True)


def onefile(c: Case):
    """A .NET program published as one file (needs the .NET SDK, which the CI machines have)."""
    p = c.work / "One"
    p.mkdir()
    shutil.copy(SAMPLES / "Shop.cs", p / "Shop.cs")
    s = (p / "Shop.cs").read_text(encoding="utf-8")
    (p / "Shop.cs").write_text("\n".join(x for x in s.splitlines() if not x.startswith("[assembly:")), encoding="utf-8")
    (p / "One.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><AllowUnsafeBlocks>true</AllowUnsafeBlocks><InvariantGlobalization>true</InvariantGlobalization><EnableCompressionInSingleFile>true</EnableCompressionInSingleFile></PropertyGroup></Project>')
    env = {k: v for k, v in os.environ.items() if k != "DOTNET_ROOT"}
    r = subprocess.run(["dotnet", "publish", "-c", "Release", "-r", "win-x64" if WIN else "linux-x64", "--self-contained", "-p:PublishSingleFile=true", "-o", str(c.work / "pub")], cwd=p, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stdout[-1500:])
    exe = "One.exe" if WIN else "One"
    shutil.copy2(c.work / "pub" / exe, c.prog / exe)
    c.run = lambda d: sh(d / exe)
    c.analyze()
    c.put("One/Shop/Cart.cs", ('return Title + ":"', 'return "NEW " + Title + ":"'))
    c.put("One/Shop/Program.cs", ('"total "', '"TOTAL "'))
    c.expect("one file", {"Cart:c1:big/0": "NEW Cart:c1:big/0", "total 13.75": "TOTAL 13.75"})


def nuget(c: Case):
    """A big program of others (Microsoft, signed, .NET Framework): one text is changed among 1900 classes."""
    urllib.request.urlretrieve("https://dist.nuget.org/win-x86-commandline/v6.11.0/nuget.exe", c.prog / "nuget.exe")
    c.run = lambda d: sh(d / "nuget.exe", "help", ok=False) if WIN else ""
    c.analyze()
    texts = next((c.proj / "recovered").rglob("*NuGetCommand.resx")).relative_to(c.proj / "recovered").as_posix()
    cs = next((c.proj / "recovered").rglob("HelpCommand.cs")).relative_to(c.proj / "recovered").as_posix()
    c.put(texts, ("<value>Available commands:</value>", "<value>Commands, listed by Immersa:</value>"))
    c.put(cs, ('return commandAttribute.CommandName + GetAltText', 'return "> " + commandAttribute.CommandName + GetAltText'))
    r = C.build(c.prog, c.proj)
    print("  ", C.report(r)[:900].replace("\n", "\n   "))
    if not r["ok"] or r["same"] < 9000:
        c.bad.append(f"not built: {r['errors'][:5]} {r['same']}")
    elif WIN:
        out = c.run(Path(r["folder"]))
        if "Commands, listed by Immersa:" not in out or "> restore" not in out or len(out.splitlines()) != len(c.first.splitlines()):
            c.bad.append("printed " + out[:600])
    if r["doubts"]:
        c.bad.append(str(r["doubts"])[:600])


# ---------------- Java ----------------
def java(c: Case):
    T.install(["jdk", "jadx"])
    bin_ = T.path("jdk").parent
    for rel in (17, 8):
        cls = c.work / f"cls{rel}"
        sh(bin_ / ("javac" + T.EXE), "--release", rel, "-Xlint:none", "-d", cls, *sorted((SAMPLES / "shop").glob("*.java")))
        (c.work / "m.txt").write_text("Main-Class: shop.Main\n")
        sh(bin_ / ("jar" + T.EXE), "cfm", c.prog / "app.jar", c.work / "m.txt", "-C", cls, ".")
        c.run = lambda d: sh(bin_ / ("java" + T.EXE), "-Xverify:all", "-jar", d / "app.jar")
        shutil.rmtree(c.proj / "recovered", ignore_errors=True)
        c.analyze()
        cart = "app/shop/Cart.java"
        c.put(cart, ("+ describe(", '+ "NEW" + describe('), ('"big"', '"huge"'), ("* 1.2d", "* 2.4d"))
        c.expect(f"Java {rel}: three methods", {"Cart:c1:big/0": "Cart:c1:NEWhuge/0", "2 5 12.0 2 -1 15": "2 5 24.0 2 -1 15"})
        c.put(cart, ("this.count = 10", "this.count = 77"), ("private int count;", 'private int count;\n    private String note = "n!";\n    private static int made;'), ('"cup", 7', '"cup", 70'),
              ("@Override // shop.Base\n    public String who() {", 'public String extra(int k, String... more) { return this.note + k + more.length + (++made); }\n    @Override\n    public String who() {\n        java.util.function.IntUnaryOperator f = q -> q + this.count; Runnable r = new Runnable() { public void run() { Cart.this.note += "R" + Cart.this.secret(); } }; r.run(); class Loc { int z = Helper.mul(4); }\n'
               '        if (made > 100) return extra(1); String x = f.applyAsInt(1) + extra(2, "a", "b") + new Loc().z + Owner.show2(this); if (x != null) return x + sw2(Kind.SMALL);\n'),
              ("public int secret()", 'private String sw2(Kind k) { switch (k) { case SMALL: return "S"; default: return "D"; } }\n    public int secret()'))
        c.put("app/shop/Owner.java", ("static String show(", 'static String show2(Cart c) { return "[" + c.extra(2) + "]"; }\n    static String show('))
        c.put("app/shop/Helper.java", new="package shop;\nfinal class Helper { static <T extends Number> int mul(T x) { return x.intValue() * 2 + java.util.stream.IntStream.range(0, 3).map(i -> i * x.intValue()).sum(); } }\n")
        c.expect(f"Java {rel}: new fields, methods, classes", {"Cart:c1:big/0": "78n!R8022120[n!R80202]S/0", "stock 7 -1": "stock 70 -1", "secret 13": "secret 80", "run110": "run177", "2 5 12.0 2 -1 15": "2 5 12.0 2 -1 82"})
        for what, reps, text in (("unknown name", ("+ describe(", "+ descrbe("), "Cart.java("), ("another return type", ("public double total()", "public int total()"), "cannot be changed"), ("wrong syntax", ("return this.born;", "return this.born"), "expected")):
            c.put(cart, reps)
            c.refuse(f"Java {rel}: {what}", text)
        if rel == 17:  # here jadx restores a line wrongly: that must be noticed
            c.put("app/shop/Main.java", ('"secret "', '"SECRET "'))
            r = C.build(c.prog, c.proj)
            if not any("shop.Main.main" in x and "Only in the original" in x for x in r["doubts"]):
                c.bad.append(f"a mistake of the decompiler was not noticed: {r['doubts']}")
            else:
                print("   a mistake of the decompiler was noticed:", r["doubts"][0][:160])
            c.reset()
        if snapshot(c.prog) != c.before:
            c.bad.append("THE ORIGINAL PROGRAM WAS CHANGED")


# ---------------- Python ----------------
def python(c: Case):
    venv = c.work / "venv"
    sh(sys.executable, "-m", "venv", venv)
    py = venv / ("Scripts/python.exe" if WIN else "bin/python")
    sh(py, "-m", "pip", "install", "-q", "pyinstaller")
    shutil.copytree(SAMPLES / "pyshop", c.work / "src")
    exe = "pyshop.exe" if WIN else "pyshop"
    for mode in ("--onefile", "--onedir"):
        sh(py, "-m", "PyInstaller", "-y", "--log-level", "ERROR", mode, "--name", "pyshop", "main.py", cwd=c.work / "src")
        shutil.rmtree(c.prog)
        if mode == "--onefile":
            c.prog.mkdir()
            shutil.copy2(c.work / "src" / "dist" / exe, c.prog / exe)
        else:
            shutil.copytree(c.work / "src" / "dist" / "pyshop", c.prog, symlinks=False)
        c.run = lambda d: sh(d / exe)
        shutil.rmtree(c.proj / "recovered", ignore_errors=True)
        c.analyze()
        cart = "pyshop/shop/cart.py"
        body = "    def total(self):\n"
        c.put(cart, ("import math\n", "import math\nimport textwrap\n") if "import math\n" in (c.proj / "recovered" / cart).read_text(encoding="utf-8") else ("\nclass ", "\nimport textwrap\n\nclass "))
        s = (c.proj / "changes" / cart).read_text(encoding="utf-8")
        a = s.index(body) + len(body)
        z = s.index("\n    def ", a) if "\n    def " in s[a:] else len(s)
        s = s[:a] + '        return round(sum(p * self._Cart__rate for _, p in self.items), 2) + bonus(self) + self.more()\n' + s[z:]
        s += "\n\ndef bonus(cart):\n    return len(textwrap.dedent('  ' + cart.title))\n"
        s = s.replace("class Cart(", "LIMIT = 9\n\n\nclass Cart(", 1) if "class Cart(" in s else s.replace("class Cart:", "LIMIT = 9\n\n\nclass Cart:", 1)
        s = s.replace(body, "    def more(self):\n        return 1000 + len(self.__dict__) + self.__priv()\n\n    def __priv(self):\n        return 5\n\n" + body, 1)
        (c.proj / "changes" / cart).write_text(s, encoding="utf-8")
        c.expect(f"{mode}: a method, a constant, an import, new functions and methods", {"total 13.75": "total 1023.75", "limit 4": "limit 9"})
        main = "pyshop/main.py"
        s = (c.proj / "recovered" / main).read_text(encoding="utf-8")
        a = s.index("def greet(name):\n") + len("def greet(name):\n")
        z = s.index("\ndef ", a) if "\ndef " in s[a:] else len(s)
        c.put(main, new=s[:a] + "    return shout('hi ' + name)\n" + s[z:] + "\n\ndef shout(t):\n    return t.upper() + '!'\n")
        c.expect(f"{mode}: the start script", {"hello bob": "HI BOB!"})
        c.put(cart, ("def total(self):\n", "def total(self, x):\n        return x\n    def unused(self):\n"))
        c.refuse("other arguments", "arguments of an existing function")
        c.put(cart, ("def total(self):\n", "def total(self):\n        return (\n"))
        c.refuse("wrong syntax", "cart.py(")
        c.put("pyshop/shop/new.py", new="x = 1\n")
        c.refuse("a new module", "cannot be added")
        if snapshot(c.prog) != c.before:
            c.bad.append("THE ORIGINAL PROGRAM WAS CHANGED")


# ---------------- Electron ----------------
def electronapp(c: Case):
    """A small app in a real Electron: it is started, prints and closes itself."""
    ver, os_ = "33.4.11", "win32" if WIN else "linux"
    z = c.work / "e.zip"
    urllib.request.urlretrieve(f"{GH}electron/electron/releases/download/v{ver}/electron-v{ver}-{os_}-x64.zip", z)
    with zipfile.ZipFile(z) as f:
        f.extractall(c.prog)
    exe = "electron.exe" if WIN else "electron"
    (c.prog / exe).chmod(0o755)
    if not WIN:
        for x in ("chrome_crashpad_handler", "chrome-sandbox"):
            (c.prog / x).chmod(0o755)
    (c.prog / "resources" / "default_app.asar").unlink()
    src = c.work / "app"
    (src / "lib").mkdir(parents=True)
    (src / "package.json").write_text('{"name": "notes", "version": "1.0.0", "main": "main.js"}')
    (src / "main.js").write_text("const { app } = require('electron');\nconst greet = require('./lib/greet');\napp.whenReady().then(() => { console.log(greet('bob')); console.log('files', require('fs').readdirSync(__dirname).length); app.quit(); });\n")
    (src / "lib" / "greet.js").write_text("module.exports = name => 'hello ' + name;\n")
    npx = shutil.which("npx")
    sh(npx, "--yes", "@electron/asar@3", "pack", src, c.prog / "resources" / "app.asar")
    start = [] if WIN else ["xvfb-run", "-a"]
    c.run = lambda d: "\n".join(x for x in sh(*start, d / exe, "--no-sandbox", "--disable-gpu").splitlines() if x.startswith(("hello", "HELLO", "files")))
    c.analyze()
    if len(c.first.splitlines()) != 2:
        raise RuntimeError(f"the sample does not run here: {c.first}")
    c.put("app/lib/greet.js", ("'hello ' + name", "require('./loud')('hello ' + name)"))
    c.put("app/lib/loud.js", new="module.exports = t => t.toUpperCase() + '!';\n")
    c.expect("a changed and a new file", {"hello bob": "HELLO BOB!"})
    c.put("app/lib/greet.js", ("'hello ' + name", "('hello ' + name"))
    c.refuse("wrong syntax", "greet.js(")
    c.put("app/package.json", ('"main"', "main"))
    c.refuse("wrong JSON", "package.json")


def electron(c: Case):
    """A real Electron program (draw.io). It has no window here, so the changed archive is checked by reading it back."""
    z = c.work / "e.zip"
    urllib.request.urlretrieve(GH + "jgraph/drawio-desktop/releases/download/v33.0.9/draw.io-33.0.9-windows.zip", z)
    with zipfile.ZipFile(z) as f:
        f.extractall(c.prog)
    c.run = lambda d: ""
    c.analyze()
    js = next(f for f in (c.proj / "recovered" / "app").rglob("electron.js"))
    rel = js.relative_to(c.proj / "recovered").as_posix()
    c.put(rel, new="// changed by the test\n" + js.read_text(encoding="utf-8"))
    c.put("app/immersa.js", new="module.exports = 1;\n")
    r = C.build(c.prog, c.proj)
    print("  ", C.report(r)[:500].replace("\n", "\n   "))
    if not r["ok"]:
        c.bad.append(str(r["errors"]))
        return
    from services.agent.rev import unpack as U
    a, base = U.asar_files(Path(r["folder"]) / "resources" / "app.asar")
    raw = (Path(r["folder"]) / "resources" / "app.asar").read_bytes()
    at, size = a[rel.split("/", 1)[1]]
    if not raw[base + at:base + at + size].startswith(b"// changed by the test") or "immersa.js" not in a:
        c.bad.append("the archive does not hold the change")
    if WIN:  # it checks the archive at the start and closes at once when the checksum is wrong
        x = C.start(c.proj, 15)
        subprocess.run(["taskkill", "/F", "/T", "/IM", "draw.io.exe"], capture_output=True)
        print("   started:", x["text"][:200])
        if not x["ok"]:
            c.bad.append("the changed program does not start: " + x["text"][:500])
        time.sleep(3)
    if shutil.which("node"):
        c.reset()
        c.put(rel, new="function ( {\n" + js.read_text(encoding="utf-8"))
        c.refuse("wrong syntax", "SyntaxError")


# ---------------- machine code ----------------
def native(c: Case):
    T.install(["zig", "rizin"])
    T.TOOLS["zigfull"] = {k: v for k, v in T.TOOLS["zig"].items() if k != "keep"}  # with the system libraries: it builds the sample
    T.install(["zigfull"])
    for target, name in ((("x86_64-windows-gnu", "calc64.exe"), ("x86-windows-gnu", "calc32.exe")) if WIN else (("-no-pie", "calc64"), ("-pie", "calcpie"), ("x86_64-linux-musl", "calcstatic"))):
        for f in c.prog.iterdir():
            f.unlink()
        sh(*(["gcc", target, "-fPIE" if target == "-pie" else "-fno-pie"] if target.startswith("-") else [T.path("zigfull"), "cc", "-target", target, "-fno-sanitize=all"]), "-O1", "-fno-inline", "-U_FORTIFY_SOURCE", "-s", SAMPLES / "calc.c", "-o", c.prog / name)
        for f in list(c.prog.iterdir()):
            if f.name != name:
                f.unlink()
        c.run = lambda d, name=name: sh(d / name, "7")
        shutil.rmtree(c.proj / "recovered", ignore_errors=True)
        c.analyze()
        top = Path(name).stem
        C.functions_of(c.prog / name, c.work / "rz")
        raw = (c.prog / name).read_bytes()
        text = M.Image(raw).addr(raw.find(b"price of"))
        price = next({"addr": x["offset"]} for x in N.rizin(c.prog / name, c.work / "rz2")["functions"] if any(q.get("to") == text for q in x.get("datarefs") or []))
        c.put(f"{top}/native.json", new='{"texts": [{"old": "price of %d is %d\\n", "new": "cost: %d = %d\\n"}, {"old": "done", "new": "everything is finished now, thank you"}]}')
        c.expect(f"{name}: texts, also a longer one", {"price of 7 is 28": "cost: 7 = 28", "done": "everything is finished now, thank you"})
        static = "static" in name  # a static program has no names of system functions left
        c.put(f"{top}/patch.c", new=f"""int puts(const char *s);
static int calls;
static const char *const word = "new price";
static int twice(int x) {{ return x * 2 + (x > 100 ? twice(x - 100) : 0); }}
static char *number(char *p, int n) {{ if (n > 9) p = number(p, n / 10); *p++ = '0' + n % 10; return p; }}
// replace 0x{price['addr']:x}
int show_price(int n) {{ calls++; char b[64]; for (int i = 0; i < 64; i++) b[i] = 0; char *p = b; for (const char *w = word; *w; w++) *p++ = *w; *p++ = ' '; *p++ = 'A' + n; *p++ = ' '; p = number(p, twice(n) * 10); *p++ = '/'; number(p, calls); {"" if static else "puts(b);"} return twice(n); }}
""")
        c.expect(f"{name}: a function written anew in C", {"price of 7 is 28": None if static else "new price H 140/1", "sum 28": "sum 14"})
        c.put(f"{top}/native.json", new='{"texts": [{"old": "no such text here", "new": "x"}]}')
        c.refuse("a text that is not there", "was not found")
        c.put(f"{top}/patch.c", new=f"// replace 0x{price['addr']:x}\nint f(int n) {{ return missing_function(n) + 1; }}\n")
        c.refuse("an unknown function", "missing_function")
        c.put(f"{top}/patch.c", new=f"// replace 0x{price['addr'] + 3:x}\nint f(int n) {{ return n; }}\n")
        c.refuse("not the start of a function", "there is no function")
        c.put(f"{top}/native.json", new=f'{{"bytes": [{{"at": "0x{price["addr"]:x}", "old": "ff ff ff", "new": "90 90 90"}}]}}')
        c.refuse("other bytes than expected", "the program has")
        if snapshot(c.prog) != c.before:
            c.bad.append("THE ORIGINAL PROGRAM WAS CHANGED")


# ---------------- Android ----------------
def android(c: Case):
    """The changed program is opened again: it cannot be started here."""
    urllib.request.urlretrieve("https://f-droid.org/F-Droid.apk", c.prog / "fdroid.apk")
    c.run = lambda d: ""
    c.analyze()
    for f in sorted((c.proj / "recovered").rglob("*.java")):
        s = f.read_text(encoding="utf-8")
        if '"F-Droid ' in s or 'return "' in s:
            rel = f.relative_to(c.proj / "recovered").as_posix()
            got = C.edit(c.proj, "recovered/" + rel, c.prog)
            sm = c.proj / got[0]
            t = sm.read_text(encoding="utf-8")
            i = t.find('const-string v')
            if i > 0:
                break
            C.undo(c.proj, got[0])
    j = t.index('"', i)
    sm.write_text(t[:j + 1] + "IMMERSA" + t[j + 1:], encoding="utf-8")
    r = C.build(c.prog, c.proj)
    print("  ", C.report(r)[:700].replace("\n", "\n   "))
    if not r["ok"]:
        c.bad.append(str(r["errors"][:4]))
        return
    apk = Path(r["folder"]) / "fdroid.apk"
    out = sh(T.path("jdk"), "-jar", T.path("apksigner"), "-a", apk, "--onlyVerify", ok=False)
    if "1 Successful" not in out and "VERIFIED" not in out.upper():
        c.bad.append("the signature is not valid: " + out[-300:])
    with zipfile.ZipFile(apk) as z:
        if not any(b"IMMERSA" in z.read(n) for n in z.namelist() if n.endswith(".dex")):
            c.bad.append("the change is not in the program")
    sm.write_text(t[:i] + "const-strin v" + t[i + 14:], encoding="utf-8")
    c.refuse("wrong smali", ".smali")


CASES = {"net8": net8, "java": java, "python": python, "native": native, "android": android, "electron": electron, **({"electronapp": electronapp} if shutil.which("npx") and (WIN or shutil.which("xvfb-run")) else {}), "nuget": nuget, **({"net48": net48} if WIN else {}), **({"onefile": onefile} if shutil.which("dotnet") else {})}


def main(names: list[str]) -> int:
    failed = 0
    with tempfile.TemporaryDirectory(prefix="immersa-change-", ignore_cleanup_errors=True) as d:
        for n in names or CASES:
            print(f"{n}:", flush=True)
            t, c = time.time(), Case(n, Path(d).resolve())
            try:
                CASES[n](c)
                bad = c.end()
            except Exception as e:  # noqa: BLE001 - the next program is still checked
                import traceback
                bad = c.bad + [f"{type(e).__name__}: {e} {traceback.format_exc().splitlines()[-4:]}"]
            for b in bad:
                print(f"   FAIL {n}: {b}"[:1800], flush=True)
            print(f"   {'failed' if bad else 'ok'}, {time.time() - t:.0f} s", flush=True)
            failed += bool(bad)
    print("OK" if not failed else f"{failed} program(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
