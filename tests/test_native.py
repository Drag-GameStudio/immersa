"""Native chat: one live Claude Code process per project, the database stands around it (context in, answers out)."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import native as N  # noqa: E402
from services.agent import runner as R  # noqa: E402

FAKE = r'''
import sys, json
n = 0
for line in sys.stdin:
    text = json.loads(line)["message"]["content"][0]["text"]
    n += 1
    if text.strip().endswith("boom"):
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "it broke"}), flush=True)
        continue
    if n == 1:
        print(json.dumps({"type": "system", "subtype": "init", "session_id": "S1", "model": "m"}), flush=True)
    for _ in range(3):  # one API response = several events (thinking, text, tool calls), all with the same id and usage
        print(json.dumps({"type": "assistant", "session_id": "S1", "message": {"id": "msg_%d" % n, "usage": {"input_tokens": 5, "cache_read_input_tokens": 1000},
                                                                              "content": [{"type": "text", "text": "thinking about it"}]}}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "session_id": "S1", "result": "answer %d|%s" % (n, text),
                      "usage": {"input_tokens": 900000}, "duration_ms": 5}), flush=True)
'''


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "fake_claude.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.spawned = []
        real = N.subprocess.Popen

        def popen(args, **kw):
            if "--input-format" not in args:  # Popen is the shared subprocess module: other callers (resolving the claude path on Windows, probes) are not chat processes
                return real(args, **kw)
            self.spawned.append(list(args))
            return real([sys.executable, str(self.fake)], **kw)
        self.calls = []

        async def fake_call(svc, method, path, **kw):
            self.calls.append((method, path, kw.get("json")))
            return {}
        self.patches = [mock.patch.object(N.subprocess, "Popen", side_effect=popen), mock.patch.object(N, "activity", mock.AsyncMock()),
                        mock.patch.object(N, "call", side_effect=fake_call), mock.patch.object(R, "set_ctx", mock.AsyncMock()),
                        mock.patch.object(R, "probe_flags", return_value=set()), mock.patch.object(N.EC, "USAGE", self.tmp / "usage.jsonl")]
        for p in self.patches:
            p.start()
        N.SESSIONS.clear()

    def tearDown(self):
        N.close_all()
        for p in self.patches:
            p.stop()

    def project(self, **kw):
        return {"id": "p1", "workDir": str(self.tmp), "meta": {}, **kw}

    def ask(self, p, text, **kw):
        run = R.Run("p1", "chat", "Claude")
        return asyncio.run(self._ask(run, p, text, **kw))

    async def _ask(self, run, p, text, **kw):
        return await N.ask(run, p, text, rules=kw.get("rules", "RULES"), world=kw.get("world", "WORLD"), recent=kw.get("recent", ""), chan=kw.get("chan", "arch"))


class Outgoing(unittest.TestCase):
    def test_slash_commands_go_through_untouched(self):
        self.assertEqual(N.outgoing("/compact", fresh=True, rules="R", world="W", recent="x"), "/compact")
        self.assertEqual(N.outgoing("  /cost ", fresh=False, rules="R", world="W", recent=""), "/cost")

    def test_new_conversation_gets_rules_world_and_recent_chat(self):
        t = N.outgoing("hello", fresh=True, rules="RULES", world="WORLD", recent="\n\nRecent conversation (short):\nUser: hi")
        self.assertTrue(t.index("RULES") < t.index("WORLD") < t.index("Recent conversation"))
        self.assertTrue(t.endswith("User message:\nhello"))

    def test_running_conversation_gets_only_what_changed(self):
        t = N.outgoing("hello", fresh=False, rules="RULES", world="(unchanged)", recent="")
        self.assertNotIn("RULES", t)
        self.assertIn("(unchanged)", t)
        self.assertEqual(N.outgoing("hello", fresh=False, rules="R", world="", recent=""), "hello")  # nothing to add: the message as it is


class Economy(Fixture):
    """What keeps the native chat cheap: hints for this message, knowledge for a new conversation, cost cap, env."""

    def test_hint_goes_every_time_knowledge_only_into_a_new_conversation(self):
        new = N.outgoing("q", fresh=True, rules="R", world="W", recent="", hint="HINT", knowledge="KNOW")
        old = N.outgoing("q", fresh=False, rules="R", world="(same)", recent="", hint="HINT", knowledge="KNOW")
        self.assertIn("KNOW", new)
        self.assertNotIn("KNOW", old)
        self.assertIn("HINT", new)
        self.assertIn("HINT", old)
        self.assertEqual(N.outgoing("/cost", fresh=True, rules="R", world="W", recent="", hint="HINT", knowledge="KNOW"), "/cost")

    def test_the_process_gets_the_economy_environment(self):
        envs = []
        real = N.subprocess.Popen

        def popen(args, **kw):
            envs.append(kw["env"])
            return real([sys.executable, str(self.fake)], **kw)
        with mock.patch.object(N.subprocess, "Popen", side_effect=popen):
            self.ask(self.project(), "hi")
        e = envs[0]
        self.assertEqual(e["BASH_MAX_OUTPUT_LENGTH"], "10000")
        self.assertIn(e["CLAUDE_CODE_PROMPT_CACHE_TTL"], ("1h", "3600", "1"))  # a resumed/long conversation: the long cache lifetime
        self.assertTrue(e["MAX_THINKING_TOKENS"].isdigit())

    def test_an_answer_is_never_stopped_for_its_dollar_estimate(self):
        with mock.patch.object(N.EC, "budget", return_value=0.000001):  # even a tiny "limit" does nothing
            run = R.Run("p1", "chat", "Claude")
            out = asyncio.run(self._ask(run, self.project(), "hi"))
        self.assertIn("answer 1|", out)
        self.assertFalse(run.budget_hit)

    def test_one_response_in_several_events_is_counted_once(self):
        run = R.Run("p1", "chat", "Claude")  # the three events carry ONE call's usage
        asyncio.run(self._ask(run, self.project(), "hi"))
        self.assertEqual(run.usage["turns"], 1)

    def test_what_the_answer_changed_is_remembered(self):
        from services.agent import knowledge as K
        proj = self.project()
        real = N.subprocess.Popen

        def popen(args, **kw):
            (self.tmp / "made.py").write_text("x = 1\n")
            return real([sys.executable, str(self.fake)], **kw)
        with mock.patch.object(N.subprocess, "Popen", side_effect=popen):
            self.ask(proj, "hi")
        self.assertIn("made.py", K.hint(str(self.tmp)))

    def test_the_rules_ask_for_short_answers_and_reuse(self):
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn('native_rules(p) + "\\n\\n" + TOOL_TIPS + " " + TERSE', src)
        try:
            from services.agent import prompts as P
        except SyntaxError:
            self.skipTest("needs Python 3.12")
        self.assertIn("do not reinstall dependencies", P.NATIVE_RULES)

    def test_the_ui_says_it_is_native(self):
        jsx = (ROOT / "web-src/src/pc/panels.jsx").read_text(encoding="utf-8")
        self.assertIn("native-chip", jsx)
        self.assertIn("u?.native", jsx)


class Live(Fixture):
    def test_one_process_serves_the_whole_conversation(self):
        async def go():
            run = R.Run("p1", "chat", "Claude")
            a = await N.ask(run, self.project(), "first", rules="RULES", world="WORLD", recent="")
            b = await N.ask(run, self.project(sessionId="S1"), "second", rules="RULES", world="(unchanged)", recent="")
            return a, b
        a, b = asyncio.run(go())
        self.assertEqual(len(self.spawned), 1)  # the process stayed alive between messages
        self.assertIn("RULES", a)
        self.assertIn("answer 1|", a)
        self.assertNotIn("RULES", b)  # said once; the conversation keeps it
        self.assertIn("answer 2|", b)
        self.assertIn("second", b)

    def test_session_id_is_saved_in_the_project(self):
        self.ask(self.project(), "hi")
        self.assertIn(("PATCH", "/projects/p1", {"sessionId": "S1"}), self.calls)

    def test_args_are_a_native_streaming_conversation(self):
        self.ask(self.project(), "hi")
        a = self.spawned[0]
        self.assertEqual(a[a.index("--input-format") + 1], "stream-json")
        self.assertEqual(a[a.index("--output-format") + 1], "stream-json")
        self.assertIn("-p", a)
        self.assertNotIn("--resume", a)
        self.assertIn("bypassPermissions", a)  # works directly in the project, like Claude Code

    def test_saved_conversation_is_resumed_after_a_restart(self):
        out = self.ask(self.project(sessionId="OLD"), "hi")
        a = self.spawned[0]
        self.assertEqual(a[a.index("--resume") + 1], "OLD")
        self.assertNotIn("RULES", out)  # the old conversation already has them

    def test_new_chat_starts_a_new_conversation(self):
        async def go():
            run = R.Run("p1", "chat", "Claude")
            await N.ask(run, self.project(), "one", rules="RULES", world="W", recent="")
            return await N.ask(run, self.project(), "two", rules="RULES", world="W", recent="")  # the project lost its sessionId: "New chat"
        out = asyncio.run(go())
        self.assertEqual(len(self.spawned), 2)
        self.assertIn("RULES", out)

    def test_devops_and_tests_chats_are_their_own_native_conversations(self):
        sessions = {}

        async def fake_call(svc, method, path, **kw):
            if method == "PUT" and path.endswith("/meta/sessions"):
                sessions.clear()
                sessions.update(kw.get("json") or {})
            self.calls.append((method, path, kw.get("json")))
            return {}
        tools = ["Bash", "Edit"]

        async def go():
            for ch in ("arch", "devops", "tests", "devops"):
                p = self.project(meta={"sessions": dict(sessions)})
                await N.ask(R.Run("p1", "chat", "Claude"), p, "hi " + ch, rules="RULES", world="", recent="", chan=ch, cwd=str(self.tmp),
                            tools=None if ch == "arch" else tools, env={"X": "1"} if ch != "arch" else None)
        with mock.patch.object(N, "call", side_effect=fake_call):
            asyncio.run(go())
        self.assertEqual(len(self.spawned), 3)  # one process per chat; the second DevOps message reused its process
        self.assertEqual(set(N.SESSIONS), {"p1", "p1:devops", "p1:tests"})
        self.assertEqual(set(sessions), {"devops", "tests"})  # their sessions are saved per chat; the main chat keeps its own place
        dv = self.spawned[1]
        self.assertIn("--allowedTools", dv)
        self.assertEqual(dv[dv.index("--allowedTools") + 1], "Bash,Edit")
        self.assertNotIn("bypassPermissions", dv)

    def test_a_devops_chat_resumes_and_new_chat_resets_only_it(self):
        out = self.ask(self.project(meta={"sessions": {"devops": "D1"}}), "x", chan="devops")
        self.assertEqual(self.spawned[0][self.spawned[0].index("--resume") + 1], "D1")
        self.assertNotIn("RULES", out)

    def test_a_dead_process_is_replaced_and_the_conversation_resumes(self):
        async def go():
            run = R.Run("p1", "chat", "Claude")
            await N.ask(run, self.project(), "one", rules="R", world="W", recent="")
            N.SESSIONS["p1"].proc.kill()
            N.SESSIONS["p1"].proc.wait()
            return await N.ask(run, self.project(sessionId="S1"), "two", rules="R", world="W", recent="")
        out = asyncio.run(go())
        self.assertEqual(len(self.spawned), 2)
        self.assertEqual(self.spawned[1][self.spawned[1].index("--resume") + 1], "S1")
        self.assertIn("answer 1|", out)  # the fake restarts its counter: a new process answered

    def test_the_context_is_the_last_turn_not_the_sum_so_nothing_is_compacted_by_mistake(self):
        compact = mock.AsyncMock()
        with mock.patch.object(R, "compact_session", compact):
            run = R.Run("p1", "chat", "Claude")
            asyncio.run(self._ask(run, self.project(), "hi"))
        self.assertEqual(run.usage["ctx"], 1005)  # the result says 900000 (the sum over all turns of one answer): that is not the conversation
        compact.assert_not_called()

    def test_a_really_long_conversation_is_compacted_late(self):
        compact = mock.AsyncMock()
        with mock.patch.object(R, "compact_session", compact), mock.patch.object(N, "NATIVE_RESET_TOKENS", 500):
            asyncio.run(self._ask(R.Run("p1", "chat", "Claude"), self.project(), "hi"))
        compact.assert_awaited_once()
        self.assertNotIn("p1", N.SESSIONS)  # the live process is closed before the summary starts a fresh session

    def test_idle_processes_are_closed(self):
        self.ask(self.project(), "hi")
        self.assertIn("p1", N.SESSIONS)
        N.SESSIONS["p1"].last = time.time() - N.IDLE_SECONDS - 5
        self.assertEqual(N.reap(), ["p1"])
        self.assertNotIn("p1", N.SESSIONS)

    def test_everything_is_allowed_for_an_editable_project(self):
        self.ask(self.project(), "hi")
        a = self.spawned[0]
        self.assertEqual(a[a.index("--permission-mode") + 1], "bypassPermissions")  # no command ever waits for an approval nobody can give
        self.assertNotIn("acceptEdits", a)

    def test_a_restarted_conversation_is_told_to_read_files_again(self):
        out = self.ask(self.project(sessionId="OLD"), "continue")
        self.assertIn("Read a file again before you Edit it", out)
        new = self.ask(self.project(), "hello")  # a brand-new conversation has nothing to re-read
        self.assertNotIn("Read a file again", new)

    def test_denied_tools_are_logged(self):
        events = []
        real_act = N.activity

        async def spy(pid, kind, k, t):
            events.append((k, t))
        denied = FAKE.replace('"duration_ms": 5}', '"duration_ms": 5, "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "rm x"}}]}')
        self.fake.write_text(denied, encoding="utf-8")
        with mock.patch.object(N, "activity", side_effect=spy):
            self.ask(self.project(), "hi")
        self.assertTrue(any(k == "error" and "denied: Bash" in t for k, t in events))

    def test_readonly_project_cannot_edit(self):
        self.ask(self.project(meta={"readonly": True}), "hi")
        a = self.spawned[0]
        self.assertNotIn("bypassPermissions", a)
        self.assertIn("--disallowedTools", a)

    def test_errors_are_raised_and_the_process_stays(self):
        async def go():
            run = R.Run("p1", "chat", "Claude")
            try:
                await N.ask(run, self.project(), "boom", rules="R", world="W", recent="")
            except R.ClaudeError as e:
                return str(e), "p1" in N.SESSIONS
        msg, alive = asyncio.run(go())
        self.assertIn("it broke", msg)
        self.assertTrue(alive)


class Wiring(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 12), "the agent service needs Python 3.12")
    def test_photos_reach_the_devops_and_tests_chats(self):
        """A photo / screenshot sent in the DevOps or Tests chat is saved next to Claude's working folder and named in the message (it used to be dropped)."""
        import base64, tempfile
        from services.agent import app as A
        png = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 40).decode()
        with tempfile.TemporaryDirectory() as t:
            base = Path(t) / "deploy"
            got = A.save_images({"workDir": t}, [{"data": png}, {"data": "junk"}], base)
            self.assertEqual(len(got), 1)
            self.assertTrue(Path(got[0]).is_absolute() and Path(got[0]).is_file() and Path(got[0]).parent == base / "attach")  # absolute: Claude runs in another folder
            rel = A.save_images({"workDir": t}, [{"data": png}])
            self.assertTrue(rel[0].startswith(".immersa_cache/attach/"))  # the architecture chat keeps working from the project folder
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn("if not text and not b.images:", src)  # a picture alone is a message

    def test_the_chat_uses_it_and_new_chat_ends_it(self):
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn("NT.ask(run, p, ask, rules=native_rules(p)", src)
        self.assertIn("hint=await _hint(p, ask, know=False)", src)
        self.assertIn('"native": NT.NATIVE_ON', src)
        self.assertIn("NT.close(NT.key_of(pid, ch))", src)
        self.assertIn("chan=ch, cwd=str(t.w), tools=DT.CLAUDE_TOOLS", src)  # DevOps and Tests chats are native too
        self.assertIn("if NT.NATIVE_ON:", src)

    def test_rules_tell_claude_to_act_directly_and_keep_the_board_blocks(self):
        try:
            from services.agent import prompts as P
        except SyntaxError:
            self.skipTest("needs Python 3.12")
        r = P.NATIVE_RULES
        self.assertIn("no separate plan", r)
        self.assertNotIn("PLAN MODE", r)
        self.assertIn("stack-json", P.blocks_help())


if __name__ == "__main__":
    unittest.main()
