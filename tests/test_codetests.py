"""Tests of any kind of project (services/agent/codetests.py): real small projects are run with the real tools, and every report format is read."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.agent import codetests as CT   # noqa: E402
from services.agent import prompts as P   # noqa: E402
from shared import kinds as K   # noqa: E402

CALC = '''import sys


def div(a, b):
    if b == 0:
        raise ValueError("zero")
    return a / b


def main(argv):
    if len(argv) != 2:
        print("usage: calc A B", file=sys.stderr)
        return 2
    print(div(float(argv[0]), float(argv[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''
CALC_T = '''import pathlib, subprocess, sys
P = pathlib.Path(__file__).parents[1] / "calc.py"


def run(*a):
    return subprocess.run([sys.executable, str(P), *a], capture_output=True, text=True)


def test_divides():
    assert run("6", "3").stdout.strip() == "2.0"


def test_wrong_usage():
    assert run().returncode == 2
'''


def mk(files: dict) -> Path:
    d = Path(tempfile.mkdtemp(prefix="im proj "))  # a space in the path: like "Python Projects"
    for n, t in files.items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(t, encoding="utf-8")
    return d


class PythonProject(unittest.TestCase):
    """The project's own environment is replaced by the one that runs these tests (it has pytest and coverage): no network."""
    def go(self, files, kind="script", **kw):
        self.d = mk(files)
        with mock.patch.object(CT, "_venv_python", lambda p: Path(sys.executable)):
            return CT.run(self.d, kind, **kw)

    def test_a_script_is_tested_as_a_process_and_its_lines_count(self):
        rows = []
        r = self.go({"calc.py": CALC, "tests/test_calc.py": CALC_T}, on_row=rows.append)
        self.assertEqual((r["passed"], r["total"], len(rows)), (2, 2, 2), r["rows"])
        self.assertGreaterEqual(r["coverage"]["pct"], 80, r["coverage"])  # the code ran only in child processes
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.d / ".immersa_cache/testrun/.gitignore").read_text(encoding="utf-8"), "*\n")

    def test_a_skipped_test_is_a_failed_one(self):
        r = self.go({"calc.py": CALC, "tests/test_calc.py": CALC_T + "\n\nimport pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert False\n\n\n@pytest.mark.xfail\ndef test_known():\n    assert False\n"})
        self.assertEqual((r["skipped"], r["passed"], r["total"], r["ok"]), (2, 2, 4, False))
        self.assertIn("counts as failed", r["rows"][0]["detail"])
        self.assertEqual(sum(x["rule"] == "disabled" for x in r["findings"]), 2)

    def test_low_coverage_is_not_ok_and_names_the_file(self):
        r = self.go({"calc.py": CALC, "never.py": "\n".join(f"x{i} = {i}" for i in range(60)), "tests/test_calc.py": CALC_T})
        self.assertEqual(r["passed"], r["total"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["coverage"]["files"][0]["file"], "never.py")
        self.assertIn("never.py: 0 of 60", CT.problems_text(r))

    def test_a_failing_test_and_a_file_that_does_not_import(self):
        r = self.go({"calc.py": CALC, "tests/test_a.py": "def test_x():\n    assert 1 == 2, 'numbers differ'\n", "tests/test_b.py": "import no_such_module_xyz\n"})
        self.assertFalse(r["ok"])
        self.assertTrue(any("no_such_module_xyz" in x["detail"] for x in r["rows"]), r["rows"])

    def test_autotests_need_no_coverage_of_their_own(self):
        r = self.go({"tests/test_site.py": "def test_site():\n    assert 'ok' in 'it is ok'\n", "pages.py": "\n".join(f"x{i} = {i}" for i in range(50))}, "tests")
        self.assertTrue(r["ok"], r)

    def test_no_tests_at_all(self):
        r = CT.run(mk({"calc.py": CALC}), "script")
        self.assertEqual((r["ok"], r["total"], r["missing"]), (False, 0, ["python"]))
        self.assertIn("no tests yet", CT.problems_text(r))

    def test_yesterdays_report_is_not_todays_result(self):
        d = mk({"calc.py": CALC, "tests/test_calc.py": CALC_T})
        with mock.patch.object(CT, "_venv_python", lambda p: Path(sys.executable)):
            self.assertTrue(CT.run(d, "script")["ok"])
            (d / "conftest.py").write_text("import os\nos._exit(3)\n", encoding="utf-8")  # the test program dies before it writes a report
            r = CT.run(d, "script")
        self.assertFalse(r["ok"])
        self.assertEqual(r["passed"], 0)

    def test_stop_ends_the_program(self):
        h, stop = CT.Holder(), [False]

        def later():
            for _ in range(200):
                time.sleep(0.05)
                if h.proc:
                    break
            time.sleep(0.5)
            stop[0] = True
            h.proc.terminate()
        threading.Thread(target=later, daemon=True).start()
        t0 = time.time()
        self.go({"a.py": "x = 1\n", "tests/test_slow.py": "import time\n\n\ndef test_slow():\n    time.sleep(60)\n    assert 1\n"}, holder=h, stopped=lambda: stop[0])
        self.assertLess(time.time() - t0, 25)

    def test_timeout_is_a_failure(self):
        r = self.go({"a.py": "x = 1\n", "tests/test_slow.py": "import time\n\n\ndef test_slow():\n    time.sleep(60)\n    assert time\n"}, timeout=4)
        self.assertFalse(r["ok"])
        self.assertIn("did not finish", r["rows"][0]["detail"])


class NodeProject(unittest.TestCase):
    def setUp(self):
        self.assertTrue(shutil.which("node"), "Node.js is needed to run Immersa's own tests")

    SUM = "export function sum(a, b) {\n  if (typeof a !== 'number') {\n    throw new TypeError('no');\n  }\n  return a + b;\n}\n"
    T = "import test from 'node:test';\nimport assert from 'node:assert';\nimport { sum } from './sum.js';\ntest('adds', () => assert.equal(sum(1, 2), 3));\ntest('rejects text', () => assert.throws(() => sum('a', 2)));\n"

    def test_plain_javascript_without_any_package(self):
        r = CT.run(mk({"package.json": '{"type": "module"}', "sum.js": self.SUM, "sum.test.js": self.T}), "lib")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["coverage"]["pct"], 100)

    def test_a_file_no_test_loads_lowers_the_coverage(self):
        r = CT.run(mk({"package.json": '{"type": "module"}', "sum.js": self.SUM, "big.js": "export const a = 1;\n" * 1 + "\n".join(f"export const v{i} = {i};" for i in range(30)), "sum.test.js": self.T}), "lib")
        self.assertFalse(r["coverage"]["ok"])
        self.assertEqual(r["coverage"]["files"][0]["file"], "big.js")

    def test_skip_and_only_are_found(self):
        r = CT.run(mk({"package.json": '{"type": "module"}', "sum.js": self.SUM, "sum.test.js": self.T + "test('later', { skip: 'no time' }, () => {});\n"}), "lib")
        self.assertEqual((r["skipped"], r["ok"]), (1, False))


