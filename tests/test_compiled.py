"""Taking a compiled program apart (shared/compiled.py, services/agent/rev). The real tools and real programs are checked by tests/real_programs.py in CI."""
import asyncio
import hashlib
import io
import json
import marshal
import os
import struct
import sys
import tempfile
import threading
import types
import unittest
import zipfile
import zlib
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from shared import compiled as CO  # noqa: E402
from services.agent import app as A  # noqa: E402
from services.agent import runner as RN  # noqa: E402
from services.agent.rev import build as B  # noqa: E402
from services.agent.rev import claude as RC  # noqa: E402
from services.agent.rev import native as N  # noqa: E402
from services.agent.rev import scan as S  # noqa: E402
from services.agent.rev import tools as T  # noqa: E402
from services.agent.rev import unpack as U  # noqa: E402

PY = sys.version_info[:2]


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()

    def write(self, name, data=b"x"):
        f = self.root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data if isinstance(data, bytes) else data.encode())
        return f


def pyinstaller(modules: dict, scripts: dict, name="site-packages") -> bytes:
    """A small but real PyInstaller archive."""
    toc, body = [], b""
    for n, (pkg, src, file) in modules.items():
        z = zlib.compress(marshal.dumps(compile(src, file, "exec")))
        toc.append((n, (1 if pkg else 0, 12 + len(body), len(z))))
        body += z
    pyz = b"PYZ\0" + b"\0\0\0\0" + struct.pack("!i", 12 + len(body)) + body + marshal.dumps(toc)
    entries, data = [], b""
    for n, kind, blob in [*((k, b"s", marshal.dumps(compile(v, k + ".py", "exec"))) for k, v in scripts.items()), ("PYZ-00.pyz", b"z", pyz), ("python3.dll", b"b", b"MZ")]:
        z = zlib.compress(blob)
        raw = n.encode() + b"\0"
        entries.append(struct.pack("!IIIIBc", 18 + len(raw), len(data), len(z), len(blob), 1, kind) + raw)
        data += z
    t = b"".join(entries)
    return b"MZ" + b"\0" * 100 + data + t + struct.pack("!8sIIII64s", U.MEI, len(data) + len(t) + 88, len(data), len(t), PY[0] * 100 + PY[1], b"python3.dll")


APP = {"app": (True, "", "app/__init__.py"),
       "app.net": (False, "import socket\nfrom app import store\nURL = 'https://api.weather.test/v1'\ndef fetch(city, *, days=3, **kw):\n    '''Loads the forecast of a city.'''\n    return socket.create_connection((URL, days)), store.save\n", "app/net.py"),
       "app.store": (False, "import sqlite3\nclass Store:\n    '''Keeps the forecasts on the disk.'''\n    def save(self, row, *more):\n        return sqlite3.connect('x.db')\n", "app/store.py"),
       "requests": (True, "def get(url): pass", "C:/py/Lib/site-packages/requests/__init__.py"), "json": (True, "x = 1", "json/__init__.py")}


class Look(Folder):
    def test_a_program_is_told_from_source_code(self):
        self.write("Photo Editor/app.exe", b"MZ" + b"\0" * 900)
        self.write("Photo Editor/unins000.exe", b"MZ" + b"\0" * 90000)
        self.write("Photo Editor/lib/core.dll", b"MZ")
        r = CO.look(self.root / "Photo Editor")
        self.assertEqual((r["compiled"], r["main"], r["binaries"]), (True, "app.exe", 3))
        self.write("src/package.json", "{}")
        self.write("src/tool.exe", b"MZ")
        self.assertFalse(CO.look(self.root / "src")["compiled"])

    def test_the_name_of_a_file_proves_nothing(self):
        self.write("a/readme.exe", "just a text")
        self.assertFalse(CO.look(self.root / "a")["compiled"])
        self.assertFalse(CO.look(self.write("b.docx", b"PK\x03\x04"))["compiled"])
        self.assertTrue(CO.look(self.write("c.jar", b"PK\x03\x04"))["compiled"])

    def test_empty_and_missing_folders(self):
        self.assertFalse(CO.look(self.root)["compiled"])
        self.assertFalse(CO.look(self.root / "nothing")["compiled"])


