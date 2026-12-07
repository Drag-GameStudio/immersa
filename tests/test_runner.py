"""Claude runner: permissions per task kind, auth error detection, the context thresholds that keep long chats cheap."""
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

from services.agent import runner as R  # noqa: E402
from shared import config as CFG  # noqa: E402


class Permissions(unittest.TestCase):
    def test_exact_tool_list_allows_only_those(self):
        a = R.perm_args("tools", ["Read", "Bash(immersa-devops:*)"])
        self.assertIn("--allowedTools", a)
        self.assertEqual(a[a.index("--allowedTools") + 1], "Read,Bash(immersa-devops:*)")
        self.assertEqual(a[a.index("--permission-mode") + 1], "default")
        self.assertIn("NotebookEdit", a[a.index("--disallowedTools") + 1])

    def test_read_mode_cannot_write(self):
        a = R.perm_args("read")
        dis = a[a.index("--disallowedTools") + 1]
        for t in ("Edit", "Write", "Bash"):
            self.assertIn(t, dis)
        self.assertNotIn("bypassPermissions", a)

    def test_none_mode_has_no_tools_at_all(self):
        a = R.perm_args("none")
        for t in ("Read", "Grep", "Bash", "WebSearch", "Task"):
            self.assertIn(t, a[a.index("--disallowedTools") + 1])

    def test_edit_mode_default_is_not_bypass(self):
        if not R.FULL_ACCESS:
            self.assertEqual(R.perm_args(True), ["--permission-mode", "acceptEdits"])

    def test_edit_true_equals_edit(self):
        self.assertEqual(R.perm_args(True), R.perm_args("edit"))


class Auth(unittest.TestCase):
    def test_marks(self):
        for s in ("Failed to authenticate", "OAuth session expired", "Please run /login", "credit balance is too low", "Invalid API key"):
            self.assertTrue(R.is_auth_error(s), s)
        self.assertFalse(R.is_auth_error("syntax error in app.py"))
        self.assertFalse(R.is_auth_error(""))
        self.assertFalse(R.is_auth_error(None))


class Thresholds(unittest.TestCase):
    def test_chat_sessions_are_reset_before_the_architecture_one(self):
        self.assertGreater(CFG.CHAN_RESET_TOKENS, 8000)
        self.assertLess(CFG.CHAN_RESET_TOKENS, CFG.SESSION_RESET_TOKENS)

    def test_runner_uses_the_last_turn_not_the_sum(self):
        src = (ROOT / "services" / "agent" / "runner.py").read_text(encoding="utf-8")
        self.assertIn('run.usage["ctx"]', src)
        self.assertIn("ctx_now > CHAN_RESET_TOKENS", src)
        self.assertIn("ctx_now > SESSION_RESET_TOKENS", src)

    def test_channels(self):
        self.assertEqual(set(R.CHANNELS), {"arch", "devops", "tests"})


class Describe(unittest.TestCase):
    def test_tool_descriptions_show_the_argument(self):
        s = R.describe_tool({"name": "Bash", "input": {"command": "immersa-devops ps"}}, "/tmp")
        self.assertIn("immersa-devops ps", s)
        self.assertIn("aaa", R.describe_tool({"name": "Read", "input": {"file_path": "/x/" + "a" * 50}}, "/x"))


class Run(unittest.TestCase):
    def test_info(self):
        r = R.Run("pid", "chat", "Title")
        i = r.info()
        self.assertEqual((i["kind"], i["title"]), ("chat", "Title"))
        self.assertTrue(r.server_ok)


if __name__ == "__main__":
    unittest.main()
