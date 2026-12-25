"""The copy of a project on the server may be the last one: nothing may replace it with an empty folder."""
import asyncio
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.agent import devtool as DT  # noqa: E402
from services.agent import oracle as O  # noqa: E402


def tgz(**files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, x in files.items():
            i = tarfile.TarInfo(n)
            i.size = len(x)
            t.addfile(i, io.BytesIO(x))
    return b.getvalue()


class Sync(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.sent = []

        async def up(run, root, pid):
            self.sent.append("project")

        async def up_dir(run, src, dest):
            self.sent.append(dest)

        async def compose(*a, **k):
            return 0, ""
        for m in (mock.patch.object(O, "upload", up), mock.patch.object(O, "upload_dir", up_dir), mock.patch.object(DT.H, "fill_secrets", lambda w: None),
                  mock.patch.object(DT.Oracle, "compose", compose)):
            m.start()
            self.addCleanup(m.stop)
        self.p = {"id": "p1", "title": "T", "workDir": str(self.root), "meta": {}, "board": {}}

    def test_an_empty_project_is_never_sent(self):
        (self.root / "backend").mkdir()
        (self.root / ".immersa_cache").mkdir()
        (self.root / ".immersa_cache" / "x.py").write_text("x")  # Immersa's own files are not the code of the project
        with self.assertRaises(O.OracleError) as e:
            asyncio.run(DT.target_of(self.p, "oracle").sync(None))
        self.assertIn("no code", str(e.exception))
        self.assertEqual(self.sent, [])

    def test_a_project_with_code_is_sent(self):
        (self.root / "main.py").write_text("x")
        asyncio.run(DT.target_of(self.p, "oracle").sync(None))
        self.assertEqual(self.sent, ["project"])

    def test_config_sends_only_the_deploy_files(self):
        w = DT.target_of(self.p, "oracle").w
        self.assertEqual(asyncio.run(DT.op(self.p, "oracle", ["config"]))[0], 1)
        self.assertEqual(self.sent, [])
        w.mkdir(parents=True, exist_ok=True)
        (w / "docker-compose.yml").write_text("services: {}")
        self.assertEqual(asyncio.run(DT.op(self.p, "oracle", ["config"]))[0], 0)
        self.assertTrue(len(self.sent) == 1 and self.sent[0].endswith("/apps/p1/.immersa_cache/deploy"))


class Replace(unittest.TestCase):
    def go(self, home, data):
        with mock.patch.object(O, "home", lambda: home):
            return subprocess.run(["bash", "-c", O.replace_script(f"{home}/apps/p1")], input=data, capture_output=True).returncode

    def test_the_version_before_is_kept(self):
        if sys.platform == "win32":  # this script runs on the Linux server
            self.assertIn("apps-previous/p1", O.replace_script("/home/u/apps/p1"))
            return
        with tempfile.TemporaryDirectory() as h:
            app, old = Path(h, "apps/p1/a.py"), Path(h, "apps-previous/p1/a.py")
            for n in (b"1", b"2", b"3"):
                self.assertEqual(self.go(h, tgz(**{"a.py": n})), 0)
            self.assertEqual((app.read_bytes(), old.read_bytes()), (b"3", b"2"))
            self.assertNotEqual(self.go(h, b"broken upload"), 0)
            self.assertEqual((app.read_bytes(), old.read_bytes()), (b"3", b"2"))


if __name__ == "__main__":
    unittest.main()
