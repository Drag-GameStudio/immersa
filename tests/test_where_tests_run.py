"""“Run tests” checks the place where the site really is, and a site that is not there is one problem, not a failure of every test."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.agent import app as A  # noqa: E402


class Where(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.w = self.root / ".immersa_cache" / "deploy"
        self.w.mkdir(parents=True)
        (self.w / "tests.json").write_text(json.dumps({"tests": [{"name": "home", "steps": [{"method": "GET", "path": "/", "expect": 200}]}]}), encoding="utf-8")

    def p(self, **deploy):
        return {"id": "p1", "title": "T", "workDir": str(self.root), "meta": {"deploy": deploy}, "board": {}}

    def targets(self, **t):
        A.DT.save(self.w, targets=t)

    def test_a_reserved_port_is_not_a_deploy(self):
        self.targets(local={"port": 18080}, oracle={"lastTest": {"ok": False}})
        with mock.patch.object(A.O, "state", lambda: {"ports": {"p1": 18090}, "ip": "1.2.3.4"}):
            self.assertEqual(A.deployed_target(self.p(docker={"ok": True})), "local")

    def test_a_deployed_site_is_tested_on_the_server(self):
        self.targets(local={"port": 18080})
        self.assertEqual(A.deployed_target(self.p(oracle={"ok": True})), "oracle")
        self.assertEqual(A.deployed_target(self.p(oracle={"ok": True, "deleted": True})), "local")

    def test_nothing_is_deployed(self):
        self.assertIsNone(A.deployed_target(self.p()))

    def run_on(self, base):
        said, saved = [], []

        async def msg(pid, role, text, *a, **k):
            said.append(text)

        async def none(*a, **k):
            return None

        async def save(pid, mode, rec):
            saved.append(rec)

        class T:
            w, port, pid, name = self.w, 1, "p1", "local"

            async def compose(self, *a, **k):
                return 0, ""

        class Live:
            def __init__(self, *a):
                pass

            def __call__(self, *a):
                pass

            async def end(self, *a):
                pass
        real = asyncio.sleep
        with mock.patch.multiple(A, message=msg, save_suite=none, set_suite_run=save, LiveTest=Live), mock.patch.object(A.DT, "target_of", lambda p, t: T()), \
                mock.patch.object(A.DT, "suite_base", lambda t, port: base), mock.patch.object(A.asyncio, "sleep", lambda s: real(0)):
            try:
                asyncio.run(A.suite_run(A.Run(pid="p1", kind="suite", title="t"), self.p(), "local"))
            except A.ClaudeError as e:
                return str(e), saved
        return "", saved

    def test_a_dead_site_is_one_message_and_keeps_the_last_results(self):
        err, saved = self.run_on("http://127.0.0.1:1")
        self.assertIn("does not open", err)
        self.assertIn("tests were not run", err)
        self.assertEqual(saved, [])

    def test_a_site_that_answers_with_an_error_is_still_tested(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        err, saved = self.run_on(f"http://127.0.0.1:{srv.server_port}")
        self.assertEqual((err, len(saved)), ("", 1))
        self.assertFalse(saved[0]["ok"])

    def test_old_results_of_a_site_that_never_existed_go_away(self):
        p, out = self.p(suiteRuns={"public": {"rows": [], "at": 1}}), {}

        async def proj(pid):
            return p

        async def meta(pid, k, v):
            out.update(v)
        rec = {"at": 2, "ok": True, "rows": [{"name": "home", "ok": True}]}
        with mock.patch.multiple(A, project=proj, set_meta=meta):
            asyncio.run(A.set_suite_run("p1", "local", rec))
            self.assertEqual(list(out["suiteRuns"]), ["local"])
            p["meta"]["deploy"]["oracle"] = {"ok": True}
            asyncio.run(A.set_suite_run("p1", "local", rec))
            self.assertEqual(sorted(out["suiteRuns"]), ["local", "public"])

    def test_a_lost_folder_does_not_stop_the_alerts_of_the_others(self):
        seen = []

        async def call(*a, **k):
            return {"projects": [{"id": "gone"}, {"id": "p1"}]}

        async def proj(pid):
            return {**self.p(oracle={"ok": True}), "id": pid, "workDir": "/gone" if pid == "gone" else str(self.root)}

        async def live(pid):
            seen.append(pid)
            return {}

        async def stats():
            return None
        load = A.DT.load

        def broken(w):
            if "gone" in str(w):
                raise PermissionError(5, "denied")
            return load(w)
        with mock.patch.multiple(A, call=call, project=proj, read_stats=stats), mock.patch.object(A.O, "state", lambda: {"ip": "1", "hostId": "h"}), \
                mock.patch.object(A.AR, "live", live), mock.patch.object(A.DT, "load", broken):
            asyncio.run(A._alerts_once())
        self.assertEqual(seen, ["p1"])


if __name__ == "__main__":
    unittest.main()
