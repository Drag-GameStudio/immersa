"""The coverage map, the test key of rate limiters and the automatic tidying."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.agent import app as A  # noqa: E402
from services.agent import covmap as CV  # noqa: E402
from services.agent import hygiene as HY  # noqa: E402
from services.agent import ratelimit as RL  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EPS = [{"method": "GET", "path": "/api/orders"}, {"method": "POST", "path": "/api/orders"}, {"method": "DELETE", "path": "/api/orders/{id}"}, {"method": "GET", "path": "/api/me"}]


def step(m, path, expect=200):
    return {"method": m, "path": path, "expect": expect}


def info(tests, eps=EPS):
    s = {"tests": [{"name": n, "steps": st} for n, st in tests]}
    return {"count": len(tests), "names": [n for n, _ in tests], "map": CV.web_map(s, eps), "hash": CV.fingerprint(s)}


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def write(self, name, text="x"):
        f = self.root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f


class WebMap(unittest.TestCase):
    def states(self, up):
        return {x["title"]: x["state"] for x in up["items"]}

    def test_first_tests_are_all_new(self):
        up = CV.web_update({}, info([("list", [step("GET", "/api/orders")])]), "written")
        self.assertEqual(self.states(up), {"GET /api/orders": "new", "POST /api/orders": "open", "DELETE /api/orders/{id}": "open", "GET /api/me": "open"})
        self.assertEqual((up["before"], up["after"], up["tests"]["added"]), (0, 25, 1))

    def test_new_kept_and_lost_are_told_apart(self):
        a = info([("list", [step("GET", "/api/orders")]), ("me", [step("GET", "/api/me")])])
        b = info([("list", [step("GET", "/api/orders")]), ("create", [step("POST", "/api/orders", 201)])])
        up = CV.web_update(a, b)
        self.assertEqual(self.states(up), {"GET /api/orders": "kept", "POST /api/orders": "new", "GET /api/me": "lost", "DELETE /api/orders/{id}": "open"})
        self.assertEqual(up["items"][0]["state"], "lost")  # the bad news first
        self.assertEqual((up["tests"]["addedNames"], up["tests"]["removedNames"]), (["create"], ["me"]))
        self.assertIn("no longer covered: 1 function", CV.text(up))
        self.assertEqual(CV.card(up)["lost"], ["GET /api/me"])

    def test_a_refusal_alone_is_not_coverage(self):
        up = CV.web_update({}, info([("no rights", [step("GET", "/api/me", 401)])]))
        me = next(x for x in up["items"] if x["title"] == "GET /api/me")
        self.assertEqual((me["state"], me["neg"], me["negNew"]), ("open", True, True))

    def test_same_tests_give_no_card(self):
        a = info([("list", [step("GET", "/api/orders")])])
        self.assertIsNone(CV.web_update(a, dict(a)))

    def test_nothing_to_nothing_gives_no_card(self):
        self.assertIsNone(CV.web_update({}, info([])))

    def test_tests_from_before_the_feature_are_a_baseline(self):
        self.assertIsNone(CV.web_update({"count": 12}, info([("list", [step("GET", "/api/orders")])])))

    def test_the_baseline_map_has_nothing_new(self):
        up = CV.baseline("web", info([("list", [step("GET", "/api/orders")])]))
        self.assertEqual((up["counts"]["kept"], up["counts"]["open"], up["counts"]["new"], up["tests"]["added"]), (1, 3, 0, 0))

    def test_a_new_endpoint_of_the_app_is_marked(self):
        t = [("list", [step("GET", "/api/orders")])]
        up = CV.web_update(info(t), info(t + [("x", [step("GET", "/api/new")])], EPS + [{"method": "GET", "path": "/api/new"}]))
        self.assertTrue(next(x for x in up["items"] if x["title"] == "GET /api/new")["fresh"])

    def test_groups(self):
        self.assertEqual([CV.group_of(x) for x in ("/api/v1/user-roles/{id}", "/", "/{slug}")], ["User roles", "Main page", "Main page"])


class CodeMap(unittest.TestCase):
    def rec(self, h, cov, pct):
        return {"total": 1, "testsHash": h, "names": ["t" + h], "cov": cov, "coverage": {"pct": pct}}

    def test_states_of_files(self):
        old = self.rec("1", {"a.py": [5, 10], "b.py": [10, 10], "c.py": [0, 10], "d.py": [4, 10], "e.py": [0, 5]}, 42)
        new = self.rec("2", {"a.py": [9, 10], "b.py": [10, 10], "c.py": [7, 10], "d.py": [0, 10], "e.py": [0, 5]}, 58)
        up = CV.code_update(old, new)
        self.assertEqual({x["title"]: x["state"] for x in up["items"]}, {"a.py": "up", "b.py": "kept", "c.py": "new", "d.py": "lost", "e.py": "open"})
        self.assertEqual((up["before"], up["after"]), (42, 58))

    def test_unmeasured_coverage_is_said(self):
        up = CV.code_update({}, {"total": 2, "testsHash": "1", "names": ["a", "b"]})
        self.assertFalse(up["measured"])
        self.assertIn("not measured", CV.text(up))

    def test_same_tests_give_no_card(self):
        r = self.rec("1", {}, 50)
        self.assertIsNone(CV.code_update(r, dict(r)))


class Limiters(Folder):
    def test_common_limiters_are_found(self):
        for name, code in {"a.py": "from slowapi import Limiter\n", "a.js": "const rateLimit = require('express-rate-limit');\n", "app.module.ts": "import { ThrottlerModule } from '@nestjs/throttler';\n",
                           "main.go": 'import "golang.org/x/time/rate"\n', "Program.cs": "builder.Services.AddRateLimiter(o => {});\n", "nginx.conf": "limit_req_zone $binary_remote_addr zone=a:10m rate=5r/s;\n",
                           "settings.py": "REST = {'DEFAULT_THROTTLE_RATES': {'anon': '5/min'}}\n", "own.py": "def f():\n    raise HTTPException(429, 'slow down')\n"}.items():
            with self.subTest(name):
                f = self.write(name, code)
                s = RL.scan(self.root)
                self.assertTrue(s["limited"])
                self.assertFalse(s["key"])
                f.unlink()

    def test_a_client_that_waits_on_429_is_not_a_limiter(self):
        self.write("client.py", "def g(r):\n    if r.status_code == 429:\n        sleep(1)\n")
        self.assertFalse(RL.scan(self.root)["limited"])

    def test_comments_tests_and_packages_do_not_count(self):
        self.write("a.py", "# from slowapi import Limiter\n")
        self.write("tests/a.py", "from slowapi import Limiter\n")
        self.write("node_modules/x/i.js", "require('express-rate-limit')")
        self.assertFalse(RL.scan(self.root)["limited"])

    def test_the_key_needs_the_variable_and_the_header(self):
        self.write("a.py", "from slowapi import Limiter\nT = os.environ['IMMERSA_TEST_TOKEN']\n")
        self.assertFalse(RL.scan(self.root)["key"])
        self.write("a.py", "from slowapi import Limiter\nT = os.environ['IMMERSA_TEST_TOKEN']\nok = h['X-Immersa-Test'] == T\n")
        s = RL.scan(self.root)
        self.assertTrue(s["key"] and s["unsafe"])
        self.write("a.py", "from slowapi import Limiter\nT = os.environ['IMMERSA_TEST_TOKEN']\nok = hmac.compare_digest(h['X-Immersa-Test'], T)\n")
        s = RL.scan(self.root)
        self.assertTrue(s["key"] and not s["unsafe"])

    def test_the_variable_in_compose_alone_is_not_a_key(self):
        self.write("a.py", "from slowapi import Limiter\n")
        self.write("docker-compose.yml", "environment:\n  IMMERSA_TEST_TOKEN: x\n  H: X-Immersa-Test\n")
        self.assertFalse(RL.scan(self.root)["key"])

    def test_only_failed_429_answers_are_counted(self):
        rows = [{"ok": False, "detail": "GET /a → 429 (expected 200)"}, {"ok": True, "detail": "GET /a → 429"}, {"ok": False, "detail": "GET /b → 500\nbody → 429"}, {"ok": False, "detail": None}]
        self.assertEqual(RL.refused(rows), 1)


class EnsureKey(Folder):
    """ensure_test_key with a fake Claude: who is called, and what a real server gets."""
    def go(self, target="oracle", seen=0, claude=None, ro=False):
        calls, ops = [], []

        async def none(*a, **k):
            return None

        async def fake(run, p, prompt, *a, **k):
            calls.append(prompt)
            if claude:
                claude()

        async def op(p, t, cmd, *a, **k):
            ops.append((t, cmd))
            return 0, ""
        p = {"id": "p1", "title": "T", "workDir": str(self.root), "meta": {}}
        with mock.patch.multiple(A, activity=none, commit=none, run_claude=fake, header=lambda p: "H", _chat_env=lambda p: {}, is_ro=lambda p: ro), \
                mock.patch.object(A.DT, "op", op), mock.patch.object(A.DT, "test_token", lambda w: "t"):
            msg = asyncio.run(A.ensure_test_key(A.Run(pid="p1", kind="tests", title="t"), p, target, seen))
        return msg, calls, ops

    def add_key(self):
        self.write("k.py", "hmac.compare_digest(h['X-Immersa-Test'], os.environ['IMMERSA_TEST_TOKEN'])\n")

    def test_no_limiter_no_claude(self):
        self.write("a.py", "print(1)\n")
        self.assertEqual(self.go(), ("", [], []))

    def test_a_key_that_is_there_costs_nothing(self):
        self.write("a.py", "from slowapi import Limiter\n")
        self.add_key()
        self.assertEqual(self.go(), ("", [], []))

    def test_the_real_server_is_never_deployed_by_itself(self):
        self.write("a.py", "from slowapi import Limiter\n")
        msg, calls, ops = self.go("oracle", claude=self.add_key)
        self.assertEqual((len(calls), ops), (1, []))
        self.assertIn("next deploy", msg)

    def test_this_pc_is_rebuilt(self):
        self.write("a.py", "from slowapi import Limiter\n")
        _, _, ops = self.go("local", claude=self.add_key)
        self.assertEqual(ops, [("local", ["up"])])

    def test_claude_that_did_not_add_it_is_said(self):
        self.write("a.py", "from slowapi import Limiter\n")
        self.assertIn("could not add", self.go()[0])

    def test_read_only_project_is_not_edited(self):
        self.write("a.py", "from slowapi import Limiter\n")
        msg, calls, _ = self.go(ro=True)
        self.assertEqual(calls, [])
        self.assertIn("read-only", msg)


class Trash(Folder):
    def p(self, **meta):
        return {"id": "p1", "title": "T", "workDir": str(self.root), "meta": meta}

    def f(self, kind, target):
        return {"id": f"{kind}:{target}", "kind": kind, "title": target, "target": target, "detail": "", "safe": False, "fix": "delete"}

    def test_there_and_back(self):
        self.write("src/a.py.bak", "old")
        (self.root / "empty").mkdir()
        r = HY.to_trash(self.p(), [self.f("temp", "src/a.py.bak"), self.f("emptydir", "empty")])
        self.assertEqual((len(r["items"]), r["failed"]), (2, []))
        self.assertFalse((self.root / "src/a.py.bak").exists() or (self.root / "empty").exists())
        self.assertEqual((self.root / ".immersa_cache/trash/.gitignore").read_text().strip(), "*")
        back, bad = HY.restore(self.p(), r["id"])
        self.assertEqual((len(back), bad), (2, []))
        self.assertEqual((self.root / "src/a.py.bak").read_text(), "old")
        self.assertTrue((self.root / "empty").is_dir())
        with self.assertRaises(ValueError):
            HY.restore(self.p(), r["id"])  # a second click finds nothing

    def test_two_cleanings_in_one_second_do_not_mix(self):
        self.write("a.bak"), self.write("b.bak")
        with mock.patch.object(HY.time, "strftime", return_value="20260101-000000"):
            a, b = HY.to_trash(self.p(), [self.f("temp", "a.bak")]), HY.to_trash(self.p(), [self.f("temp", "b.bak")])
        self.assertNotEqual(a["id"], b["id"])
        HY.restore(self.p(), a["id"])
        self.assertTrue((self.root / "a.bak").exists() and not (self.root / "b.bak").exists())

    def test_a_folder_that_got_a_file_stays(self):
        self.write("d/x.txt")
        r = HY.to_trash(self.p(), [self.f("emptydir", "d")])
        self.assertEqual((r["id"], len(r["failed"])), ("", 1))
        self.assertTrue((self.root / "d/x.txt").exists())

    def test_nothing_outside_the_project_and_no_other_kind(self):
        out = self.root.parent / (self.root.name + "_out.bak")
        out.write_text("x")
        self.addCleanup(out.unlink)
        self.write("keep.txt")
        r = HY.to_trash(self.p(), [self.f("temp", "../" + out.name), self.f("secret", "keep.txt")])
        self.assertEqual((r["items"], len(r["failed"])), ([], 2))
        self.assertTrue(out.exists() and (self.root / "keep.txt").exists())

    def test_restore_never_overwrites(self):
        self.write("a.bak", "old")
        r = HY.to_trash(self.p(), [self.f("temp", "a.bak")])
        self.write("a.bak", "newer")
        back, bad = HY.restore(self.p(), r["id"])
        self.assertEqual((back, len(bad)), ([], 1))
        self.assertEqual((self.root / "a.bak").read_text(), "newer")
        self.assertTrue((self.root / ".immersa_cache/trash" / r["id"] / "files/a.bak").exists())  # still there to be taken by hand

    def test_wrong_ids_and_forged_lists(self):
        for bad in ("", "..", "../../x", "20260101"):
            with self.assertRaises(ValueError):
                HY.restore(self.p(), bad)
        self.write(".immersa_cache/trash/20260101-000000/items.json", json.dumps([{"id": "x", "kind": "emptydir", "title": "x", "target": "../evil_dir"}]))
        back, problems = HY.restore(self.p(), "20260101-000000")
        self.assertEqual((back, len(problems)), ([], 1))
        self.assertFalse((self.root.parent / "evil_dir").exists())

    def test_old_trash_goes_new_stays(self):
        for n, days in (("20250101-000000", 40), ("20260101-000000", 1)):
            d = self.write(f".immersa_cache/trash/{n}/items.json", "[]").parent
            os.utime(d, (time.time() - days * 86400,) * 2)
        self.assertEqual(HY.empty_trash(self.p()), 1)
        self.assertTrue((self.root / ".immersa_cache/trash/20260101-000000").exists())

    def test_live_settings_are_known(self):
        self.assertEqual([x for x in HY.scan_project(self.p(codeTests={}, sessions={}, deploy={})) if x["kind"] == "meta"], [])

    def after(self, verdict, ro=False, busy=False, secrets=()):
        said, asked = [], []
        p = self.p(readonly=ro)

        async def proj(pid, chat=0):
            return p

        async def meta(pid, k, v):
            p["meta"][k] = v

        async def msg(pid, role, text, extra=None, *a):
            said.append((text, extra))

        async def none(*a, **k):
            return None

        async def names(p):
            return list(secrets)

        async def claude(run, p, prompt, *a, **k):
            asked.append(prompt)
            ids = [x["id"] for x in p["meta"]["hygiene"]["items"]]
            return "```json\n" + json.dumps({"verdicts": [{"id": i, "verdict": verdict, "why": ""} for i in ids]}) + "\n```"
        with mock.patch.multiple(A, project=proj, set_meta=meta, message=msg, commit=none, run_claude=claude, _user_secret_names=names, _compose_services=lambda p: None), \
                mock.patch.dict(A.running, {"p1": object()} if busy else {}):
            asyncio.run(A._hy_after("p1"))
        return said, asked, p

    def test_after_a_task_leftovers_move_and_the_chat_can_restore(self):
        self.write("a.bak")
        said, _, p = self.after("remove")
        self.assertFalse((self.root / "a.bak").exists())
        self.assertIn("a.bak", said[0][0])
        self.assertTrue((self.root / ".immersa_cache/trash" / said[0][1]["trash"]).is_dir())
        self.assertEqual(p["meta"]["hygiene"]["items"], [])

    def test_kept_on_purpose_stays_silently(self):
        self.write("a.bak")
        said, _, _ = self.after("keep")
        self.assertEqual(said, [])
        self.assertTrue((self.root / "a.bak").exists())

    def test_read_only_and_busy_projects_are_left_alone(self):
        self.write("a.bak")
        for kw in ({"ro": True}, {"busy": True}):
            said, asked, _ = self.after("remove", **kw)
            self.assertEqual((said, asked), ([], []))
            self.assertTrue((self.root / "a.bak").exists())

    def test_secrets_are_reported_never_removed_never_sent(self):
        self.write("a.py", "print(1)")
        said, asked, p = self.after("remove", secrets=["OLD_KEY"])
        self.assertEqual((said, asked), ([], []))
        self.assertEqual([x["target"] for x in p["meta"]["hygiene"]["items"]], ["OLD_KEY"])


class Wiring(unittest.TestCase):
    def read(self, f):
        return (ROOT / f).read_text(encoding="utf-8")

    def test_the_map_is_shown_in_both_test_views_and_the_chat(self):
        self.assertIn("<CoverageMap up={suite.update}", self.read("web-src/src/pc/Tests.jsx"))
        self.assertIn("<CoverageMap up={t.update}", self.read("web-src/src/pc/CodeTests.jsx"))
        self.assertIn("<CoverageCard d={m.coverage}", self.read("web-src/src/pc/panels.jsx"))

    def test_every_change_of_the_suite_goes_through_one_door(self):
        self.assertEqual(self.read("services/agent/app.py").count('set_deploy(pid, "suite"'), 1)

    def test_no_tidy_tab_and_old_tabs_still_open_something(self):
        w = self.read("web-src/src/pc/worlds.jsx")
        tabs = w[w.index("const DEVOPS_TABS"):w.index("const TAB_KEY")]
        self.assertEqual(tabs.count("{ id: '"), 4)
        for old in ("domain", "volumes", "load", "memory", "tidy"):
            self.assertIn(old + ": '", tabs)
        self.assertNotIn("hygieneGet", self.read("web-src/src/core.js") + self.read("web-src/src/vr/engine.js"))


if __name__ == "__main__":
    unittest.main()