class Custom(unittest.TestCase):
    """Any other language: the project says which command tests it."""
    def cfg(self, *commands):
        return mk({"main.lua": "x", ".immersa_cache/codetests.json": json.dumps({"commands": list(commands)})})

    def test_exit_code_decides_without_a_report(self):
        ok = CT.run(self.cfg({"name": "check", "cmd": [sys.executable, "-c", "print('fine')"]}), "app")
        self.assertEqual((ok["passed"], ok["total"]), (1, 1))
        bad = CT.run(self.cfg({"name": "check", "cmd": [sys.executable, "-c", "print('broken engine'); raise SystemExit(4)"]}), "app")
        self.assertIn("broken engine", bad["rows"][0]["detail"])

    def test_report_and_coverage_files(self):
        code = "import pathlib;pathlib.Path('r.xml').write_text('<testsuite><testcase name=\"jump\"/></testsuite>');pathlib.Path('c.info').write_text('SF:main.lua\\nDA:1,1\\nDA:2,0\\nend_of_record\\n')"
        r = CT.run(self.cfg({"cmd": [sys.executable, "-c", code], "junit": "r.xml", "coverage": {"format": "lcov", "file": "c.info"}}), "app")
        self.assertEqual((r["total"], r["coverage"]["pct"], r["coverage"]["ok"]), (1, 50, False))

    def test_wrong_files_give_a_clear_error(self):
        for bad in ({"cmd": "rm -rf x"}, {"cmd": []}, {"nothing": 1}, "text", {"cmd": ["x"], "junit": "../../outside.xml"}, {"cmd": ["x"], "cwd": ".."}):
            with self.subTest(bad=bad), self.assertRaises(CT.TestError):
                CT.run(self.cfg(bad), "app")

    def test_a_missing_program_is_a_failed_row_not_a_crash(self):
        r = CT.run(self.cfg({"cmd": ["no-such-program-xyz", "test"]}), "app")
        self.assertFalse(r["ok"])
        self.assertIn("could not start", r["rows"][0]["detail"])

    def test_a_missing_tool_of_a_known_language_says_what_to_install(self):
        with mock.patch.object(CT, "_exe", lambda n: ""), self.assertRaisesRegex(CT.TestError, "Go is not installed"):
            CT.plans(mk({"go.mod": "module x", "a.go": "package a", "a_test.go": "package a"}))