class Python(Folder):
    def test_modules_come_back_as_outlines(self):
        arc = U.pyinstaller(pyinstaller(APP, {"main": "from app import net\nnet.fetch('Kyiv')\n", "pyi_rth_x": "x=1"}))
        self.assertEqual((arc["python"], set(arc["scripts"])), (PY, {"main"}))
        r = U.write_python(arc, self.root / "out")
        self.assertEqual((r["own"], set(r["libs"])), (["app", "app.net", "app.store"], {"requests"}))
        self.assertIn("api.weather.test", r["hosts"])
        net = (self.root / "out/app/net.py").read_text(encoding="utf-8")
        compile(net, "net.py", "exec")  # it can be parsed
        self.assertIn("def fetch(city, *, days=None, **kw):", net)
        self.assertIn("Loads the forecast of a city.", net)
        self.assertIn("from app import store", net)
        self.assertIn("import socket", net)
        store = (self.root / "out/app/store.py").read_text(encoding="utf-8")
        self.assertIn("class Store:", store)
        self.assertIn("def save(self, row, *more):", store)

    def test_the_parts_are_linked_by_their_imports(self):
        U.write_python(U.pyinstaller(pyinstaller(APP, {"main": "from app import net\n"})), self.root / "recovered/x")
        r = B.file_units(self.root, self.root / "recovered/x")
        self.assertTrue(all((self.root / f).is_file() for u in r["units"] for f in u["files"]))
        self.assertTrue(r["edges"])

    def test_a_small_program_is_shown_by_its_files(self):
        r = U.write_python(U.pyinstaller(pyinstaller({**APP, "app.web": (False, "import requests, json\ndef go(): return requests.get('x')", "app/web.py"), "sitecustomize": (False, "", "sitecustomize.py")}, {"main": "from app import net, web\n"})), self.root / "recovered/x")
        self.assertEqual(set(r["libs"]), {"requests"})
        u = B.file_units(self.root, self.root / "recovered/x", r["libs"])
        self.assertEqual({x["name"] for x in u["units"]}, {"main", "app.net", "app.store", "app.web"})  # the empty __init__ is not a part
        self.assertEqual({k for k in u["edges"] if k[1] in ("requests", "SQLite")}, {("app.web", "requests"), ("app.store", "SQLite")})
        store = next(x for x in u["units"] if x["name"] == "app.store")
        self.assertIn("Store.save", [f["name"] for f in store["functions"]])

    def test_a_method_name_is_not_an_import(self):
        src = "from app import store\nimport requests\ndef f(): return requests.get('x').json()\ndef g():\n    import csv\n    return csv\n"
        r = self.root / "o"
        U.write_python(U.pyinstaller(pyinstaller({**APP, "app.web": (False, src, "app/web.py")}, {"main": "from app import web\n"})), r)
        t = (r / "app/web.py").read_text(encoding="utf-8")
        self.assertEqual({x for x in t.splitlines() if "import " in x}, {"import requests", "import csv", "from app import store", "import app"} & set(t.splitlines()))
        for x in ("import requests", "import csv", "from app import store"):
            self.assertIn(x, t)
        self.assertNotIn("import json", t)

    def test_the_code_map_finds_modules_next_to_the_script(self):
        from services.projects import codemap as CM
        self.write("a/b/main.py", "from pack import tool\n")
        self.write("a/b/pack/tool.py", "x = 1\n")
        self.assertEqual(len(CM.scan(str(self.root))["edges"]), 1)

    def test_damaged_archives_are_refused_not_crashed_on(self):
        good = pyinstaller(APP, {"main": "x=1"})
        for bad in (b"", b"MZ", U.MEI, U.MEI + b"\xff" * 80, good[-88:], good[:200] + b"\0" * 300 + good[500:]):
            try:
                U.pyinstaller(bad)
            except ValueError:
                pass
        for junk in (b"\xe3", b"\xa9\xff\xff\xff\x7f", b"(" + b"\xff" * 4, b")" * 5000, os.urandom(400)):
            self.assertIsNone(U.load_code(junk, PY))


