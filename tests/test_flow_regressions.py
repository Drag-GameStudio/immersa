"""Regressions of the day: the sweeper inside a real suite run, cleanup defaults, gateway routes, project folder identity."""
import asyncio
import base64
import re
import threading
import unittest
from http.server import HTTPServer

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

import test_suite as TS  # noqa: E402
from services.agent import devtool as DT, hosting as H  # noqa: E402


def fake_db(deleted=2):
    """exec_fn that behaves like a Postgres container: finds Immersa rows, deletes them."""
    log = []

    async def ex(svc, cmd):
        m = re.search(r"echo (\S+) \| base64", cmd)
        sql = base64.b64decode(m.group(1)).decode() if m else ""
        log.append(sql)
        if sql.strip() == "select 1":
            return 0, "1"
        if "query_to_xml" in sql:
            return 0, f"profiles.name|{deleted}\n"
        if "pg_constraint" in sql:
            return 0, ""
        if "BEGIN" in sql:
            return 0, f"BEGIN\nDELETE {deleted}\nCOMMIT\n"
        return 0, "profiles.name\n"

    async def services():
        return ["api", "db"]
    ex.services = services
    ex.log = log
    return ex


SUITE = {"vars": {"email": "u-{{rand}}@example.com", "nm": "Immersa B {{rand}}"}, "tests": [
    {"name": "login", "mutates": True, "cleanup": [{"method": "DELETE", "path": "/me", "auth": "Bearer tok-{{email}}", "expect": [204, 404]}],
     "steps": [{"method": "POST", "path": "/login", "json": {"email": "{{email}}", "name": "{{nm}}"}, "expect": 200}]}]}


class SweepInsideRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), TS.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_it(self, suite, exec_fn, mode="local", settings=None):
        return asyncio.run(DT.run_suite(self.base, suite, mode=mode, settings=settings, exec_fn=exec_fn))

    def test_leftovers_are_swept_after_a_mutating_run(self):
        ex = fake_db()
        rows = self.run_it(SUITE, ex)
        last = rows[-1]
        self.assertIn("leftover test data", last["name"])
        self.assertTrue(last["ok"])
        self.assertEqual(last["level"], "warn")
        self.assertIn("removed 2", last["detail"])
        self.assertIn("profiles", last["detail"])

    def test_no_sweep_when_nothing_was_created(self):
        ex = fake_db()
        rows = self.run_it({"tests": [{"name": "home", "steps": [{"path": "/", "expect": 200}]}]}, ex)
        self.assertEqual(ex.log, [])
        self.assertFalse(any("leftover" in r["name"] for r in rows))

    def test_no_sweep_when_cleanup_is_switched_off(self):
        ex = fake_db()
        self.run_it(SUITE, ex, settings={"cleanup": False})
        self.assertEqual(ex.log, [])

    def test_no_sweep_without_an_exec_function(self):
        rows = self.run_it(SUITE, None)
        self.assertFalse(any("leftover" in r["name"] for r in rows))

    def test_a_broken_database_never_fails_the_run(self):
        async def boom(svc, cmd):
            raise RuntimeError("docker is gone")

        async def services():
            return ["db"]
        boom.services = services
        rows = self.run_it(SUITE, boom)
        self.assertTrue(all(r["ok"] for r in rows), rows)

    def _with(self, answer):
        async def ex(svc, cmd):
            return answer(cmd)

        async def services():
            return ["web"]
        ex.services = services
        return ex

    def test_a_project_without_postgres_does_not_fail(self):
        rows = self.run_it(SUITE, self._with(lambda c: (1, "")))
        self.assertIn("no Postgres", rows[-1]["detail"])
        rec = DT.suite_record(rows, "local", self.base, "local")
        self.assertTrue(rec["ok"])
        self.assertTrue(rec["rows"][-1]["na"])

    def test_a_silent_postgres_fails_and_can_be_ignored(self):
        ex = self._with(lambda c: (0, "has-postgres") if "has-postgres" in c else (2, "FATAL"))
        rows = self.run_it(SUITE, ex)
        self.assertFalse(DT.suite_record(rows, "local", self.base, "local")["ok"])
        rows = asyncio.run(DT.run_suite(self.base, SUITE, mode="local", exec_fn=ex, ignored={"cleanup: leftover test data"}))
        self.assertTrue(DT.suite_record(rows, "local", self.base, "local")["ok"])

    def test_clean_database_adds_no_row(self):
        rows = self.run_it(SUITE, fake_db(deleted=0))
        self.assertFalse(any("leftover" in r["name"] for r in rows))

    def test_default_run_cleans_up_on_this_pc_too(self):
        rows = self.run_it(SUITE, fake_db())
        login = next(r for r in rows if r["name"].endswith("login"))
        self.assertEqual(login["cleanup"], "done")


class Gateway(unittest.TestCase):
    def test_routes_exist(self):
        try:
            from services.gateway.app import app
        except SyntaxError:
            self.skipTest("needs Python 3.12")
        paths = {r.path for r in app.routes}
        for p in ("/api/p/{pid}/run/{kind}", "/api/p/{pid}/tests/sweep", "/api/p/{pid}/tests/fix", "/api/p/{pid}/tests/ignore", "/api/p/{pid}/suite/{target}",
                  "/api/p/{pid}/volumes", "/api/p/{pid}/volumes/{action}", "/api/p/{pid}/hosting", "/api/p/{pid}/hosting/down", "/api/version"):
            self.assertIn(p, paths)

    def test_unknown_run_kind_is_rejected_known_ones_accepted(self):
        src = (ROOT / "services" / "gateway" / "app.py").read_text(encoding="utf-8")
        m = re.search(r'if kind not in \(([^)]*)\)', src)
        kinds = set(re.findall(r'"(\w+)"', m.group(1)))
        for k in ("docker", "oracle", "local", "tests", "deploy"):
            self.assertIn(k, kinds)
        self.assertNotIn("bash", kinds)


class Names(unittest.TestCase):
    def test_compose_name_is_safe_and_stable(self):
        for pid in ("Vmeste Tut!!-6a35", "ÜÖ-test_1", "a" * 200):
            n = H.derive_name(pid)
            self.assertRegex(n, r"^vrsb-[a-z0-9-]{0,40}$")
            self.assertEqual(n, H.derive_name(pid))

    def test_pinned_name_wins(self):
        old = dict(H.PINNED)
        try:
            H.PINNED["p-new"] = "vrsb-old-name"
            self.assertEqual(H.project_name("p-new"), "vrsb-old-name")
            self.assertEqual(H.project_name("other"), H.derive_name("other"))
        finally:
            H.PINNED.clear()
            H.PINNED.update(old)


class Packaging(unittest.TestCase):
    def test_new_modules_are_bundled_or_imported_normally(self):
        spec = (ROOT / "packaging").glob("*.spec")
        for f in spec:
            t = f.read_text(encoding="utf-8")
            self.assertTrue("services" in t, f.name)

    def test_tools_folder_has_the_cli(self):
        self.assertTrue((ROOT / "tools" / "immersa_devops.py").exists())
        self.assertTrue((ROOT / "tools" / "immersa-devops").exists())
        self.assertTrue((ROOT / "tools" / "immersa-devops.cmd").exists())


if __name__ == "__main__":
    unittest.main()
