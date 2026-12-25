"""Test run world: every automated test and what it calls, read from the code (nothing is executed)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.projects import testmap as T  # noqa: E402

SRC = ROOT / "web-src" / "src"

FILES = {
    "barslib/components/widgets.py": "class Button:\n    def __init__(self, page, label):\n        self.page = page\n    def click(self):\n        self.page.get_by_text('x').click()\n"
                                     "class Grid:\n    def __init__(self, page):\n        self.page = page\n    def read_rows(self):\n        return self.page.locator('tr').all()\n",
    "barslib/pages/base.py": "class BasePage:\n    def __init__(self, page):\n        self.page = page\n    def open_bank(self):\n        self.page.goto('https://x')\n",
    "barslib/pages/login.py": "from barslib.components.widgets import Button, Grid\nfrom .base import BasePage\n"
                              "class LoginPage(BasePage):\n    def __init__(self, page):\n        super().__init__(page)\n        self.submit = Button(page, 'Sign in')\n"
                              "    def login(self, user):\n        self.page.fill('#u', user)\n        self.submit.click()\n        return AccountPage(self.page)\n"
                              "class AccountPage(BasePage):\n    def __init__(self, page):\n        super().__init__(page)\n        self.grid = Grid(page)\n    def balance(self):\n        return self.grid.read_rows()\n",
    "barslib/steps/bank.py": "from barslib.pages.login import LoginPage\nimport oracledb\n"
                             "def open_and_login(page, user):\n    lp = LoginPage(page)\n    lp.open_bank()\n    return lp.login(user)\n"
                             "def db_balance(user):\n    conn = oracledb.connect('dsn')\n    return conn.cursor()\n"
                             "def unused_step():\n    pass\n",
    "tests/conftest.py": "import pytest\nfrom barslib.steps import bank\n@pytest.fixture\ndef account(page):\n    return bank.open_and_login(page, 'u')\n",
    "tests/test_balance.py": "import pytest\nfrom barslib.steps import bank\n"
                             "def test_balance_matches_db(account):\n    shown = account.balance()\n    assert shown == bank.db_balance('u')\n"
                             "@pytest.mark.parametrize('u', ['a', 'b'])\ndef test_login(page, u):\n    assert bank.open_and_login(page, u)\n"
                             "class TestAccount:\n    def test_rows(self, account):\n        assert account.balance()\n",
    "tests/login.spec.ts": "import { test, expect } from '@playwright/test';\nimport { LoginPage } from './pages/loginPage';\n"
                           "test.describe('login', () => {\n  test('opens the bank', async ({ page }) => {\n    const lp = new LoginPage(page);\n    await lp.open();\n    await page.click('#x');\n  });\n});\n",
    "tests/pages/loginPage.ts": "export class LoginPage { constructor(p){} async open(){} }\n",
}


def mk(files: dict[str, str]) -> str:
    d = Path(tempfile.mkdtemp())
    for n, t in files.items():
        p = d / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t, encoding="utf-8")
    return str(d)


def targets(d, tid):
    return [c[0].split("::")[-1] for c in d["calls"].get(tid, [])]


class Analyze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = T.analyze(mk(FILES))

    def test_every_test_is_found(self):
        names = {t["id"] for t in self.d["tests"]}
        self.assertEqual(names, {"tests/test_balance.py::test_balance_matches_db", "tests/test_balance.py::test_login", "tests/test_balance.py::TestAccount.test_rows",
                                 "tests/login.spec.ts::opens the bank"})
        login = next(t for t in self.d["tests"] if t["name"] == "test_login")
        self.assertTrue(login["params"])
        self.assertEqual(next(t for t in self.d["tests"] if t["name"] == "test_rows")["cls"], "TestAccount")
        self.assertEqual(next(t for t in self.d["tests"] if t["name"] == "opens the bank")["cls"], "login")

    def test_a_fixture_is_followed_and_its_object_type_is_known(self):
        t = "tests/test_balance.py::test_balance_matches_db"
        self.assertEqual(targets(self.d, t), ["account", "AccountPage.balance", "db_balance"])  # account.balance() is the page object the fixture returns
        self.assertEqual(self.d["syms"]["tests/conftest.py::account"]["k"], "fixture")

    def test_steps_pages_components_and_the_outside_world_are_chained(self):
        c = self.d["calls"]
        self.assertIn("barslib/steps/bank.py::open_and_login", [x[0] for x in c["tests/conftest.py::account"]])
        self.assertEqual(targets(self.d, "barslib/steps/bank.py::open_and_login"), ["LoginPage.__init__", "BasePage.open_bank", "LoginPage.login"])
        self.assertEqual(targets(self.d, "barslib/pages/login.py::LoginPage.login"), ["ext:playwright", "Button.click", "AccountPage.__init__"])
        self.assertEqual(targets(self.d, "barslib/pages/login.py::AccountPage.balance"), ["Grid.read_rows"])
        self.assertEqual(targets(self.d, "barslib/steps/bank.py::db_balance"), ["ext:oracledb", "ext:oracledb"])  # connect() and cursor(): two calls, two lines
        self.assertEqual(self.d["syms"]["ext:oracledb"]["k"], "ext")

    def test_super_attributes_and_inherited_methods(self):
        self.assertEqual(targets(self.d, "barslib/pages/login.py::LoginPage.__init__"), ["BasePage.__init__", "Button.__init__"])
        self.assertIn("BasePage.open_bank", targets(self.d, "barslib/steps/bank.py::open_and_login"))  # method of the base class, called on a LoginPage

    def test_helpers_do_not_request_fixtures_and_decorators_are_not_calls(self):
        self.assertNotIn("ext:playwright", targets(self.d, "barslib/components/widgets.py::Button.__init__"))
        self.assertNotIn("ext:pytest", targets(self.d, "tests/test_balance.py::test_login"))  # @pytest.mark.parametrize(...) is a decorator
        self.assertEqual(targets(self.d, "tests/test_balance.py::test_login"), ["ext:playwright", "open_and_login"])  # the `page` fixture, then the step

    def test_call_sites_have_lines_and_code(self):
        line, snippet = next((c[1], c[2]) for c in self.d["calls"]["barslib/steps/bank.py::open_and_login"] if c[0].endswith("open_bank"))
        self.assertEqual((line, snippet), (5, "lp.open_bank()"))

    def test_javascript_tests_show_the_files_they_use(self):
        t = "tests/login.spec.ts::opens the bank"
        self.assertEqual(targets(self.d, t), ["LoginPage", "ext:playwright"])
        self.assertNotIn("ext:@playwright/test", targets(self.d, t))  # test() / expect() are the framework, not the system

    def test_coverage_lists_what_no_test_reaches(self):
        cov = self.d["cov"]
        self.assertEqual(cov["miss"], [["barslib/steps/bank.py", ["unused_step"]]])
        self.assertEqual((cov["total"], cov["covered"]), (8, 7))
        self.assertTrue(any(d[0] == "barslib/pages" for d in cov["dirs"]))

    def test_result_is_json(self):
        json.dumps(self.d)


class Roles(unittest.TestCase):
    """Test cases of the PRODUCT vs tests of the test program itself."""

    @classmethod
    def setUpClass(cls):
        files = dict(FILES)
        files.update({
            # checks the program's own page object with a mock instead of a browser: not a product test
            "tests/unit/test_pages.py": "from unittest.mock import MagicMock\nfrom barslib.pages.login import LoginPage\ndef test_login_clicks_submit():\n    page = MagicMock()\n    LoginPage(page).login('u')\n    assert page.fill.called\n",
            # same idea, not in a unit folder: it never reaches a browser, a service or a database
            "tests/test_steps_logic.py": "from barslib.steps import bank\ndef test_unused():\n    assert bank.unused_step() is None\n",
            # a test of a service: reaches the network library directly
            "tests/test_api.py": "import requests\ndef test_health():\n    assert requests.get('http://x/health').ok\n",
            "tests/unit/test_with_db.py": "import oracledb\ndef test_x():\n    oracledb.connect('x')\n",
            "barslib/extra.py": "def only_in_a_program_test():\n    return 1\n",
            "tests/unit/test_extra.py": "from barslib.extra import only_in_a_program_test\ndef test_extra():\n    assert only_in_a_program_test() == 1\n",
            "tests/e2e/test_flow.py": "from barslib.steps import bank\ndef test_flow():\n    bank.unused_step()\n",
        })
        cls.d = T.analyze(mk(files))
        cls.role = {t["id"].split("::")[-1]: t for t in cls.d["tests"]}

    def test_real_browser_database_and_service_tests_are_cases(self):
        for n in ("test_balance_matches_db", "test_login", "TestAccount.test_rows", "test_health"):
            self.assertEqual(self.role[n]["role"], "case", n)
        self.assertIn("playwright", self.role["test_login"]["why"])
        self.assertIn("requests", self.role["test_health"]["why"])

    def test_a_test_with_a_mock_browser_checks_the_program_itself(self):
        self.assertEqual(self.role["test_login_clicks_submit"]["role"], "self")  # LoginPage.login uses self.page, but the page was handed in as a mock
        self.assertEqual(self.role["test_unused"]["role"], "self")

    def test_folders_decide_when_the_call_tree_does_not(self):
        self.assertEqual(self.role["test_x"]["role"], "self")  # unit folder wins even though it opens a database connection
        self.assertEqual(self.role["test_flow"]["role"], "case")  # e2e folder
        self.assertIn("end-to-end", self.role["test_flow"]["why"])

    def test_the_browser_object_passed_in_is_marked_so_it_does_not_count(self):
        c = self.d["calls"]["barslib/pages/login.py::LoginPage.login"]
        self.assertEqual([x[0] for x in c][0], "ext:playwright")
        self.assertEqual(c[0][3], "handed")

    def test_coverage_counts_only_what_test_cases_reach(self):
        miss = {f for f, _ in self.d["cov"]["miss"]}
        self.assertIn("barslib/extra.py", miss)  # a helper that only a test of the program uses is not covered by the product's tests
        self.assertNotIn("barslib/steps/bank.py", miss)  # e2e/test_flow.py reaches unused_step
        self.assertEqual(self.d["cases"], sum(1 for t in self.d["tests"] if t["role"] == "case"))

    def test_the_interface_hides_program_tests_by_default_and_lets_the_person_move_a_file(self):
        jsx = (SRC / "pc" / "TestRun.jsx").read_text(encoding="utf-8")
        self.assertIn("Also show tests of the test program", jsx)
        self.assertIn("setRole(g.f", jsx)
        self.assertIn("PrestartDetail", jsx)
        self.assertIn("SimpleList", jsx)
        self.assertIn("tr-mode", jsx)
        self.assertIn("chainView(map, t", jsx)
        self.assertIn("ChainDetail", jsx)
        self.assertIn("playFrom", jsx)
        self.assertIn("view.sections.length > 0", jsx)  # everything folded still draws the headings
        self.assertIn("Open inside", jsx)
        self.assertIn("Fold all", jsx)
        self.assertIn("const [showSelf, setShowSelf] = useState(false)", jsx)


BANK = {
    # a library with its own pytest plugin: the browser fixture comes from there, not from a conftest.py next to the tests
    "barslib/__init__.py": "",
    "barslib/fixtures.py": "import pytest\nfrom playwright.sync_api import sync_playwright\nfrom barslib.pages.main import MainPage\n"
                           "@pytest.fixture\ndef bars():\n    with sync_playwright() as p:\n        yield MainPage(p.chromium.launch().new_page())\n",
    "barslib/pages/__init__.py": "",
    "barslib/pages/main.py": "class MainPage:\n    def __init__(self, page):\n        self.page = page\n    def open_menu(self, name):\n        self.page.click(name)\n",
    "barslib/steps/__init__.py": "",
    "barslib/steps/accounts.py": "def open_account(bars, kind):\n    bars.open_menu(kind)\n",
    "tests/conftest.py": "pytest_plugins = ['barslib.fixtures']\n",
    # cases are named by the bank's own scheme, one folder per business area
    "tests/accounts/acc_0001_open.py": "from barslib.steps import accounts\ndef test_open_current_account(bars):\n    accounts.open_account(bars, 'current')\n",
    "tests/accounts/acc_0002_close.py": "from barslib.steps import accounts\nclass TestClose:\n    def test_close(self, bars):\n        accounts.open_account(bars, 'x')\n",
    "tests/zay/zay_0001.py": "from barslib.steps import accounts\ndef test_zay(bars):\n    accounts.open_account(bars, 'zay')\n",
    "tests/steps/helpers.py": "def build_name(x):\n    return x\n",
    "tests/selftest/test_pages.py": "from barslib.pages.main import MainPage\ndef test_menu():\n    MainPage(object()).open_menu('x')\n",
    "tests_lib/test_lib.py": "from barslib.steps import accounts\ndef test_lib():\n    accounts.open_account(object(), 'x')\n",
}


class RealisticLayout(unittest.TestCase):
    """The layout of a real regression suite: cases per area, not named test_*.py, fixtures from a plugin, helpers next to the cases."""

    @classmethod
    def setUpClass(cls):
        cls.d = T.analyze(mk(BANK))
        cls.by = {t["f"].split("/")[-1] + "::" + t["name"]: t for t in cls.d["tests"]}

    def test_cases_in_files_with_any_name_are_found(self):
        self.assertEqual(sorted(t["name"] for t in self.d["tests"] if t["role"] == "case"), ["test_close", "test_open_current_account", "test_zay"])

    def test_helpers_in_the_tests_folder_are_not_tests(self):
        self.assertNotIn("build_name", {t["name"] for t in self.d["tests"]})

    def test_the_fixture_of_a_plugin_is_followed_to_the_browser(self):
        c = self.by["acc_0001_open.py::test_open_current_account"]
        self.assertEqual(c["role"], "case")
        self.assertEqual([x[0].split("::")[-1] for x in self.d["calls"][c["id"]]], ["bars", "open_account"])
        self.assertIn("ext:playwright", [x[0] for x in self.d["calls"]["barslib/fixtures.py::bars"]])
        self.assertEqual(self.d["calls"]["barslib/steps/accounts.py::open_account"][0][0].split("::")[-1], "MainPage.open_menu")  # `bars` is the page object the fixture yields

    def test_tests_of_the_test_program_are_told_apart(self):
        self.assertEqual(self.by["test_pages.py::test_menu"]["role"], "self")   # selftest folder
        self.assertEqual(self.by["test_lib.py::test_lib"]["role"], "self")      # tests_lib folder

    def test_pytest_config_decides_which_files_are_tests(self):
        files = {"pytest.ini": "[pytest]\npython_files = case_*.py\npython_functions = check_*\npython_classes = Case*\n",
                 "suite/case_a.py": "def check_one():\n    pass\ndef test_not_this():\n    pass\nclass CaseX:\n    def check_two(self):\n        pass\n",
                 "suite/other.py": "def check_hidden():\n    pass\n"}
        d = T.analyze(mk(files))
        self.assertEqual(sorted(t["name"] for t in d["tests"]), ["check_one", "check_two"])

    def test_pyproject_pytest_options_are_read(self):
        d = T.analyze(mk({"pyproject.toml": "[tool.pytest.ini_options]\npython_files = ['tc_*.py']\n", "x/tc_1.py": "def test_a():\n    pass\n", "x/test_b.py": "def test_b():\n    pass\n"}))
        self.assertEqual(sorted(t["name"] for t in d["tests"]), ["test_a", "test_b"])  # the custom pattern is added to the default ones

    def test_star_imported_fixtures_reach_the_tests(self):
        d = T.analyze(mk({"lib/fx.py": "import pytest\nimport requests\n@pytest.fixture\ndef api():\n    return requests.Session()\n",
                          "tests/conftest.py": "from lib.fx import *\n", "tests/test_api.py": "def test_a(api):\n    api.get('x')\n"}))
        self.assertEqual(targets(d, "tests/test_api.py::test_a"), ["api", "ext:requests"])
        self.assertEqual(d["tests"][0]["role"], "case")

    def test_a_unique_fixture_name_is_found_even_without_a_visible_import(self):
        d = T.analyze(mk({"somewhere/odd.py": "import pytest\nimport oracledb\n@pytest.fixture\ndef conn():\n    return oracledb.connect('x')\n", "tests/test_db.py": "def test_a(conn):\n    conn.cursor()\n"}))
        self.assertEqual(targets(d, "tests/test_db.py::test_a"), ["conn", "ext:oracledb"])
        self.assertEqual(d["tests"][0]["role"], "case")

    def test_a_test_that_mocks_the_browser_stays_a_program_test_even_through_page_objects(self):
        d = T.analyze(mk({"pages.py": "class P:\n    def __init__(self, page):\n        self.page = page\n    def go(self):\n        self.page.goto('x')\n",
                          "tests/test_m.py": "from unittest.mock import MagicMock\nfrom pages import P\ndef test_m():\n    P(MagicMock()).go()\n"}))
        self.assertEqual(d["tests"][0]["role"], "self")

    def test_through_page_objects_without_a_mock_it_is_a_product_test(self):
        d = T.analyze(mk({"pages.py": "class P:\n    def __init__(self, page):\n        self.page = page\n    def go(self):\n        self.page.goto('x')\n",
                          "tests/test_p.py": "from pages import P\ndef test_p(page):\n    P(page).go()\n"}))
        self.assertEqual(d["tests"][0]["role"], "case")


PRESTART = {
    "lib/launch.py": "from playwright.sync_api import sync_playwright\ndef start_browser():\n    return sync_playwright().start()\n",
    "lib/dbctx.py": "import oracledb\ndef connect():\n    return oracledb.connect('dsn')\n",
    "tests/conftest.py": "import pytest\nfrom lib import launch, dbctx\n"
                         "@pytest.fixture(autouse=True)\ndef browser_up():\n    launch.start_browser()\n"
                         "@pytest.fixture(scope='session')\ndef db():\n    return dbctx.connect()\n"
                         "@pytest.fixture\ndef login(db):\n    return 1\n"
                         "@pytest.fixture\ndef rare():\n    return 2\n"
                         "def pytest_sessionstart(session):\n    dbctx.connect()\n",
    "tests/api/conftest.py": "import pytest\n@pytest.fixture(autouse=True)\ndef only_api():\n    pass\n",
    "tests/api/test_a.py": "def test_a1(db, login):\n    pass\ndef test_a2(db, login):\n    pass\n",
    "tests/ui/test_b.py": "def test_b1(db, login):\n    pass\ndef test_b2(db, login, rare):\n    pass\n",
    "tests/ui/test_c.py": "def test_c1(login):\n    pass\n",
}


class Prestart(unittest.TestCase):
    """What every test shares goes into one composite node instead of being repeated in each test's tree."""

    @classmethod
    def setUpClass(cls):
        cls.d = T.analyze(mk(PRESTART))
        cls.items = {i["id"].split("::")[-1]: i for i in cls.d["prestart"]["items"]}

    def test_autouse_session_scoped_widely_used_fixtures_and_hooks_are_prestart(self):
        self.assertEqual(set(self.items), {"browser_up", "db", "login", "only_api", "pytest_sessionstart"})
        self.assertIn("autouse", self.items["browser_up"]["why"])
        self.assertIn("session", self.items["db"]["why"])
        self.assertIn("% of the tests", self.items["login"]["why"])
        self.assertIn("hook", self.items["pytest_sessionstart"]["why"])

    def test_a_fixture_only_one_test_uses_is_not_prestart(self):
        self.assertNotIn("rare", self.items)

    def test_what_the_prestart_launches_is_named(self):
        self.assertEqual(self.d["prestart"]["drivers"], ["oracledb", "playwright"])
        self.assertEqual(self.items["browser_up"]["drivers"], ["playwright"])
        self.assertGreaterEqual(self.items["browser_up"]["parts"], 2)

    def test_a_conftest_reaches_only_the_tests_below_it(self):
        self.assertEqual(self.items["only_api"]["dir"], "tests/api")
        self.assertTrue(T.applies(self.items["only_api"], "tests/api/test_a.py"))
        self.assertFalse(T.applies(self.items["only_api"], "tests/ui/test_b.py"))
        self.assertTrue(T.applies(self.items["browser_up"], "tests/ui/test_b.py"))

    def test_a_browser_started_by_prestart_makes_every_test_a_product_test_without_asking_for_it(self):
        for t in self.d["tests"]:
            self.assertEqual(t["role"], "case", t["name"])

    def test_usefixtures_mark_is_a_fixture_request(self):
        d = T.analyze(mk({"tests/conftest.py": "import pytest\n@pytest.fixture\ndef db():\n    pass\n", "tests/test_u.py": "import pytest\n@pytest.mark.usefixtures('db')\ndef test_u():\n    pass\n"}))
        self.assertEqual(targets(d, "tests/test_u.py::test_u"), ["db"])

    def test_no_prestart_when_nothing_is_shared(self):
        d = T.analyze(mk({"tests/test_x.py": "def test_x():\n    pass\n"}))
        self.assertEqual(d["prestart"], {"items": [], "drivers": []})


