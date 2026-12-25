"""Smoke tests: every service imports, the gateway answers, the UI bundle is present."""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder, and IMMERSA_HOME only counts in the "installed" mode: without this line the tests
# wrote into the real data/vrsb.db (empty "Chats" projects appeared in the project list). Never remove it.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

try:
    from fastapi.testclient import TestClient
except Exception:           # httpx missing
    TestClient = None


def load(name):
    try:
        return importlib.import_module(f"services.{name}.app").app
    except SyntaxError:     # the project targets Python 3.12 (PEP 701 f-strings)
        if sys.version_info < (3, 12):
            raise unittest.SkipTest("needs Python 3.12")
        raise


class Isolation(unittest.TestCase):
    def test_tests_never_touch_the_real_data_folder(self):
        from shared import config
        self.assertNotEqual(config.DATA.resolve(), (ROOT / "data").resolve(), "tests must run in a temporary data folder")


class Services(unittest.TestCase):
    def test_every_service_has_routes(self):
        for n in ("gateway", "projects", "agent", "vcs", "speech"):
            with self.subTest(service=n):
                self.assertGreater(len(load(n).routes), 3)

    @unittest.skipIf(TestClient is None, "httpx not installed")
    def test_chats_are_split_by_kind(self):
        from services.agent import runner as R
        self.assertEqual([R.chan_of(k) for k in ("chat", "approve", "implement", "docker", "oracle", "test", "tests", "suite", "fixtests")],
                         ["arch", "arch", "arch", "devops", "devops", "devops", "tests", "tests", "tests"])
        r = R.Run("p", "suite", "x")
        self.assertEqual(r.info()["ch"], "tests")
        r.kind, r.ch = "chat", "devops"
        self.assertEqual(r.info()["ch"], "devops")

    @unittest.skipIf(TestClient is None, "httpx not installed")
    def test_new_chat_of_one_channel_keeps_the_others(self):
        PA = importlib.import_module("services.projects.app")
        import asyncio
        p = PA.insert_project("Chats", Path(tempfile.mkdtemp()), None, None, {"sessions": {"devops": "d1", "tests": "t1"}})
        asyncio.run(PA.new_chat(p["id"], "devops"))
        left = PA.load(p["id"])["meta"].get("sessions")
        self.assertEqual(left, {"tests": "t1"})

    def test_projects_folder_of_another_pc_is_asked_again(self):
        PA = importlib.import_module("services.projects.app")
        import asyncio
        old, good = PA.get_setting("projectsRoot"), Path(tempfile.mkdtemp())
        try:
            PA.set_setting("projectsRoot", str(good / "Users" / "old-name" / "projects"))
            s = asyncio.run(PA.get_settings())
            self.assertEqual((s["rootChosen"], s["rootMissing"]), (False, True))
            with self.assertRaisesRegex(PA.AppError, "not on this PC"):
                asyncio.run(PA.create_project(PA.CreateIn(title="x")))
            PA.set_setting("projectsRoot", str(good / "new"))  # not made yet, but it can be
            self.assertTrue(PA.root_ok())
        finally:
            PA.set_setting("projectsRoot", old)

    @unittest.skipIf(TestClient is None, "httpx not installed")
    def test_gateway_version(self):
        g = load("gateway")
        import services.gateway.app as GA
        c = TestClient(g)
        self.assertEqual(c.get("/api/version").status_code, 401)                      # a remote client without the PIN is refused
        self.assertEqual(c.get("/api/version", headers={"x-pin": "wrong"}).status_code, 401)
        r = c.get("/api/version", headers={"x-pin": GA.PIN})
        self.assertEqual(r.status_code, 200)
        self.assertIn("version", r.json())

    @unittest.skipIf(TestClient is None, "httpx not installed")
    def test_gateway_does_not_leak_api_without_pin(self):
        c = TestClient(load("gateway"))
        r = c.get("/api/projects")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(c.get("/internal/anything").status_code, 403)               # service-to-service routes need the internal token


