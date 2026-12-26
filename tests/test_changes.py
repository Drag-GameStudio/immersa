"""Changing a compiled program (services/agent/rev/change.py, pack.py, machine.py, helpers/py_patch.py). The compilers themselves and real programs are checked by tests/real_changes.py in CI."""
import asyncio
import hashlib
import io
import json
import marshal
import os
import re
import struct
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_compiled import APP, Folder, pyinstaller  # noqa: E402

from services.agent import app as A  # noqa: E402
from services.agent import runner as RN  # noqa: E402
from services.agent.rev import build as B  # noqa: E402
from services.agent.rev import change as C  # noqa: E402
from services.agent.rev import claude as RC  # noqa: E402
from services.agent.rev import machine as M  # noqa: E402
from services.agent.rev import pack as P  # noqa: E402
from services.agent.rev import tools as T  # noqa: E402
from services.agent.rev import unpack as U  # noqa: E402

HERE = f"python3{sys.version_info[1]}"  # the byte code of the running Python: no download is needed


def with_python(test):
    """The running Python stands for the interpreter the program was built with."""
    tool = {**T.TOOLS.get(HERE, {"title": "p", "version": "1", "mb": 1, "check": "x"})}
    return mock.patch.multiple(T, TOOLS={**T.TOOLS, HERE: tool}, missing=lambda n=None: [], path=lambda n: Path(sys.executable))(test)


class Program(Folder):
    """A PyInstaller program taken apart, ready to be changed."""

    MAIN = "from app import net\ndef hello(who, n=2):\n    return ('hi ' + who) * n\nif __name__ == '__main__':\n    print(hello('x'))\n"

    def setUp(self):
        super().setUp()
        self.prog = self.root / "Weather"
        self.write("Weather/weather.exe", pyinstaller(APP, {"main": self.MAIN}))
        self.write("Weather/data/readme.txt", "text")
        self.proj = self.root / "project"
        self.proj.mkdir()
        U.write_python(U.pyinstaller((self.prog / "weather.exe").read_bytes()), self.proj / "recovered/weather")
        (self.proj / "recovered/facts.json").write_text(json.dumps({"main": "weather.exe", "size": 10, "where": {"weather": {"binary": "weather.exe", "how": "python"}}}))

    def change(self, rel, a, b):
        C.edit(self.proj, "recovered/" + rel, self.prog)
        f = self.proj / "changes" / rel
        s = f.read_text(encoding="utf-8")
        self.assertIn(a, s)
        f.write_text(s.replace(a, b, 1), encoding="utf-8")

    def build(self):
        return C.build(self.prog, self.proj)

    def module(self, name, script=False):
        _v, s, m = P.pyinstaller_code((self.proj / "build/Weather/weather.exe").read_bytes())
        return marshal.loads((s if script else m)[name])


