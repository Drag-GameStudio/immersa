"""The choice of the Claude model, and a project that always has a name."""
import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from shared import models as MD  # noqa: E402
from services.agent import economy as EC  # noqa: E402
from services.agent import native as NT  # noqa: E402
from services.agent import runner as RN  # noqa: E402


class Choice(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        m = mock.patch.multiple(MD, FILE=Path(t.name) / "models.json", CLAUDE_MODEL_FAST="sonnet", CLAUDE_MODEL_LIGHT="haiku", CLAUDE_MODEL_SMART="")
        m.start()
        self.addCleanup(m.stop)

    def test_auto_changes_nothing(self):
        self.assertEqual([MD.pick(x) for x in ("sonnet", "haiku", "", None)], ["sonnet", "haiku", "", None])

    def test_one_model_for_all_work_leaves_the_cheap_checks_alone(self):
        MD.save({"main": "claude-opus-5-6"})
        self.assertEqual([MD.pick(x) for x in ("sonnet", None, "haiku")], ["claude-opus-5-6", "claude-opus-5-6", "haiku"])

    def test_a_role_wins_over_the_model_for_everything(self):
        MD.save({"main": "claude-opus-5-6", "everyday": "claude-sonnet-5-6", "simple": "claude-haiku-4-5-20251001"})
        self.assertEqual([MD.pick(x) for x in ("sonnet", None, "haiku")], ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-4-5-20251001"])

    def test_strongest_is_not_the_cheap_model_chosen_for_everything(self):
        MD.save({"main": "claude-haiku-5-5"})
        self.assertEqual(MD.strongest(), "opus")
        self.assertEqual(MD.pick("opus"), "opus")  # a direct wish is not replaced
        MD.save({"hard": "claude-fable-5-2"})
        self.assertEqual(MD.strongest(), "claude-fable-5-2")

    def test_unknown_and_retired_models_are_refused(self):
        for bad in ("gpt-5", "claude-opus-4-1-20250805", "", None, "--dangerously", ["opus"]):
            with self.assertRaises(ValueError):
                MD.save({"main": bad})
        self.assertEqual(MD.load()["main"], "auto")

    def test_a_broken_file_means_auto(self):
        for text in ("{", "[]", '{"main": "nope", "hard": 5}'):
            MD.FILE.write_text(text, encoding="utf-8")
            self.assertEqual(set(MD.load().values()), {"auto"})

    def test_every_family_and_name(self):
        self.assertEqual({m["family"] for m in MD.MODELS}, {"fable", "opus", "sonnet", "haiku"})
        self.assertEqual(len({m["id"] for m in MD.MODELS}), len(MD.MODELS))
        self.assertEqual([MD.title(x) for x in ("claude-opus-4-5", "claude-opus-5", "claude-opus-5-5", "claude-sonnet-4-6[1m]", "sonnet")],
                         ["Opus 4.5", "Opus 5", "Opus 5.5", "Sonnet 4.6", "Sonnet 5.6"])

    def test_the_run_gets_the_chosen_model(self):
        """run_claude puts the choice on the command line; a retry keeps its own model."""
        MD.save({"main": "claude-opus-5-6"})
        seen = []

        def popen(args, **k):
            seen.append(args)
            raise OSError("no claude here")

        async def none(*a, **k):
            return None
        with tempfile.TemporaryDirectory() as d, mock.patch.object(RN.subprocess, "Popen", popen), mock.patch.object(RN, "activity", none), \
                mock.patch.object(RN, "lean_args", lambda *a: []), mock.patch.object(RN, "LOGS", Path(d)):
            for kw in ({}, {"_retried": True}):
                with self.assertRaises(RN.ClaudeError):
                    asyncio.run(RN.run_claude(RN.Run("p", "chat", "t"), {"id": "p", "workDir": d}, "hi", "none", model="sonnet", session=False, **kw))
        self.assertEqual([a[a.index("--model") + 1] for a in seen], ["claude-opus-5-6", "sonnet"])

    def test_the_live_chat_restarts_on_another_model(self):
        self.assertIn("lv.asked != model", (ROOT / "services/agent/native.py").read_text(encoding="utf-8"))
        self.assertIn("asked", NT.Live.__dataclass_fields__)


class Prices(unittest.TestCase):
    def test_a_model_is_priced_by_its_own_row(self):
        out = {"output_tokens": 1_000_000}
        self.assertEqual([EC.turn_cost(m, out) for m in ("claude-opus-5-6", "claude-opus-4-8", "claude-fable-5-2", "claude-opus-9")], [20, 25, 40, 20])

    def test_long_haiku_requests_cost_more(self):
        self.assertAlmostEqual(EC.turn_cost("claude-haiku-5-5", {"input_tokens": 100_000}), 0.01)
        self.assertAlmostEqual(EC.turn_cost("claude-haiku-5-5", {"input_tokens": 200_000}), 0.10)


class Names(unittest.TestCase):
    def test_no_screen_makes_a_project_without_a_name(self):
        for f in ("web-src/src/pc/worlds.jsx", "web-src/src/vr/engine.js", "web-src/src/vr/worlds3d.js"):
            self.assertIsNone(re.search(r"C\.newProject\((\)|'New project')", (ROOT / f).read_text(encoding="utf-8")), f)

    def test_the_gateway_refuses_an_empty_name(self):
        from services.gateway import app as G

        class Req:
            def __init__(self, title):
                self.title = title

            async def json(self):
                return {"title": self.title}
        sent = []

        async def call(service, method, path, **k):
            sent.append(k.get("json"))
            return {"id": "x"}
        with mock.patch.object(G, "call", call):
            for bad in (None, "", "  \n "):
                with self.assertRaises(G.AppError):
                    asyncio.run(G.create_project(Req(bad)))
            self.assertEqual(sent, [])
            asyncio.run(G.create_project(Req("  Coffee   bot ")))
        self.assertEqual(sent[0], {"title": "Coffee bot"})


if __name__ == "__main__":
    unittest.main()