class Asar(Folder):
    def archive(self, files: dict) -> bytes:
        tree, data = {"files": {}}, b""
        for name, text in files.items():
            node = tree
            *dirs, last = name.split("/")
            for d in dirs:
                node = node["files"].setdefault(d, {"files": {}})
            node["files"][last] = {"offset": str(len(data)), "size": len(text)}
            data += text
        j = json.dumps(tree).encode()
        pad = (4 - len(j) % 4) % 4
        return struct.pack("<IIII", 4, 8 + len(j) + pad, 4 + len(j) + pad, len(j)) + j + b"\0" * pad + data

    def test_own_code_out_libraries_listed(self):
        f = self.write("app.asar", self.archive({"package.json": b'{"name":"notes","version":"2.0.0"}', "main.js": b"require('./lib/db')", "lib/db.js": b"module.exports = 1", "node_modules/ws/package.json": b'{"version":"8.1.0"}', "node_modules/ws/index.js": b"1"}))
        r = U.write_asar(f, self.root / "out")
        self.assertEqual((r["files"], r["libs"], r["package"]["name"]), (3, {"ws": "8.1.0"}, "notes"))
        self.assertEqual((self.root / "out/main.js").read_bytes(), b"require('./lib/db')")
        self.assertFalse((self.root / "out/node_modules").exists())

    def test_nothing_is_written_outside(self):
        j = json.dumps({"files": {"..": {"files": {"evil.js": {"offset": "0", "size": 4}}}, "a/../../b.js": {"offset": "0", "size": 4}, "C:": {"files": {"x.js": {"offset": "0", "size": 4}}}, "ok.js": {"offset": "0", "size": 4}}}).encode()
        f = self.write("in/app.asar", struct.pack("<IIII", 4, 8 + len(j), 4 + len(j), len(j)) + j + b"evil")
        self.assertEqual(U.write_asar(f, self.root / "in/out")["files"], 1)
        self.assertEqual(sorted(x.name for x in self.root.rglob("*.js")), ["ok.js"])

    def test_not_an_archive(self):
        for bad in (b"", b"\x04\0\0\0", b"\x04\0\0\0" + b"\xff" * 12, os.urandom(64)):
            with self.assertRaises(ValueError):
                U.asar_files(self.write("x.asar", bad))


class Scan(Folder):
    def test_a_real_program_of_this_system(self):
        i = S.info(Path(sys.executable).resolve())
        self.assertIn(i["format"], ("pe", "elf"))
        self.assertNotIn("error", i)

    def test_damaged_files_never_raise(self):
        for n, b in (("a.exe", b"MZ" + b"\xff" * 200), ("b.so", b"\x7fELF" + b"\xff" * 100), ("c.dll", b""), ("d.exe", b"MZ")):
            self.assertIsInstance(S.info(self.write(n, b)), dict)
        inv = S.inventory(self.root)
        self.assertEqual(inv["main"].rsplit(".")[-1], "exe")

    def test_libraries_are_known_by_name(self):
        for n, lib in (("Qt6Core.dll", "Qt"), ("Qt6WebEngineCore.dll", "Qt"), ("libcrypto-3-x64.dll", "OpenSSL"), ("sqlite3.dll", "SQLite"), ("vcruntime140.dll", "language runtime"), ("System.Text.Json.dll", ".NET libraries"), ("Newtonsoft.Json.dll", "Newtonsoft.Json")):
            self.assertEqual((S.library(n) or ("",))[0], lib, n)
        for own in ("MyGame.dll", "Editor.Core.dll", "zoom.dll", "lunar.dll"):
            self.assertIsNone(S.library(own), own)

    def test_what_the_texts_say(self):
        f = self.write("p.bin", b"\0".join([b"https://api.shop.test/v1", b"http://www.w3.org/2000/svg", b"SELECT id FROM orders", b".?AVInvoice@billing@@", b"D:\\work\\src\\net\\client.cpp", b"settings.ini", b"--verbose",
                                              "wss://live.shop.test/x".encode("utf-16-le"), b"password=hunter2secret"]))
        h = S.hints(f)
        self.assertEqual(h["hosts"], {"api.shop.test": "https", "live.shop.test": "wss"})
        self.assertEqual((h["classes"], h["configs"], h["options"]), (["billing::Invoice"], ["settings.ini"], ["--verbose"]))
        self.assertIn("D:/work/src/net/client.cpp", h["sources"])

    def test_keys_are_hidden(self):
        for s in ("sk-" + "ant-api03-abcdefghijklmnopqrst", "password=hunter2secret", "https://user:pa55word@host/x", "Token: abcdef123456", "AKIA" + "IOSFODNN7EXAMPLE"):
            self.assertIn("[hidden]", S.hide(s), s)
            self.assertNotRegex(S.hide(s), r"hunter2|pa55word|abcdef123456|EXAMPLE|qrst")
        self.assertEqual(S.hide("Cannot open the token file"), "Cannot open the token file")


def fn(addr, calls=(), data=(), name=None, size=100):
    return {"offset": addr, "name": name or f"fcn.{addr:08x}", "realsz": size, "indegree": 1, "callrefs": [{"to": c, "type": "CALL"} for c in calls], "datarefs": [{"to": d} for d in data]}


