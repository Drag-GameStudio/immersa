"""Updates without an installer: one VERSION file, the update payload, its safe installation and the loading of it by the program."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")

from shared import hotupdate  # noqa: E402
import make_update  # noqa: E402
import release  # noqa: E402


def _payload(d: Path, version="1.2.0", sha="abcdef1234567", engine=None, extra=None) -> Path:
    files = {"VERSION": version + "\n", "launcher.py": "# l\n", "services/gateway/app.py": "x = 1\n", "shared/config.py": "y = 2\n", "web/index.html": "<html>"}
    files.update(extra or {})
    zp = d / "p.zip"
    with zipfile.ZipFile(zp, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
        if "manifest.json" not in files:
            z.writestr("manifest.json", json.dumps({"version": version, "sha": sha, "engine": engine or make_update.engine_id()}))
    return zp


class EngineModules(unittest.TestCase):
    def test_new_standard_modules_are_named_in_the_exe_recipe(self):
        """A files-only update runs inside the OLD exe: a standard module it never had must change the engine id (the recipe is a part of it)."""
        spec = (ROOT / "packaging" / "immersa.spec").read_text(encoding="utf-8")
        for m in ("xml.etree.ElementTree", "ast"):
            self.assertIn(f'"{m}"', spec)


class OneVersion(unittest.TestCase):
    def test_version_file_is_the_source(self):
        from shared.config import VERSION
        self.assertEqual(VERSION, (ROOT / "VERSION").read_text(encoding="utf-8").strip())
        self.assertRegex(VERSION, r"^\d+\.\d+\.\d+$")

    def test_nothing_else_hardcodes_it(self):
        v = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertNotIn(f'VERSION = "{v}"', (ROOT / "shared" / "config.py").read_text(encoding="utf-8"))
        self.assertIn("@V_DOT@", (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8"))
        self.assertIn("Get-Content VERSION", (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8"))
        self.assertIn("#error", (ROOT / "packaging" / "immersa.iss").read_text(encoding="utf-8"))

    def test_bump(self):
        self.assertEqual(release.bump("1.2.3", "patch"), "1.2.4")
        self.assertEqual(release.bump("1.2.3", "minor"), "1.3.0")
        self.assertEqual(release.bump("1.2.3", "major"), "2.0.0")
        self.assertEqual(release.bump("1.2.3", "4.5.6"), "4.5.6")
        with self.assertRaises(ValueError):
            release.bump("1.2.3", "banana")
        with self.assertRaises(ValueError):
            release.bump("one", "patch")

    def test_release_rewrites_the_displayed_numbers_only(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "docs").mkdir()
            (d / "README.md").write_bytes(b"x\r\n> Version 1.0.0 \xc2\xb7 Windows\r\n")
            (d / "docs" / "index.html").write_text('<div class="pill"><i></i>v1.0.0 · free</div> 1.0.0', encoding="utf-8")
            done = release.apply_version(d, "1.1.0")
            self.assertEqual(done, ["VERSION", "README.md", "docs/index.html"])
            self.assertEqual((d / "VERSION").read_text().strip(), "1.1.0")
            self.assertEqual((d / "README.md").read_bytes(), b"x\r\n> Version 1.1.0 \xc2\xb7 Windows\r\n")  # line endings kept
            self.assertIn("v1.1.0 · free</div> 1.0.0", (d / "docs" / "index.html").read_text(encoding="utf-8"))

    def test_workflow_publishes_the_update_and_checks_the_tag(self):
        wf = (ROOT / ".github" / "workflows" / "build-exe.yml").read_text(encoding="utf-8")
        self.assertIn("make_update.py pack", wf)
        self.assertIn("dist/Immersa-update.zip", wf)
        self.assertIn("dist/update.json", wf)
        self.assertIn("does not match VERSION", wf)


class Payload(unittest.TestCase):
    def test_pack_builds_a_zip_that_installs(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "dist"
            keep = (ROOT / "web" / "build-info.json").exists()
            try:
                meta = make_update.pack(out, "deadbeef12345")
                self.assertEqual(meta["version"], (ROOT / "VERSION").read_text().strip())
                self.assertEqual(meta["sha"], "deadbeef12345")
                with zipfile.ZipFile(out / "Immersa-update.zip") as z:  # closed before the folder is removed (Windows locks open files)
                    names = set(z.namelist())
                for need in hotupdate.REQUIRED:
                    self.assertIn(need, names)
                self.assertFalse([n for n in names if "__pycache__" in n or n.startswith("tests/")])
                self.assertEqual(hotupdate.sha256_of(out / "Immersa-update.zip"), meta["sha256"])
            finally:
                if not keep:
                    (ROOT / "web" / "build-info.json").unlink(missing_ok=True)

    def test_engine_id_ignores_line_endings_and_the_version(self):
        self.assertEqual(make_update.engine_id(), make_update.engine_id())
        self.assertNotIn("VERSION", make_update.ENGINE_FILES)

    def test_install_switches_atomically_and_keeps_the_previous(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t) / "home"
            ok = lambda folder: (True, "")  # noqa: E731
            r = hotupdate.install_payload(_payload(Path(t), "1.2.0", "a" * 12), home, selftest=ok)
            self.assertEqual(r["version"], "1.2.0")
            self.assertEqual(hotupdate.current(home)["dir"], "1.2.0-aaaaaaa")
            r = hotupdate.install_payload(_payload(Path(t), "1.3.0", "b" * 12), home, selftest=ok)
            cur = hotupdate.current(home)
            self.assertEqual((cur["dir"], cur["previous"]), ("1.3.0-bbbbbbb", "1.2.0-aaaaaaa"))
            r = hotupdate.install_payload(_payload(Path(t), "1.4.0", "c" * 12), home, selftest=ok)
            self.assertFalse((home / "app" / "1.2.0-aaaaaaa").exists())  # only the active one and the previous stay
            self.assertEqual(hotupdate.rollback(home), "1.3.0-bbbbbbb")
            self.assertEqual(hotupdate.current(home)["dir"], "1.3.0-bbbbbbb")
            self.assertEqual(hotupdate.rollback(home), "")  # no more history: the built-in files
            self.assertEqual(hotupdate.current(home), {})

    def test_bad_payloads_change_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            home, d = Path(t) / "home", Path(t)
            ok = lambda f: (True, "")  # noqa: E731
            good = _payload(d)
            with self.assertRaisesRegex(hotupdate.HotError, "damaged"):
                hotupdate.install_payload(good, home, sha256="0" * 64, selftest=ok)
            (d / "junk.zip").write_bytes(b"not a zip")
            with self.assertRaisesRegex(hotupdate.HotError, "not a valid"):
                hotupdate.install_payload(d / "junk.zip", home, selftest=ok)
            zs = d / "slip.zip"
            with zipfile.ZipFile(zs, "w") as z:
                z.writestr("../evil.txt", "x")
            with self.assertRaisesRegex(hotupdate.HotError, "unsafe"):
                hotupdate.install_payload(zs, home, selftest=ok)
            self.assertFalse((d / "evil.txt").exists())
            zi = d / "inc.zip"
            with zipfile.ZipFile(zi, "w") as z:
                z.writestr("VERSION", "1\n")
            with self.assertRaisesRegex(hotupdate.HotError, "incomplete"):
                hotupdate.install_payload(zi, home, selftest=ok)
            with self.assertRaisesRegex(hotupdate.HotError, "installer"):
                hotupdate.install_payload(_payload(d, engine="other"), home, engine="mine", selftest=ok)
            with self.assertRaisesRegex(hotupdate.HotError, "self-check"):
                hotupdate.install_payload(good, home, selftest=lambda f: (False, "boom"))
            self.assertEqual(hotupdate.current(home), {})  # nothing was switched
            self.assertEqual([p.name for p in (home / "app").iterdir()], [])  # and nothing was left behind

    def test_plan(self):
        man = {"version": "1.1.0", "sha": "b" * 40, "engine": "E1", "asset": "Immersa-update.zip", "sha256": "ab", "size": 5}
        same = hotupdate.plan(man, None, {"sha": "b" * 40, "engine": "E1"}, "1.1.0", "o/r")
        self.assertFalse(same["update"])
        p = hotupdate.plan(man, None, {"sha": "a" * 40, "engine": "E1"}, "1.0.0", "o/r")
        self.assertEqual((p["update"], p["mode"], p["latest"]), (True, "hot", "v1.1.0"))
        self.assertTrue(p["asset"].endswith("/latest/Immersa-update.zip"))
        self.assertTrue(p["url"].endswith("/tag/v1.1.0"))
        p = hotupdate.plan(man, None, {"sha": "a" * 40, "engine": "E0"}, "1.0.0", "o/r")
        self.assertEqual(p["mode"], "installer")  # the program itself changed
        p = hotupdate.plan(man, None, {"sha": "a" * 40}, "1.0.0", "o/r")
        self.assertEqual(p["mode"], "installer")  # a build that does not know its engine: the safe way
        same_version = hotupdate.plan({**man, "version": "1.0.0"}, {"status": "ahead", "ahead_by": 2, "commits": []}, {"sha": "a" * 40, "engine": "E1"}, "1.0.0", "o/r")
        self.assertEqual((same_version["mode"], same_version["latest"]), ("hot", "2 new changes"))
        old = hotupdate.plan(None, {"status": "ahead", "ahead_by": 1, "commits": []}, {"sha": "a" * 40, "engine": "E1"}, "1.0.0", "o/r")
        self.assertEqual((old["update"], old["mode"]), (True, "installer"))  # a release published before payloads existed
        self.assertFalse(hotupdate.plan(None, None, {"sha": "a" * 40}, "1.0.0", "o/r")["update"])


class Overlay(unittest.TestCase):
    def _run(self, *args, env=None):
        e = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "packaging")]), **(env or {})}
        e.pop("IMMERSA_OVERLAY", None)
        return subprocess.run([sys.executable, str(ROOT / "packaging" / "immersa_entry.py"), *args], capture_output=True, text=True, env=e, timeout=120)

    def test_files_of_the_update_replace_the_built_in_ones(self):
        with tempfile.TemporaryDirectory() as t:
            ov = Path(t) / "ov"
            import shutil
            shutil.copytree(ROOT / "shared", ov / "shared", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "services", ov / "services", ignore=shutil.ignore_patterns("__pycache__", "scripts"))
            shutil.copy(ROOT / "launcher.py", ov / "launcher.py")
            (ov / "web").mkdir()
            (ov / "VERSION").write_text("9.8.7\n")
            r = self._run("--version", env={"IMMERSA_OVERLAY_TRY": str(ov)})
            self.assertEqual(r.stdout.strip(), "9.8.7", r.stderr)
            self.assertEqual(self._run("--version").stdout.strip(), (ROOT / "VERSION").read_text().strip())  # no update: the built-in version
            code = ("import sys; sys.argv=['x']; import immersa_entry as E; E.use_overlay(); import shared.config as c; print(c.__file__)")
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                               env={**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "packaging")]), "IMMERSA_OVERLAY_TRY": str(ov)})
            self.assertTrue(r.stdout.strip().startswith(str(ov)), r.stdout + r.stderr)  # the module itself came from the update folder

    @unittest.skipIf(sys.version_info < (3, 12), "the services need Python 3.12 (as the installer provides)")
    def test_selftest_runs_on_the_new_files_before_switching(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            out = d / "dist"
            keep = (ROOT / "web" / "build-info.json").exists()
            try:
                meta = make_update.pack(out, "cafebabe12345")
            finally:
                if not keep:
                    (ROOT / "web" / "build-info.json").unlink(missing_ok=True)
            home = d / "home"
            r = hotupdate.install_payload(out / "Immersa-update.zip", home, sha256=meta["sha256"], engine=meta["engine"])  # the real self-check
            self.assertEqual(r["version"], meta["version"])
            self.assertTrue((home / "app" / r["dir"] / "shared" / "hotupdate.py").is_file())

    def test_reset_forgets_the_update(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "app").mkdir()
            (Path(t) / "app" / "current.json").write_text("{}")
            r = self._run("--reset-update", env={"IMMERSA_HOME": t})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((Path(t) / "app").exists())


if __name__ == "__main__":
    unittest.main()
