"""immersa-devops server: full access to the registered server, audited."""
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

from services.agent import devtool as DT  # noqa: E402


class ServerShell(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        self.sent = []

        async def ssh(holder, cmd, timeout=300, on_line=None, keep=400):
            self.sent.append((cmd, timeout))
            return 0, "result of: " + cmd
        self.patches = [mock.patch.object(DT.O, "ssh", side_effect=ssh), mock.patch.object(DT.O, "state", return_value={"hostId": "h1"})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_it(self, rest):
        return asyncio.run(DT.server_shell(self.w, rest))

    def test_runs_the_command_on_the_server(self):
        code, out = self.run_it(["sudo docker exec vrsb-edge grep -rn be-friends /etc/caddy/"])
        self.assertEqual(code, 0)
        self.assertEqual(self.sent[0][0], "sudo docker exec vrsb-edge grep -rn be-friends /etc/caddy/")
        self.assertIn("result of:", out)

    def test_loose_words_are_quoted_back_into_one_safe_command(self):
        self.run_it(["echo", "a b", "c;d"])
        self.assertEqual(self.sent[0][0], "echo 'a b' 'c;d'")

    def test_every_command_is_audited(self):
        self.run_it(["ls ~/vrsb-edge/sites"])
        log = (self.w / "server-audit.log").read_text(encoding="utf-8")
        self.assertIn("RUN  ls ~/vrsb-edge/sites", log)
        self.assertIn("EXIT 0", log)

    def test_needs_a_command_and_a_registered_server(self):
        self.assertEqual(self.run_it([])[0], 1)
        with mock.patch.object(DT.O, "state", return_value={}):
            code, out = self.run_it(["ls"])
        self.assertEqual(code, 1)
        self.assertIn("no server is registered", out)
        self.assertEqual(self.sent, [])

    def test_silent_commands_still_answer(self):
        async def quiet(holder, cmd, timeout=300, on_line=None, keep=400):
            return 3, ""
        with mock.patch.object(DT.O, "ssh", side_effect=quiet):
            code, out = self.run_it(["false"])
        self.assertEqual(code, 3)
        self.assertIn("exit code 3", out)

    def test_help_and_the_devops_chat_know_it(self):
        self.assertIn("server <command>", DT.HELP)
        self.assertIn("vrsb-edge", DT.HELP)
        src = (ROOT / "services/agent/app.py").read_text(encoding="utf-8")
        self.assertIn("FULL ACCESS to the server", src)

    def test_it_is_reachable_through_the_cli_dispatcher(self):
        src = (ROOT / "services/agent/devtool.py").read_text(encoding="utf-8")
        self.assertIn('if cmd == "server":', src)
        self.assertIn("server_shell(t.w, rest, holder, on_line)", src)


if __name__ == "__main__":
    unittest.main()