class Plans(unittest.TestCase):
    def tools(self, files):
        with mock.patch.object(CT, "_exe", lambda n: "" if n == "cargo-llvm-cov" else f"/bin/{n}"), mock.patch.object(CT, "_venv_python", lambda p: Path(sys.executable)):
            return [p.tool for p in CT.plans(mk(files), prepare=False)]

    def test_every_language_finds_its_tool(self):
        for files, tool in (
            ({"a.py": "", "tests/test_a.py": ""}, "pytest"), ({"go.mod": "", "a_test.go": ""}, "go test"), ({"Cargo.toml": "", "src/lib.rs": "#[test]"}, "cargo test"),
            ({"pom.xml": "", "src/test/java/ATest.java": ""}, "maven"), ({"build.gradle.kts": "", "src/test/kotlin/ATest.kt": ""}, "gradle"), ({"T/T.csproj": "<PackageReference Include=\"Microsoft.NET.Test.Sdk\"/>"}, "dotnet test"),
            ({"composer.json": "{}", "tests/ATest.php": ""}, "phpunit"), ({"spec/a_spec.rb": ""}, "rspec"), ({"test/a_test.rb": ""}, "minitest"), ({"pubspec.yaml": "name: x", "test/a_test.dart": ""}, "dart test"),
            ({"pubspec.yaml": "flutter:\n", "test/a_test.dart": ""}, "flutter test"),
            ({"package.json": '{"devDependencies": {"vitest": "2"}}', "a.test.ts": ""}, "vitest"), ({"package.json": '{"devDependencies": {"jest": "29"}}', "a.test.js": ""}, "jest"),
            ({"package.json": '{"devDependencies": {"mocha": "10"}}', "test/a.js": ""}, "mocha"), ({"package.json": '{"devDependencies": {"@playwright/test": "1"}}', "e2e/a.spec.ts": ""}, "playwright"),
            ({"package.json": '{"devDependencies": {"cypress": "13"}}', "cypress/e2e/a.js": ""}, "cypress")):
            with self.subTest(tool=tool):
                self.assertEqual(self.tools(files), [tool])

    def test_a_project_in_two_languages_runs_both(self):
        self.assertEqual(self.tools({"api/a.py": "", "tests/test_a.py": "", "web/package.json": '{"devDependencies": {"vitest": "2"}}', "web/src/a.test.ts": ""}), ["pytest", "vitest"])

    def test_dependencies_are_not_the_project(self):
        self.assertEqual(self.tools({"node_modules/x/x.test.js": "", "venv/lib/test_x.py": "", "a.js": ""}), [])

    def test_a_private_environment_when_the_project_has_none(self):
        d = mk({"a.py": "", "tests/test_a.py": "", "requirements.txt": "requests\n"})
        p = CT.plans(d)[0]
        self.assertEqual(p.prepare[0][1:3], ["-m", "venv"])
        self.assertIn(str(d / "requirements.txt"), p.prepare[1])
        self.assertIn("testrun", p.cmd[0])  # nothing is installed into the user's own Python

    def test_an_environment_from_another_pc_is_not_used(self):
        d = mk({"a.py": "", "tests/test_a.py": ""})
        for rel in ("Scripts/python.exe", "bin/python"):
            for v in (".venv", ".immersa_cache/testrun/env"):
                (d / v / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / v / rel).write_text("No Python at 'C:/Users/old/python.exe'", encoding="utf-8")
        self.assertIsNone(CT._venv_python(d / ".venv"))
        self.assertIn("--clear", CT.plans(d)[0].prepare[0])  # a new private one is made, the project's own folder is not touched

    def test_inside_the_exe_immersa_never_starts_itself_as_python(self):
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(CT, "_exe", lambda n: "C:/WindowsApps/python3.exe" if n == "python3" else ""):
            self.assertEqual(CT.system_python(), "")


