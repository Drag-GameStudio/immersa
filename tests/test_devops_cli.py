"""The immersa-devops command Claude uses, the DevOps tool list and the rules of the deploy flow (guards against regressions fixed once)."""
import ast
import io
import json
import re
import unittest
from unittest import mock

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import devtool as DT  # noqa: E402

TOOL = ROOT / "tools" / "immersa_devops.py"


def run_cli(argv, env=None):
    """Run tools/immersa_devops.py in-process with a fake agent; returns the JSON body it posted."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("immersa_devops_cli", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sent = {}

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"text": "ok", "code": 0}).encode()

    class Opener:
        def open(self, req, timeout=0):
            sent["url"], sent["body"] = req.full_url, json.loads(req.data.decode())
            return Resp()
    e = {"IMMERSA_PID": "p1", "IMMERSA_TARGET": "oracle", **(env or {})}
    with mock.patch.dict(os.environ, e, clear=False), mock.patch.object(sys, "argv", ["immersa-devops", *argv]), \
            mock.patch.object(mod.urllib.request, "build_opener", lambda *a, **k: Opener()), mock.patch.object(sys, "stdout", mock.MagicMock()):
        rc = mod.main()
    return rc, sent


class Cli(unittest.TestCase):
    def test_default_target_comes_from_the_environment(self):
        rc, sent = run_cli(["ps"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent["body"], {"target": "oracle", "args": ["ps"]})
        self.assertTrue(sent["url"].endswith("/devops/p1/run"))

    def test_local_flag_picks_this_pc(self):
        _, sent = run_cli(["--local", "exec", "db", "psql -c 'select 1'"])
        self.assertEqual(sent["body"], {"target": "local", "args": ["exec", "db", "psql -c 'select 1'"]})

    def test_server_flag_picks_the_server(self):
        _, sent = run_cli(["--server", "logs"], {"IMMERSA_TARGET": "local"})
        self.assertEqual(sent["body"]["target"], "oracle")
        self.assertEqual(sent["body"]["args"], ["logs"])

    def test_flag_only_counts_first(self):
        _, sent = run_cli(["exec", "api", "--local"])
        self.assertEqual(sent["body"]["args"], ["exec", "api", "--local"])

    def test_refuses_outside_immersa(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("cli2", TOOL)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(sys, "stdout", mock.MagicMock()):
            self.assertEqual(mod.main(), 2)


class ToolList(unittest.TestCase):
    def test_chat_bash_is_never_stopped_by_an_approval_prompt(self):
        # compound commands (`cd x && ls`, `python -c ...`) used to hit "This command requires approval" in a chat nobody can approve
        self.assertIn("Bash", DT.CLAUDE_TOOLS)
        self.assertFalse([x for x in DT.CLAUDE_TOOLS if x.startswith("Bash(")])

    def test_destructive_commands_stay_refused(self):
        from services.agent import runner as R
        a = R.perm_args("tools", DT.CLAUDE_TOOLS)
        deny = a[a.index("--disallowedTools") + 1]
        for bad in ("Bash(rm -rf /*)", "Bash(git push --force*)", "Bash(shutdown *)"):
            self.assertIn(bad, deny)

    def test_tool_env(self):
        e = DT.tool_env("p1", "local")
        self.assertEqual((e["IMMERSA_PID"], e["IMMERSA_TARGET"]), ("p1", "local"))
        self.assertTrue(e["PATH"].startswith(str(DT.TOOLS_DIR)))

    def test_every_documented_command_exists_in_op(self):
        src = (ROOT / "services" / "agent" / "devtool.py").read_text(encoding="utf-8")
        for name in re.findall(r"^  ([a-z][a-z-]*)\b", DT.HELP, re.M):
            if name in ("info", "config", "up", "ps", "logs", "restart", "exec", "http", "test", "suite", "graph", "volumes", "down", "search", "sweep", "shared-db", "shared-redis"):
                self.assertTrue(f'"{name}"' in src or f"'{name}'" in src, name)

    def test_help_mentions_the_local_flag_and_search(self):
        self.assertIn("--local", DT.HELP)
        self.assertIn("search", DT.HELP)
        self.assertIn("sweep", DT.HELP)

    def test_exec_service_name_is_validated(self):
        import asyncio

        class T:
            async def compose(self, *a, **k):
                raise AssertionError("must not run")
        code, out = asyncio.run(DT.exec_in(T())("bad name; rm -rf /", "id"))
        self.assertEqual(code, 2)


class DeployFlow(unittest.TestCase):
    """Source-level guards: the facts that were wrong once and must stay right."""
    src = (ROOT / "services" / "agent" / "app.py").read_text(encoding="utf-8")

    def calls(self):
        tree = ast.parse(self.src)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "test" and getattr(n.func.value, "id", "") == "DT":
                yield {k.arg: ast.unparse(k.value) for k in n.keywords}

    def test_scenarios_run_once_per_deploy(self):
        for kw in self.calls():
            if kw.get("public") == "False":
                self.assertNotEqual(kw.get("scenarios"), "True", "an intermediate check must not run the scenarios")
        finals = [kw for kw in self.calls() if kw.get("public") == "bool(url)"]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0].get("scenarios"), "True")

    def test_test_function_gates_scenarios(self):
        self.assertIn("scenarios", DT.test.__code__.co_varnames)
        src = (ROOT / "services" / "agent" / "devtool.py").read_text(encoding="utf-8")
        self.assertIn("if suite and port and run_scn:", src)

    def test_local_run_has_no_ai_when_files_exist(self):
        i = self.src.index("async def local_run")
        body = self.src[i:self.src.index("async def predeploy_gate")]
        self.assertIn("docker-compose.yml", body)
        self.assertNotIn("run_claude", body)
        self.assertNotIn("start_tunnel", body)
        self.assertNotIn("publish_site", body)

    def test_local_kind_is_wired_everywhere(self):
        self.assertIn('elif kind == "local":', self.src)
        self.assertIn('"local": "Starting the app on this PC"', self.src)
        self.assertIn('"oracle", "local")', self.src)
        gw = (ROOT / "services" / "gateway" / "app.py").read_text(encoding="utf-8")
        self.assertIn('"tests", "local", "moretests")', gw)

    def test_sweep_route(self):
        gw = (ROOT / "services" / "gateway" / "app.py").read_text(encoding="utf-8")
        self.assertIn("/api/p/{pid}/tests/sweep", gw)
        self.assertIn('"/deploy/{pid}/sweep"', self.src)

    def test_chat_tool_env_also_without_server(self):
        i = self.src.index("def _chat_env")
        body = self.src[i:i + 900]
        self.assertIn('tool_env(p["id"], "local")', body)

    def test_chat_channels_reset_and_replay(self):
        i = self.src.index("async def chan_chat_run")
        body = self.src[i:i + 4600]
        self.assertIn("MAX_THINKING_TOKENS", body)
        self.assertIn("max_turns=30", body)
        self.assertIn("RAG.hint", body)


class Defaults(unittest.TestCase):
    def test_cleanup_is_on_everywhere(self):
        self.assertTrue(DT.TEST_DEFAULTS["local"]["cleanup"])
        self.assertTrue(DT.TEST_DEFAULTS["public"]["cleanup"])
        self.assertTrue(DT.TEST_DEFAULTS["preDeploy"])


if __name__ == "__main__":
    unittest.main()