class Robust(unittest.TestCase):
    def test_a_broken_file_does_not_break_the_map(self):
        d = T.analyze(mk({"tests/test_ok.py": "def test_a():\n    pass\n", "tests/test_bad.py": "def test_b(:\n"}))
        self.assertEqual([t["name"] for t in d["tests"]], ["test_a"])

    def test_no_tests_and_empty_project(self):
        self.assertEqual(T.analyze(mk({"app.py": "x = 1\n"}))["tests"], [])
        self.assertEqual(T.analyze(mk({}))["cov"]["total"], 0)

    def test_recursion_and_cycles_terminate(self):
        d = T.analyze(mk({"lib.py": "def a():\n    b()\ndef b():\n    a()\ndef c():\n    c()\n", "test_x.py": "from lib import a, c\ndef test_x():\n    a()\n    c()\n"}))
        self.assertEqual(targets(d, "test_x.py::test_x"), ["a", "c"])
        self.assertEqual(targets(d, "lib.py::a"), ["b"])

    def test_unittest_classes_and_their_setup(self):
        d = T.analyze(mk({"pages.py": "class P:\n    def go(self):\n        pass\n",
                          "test_u.py": "import unittest\nfrom pages import P\nclass T(unittest.TestCase):\n    def setUp(self):\n        self.p = P()\n    def test_go(self):\n        self.p.go()\n"}))
        self.assertEqual([t["id"] for t in d["tests"]], ["test_u.py::T.test_go"])
        self.assertEqual(targets(d, "test_u.py::T.test_go"), ["T.setUp", "P.go"])

    def test_relative_imports_and_packages_with_init(self):
        d = T.analyze(mk({"pkg/__init__.py": "", "pkg/a.py": "def f():\n    pass\n", "pkg/b.py": "from . import a\ndef g():\n    a.f()\n",
                          "tests/test_p.py": "from pkg import b\ndef test_p():\n    b.g()\n"}))
        self.assertEqual(targets(d, "tests/test_p.py::test_p"), ["g"])
        self.assertEqual(targets(d, "pkg/b.py::g"), ["f"])

    def test_a_method_name_only_one_class_has_is_followed_even_through_an_unknown_object(self):
        d = T.analyze(mk({"p.py": "class Report:\n    def export_pdf_report(self):\n        pass\n", "test_r.py": "def test_r(thing):\n    thing.export_pdf_report()\n    thing.click()\n"}))
        self.assertEqual(targets(d, "test_r.py::test_r"), ["Report.export_pdf_report"])  # `click` is too common to guess

    def test_the_map_is_reused_until_a_file_changes(self):
        root = mk({"test_a.py": "def test_a():\n    pass\n"})
        first = T.get_map(root)
        self.assertIs(T.get_map(root), first)  # nothing changed: the same map
        Path(root, "test_b.py").write_text("def test_b():\n    pass\n")
        second = T.get_map(root)
        self.assertEqual(len(second["tests"]), 2)  # a new file is picked up without a manual rescan
        self.assertNotEqual(first["stamp"], second["stamp"])
        Path(root, "test_b.py").write_text("def test_b():\n    pass\n\ndef test_c():\n    pass\n")
        self.assertEqual(len(T.get_map(root)["tests"]), 3)  # an edit of an existing file too
        before = T.get_map(root)
        self.assertIsNot(T.get_map(root, force=True), before)  # a forced rescan always reads again