class Reports(unittest.TestCase):
    def f(self, text, name="r.xml"):
        return mk({name: text}) / name

    def test_junit(self):
        r = CT.read_junit([self.f('<testsuites><testsuite><testcase classname="A" name="ok" time="0.5"/><testcase name="bad"><failure message="boom">trace</failure></testcase><testcase name="e"><error/></testcase>'
                                  '<testcase name="s"><skipped message="why"/></testcase></testsuite></testsuites>')], "x")
        self.assertEqual([x["ok"] for x in r], [True, False, False, False])
        self.assertEqual((r[0]["name"], r[0]["ms"]), ("A › ok", 500))
        self.assertTrue(r[3]["skipped"])

    def test_broken_and_hostile_reports(self):
        self.assertEqual(CT.read_junit([self.f("<testsuite><testcase"), Path("/no/such.xml"), self.f("")], "x"), [])
        bomb = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><testsuite><testcase name="&b;"/></testsuite>'
        self.assertEqual(CT.read_junit([self.f(bomb)], "x"), [])
        self.assertEqual(CT.read_gojson("not json\n{bad\n"), [])
        self.assertEqual(CT.read_dartjson('[1,2]\n"x"\n'), [])
        self.assertEqual(CT.read_jest(Path("/no")), [])

    def test_go_cargo_dart_rspec_trx_jest(self):
        go = "\n".join(json.dumps(x) for x in ({"Action": "output", "Package": "a/b", "Test": "T", "Output": "boom"}, {"Action": "fail", "Package": "a/b", "Test": "T"}, {"Action": "pass", "Package": "a/b", "Test": "P/one"},
                                               {"Action": "pass", "Package": "a/b", "Test": "P"}, {"Action": "skip", "Package": "a/b", "Test": "S"}))
        self.assertEqual({(x["name"], x["ok"]) for x in CT.read_gojson(go)}, {("b › T", False), ("b › P/one", True), ("b › S", False)})
        broken = json.dumps({"Action": "output", "Package": "a/c", "Output": "syntax error"}) + "\n" + json.dumps({"Action": "fail", "Package": "a/c"})
        self.assertIn("syntax error", CT.read_gojson(broken)[0]["detail"])
        c = CT.read_cargo("test a::ok ... ok\ntest a::bad ... FAILED\ntest a::ig ... ignored, slow\n\n---- a::bad stdout ----\npanicked at x\n\nfailures:\n")
        self.assertEqual([(x["ok"], bool(x.get("skipped"))) for x in c], [(True, False), (False, False), (False, True)])
        self.assertIn("panicked", c[1]["detail"])
        d = "\n".join(json.dumps(x) for x in ({"type": "testStart", "test": {"id": 1, "name": "a", "metadata": {}}}, {"type": "error", "testID": 1, "error": "no"}, {"type": "testDone", "testID": 1, "result": "failure"},
                                              {"type": "testDone", "testID": 9, "hidden": True, "result": "success"}))
        self.assertEqual([(x["name"], x["ok"], x["detail"]) for x in CT.read_dartjson(d)], [("a", False, "no")])
        rs = self.f(json.dumps({"examples": [{"full_description": "a", "status": "passed"}, {"full_description": "b", "status": "pending"}]}), "r.json")
        self.assertEqual([x["ok"] for x in CT.read_rspec(rs)], [True, False])
        trx = self.f('<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results><UnitTestResult testName="a" outcome="Passed"/><UnitTestResult testName="b" outcome="NotExecuted"/>'
                     '<UnitTestResult testName="c" outcome="Failed"><Output><ErrorInfo><Message>bad</Message></ErrorInfo></Output></UnitTestResult></Results></TestRun>', "r.trx")
        self.assertEqual([(x["ok"], bool(x.get("skipped"))) for x in CT.read_trx([trx])], [(True, False), (False, True), (False, False)])
        j = self.f(json.dumps({"testResults": [{"name": "/x/a.test.js", "status": "failed", "message": "cannot load", "assertionResults": []},
                                               {"assertionResults": [{"fullName": "t", "status": "passed"}, {"fullName": "u", "status": "todo"}]}]}), "j.json")
        self.assertEqual([x["ok"] for x in CT.read_jest(j)], [False, True, False])

    def cov(self, fmt, text, name):
        f = self.f(text, name)
        return CT.read_coverage(fmt, f, f.parent)

    def test_coverage_formats(self):
        self.assertEqual(self.cov("go", "mode: set\nm/a.go:1.1,2.2 3 1\nm/a.go:3.1,4.2 1 0\nm/a.go:1.1,2.2 3 0\n", "c.out"), {"m/a.go": (3, 4)})  # one block in two packages is one block
        self.assertEqual(self.cov("lcov", "SF:a.rs\nDA:1,5\nDA:2,0\nDA:3,10\nend_of_record\n", "l"), {"a.rs": (2, 3)})
        self.assertEqual(self.cov("cobertura", '<coverage><class filename="a.cs"><lines><line number="1" hits="1"/><line number="2" hits="0"/></lines></class><class filename="a.cs"><lines><line number="2" hits="4"/></lines></class></coverage>', "c.xml"), {"a.cs": (2, 2)})
        self.assertEqual(self.cov("jacoco", '<report><package><sourcefile name="A.java"><counter type="LINE" missed="1" covered="3"/></sourcefile></package></report>', "j.xml"), {"A.java": (3, 4)})
        self.assertEqual(self.cov("clover", '<coverage><file name="a.php"><line num="1" type="stmt" count="1"/><line num="2" type="stmt" count="0"/></file></coverage>', "k.xml"), {"a.php": (1, 2)})
        self.assertEqual(self.cov("istanbul", json.dumps({"total": {}, "/x/a.js": {"lines": {"covered": 1, "total": 4}}}), "s.json"), {"/x/a.js": (1, 4)})
        self.assertEqual(self.cov("simplecov", json.dumps({"result": {"line": 81.5}}), "s.json"), {"(ruby)": (8150, 10000)})
        self.assertIsNone(self.cov("unknown-format", "x", "x"))
        self.assertIsNone(CT.read_coverage("go", Path("/no/such"), Path("/")))


