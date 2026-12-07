"""'Add tests for latest changes': what counts as changed, and that the new run kind is wired everywhere (UI button, gateway, agent, channel)."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from services.agent import devtool as DT
from services.agent import runner as R

ROOT = Path(__file__).resolve().parent.parent


def put(d: Path, rel: str, age_s: float):
    f = d / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x")
    t = time.time() - age_s
    os.utime(f, (t, t))


class ChangedFiles(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.since = int((time.time() - 100) * 1000)  # the tests were written 100 s ago

    def test_only_code_newer_than_the_tests(self):
        put(self.d, "app/old.py", 500)
        put(self.d, "app/new.py", 10)
        put(self.d, "web/page.tsx", 5)
        put(self.d, "README.md", 1)  # not code
        self.assertEqual(sorted(DT.changed_files(str(self.d), self.since)), ["app/new.py", "web/page.tsx"])

    def test_noise_folders_are_skipped(self):
        for rel in ("node_modules/x/a.js", ".git/hooks/a.py", ".immersa_cache/deploy/a.py", "__pycache__/a.py", "dist/a.js", "venv/a.py"):
            put(self.d, rel, 1)
        self.assertEqual(DT.changed_files(str(self.d), self.since), [])

    def test_newest_first_and_limited(self):
        for i in range(10):
            put(self.d, f"m{i}.py", 50 - i * 4)
        got = DT.changed_files(str(self.d), self.since, limit=3)
        self.assertEqual(got, ["m9.py", "m8.py", "m7.py"])

    def test_the_file_written_together_with_the_tests_is_not_new(self):
        put(self.d, "app/x.py", 99.5)  # within 2 s of the tests
        self.assertEqual(DT.changed_files(str(self.d), self.since), [])

    def test_no_tests_yet_or_no_folder_means_nothing(self):
        put(self.d, "a.py", 1)
        self.assertEqual(DT.changed_files(str(self.d), None), [])
        self.assertEqual(DT.changed_files("", self.since), [])
        self.assertEqual(DT.changed_files(str(self.d / "missing"), self.since), [])


class Wiring(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_run_kind_is_known_everywhere(self):
        self.assertEqual(R.chan_of("moretests"), "tests")
        self.assertIn('"moretests"', self.read("services/gateway/app.py"))
        agent = self.read("services/agent/app.py")
        self.assertIn('kind == "moretests"', agent)
        self.assertIn('"moretests": "Claude is adding tests', agent)

    def test_button_in_the_tests_tab_and_in_the_built_ui(self):
        self.assertIn("runTask('moretests')", self.read("web-src/src/pc/Tests.jsx"))
        built = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web" / "app").glob("*.js"))
        self.assertIn("moretests", built)

    def test_prompt_only_adds_and_never_rewrites(self):
        src = self.read("services/agent/app.py")
        body = src[src.index("async def moretests_run"):src.index("DEVOPS_CHAT = ")]
        for must in ("ADD tests with Edit", "never rewrite the file", "never change or delete existing tests", "do NOT duplicate"):
            self.assertIn(must, body)
        self.assertIn("Nothing new to cover", body)  # no Claude run (no tokens) when everything is covered
        self.assertIn("no saved tests yet", body)


if __name__ == "__main__":
    unittest.main()
