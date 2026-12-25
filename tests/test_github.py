"""GitHub integration: a small fake of the GitHub API and real Git repositories on the disk instead of github.com. No network, no real account."""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.projects.codemap import scan   # noqa: E402
from services.vcs import app as V   # noqa: E402
from services.vcs import github as GH   # noqa: E402
from shared import config   # noqa: E402
from shared.app import AppError   # noqa: E402
from shared.schemas import merge_positions, normalize_board   # noqa: E402

TOK = "ghp_" + "Test" * 9


class Fake(BaseHTTPRequestHandler):
    """The part of the GitHub API that Immersa uses."""
    repos: dict = {}
    prs: list = []
    fail: dict = {}
    seen: list = []
    base = Path()

    def log_message(self, *a): ...

    def out(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def handle_any(self):
        n = int(self.headers.get("Content-Length") or 0)
        b = json.loads(self.rfile.read(n) or b"{}")
        path = self.path.split("?")[0]
        Fake.seen.append((self.command, path, self.headers.get("Authorization")))
        if path in Fake.fail:
            return self.out(*Fake.fail[path])
        if self.headers.get("Authorization") != f"Bearer {TOK}":
            return self.out(401, {"message": "Bad credentials"})
        if path == "/user":
            return self.out(200, {"login": "dima", "html_url": "https://github.com/dima"})
        if path == "/user/repos":
            full = f"dima/{b['name']}"
            if full in Fake.repos:
                return self.out(422, {"message": "Repository creation failed.", "errors": [{"message": "name already exists on this account"}]})
            Fake.repos[full] = b["private"]
            subprocess.run(["git", "init", "-q", "--bare", str(Fake.base / f"{full}.git")], check=True)
            return self.out(201, {"full_name": full})
        full = "/".join(path.split("/")[2:4])
        if full not in Fake.repos:
            return self.out(404, {"message": "Not Found"})
        if path.endswith("/actions/runs"):
            return self.out(200, {"workflow_runs": [{"name": "ci", "conclusion": "failure", "html_url": "https://github.com/x", "head_sha": "abcdef123"}]})
        if path.endswith("/pulls"):
            if self.command == "GET":
                return self.out(200, Fake.prs)
            if any(x["head"]["ref"] == b["head"] for x in Fake.prs):
                return self.out(422, {"errors": [{"message": "A pull request already exists for dima:" + b["head"]}]})
            Fake.prs.append({"number": len(Fake.prs) + 1, "title": b["title"], "html_url": "https://github.com/pr/1", "head": {"ref": b["head"]}, "base": b["base"]})
            return self.out(201, Fake.prs[-1])
        return self.out(200, {"private": Fake.repos[full], "default_branch": "main", "html_url": f"https://github.com/{full}", "permissions": {"push": True}})

    do_GET = do_POST = handle_any


class Names(unittest.TestCase):
    def test_addresses(self):
        for t in ("https://github.com/Drag-GameStudio/immersa", "https://github.com/Drag-GameStudio/immersa.git", "git@github.com:Drag-GameStudio/immersa.git", "Drag-GameStudio/immersa",
                  "https://user:secret@github.com/Drag-GameStudio/immersa", " https://github.com/Drag-GameStudio/immersa/ "):
            self.assertEqual(GH.parse_repo(t), "Drag-GameStudio/immersa", t)
        self.assertEqual(GH.parse_repo("a/b.c"), "a/b.c")

    def test_everything_else_is_refused(self):
        for t in ("", None, "immersa", "https://gitlab.com/a/b", "https://github.com.evil.io/a/b", "https://evil.io/github.com/a/b", "--upload-pack=touch /tmp/x", "a/--b", "a/..", "../../etc", "file:///etc/passwd",
                  "ext::sh -c id", "a/b/c", "a b/c", "https://github.com/a", "a/b\nc/d", "-a/b"):
            with self.subTest(t=t), self.assertRaises(GH.GitHubError):
                GH.parse_repo(t)

    def test_repository_name_from_a_title(self):
        self.assertEqual([GH.repo_name(x) for x in ("My Shop!", "Магазин", "", "a  b--c", "..", "bot.v2")], ["My-Shop", "project", "project", "a-b-c", "project", "bot.v2"])


class Secrets(unittest.TestCase):
    def test_nothing_secret_survives_in_a_message(self):
        b64 = base64.b64encode(f"x-access-token:{TOK}".encode()).decode()
        t = GH.scrub(f"fatal: https://x-access-token:{TOK}@github.com/a/b {b64} {TOK} github_pat_11ABCDEFG0123456789", TOK)
        for bad in (TOK, b64, "x-access-token:", "github_pat_"):
            self.assertNotIn(bad, t)

    def test_the_token_goes_to_git_only_through_the_environment(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GIT_CONFIG_COUNT", None)
            e = GH.git_env(TOK)
        self.assertIn(base64.b64encode(f"x-access-token:{TOK}".encode()).decode(), e["GIT_CONFIG_VALUE_0"])
        self.assertEqual(e["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraHeader")  # never sent to another host
        self.assertEqual(e["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn(TOK, json.dumps({k: v for k, v in e.items() if not k.startswith("GIT_CONFIG_VALUE")}))
        with mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "c"}):
            e = GH.git_env(TOK)
            self.assertEqual((e["GIT_CONFIG_COUNT"], e["GIT_CONFIG_KEY_0"]), ("2", "a.b"))  # the user's own settings stay

    def test_the_saved_token_never_enters_the_environment_of_other_programs(self):
        env = config.ROOT / ".env"
        old = env.read_text(encoding="utf-8") if env.exists() else None
        try:
            config.set_env(GH.KEY, TOK)
            self.assertNotIn(GH.KEY, os.environ)
            self.assertEqual(GH.token(), (TOK, "key"))
            code = f"import os, sys; sys.path.insert(0, {str(ROOT)!r}); from shared import config; print({GH.KEY!r} in os.environ, config.env_value({GH.KEY!r}) != '')"
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ})
            self.assertEqual(r.stdout.split(), ["False", "True"], r.stderr)  # a service that starts later reads it from the file and does not export it either
        finally:
            env.write_text(old, encoding="utf-8") if old is not None else env.unlink()
            config._env_cache = (0.0, {})

    def test_git_errors_in_plain_words(self):
        for out, word in (("fatal: unable to access: Could not resolve host: github.com", "internet"), ("remote: error: GH013: Repository rule violations found\nPush protection: secret", "secret"),
                          ("remote: error: GH001: Large files detected.", "100 MB"), ("refusing to allow a Personal Access Token to create or update workflow without `workflow` scope", "Workflows"),
                          ("remote: error: GH006: Protected branch update failed", "pull request"), ("fatal: Authentication failed", "sign-in"), ("remote: Permission to a/b.git denied to c. error: 403", "may not write"),
                          ("remote: Repository not found.", "not found"), ("! [rejected] main -> main (fetch first)", "Pull first"), ("something strange", "something strange"), ("", "unknown")):
            self.assertIn(word, GH.explain(out))


class Flow(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.base = Fake.base = Path(tempfile.mkdtemp(prefix="im hub "))
        Fake.repos, Fake.prs, Fake.fail, Fake.seen = {}, [], {}, []
        cfg = self.base / "gitconfig"  # github.com is a folder on this disk
        cfg.write_text(f"[url \"{self.base.as_posix()}/\"]\n\tinsteadOf = https://github.com/\n[user]\n\tname = t\n\temail = t@t\n[init]\n\tdefaultBranch = main\n[safe]\n\tdirectory = *\n[protocol \"file\"]\n\tallow = always\n", encoding="utf-8")
        self.projects: dict[str, dict] = {}
        self.runs, self.log = {}, []
        self.p = self.add("Shop App")

        async def call(service, method, path, *, json=None, params=None, timeout=0):
            if service == "agent":
                return self.runs
            if path == "/settings":
                return {"projectsRoot": str(self.base / "projects")}
            if path == "/projects/import":
                return {"id": "new", "title": json["title"], "created": True, "kind": json["kind"]}
            p = self.projects[path.split("/")[2]]
            if path.endswith("/codemap"):
                return scan(p["workDir"])
            if path.endswith("/board/apply"):
                p["board"] = merge_positions(normalize_board(json), p["board"])
            elif method == "GET":
                return p

        async def act(pid, job, kind, text):
            self.log.append(text)

        async def none(*a):
            return None
        for t in (mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "0"}), mock.patch.object(GH, "API", f"http://127.0.0.1:{self.srv.server_port}"),
                  mock.patch.object(GH, "token", lambda: (self.tok, "key" if self.tok else "")), mock.patch.object(V, "call", call), mock.patch.object(V, "activity", act), mock.patch.object(V, "publish", none)):
            t.start()
            self.addCleanup(t.stop)
        self.tok = TOK

    def add(self, title):
        pid = "g" + os.urandom(4).hex()
        d = Path(tempfile.mkdtemp(prefix="im work "))
        (d / "app.py").write_text("x = 1\ny = 2\nz = 3\n", encoding="utf-8")
        (d / "id.txt").write_text(pid, encoding="utf-8")  # two equal projects made in the same second would have the very same first commit
        (d / ".immersa_cache").mkdir()
        (d / ".immersa_cache/chat.json").write_text("[1]", encoding="utf-8")
        self.projects[pid] = {"id": pid, "title": title, "workDir": str(d), "board": normalize_board({"summary": "A shop", "cards": [{"id": "fastapi", "category": "backend", "name": "FastAPI"}]}), "meta": {}}
        return self.projects[pid]

    def do(self, action, p=None, **kw):
        return V.github_action((p or self.p)["id"], action, V.GhIn(**kw))

    def git(self, *a, p=None):
        return subprocess.run(["git", *a], cwd=(p or self.p)["workDir"], capture_output=True, text=True, check=True).stdout.strip()

    def write(self, rel, text, p=None):
        (Path((p or self.p)["workDir"]) / rel).write_text(text, encoding="utf-8")

    async def state(self, p=None, fetch=False):
        return await V.github_state((p or self.p)["id"], fetch)

    async def second(self):
        """The same repository opened on another PC."""
        q = self.add("Shop App 2")
        import shutil
        shutil.rmtree(q["workDir"])
        subprocess.run(["git", "clone", "-q", "https://github.com/dima/Shop-App.git", q["workDir"]], check=True)
        return q

    async def fails(self, coro, text, status=None):
        with self.assertRaises(AppError) as e:
            await coro
        self.assertIn(text, e.exception.message)
        self.assertNotIn(TOK, e.exception.message)
        if status:
            self.assertEqual(e.exception.status, status)

    async def test_publish_push_and_state(self):
        r = await self.do("create")
        self.assertEqual((r["repo"], Fake.repos), ("dima/Shop-App", {"dima/Shop-App": True}))  # private unless asked otherwise
        s = await self.state(fetch=True)
        self.assertEqual((s["repo"], s["published"], s["ahead"], s["behind"], s["private"], s["check"]["state"]), ("dima/Shop-App", True, 0, 0, True, "failure"))
        self.write("app.py", "x = 5\n")
        await V.commit(self.p["id"], V.CommitIn(message="change"))
        self.assertEqual((await self.state())["ahead"], 1)
        await self.do("push")
        self.assertEqual((await self.state())["ahead"], 0)
        self.assertNotIn(TOK, (Path(self.p["workDir"]) / ".git/config").read_text(encoding="utf-8"))
        self.assertNotIn("x-access-token", self.git("remote", "-v"))

    async def test_public_needs_a_yes(self):
        await self.fails(self.do("create", private=False), "PUBLIC", 428)
        self.assertEqual(Fake.repos, {})  # nothing was created before the answer
        await self.do("create", private=False, confirm=True)
        self.write("app.py", "x = 7\n")
        await self.do("push")  # asked once

    async def test_linked_public_repository_does_not_get_the_chat_silently(self):
        Fake.repos["dima/open"] = False
        subprocess.run(["git", "init", "-q", "--bare", str(self.base / "dima/open.git")], check=True)
        await self.do("link", name="https://github.com/dima/open")
        await self.fails(self.do("push"), "PUBLIC", 428)
        self.assertFalse((await self.state())["published"])
        await self.do("push", confirm=True)
        self.assertTrue((await self.state())["published"])

    async def test_pull_brings_the_changes_and_the_architecture(self):
        await self.do("create")
        q = await self.second()
        self.write("requirements.txt", "fastapi\nredis\n", q)
        await V.commit(q["id"], V.CommitIn(message="redis"))
        await self.do("push", q)
        r = await self.do("pull")
        self.assertTrue(r["changed"])
        self.assertIn("redis", {c["id"] for c in self.p["board"]["cards"]})
        self.assertFalse((await self.do("pull"))["changed"])

    async def test_both_sides_changed(self):
        await self.do("create")
        q = await self.second()
        self.write("other.py", "a = 1\n", q)
        self.write(".immersa_cache/chat.json", "[2]", q)
        await V.commit(q["id"], V.CommitIn(message="theirs"))
        await self.do("push", q)
        self.write("app.py", "x = 9\ny = 2\nz = 3\n")
        self.write(".immersa_cache/chat.json", "[3]")
        await V.commit(self.p["id"], V.CommitIn(message="mine"))
        await self.fails(self.do("push"), "Pull first")
        await self.do("pull")  # Immersa's own files are in conflict: this PC's copy wins, the code is merged
        d = Path(self.p["workDir"])
        self.assertTrue((d / "other.py").exists())
        self.assertIn("x = 9", (d / "app.py").read_text(encoding="utf-8"))
        self.assertEqual((d / ".immersa_cache/chat.json").read_text(encoding="utf-8"), "[3]")
        await self.do("push")
        self.assertEqual((await self.state())["ahead"], 0)

    async def test_a_real_conflict_changes_nothing(self):
        await self.do("create")
        q = await self.second()
        self.write("app.py", "x = 100\n", q)
        await V.commit(q["id"], V.CommitIn(message="theirs"))
        await self.do("push", q)
        self.write("app.py", "x = 200\n")
        await V.commit(self.p["id"], V.CommitIn(message="mine"))
        before = self.git("rev-parse", "HEAD")
        await self.fails(self.do("pull"), "app.py")
        self.assertEqual((self.git("rev-parse", "HEAD"), (Path(self.p["workDir"]) / "app.py").read_text(encoding="utf-8")), (before, "x = 200\n"))
        self.assertEqual(self.git("diff", "--name-only", "--diff-filter=U"), "")

    async def test_repositories_without_a_common_history(self):
        await self.do("create")
        q = self.add("Another")
        await self.do("link", q, name="dima/Shop-App")
        await V.commit(q["id"], V.CommitIn(message="x"))
        await self.fails(self.do("pull", q), "no common history")
        await self.fails(self.do("push", q), "Pull first")  # and it is never forced

    async def test_pull_request_from_main_makes_a_branch(self):
        await self.do("create")
        main = self.git("rev-parse", "HEAD")
        self.write("app.py", "x = 3\n")
        r = await self.do("pr", title="Better x")
        self.assertRegex(r["branch"], r"^immersa/better-x-\d{8}$")
        self.assertEqual(Fake.prs[0]["base"], "main")
        self.assertEqual(subprocess.run(["git", "rev-parse", "main"], cwd=self.base / "dima/Shop-App.git", capture_output=True, text=True).stdout.strip(), main)  # main on GitHub is not touched
        again = await self.do("pr", title="Better x")
        self.assertIn("already open", again["text"])

    async def test_pull_request_mistakes(self):
        await self.fails(self.do("pr", title="x"), "not connected")
        await self.do("create")
        await self.fails(self.do("pr", title="  "), "title", 400)
        for bad in ("main", "--force", "a..b", "a b", "x.lock"):
            await self.fails(self.do("pr", title="t", branch=bad), "cannot be used", 400)
        self.write("app.py", "x = 3\n")
        Fake.fail["/repos/dima/Shop-App/pulls"] = (403, {"message": "Resource not accessible by personal access token"})
        await self.fails(self.do("pr", title="t"), "may not open a pull request")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "main")  # back where the user was

    async def test_sign_in_problems(self):
        self.tok = ""
        self.assertFalse((await V.github_account())["signedIn"])
        await self.fails(self.do("create"), "Settings → Keys", 409)
        self.tok = "ghp_wrong" + "0" * 30
        a = await V.github_account()
        self.assertFalse(a["signedIn"])
        self.assertIn("wrong or has expired", a["error"])
        self.tok = TOK
        self.assertEqual((await V.github_account())["login"], "dima")
        Fake.fail["/user"] = (403, {"message": "API rate limit exceeded"})
        self.assertIn("limit", (await V.github_account())["error"])
        with mock.patch.object(GH, "API", "http://127.0.0.1:9"):
            self.assertIn("No connection", (await V.github_account())["error"])

    async def test_the_name_is_taken_or_the_push_fails(self):
        Fake.repos["dima/Shop-App"] = True
        await self.fails(self.do("create"), "already have a repository", 409)
        self.assertEqual(self.git("remote"), "")
        real = GH.net_git

        async def broken(cwd, *a, **k):
            return (1, "remote: error: GH013 push protection") if a[0] == "push" else await real(cwd, *a, **k)
        with mock.patch.object(GH, "net_git", broken):
            await self.fails(self.do("create", name="second"), "dima/second was created, but the code was not pushed")
        self.assertEqual((await self.state())["repo"], "dima/second")  # connected: Push can simply be pressed again

    async def test_link_unlink_auto(self):
        await self.fails(self.do("link", name="https://gitlab.com/a/b"), "not a GitHub repository", 400)
        await self.fails(self.do("link", name="dima/nothing"), "")
        self.assertEqual(self.git("remote"), "")
        await self.fails(self.do("auto", auto=True), "Connect the project")
        await self.do("create")
        await self.fails(self.do("link", name="a/b"), "already has a remote")
        await self.do("auto", auto=True)
        self.write("app.py", "x = 11\n")
        await V.commit(self.p["id"], V.CommitIn(message="auto"))
        await asyncio.gather(*V._push_tasks)
        self.assertEqual((await self.state())["ahead"], 0)
        await self.do("unlink")
        s = await self.state()
        self.assertEqual((s["repo"], s["auto"]), ("", False))
        await self.fails(self.do("unlink"), "not connected")

    async def test_auto_push_without_a_connection_keeps_the_version(self):
        await self.do("create")
        await self.do("auto", auto=True)
        (self.base / "dima/Shop-App.git").rename(self.base / "gone.git")
        self.write("app.py", "x = 12\n")
        r = await V.commit(self.p["id"], V.CommitIn(message="offline"))
        await asyncio.gather(*V._push_tasks)
        self.assertTrue(r["hash"])
        self.assertTrue(any("not pushed" in x for x in self.log))
        self.assertEqual((await self.state())["ahead"], 1)

    async def test_nothing_happens_while_claude_works(self):
        await self.do("create")
        self.runs = {self.p["id"]: {}}
        for a in ("push", "pull", "pr"):
            await self.fails(self.do(a, title="t"), "Claude is working", 409)

    async def test_an_old_version_is_not_a_branch(self):
        await self.do("create")
        self.git("checkout", "-q", "--detach")
        await self.fails(self.do("push"), "old version")
        await self.fails(self.do("pull"), "old version")

    async def test_unknown_action_and_read_only(self):
        await self.fails(self.do("delete"), "Unknown action", 404)
        self.p["meta"]["readonly"] = True
        await self.fails(self.do("create"), "read-only", 409)
        self.assertTrue((await self.state())["readonly"])

    async def test_clone(self):
        await self.do("create")
        r = await V.github_clone(V.CloneIn(url="https://github.com/dima/Shop-App", kind="web"))
        self.assertTrue((Path(r["path"]) / "app.py").exists())
        self.assertEqual((r["title"], r["kind"]), ("Shop-App", "web"))
        r2 = await V.github_clone(V.CloneIn(url="dima/Shop-App"))
        self.assertTrue(r2["path"].endswith("Shop-App-2"))  # an existing folder is never touched
        await self.fails(V.github_clone(V.CloneIn(url="dima/none")), "")
        self.assertFalse((self.base / "projects/none").exists())
        await self.fails(V.github_clone(V.CloneIn(url="--config=x")), "not a GitHub repository", 400)


class Wiring(unittest.TestCase):
    def test_ui_and_routes(self):
        gw = (ROOT / "services/gateway/app.py").read_text(encoding="utf-8")
        for r in ('"/api/github"', '"/api/github/clone"', '"/api/p/{pid}/github"', '"/api/p/{pid}/github/{action}"'):
            self.assertIn(r, gw)
        built = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web/app").glob("*.js"))
        self.assertIn("Push every saved version by itself", built)
        src = (ROOT / "services/vcs/app.py").read_text(encoding="utf-8") + (ROOT / "services/vcs/github.py").read_text(encoding="utf-8")
        for never in ("--force", '"-f"', "force-with-lease", "--hard"):
            self.assertNotIn(never, src)
        self.assertNotRegex(src, r"(?<!not )AppError\(401")  # 401 means "PIN" to the UI


if __name__ == "__main__":
    unittest.main()