class Audit(unittest.TestCase):
    def rules(self, files):
        return {x["rule"] for x in CT.audit(mk(files)) if x["level"] == "bad"}

    def test_switched_off_in_every_language(self):
        for name, text in (("tests/test_a.py", "import unittest\nclass A(unittest.TestCase):\n    @unittest.skip('x')\n    def test_a(self):\n        self.assertTrue(f())\n"), ("a.test.js", "it.skip('a', () => { expect(1) })"), ("b.test.ts", "xit('a', () => { expect(1) })"),
                           ("a_test.go", "func TestA(t *testing.T) { t.Skip() }"), ("src/test/java/ATest.java", "@Disabled\n@Test void a() {}"), ("T/ATests.cs", '[Fact(Skip = "later")]'),
                           ("tests/ATest.php", "<?php $this->markTestSkipped('x');"), ("test/a_test.dart", "test('a', () {}, skip: true);")):
            with self.subTest(file=name):
                self.assertIn("disabled", self.rules({name: text}))

    def test_tests_that_prove_nothing(self):
        self.assertIn("no-check", self.rules({"tests/test_a.py": "def test_a():\n    print(1)\n"}))
        self.assertIn("always-true", self.rules({"tests/test_a.py": "def test_a():\n    assert True\n"}))
        self.assertIn("own-mock", self.rules({"shop/cart.py": "x=1", "tests/test_a.py": "from unittest.mock import patch\n\n@patch('shop.cart.total')\ndef test_a(m):\n    assert m\n"}))
        self.assertIn("own-mock", self.rules({"a.test.js": "jest.mock('./db');\ntest('a', () => expect(1).toBe(1));"}))
        self.assertIn("only", self.rules({"a.test.js": "test.only('a', () => expect(1).toBe(1));"}))
        self.assertIn("broken", self.rules({"tests/test_a.py": "def test_a(:\n"}))

    def test_good_tests_are_left_alone(self):
        self.assertEqual(self.rules({"shop/cart.py": "x=1", "tests/test_a.py": "# @pytest.mark.skip is not used here\nimport pytest\nfrom unittest.mock import patch\n\n\n@patch('requests.get')\ndef test_a(g):\n    with pytest.raises(ValueError):\n        f()\n",
                                     "a.test.js": "// it.skip('old')\ntest('skips the header line', () => expect(1).toBe(1));", "tests/fixtures/test_data.py": "def test_x(): pass"}), set())

    def test_missing_negative_tests_are_mentioned(self):
        d = mk({"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
        self.assertEqual([(x["rule"], x["level"]) for x in CT.audit(d)], [("no-negative", "weak")])


class Kinds(unittest.TestCase):
    def check(self, files, kind):
        self.assertEqual(K.detect(mk(files))[0], kind, files)

    def test_more_kinds_are_recognised(self):
        self.check({"App.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web">', "a.cs": ""}, "web")
        self.check({"App.csproj": "<OutputType>WinExe</OutputType><UseWPF>true</UseWPF>", "a.cs": ""}, "app")
        self.check({"App.csproj": "<OutputType>Exe</OutputType>", "a.cs": ""}, "cli")
        self.check({"Lib.csproj": "<TargetFramework>net8.0</TargetFramework>", "a.cs": ""}, "lib")
        self.check({"B.csproj": '<PackageReference Include="Telegram.Bot"/>', "a.cs": ""}, "bot")
        self.check({"T.csproj": '<PackageReference Include="Selenium.WebDriver"/><PackageReference Include="NUnit"/>', "a.cs": ""}, "tests")
        self.check({"manifest.json": '{"manifest_version": 3}', "background.js": ""}, "app")
        self.check({"manifest.json": '{"name": "pwa"}', "index.html": "", "a.js": ""}, "web")
        self.check({"backup.sh": "", "restore.sh": ""}, "script")
        self.check({"blink.ino": ""}, "app")

    def test_every_kind_has_its_way_of_testing_and_running(self):
        for k in K.KINDS:
            self.assertIn(k, CT.HOW)
        for k in ("bot", "script", "cli", "lib", "worker", "ml", "app", "other"):
            p = {"kind": k, "board": {"cards": []}, "title": "T", "workDir": "/x", "id": "1", "meta": {}}
            txt = P.implement_prompt(p, {"plan": "x"}, "spec")
            self.assertIn(CT.HOW[k], txt)
            self.assertIn("80%", txt)
            self.assertNotIn("TEST SUPPORT (required", txt)  # the long rules of the web tests (compose, accounts) make no sense here
            self.assertNotIn("run in containers", txt)
        web = P.implement_prompt({"kind": "web", "board": {"cards": []}, "title": "T", "workDir": "/x", "id": "1", "meta": {}}, {"plan": "x"}, "spec")
        self.assertIn("X-Immersa-Test", web)
        self.assertIn("run in containers", web)


class Wiring(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_the_tab_is_there_for_everything_that_is_not_a_site(self):
        core = self.read("web-src/src/core.js")
        self.assertIn("id: 'tests'", core)
        self.assertIn("(!w.notWeb || !isWeb())", core)
        for k in ("codetests", "codetests_write"):
            self.assertIn(f'"{k}"', self.read("services/gateway/app.py"))
            self.assertIn(f"go('{k}')", self.read("web-src/src/pc/CodeTests.jsx"))
        self.assertIn('"codeTests"', self.read("services/projects/app.py"))
        built = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web/app").glob("*.js"))
        self.assertIn("codetests_write", built)


class Rounds(unittest.TestCase):
    """Claude writes, Immersa runs and measures, and sends him back: with a fake Claude and the real test run."""
    def go(self, edits, files=None, **project):
        import asyncio
        import importlib
        A = importlib.import_module("services.agent.app")
        d = mk(files or {"calc.py": CALC})
        p = {"id": "p", "title": "T", "workDir": str(d), "kind": "script", "codeFiles": 1, "board": {"cards": [], "links": [], "endpoints": []}, "meta": {}, **project}
        said, calls, saved = [], [], {}

        async def none(*a, **k):
            return None

        async def msg(pid, role, text, *a, **k):
            said.append(text)

        async def proj(pid, chat=0):
            return {**p, "meta": {**p["meta"], **saved}}

        async def meta(pid, key, v):
            saved[key] = v

        async def claude(run, pr, prompt, *a, **k):
            calls.append(prompt)
            edits[min(len(calls), len(edits)) - 1](d)
            return "written"
        with mock.patch.multiple(A, project=proj, activity=none, commit=none, message=msg, set_meta=meta, run_claude=claude, publish=none), mock.patch.object(CT, "_venv_python", lambda x: Path(sys.executable)):
            asyncio.run(A.codetests_write(A.Run("p", "codetests_write", "t"), p))
        return said, calls, saved["codeTests"]

    def test_until_the_tests_are_good(self):
        put = lambda t: lambda d: ((d / "tests").mkdir(exist_ok=True), (d / "tests/test_calc.py").write_text(t, encoding="utf-8"))   # noqa: E731
        said, calls, rec = self.go([put("def test_a():\n    assert True\n"), put(CALC_T)])
        self.assertEqual(len(calls), 2)
        self.assertIn("Write the automated tests", calls[0])
        self.assertIn("asserts a constant", calls[1])
        self.assertTrue(rec["ok"], rec)
        self.assertIn("All 2 tests passed", said[-1])

    def test_good_tests_cost_nothing(self):
        said, calls, rec = self.go([lambda d: None], {"calc.py": CALC, "tests/test_calc.py": CALC_T})
        self.assertEqual(calls, [])

    def test_gives_up_when_nothing_changes(self):
        _, calls, rec = self.go([lambda d: None])
        self.assertEqual(len(calls), 1)
        self.assertFalse(rec["ok"])

    def test_read_only_and_empty_projects_are_refused(self):
        from services.agent.runner import ClaudeError
        with self.assertRaisesRegex(ClaudeError, "read-only"):
            self.go([lambda d: None], meta={"readonly": True})
        with self.assertRaisesRegex(ClaudeError, "no code"):
            self.go([lambda d: None], codeFiles=0)


if __name__ == "__main__":
    unittest.main()