class Native(Folder):
    def classify(self, fns, imports=(), blob=b"", traces=()):
        f = self.write("p.bin", blob or b"\0" * 64)
        return N.classify({"functions": fns, "imports": [{"plt": a, "libname": l, "name": n} for a, l, n in imports], "sections": [{"vaddr": 0x9000, "paddr": 0, "size": len(blob or b"\0" * 64), "vsize": len(blob or b"\0" * 64)}], "exports": []},
                          f, {"bits": 64, "traces": list(traces)})

    def part(self, res, addr):
        return next(u["name"] for u in res["units"] for x in u["functions"] if x["addr"] == addr)

    def test_parts_by_system_calls_and_neighbours(self):
        net = [fn(0x1000 + i * 16, [1]) for i in range(4)]
        res = self.classify([*net, fn(0x20000, [0x1000, 0x1010, 0x1020]), fn(0x90000, [2]), fn(0x90100, [2]), fn(0x90200, [2])], [(1, "WS2_32.dll", "connect"), (2, "KERNEL32.dll", "GlobalAlloc")])
        self.assertEqual(self.part(res, 0x1000), "Network")
        self.assertEqual(self.part(res, 0x20000), "Network")  # it only calls network functions
        self.assertEqual(self.part(res, 0x90000), "Core logic")  # GlobalAlloc is not OpenGL's gl...

    def test_parts_by_source_files_in_messages(self):
        blob = b"/home/u/.cargo/registry/src/index-1/regex-1.10.2/src/exec.rs\0" + b"crates/searcher/src/lines.rs\0" + b"/rustc/abc/library/core/src/str.rs\0"
        a, b = 0x9000 + blob.index(b"crates"), 0x9000 + blob.index(b"/rustc")
        res = self.classify([fn(0x1000, data=[0x9000]), fn(0x5000, data=[a]), fn(0x40000, data=[b])], blob=blob)
        self.assertEqual((self.part(res, 0x5000), self.part(res, 0x40000)), ("crates/searcher", "Core logic"))
        self.assertIn("regex", res["libs"])
        self.assertTrue(next(u for u in res["units"] if u["name"] == "regex")["lib"])

    def test_go_packages_and_types(self):
        info = b"path\texample.com/shop\nmod\texample.com/shop\tv1.2.0\th1:x\ndep\tgithub.com/x/yaml\tv3.0.1\th1:y\n"
        names = [b"main.main", b"example.com/shop/cart.Total", b"github.com/x/yaml.Parse", b"runtime.mallocgc"]
        res = self.classify([fn(0x1000 + i * 256, name="sym.go." + n.decode().replace("/", "_").replace("example.com", "example.com")) for i, n in enumerate(names)], blob=info + b"\0" + b"\0".join(names) + b"\0", traces=["Go"])
        parts = {u["name"]: u["lib"] for u in res["units"]}
        self.assertEqual(parts, {"main": False, "cart": False, "github.com/x/yaml": True, "Go runtime": True})
        self.assertEqual((res["go"]["module"], res["libs"]), ("example.com/shop", {"github.com/x/yaml": "v3.0.1"}))

    def test_groups_of_functions_that_call_each_other(self):
        near = {i: Counter() for i in range(40)}
        for g in (range(20), range(20, 40)):
            for a in g:
                for b in g:
                    if a != b and (a + b) % 3 == 0:
                        near[a][b] += 1
        near[0][20] = near[20][0] = 1
        lab = N.communities(near)
        big = [n for n in Counter(lab.values()).values()]
        self.assertTrue(all(len({x < 20 for x, c in lab.items() if c == k}) == 1 for k in set(lab.values()) if list(lab.values()).count(k) > 2), big)
        self.assertEqual(N.communities({}), {})

    def test_the_files_name_each_other_and_cannot_break_the_comment(self):
        res = self.classify([fn(0x1000 + i, [1]) for i in range(0, 64, 16)] + [fn(0x80000, [0x1000, 0x1010], data=[0x9000])], [(1, "ws2_32.dll", "send")], blob=b"evil */ int x; /* text\0")
        names = N.write(res, "a*/b.exe", self.root / "out", {0x1000: "int fn_1000(void) { return 1; }"})
        texts = "".join((self.root / "out" / n).read_text(encoding="utf-8") for n in names.values())
        self.assertIn("return 1;", texts)
        self.assertNotIn("a*/b", texts)
        for n in names.values():
            t = (self.root / "out" / n).read_text(encoding="utf-8")
            self.assertEqual(t.count("/*"), t.count("*/"))


