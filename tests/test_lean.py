"""Lean Claude process (no foreign MCP/plugins, only needed tools, shared system prompt), the repo map, tips, light-model escalation, the second test run by Immersa."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import repomap as RM  # noqa: E402
from services.agent import runner as R  # noqa: E402

ALL = {"--strict-mcp-config", "--setting-sources", "--tools", "--exclude-dynamic-system-prompt-sections"}


class Flags(unittest.TestCase):
    def setUp(self):
        self.off = mock.patch.object(R, "LEAN_OFF", False)
        self.off.start()

    def tearDown(self):
        self.off.stop()

    def test_probe_reads_what_this_claude_knows(self):
        R._FLAGS = None
        out = b"Options:\n  --strict-mcp-config  Only use MCP\n  --tools <tools>\n  --model <m>\n"
        with mock.patch.object(R.subprocess, "run", return_value=mock.Mock(stdout=out)):
            self.assertEqual(R.probe_flags("claude"), {"--strict-mcp-config", "--tools"})
        R._FLAGS = None
        with mock.patch.object(R.subprocess, "run", side_effect=OSError("nope")):
            self.assertEqual(R.probe_flags("claude"), set())  # cannot ask: no extra flags, never a failing run
        R._FLAGS = None

    def test_lean_args_with_every_flag(self):
        with mock.patch.object(R, "probe_flags", return_value=ALL):
            a = R.lean_args("read", None, "claude")
        self.assertIn("--strict-mcp-config", a)
        self.assertEqual(a[a.index("--setting-sources") + 1], "project,local")  # the user's global plugins and instructions are left out, the project's CLAUDE.md stays
        self.assertIn("--exclude-dynamic-system-prompt-sections", a)
        self.assertEqual(a[a.index("--tools") + 1].split(",")[:4], ["Read", "Glob", "Grep", "LS"])

    def test_an_old_claude_gets_only_what_it_knows(self):
        with mock.patch.object(R, "probe_flags", return_value={"--tools"}):
            a = R.lean_args("edit", None, "claude")
        self.assertEqual(a[0], "--tools")
        self.assertNotIn("--strict-mcp-config", a)
        with mock.patch.object(R, "probe_flags", return_value=set()):
            self.assertEqual(R.lean_args("edit", None, "claude"), [])

    def test_it_can_be_switched_off(self):
        with mock.patch.object(R, "probe_flags", return_value=ALL), mock.patch.dict(os.environ, {"IMMERSA_LEAN": "0"}):
            self.assertEqual(R.lean_args("edit", None, "claude"), [])

    def test_tool_sets(self):
        self.assertNotIn("Edit", R.builtin_tools("read", None))
        self.assertNotIn("Bash", R.builtin_tools("read", None))
        self.assertNotIn("Task", R.builtin_tools("read", None))  # no sub-agents: each starts its own, uncached conversation
        self.assertIn("MultiEdit", R.builtin_tools("edit", None))
        self.assertEqual(R.builtin_tools("none", None), [])
        names = R.builtin_tools("tools", ["Read", "Bash", "Bash(immersa-devops:*)", "Edit"])
        self.assertEqual([n for n in names if n != "PowerShell"], ["Read", "Bash", "Edit"])  # patterns collapse to the tool name, no duplicates


class SelfHealing(unittest.TestCase):
    """A Claude Code that refuses a lean flag must not break the run: it is repeated without them, once."""

    def test_refused_flag_repeats_the_run_plain(self):
        tmp = Path(tempfile.mkdtemp())
        calls = []
        real = R.subprocess.Popen

        def fake(args, **kw):
            calls.append(list(args))
            if "--strict-mcp-config" in args:
                return real([sys.executable, "-c", "import sys;sys.stderr.write('error: unknown option --strict-mcp-config');sys.exit(1)"], **kw)
            return real([sys.executable, "-c", "import sys;sys.stdin.read();print('{\"type\":\"result\",\"subtype\":\"success\",\"result\":\"fine\"}')"], **kw)
        with mock.patch.object(R, "activity", mock.AsyncMock()), mock.patch.object(R, "call", mock.AsyncMock()), mock.patch.object(R.EC, "USAGE", tmp / "u.jsonl"), \
                mock.patch.object(R, "probe_flags", return_value=ALL), mock.patch.object(R, "LEAN_OFF", False), mock.patch.object(R.subprocess, "Popen", side_effect=fake):
            res = asyncio.run(R.run_claude(R.Run("p", "chat", "t"), {"id": "p", "workDir": str(tmp), "meta": {}}, "go", "read", session=False))
            self.assertEqual(res, "fine")
            self.assertTrue(R.LEAN_OFF)
            self.assertEqual(len(calls), 2)
            self.assertIn("--strict-mcp-config", calls[0])
            self.assertNotIn("--strict-mcp-config", calls[1])


class RepoMap(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "app").mkdir()
        (self.d / "app" / "users.py").write_text(
            "from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get('/users')\ndef list_users():\n    pass\n\n"
            "@router.post('/users')\nasync def create_user(b):\n    pass\n\nclass UserRepo:\n    def find(self):\n        pass\n", encoding="utf-8")
        (self.d / "app" / "api.js").write_text(
            "export function load() {}\nconst save = async (x) => {}\napp.post('/api/items', handler)\nexport default class Store {}\n", encoding="utf-8")
        (self.d / "app" / "main.go").write_text("package main\nfunc (s *Srv) Handle() {}\ntype Srv struct {}\nfunc main() {}\n", encoding="utf-8")

    def test_python_outline_has_routes_and_symbols_with_lines(self):
        o = RM.outline(str(self.d / "app" / "users.py"))
        self.assertIn("L4 GET /users", o)
        self.assertIn("L5 def list_users", o)
        self.assertIn("L8 POST /users", o)
        self.assertIn("L9 def create_user", o)
        self.assertIn("L12 class UserRepo", o)

    def test_js_and_go(self):
        o = RM.outline(str(self.d / "app" / "api.js"))
        self.assertEqual(o[:2], ["L1 load", "L2 save"])
        self.assertIn("L3 POST /api/items", o)
        self.assertIn("L4 Store", o)
        g = RM.outline(str(self.d / "app" / "main.go"))
        self.assertEqual([x.split()[1] for x in g], ["Handle", "Srv", "main"])

    def test_other_files_and_missing_files_are_ignored(self):
        (self.d / "README.md").write_text("# x")
        self.assertEqual(RM.outline(str(self.d / "README.md")), [])
        self.assertEqual(RM.outline(str(self.d / "nope.py")), [])

    def test_the_outline_follows_the_file(self):
        f = self.d / "app" / "users.py"
        RM.outline(str(f))
        f.write_text("def brand_new():\n    pass\n", encoding="utf-8")
        os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
        self.assertEqual(RM.outline(str(f)), ["L1 def brand_new"])

    def test_hint_is_short_and_tells_how_to_use_it(self):
        h = RM.hint(str(self.d), ["app/users.py", "app/api.js", "app/missing.py"])
        self.assertIn("app/users.py: L4 GET /users", h)
        self.assertIn("offset/limit", h)
        self.assertNotIn("missing", h)
        self.assertEqual(RM.hint(str(self.d), []), "")
        self.assertEqual(RM.hint(None, ["a.py"]), "")
        self.assertLessEqual(len(RM.hint(str(self.d), ["app/users.py"] * 10, limit_chars=200)), 200 + 400)  # budget respected (plus the fixed header)

    def test_huge_files_are_skipped(self):
        big = self.d / "big.py"
        big.write_text("def x():\n    pass\n" + "#" * (RM.MAX_FILE + 10), encoding="utf-8")
        self.assertEqual(RM.outline(str(big)), [])


class Plans(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_tips_ask_for_parallel_calls_and_multiedit(self):
        src = self.read("services/agent/app.py")
        self.assertIn("parallel tool calls", src)
        self.assertIn("MultiEdit", src)
        self.assertIn("TERSE = ", src)
        self.assertIn('" " + TERSE', src)  # the implementation prompt asks for a short final answer

    def test_light_model_escalates_when_it_fails(self):
        try:
            from services.agent import app as A
        except SyntaxError:
            self.skipTest("agent app needs Python 3.12")
        calls = []

        async def fake(run, p, prompt, edits, model=None, **kw):
            calls.append(model)
            if model == A.LIGHT:
                raise A.ClaudeError("could not do it")
            return "done by " + str(model)
        with mock.patch.object(A, "run_claude", side_effect=fake), mock.patch.object(A, "activity", mock.AsyncMock()):
            run = R.Run("p", "approve", "t")
            self.assertEqual(asyncio.run(A.run_plan(run, {"id": "p"}, "x", "edit", A.LIGHT, "small", {})), "done by " + str(A.FAST))
            self.assertEqual(calls, [A.LIGHT, A.FAST])
            calls.clear()
            self.assertEqual(asyncio.run(A.run_plan(run, {"id": "p"}, "x", "edit", A.FAST, "small", {})), "done by " + str(A.FAST))  # the normal model is not retried
            self.assertEqual(calls, [A.FAST])

    def test_light_model_is_not_used_for_sensitive_plans(self):
        src = self.read("services/agent/app.py")
        body = src[src.index("async def _pick"):src.index("async def run_plan")]
        self.assertIn("EC.BIG_WORDS.search", body)
        self.assertIn('level == "small"', body)
        self.assertIn("CHEAP_FIRST", body)

    def test_the_second_test_run_is_made_by_immersa(self):
        src = self.read("services/agent/app.py")
        body = src[src.index("async def tests_write_run"):src.index("async def moretests_run")]
        self.assertIn("rep2 = await DT.test(", body)
        self.assertIn("Second run: identical", body)
        qa = self.read("services/agent/qaprompt.py")
        self.assertNotIn("TWICE", qa)
        self.assertIn("Immersa runs it a second time itself", qa)


if __name__ == "__main__":
    unittest.main()