def node_tree(map_: dict, tid: str) -> dict:
    js = ("import {tree} from %s;\nconst [m, id] = JSON.parse(process.argv[1]);\nconst t = tree(m, id);\n"
          "console.log(JSON.stringify({nodes: t.nodes.map(n => [n.id, n.col, n.row]), edges: t.edges.length, steps: t.steps, truncated: t.truncated}));" % json.dumps((SRC / "testgraph.js").as_uri()))
    out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps([map_, tid])], capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Graph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = T.analyze(mk(FILES))

    def test_columns_follow_the_depth_and_steps_follow_the_call_order(self):
        g = node_tree(self.d, "tests/test_balance.py::test_balance_matches_db")
        cols = {n[0].split("::")[-1]: n[1] for n in g["nodes"]}
        self.assertEqual(cols["test_balance_matches_db"], 0)
        self.assertEqual(cols["account"], 1)
        self.assertEqual(cols["open_and_login"], 2)
        self.assertEqual(cols["LoginPage.login"], 3)
        calls = [s["to"].split("::")[-1] for s in g["steps"] if not s["ret"]]
        self.assertEqual(calls[:3], ["account", "ext:playwright", "open_and_login"])
        self.assertTrue(any(s["ret"] for s in g["steps"]))

    def test_every_call_comes_back_so_the_animation_ends_where_it_started(self):
        g = node_tree(self.d, "tests/test_balance.py::test_login")
        self.assertEqual(g["steps"][-1]["to"], "tests/test_balance.py::test_login")
        self.assertEqual(len([s for s in g["steps"] if s["ret"]]), len([s for s in g["steps"] if not s["ret"]]))

    def test_a_huge_tree_is_cut_not_frozen(self):
        syms = {"t": {"q": "t", "f": "t.py", "l": 1, "k": "test", "y": ""}}
        calls = {"t": [[f"f{i}", 1, ""] for i in range(200)]}
        for i in range(200):
            syms[f"f{i}"] = {"q": f"f{i}", "f": "a.py", "l": 1, "k": "func", "y": ""}
        g = node_tree({"syms": syms, "calls": calls}, "t")
        self.assertTrue(g["truncated"])
        self.assertLessEqual(len(g["nodes"]), 70)

    def test_unknown_test_gives_an_empty_tree(self):
        self.assertEqual(node_tree({"syms": {}, "calls": {}}, "nope")["nodes"], [["nope", 0, 0]])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PrestartGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = T.analyze(mk(PRESTART))

    def test_shared_setup_is_one_node_before_the_test_and_not_repeated_inside_it(self):
        g = node_tree(self.d, "tests/ui/test_b.py::test_b2")
        cols = {n[0].split("::")[-1]: n[1] for n in g["nodes"]}
        self.assertEqual((cols["__prestart"], cols["test_b2"]), (0, 1))
        self.assertEqual(cols["rare"], 2)  # the fixture only this test uses stays in its tree
        for shared in ("db", "login", "browser_up"):
            self.assertNotIn(shared, cols)

    def test_the_animation_starts_with_the_prestart(self):
        g = node_tree(self.d, "tests/ui/test_b.py::test_b2")
        first = g["steps"][0]
        self.assertEqual((first["from"], first["to"], first["ret"]), ("__prestart", "tests/ui/test_b.py::test_b2", False))
        self.assertIn("runs before the test", first["snippet"])

    def test_a_conftest_prestart_is_not_shown_for_tests_outside_its_folder(self):
        api = node_tree(self.d, "tests/api/test_a.py::test_a1")
        ui = node_tree(self.d, "tests/ui/test_c.py::test_c1")
        self.assertEqual(api["steps"][0]["snippet"].count("only_api"), 1)
        self.assertNotIn("only_api", ui["steps"][0]["snippet"])

    def test_no_prestart_node_when_nothing_is_shared(self):
        d = T.analyze(mk({"tests/test_x.py": "def helper():\n    pass\ndef test_x():\n    helper()\n"}))
        g = node_tree(d, "tests/test_x.py::test_x")
        self.assertEqual([n[1] for n in g["nodes"]], [0, 1])
        self.assertNotIn("__prestart", [n[0] for n in g["nodes"]])


