"""Plain commands typed into the DevOps / Tests chats are answered by a script: no Claude, no tokens. And only those."""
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

from services.agent import quick as Q  # noqa: E402


class Match(unittest.TestCase):
    def test_devops_commands(self):
        cases = {
            "status": ["ps"], "Статус": ["ps"], "покажи контейнеры": ["ps"], "что запущено?": ["ps"],
            "logs": ["logs"], "логи": ["logs"], "покажи логи api": ["logs", "api"], "logs backend 50": ["logs", "backend", "--tail", "50"],
            "логи сервиса web": ["logs", "web"], "volumes": ["volumes"], "покажи тома": ["volumes"],
            "info": ["info"], "адрес сайта": ["info"], "где задеплоен": ["info"], "проверь compose": ["config"],
            "перезапусти backend": ["restart", "backend"], "restart db": ["restart", "db"], "запусти тест": ["test"], "run test": ["test"],
        }
        for text, args in cases.items():
            self.assertEqual(Q.match("devops", text), ("op", args), text)

    def test_tests_commands(self):
        for t in ("запусти тесты", "run tests", "прогони все тесты", "run all saved tests"):
            self.assertEqual(Q.match("tests", t), ("suite", None), t)
        for t in ("сколько тестов", "coverage", "что не покрыто?", "покрытие"):
            self.assertEqual(Q.match("tests", t), ("coverage", None), t)

    def test_anything_that_needs_thinking_goes_to_claude(self):
        for t in ("почему упали логи api", "why is the status red", "как перезапустить backend", "restart backend and delete the volume", "logs api, find the error",
                  "задеплой на сервер", "покажи логи и исправь ошибку", "fix the failing test", "удали том", "what is the status of the deploy and what to do",
                  "перезапусти", "restart bad service;rm -rf /", "logs ../../etc/passwd"):
            self.assertIsNone(Q.match("devops", t), t)
        for t in ("почему упал тест", "run tests and fix the failures", "запусти тесты и почини", "how many tests are missing for the users api"):
            self.assertIsNone(Q.match("tests", t), t)

    def test_long_or_multiline_is_a_conversation(self):
        self.assertIsNone(Q.match("devops", "логи\nи ещё что-то"))
        self.assertIsNone(Q.match("devops", "status " + "x" * 80))
        self.assertIsNone(Q.match("devops", ""))

    def test_the_other_chats_do_not_use_it(self):
        self.assertIsNone(Q.match("arch", "status"))
        self.assertIsNone(Q.match("tests", "logs"))
        self.assertIsNone(Q.match("devops", "run tests"))  # "run tests" in DevOps = the full check only via the word test(s)? no: this is the tests chat's phrase


class Output(unittest.TestCase):
    def test_tail_keeps_the_latest_lines(self):
        out = "\n".join(f"line {i}" for i in range(500))
        t = Q.tail(out, lines=10)
        self.assertIn("line 499", t)
        self.assertNotIn("line 400", t)
        self.assertIn("490 earlier", t)

    def test_tail_cuts_huge_lines(self):
        t = Q.tail("x" * 50000 + "\nlast", chars=200)
        self.assertLessEqual(len(t), 260)
        self.assertIn("last", t)

    def test_short_output_is_untouched(self):
        self.assertEqual(Q.tail("a\nb"), "a\nb")

    def test_coverage_text(self):
        self.assertIn("2 of 3", Q.coverage_text({"count": 5, "byGroup": {"auth": 2, "x": 3}, "coverage": {"covered": 2, "total": 3, "uncovered": ["GET /a"]}}))
        self.assertIn("GET /a", Q.coverage_text({"count": 5, "coverage": {"covered": 2, "total": 3, "uncovered": ["GET /a"]}}))
        self.assertIn("Everything is covered", Q.coverage_text({"count": 5, "coverage": {"covered": 3, "total": 3, "uncovered": []}}))
        self.assertIn("unknown", Q.coverage_text({"count": 5}))


class InTheChat(unittest.TestCase):
    """The real chat handler: a plain command never starts Claude."""

    def setUp(self):
        try:
            from services.agent import app as A
        except SyntaxError:  # the project needs Python 3.12 (CI and the installer use it)
            self.skipTest("agent app needs Python 3.12")
        from services.agent import runner as R
        self.A, self.R = A, R
        self.msgs = []

        async def message(pid, role, text, extra=None, run=None):
            self.msgs.append((role, text))
        self.p = {"id": "p1", "title": "T", "workDir": tempfile.mkdtemp(), "meta": {}, "chat": [], "board": {"endpoints": []}}
        self.patches = [mock.patch.object(A, "message", message), mock.patch.object(A, "deployed_target", return_value="local"),
                        mock.patch.object(A.DT, "test_token", return_value="x"), mock.patch.object(A, "run_claude", mock.AsyncMock(return_value="claude")),
                        mock.patch.object(A.DT, "target_of", return_value=mock.Mock(w=Path(tempfile.mkdtemp())))]
        for x in self.patches:
            x.start()

    def tearDown(self):
        for x in getattr(self, "patches", []):
            x.stop()

    def send(self, ch, text, op=(0, "ok")):
        A = self.A
        A.CH.set(ch)
        with mock.patch.object(A.DT, "op", mock.AsyncMock(return_value=op)) as dop:
            asyncio.run(A.chan_chat_run(self.R.Run("p1", "chat", "t"), self.p, A.RunIn(pid="p1", kind="chat", text=text)))
        return dop

    def test_logs_command_runs_the_tool_and_never_claude(self):
        dop = self.send("devops", "logs api", (0, "2026 api started\nsecret=abcdefghijk123"))
        self.assertEqual(dop.await_args.args[2], ["logs", "api"])
        self.A.run_claude.assert_not_awaited()
        reply = self.msgs[-1][1]
        self.assertIn("0 tokens", reply)
        self.assertIn("api started", reply)
        self.assertNotIn("abcdefghijk123", reply)  # secrets are masked in the answer

    def test_failed_command_says_so(self):
        self.send("devops", "status", (1, "docker is not running"))
        self.assertIn("failed", self.msgs[-1][1])
        self.A.run_claude.assert_not_awaited()

    def test_coverage_answer(self):
        self.send("tests", "coverage")
        self.assertIn("saved test", self.msgs[-1][1])
        self.A.run_claude.assert_not_awaited()

    def test_a_real_question_still_goes_to_claude(self):
        with mock.patch.object(self.A.NT, "NATIVE_ON", False):  # the classic path; the native one is tested in test_native
            self.send("devops", "why does the api return 500 after restart")
        self.A.run_claude.assert_awaited()


if __name__ == "__main__":
    unittest.main()