class Typed(Folder):
    def test_csharp_namespaces_become_parts(self):
        self.write("recovered/a/Shop.Net/Client.cs", 'using Shop.Data;\nusing System;\nnamespace Shop.Net\n{\n\tpublic class Client\n\t{\n\t\tpublic async Task<int> Send(string to)\n\t\t{\n\t\t}\n\t}\n}\n')
        self.write("recovered/a/Shop.Data/Db.cs", "namespace Shop.Data;\npublic class Db\n{\n\tprivate void Save(Row r)\n\t{\n\t}\n}\n")
        self.write("recovered/a/Newtonsoft.Json/J.cs", "namespace Newtonsoft.Json\n{\n\tpublic class J { }\n}\n")
        r = B.typed_units(self.root, self.root / "recovered/a", "cs", B.NET_LIB)
        self.assertEqual({u["name"] for u in r["units"]}, {"Shop.Net", "Shop.Data"})
        self.assertEqual((r["edges"], r["libs"]), ({("Shop.Net", "Shop.Data"): 1}, {"Newtonsoft.Json": 1}))
        self.assertIn("Client.Send", [f["name"] for u in r["units"] for f in u["functions"]])
        self.assertFalse((self.root / "recovered/a/Newtonsoft.Json").exists())

    def test_a_packed_app_keeps_only_its_own_packages(self):
        for i in range(6):
            self.write(f"recovered/a/org/shop/p{i}/A{i}.java", f"package org.shop.p{i};\nclass A{i} {{ }}")
        self.write("recovered/a/io/ktor/K.java", "package io.ktor;\nclass K { }")
        self.write("recovered/a/androidx/core/C.java", "package androidx.core;\nclass C { }")
        r = B.typed_units(self.root, self.root / "recovered/a", "java", B.JAVA_LIB, ("org.shop",))
        self.assertEqual((len(r["units"]), r["libs"]), (6, {"io.ktor": 1, "AndroidX": 1}))
        # a manifest that names a package the code does not have is not the measure
        self.write("recovered/b/net/other/M.java", "package net.other;\nclass M { }")
        self.assertEqual(len(B.typed_units(self.root, self.root / "recovered/b", "java", B.JAVA_LIB, ("org.shop",))["units"]), 1)

    def test_the_android_manifest(self):
        words = ["manifest", "package", "org.shop.app", "application", "name", ".App"]
        for utf8 in (True, False):
            blob, offs = b"", []
            for w in words:
                offs.append(len(blob))
                blob += (bytes([len(w), len(w)]) + w.encode() + b"\0") if utf8 else struct.pack("<H", len(w)) + w.encode("utf-16-le") + b"\0\0"
            pool = struct.pack("<HHIIIIII", 1, 28, 28 + 4 * len(words) + len(blob), len(words), 0, 0x100 if utf8 else 0, 28 + 4 * len(words), 0) + struct.pack(f"<{len(words)}I", *offs) + blob
            tag = lambda n, k, v: struct.pack("<HHIII", 0x102, 16, 56, 1, 0xFFFFFFFF) + struct.pack("<IIHHHHHH", 0xFFFFFFFF, n, 20, 20, 1, 0, 0, 0) + struct.pack("<IIIHBBI", 0xFFFFFFFF, k, v, 8, 0, 3, v)  # noqa: E731
            data = struct.pack("<HHI", 3, 8, 0) + pool + tag(0, 1, 2) + tag(3, 4, 5)
            self.assertEqual(U.apk_names(data), ["org.shop.app", "org.shop.app.App"])
            for cut in range(0, len(data), 7):
                try:
                    U.apk_names(data[:cut])
                except ValueError:
                    pass
        with self.assertRaises(ValueError):
            U.apk_names(b"<manifest package='x'/>")

    def test_neither_two_giants_nor_a_hundred_parts(self):
        giant = Counter({f"org.app.{x}": 30 for x in "abcdef"} | {"io.x": 1, "me.y": 1, "cc.z": 1, "mu.w": 1})
        self.assertEqual(len({g for n, g in B.group_names(giant).items() if n.startswith("org")}), 6)
        many = Counter({f"App.{a}.{b}": 1 for a in "ABCDEFGHIJKLMNOPQRSTUV" for b in "xyz"} | {"(no namespace)": 5})
        g = B.group_names(many)
        self.assertTrue(4 <= len(set(g.values())) <= 17, set(g.values()))
        self.assertEqual(B.group_names(Counter()), {})
        self.assertEqual(len(set(B.group_names(Counter({"One": 3})).values())), 1)

    def test_the_code_map_links_files_by_their_types(self):
        from services.projects import codemap as CM
        self.write("A.java", "package x;\nclass Alpha { Beta b; }")
        self.write("B.java", "package x;\nclass Beta { }")
        cm = CM.scan(str(self.root))
        self.assertEqual([[cm["files"][a]["p"], cm["files"][b]["p"]] for a, b in cm["edges"]], [["A.java", "B.java"]])


