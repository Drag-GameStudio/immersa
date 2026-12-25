"""Start of the program: Docker Desktop is found and woken up even without a terminal PATH, and every service is checked before the app opens."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from shared import dockerboot as DB  # noqa: E402
import launcher  # noqa: E402


class FakeProc:
    def __init__(self, alive=True):
        self.alive, self.returncode = alive, None if alive else 1

    def poll(self):
        return None if self.alive else 1


class FakeService:
    def __init__(self, name, healthy_after=0, dies=False):
        self.name, self.n, self.after, self.dies, self.starts = name, 0, healthy_after, dies, 0
        self.proc = FakeProc(not dies)

    def healthy(self):
        self.n += 1
        return self.n > self.after and self.proc.alive

    def start(self):
        self.starts += 1
        self.proc = FakeProc(True)
        self.dies = False


class Finding(unittest.TestCase):
    def test_docker_cli_is_found_without_path(self):
        tmp = Path(tempfile.mkdtemp())
        exe = tmp / "Docker" / "Docker" / "resources" / "bin" / "docker.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        with mock.patch.object(DB.shutil, "which", return_value=None), mock.patch.object(DB, "IS_WIN", True), mock.patch.object(DB, "_roots", return_value=[tmp]):
            self.assertEqual(DB.docker_exe(), str(exe))

    def test_path_wins(self):
        with mock.patch.object(DB.shutil, "which", return_value="/x/docker.exe"):
            self.assertEqual(DB.docker_exe(), "/x/docker.exe")

    def test_installed_for_one_user(self):
        tmp = Path(tempfile.mkdtemp())
        exe, app = tmp / "DockerDesktop/resources/bin/docker.exe", tmp / "DockerDesktop/Docker Desktop.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        app.write_text("")
        with mock.patch.object(DB.shutil, "which", return_value=None), mock.patch.object(DB, "IS_WIN", True), mock.patch.object(DB, "_roots", return_value=[tmp]):
            self.assertEqual((DB.docker_exe(), DB.desktop_exe()), (str(exe), app))
        with mock.patch.object(DB, "docker_exe", return_value=str(exe)), mock.patch.object(DB, "IS_WIN", True), mock.patch.object(DB, "_roots", return_value=[]):
            self.assertEqual(DB.desktop_exe(), app)  # any other folder: found from the place of docker.exe

    def test_a_linux_script_without_an_extension_is_not_a_windows_program(self):
        """[WinError 193] on a real PC: "docker" (a shell script for WSL) was started instead of docker.exe."""
        from shared import winpath
        d, other = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (d / "docker").write_text("#!/bin/sh")

        def on_windows(found, elsewhere=None):
            with mock.patch.object(winpath, "os", mock.Mock(wraps=os, path=os.path, environ={"PATHEXT": ".EXE;.CMD"})) as o, \
                    mock.patch.object(winpath.shutil, "which", side_effect=lambda c, path=None: found if c == "docker" else elsewhere if c == "docker.cmd" else None):
                o.name = "nt"
                return winpath.which("docker")
        self.assertIsNone(on_windows(str(d / "docker")))
        self.assertEqual(on_windows(str(d / "docker"), str(other / "docker.cmd")), str(other / "docker.cmd"))
        (d / "docker.exe").write_text("")
        self.assertEqual(on_windows(str(d / "docker")), str(d / "docker.exe"))
        self.assertEqual(on_windows(str(d / "docker.EXE")), str(d / "docker.EXE"))
        self.assertIsNone(on_windows(None))

    def test_desktop_exe(self):
        tmp = Path(tempfile.mkdtemp())
        app = tmp / "Docker" / "Docker" / "Docker Desktop.exe"
        app.parent.mkdir(parents=True)
        app.write_text("")
        with mock.patch.object(DB, "IS_WIN", True), mock.patch.object(DB, "_roots", return_value=[Path("/nope"), tmp]):
            self.assertEqual(DB.desktop_exe(), app)
        with mock.patch.object(DB, "IS_WIN", False):
            self.assertIsNone(DB.desktop_exe())


class Booting(unittest.TestCase):
    def test_already_running(self):
        with mock.patch.object(DB, "probe", return_value=(True, "engine 27.0")), mock.patch.object(DB.subprocess, "Popen") as p:
            self.assertEqual(DB.boot(), "ready")
            p.assert_not_called()

    def test_stopped_engine_starts_desktop_even_if_the_cli_is_not_on_path(self):
        app = Path(tempfile.mkdtemp()) / "Docker Desktop.exe"
        with mock.patch.object(DB, "probe", return_value=(False, "error during connect")), mock.patch.object(DB, "desktop_exe", return_value=app), \
                mock.patch.object(DB, "docker_exe", return_value=None), mock.patch.object(DB.subprocess, "Popen") as p:
            self.assertEqual(DB.boot(), "starting")
            self.assertEqual(p.call_args[0][0], [str(app)])

    def test_not_installed(self):
        with mock.patch.object(DB, "probe", return_value=(False, "x")), mock.patch.object(DB, "desktop_exe", return_value=None), \
                mock.patch.object(DB, "IS_WIN", True), mock.patch.object(DB.subprocess, "Popen") as p:
            self.assertEqual(DB.boot(), "missing")
            p.assert_not_called()

    def run_probe(self, rc, out=b"", err=b""):
        r = mock.Mock(returncode=rc, stdout=out, stderr=err)
        with mock.patch.object(DB, "docker_exe", return_value="docker"), mock.patch.object(DB.subprocess, "run", return_value=r):
            return DB.probe(1)

    def test_exit_code_zero_without_a_version_is_NOT_a_running_engine(self):
        # `docker info --format ...` printed nothing and exited 0 while Docker Desktop was off - Immersa believed the engine was up and never started it
        self.assertFalse(self.run_probe(0, b"")[0])
        self.assertFalse(self.run_probe(0, b"<no value>\n")[0])
        self.assertFalse(self.run_probe(1, b"", b"error during connect: the system cannot find the file\n")[0])
        ok, seen = self.run_probe(0, b"27.3.1\n")
        self.assertTrue(ok)
        self.assertIn("27.3.1", seen)

    def test_probe_reports_why(self):
        self.assertIn("cannot find", self.run_probe(1, b"", b"line1\nerror during connect: cannot find the file\n")[1])
        with mock.patch.object(DB, "docker_exe", return_value=None):
            self.assertEqual(DB.probe(1), (False, "docker.exe not found"))

    def test_engine_timeout_counts_as_not_ready(self):
        with mock.patch.object(DB, "docker_exe", return_value="docker"), \
                mock.patch.object(DB.subprocess, "run", side_effect=DB.subprocess.TimeoutExpired("docker", 1)):
            self.assertFalse(DB.engine_ready(1))

    def test_wait_ready_stops(self):
        with mock.patch.object(DB, "engine_ready", return_value=False):
            t = time.time()
            self.assertFalse(DB.wait_ready(30, step=0.01, stop=lambda: True))
            self.assertLess(time.time() - t, 2)
        n = {"i": 0}

        def flip(*a):
            n["i"] += 1
            return n["i"] > 2
        with mock.patch.object(DB, "engine_ready", side_effect=flip):
            self.assertTrue(DB.wait_ready(30, step=0.01))

    def test_hosting_uses_the_same_finder(self):
        from services.agent import hosting as H
        with mock.patch.object(DB, "docker_exe", return_value="C:/docker.exe"):
            self.assertEqual(H.docker_exe(), "C:/docker.exe")
        with mock.patch.object(DB, "boot", return_value="starting"):
            self.assertTrue(H.boot_docker())
        with mock.patch.object(DB, "boot", return_value="ready"):
            self.assertFalse(H.boot_docker())


class LauncherThread(unittest.TestCase):
    def setUp(self):
        self.st, self.lb = dict(launcher.STATUS), dict(launcher.LABELS)

    def tearDown(self):
        launcher.STATUS.clear(); launcher.STATUS.update(self.st)
        launcher.LABELS.clear(); launcher.LABELS.update(self.lb)

    def test_ready(self):
        with mock.patch.object(DB, "boot", return_value="ready"):
            launcher.docker_boot()
        self.assertEqual(launcher.STATUS["docker"], "ready")

    def test_not_installed_is_not_an_error(self):
        with mock.patch.object(DB, "boot", return_value="missing"):
            launcher.docker_boot()
        self.assertEqual(launcher.STATUS["docker"], "ready")
        self.assertIn("not installed", launcher.LABELS["docker"])

    def test_starting_then_up(self):
        with mock.patch.object(DB, "boot", return_value="starting"), mock.patch.object(DB, "wait_ready", return_value=True):
            launcher.docker_boot()
        self.assertEqual(launcher.STATUS["docker"], "ready")

    def test_never_comes_up(self):
        with mock.patch.object(DB, "boot", return_value="starting"), mock.patch.object(DB, "wait_ready", return_value=False):
            launcher.docker_boot()
        self.assertEqual(launcher.STATUS["docker"], "failed")
        self.assertIn("by hand", launcher.LABELS["docker"])

    def test_an_exception_never_stops_immersa(self):
        with mock.patch.object(DB, "boot", side_effect=RuntimeError("boom")):
            launcher.docker_boot()
        self.assertEqual(launcher.STATUS["docker"], "failed")

    def test_splash_lists_docker(self):
        s = launcher.snapshot()
        self.assertEqual(s["items"][-1]["name"], "docker")
        self.assertEqual(s["total"], len(launcher.ORDER) + 1)


class Verify(unittest.TestCase):
    def test_all_good(self):
        sv = {n: FakeService(n) for n in launcher.ORDER}
        self.assertTrue(launcher.verify(sv, 5))
        self.assertTrue(all(launcher.STATUS[n] == "ready" for n in launcher.ORDER))

    def test_late_service_is_waited_for(self):
        sv = {n: FakeService(n) for n in launcher.ORDER}
        sv["agent"] = FakeService("agent", healthy_after=2)
        self.assertTrue(launcher.verify(sv, 10))

    def test_dead_service_is_restarted_once(self):
        sv = {n: FakeService(n) for n in launcher.ORDER}
        sv["vcs"] = FakeService("vcs", dies=True)
        self.assertTrue(launcher.verify(sv, 10))
        self.assertEqual(sv["vcs"].starts, 1)

    def test_a_service_that_never_answers_is_reported(self):
        sv = {n: FakeService(n) for n in launcher.ORDER}
        sv["speech"] = FakeService("speech", healthy_after=10 ** 6)
        self.assertFalse(launcher.verify(sv, 2))
        self.assertEqual(launcher.STATUS["speech"], "failed")

    def test_window_waits_for_the_check(self):
        src = (ROOT / "packaging" / "immersa_gui.py").read_text(encoding="utf-8")
        self.assertIn("launcher.READY.is_set()", src)
        self.assertTrue(isinstance(launcher.READY, threading.Event))


if __name__ == "__main__":
    unittest.main()


class InstalledUpdate(unittest.TestCase):
    """The installed exe has no .git: it offers an update when main is ahead of the commit it was built from."""
    def test_build_sha(self):
        from shared import updates
        d = Path(tempfile.mkdtemp())
        with mock.patch("shared.config.WEB", d):
            self.assertEqual(updates.build_sha(), "")
            (d / "build-info.json").write_text('{"sha": "ABCDEF1234567"}')
            self.assertEqual(updates.build_sha(), "abcdef1234567")
            (d / "build-info.json").write_text('{"sha": "not a sha"}')
            self.assertEqual(updates.build_sha(), "")
            (d / "build-info.json").write_text("{broken")
            self.assertEqual(updates.build_sha(), "")

    def test_ahead_means_update(self):
        from shared import updates
        cmp = {"status": "ahead", "ahead_by": 3, "commits": [{"commit": {"message": "first\n\nbody"}}, {"commit": {"message": "Merge pull request #8"}}, {"commit": {"message": "third"}}]}
        r = updates.build_update(cmp, "o/r")
        self.assertTrue(r["update"])
        self.assertEqual(r["latest"], "3 new changes")
        self.assertEqual([c["title"] for c in r["commits"]], ["third", "first"])
        self.assertTrue(all(len(c["sha"]) <= 7 for c in r["commits"]))
        self.assertTrue(r["download"].endswith("/releases/download/latest/Immersa-Setup.exe"))

    def test_no_update_cases(self):
        from shared import updates
        for c in (None, {}, {"status": "identical", "ahead_by": 0}, {"status": "behind", "ahead_by": 0}, {"status": "ahead", "ahead_by": 0}, "x"):
            self.assertFalse(updates.build_update(c, "o/r")["update"])
        self.assertEqual(updates.build_update({"status": "ahead", "ahead_by": 1, "commits": []}, "o/r")["latest"], "1 new change")

    def test_ci_stamps_the_build(self):
        wf = (ROOT / ".github" / "workflows" / "build-exe.yml").read_text(encoding="utf-8")
        self.assertIn("web/build-info.json", wf)
        self.assertIn("github.sha", wf)
        self.assertIn("web/build-info.json", (ROOT / ".gitignore").read_text(encoding="utf-8"))


    def test_installer_route_and_dialog(self):
        gw = (ROOT / "services" / "gateway" / "app.py").read_text(encoding="utf-8")
        i = gw.index("async def update_installer")
        body = gw[i:gw.index('@app.post("/api/update/restart")', i)]
        self.assertIn("if not FROZEN or os.name", body)
        self.assertIn('b.get("download")', body)       # the URL comes from our own compare result, never from the request
        self.assertIn("5_000_000", body)               # a tiny file is not an installer
        self.assertNotIn("request.", body)
        ui = (ROOT / "web-src" / "src" / "pc" / "PcApp.jsx").read_text(encoding="utf-8")
        self.assertIn("InstallerDialog", ui)
        self.assertIn("Download and run installer", ui)
        self.assertIn("updateInstaller", (ROOT / "web-src" / "src" / "core.js").read_text(encoding="utf-8"))

    def test_installer_refuses_on_a_source_copy(self):
        try:
            from fastapi.testclient import TestClient
            from services.gateway.app import app
        except Exception:
            self.skipTest("gateway needs fastapi + Python 3.12")
        import services.gateway.app as G
        with mock.patch.object(G, "FROZEN", False):
            r = TestClient(app).post("/api/update/installer")
        self.assertIn(r.status_code, (400, 401, 403))