class Building(Program):
    HELLO = 'def hello(who, n):\n    ...'

    def hello(self):
        s = (self.proj / "recovered/weather/main.py").read_text(encoding="utf-8")
        return next(x for x in s.split("\n\n") if "def hello" in x).rstrip()

    @with_python
    def test_a_changed_copy_is_built_and_the_original_stays(self):
        before = {f: f.read_bytes() for f in self.prog.rglob("*") if f.is_file()}
        self.change("weather/main.py", self.hello(), "def hello(who, n):\n    return who.upper() * n")
        self.assertFalse(C.state(self.proj)["fresh"])
        r = self.build()
        self.assertEqual((r["ok"], r["errors"]), (True, []), r)
        self.assertEqual(before, {f: f.read_bytes() for f in self.prog.rglob("*") if f.is_file()})
        self.assertEqual((self.proj / "build/Weather/data/readme.txt").read_text(), "text")
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch.dict(sys.modules, {"app": mock.Mock(), "app.net": mock.Mock()}):
            exec(self.module("main", True), {"__name__": "__main__"})  # noqa: S102 - our own code; the default value n=2 is the original one
        self.assertEqual(out.getvalue(), "XX\n")
        self.assertTrue(C.state(self.proj)["fresh"])
        self.assertIn("build/", (self.proj / ".gitignore").read_text())

    @with_python
    def test_an_error_leaves_the_last_good_copy(self):
        self.change("weather/main.py", self.hello(), "def hello(who, n):\n    return who")
        self.assertTrue(self.build()["ok"])
        good = (self.proj / "build/Weather/weather.exe").read_bytes()
        f = self.proj / "changes/weather/main.py"
        f.write_text(f.read_text(encoding="utf-8").replace("return who", "return (who"), encoding="utf-8")
        r = self.build()
        self.assertFalse(r["ok"])
        self.assertRegex(r["errors"][0], r"changes/weather/main\.py\(\d+\)")
        self.assertEqual(good, (self.proj / "build/Weather/weather.exe").read_bytes())
        s = C.state(self.proj)
        self.assertEqual((s["built"], s["fresh"]), (True, False))
        self.assertIn("NOT BUILT", C.report(r))

    @with_python
    def test_what_cannot_be_changed_is_said(self):
        for a, b, text in ((self.hello(), "def hello(who, m):\n    return who", "arguments of an existing"), (self.hello(), "async def hello(who, n):\n    return who", "not “async def”"),
                           (self.hello(), "def hello(who, n):\n    ...\n\nprint('x')", "only functions, classes")):
            self.change("weather/main.py", a, b)
            r = self.build()
            self.assertIn(text, " ".join(r["errors"]))
            self.assertTrue(C.undo(self.proj, "weather/main.py"))

    @with_python
    def test_new_functions_methods_and_imports(self):
        s = (self.proj / "recovered/weather/app/store.py").read_text(encoding="utf-8")
        self.change("weather/app/store.py", "class Store:", "import textwrap\nLIMIT = 7\n\n\ndef short(t):\n    return textwrap.shorten(t, LIMIT)\n\n\nclass Extra(dict):\n    pass\n\n\nclass Store:\n    def twice(self, x):\n        return self.__two(x)\n\n    def __two(self, x):\n        return short(x) * 2\n")
        r = self.build()
        self.assertEqual(r["errors"], [], s)
        g = {"__name__": "app.store"}
        exec(self.module("app.store"), g)  # noqa: S102
        self.assertEqual((g["Store"]().twice("abc"), g["LIMIT"], g["Extra"]()), ("abcabc", 7, {}))
        self.assertNotIn("__immersa_add", g)
        self.assertTrue(g["Store"].save)

    def test_nothing_changed_and_wrong_places(self):
        with self.assertRaisesRegex(C.ChangeError, "Nothing is changed"):
            self.build()
        C.edit(self.proj, "recovered/weather/main.py", self.prog)  # copied, but the same
        self.assertEqual(C.files(self.proj), [])
        self.write("project/changes/other/x.py", "x")
        with self.assertRaisesRegex(C.ChangeError, "no program part"):
            self.build()
        for bad in ("../../etc/passwd", "recovered/../../x", "", "recovered/weather/none.py"):
            with self.assertRaises(C.ChangeError):
                C.edit(self.proj, bad, self.prog)
        self.assertFalse(C.undo(self.proj, "../recovered/facts.json"))
        self.assertTrue((self.proj / "recovered/facts.json").exists())

    def test_an_old_analysis_says_what_to_do(self):
        (self.proj / "recovered/facts.json").write_text("{}")
        with self.assertRaisesRegex(C.ChangeError, "Take apart again"):
            C.facts(self.proj)

    @with_python
    def test_a_running_copy_is_not_half_replaced(self):
        self.change("weather/main.py", self.hello(), "def hello(who, n):\n    return who")
        self.assertTrue(self.build()["ok"])
        real = os.replace

        def busy(a, b):
            if str(b).endswith(".old"):
                raise PermissionError("in use")
            return real(a, b)
        with mock.patch.object(C.os, "replace", busy), self.assertRaisesRegex(C.ChangeError, "running now"):
            self.build()
        self.assertTrue((self.proj / "build/Weather/weather.exe").exists())
        self.assertFalse((self.proj / "build/.part").exists())

    def test_starting_reports_a_crash(self):
        d = self.proj / "build/Weather"
        d.mkdir(parents=True)
        for code, ok in ((0, True), (3, False)):
            name = "run.bat" if sys.platform == "win32" else "run"
            (d / name).write_text(f"@echo off\r\necho said this\r\nexit {code}\r\n" if sys.platform == "win32" else f"#!/bin/sh\necho said this\nexit {code}\n")
            os.chmod(d / name, 0o755)
            (self.proj / "recovered/build.json").write_text(json.dumps({"ok": True, "folder": str(d), "main": name, "print": "x"}))
            r = C.start(self.proj, 10)
            self.assertEqual(r["ok"], ok, r)
            self.assertIn("said this", r["text"])
        (self.proj / "recovered/build.json").unlink()
        with self.assertRaisesRegex(C.ChangeError, "not built"):
            C.start(self.proj)


    def test_a_program_that_needs_administrator_rights(self):
        d = self.proj / "build/Weather"
        d.mkdir(parents=True)
        (d / "run").write_text("x")
        (self.proj / "recovered/build.json").write_text(json.dumps({"ok": True, "folder": str(d), "main": "run", "print": "x"}))
        e = OSError("needs elevation")
        e.winerror = 740
        asked = []
        with mock.patch.object(C.subprocess, "Popen", side_effect=e), mock.patch.object(C, "_as_admin", lambda *a: asked.append(a) or {"ok": True, "text": "running"}):
            self.assertTrue(C.start(self.proj, 3)["ok"])
        self.assertEqual(asked, [(d / "run", "", d, 3)])
        e.winerror = 5
        with mock.patch.object(C.subprocess, "Popen", side_effect=e), mock.patch.object(C, "_as_admin", side_effect=AssertionError):
            self.assertFalse(C.start(self.proj, 3)["ok"])

    if sys.platform == "win32":  # the CI machine works as administrator: Windows does not ask there
        def test_windows_starts_it_with_administrator_rights(self):
            cmd = os.environ["COMSPEC"]
            self.assertIn("code 3", C._as_admin(cmd, "/c exit 3", self.root, 30)["text"])
            self.assertTrue(C._as_admin(cmd, "/c exit 0", self.root, 30)["ok"])
            self.assertIn("is running", C._as_admin(cmd, "/c ping -n 6 127.0.0.1", os.environ["SYSTEMROOT"], 1)["text"])
            self.assertFalse(C._as_admin(self.root / "none.exe", "", self.root, 1)["ok"])