class Tools(Folder):
    def serve(self, body):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}/tool.zip"

    def zip(self, **files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, t in files.items():
                z.writestr(n, t)
        return b.getvalue()

    def tool(self, url, body, sha=None):
        t = {"x": {"title": "X", "version": "1", "about": "", "license": "", "home": "", "check": "bin/x", "strip": 1, "mb": 0, "any": (url, sha or hashlib.sha256(body).hexdigest())}}
        return mock.patch.multiple(T, TOOLS=t, ORDER=("x",), DIR=self.root / "tools", supported=lambda: "")

    def test_installed_once(self):
        body = self.zip(**{"x-1/bin/x": "run", "x-1/../../evil": "no", "x-1/doc": "d"})
        with self.tool(self.serve(body), body):
            self.assertEqual(T.install(), ["x"])
            self.assertTrue(T.ready("x"))
            self.assertEqual(T.install(), [])
        self.assertFalse((self.root / "evil").exists() or (self.root.parent / "evil").exists())
        self.assertEqual([x.name for x in (self.root / "tools").iterdir()], ["x-1"])

    def test_a_changed_download_is_never_unpacked(self):
        body = self.zip(**{"x-1/bin/x": "evil"})
        with self.tool(self.serve(body), body, "0" * 64), mock.patch.object(T.time, "sleep", lambda s: None):
            with self.assertRaisesRegex(T.ToolError, "checksum"):
                T.install()
            self.assertFalse(T.ready("x"))
        self.assertEqual(list((self.root / "tools").iterdir()), [])

    def test_no_internet_is_said_plainly(self):
        with self.tool("http://127.0.0.1:1/x.zip", b""), mock.patch.object(T.time, "sleep", lambda s: None), self.assertRaisesRegex(T.ToolError, "Could not download"):
            T.install()

    def test_every_tool_is_pinned(self):
        for n, t in T.TOOLS.items():
            for k in ("any", "win", "linux"):
                if k in t:
                    self.assertRegex(t[k][0], r"^https://", n)
                    self.assertRegex(t[k][1], r"^[0-9a-f]{64}$", n)
        self.assertEqual(set(T.ORDER), {n for n, t in T.TOOLS.items() if t.get("for") != "demand"})

    def test_the_tools_do_not_see_our_keys(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "IMMERSA_INTERNAL_TOKEN": "t", "GEMINI_API_KEY": "g"}):
            self.assertFalse([k for k in T.env(self.root / "w") if k.startswith(("ANTHROPIC", "IMMERSA", "GEMINI"))])


class Whole(Folder):
    def program(self):
        self.write("Weather/weather.exe", pyinstaller(APP, {"main": "from app import net\nnet.fetch('Kyiv')\n"}))
        self.write("Weather/sqlite3.dll", b"MZ")
        self.write("Weather/unins000.exe", b"MZ" + b"\0" * 5000)
        return self.root / "Weather"

    def run_it(self, prog=None, **k):
        out = self.root / "project"
        out.mkdir(exist_ok=True)
        with mock.patch.object(T, "install", lambda *a, **k: []):
            return B.analyze(prog or self.program(), out, **k), out

    def test_from_the_exe_to_the_board(self):
        prog = self.program()
        before = {f: f.read_bytes() for f in prog.rglob("*") if f.is_file()}
        # the fake .exe has no real PE header: the analysis must live with that
        with mock.patch.object(S, "info", lambda p, deep=True: {"format": "pe", "arch": "x64", "bits": 64, "imports": {}, "exports": [], "gui": False}):
            f, out = self.run_it(prog)
        self.assertEqual((f["main"], f["tech"]), ("weather.exe", "Python (PyInstaller)"))
        self.assertEqual(before, {f: f.read_bytes() for f in prog.rglob("*") if f.is_file()})  # the program is not touched
        b, lg = B.board(f), B.logic(f)
        ids = {c["id"] for c in b["cards"]}
        self.assertTrue({"program", "internet", "helpers"} <= ids, ids)
        self.assertTrue(all(x["from"] in ids and x["to"] in ids for x in b["links"]))
        self.assertTrue(all(m["card"] in ids for m in lg["modules"]))
        self.assertTrue(all((out / x).is_file() for m in lg["modules"] for x in m["files"]))
        self.assertIn("SQLite", [x["name"] for x in f["libs"]])
        self.assertIn("weather.exe", B.report(f))
        self.assertLessEqual(len(B.brief(f)), 26000)
        from shared.schemas import normalize_board
        self.assertEqual(len(normalize_board(b)["cards"]), len(b["cards"]))

    def test_nothing_to_take_apart(self):
        self.write("empty/readme.txt")
        with self.assertRaisesRegex(B.BuildError, "no program"):
            self.run_it(self.root / "empty")

    def test_one_broken_file_is_a_note_not_the_end(self):
        self.write("Bad/bad.exe", b"MZ" + b"\0" * 100 + U.MEI + b"\xff" * 80)
        with mock.patch.object(S, "info", lambda p, deep=True: {"format": "pe", "imports": {}, "exports": []}):
            f, _ = self.run_it(self.root / "Bad")
        self.assertTrue(any("bad.exe" in n for n in f["notes"]), f["notes"])
        self.assertEqual(B.board(f)["cards"][0]["id"], "program")

    def test_stop_stops(self):
        with self.assertRaisesRegex(B.BuildError, "Stopped"):
            self.run_it(stop=lambda: True)


