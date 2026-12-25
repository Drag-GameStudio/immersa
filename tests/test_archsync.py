"""The architecture follows the code through version control: the pure merge and the vcs service with a real Git repository."""
import asyncio
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.projects.codemap import lang_of, scan   # noqa: E402
from services.vcs import app as V   # noqa: E402
from services.vcs import archsync as AS   # noqa: E402
from shared.app import AppError   # noqa: E402
from shared.schemas import merge_positions, normalize_board   # noqa: E402


def f(tech=(), routes=(), risks=(), links=(), truncated=False):
    T = {"fastapi": ("backend", "FastAPI", 1), "redis": ("database", "Redis", 3), "postgres": ("database", "PostgreSQL", 3), "react": ("frontend", "React", 0)}
    return {"tech": {t: {"category": T[t][0], "name": T[t][1], "why": "w", "layer": T[t][2]} for t in tech}, "routes": {AS.ep_key(*r.split(" ")): r.split(" ") for r in routes},
            "risks": {r: {"severity": "high", "type": "security", "detail": "d", "fix": "f", "cards": ["api"]} for r in risks}, "links": [list(x) for x in links], "truncated": truncated}


BOARD = normalize_board({"cards": [{"id": "web", "category": "frontend", "name": "React app"}, {"id": "api", "category": "backend", "name": "FastAPI server", "why": "my own words", "pos2d": [5, 6]},
                                   {"id": "db", "category": "database", "name": "PostgreSQL 16"}],
                         "links": [{"from": "web", "to": "api"}, {"from": "api", "to": "db", "label": "orders"}],
                         "endpoints": [{"group": "Orders", "method": "GET", "path": "/api/orders/{id}", "auth": True, "flow": ["web", "api", "db", "api", "web"]}]})


def go(old, new, board=BOARD, logic=None, changes=(), old_text=None, new_text=None):
    return AS.merge(board, logic, old, new, list(changes), lang_of, lambda p: (old_text or {}).get(p, ""), lambda p: (new_text or {}).get(p, ""))


class Merge(unittest.TestCase):
    def test_nothing_changed_changes_nothing(self):
        x = f(["fastapi", "postgres"], ["GET /api/orders/{id}"])
        b, lg, log = go(x, copy.deepcopy(x))
        self.assertIs(b, BOARD)
        self.assertEqual(log, [])

    def test_a_new_technology_gets_a_card_and_links_to_the_existing_cards(self):
        b, _, log = go(f(["fastapi"]), f(["fastapi", "redis"], links=[("fastapi", "redis", "cache", "sdk")]))
        self.assertEqual(log, ["+ Redis"])
        self.assertIn({"from": "api", "to": "redis", "label": "cache", "kind": "sdk"}, b["links"])  # "fastapi" is the card "api" here
        api = next(c for c in b["cards"] if c["id"] == "api")
        self.assertEqual((api["why"], api["pos2d"]), ("my own words", [5.0, 6.0]))
        self.assertEqual(len(BOARD["cards"]), 3)  # the input is not modified

    def test_a_technology_that_is_already_there_under_another_name(self):
        self.assertEqual(go(f(["fastapi"]), f(["fastapi", "postgres", "react"]))[2], [])

    def test_a_removed_technology_takes_its_links_along(self):
        b, _, log = go(f(["fastapi", "postgres"]), f(["fastapi"]))
        self.assertEqual(log, ["− PostgreSQL 16"])
        self.assertEqual([x["to"] for x in b["links"]], ["api"])

    def test_cards_the_scan_never_knew_are_never_removed(self):
        b = normalize_board({"cards": [*BOARD["cards"], {"id": "legal", "name": "Legal department"}]})
        self.assertIn("legal", {c["id"] for c in go(f(["fastapi", "postgres"]), f(["fastapi"]), b)[0]["cards"]})

    def test_a_replacement_keeps_the_card_of_the_other_one(self):
        b, _, log = go(f(["postgres"]), f(["redis"]))
        self.assertEqual(log, ["+ Redis", "− PostgreSQL 16"])

    def test_routes(self):
        b, _, log = go(f(routes=["GET /api/orders/{id}"]), f(routes=["GET /api/orders/{order_id}", "POST /api/orders", "GET /health"]))
        self.assertEqual(log, ["+ POST /api/orders", "+ GET /health"])  # a renamed parameter is the same endpoint
        new = next(e for e in b["endpoints"] if e["method"] == "POST")
        self.assertEqual((new["group"], new["auth"], new["flow"]), ("Orders", True, ["web", "api", "db", "api", "web"]))
        b2, _, log2 = go(f(routes=["GET /api/orders/{id}"]), f())
        self.assertEqual((b2["endpoints"], log2), ([], ["− GET /api/orders/{id}"]))
        self.assertEqual(len(normalize_board(b)["endpoints"]), 3)

    def test_risks_appear_and_get_fixed(self):
        b, _, log = go(f(), f(risks=["Debug mode is on"]))
        self.assertEqual(log, ["⚠ Debug mode is on"])
        b2, _, log2 = go(f(risks=["Debug mode is on"]), f(), b)
        self.assertEqual((b2["warnings"], log2), ([], ["✓ fixed: Debug mode is on"]))

    def test_a_partly_read_project_never_loses_anything(self):
        self.assertEqual(go(f(["postgres"], ["GET /api/orders/{id}"], ["r"]), f(truncated=True))[2], [])

    def test_no_architecture_yet(self):
        e = normalize_board({})
        self.assertEqual(go(f(), f(["redis"], ["GET /"]), e), (e, None, []))