class Packing(Folder):
    def test_pyinstaller_keeps_everything_else(self):
        data = pyinstaller(APP, {"main": "x = 1"})
        _v, s, m = P.pyinstaller_code(data)
        new = marshal.dumps(compile("y = 2" * 1, "net.py", "exec"))
        out = P.pyinstaller(data, {}, {"app.net": new})
        _v, s2, m2 = P.pyinstaller_code(out)
        self.assertEqual(s, s2)
        self.assertEqual({**m, "app.net": new}, m2)
        self.assertEqual(U.pyinstaller(out)["files"], ["python3.dll"])
        with self.assertRaisesRegex(P.PackError, "nothing"):
            P.pyinstaller(data, {}, {"nothing": b"x"})

    def test_asar_changed_new_and_same_files(self):
        def h(b):
            return {"algorithm": "SHA256", "hash": hashlib.sha256(b).hexdigest(), "blockSize": 4194304, "blocks": [hashlib.sha256(b).hexdigest()]}
        body = {"main.js": b"old", "lib/a.bin": bytes(range(256)), "z.js": b"last"}
        tree, data = {"files": {"lib": {"files": {}}, "native.node": {"size": 3, "unpacked": True}}}, b""
        for n, b in body.items():
            d = tree["files"]["lib"]["files"] if "/" in n else tree["files"]
            d[n.split("/")[-1]] = {"offset": str(len(data)), "size": len(b), "integrity": h(b)}
            data += b
        j = json.dumps(tree).encode()
        pad = -len(j) % 4
        a = self.write("a.asar", struct.pack("<IIII", 4, 8 + len(j) + pad, 4 + len(j) + pad, len(j)) + j + b"\0" * pad + data)
        b = self.root / "b.asar"
        old, new = P.asar(a, b, {"main.js": "новый код".encode(), "add/n.js": b"1"})
        self.assertEqual(old, hashlib.sha256(j).hexdigest())
        files, base = U.asar_files(b)
        raw = b.read_bytes()
        got = {n: raw[base + o:base + o + s] for n, (o, s) in files.items()}
        self.assertEqual(got, {**body, "main.js": "новый код".encode(), "add/n.js": b"1"})
        self.assertEqual(P.asar_same(a, b, {"main.js"}), 2)
        t, _b, r = P._tree(b)
        self.assertEqual(new, hashlib.sha256(r).hexdigest())
        self.assertEqual(t["files"]["main.js"]["integrity"], h("новый код".encode()))
        self.assertTrue(t["files"]["native.node"]["unpacked"])
        with self.assertRaisesRegex(P.PackError, "outside the archive"):
            P.asar(a, b, {"native.node": b"x"})

    def bundle(self):
        files = {"app.dll": b"A" * 100, "app.deps.json": b"{}", "lib/x.dll": b"X" * 50}
        head = b"MZ" + b"\0" * 62 + b"\0" * 8 + P.MARK
        out, rows = bytearray(head), []
        for n, b in files.items():
            rows.append((n, len(out), len(b)))
            out += b
        struct.pack_into("<q", out, 64, len(out))
        out += struct.pack("<IIi", 6, 0, len(rows)) + b"\x02id" + b"\0" * 40
        for n, o, s in rows:
            out += struct.pack("<qqq", o, s, 0) + b"\x01" + bytes([len(n)]) + n.encode()
        return bytes(out), files

    def test_one_file_programs(self):
        data, files = self.bundle()
        out = P.bundle(data, {"app.dll": b"NEW" * 500})
        self.assertEqual({n: P.bundle_read(out, n) for n in P.bundle_files(out)}, {**files, "app.dll": b"NEW" * 500})
        self.assertEqual(out[72:300], data[72:300])
        for bad in (b"MZ" + b"\0" * 200, data[:100], data[:64] + struct.pack("<q", 1 << 40) + data[72:]):
            with self.assertRaises(P.PackError):
                P.bundle(bad, {"app.dll": b""})
        with self.assertRaisesRegex(P.PackError, "none.dll"):
            P.bundle(data, {"none.dll": b""})

    def test_a_signed_jar_loses_its_signature(self):
        a, b = self.root / "a.jar", self.root / "b.jar"
        with zipfile.ZipFile(a, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nMain-Class: x.Y\r\n\r\nName: x/Y.class\r\nSHA-256-Digest: abc\r\n\r\n")
            z.writestr("META-INF/ME.SF", "s")
            z.writestr("META-INF/ME.RSA", "r")
            z.writestr("x/Y.class", "old")
            z.writestr("x/Z.class", "same")
        n, signed = P.jar(a, b, {"x/Y.class": b"new", "x/N.class": b"n"})
        with zipfile.ZipFile(b) as z:
            self.assertEqual((sorted(z.namelist()), n, signed), (["META-INF/MANIFEST.MF", "x/N.class", "x/Y.class", "x/Z.class"], 1, True))
            self.assertNotIn(b"Digest", z.read("META-INF/MANIFEST.MF"))
            self.assertIn(b"Main-Class: x.Y", z.read("META-INF/MANIFEST.MF"))


class Machine(Folder):
    def pe(self, code=b"\x90" * 64, data=b""):
        """A small 64-bit Windows program: .text at 0x1000, .rdata at 0x2000."""
        code, data = code.ljust(0x200, b"\xcc"), data.ljust(0x200, b"\0")
        h = bytearray(0x400)
        h[:2] = b"MZ"
        struct.pack_into("<I", h, 0x3C, 0x80)
        struct.pack_into("<4sHHIIIHH", h, 0x80, b"PE\0\0", 0x8664, 2, 0, 0, 0, 240, 0x22)
        struct.pack_into("<HBBIIIIIQIIHHHHHHIIIIHHQQQQII", h, 0x98, 0x20B, 14, 0, 0x200, 0x200, 0, 0x1000, 0x1000, 0x140000000, 0x1000, 0x200, 6, 0, 0, 0, 6, 0, 0, 0x3000, 0x400, 0, 3, 0x160, 0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
        struct.pack_into("<8sIIIIIIHHI", h, 0x188, b".text", 0x200, 0x1000, 0x200, 0x400, 0, 0, 0, 0, 0x60000020)
        struct.pack_into("<8sIIIIIIHHI", h, 0x1B0, b".rdata", 0x200, 0x2000, 0x200, 0x600, 0, 0, 0, 0, 0x40000040)
        return bytes(h) + code + data

    def run_(self, data, spec, **k):
        return M.patch(data, k.get("traces", []), json.dumps(spec), {}, lambda a: 0, self.root)

    def test_texts_and_bytes(self):
        lea = b"\x48\x8d\x0d" + struct.pack("<i", 0x2001 - 0x1007)
        data = self.pe(lea, b"\0Hello\0" + "Привет".encode("utf-16-le") + b"\0\0")
        out, r = self.run_(data, {"texts": [{"old": "Hello", "new": "Bye"}, {"old": "Привет", "new": "Пока"}], "bytes": [{"at": "0x140001010", "old": "cc cc", "new": "90 90"}]})
        self.assertIn(b"\0Bye\0\0\0", out)
        self.assertIn("Пока".encode("utf-16-le") + b"\0\0", out)
        self.assertEqual(out[0x410:0x412], b"\x90\x90")
        self.assertEqual(len(out), len(data))
        # a longer text gets a new place, and the instruction leads to it
        out, r = self.run_(data, {"texts": [{"old": "Hello", "new": "A much longer text"}]})
        import pefile
        pe = pefile.PE(data=out)
        self.assertEqual(pe.sections[-1].Name.rstrip(b"\0"), b".imcode")
        at = 0x1007 + struct.unpack_from("<i", out, 0x403)[0]
        self.assertEqual(pe.get_string_at_rva(at), b"A much longer text")
        self.assertTrue(pe.verify_checksum())

    def test_mistakes_are_refused(self):
        data = self.pe(b"\x90", b"\0twice\0twice\0lonely\0")
        for spec, text in (({"texts": [{"old": "none", "new": "x"}]}, "was not found"), ({"texts": [{"old": "twice", "new": "x"}]}, "2 times"), ({"texts": [{"old": "lonely", "new": "longer than it"}]}, "at most 6"),
                           ({"bytes": [{"at": "0x140001000", "old": "ff", "new": "90"}]}, "the program has 90"), ({"bytes": [{"at": "0x140001000", "old": "90", "new": "90 90"}]}, "same length"),
                           ({"bytes": [{"at": "0x1", "old": "90", "new": "90"}]}, "not in the file"), ({"bytes": [{"at": "x"}]}, "needs"), ({"other": 1}, "native.json")):
            with self.assertRaisesRegex(M.MachineError, text):
                self.run_(data, spec)
        with self.assertRaisesRegex(M.MachineError, "Go or Rust"):
            self.run_(data, {"texts": [{"old": "lonely", "new": "longer than it"}]}, traces=["Go"])
        with self.assertRaises(M.MachineError):
            M.patch(b"not a program", [], "{}", {}, lambda a: 0, self.root)
        with self.assertRaisesRegex(M.MachineError, "no function is replaced"):
            M.patch(data, [], "", {"patch.c": "int f(void) { return 1; }"}, lambda a: 0, self.root)

    def test_go_and_rust_texts_keep_their_length(self):
        out, _ = self.run_(self.pe(b"\x90", b"xxhello worldxx"), {"texts": [{"old": "hello world", "new": "bye"}]}, traces=["Go"])
        self.assertIn(b"xxbye        xx", out)

    def test_the_signature_goes(self):
        data = bytearray(self.pe(b"\x90", b"\0text\0"))
        struct.pack_into("<II", data, 0x98 + 112 + 32, len(data), 16)
        out, r = self.run_(bytes(data) + b"SIGNATURE1234567", {"texts": [{"old": "text", "new": "new"}]})
        self.assertNotIn(b"SIGNATURE", out)
        self.assertTrue(any("signature" in x for x in r["warnings"]))


class WithClaude(Folder):
    def project(self):
        self.write("prog/w.exe", b"MZ")
        self.write("p/x", "")
        return {"id": "p1", "title": "W", "kind": "cli", "workDir": str(self.root / "p"), "board": {"cards": []}, "meta": {"readonly": True, "compiled": {"program": str(self.root / "prog")}}}

    def test_he_may_write_in_changes_only(self):
        self.assertEqual([t for t in RC.CHANGE_TOOLS if t not in RC.TOOLS], ["Edit(./changes/**)", "Edit(./port/**)"])
        p = self.project()
        self.assertEqual(A.mode(p), "change")
        seen = []

        def popen(args, **k):
            seen.append((args, k["env"]))
            raise OSError("no claude here")

        async def none(*a, **k):
            return None
        with mock.patch.object(RN.subprocess, "Popen", popen), mock.patch.object(RN, "activity", none), mock.patch.object(RN, "lean_args", lambda *a: []), mock.patch.object(RN, "LOGS", self.root), self.assertRaises(RN.ClaudeError):
            asyncio.run(RN.run_claude(RN.Run("p1", "approve", "t"), p, "hi", "change", session=False))
        args, env = seen[0]
        allowed = args[args.index("--allowedTools") + 1].split(",")
        self.assertIn("Edit(./changes/**)", allowed)
        self.assertFalse({"Bash", "Edit", "Write", "MultiEdit", "PowerShell"} & set(allowed))
        self.assertEqual(args[args.index("--permission-mode") + 1], "default")
        self.assertNotIn("bypassPermissions", args)
        self.assertEqual(env["IMMERSA_PROJECT"], p["workDir"])

    def test_the_tools_for_writing_are_really_there(self):
        # the right alone is not enough: Claude Code offers only the tools named in --tools
        with mock.patch.object(RN, "probe_flags", lambda exe: {"--tools"}):
            a = RN.lean_args("change", RC.CHANGE_TOOLS, "claude")
            self.assertTrue({"Write", "Edit", "Read", "Bash"} <= set(a[a.index("--tools") + 1].split(",")))
            a = RN.lean_args("read", RC.TOOLS, "claude")
            self.assertFalse({"Write", "Edit"} & set(a[a.index("--tools") + 1].split(",")))

    def test_the_purpose_is_told_and_the_limits_stay(self):
        p = self.project()
        t = RC.rules(p)
        self.assertTrue(t.startswith(RC.PURPOSE))
        for w in ("research and learning", "not commercially", "limits named below stay the same", "licence check, activation or copy protection"):
            self.assertIn(w, t)
        from services.agent import prompts
        self.assertIn(RC.PURPOSE, prompts.access_line(p))  # so it reaches the chat, the plans and the analysis

    def test_the_rules_say_how_and_what_not(self):
        t = RC.rules(self.project())
        for w in ("ONLY in changes/", "immersa-re build", "licence check", "CHECK THESE", "Do not add hidden functions", "Never start the program"):
            self.assertIn(w, t)

    def after(self, builds, state, button=False):
        """after_change with prepared results of the builds. -> (messages, prompts for Claude)"""
        said, asked, left = [], [], list(builds)
        base = {"ok": True, "folder": "x", "main": "w.exe", "print": "P", "seconds": 1, "same": 5, **{k: [] for k in C.KEYS}}

        async def msg(pid, role, text, *a, **k):
            said.append((role, text))

        async def none(*a, **k):
            return None

        async def claude(run, p, prompt, edits, **k):
            asked.append((prompt, edits))
            return "ok"

        def build(*a, **k):
            e = left.pop(0)
            return {**base, "ok": not e, "errors": e}
        with mock.patch.multiple(A, message=msg, commit=none, activity=none, publish=none, run_claude=claude), mock.patch.object(C, "build", build), mock.patch.object(C, "state", lambda r: state), mock.patch.object(C, "told", lambda *a: None):
            asyncio.run(A.after_change(A.Run(pid="p1", kind="chat", title="t"), self.project(), "make it blue", button))
        return said, asked

    CHANGED = {"files": ["w/a.cs"], "fresh": False, "built": False, "last": None}

    def test_immersa_builds_by_itself(self):
        said, asked = self.after([[]], self.CHANGED)
        self.assertEqual((len(asked), said[-1][0]), (0, "assistant"))
        self.assertIn("Built in", said[-1][1])

    def test_errors_go_back_to_claude(self):
        said, asked = self.after([["a.cs(3): CS1002: ; expected"], []], self.CHANGED)
        self.assertEqual((len(asked), asked[0][1]), (1, "change"))
        self.assertIn("a.cs(3): CS1002", asked[0][0])
        self.assertIn("Built in", said[-1][1])

    def test_it_gives_up_honestly(self):
        said, asked = self.after([["x"], ["x"], ["x"]], self.CHANGED)
        self.assertEqual((len(asked), said[-1][0]), (2, "system"))
        self.assertIn("NOT BUILT", said[-1][1])

    def test_nothing_to_build(self):
        self.assertEqual(self.after([], {"files": [], "fresh": False, "built": False, "last": None}), ([], []))
        done = {"files": ["a"], "fresh": True, "built": True, "last": {"print": "P", "told": "P"}}
        self.assertEqual(self.after([], done), ([], []))


class Wiring(unittest.TestCase):
    def test_starting_is_for_the_pc_only(self):
        s = (ROOT / "services/gateway/app.py").read_text(encoding="utf-8")
        i = s.index("async def program_action")
        self.assertIn("is_local(request)", s[i:i + 500])
        self.assertIn('"rebuild"', s)

    def test_restored_code_is_not_published(self):
        s = (ROOT / "services/vcs/app.py").read_text(encoding="utf-8")
        i = s.index("async def github_action")
        self.assertLess(s.index("not published on GitHub", i), s.index("await fn(p, b)", i))

    def test_the_page_has_the_buttons(self):
        s = (ROOT / "web-src/src/pc/worlds.jsx").read_text(encoding="utf-8")
        self.assertIn("<ProgramChanges", s)
        self.assertIn("C.runTask('rebuild')", s)

    def test_the_helpers_are_in_the_windows_program(self):
        self.assertIn("helpers", (ROOT / "packaging/immersa.spec").read_text(encoding="utf-8"))
        for f in ("NetPatch.cs", "JavaPatch.java", "py_patch.py"):
            self.assertTrue((C.HELPERS / f).is_file())

    def test_the_command_says_what_is_wrong(self):
        def run(*a, **env):
            return subprocess.run([sys.executable, str(ROOT / "tools/immersa_re.py"), *a], capture_output=True, text=True, encoding="utf-8", env={**{k: v for k, v in os.environ.items() if not k.startswith("IMMERSA_PRO")}, **env})
        r = run("build")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no compiled program", r.stdout)
        self.assertIn("immersa-re", run("help").stdout)
        r = run("changes", IMMERSA_PROGRAM=str(ROOT), IMMERSA_PROJECT=str(ROOT / "tests" / "samples"))
        self.assertIn("Nothing is changed", r.stdout)

    def test_reference_assemblies(self):
        from services.agent.rev import scan as S
        for text, want in ((b".NETCoreApp,Version=v8.0", ("core", "8.0")), (b".NETFramework,Version=v4.7.2", ("framework", "4.7")), (b"", ("framework", "4.0")), (b".NETStandard,Version=v2.0", ("standard", "2.0"))):
            self.assertEqual(S.net_target(b"\0" + text + b"\0"), want)
        with mock.patch.object(Path, "read_bytes", lambda s: b".NETCoreApp,Version=v12.0"):
            self.assertTrue(all(r in T.TOOLS for r in C.net_refs(Path("x"))))

    def test_the_analysis_remembers_where_things_came_from(self):
        self.assertTrue(re.search(r'facts\["where"\]', Path(B.__file__).read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