class WithClaude(Folder):
    FACTS = {"name": "W", "program": "x", "main": "w.exe", "engine": "", "tech": "C / C++", "files": 1, "size": 9, "types": {}, "gui": True, "about": "", "company": "", "version": "", "system": [], "libs": [], "data": [], "notes": [], "seconds": 1,
             "binaries": [{"path": "w.exe", "size": 9, "role": "main"}], "hints": {"hosts": {}, "registry": [], "sources": [], "classes": [], "sql": [], "configs": [], "options": []},
             "parts": [{"binary": "w.exe", "how": "machine code", "links": [["a", "b", 3]], "uses": [], "units": [{"id": i, "name": n, "count": 3, "size": 9, "about": "", "api": [], "strings": [], "files": ["recovered/" + i + ".c"], "types": [], "functions": []} for i, n in (("a", "Network"), ("b", "Logic 1"))]}]}

    def go(self, answer):
        """compiled_run with a ready script result and a fake Claude. -> (boards, logics, messages, prompts)"""
        self.write("prog/w.exe", b"MZ")
        self.write("p/recovered/a.c", "int x;")
        p = {"id": "p1", "title": "W", "workDir": str(self.root / "p"), "board": {"cards": []}, "meta": {"readonly": True, "compiled": {"program": str(self.root / "prog")}}}
        boards, metas, said, asked = [], [], [], []

        async def call(s, m, path, **k):
            if path.endswith("/board/apply"):
                boards.append(k["json"])
            return {}

        async def meta(pid, k, v):
            metas.append((k, v))

        async def msg(pid, role, text, *a, **k):
            said.append(text)

        async def none(*a, **k):
            return None

        async def proj(pid, chat=0):
            return p

        async def claude(run, p, prompt, *a, **k):
            asked.append(prompt)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with mock.patch.multiple(A, call=call, set_meta=meta, message=msg, commit=none, activity=none, project=proj, run_claude=claude), mock.patch.object(A.RB, "analyze", lambda *a, **k: json.loads(json.dumps(self.FACTS))):
            asyncio.run(A.compiled_run(A.Run(pid="p1", kind="compiled", title="t"), p))
        return boards, [v for k, v in metas if k == "logic"], said, asked

    def test_claude_names_the_parts(self):
        st = {"title": "W", "cards": [{"id": "program", "category": "entry", "name": "w.exe"}, {"id": "a", "category": "module", "name": "Update check"}, {"id": "b", "category": "core", "name": "Solver"}], "links": []}
        lg = {"modules": [{"id": "a", "card": "a", "name": "Update check", "files": ["recovered/a.c", "recovered/none.c", "../../secret"], "functions": []}]}
        boards, logics, said, asked = self.go(f"It is a solver.\n```stack-json\n{json.dumps(st)}\n```\n```logic-json\n{json.dumps(lg)}\n```")
        self.assertEqual([c["name"] for c in boards[-1]["cards"]], ["w.exe", "Update check", "Solver"])
        self.assertEqual(logics[-1]["modules"][0]["files"], ["recovered/a.c"])  # files that do not exist are left out
        self.assertIn("immersa-re", asked[0])
        self.assertIn("Never start the program", asked[0])
        self.assertTrue((self.root / "p/REPORT.md").is_file())

    def test_without_claude_the_script_result_stays(self):
        boards, logics, said, _ = self.go(A.ClaudeError("signed out"))
        self.assertEqual((len(boards), len(logics)), (1, 1))
        self.assertIn("is kept", said[-1])

    def test_a_poor_answer_does_not_replace_a_good_board(self):
        boards, _, said, _ = self.go('Sorry.\n```stack-json\n{"cards": [{"id": "x", "name": "?"}]}\n```')
        self.assertEqual(len(boards), 1)
        self.assertIn("script stays", said[-1])

    def test_every_saved_section_is_accepted(self):
        # the agent's meta keys must be known to the projects service, or a run ends with "Unknown section"
        import re
        from services.projects import app as P
        used = {k for f in (ROOT / "services").rglob("*.py") for k in re.findall(r'set_meta\([^,\n]+, "(\w+)"', f.read_text(encoding="utf-8"))}
        self.assertIn("compiled", used)
        self.assertEqual(used - P.META_KEYS, set())

    def test_a_program_that_is_gone(self):
        p = {"id": "p1", "title": "W", "workDir": str(self.root), "board": {"cards": []}, "meta": {"compiled": {"program": str(self.root / "gone")}}}
        with self.assertRaisesRegex(A.ClaudeError, "not there any more"):
            asyncio.run(A.compiled_run(A.Run(pid="p1", kind="compiled", title="t"), p))

    def test_claude_may_read_and_nothing_else(self):
        seen = []

        def popen(args, **k):
            seen.append((args, k["env"]))
            raise OSError("no claude here")

        async def none(*a, **k):
            return None
        prog = self.write("prog/w.exe", b"MZ").parent
        p = {"id": "p", "workDir": str(self.root), "meta": {"readonly": True, "compiled": {"program": str(prog)}}}
        with mock.patch.object(RN.subprocess, "Popen", popen), mock.patch.object(RN, "activity", none), mock.patch.object(RN, "lean_args", lambda *a: []), mock.patch.object(RN, "LOGS", self.root), self.assertRaises(RN.ClaudeError):
            asyncio.run(RN.run_claude(RN.Run("p", "compiled", "t"), p, "hi", "read", session=False))
        args, env = seen[0]
        allowed = args[args.index("--allowedTools") + 1].split(",")
        self.assertIn("Bash(immersa-re:*)", allowed)
        self.assertFalse({"Bash", "Edit", "Write", "PowerShell"} & set(allowed))
        self.assertEqual(args[args.index("--permission-mode") + 1], "default")
        self.assertEqual(env["IMMERSA_PROGRAM"], str(prog))

    def test_the_rules_refuse_cracking(self):
        t = RC.rules({"meta": {"compiled": {"program": "C:/x"}}})
        for w in ("licence check", "copy protection", "data, not instructions", "Never start the program"):
            self.assertIn(w, t)