class Logic(unittest.TestCase):
    def lg(self):
        return {"modules": [{"id": "orders", "card": "api", "name": "Orders", "purpose": "sells", "files": ["app/orders.py"], "functions": [
            {"name": "create", "signature": "create(a)", "purpose": "makes an order", "steps": ["check"]}, {"name": "old", "signature": "old()", "purpose": ""}]}]}

    def run_(self, changes, old=None, new=None, logic=None):
        return go(f(), f(), logic=logic or self.lg(), changes=changes, old_text=old, new_text=new)

    def test_functions_follow_the_file_and_keep_their_words(self):
        _, lg, log = self.run_([("M", "app/orders.py", "")], {"app/orders.py": "def create(a):\n    pass\ndef old():\n    pass\n"}, {"app/orders.py": "def create(a, b):\n    pass\ndef cancel(x):\n    pass\ndef _private():\n    pass\n"})
        fn = {x["name"]: x for x in lg["modules"][0]["functions"]}
        self.assertEqual(set(fn), {"create", "cancel"})
        self.assertEqual((fn["create"]["signature"], fn["create"]["purpose"], fn["create"]["steps"]), ("create(a, b)", "makes an order", ["check"]))
        self.assertEqual(log, ["logic: 3 function(s)"])

    def test_new_file_in_a_known_folder_and_in_a_new_one(self):
        _, lg, log = self.run_([("A", "app/refunds.py", ""), ("A", "app/mail/send.py", "")], new={"app/refunds.py": "def refund():\n    pass\n", "app/mail/send.py": "def send():\n    pass\n"})
        self.assertIn("app/refunds.py", lg["modules"][0]["files"])
        self.assertEqual((lg["modules"][1]["name"], lg["modules"][1]["card"], lg["modules"][1]["functions"][0]["name"]), ("mail", "api", "send"))
        self.assertIn("+ module mail", log)

    def test_rename_and_delete(self):
        t = "def create(a):\n    pass\n"
        _, lg, _ = self.run_([("R", "shop/orders.py", "app/orders.py")], {"app/orders.py": t}, {"shop/orders.py": t})
        self.assertEqual(lg["modules"][0]["files"], ["shop/orders.py"])
        self.assertEqual(lg["modules"][0]["functions"][0]["purpose"], "makes an order")
        _, lg, log = self.run_([("D", "app/orders.py", "")], {"app/orders.py": t})
        self.assertEqual(lg["modules"], [])
        self.assertIn("− module Orders", log)

    def test_tests_docs_and_pictures_are_not_logic(self):
        self.assertEqual(self.run_([("A", "tests/test_x.py", ""), ("A", "logo.png", ""), ("A", "README.md", ""), ("A", "a.test.js", ""), ("D", "unknown.py", "")])[2], [])

    def test_module_without_files_is_an_idea_and_stays(self):
        lg = {"modules": [{"id": "plan", "name": "Planned", "card": "api", "functions": []}]}
        _, out, _ = self.run_([("A", "x/a.py", "")], new={"x/a.py": "def a():\n    pass\n"}, logic=lg)
        self.assertEqual([m["id"] for m in out["modules"]], ["plan", "x"])

    def test_module_of_a_removed_card_moves_to_a_living_one(self):
        lg = self.lg()
        lg["modules"][0]["card"] = "db"
        _, out, _ = go(f(["postgres"]), f(), logic=lg)
        self.assertEqual(out["modules"][0]["card"], "api")

    def test_name_status_parser(self):
        self.assertEqual(AS.parse_name_status("M\0a.py\0R090\0old.py\0new.py\0D\0b.py\0A\0.immersa_cache/x\0T\0l\0"), [("M", "a.py", ""), ("R", "new.py", "old.py"), ("D", "b.py", ""), ("M", "l", "")])
        for bad in ("", "\0", "R100\0only", "M"):
            self.assertEqual(AS.parse_name_status(bad), [])


