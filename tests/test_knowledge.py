"""Project knowledge kept between Claude runs (no AI): what earlier editing runs changed, shown to the next run so it does not explore again."""
import asyncio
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

from services.agent import knowledge as K  # noqa: E402
from services.agent import runner as R  # noqa: E402


def project():
    d = Path(tempfile.mkdtemp())
    (d / "app").mkdir()
    (d / "app" / "old.py").write_text("x = 1\n")
    past = time.time() - 3600
    os.utime(d / "app" / "old.py", (past, past))
    return d


class Knowledge(unittest.TestCase):
    def test_a_run_is_remembered_with_files_and_note(self):
        d = project()
        t0 = time.time() * 1000
        time.sleep(0.05)
        (d / "app" / "users.py").write_text("def a(): pass\n")
        (d / "package-lock.json").write_text("{}")  # noise
        (d / "node_modules").mkdir()
        (d / "node_modules" / "x.js").write_text("1")
        K.learn(str(d), "approve", t0, "- Added the users endpoint\n- Run it with uvicorn\n\nmore text")
        h = K.hint(str(d))
        self.assertIn("app/users.py", h)
        self.assertIn("Added the users endpoint Run it with uvicorn", h)
        self.assertNotIn("old.py", h)
        self.assertNotIn("package-lock", h)
        self.assertNotIn("node_modules", h)
        self.assertIn("do not re-explore", h)

    def test_nothing_changed_means_nothing_remembered(self):
        d = project()
        K.learn(str(d), "chat", time.time() * 1000 + 1000, "answer only")
        self.assertEqual(K.hint(str(d)), "")
        self.assertFalse((d / ".immersa_cache" / "knowledge.json").exists())

    def test_log_is_bounded_and_hot_files_counted(self):
        d = project()
        for i in range(K.KEEP + 5):
            t0 = time.time() * 1000
            time.sleep(0.01)
            (d / "app" / "main.py").write_text(f"v={i}\n")
            K.learn(str(d), "approve", t0, f"change {i}")
        data = K.load(str(d))
        self.assertEqual(len(data["log"]), K.KEEP)
        self.assertEqual(data["hot"]["app/main.py"], K.KEEP + 5)
        h = K.hint(str(d))
        self.assertIn("change %d" % (K.KEEP + 4), h)
        self.assertNotIn("change 0 ", h)
        self.assertIn("Files changed most often: app/main.py", h)
        self.assertLessEqual(len(h), 1800)

    def test_broken_or_missing_state_is_harmless(self):
        self.assertEqual(K.hint(None), "")
        d = project()
        (d / ".immersa_cache").mkdir()
        (d / ".immersa_cache" / "knowledge.json").write_text("{not json")
        self.assertEqual(K.hint(str(d)), "")
        K.learn(str(d / "nope"), "x", 0, "r")  # no raise


class Wiring(unittest.TestCase):
    def test_editing_run_learns_and_reading_run_does_not(self):
        tmp = Path(tempfile.mkdtemp())
        proj = project()
        real = R.subprocess.Popen

        def fake(args, **kw):
            (proj / "app" / "new.py").write_text("y = 2\n")
            return real([sys.executable, "-c", "import sys;sys.stdin.read();print('{\"type\":\"result\",\"subtype\":\"success\",\"result\":\"Did it\"}')"], **kw)
        p = {"id": "p", "workDir": str(proj), "meta": {}}
        with mock.patch.object(R, "activity", mock.AsyncMock()), mock.patch.object(R, "call", mock.AsyncMock()), mock.patch.object(R.EC, "USAGE", tmp / "u.jsonl"), \
                mock.patch.object(R, "probe_flags", return_value=set()), mock.patch.object(R.subprocess, "Popen", side_effect=fake):
            asyncio.run(R.run_claude(R.Run("p", "chat", "t"), p, "go", "read", session=False))
            self.assertEqual(K.hint(str(proj)), "")
            asyncio.run(R.run_claude(R.Run("p", "approve", "t"), p, "go", "edit", session=False))
        self.assertIn("app/new.py", K.hint(str(proj)))
        self.assertIn("Did it", K.hint(str(proj)))

    def test_hint_is_put_in_front_of_the_prompts(self):
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn('(K.hint(p.get("workDir")) if know else "") + files', src)


if __name__ == "__main__":
    unittest.main()
