"""What the architecture says about the deploy follows the real server: no “not deployed yet” for a site that is live, and no risk is closed that was not proven wrong."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")  # the tests must not write into the real data folder
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import app as A  # noqa: E402
from services.agent import arch as AR
from services.agent import prompts as P

ROOT = Path(__file__).resolve().parents[1]
URL = "https://chat.1-2-3-4.sslip.io"


def board(**more):
    return {"cards": [{"id": "api", "category": "backend", "name": "FastAPI", "why": "HTTP routes, runs on this PC in tests."},
                      {"id": "hosting", "category": "hosting", "name": "Local run", "why": "Runs on the PC for now; not deployed yet."}],
            "warnings": [{"id": "1", "title": "No HTTPS yet", "cards": ["hosting"]}, {"id": "2", "title": "No database backups", "cards": []}], "links": [], **more}


class Settle(unittest.TestCase):
    def test_a_live_site_is_called_live(self):
        b = board()
        nb, closed, changed = AR.settle(b, URL, True)
        self.assertTrue(changed)
        self.assertEqual(closed, ["No HTTPS yet"])
        h = nb["cards"][1]
        self.assertEqual(h["name"], "VPS + Caddy")
        self.assertIn("chat.1-2-3-4.sslip.io", h["why"])
        self.assertNotIn("not deployed", h["why"])
        self.assertEqual(nb["cards"][0], b["cards"][0])  # only the hosting card talks about the place
        self.assertEqual([w["title"] for w in nb["warnings"]], ["No database backups"])
        self.assertFalse(AR.settle(nb, URL, True)[2])  # the second time there is nothing to do, so nothing is written

    def test_without_proof_the_risk_stays(self):
        nb, closed, _ = AR.settle(board(), "http://1.2.3.4", False)
        self.assertEqual(closed, [])
        self.assertIn("No HTTPS yet", [w["title"] for w in nb["warnings"]])
        self.assertNotIn("HTTPS", nb["cards"][1]["why"])
        self.assertFalse(AR.settle(board(), "", True)[2])

    def test_other_risks_and_own_words_are_not_touched(self):
        for t in ("TLS verification disabled", "Certificates are not validated by the TLS client", "No TLS to the PostgreSQL database", "SMTP without TLS", "Открытая регистрация", "Single process only"):
            self.assertEqual(AR.settle(board(warnings=[{"title": t}]), URL, True)[1], [], t)
        for t in ("No HTTPS", "Missing TLS", "HTTPS is not configured", "Traffic goes over plain HTTP", "Нет HTTPS", "Сайт без https", "Немає HTTPS", "Not deployed yet"):
            self.assertEqual(AR.settle(board(warnings=[{"title": t}]), URL, True)[1], [t], t)
        mine = [{"id": "h", "category": "hosting", "name": "Hetzner CX22", "why": "Two cores are enough."}]
        self.assertEqual(AR.settle(board(cards=mine, warnings=[]), URL, True)[2], False)

    def test_the_words_follow_a_new_address(self):
        nb = AR.settle(board(), URL, True)[0]
        self.assertIn("new.example", AR.settle(nb, "https://new.example", True)[0]["cards"][1]["why"])


class Reach(unittest.TestCase):
    def ask(self, answers):
        class R:
            def __init__(self, code, loc=""):
                self.status_code, self.headers = code, {"location": loc}

        class C:
            def __init__(self, **k):
                assert "verify" not in k  # the certificate must be checked

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, u):
                x = answers[u.split(":")[0]]
                if isinstance(x, Exception):
                    raise x
                return R(*x)
        with mock.patch("httpx.AsyncClient", C):
            return asyncio.run(AR.reach(URL, True))

    def test_https_must_be_real(self):
        import httpx
        self.assertEqual(self.ask({"https": (200,), "http": (308, URL + "/")}), (True, True))
        self.assertEqual(self.ask({"https": (200,), "http": (200,)}), (True, False))  # plain http still answers
        self.assertEqual(self.ask({"https": httpx.ConnectError("bad certificate"), "http": (200,)}), (False, False))
        self.assertEqual(self.ask({"https": (502,), "http": (308, URL)}), (False, False))


class InTheApp(unittest.TestCase):
    def run_it(self, dep, reach=(True, True), busy=False, b=None):
        p = {"id": "p", "board": b or board(), "meta": {"deploy": {"oracle": dep}}}
        put, said, metas = [], [], []

        async def project(pid):
            return p

        async def call(svc, how, path, json=None, **k):
            put.append(json)

        async def message(pid, role, text, *a, **k):
            said.append(text)

        async def meta(pid, k, v):
            metas.append(v)

        async def quiet(*a, **k):
            return None
        asked = mock.AsyncMock(return_value=reach)
        with mock.patch.multiple(A, project=project, call=call, message=message, activity=quiet, set_meta=meta), mock.patch.object(AR, "reach", asked), mock.patch.dict(A.running, {"p": 1} if busy else {}):
            asyncio.run(A.settle_arch("p"))
        return put, said, metas, asked

    def test_corrected_once_and_said_once(self):
        put, said, metas, _ = self.run_it({"ok": True, "url": URL, "notes": ["the shared Caddy has no site for chat, so HTTPS fails", "SQLite in a volume"]})
        self.assertEqual((len(put), len(said)), (1, 1))
        self.assertIn("No HTTPS yet", said[0])
        self.assertEqual(metas[0]["oracle"]["notes"], ["SQLite in a volume"])

    def test_nothing_is_claimed_without_a_live_site(self):
        for dep, k in (({}, {}), ({"ok": True, "url": URL, "deleted": True}, {}), ({"ok": True}, {}), ({"ok": True, "url": URL}, {"reach": (False, False)}), ({"ok": True, "url": URL}, {"busy": True})):
            put, said, _, _ = self.run_it(dep, **k)
            self.assertEqual((put, said), ([], []), (dep, k))
        ready = AR.settle(board(), URL, True)[0]
        self.assertEqual(self.run_it({"ok": True, "url": URL}, b=ready)[3].await_count, 0)  # nothing to correct: the site is not even asked

    def test_a_deploy_from_the_chat_is_published_too(self):
        p = {"id": "p", "workDir": str(ROOT), "board": board(), "meta": {}}
        with mock.patch.multiple(A, project=mock.AsyncMock(return_value=p), activity=mock.AsyncMock(), message=mock.AsyncMock(), set_deploy=mock.AsyncMock(), settle_arch=mock.AsyncMock()) as _, \
                mock.patch.object(A.DT, "op", mock.AsyncMock(return_value=(0, "up"))), mock.patch.object(A.DT, "save_target"), mock.patch.object(A.R, "manifest", return_value={}), \
                mock.patch.object(A.O, "app_port", return_value=18084), mock.patch.object(A.O, "state", return_value={"ip": "1.2.3.4"}), \
                mock.patch.object(A.O, "publish_site", mock.AsyncMock(return_value=URL)) as pub, mock.patch.object(A.H, "wait_http", mock.AsyncMock()):
            r = asyncio.run(A.devops_run("p", A.DevIn(target="oracle", args=["up"])))
            pub.assert_awaited_once_with(None, "p", 18084)
            self.assertEqual(A.set_deploy.await_args.args[2]["url"], URL)
            A.settle_arch.assert_awaited_once()
            self.assertIn(URL, r["text"])
            pub.side_effect = A.O.OracleError("no answer")
            self.assertIn("publishing the public address failed", asyncio.run(A.devops_run("p", A.DevIn(target="oracle", args=["up"])))["text"])

    def test_claude_is_told_that_it_is_live(self):
        p = {"id": "p", "title": "T", "workDir": str(ROOT), "sessionId": "s", "board": board(), "meta": {"deploy": {"oracle": {"ok": True, "url": URL}}}}
        self.assertIn(f"live at {URL}", P.header(p))
        p["meta"] = {}
        self.assertNotIn("live at", P.header(p))

    def test_no_planned_tiles(self):
        for f in ("web-src/src/pc/Arch.jsx", "web-src/src/core.js", "services/agent/arch.py", "services/gateway/app.py"):
            t = (ROOT / f).read_text(encoding="utf-8")
            for w in ("notDeployed", "archVerify", "arch/verify"):
                self.assertNotIn(w, t, f)


if __name__ == "__main__":
    unittest.main()