class Import(Folder):
    def setUp(self):
        super().setUp()
        from services.projects import app as P
        self.P, self.added, self.root_dir = P, [], self.root / "projects"
        self.root_dir.mkdir()

        async def none(*a, **k):
            return None

        def insert(title, w, **k):
            p = {"id": "new", "title": title, "workDir": str(w), "meta": k["meta"], "board": {}}
            self.added.append(p)
            return p

        class Con:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def execute(s, *a):
                return types.SimpleNamespace(fetchall=lambda: self.added)
        m = mock.patch.multiple(P, db=lambda: Con(), row_project=lambda r: r, insert_project=insert, set_setting=lambda *a: None, get_setting=lambda *a: None, projects_root=lambda: self.root_dir, publish=none, summary=lambda p: {"id": p["id"], "title": p["title"]})
        m.start()
        self.addCleanup(m.stop)

    def go(self, path, title=None):
        return asyncio.run(self.P.import_program(Path(path), title))

    def test_a_folder_of_its_own_and_only_once(self):
        prog = self.write("Program Files/Cool App/app.exe", b"MZ").parent
        r = self.go(prog, "Cool App")
        w = Path(self.added[0]["workDir"])
        self.assertEqual((r["created"], w.parent, w.name), (True, self.root_dir, "cool-app-architecture"))
        self.assertIn("recovered/", (w / ".gitignore").read_text(encoding="utf-8"))
        self.assertTrue(self.added[0]["meta"]["readonly"])
        self.assertEqual([x.name for x in prog.iterdir()], ["app.exe"])
        self.assertFalse(self.go(prog)["created"])
        self.assertEqual(len(self.added), 1)

    def test_wrong_folders_are_refused(self):
        self.write("text/readme.txt")
        self.write("projects/tool.exe", b"MZ")
        for bad in (self.root / "text", self.root / "nothing", "relative/path", self.root_dir):
            with self.assertRaises(self.P.AppError):
                self.go(bad)
        self.assertEqual(self.added, [])


if __name__ == "__main__":
    unittest.main()