class Bundle(unittest.TestCase):
    def test_ui_bundle_present(self):
        index = ROOT / "web" / "index.html"
        self.assertTrue(index.exists() or (ROOT / "web" / "app").exists())
        self.assertTrue(any((ROOT / "web" / "app").glob("*.js")), "run: cd web-src && npm i && npm run build")

    def test_ui_sources_exist(self):
        self.assertTrue((ROOT / "web-src" / "build.mjs").exists())


class Repo(unittest.TestCase):
    def test_no_secrets_committed(self):
        import re
        import subprocess
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        pat = re.compile(r"(sk-ant-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|ghp_[A-Za-z0-9]{36}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----)")
        bad = []
        for f in files:
            p = ROOT / f
            if p.suffix.lower() in (".png", ".ico", ".bmp", ".gif", ".mp4", ".woff2", ".exe") or not p.is_file() or p.stat().st_size > 3_000_000:
                continue
            if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
                bad.append(f)
        self.assertEqual(bad, [])

    def test_gitignore_covers_private_data(self):
        gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for needle in (".env", "data", "certs", "logs"):
            self.assertIn(needle, gi)

    def test_readme_links_resolve(self):
        import re
        md = (ROOT / "README.md").read_text(encoding="utf-8")
        for link in re.findall(r"\]\((?!https?:|#|mailto:)([^)\s]+)\)", md):
            with self.subTest(link=link):
                self.assertTrue((ROOT / link.split("#")[0]).exists(), link)

    def test_requirements_parse(self):
        lines = [l.strip() for l in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
        self.assertTrue([l for l in lines if l and not l.startswith("#")])


class Installer(unittest.TestCase):
    """Static checks (the PowerShell parser itself runs in CI and in packaging/check-scripts.bat)."""

    def scripts(self):
        return [ROOT / n for n in ("install.ps1", "uninstall.ps1", "start.ps1", "docs/setup.ps1", "packaging/build.ps1")]

    def test_balanced_brackets(self):
        import re
        for p in self.scripts():
            with self.subTest(script=p.name):
                t = p.read_text(encoding="utf-8-sig")
                t = re.sub(r"<#.*?#>", "", t, flags=re.S)
                t = re.sub(r"(?m)#.*$", "", t)
                t = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", "", t)
                for a, b in ("{}", "()", "[]"):
                    self.assertEqual(t.count(a), t.count(b), f"{p.name}: {a}{b}")

    def test_installer_is_safe_by_design(self):
        t = (ROOT / "install.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("Tls12", t)
        self.assertIn("Authenticode", t.replace("Get-AuthenticodeSignature", "Authenticode"))
        self.assertIn(".immersa-install.json", t)
        self.assertLessEqual(t.count("Invoke-Expression"), 1)       # only the official Claude Code installer script is run this way
        self.assertNotIn("msec.exe", t)                              # regression: typo for msiexec.exe
        self.assertIn("msiexec.exe", t)

    def test_a_folder_moved_from_another_pc_gets_a_new_environment(self):
        """.venv remembers the path of the Python it was made with; the file exists but does not start ("No Python at C:\\Users\\old...")."""
        for n in ("install.ps1", "start.ps1"):
            t = (ROOT / n).read_text(encoding="utf-8-sig")
            self.assertIn("if (-not (Test-Venv))", t)
            self.assertNotIn("if (-not (Test-Path '.venv\\Scripts\\python.exe')) {\n", t.replace("\r\n", "\n"))
        self.assertIn("-m venv --clear .venv", (ROOT / "install.ps1").read_text(encoding="utf-8-sig"))

    def test_uninstall_removes_only_recorded(self):
        t = (ROOT / "uninstall.ps1").read_text(encoding="utf-8-sig")
        self.assertIn(".immersa-install.json", t)

    def test_build_pipeline_files(self):
        for f in ("packaging/build.ps1", "packaging/immersa.spec", "packaging/immersa.iss", ".github/workflows/build-exe.yml"):
            self.assertTrue((ROOT / f).exists(), f)


if __name__ == "__main__":
    unittest.main()