def node_script(map_: dict, tid: str) -> list:
    js = ("import {tree, script} from %s;\nconst [m, id] = JSON.parse(process.argv[1]);\nconst t = tree(m, id);\n"
          "console.log(JSON.stringify(script(m, t)));" % json.dumps((SRC / "testgraph.js").as_uri()))
    out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps([map_, tid])], capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SimpleView(unittest.TestCase):
    def test_a_click_reads_as_a_sentence_with_where_it_is_written(self):
        files = {"pages.py": "class Main:\n    def __init__(self, page):\n        self.page = page\n    def save(self):\n        self.page.click('Save')\n    def fill_name(self):\n        self.page.fill('#name', 'Ann')\n",
                 "tests/test_s.py": "from pages import Main\nfrom playwright.sync_api import Page\ndef test_s(page: Page):\n    m = Main(page)\n    m.fill_name()\n    m.save()\n"}
        rows = node_script(T.analyze(mk(files)), "tests/test_s.py::test_s")
        acts = [r for r in rows if r["kind"] == "act"]
        self.assertIn(("Click", "Save"), [(r["verb"], r["arg"]) for r in acts])
        self.assertIn(("Fill field", "#name"), [(r["verb"], r["arg"]) for r in acts])
        click = next(r for r in acts if r["verb"] == "Click")
        self.assertEqual((click["file"], click["fn"], click["line"]), ("pages.py", "Main.save", 5))
        call = next(r for r in rows if r["kind"] == "call" and r["fn"] == "Main.save")
        self.assertEqual((call["verb"], call["file"]), ("Save", "pages.py"))

    def test_the_tests_own_calls_are_level_one_even_with_a_prestart(self):
        rows = node_script(T.analyze(mk(PRESTART)), "tests/ui/test_b.py::test_b2")
        self.assertEqual(rows[0]["kind"], "pre")
        self.assertEqual(min(r["depth"] for r in rows if r["kind"] != "pre"), 1)

    def test_unknown_methods_are_turned_into_words_and_rows_are_numbered_in_order(self):
        from_js = node_script({"tests": [], "syms": {"t": {"f": "a.py", "q": "t", "l": 1, "k": "test", "y": "a.py"}, "e": {"f": "", "q": "oracledb", "l": 0, "k": "ext", "y": ""}},
                               "calls": {"t": [["e", 3, "conn.open_new_session(1)"]]}}, "t")
        self.assertEqual([(r["n"], r["verb"]) for r in from_js], [(1, "Open new session")])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class StepsChain(unittest.TestCase):
    def chain(self, files, tid, per=3, fold=(), scope=None):
        d = T.analyze(mk(files))
        js = ("import {tree, chainView} from %s;\nconst [m, id, per, fold, scope] = JSON.parse(process.argv[1]);\nconst c = chainView(m, tree(m, id, true), per, t => fold.includes(t), scope);\n"
              "console.log(JSON.stringify({heads: c.sections.map(x => [x.title, x.collapsed, x.count]), active: [...Array(60).keys()].map(i => c.activeFor(i)), sections: c.sections.map(x => [x.num, x.title]), edges: c.edges.length, nodes: c.nodes.map(n => ({i: n.i, drill: n.drill, sec: n.sec, label: n.label, sub: n.sub, kind: n.kind, fn: n.fn, file: n.file, line: n.line, acts: n.nActs, inner: n.inner.map(x => x.label), y: n.y, parent: n.parent}))}));" % json.dumps((SRC / "testgraph.js").as_uri()))
        out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps([d, tid, per, list(fold), scope])], capture_output=True, encoding="utf-8", timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)

    PAGES = ("def open_menu(page):\n    page.click('menu')\n"
             "def save(page):\n    page.click('Save')\n    page.fill('#n', 'x')\n"
             "def login(page):\n    page.goto('/login')\n    page.get_by_label('User').fill('ann')\n    page.get_by_role('button', name='Submit').click()\n")
    FILES = {"pages.py": PAGES,
             "steps.py": "from pages import open_menu, save\ndef create(page):\n    open_menu(page)\n    save(page)\n",
             "tests/test_p.py": "from steps import create\nfrom pages import login\nfrom playwright.sync_api import Page\ndef test_p(page: Page):\n    login(page)\n    create(page)\n    page.goto('/done')\n"}

    def test_the_main_group_is_the_test_itself_one_node_per_step_of_its_body(self):
        c = self.chain(self.FILES, "tests/test_p.py::test_p")
        self.assertEqual(c["sections"][0], [1, "Test"])
        main = [n for n in c["nodes"] if n["sec"] == 0]
        self.assertEqual([n["label"] for n in main], ["Login", "Create", "Open page «/done» in browser"])
        self.assertEqual([n["acts"] for n in main][:2], [3, 3])

    def test_what_happens_inside_a_step_is_listed_under_it(self):
        c = self.chain(self.FILES, "tests/test_p.py::test_p")
        login = c["nodes"][0]
        self.assertIn("Open page «/login» in browser", login["inner"])
        self.assertIn("Fill field «User» with «ann»", login["inner"])
        self.assertIn("Click button «Submit»", login["inner"])

    def test_a_step_with_one_action_is_named_after_the_action(self):
        files = {"pages.py": self.PAGES, "tests/test_q.py": "from pages import open_menu\nfrom playwright.sync_api import Page\ndef test_q(page: Page):\n    open_menu(page)\n"}
        c = self.chain(files, "tests/test_q.py::test_q")
        n = c["nodes"][0]
        self.assertEqual((n["label"], n["sub"]), ("Click «menu»", "Open menu"))
        self.assertEqual((n["file"], n["fn"], n["line"]), ("pages.py", "open_menu", 1))

    def test_a_step_with_too_much_inside_is_opened_up_into_its_substeps(self):
        steps = "".join("def s%d(page):\n    page.click('b%d')\n    page.click('c%d')\n" % (i, i, i) for i in range(4))
        big = "from h import s0, s1, s2, s3\ndef case(page):\n" + "".join("    s%d(page)\n" % i for i in range(4))
        files = {"h.py": steps, "case.py": big.replace("from h", "from h"), "tests/test_b.py": "from case import case\nfrom playwright.sync_api import Page\ndef test_b(page: Page):\n    case(page)\n"}
        c = self.chain(files, "tests/test_b.py::test_b")
        main = [n for n in c["nodes"] if n["sec"] == 0]
        self.assertEqual([n["label"] for n in main], ["S0", "S1", "S2", "S3"])  # 8 actions are too many for one node
        self.assertEqual(main[0]["parent"], "Case")

    def test_plumbing_and_logs_are_not_shown_at_all(self):
        files = {"helpers.py": "import json\ndef load(p):\n    return json.loads(p)\n", "pages.py": self.PAGES,
                 "tests/test_p.py": "from helpers import load\nfrom pages import open_menu\nfrom playwright.sync_api import Page\ndef test_p(page: Page):\n    load('x')\n    open_menu(page)\n"}
        c = self.chain(files, "tests/test_p.py::test_p")
        self.assertEqual([x[1] for x in c["sections"]], ["Test"])  # only active steps: no Helpers group
        self.assertNotIn("Load «x»", [n["label"] for n in c["nodes"]])

    def test_unrecognised_calls_are_shown_when_nothing_else_is(self):
        files = {"helpers.py": "import json\ndef load(p):\n    return json.loads(p)\n",
                 "tests/test_q.py": "from helpers import load\nfrom playwright.sync_api import Page\ndef test_q(page: Page):\n    load('x')\n"}
        c = self.chain(files, "tests/test_q.py::test_q")
        self.assertEqual([n["label"] for n in c["nodes"] if n["sec"] == 0], ["Load «x»"])

    def test_the_chain_wraps_into_rows(self):
        files = {"pages.py": self.PAGES, "tests/test_w.py": "from pages import *\n"}
        body = "".join("    open_menu(page)\n    save(page)\n    login(page)\n    open_menu(page)\n")
        files["tests/test_w.py"] = "from pages import open_menu, save, login\nfrom playwright.sync_api import Page\ndef test_w(page: Page):\n" + body
        c = self.chain(files, "tests/test_w.py::test_w")
        self.assertEqual(len({n["y"] for n in c["nodes"] if n["sec"] == 0}), 2)  # four steps, three per row

    def test_the_test_starts_where_the_work_with_the_product_starts(self):
        files = {"pages.py": self.PAGES, "db.py": "import oracledb\ndef connect_db():\n    return oracledb.connect('x')\n",
                 "tests/test_s.py": "from pages import open_menu\nfrom db import connect_db\nfrom playwright.sync_api import Page\ndef test_s(page: Page):\n    connect_db()\n    open_menu(page)\n"}
        c = self.chain(files, "tests/test_s.py::test_s")
        self.assertEqual([n["label"] for n in c["nodes"] if n["sec"] == 0], ["Click «menu»"])
        self.assertIn("Before the test", [h[0] for h in c["heads"]])
        setup = [n["label"] for n in c["nodes"] if n["sec"] != 0 and n["kind"] != "pre"]
        self.assertIn("Sign in / connect", setup)

    def test_a_folded_group_hides_its_nodes_and_the_play_stops_on_its_heading(self):
        c = self.chain(self.FILES, "tests/test_p.py::test_p", fold=["Test"])
        self.assertEqual([n for n in c["nodes"] if n["sec"] == 0], [])
        self.assertEqual(c["heads"][0], ["Test", True, 3])
        self.assertIn("sec0", c["active"])
        c2 = self.chain(self.FILES, "tests/test_p.py::test_p")
        self.assertNotIn("sec0", c2["active"])

    def test_a_big_block_can_be_opened_and_its_substeps_become_the_nodes(self):
        c = self.chain(self.FILES, "tests/test_p.py::test_p")
        login = next(n for n in c["nodes"] if n["label"] == "Login")
        self.assertTrue(login["drill"])
        self.assertFalse(next(n for n in c["nodes"] if n["label"].startswith("Open page «/done»"))["drill"])
        inside = self.chain(self.FILES, "tests/test_p.py::test_p", scope=login["i"])
        self.assertEqual(inside["sections"], [[1, "Inside «Login»"]])
        self.assertEqual([n["label"] for n in inside["nodes"]], ["Open page «/login» in browser", "Fill field «User» with «ann»", "Click button «Submit»"])
        self.assertEqual(inside["active"][0], None)  # a step outside the opened block does not light a node
        deeper = self.chain(self.FILES, "tests/test_p.py::test_p", scope=next(n for n in c["nodes"] if n["label"] == "Create")["i"])
        self.assertEqual([n["label"] for n in deeper["nodes"]], ["Click «menu»", "Save"])
        self.assertEqual([n["drill"] for n in deeper["nodes"]], [True, True])  # and "Save" can be opened again

    def test_a_prestart_goes_into_the_setup_group(self):
        c = self.chain(PRESTART, "tests/ui/test_b.py::test_b2")
        self.assertIn("pre", [n["kind"] for n in c["nodes"]])

    def test_names_say_which_page_is_opened_and_what_is_searched(self):
        cases = [("page.goto('/accounts/new')", "playwright"), ("page.get_by_role('button', name='Save').click()", "playwright"), ("page.locator('#acc').click()", "playwright"),
                 ("page.fill('#name', 'Ann')", "playwright"), ("expect(page.get_by_text('Saved')).to_be_visible()", "playwright"), ("requests.post('/api/pay', json=body)", "requests"),
                 ("driver.get('https://bank/login')", "selenium"), ("log.info('loaded')", "logging"), ("expect(page.locator('#t')).to_have_text('Done')", "playwright"),
                 ("page.get_by_role('textbox', name='Account').fill(num)", "playwright")]
        js = ("import {describe, labelOf} from %s;\nconst cs = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify(cs.map(([s, e]) => {const d = describe(s, true, e); return [labelOf(d), d.known];})));" % json.dumps((SRC / "testgraph.js").as_uri()))
        out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps(cases)], capture_output=True, encoding="utf-8", timeout=60)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout)
        self.assertEqual([g[0] for g in got], ["Open page «/accounts/new» in browser", "Click button «Save»", "Click «#acc»", "Fill field «#name» with «Ann»", "Check that «Saved» is visible", "Send POST «/api/pay»",
                                                "Open page «https://bank/login» in browser", "Info «loaded»", "Check text «Done» in «#t»", "Fill textbox «Account» with ‹num›"])
        self.assertEqual([g[1] for g in got], [True] * 7 + [False, True, True])  # logging is plumbing, not a step of the test

    def test_a_long_test_is_not_cut_in_the_report_views(self):
        n = 120
        files = {"h.py": "".join("def f%d(page):\n    page.click('b%d')\n" % (i, i) for i in range(n)),
                 "tests/test_l.py": "from h import %s\nfrom playwright.sync_api import Page\ndef test_l(page: Page):\n" + "".join("    f%d(page)\n" % i for i in range(n))}
        files["tests/test_l.py"] = files["tests/test_l.py"] % ", ".join("f%d" % i for i in range(n))
        d = T.analyze(mk(files))
        js = ("import {tree} from %s;\nconst [m, id] = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify([tree(m, id).truncated, tree(m, id, true).truncated, tree(m, id, true).steps.length]));" % json.dumps((SRC / "testgraph.js").as_uri()))
        out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps([d, "tests/test_l.py::test_l"])], capture_output=True, encoding="utf-8", timeout=60)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout)
        self.assertEqual(got[:2], [True, False])
        self.assertGreater(got[2], 4 * n - 10)  # every call and every return, none cut


