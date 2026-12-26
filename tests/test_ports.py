"""A compiled program in another language (services/agent/rev/port.py). The compilers themselves are checked by tests/real_ports.py in CI."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_compiled import Folder  # noqa: E402

from services.agent import app as A  # noqa: E402
from services.agent import runner as RN  # noqa: E402
from services.agent.rev import claude as RC  # noqa: E402
from services.agent.rev import port as PO  # noqa: E402

BODY = "int fn_{0}(void)\n\n{{\n  return {1};\n}}\n"


class Made(Folder):
    def program(self, how="native", files=None, **more):
        """A project that was taken apart. files: {path in recovered/x: text}"""
        if files is None:
            files = {"Net.c": self.unit("Net", [1, 2]), "Main.c": self.unit("Main", [3])}
        for n, t in files.items():
            self.write(f"p/recovered/x/{n}", t)
        units = [{"id": Path(n).stem.lower(), "name": Path(n).stem, "count": 2, "size": 400, "files": [f"recovered/x/{n}"], "types": [], "api": [], "about": "", "functions": [], "strings": []} for n in files]
        f = {"name": "Mouse Tool", "main": "x.exe", "program": "x", "engine": "", "tech": "C / C++", "gui": False, "files": 1, "size": 9, "types": {}, "about": "", "company": "", "version": "", "system": [], "libs": [], "data": [], "notes": [], "seconds": 1, "full": True,
             "binaries": [{"path": "x.exe", "size": 9, "role": "main"}], "hints": {"hosts": {}, "registry": [], "sources": [], "classes": [], "sql": [], "configs": [], "options": []},
             "parts": [{"binary": "x.exe", "how": "machine code", "links": [["main", "net", 3]], "uses": [], "units": units}], "where": {"x": {"binary": "x.exe", "how": how}}, **more}
        self.write("p/recovered/facts.json", json.dumps(f))
        self.root_p = self.root / "p"
        return f

    @staticmethod
    def unit(name, ids, code=True):
        return f"/* {name} */\n" + "".join(f"\n// fn_{i}  at 0x{i}, 40 bytes, called 1 times\n" + (BODY.format(i, i) if code else "//   calls: a\n") for i in ids)

    def verdicts(self, f):
        a = PO.analyze(self.root_p, f)
        return a, {x["id"]: x["verdict"] for x in a["langs"]}


class CanItBeDone(Made):
    def test_a_small_program_can_go_to_all_three(self):
        a, v = self.verdicts(self.program())
        self.assertEqual(v, {"cpp": "good", "python": "good", "rust": "good"}, a)
        self.assertEqual((a["steps"], a["size"]["sources"], a["needs_full"]), (1, 3, False))
        self.assertLess(a["cost"][0], a["cost"][1])

    def test_what_cannot_be_done_says_why(self):
        for trace, word in (("installer (NSIS)", "installer"), ("protected with VMProtect", "does not remove such protection"), ("packed with UPX", "hidden")):
            f = self.program(binaries=[{"path": "x.exe", "size": 9, "role": "main", "traces": [trace]}])
            a, v = self.verdicts(f)
            self.assertEqual(set(v.values()), {"no"}, trace)
            self.assertIn(word, a["stop"])
            self.assertEqual(a["best"], "")
        a, v = self.verdicts(self.program(main="x.sys", binaries=[{"path": "x.sys", "size": 9, "role": "main"}]))
        self.assertEqual(v["python"], "no")
        self.assertNotEqual(v["cpp"], "no")
        a, v = self.verdicts(self.program(main="x.dll", binaries=[{"path": "x.dll", "size": 9, "role": "main", "dll": True}]))
        self.assertEqual(v["python"], "no")

    def test_the_kind_of_program_changes_the_answer(self):
        _, plain = self.verdicts(self.program())
        a, game = self.verdicts(self.program(engine="Unity"))
        self.assertNotIn("good", game.values())
        self.assertIn("game", " ".join(a["notes"]))
        for x in a["langs"]:  # an answer that is not a plain yes always says why
            self.assertTrue(x["against"], x)
        self.assertIn("engine", a["langs"][0]["against"][0])
        a, v = self.verdicts(self.program(system=["hid.dll"], gui=True))
        self.assertIn("wrong command can disturb the device", " ".join(a["notes"]))
        self.assertIn("Firmware", " ".join(a["notes"]))
        self.assertTrue(any("hidapi" in h for h in next(x for x in a["langs"] if x["id"] == "python")["how"]))
        a, v = self.verdicts(self.program(how="python", files={"a.py": "def f(): ...", "a.bytecode.txt": "x"}))
        self.assertEqual(a["best"], "python")

    def test_an_estimate_before_everything_is_restored(self):
        f = self.program(full=False)
        f["parts"][0]["units"][0].update(count=3000, size=900_000)
        a, _ = self.verdicts(f)
        self.assertTrue(a["needs_full"])
        self.assertGreater(a["steps"], 40)
        self.assertGreater(a["size"]["sources"], 2999)
        self.assertIn("big", " ".join(a["notes"]))

    def test_nothing_was_taken_apart(self):
        (self.root / "e").mkdir()
        with self.assertRaisesRegex(PO.PortError, "Take apart again"):
            PO.analyze(self.root / "e")


class Steps(Made):
    def test_every_piece_is_in_one_step_and_what_is_used_comes_first(self):
        big = {"Net.c": self.unit("Net", range(100, 400)), "Main.c": self.unit("Main", range(500, 1900)), "Bare.c": self.unit("Bare", [7], code=False)}
        f = self.program(files=big)
        st = PO.steps(self.root_p, f)
        ids = [i for s in st for i in s["ids"]]
        self.assertEqual((len(ids), len(set(ids))), (1700, 1700))  # fn_7 has no code: there is nothing to carry over
        self.assertLess(next(k for k, s in enumerate(st) if "fn_100" in s["ids"]), next(k for k, s in enumerate(st) if "fn_500" in s["ids"]))
        self.assertTrue(all(s["size"] <= PO.STEP * 1.1 for s in st))
        self.assertTrue(all((self.root_p / x).is_file() for s in st for x in s["files"]))

    def test_a_begun_port_is_not_thrown_away(self):
        f = self.program()
        PO.create(self.root_p, "rust", f)
        d = PO.folder(self.root_p, "rust")
        (d / "src/main.rs").write_text("// mine", encoding="utf-8")
        st = PO.load(self.root_p, "rust")
        st["steps"][0]["status"] = "done"
        PO.save(self.root_p, "rust", st)
        self.write("p/recovered/x/New.c", self.unit("New", [9]))
        st = PO.create(self.root_p, "rust", f)
        self.assertEqual([s["status"] for s in st["steps"]], ["done", "open"])
        self.assertEqual(st["steps"][1]["ids"], ["fn_9"])
        self.assertEqual((d / "src/main.rs").read_text(encoding="utf-8"), "// mine")
        for bad in ("", "go", "../x"):
            with self.assertRaises(PO.PortError):
                PO.folder(self.root_p, bad)


class Honest(Made):
    def test_only_what_is_there_is_counted(self):
        self.program()
        PO.create(self.root_p, "cpp", PO.facts(self.root_p))
        d = PO.folder(self.root_p, "cpp")
        (d / "src/a.cpp").write_text("// from: fn_1, fn_99\nint a() { return 1; }\n// TODO: later\n", encoding="utf-8")
        (d / "out").mkdir()
        (d / "out/b.cpp").write_text("// from: fn_3\n", encoding="utf-8")  # built files do not count
        (d / "skipped.txt").write_text("# head\nfn_2 | belongs to the compiler\nfn_1 | wrong: it is there\n", encoding="utf-8")
        c = PO.coverage(self.root_p, "cpp")
        self.assertEqual((c["total"], c["done"], c["skipped"], c["missing"], c["unknown"]), (3, 1, {"fn_2": "belongs to the compiler"}, ["fn_3"], ["fn_99"]))
        self.assertEqual(c["stubs"], ["src/a.cpp:3"])
        v = PO.view(self.root_p)["cpp"]
        self.assertEqual((v["coverage"]["missing"], v["runs"], v["finished"]), (1, False, False))

    def test_marks_over_almost_no_code_are_not_believed(self):
        self.program(files={"Main.c": self.unit("Main", range(1, 200))})
        PO.create(self.root_p, "cpp", PO.facts(self.root_p))
        d, st = PO.folder(self.root_p, "cpp"), PO.load(self.root_p, "cpp")
        marks = "// from: " + ", ".join(st["steps"][0]["ids"]) + "\n"
        (d / "src/a.cpp").write_text(marks + "int a() { return 1; }\n", encoding="utf-8")
        c = PO.coverage(self.root_p, "cpp")
        self.assertEqual(c["missing"], [])
        self.assertIn("very short", PO.thin(self.root_p, "cpp", st, c))
        size = sum(x["size"] for x in st["steps"])
        (d / "src/a.cpp").write_text(marks + "int a() { return 1; }\n" * (size // 100), encoding="utf-8")
        self.assertEqual(PO.thin(self.root_p, "cpp", st, PO.coverage(self.root_p, "cpp")), "")

    def test_a_program_that_does_not_compile_is_not_started(self):
        self.program()
        PO.create(self.root_p, "cpp", PO.facts(self.root_p))
        with self.assertRaisesRegex(PO.PortError, "does not compile"):
            PO.start(self.root_p, "cpp")


class Working(Made):
    """port_run with a stand-in for Claude and for the compiler."""

    def go(self, checks, lang="python", limit=0, work=None, **facts):
        f = self.program(**facts)
        p = {"id": "p1", "title": "W", "kind": "cli", "workDir": str(self.root_p), "board": {"cards": []}, "meta": {"readonly": True, "compiled": {"program": str(self.root)}}}
        said, asked, left = [], [], list(checks)
        d = self.root_p / "port" / lang

        async def msg(pid, role, text, *a, **k):
            said.append((role, text))

        async def none(*a, **k):
            return None

        async def claude(run, p, prompt, edits, **k):
            asked.append((prompt, k))
            if work:
                work(prompt, d)
            elif "THE GROUNDWORK" in prompt:
                (d / "PORT.md").write_text("plan")
            elif "NOW: STEP" in prompt:
                (d / "app" / "a.py").write_text("# from: fn_1, fn_2, fn_3\n")
            return "said"

        def check(root, lang, **k):
            e = left.pop(0) if left else []
            r = {"ok": not e, "errors": e, "warnings": [], "tests": {"run": 1, "failed": 0}, "exe": "", "seconds": 1, "coverage": {"total": 3, "done": 3, "skipped": 0, "missing": 0}}
            st = PO.load(root, lang)
            st["check"] = r
            PO.save(root, lang, st)
            return r
        full = mock.Mock(side_effect=lambda *a, **k: {**f, "full": True})
        with mock.patch.multiple(A, message=msg, commit=none, activity=none, publish=none, run_claude=claude), mock.patch.object(PO, "check", check), mock.patch.object(A.RB, "analyze", full):
            try:
                asyncio.run(A.port_run(A.Run(pid="p1", kind="port", title="t"), p, lang, limit))
                err = ""
            except A.ClaudeError as e:
                err = str(e)
        return said, asked, err, full

    def test_from_the_plan_to_one_program(self):
        said, asked, err, full = self.go([])
        self.assertEqual(err, "")
        self.assertEqual([next(w for w in ("THE GROUNDWORK", "STEP 1", "THE END") if f"NOW: {w}" in q) for q, _ in asked], ["THE GROUNDWORK", "STEP 1", "THE END"])
        self.assertTrue(PO.load(self.root_p, "python")["finished"])
        full.assert_not_called()
        for q, k in asked:
            self.assertIn("Edit(./port/python/**)", k["tools"])
            self.assertFalse({"Bash", "Edit", "Write"} & set(k["tools"]))
            for w in ("licence checks, activation and copy protection", "firmware updates", "never set it over a stub"):
                self.assertIn(w, q)

    def test_everything_is_restored_first(self):
        _s, _a, err, full = self.go([], full=False)
        self.assertEqual(err, "")
        self.assertTrue(full.call_args.kwargs["full"])

    def test_errors_are_repaired_or_told(self):
        _s, asked, err, _ = self.go([[], ["app/a.py(1): error"], []])
        self.assertEqual((err, sum("has errors" in q for q, _ in asked)), ("", 1))

    def test_a_step_that_stays_broken_stops_the_work(self):
        _s, asked, err, _ = self.go([["x: error"]] * 9)
        self.assertIn("does not work yet", err)
        self.assertIn("Go on", err)
        st = PO.load(self.root_p, "python")
        self.assertEqual((st["steps"][0]["status"], st["finished"]), ("errors", False))

    def test_what_was_forgotten_is_asked_for_once_more(self):
        def work(prompt, d):
            if "THE GROUNDWORK" in prompt:
                (d / "PORT.md").write_text("plan")
            elif "NOW: STEP" in prompt:
                (d / "app/a.py").write_text("# from: fn_1\n")
        _s, asked, err, _ = self.go([], work=work)
        self.assertEqual((err, len(asked)), ("", 4))
        self.assertIn("what is still missing: fn_2, fn_3", asked[2][0])
        self.assertIn("Still missing: fn_2, fn_3", asked[3][0])

    def test_a_part_of_the_steps(self):
        files = {"Net.c": self.unit("Net", range(100, 1700)), "Main.c": self.unit("Main", range(2000, 3600))}
        said, asked, err, _ = self.go([], limit=1, files=files)
        self.assertEqual((err, sum(s["status"] == "done" for s in PO.load(self.root_p, "python")["steps"])), ("", 1))
        self.assertIn("Go on", said[-1][1])

    def test_no_plan_no_work(self):
        _s, asked, err, _ = self.go([], work=lambda *a: None)
        self.assertIn("PORT.md", err)
        self.assertEqual(len(asked), 1)

    def test_impossible_costs_nothing(self):
        _s, asked, err, _ = self.go([], binaries=[{"path": "x.exe", "size": 9, "role": "main", "traces": ["protected with Themida"]}])
        self.assertEqual(asked, [])
        self.assertIn("does not remove such protection", err)
        _s, asked, err, _ = self.go([], lang="python", main="x.dll", binaries=[{"path": "x.dll", "size": 9, "role": "main", "dll": True}])
        self.assertEqual((asked, "library" in err), ([], True))

    def test_claude_gets_the_tool_for_new_files(self):
        with mock.patch.object(RN, "probe_flags", lambda exe: {"--tools"}):
            a = RN.lean_args("change", PO.tools("rust"), "claude")
        self.assertTrue({"Write", "Edit", "Bash"} <= set(a[a.index("--tools") + 1].split(",")))


class Wiring(unittest.TestCase):
    def test_the_page_shows_the_analysis_before_the_choice(self):
        s = (ROOT / "web-src/src/pc/worlds.jsx").read_text(encoding="utf-8")
        for w in ("Port to another language", "C.loadPort()", "C.runPort(lang, few && many ? 3 : 0)", "disabled={x.verdict === 'no'}"):
            self.assertIn(w, s)

    def test_the_route_of_the_port_comes_before_the_general_one(self):
        s = (ROOT / "services/gateway/app.py").read_text(encoding="utf-8")
        self.assertLess(s.index("/run/port"), s.index("/run/{kind}"))

    def test_the_settings_of_a_cpp_port_cannot_smuggle_options(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "build.txt").write_text("name ../evil\nlib user32\nlib -Wl,-x\nlib a b\ngui\n")
            self.assertEqual(PO._settings(Path(t)), {"name": "program", "libs": ["user32"], "gui": True})


if __name__ == "__main__":
    unittest.main()
