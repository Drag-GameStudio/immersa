"""Token optimization: the meter (turns, cache), the per-run cost cap, the report, output limits, and that the expensive runs get their context up front."""
import asyncio
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import economy as EC  # noqa: E402
from services.agent import runner as R  # noqa: E402

FAKE = textwrap.dedent('''
    import json, sys, time
    sys.stdin.read()
    out = lambda o: print(json.dumps(o), flush=True)
    out({"type": "system", "subtype": "init", "model": "claude-sonnet-5-5", "session_id": "s1"})
    n, per_turn_out = int(sys.argv[1]), int(sys.argv[2])
    for i in range(n):
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": "step %d" % i}],
             "usage": {"input_tokens": 100, "cache_read_input_tokens": 20000, "cache_creation_input_tokens": 500, "output_tokens": per_turn_out}}})
        time.sleep(0.05)
    out({"type": "result", "subtype": "success", "result": "done", "total_cost_usd": 0.25, "duration_ms": 1,
         "usage": {"input_tokens": 100 * n, "cache_read_input_tokens": 20000 * n, "cache_creation_input_tokens": 500, "output_tokens": per_turn_out * n}})
    time.sleep(30 if n > 50 else 0)
''')


class Meter(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "fake_claude.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.usage = self.tmp / "usage.jsonl"
        self.patches = [mock.patch.object(EC, "USAGE", self.usage), mock.patch.object(R, "activity", mock.AsyncMock()), mock.patch.object(R, "call", mock.AsyncMock()),
                        mock.patch.object(R, "probe_flags", return_value=set())]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_fake(self, kind, turns, out_tokens):
        real = R.subprocess.Popen
        argv = [sys.executable, str(self.fake), str(turns), str(out_tokens)]
        run = R.Run("p1", kind, "t")
        project = {"id": "p1", "workDir": str(self.tmp), "meta": {}}
        with mock.patch.object(R.subprocess, "Popen", side_effect=lambda args, **kw: real(argv, **kw)):
            try:
                res = asyncio.run(R.run_claude(run, project, "go", "read", session=False))
                return run, res, None
            except R.ClaudeError as e:
                return run, None, str(e)

    def test_turns_and_cache_are_recorded(self):
        run, res, err = self.run_fake("chat", 3, 10)
        self.assertEqual(res, "done")
        self.assertEqual(run.usage["turns"], 3)
        row = json.loads(self.usage.read_text().splitlines()[-1])
        self.assertEqual((row["turns"], row["cache_read"], row["cache_write"]), (3, 60000, 500))
        self.assertEqual(row["cost"], 0.25)

    def test_a_run_is_never_stopped_for_its_dollar_estimate(self):
        # 3 turns x 100k output tokens = ~$4.5 at API prices: on a subscription that figure says nothing about the plan, so nothing stops the run
        with mock.patch.dict(os.environ, {"IMMERSA_RUN_BUDGET_SCALE": "1"}):  # not even when the old switch is set
            run, res, err = self.run_fake("chat", 3, 100_000)
        self.assertFalse(run.budget_hit)
        self.assertIsNone(err)
        self.assertIsNotNone(res)

    def test_caps_are_off_unless_asked_for(self):
        env = {k: v for k, v in os.environ.items() if k != "IMMERSA_RUN_BUDGET_SCALE"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(EC.budget("chat"), 0.0)  # $ is only an estimate on a subscription: no caps by default
        with mock.patch.dict(os.environ, {"IMMERSA_RUN_BUDGET_SCALE": "1"}):
            self.assertEqual(EC.budget("chat"), EC.BUDGETS["chat"])
        with mock.patch.dict(os.environ, {"IMMERSA_RUN_BUDGET_SCALE": "2"}):
            self.assertEqual(EC.budget("chat"), EC.BUDGETS["chat"] * 2)
        with mock.patch.dict(os.environ, {"IMMERSA_RUN_BUDGET_SCALE": "oops"}):
            self.assertEqual(EC.budget("chat"), 0.0)


class Counting(unittest.TestCase):
    def test_a_call_printed_as_several_events_is_counted_once(self):
        u = {"model": "claude-sonnet-5-5"}
        mu = {"input_tokens": 10, "cache_read_input_tokens": 100_000, "output_tokens": 200}
        for _ in range(3):  # thinking + text + a tool call of the SAME response
            EC.count_turn(u, mu, "msg_1")
        one = EC.turn_cost("sonnet", mu)
        self.assertAlmostEqual(u["est"], one)
        self.assertEqual(u["turns"], 1)
        EC.count_turn(u, mu, "msg_2")
        self.assertAlmostEqual(u["est"], 2 * one)
        self.assertEqual(u["turns"], 2)
        EC.count_turn(u, mu, None)  # no id: counted as its own call
        EC.count_turn(u, mu, None)
        self.assertEqual(u["turns"], 4)

    def test_the_last_event_of_a_call_has_the_final_usage(self):
        u = {"model": "sonnet"}
        EC.count_turn(u, {"output_tokens": 5}, "m")
        EC.count_turn(u, {"output_tokens": 500}, "m")
        self.assertAlmostEqual(u["est"], 500 * 10 / 1e6)

    def test_a_message_reports_its_own_calls_not_the_conversation_totals(self):
        u = {"model": "sonnet"}
        EC.count_turn(u, {"input_tokens": 10, "cache_read_input_tokens": 1000, "output_tokens": 50}, "a")
        EC.count_turn(u, {"input_tokens": 10, "cache_read_input_tokens": 1200, "cache_creation_input_tokens": 100, "output_tokens": 70}, "b")
        tin, tout, cost = EC.own_totals(u)
        self.assertEqual((tin, tout), (10 + 1000 + 10 + 1200 + 100, 120))
        self.assertAlmostEqual(cost, round(u["est"], 6))
        self.assertIsNone(EC.own_totals({}))

    def test_cache_writes_are_priced_by_their_lifetime(self):
        w5 = EC.turn_cost("claude-sonnet-4-6", {"cache_creation_input_tokens": 100_000, "cache_creation": {"ephemeral_5m_input_tokens": 100_000}})
        w1h = EC.turn_cost("claude-sonnet-4-6", {"cache_creation_input_tokens": 100_000, "cache_creation": {"ephemeral_1h_input_tokens": 100_000}})
        plain = EC.turn_cost("claude-sonnet-4-6", {"cache_creation_input_tokens": 100_000})
        self.assertAlmostEqual(w5, 0.375)   # 1.25x of $3/M
        self.assertAlmostEqual(w1h, 0.6)    # 2x
        self.assertAlmostEqual(plain, w5)   # unknown lifetime: the 5-minute price
        self.assertAlmostEqual(EC.turn_cost("claude-sonnet-4-6", {"cache_read_input_tokens": 1_000_000}), 0.3)  # a read is 0.1x


class Prices(unittest.TestCase):
    def test_families(self):
        self.assertEqual(EC.family("claude-haiku-5-5"), "haiku")
        self.assertEqual(EC.family("claude-sonnet-5-5"), "sonnet")
        self.assertEqual(EC.family("claude-opus-5-5"), "opus")
        self.assertEqual(EC.family(""), "sonnet")

    def test_cached_input_is_cheap_and_output_is_dear(self):
        fresh = EC.turn_cost("claude-sonnet-4-6", {"input_tokens": 100_000})
        cached = EC.turn_cost("claude-sonnet-4-6", {"cache_read_input_tokens": 100_000})
        self.assertAlmostEqual(cached * 10, fresh)
        self.assertGreater(EC.turn_cost("claude-sonnet-4-6", {"output_tokens": 1000}), EC.turn_cost("claude-sonnet-4-6", {"input_tokens": 1000}))
        self.assertLess(EC.turn_cost("claude-haiku-4-5", {"input_tokens": 1000}), EC.turn_cost("claude-sonnet-4-6", {"input_tokens": 1000}))


class Report(unittest.TestCase):
    def setUp(self):
        self.f = Path(tempfile.mkdtemp()) / "usage.jsonl"
        now = int(time.time())
        rows = [{"ts": now, "pid": "a", "kind": "tests", "in": 1000, "out": 10, "cost": 1.0, "turns": 40, "cache_read": 900},
                {"ts": now, "pid": "a", "kind": "tests", "in": 1000, "out": 10, "cost": 0.5, "turns": 20, "cache_read": 500},
                {"ts": now, "pid": "b", "kind": "chat", "in": 100, "out": 5, "cost": 0.2},
                {"ts": now - 90 * 86400, "pid": "a", "kind": "approve", "in": 1, "out": 1, "cost": 9.0}]  # too old
        self.f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        self.p = mock.patch.object(EC, "USAGE", self.f)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_report_per_kind(self):
        r = EC.report(30)
        self.assertEqual([k["kind"] for k in r["kinds"]], ["tests", "chat"])  # dearest first, old rows ignored
        t = r["kinds"][0]
        self.assertEqual((t["runs"], t["cost"], t["avg"], t["avgTurns"], t["cacheHit"]), (2, 1.5, 0.75, 30.0, 0.7))
        self.assertIsNone(r["kinds"][1]["avgTurns"])  # old rows without the counters
        self.assertEqual(r["total"], 1.7)

    def test_report_for_one_project(self):
        self.assertEqual([k["kind"] for k in EC.report(30, "b")["kinds"]], ["chat"])

    def test_estimate_is_the_median_of_recent_runs(self):
        self.assertEqual(EC.estimate("tests"), 1.0)  # median of [0.5, 1.0] picks the upper middle
        self.assertIsNone(EC.estimate("nothing"))


class Wiring(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_bash_output_is_limited(self):
        self.assertEqual(R.ECON_ENV["BASH_MAX_OUTPUT_LENGTH"], "10000")
        self.assertIn("**ECON_ENV", self.read("services/agent/runner.py"))

    def test_tests_writer_gets_the_endpoint_code_up_front_and_fewer_turns(self):
        src = self.read("services/agent/app.py")
        body = src[src.index("async def tests_write_run"):src.index("async def moretests_run")]
        self.assertIn("DT.code_snippets", body)
        self.assertIn("max_turns=45", body)
        self.assertNotIn("max_turns=70", body)

    def test_implementation_gets_the_relevant_files(self):
        src = self.read("services/agent/app.py")
        self.assertIn("implement_prompt(p, pl, spec_text(p)) + await _hint(", src)

    def test_every_claude_chat_and_test_prompt_carries_the_tool_tips(self):
        src = self.read("services/agent/app.py")
        self.assertGreaterEqual(src.count("TOOL_TIPS"), 5)  # the definition + tests writer, add-tests, fix-tests, chats
        self.assertIn("NEVER nested braces", src)
        self.assertEqual(src.count("@TIPS@"), 3)  # two templates + the one replace

    def test_cheap_first_is_opt_in_and_escalates(self):
        from shared import config as CFG
        self.assertFalse(CFG.CHEAP_FIRST)
        src = self.read("services/agent/app.py")
        body = src[src.index("async def fixtests_run"):src.index("async def cloud_run")]
        self.assertIn("[LIGHT, FAST] if CHEAP_FIRST", body)
        self.assertIn("trying again with", body)

    def test_report_endpoints(self):
        self.assertIn("/api/usage/report", self.read("services/gateway/app.py"))
        self.assertIn('"/usage/report"', self.read("services/agent/app.py"))


if __name__ == "__main__":
    unittest.main()


class ArchitectureChat(unittest.TestCase):
    def test_the_architecture_chat_has_a_turn_cap_and_compacts_earlier(self):
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn('"read", model=FAST, max_turns=30)', src)
        from shared import config as CFG
        self.assertEqual(CFG.SESSION_RESET_TOKENS, 45000)
        self.assertGreater(CFG.SESSION_RESET_TOKENS, CFG.CHAN_RESET_TOKENS)  # the side chats still reset first


class CacheLifetime(unittest.TestCase):
    """1-hour cache for what is resumed after a pause, the cheap 5-minute cache for what is never read again."""

    def test_resumed_chats_and_long_builds_get_an_hour(self):
        for kind in ("chat", "approve"):
            self.assertEqual(R.cache_ttl(kind, True), "1h")
        for kind in ("oracle", "docker", "deploy", "local"):
            self.assertEqual(R.cache_ttl(kind, False), "1h")

    def test_one_shot_runs_get_five_minutes(self):
        for kind in ("tests", "moretests", "fixtests", "analyze_ai", "logic", "hygiene"):
            self.assertEqual(R.cache_ttl(kind, False), "5m")

    def test_one_value_can_be_forced(self):
        with mock.patch.dict(os.environ, {"IMMERSA_CACHE_TTL": "1h"}):
            self.assertEqual(R.cache_ttl("tests", False), "1h")
        with mock.patch.dict(os.environ, {"IMMERSA_CACHE_TTL": "5m"}):
            self.assertEqual(R.cache_ttl("chat", True), "5m")
        with mock.patch.dict(os.environ, {"IMMERSA_CACHE_TTL": "forever"}):
            self.assertEqual(R.cache_ttl("chat", True), "1h")  # unknown value = automatic

    def test_the_setting_reaches_the_claude_process(self):
        seen = {}
        real = R.subprocess.Popen

        def spy(args, **kw):
            seen["env"] = kw["env"]
            return real([sys.executable, "-c", "import sys;sys.stdin.read();print('{\"type\":\"result\",\"subtype\":\"success\",\"result\":\"ok\"}')"], **kw)
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(R, "activity", mock.AsyncMock()), mock.patch.object(R, "call", mock.AsyncMock()), mock.patch.object(EC, "USAGE", tmp / "u.jsonl"), \
                mock.patch.object(R, "probe_flags", return_value=set()), mock.patch.object(R.subprocess, "Popen", side_effect=spy):
            run = R.Run("p1", "tests", "t")
            asyncio.run(R.run_claude(run, {"id": "p1", "workDir": str(tmp), "meta": {}}, "go", "read", session=False))
            self.assertEqual(seen["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"], "5m")
            run = R.Run("p1", "chat", "t")
            asyncio.run(R.run_claude(run, {"id": "p1", "workDir": str(tmp), "meta": {}}, "go", "read", session=True))
            self.assertEqual(seen["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"], "1h")

    def test_the_real_lifetime_of_cache_writes_is_recorded(self):
        usage = {"in": 5, "out": 1, "cost": 0.1, "cache_1h": 7000, "cache_5m": 0}
        f = Path(tempfile.mkdtemp()) / "u.jsonl"
        with mock.patch.object(EC, "USAGE", f):
            EC.record("p", "chat", usage)
            row = json.loads(f.read_text().splitlines()[-1])
            self.assertEqual((row["cache_1h"], row["cache_5m"]), (7000, 0))
            self.assertEqual(EC.report(1)["kinds"][0]["write1h"], 1.0)