class Wiring(unittest.TestCase):
    def test_the_world_exists_only_for_autotests_and_only_on_pc(self):
        core = (SRC / "core.js").read_text(encoding="utf-8")
        self.assertIn("id: 'testrun'", core)
        self.assertIn("testsOnly: true, pcOnly: true", core)
        self.assertIn("(!w.testsOnly || isTests())", core)
        self.assertIn("export const isTests = () => projectKind() === 'tests'", core)
        app = (SRC / "pc" / "PcApp.jsx").read_text(encoding="utf-8")
        self.assertIn("testrun: TestRunView", app)
        self.assertIn("/testmap", core)

    def test_gateway_and_projects_service_have_the_route(self):
        self.assertIn('"/api/p/{pid}/testmap"', (ROOT / "services" / "gateway" / "app.py").read_text(encoding="utf-8"))
        self.assertIn('"/projects/{pid}/testmap"', (ROOT / "services" / "projects" / "app.py").read_text(encoding="utf-8"))

    def test_built_bundle_has_the_world(self):
        js = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web" / "app").glob("*.js"))
        self.assertIn("Test run", js)
        self.assertIn("nothing is run", js)

    def test_endpoint_returns_the_map_of_an_imported_project(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("httpx not installed")
        import importlib
        c = TestClient(importlib.import_module("services.projects.app").app)
        d = mk(FILES)
        pid = c.post("/projects/import", json={"path": d, "kind": "tests"}).json()["id"]
        r = c.get(f"/projects/{pid}/testmap")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["tests"]), 4)


if __name__ == "__main__":
    unittest.main()
