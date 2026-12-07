"""Token economy: model sizing, thinking budget, relevant files, the usage meter."""
import json
import unittest

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import economy as EC  # noqa: E402


class Sizing(unittest.TestCase):
    def test_small_plan(self):
        lv, _ = EC.plan_size("1. Fix the typo in README.md\n2. Done")
        self.assertEqual(lv, "small")

    def test_sensitive_area_is_never_small(self):
        lv, why = EC.plan_size("1. Change the payment flow in billing.py")
        self.assertNotEqual(lv, "small")
        self.assertIn("sensitive", why)

    def test_big_plan_is_large(self):
        plan = "\n".join(f"{i}. Edit module{i}.py" for i in range(1, 12))
        self.assertEqual(EC.plan_size(plan)[0], "large")

    def test_parse_level(self):
        self.assertEqual(EC.parse_level('ok {"level":"medium","why":"two files"} ok'), ("medium", "two files"))
        self.assertIsNone(EC.parse_level('{"level":"huge"}'))
        self.assertIsNone(EC.parse_level("no json"))
        self.assertIsNone(EC.parse_level(None))
        self.assertIsNone(EC.parse_level("{broken"))

    def test_router_prompt_is_bounded(self):
        self.assertLess(len(EC.router_prompt("x" * 5000, "y" * 9000)), 4500)


class Thinking(unittest.TestCase):
    def test_caps(self):
        self.assertIsNone(EC.thinking_cap("edit", "large"))
        self.assertEqual(EC.thinking_cap("read", None), "8000")
        self.assertEqual(EC.thinking_cap("none", "medium"), "8000")
        self.assertEqual(EC.thinking_cap("edit", "medium"), "10000")
        self.assertEqual(EC.thinking_cap("edit", "small"), "4000")  # a small local fix: short thinking


class Relevant(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "auth").mkdir()
        (self.d / "auth" / "login.py").write_text("x")
        (self.d / "feed.py").write_text("x")
        (self.d / "README.md").write_text("x")

    def test_path_words_rank_files(self):
        cm = {"files": [{"p": "auth/login.py", "l": "py"}, {"p": "feed.py", "l": "py"}, {"p": "README.md", "l": "md"}]}
        r = EC.relevant_files({"workDir": str(self.d)}, cm, "the login page is broken")
        self.assertEqual(r[0], "auth/login.py")
        self.assertNotIn("README.md", r)

    def test_modules_of_the_logic_world_count(self):
        p = {"workDir": str(self.d), "meta": {"logic": {"modules": [{"name": "Feed ranking", "purpose": "orders profiles", "files": ["feed.py"], "functions": []}]}}}
        self.assertEqual(EC.relevant_files(p, {"files": []}, "ranking of profiles")[:1], ["feed.py"])

    def test_missing_files_and_empty_text(self):
        p = {"workDir": str(self.d), "meta": {"logic": {"modules": [{"name": "Ghost", "files": ["nope.py"]}]}}}
        self.assertEqual(EC.relevant_files(p, None, "ghost"), [])
        self.assertEqual(EC.relevant_files(p, None, ""), [])

    def test_hint_text(self):
        self.assertEqual(EC.files_hint([]), "")
        self.assertIn("- a.py", EC.files_hint(["a.py"]))


class Meter(unittest.TestCase):
    def setUp(self):
        self.old = EC.USAGE
        EC.USAGE = Path(tempfile.mkdtemp()) / "usage.jsonl"

    def tearDown(self):
        EC.USAGE = self.old

    def test_empty_usage_is_not_recorded(self):
        EC.record("p", "chat", {})
        self.assertFalse(EC.USAGE.exists())

    def test_record_and_summary(self):
        EC.record("p1", "chat", {"in": 1000, "out": 50, "cost": 0.01, "model": "m"})
        EC.record("p2", "chat", {"in": 10, "out": 5, "cost": 0.001, "model": "m"})
        s = EC.summary("p1")
        self.assertTrue(s)
        self.assertEqual(len(EC.USAGE.read_text().splitlines()), 2)
        row = json.loads(EC.USAGE.read_text().splitlines()[0])
        self.assertEqual((row["pid"], row["in"], row["out"]), ("p1", 1000, 50))

    def test_broken_lines_are_skipped(self):
        EC.USAGE.write_text("not json\n")
        EC.record("p", "chat", {"in": 5, "out": 1})
        EC.summary()


if __name__ == "__main__":
    unittest.main()