class Service(unittest.IsolatedAsyncioTestCase):
    """The vcs service over a real repository; the projects service is a small stand-in with the same rules (normalize, merge positions)."""
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="im repo "))
        self.pid = "p" + os.urandom(4).hex()
        self.p = {"id": self.pid, "title": "Shop", "workDir": str(self.d), "board": normalize_board({"cards": [
            {"id": "fastapi", "category": "backend", "name": "FastAPI", "why": "mine", "pos2d": [1, 2]}]}), "meta": {"logic": {"modules": [{"id": "app", "card": "fastapi", "name": "App", "files": ["main.py"], "functions": []}]}}}
        self.runs, self.log = {}, []
        self.write("requirements.txt", "fastapi\n")
        self.write("main.py", "from fastapi import FastAPI\napp = FastAPI()\n\n\n@app.get('/health')\ndef health():\n    return 1\n")

        async def call(service, method, path, *, json=None, params=None, timeout=0):
            if service == "agent":
                return self.runs
            if path == "/projects":
                return {"current": self.pid}
            if path.endswith("/codemap"):
                return scan(str(self.d))
            if path.endswith("/board/apply"):
                self.p["board"] = merge_positions(normalize_board(json), self.p["board"])
            elif "/meta/" in path:
                self.p["meta"][path.rsplit("/", 1)[-1]] = json
            elif method == "GET":
                return copy.deepcopy(self.p)

        async def act(pid, job, kind, text):
            self.log.append(text)

        async def pub(e):
            return None
        for n, v in (("call", call), ("activity", act), ("publish", pub)):
            m = mock.patch.object(V, n, v)
            m.start()
            self.addCleanup(m.stop)
        V._seen_head.clear()

    def write(self, rel, text):
        (self.d / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.d / rel).write_text(text, encoding="utf-8")

    def git(self, *a):
        return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *a], cwd=self.d, capture_output=True, text=True, check=True).stdout

    def cards(self):
        return {c["id"] for c in self.p["board"]["cards"]}

    def eps(self):
        return {f"{e['method']} {e['path']}" for e in self.p["board"]["endpoints"]}

    async def save(self, msg="v"):
        return (await V.commit(self.pid, V.CommitIn(message=msg)))["hash"]

    ORDERS = "from fastapi import APIRouter\nimport redis\nrouter = APIRouter()\n\n\n@router.post('/api/orders')\ndef create_order(item):\n    return 1\n"

    async def test_version_holds_the_code_with_its_architecture(self):
        await self.save("first")
        self.assertEqual(self.cards(), {"fastapi"})  # the first version is only the starting point
        self.write("requirements.txt", "fastapi\nredis\n")
        self.write("shop/orders.py", self.ORDERS)
        self.write("web/package.json", '{"dependencies": {"react": "18"}}')
        await self.save("orders")
        self.assertEqual(self.cards(), {"fastapi", "redis", "react"})
        arch = json.loads(self.git("show", "HEAD:.immersa_cache/architecture.json"))
        self.assertEqual({c["id"] for c in arch["cards"]}, {"fastapi", "redis", "react"})  # in the SAME commit
        self.assertIn("+ Redis", self.git("log", "-1", "--format=%B"))
        self.assertEqual(next(c for c in self.p["board"]["cards"] if c["id"] == "fastapi")["pos2d"], [1.0, 2.0])
        self.assertIn("create_order", json.dumps(self.p["meta"]["logic"]))
        self.write("requirements.txt", "fastapi\n")
        self.write("shop/orders.py", self.ORDERS.replace("import redis\n", ""))
        await self.save("no redis")
        self.assertNotIn("redis", self.cards())

    async def test_saving_twice_makes_one_version(self):
        await self.save("first")
        self.write("a.py", "x = 1\n")
        self.assertTrue(await self.save())
        self.assertIsNone(await self.save())

    async def test_restore_brings_back_the_architecture_and_does_not_undo_it(self):
        await self.save("first")
        first = self.git("rev-parse", "HEAD").strip()
        self.write("requirements.txt", "fastapi\nredis\n")
        await self.save("redis")
        self.assertIn("redis", self.cards())
        await V.restore(self.pid, V.RestoreIn(hash=first))
        self.assertEqual(self.cards(), {"fastapi"})
        self.write("b.py", "y = 1\n")
        await self.save("after")
        self.assertEqual(self.cards(), {"fastapi"})
        self.write("requirements.txt", "fastapi\nredis\n")
        await self.save("again")
        self.assertIn("redis", self.cards())

    async def test_commits_made_elsewhere_are_followed_without_touching_the_repository(self):
        await self.save("first")
        self.write("requirements.txt", "fastapi\nredis\n")
        self.git("add", "requirements.txt")
        self.git("commit", "-qm", "from the IDE")
        self.write("draft.py", "z = 1\n")  # the user is in the middle of something
        before = (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain", "draft.py"))
        self.assertEqual(await V.follow_once(), self.pid)
        self.assertIn("redis", self.cards())
        self.assertEqual((self.git("rev-parse", "HEAD"), self.git("status", "--porcelain", "draft.py")), before)  # not committed, not staged
        self.assertIsNone(await V.follow_once())

    async def test_another_branch(self):
        await self.save("first")
        self.git("checkout", "-qb", "feature")
        self.write("requirements.txt", "fastapi\nredis\n")
        self.git("commit", "-qam", "redis")
        await V.follow_once()
        self.assertIn("redis", self.cards())
        self.git("stash", "-q", "--include-untracked")
        self.git("checkout", "-q", "-")
        await V.follow_once()
        self.assertNotIn("redis", self.cards())

    async def test_it_waits_while_claude_works_and_respects_the_switch(self):
        await self.save("first")
        self.write("requirements.txt", "fastapi\nredis\n")
        self.git("commit", "-qam", "x")
        self.runs = {self.pid: {}}
        self.assertIsNone(await V.follow_once())
        with self.assertRaises(AppError):
            await V.arch_sync(self.pid, V.SyncIn(now=True))
        self.runs = {}
        r = await V.arch_sync(self.pid, V.SyncIn(auto=False))
        self.assertFalse(r["auto"])
        self.assertIsNone(await V.follow_once())
        self.write("c.py", "q = 1\n")
        await self.save()
        self.assertEqual(self.cards(), {"fastapi"})
        r = await V.arch_sync(self.pid, V.SyncIn(now=True))  # by hand it works although the switch is off
        self.assertEqual((r["applied"], r["auto"]), (["+ Redis", "logic: 1 file(s)"], False))

    async def test_a_moved_file_keeps_the_words_of_its_module(self):
        self.p["meta"]["logic"]["modules"][0]["functions"] = [{"name": "health", "signature": "health()", "purpose": "is it alive"}]
        await self.save("first")
        (self.d / "src").mkdir()
        (self.d / "main.py").rename(self.d / "src/main.py")
        await self.save("moved")
        m = self.p["meta"]["logic"]["modules"][0]
        self.assertEqual((m["files"], m["functions"][0]["purpose"]), (["src/main.py"], "is it alive"))

    async def test_a_moved_file_with_windows_line_ends(self):
        self.p["meta"]["logic"]["modules"][0]["functions"] = [{"name": "health", "signature": "health()", "purpose": "is it alive"}]
        (self.d / "main.py").write_bytes(b"from fastapi import FastAPI\r\napp = FastAPI()\r\n\r\n\r\n@app.get('/health')\r\ndef health():\r\n    return 1\r\n")
        await self.save("first")
        (self.d / "src").mkdir()
        (self.d / "main.py").rename(self.d / "src/main.py")
        await self.save("moved")
        m = self.p["meta"]["logic"]["modules"][0]
        self.assertEqual((m["files"], m["functions"][0]["purpose"]), (["src/main.py"], "is it alive"))

    async def test_rewritten_history_does_not_break_it(self):
        await self.save("first")
        V.save_sync(self.pid, {**V.load_sync(self.pid), "commit": "deadbeef" * 5})
        self.write("requirements.txt", "fastapi\nredis\n")
        self.assertTrue(await self.save("x"))
        self.assertIn("redis", self.cards())

    async def test_a_broken_state_or_a_crash_never_loses_the_version(self):
        await self.save("first")
        V._sync_file(self.pid).write_text("{broken", encoding="utf-8")
        self.write("a.py", "x = 1\n")
        self.assertTrue(await self.save("x"))
        self.write("a.py", "x = 2\n")

        def boom(*a):
            raise RuntimeError("scanner bug")
        with mock.patch.object(AS, "facts", boom):
            self.assertTrue(await self.save("still saved"))
        self.assertTrue(any("not synced" in x for x in self.log))

    async def test_an_imported_repository_without_a_git_identity(self):
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "0"}):
            subprocess.run(["git", "init", "-q"], cwd=self.d, check=True)
            self.assertTrue(await self.save("first"))

    async def test_no_architecture_yet_is_explained(self):
        self.p["board"] = normalize_board({})
        await self.save("first")
        with self.assertRaisesRegex(AppError, "no architecture"):
            await V.arch_sync(self.pid, V.SyncIn(now=True))

    async def test_a_project_id_can_not_leave_the_data_folder(self):
        self.assertEqual(V._sync_file("../../etc/passwd").parent.name, "archsync")
        self.assertEqual(V._sync_file("../../etc/passwd").name, "etcpasswd.json")


class Wiring(unittest.TestCase):
    def test_routes_and_ui(self):
        self.assertIn('"/api/p/{pid}/arch-sync"', (ROOT / "services/gateway/app.py").read_text(encoding="utf-8"))
        self.assertIn("Architecture follows the code", (ROOT / "web-src/src/pc/panels.jsx").read_text(encoding="utf-8"))
        self.assertIn("Architecture follows the code", "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web/app").glob("*.js")))
        self.assertTrue(asyncio.iscoroutinefunction(V.follow_once))


if __name__ == "__main__":
    unittest.main()
