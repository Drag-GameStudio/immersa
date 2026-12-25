"""Test map: every automated test of a project and what each one calls, down to the functions. Static reading only: nothing is run.

Python (pytest / unittest): tests, fixtures, classes, imports, `self.x = Page()` attributes, objects returned by helpers, calls in the order they are written.
JavaScript / TypeScript (Playwright, Cypress, Jest, Vitest): tests and the files / functions they use (one level).
The result is a call tree per test: test -> steps -> pages -> components -> the outside world (playwright, a database driver, requests...).
"""
from __future__ import annotations

import ast
import fnmatch
import os
import re
import time
from pathlib import Path

from .codemap import SKIP_DIRS

MAX_FILES, MAX_SIZE, MAX_TESTS, MAX_CALLS, MAX_MISS = 2500, 400_000, 6000, 120, 300
BUILTIN_FIXTURES = {"page": "playwright", "browser": "playwright", "context": "playwright", "browser_context": "playwright",
                    "browser_type": "playwright", "playwright": "playwright", "request": "pytest", "tmp_path": "pytest", "tmpdir": "pytest",
                    "monkeypatch": "pytest", "capsys": "pytest", "caplog": "pytest", "mocker": "pytest-mock"}
GENERIC = {"get", "set", "run", "open", "close", "start", "stop", "read", "write", "load", "save", "update", "delete", "add", "remove", "send", "init",
           "click", "fill", "wait", "check", "find", "show", "hide", "append", "items", "keys", "values", "join", "split", "format", "strip"}
# What a test case of the PRODUCT touches from the outside: a browser, an HTTP / SOAP / gRPC service, a database, a desktop UI.
# A test that never gets there only checks the test program's own helpers (a "self-test") and is not what the person wants to watch.
DRIVERS = {"playwright", "selenium", "seleniumbase", "cypress", "appium", "pyautogui", "pywinauto", "requests", "httpx", "aiohttp", "urllib3", "zeep", "suds",
           "grpc", "websockets", "websocket", "oracledb", "cx_oracle", "psycopg", "psycopg2", "pymysql", "mysql", "pyodbc", "pymssql", "sqlalchemy", "pymongo",
           "redis", "paramiko", "ldap3", "pika", "kafka", "confluent_kafka", "boto3", "robot", "@playwright/test", "puppeteer", "supertest", "axios", "node-fetch",
           "cypress-real-events", "webdriverio", "selenium-webdriver", "testcafe"}
SELF_DIRS = {"unit", "unittests", "unit_tests", "selftest", "selftests", "self_tests", "self-tests", "framework", "lib_tests", "libtests", "meta", "helpers_tests", "tools_tests"}
CASE_DIRS = {"e2e", "regression", "smoke", "sanity", "scenarios", "cases", "testcases", "test_cases", "acceptance", "ui", "api", "functional", "system", "end_to_end"}
TEST_DIRS = {"tests", "test", "testcases", "test_cases", "e2e", "regression", "smoke", "sanity", "scenarios", "acceptance", "functional", "integration", "autotests"}
MOCKS = {"MagicMock", "Mock", "AsyncMock", "create_autospec", "mocker", "patch", "monkeypatch"}
TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")
JS_TEST_FILE = re.compile(r"(\.(test|spec)\.[cm]?[jt]sx?$)|(^|/)(cypress/e2e|e2e|__tests__)/[^/]+\.[cm]?[jt]sx?$")
JS_FRAMEWORK = {"test", "it", "describe", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll", "async", "await", "if", "for", "while", "switch", "catch", "function", "return"}
JS_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"]

_cache: dict[str, tuple[str, dict]] = {}


def fx_info(f: Fn) -> tuple[bool, str]:
    """(autouse, scope) of a fixture, read from its decorator."""
    for d in f.node.decorator_list:
        if isinstance(d, ast.Call) and _dec_name(d).endswith("fixture"):
            kw = {k.arg: k.value for k in d.keywords if k.arg}
            auto = isinstance(kw.get("autouse"), ast.Constant) and bool(kw["autouse"].value)
            sc = kw.get("scope")
            return auto, (sc.value if isinstance(sc, ast.Constant) and isinstance(sc.value, str) else "function")
    return False, "function"


HOOKS = ("pytest_sessionstart", "pytest_configure", "pytest_runtest_setup", "pytest_runtest_protocol")


def applies(item: dict, test_file: str) -> bool:
    """Does a prestart item run for a test of this file? A conftest.py reaches the tests below it, a fixture of a test module only that module."""
    if item.get("file"):
        return item["file"] == test_file
    d = item.get("dir", "")
    return not d or test_file.startswith(d + "/")


def is_test_module(proj: "Project", path: str) -> bool:
    return proj.is_test(path, loose=True)


def name_matches(name: str, pats) -> bool:
    return any(fnmatch.fnmatch(name, x) if any(ch in x for ch in "*?[") else name.startswith(x) for x in pats)


SELF_DIR = re.compile(r"^(tests?[_-]?(lib|libs|framework|tools?|unit|self)|(lib|libs|framework|tools?|unit|self)[_-]?tests?|selftests?|unittests?)$")


def read_pytest_cfg(root: Path) -> dict:
    """python_files / python_functions / python_classes from pytest.ini, pyproject.toml, tox.ini or setup.cfg (what pytest itself would collect)."""
    cfg = {"files": ["test_*.py", "*_test.py"], "funcs": ["test"], "classes": ["Test"]}
    raw: dict[str, str] = {}
    try:
        import configparser
        for name, sec in (("pytest.ini", "pytest"), ("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
            f = root / name
            if f.exists():
                cp = configparser.RawConfigParser()
                cp.read_string(f.read_text(encoding="utf-8", errors="replace"))
                if cp.has_section(sec):
                    raw.update({k: v for k, v in cp.items(sec)})
                    break
    except Exception:  # noqa: BLE001
        pass
    f = root / "pyproject.toml"
    if not raw and f.exists():
        try:
            import tomllib
            t = tomllib.loads(f.read_text(encoding="utf-8", errors="replace")).get("tool", {}).get("pytest", {}).get("ini_options", {})
            raw = {k: (" ".join(v) if isinstance(v, list) else str(v)) for k, v in t.items()}
        except Exception:  # noqa: BLE001
            m = re.search(r"python_files\s*=\s*\[([^\]]*)\]", f.read_text(encoding="utf-8", errors="replace"))
            if m:
                raw["python_files"] = " ".join(re.findall(r"""['"]([^'"]+)['"]""", m.group(1)))
    for key, k2 in (("python_files", "files"), ("python_functions", "funcs"), ("python_classes", "classes")):
        v = [x for x in re.split(r"[\s,]+", raw.get(key, "")) if x]
        if v:
            cfg[k2] = v + (cfg[k2] if k2 == "files" else [])
    return cfg


class Fn:
    __slots__ = ("id", "path", "qual", "name", "node", "cls", "line", "fixture", "kind", "ret", "calls")

    def __init__(self, path, qual, node, cls, kind):
        self.path, self.qual, self.name, self.node, self.cls, self.kind = path, qual, node.name, node, cls, kind
        self.id = f"{path}::{qual}"
        self.line = node.lineno
        self.fixture = any(_dec_name(d).endswith("fixture") for d in node.decorator_list)
        self.ret, self.calls = False, None  # False = not inferred yet


class Cls:
    __slots__ = ("id", "path", "name", "node", "line", "methods", "attrs", "bases")

    def __init__(self, path, node):
        self.path, self.name, self.node, self.line = path, node.name, node, node.lineno
        self.id = f"{path}::{node.name}"
        self.methods: dict[str, Fn] = {}
        self.attrs = None  # name -> Cls, filled on demand
        self.bases = None


class Mod:
    def __init__(self, path, tree, lines):
        self.path, self.tree, self.lines = path, tree, lines
        self.imports: dict[str, tuple] = {}
        self.funcs: dict[str, Fn] = {}
        self.classes: dict[str, Cls] = {}
        self.stars: list[str] = []    # `from x import *`: a conftest that does this hands the fixtures of x to every test below it
        self.plugins: list[str] = []  # pytest_plugins = ["pkg.fixtures"]


def _dec_name(d) -> str:
    d = d.func if isinstance(d, ast.Call) else d
    parts = []
    while isinstance(d, ast.Attribute):
        parts.append(d.attr)
        d = d.value
    if isinstance(d, ast.Name):
        parts.append(d.id)
    return ".".join(reversed(parts))


def _dotted(path: str) -> str:
    p = path[:-3] if path.endswith(".py") else path
    parts = p.split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


class Project:
    def __init__(self, root: str):
        self.root = Path(root)
        self.mods: dict[str, Mod] = {}
        self.by_dotted: dict[str, str] = {}
        self.suffix: dict[str, set] = {}
        self.methods_by_name: dict[str, list[Fn]] = {}
        self.conftests: dict[str, Mod] = {}
        self.cfg = {"files": ["test_*.py", "*_test.py"], "funcs": ["test"], "classes": ["Test"]}
        self.fixtures_by_name: dict[str, list[Fn]] = {}
        self._fxmods: dict[str, list[Mod]] = {}
        self.pkgs: set[str] = set()  # dotted names of folders that hold modules (also without __init__.py)

    # ---------- reading ----------
    def load(self) -> list[str]:
        files = []
        for dp, dns, fns in os.walk(self.root):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
            rel = os.path.relpath(dp, self.root).replace("\\", "/")
            rel = "" if rel == "." else rel
            for fn in sorted(fns):
                if len(files) >= MAX_FILES:
                    return files
                files.append(f"{rel}/{fn}" if rel else fn)
        return files

    def parse_py(self, files: list[str]) -> None:
        for p in files:
            if not p.endswith(".py"):
                continue
            try:
                full = self.root / p
                if full.stat().st_size > MAX_SIZE:
                    continue
                text = full.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(text)
            except (OSError, SyntaxError, ValueError, RecursionError):
                continue
            m = Mod(p, tree, text.splitlines())
            self.mods[p] = m
            self.by_dotted[_dotted(p)] = p
        for d, p in self.by_dotted.items():
            parts = d.split(".")
            for i in range(len(parts)):
                self.suffix.setdefault(".".join(parts[i:]), set()).add(p)
                for j in range(i + 1, len(parts)):
                    self.pkgs.add(".".join(parts[i:j]))
        for m in self.mods.values():
            self._index(m)
            if m.path.rsplit("/", 1)[-1] == "conftest.py":
                self.conftests[m.path.rsplit("/", 1)[0] if "/" in m.path else ""] = m

    def _index(self, m: Mod) -> None:
        pkg = _dotted(m.path).split(".")
        if not m.path.endswith("__init__.py"):
            pkg = pkg[:-1]
        for node in ast.walk(m.tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        m.imports[a.asname] = ("mod", a.name, None)
                    else:
                        m.imports[a.name.split(".")[0]] = ("mod", a.name.split(".")[0], None)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    keep = pkg[:len(pkg) - (node.level - 1)] if node.level - 1 <= len(pkg) else []
                    base = ".".join(keep + ([node.module] if node.module else []))
                    local = True
                else:
                    local = False
                for a in node.names:
                    if a.name != "*":
                        m.imports.setdefault(a.asname or a.name, ("from", base, a.name, local))
                    elif base:
                        m.stars.append(base)
        for node in m.tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in node.targets):
                vals = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
                m.plugins += [v.value for v in vals if isinstance(v, ast.Constant) and isinstance(v.value, str)]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                m.funcs[node.name] = Fn(m.path, node.name, node, None, "func")
                if m.funcs[node.name].fixture:
                    self.fixtures_by_name.setdefault(node.name, []).append(m.funcs[node.name])
            elif isinstance(node, ast.ClassDef):
                c = Cls(m.path, node)
                m.classes[node.name] = c
                for it in node.body:
                    if isinstance(it, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        f = Fn(m.path, f"{node.name}.{it.name}", it, c, "method")
                        c.methods[it.name] = f
                        self.methods_by_name.setdefault(it.name, []).append(f)

    # ---------- modules ----------
    def find_module(self, dotted: str) -> str | None:
        if not dotted:
            return None
        if dotted in self.by_dotted:
            return self.by_dotted[dotted]
        c = self.suffix.get(dotted)
        if c and len(c) == 1:
            return next(iter(c))
        return None

    def member(self, path: str, name: str, depth: int = 0):
        m = self.mods.get(path)
        if not m:
            return None
        if name in m.funcs:
            return ("func", m.funcs[name])
        if name in m.classes:
            return ("class", m.classes[name])
        imp = m.imports.get(name)
        if imp and depth < 5:
            return self.from_import(imp, depth + 1)
        return None

    def from_import(self, imp, depth: int = 0):
        if imp[0] == "mod":
            p = self.find_module(imp[1])
            if p:
                return ("mod", p)
            return ("pkg", imp[1]) if imp[1] in self.pkgs else ("ext", imp[1].split(".")[0])
        _, base, name, local = imp
        full = f"{base}.{name}" if base else name
        sub = self.find_module(full)
        if sub:
            return ("mod", sub)
        if full in self.pkgs:
            return ("pkg", full)
        p = self.find_module(base)
        if p:
            return self.member(p, name, depth)
        return None if (local or base in self.pkgs) else ("ext", base.split(".")[0])

    # ---------- classes ----------
    def class_bases(self, c: Cls) -> list[Cls]:
        if c.bases is None:
            c.bases = []
            m = self.mods[c.path]
            for b in c.node.bases:
                r = self.expr(b, Ctx(self, m, None, {}))
                if r and r[0] == "class" and r[1] is not c:
                    c.bases.append(r[1])
        return c.bases

    def find_method(self, c: Cls, name: str, seen=None) -> Fn | None:
        seen = seen or set()
        if c.id in seen:
            return None
        seen.add(c.id)
        if name in c.methods:
            return c.methods[name]
        for b in self.class_bases(c):
            f = self.find_method(b, name, seen)
            if f:
                return f
        return None

    def class_attr(self, c: Cls, name: str):
        if c.attrs is None:
            c.attrs = {}
            for k in [c, *self.class_bases(c)]:
                m = self.mods[k.path]
                for meth in k.methods.values():
                    ctx = Ctx(self, m, k, {})
                    ctx.prime(meth)
                    for node in ast.walk(meth.node):
                        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Call, ast.Name)):
                            for t in node.targets:
                                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                                    r = self.expr(node.value, ctx)
                                    if r and r[0] in ("inst", "ext"):
                                        c.attrs.setdefault(t.attr, r)
        return c.attrs.get(name)

    # ---------- expressions ----------
    def expr(self, e, ctx: "Ctx", depth: int = 0):
        """What an expression is: ('mod', path) ('class', Cls) ('func', Fn) ('inst', Cls) ('ext', name) or None."""
        if depth > 8:
            return None
        if isinstance(e, ast.Name):
            n = e.id
            if n in ctx.vars:
                return ctx.vars[n]
            if n in ("self", "cls") and ctx.cls:
                return ("inst", ctx.cls)
            if n in ctx.mod.funcs:
                return ("func", ctx.mod.funcs[n])
            if n in ctx.mod.classes:
                return ("class", ctx.mod.classes[n])
            imp = ctx.mod.imports.get(n)
            return self.from_import(imp) if imp else None
        if isinstance(e, ast.Attribute):
            b = self.expr(e.value, ctx, depth + 1)
            if not b:
                return None
            k = b[0]
            if k == "ext":
                return b
            if k == "pkg":
                full = f"{b[1]}.{e.attr}"
                sub = self.find_module(full)
                return ("mod", sub) if sub else (("pkg", full) if full in self.pkgs else None)
            if k == "mod":
                sub = self.find_module(f"{_dotted(b[1])}.{e.attr}")
                return ("mod", sub) if sub else self.member(b[1], e.attr)
            if k in ("class", "inst"):
                c = b[1]
                f = self.find_method(c, e.attr)
                if f:
                    return ("func", f)
                a = self.class_attr(c, e.attr)
                return a
            return None
        if isinstance(e, ast.Call):
            if isinstance(e.func, ast.Name) and e.func.id == "super" and ctx.cls:
                bs = self.class_bases(ctx.cls)
                return ("inst", bs[0]) if bs else None
            f = self.expr(e.func, ctx, depth + 1)
            if not f:
                return None
            if f[0] == "class":
                return ("inst", f[1])
            if f[0] == "ext":
                return f
            if f[0] == "func":
                return self.returns(f[1])
            return None
        if isinstance(e, ast.Await):
            return self.expr(e.value, ctx, depth + 1)
        return None

    def returns(self, f: Fn):
        """The kind of object a helper hands back: `return Page(...)`, `return self`, `yield Cls(...)`."""
        if f.ret is not False:
            return f.ret
        f.ret = None
        m = self.mods[f.path]
        ctx = Ctx(self, m, f.cls, {})
        ctx.prime(f)
        for node in ast.walk(f.node):
            if isinstance(node, (ast.Return, ast.Yield)) and node.value is not None:
                r = self.expr(node.value, ctx)
                if r and r[0] in ("inst", "ext"):
                    f.ret = r
                    break
        return f.ret

    # ---------- fixtures ----------
    def is_test(self, path: str, loose: bool = False) -> bool:
        """A file of tests: it matches pytest's python_files; `loose` also takes any module under a tests/ folder (cases are not always named test_*.py)."""
        base = path.rsplit("/", 1)[-1]
        if base in ("conftest.py", "__init__.py", "setup.py"):
            return False
        if any(fnmatch.fnmatch(base, g) for g in self.cfg["files"]):
            return True
        return loose and bool({x.lower() for x in path.split("/")[:-1]} & TEST_DIRS)

    def _fixture_modules(self, path: str) -> list[Mod]:
        """Modules whose fixtures a test file sees besides conftest.py: star imports and pytest_plugins of the file and of the conftest.py files above it."""
        if path in self._fxmods:
            return self._fxmods[path]
        chain = [self.mods[path]] if path in self.mods else []
        d = path.rsplit("/", 1)[0] if "/" in path else ""
        while True:
            if d in self.conftests:
                chain.append(self.conftests[d])
            if not d:
                break
            d = d.rsplit("/", 1)[0] if "/" in d else ""
        out, seen = [], set()
        for m in chain:
            for dotted in [*m.stars, *m.plugins]:
                p = self.find_module(dotted)
                if p and p not in seen and p in self.mods:
                    seen.add(p)
                    out.append(self.mods[p])
        self._fxmods[path] = out
        return out

    def fixture(self, name: str, path: str) -> Fn | None:
        m = self.mods.get(path)
        if m and name in m.funcs and m.funcs[name].fixture:
            return m.funcs[name]
        d = path.rsplit("/", 1)[0] if "/" in path else ""
        while True:
            c = self.conftests.get(d)
            if c and name in c.funcs and c.funcs[name].fixture:
                return c.funcs[name]
            if not d:
                break
            d = d.rsplit("/", 1)[0] if "/" in d else ""
        for pm in self._fixture_modules(path):
            if name in pm.funcs and pm.funcs[name].fixture:
                return pm.funcs[name]
        c = self.fixtures_by_name.get(name) or []
        return c[0] if len(c) == 1 else None  # one fixture of that name in the whole project: it is the one (a plugin, a shared library)

    # ---------- calls of one function ----------
    def calls_of(self, f: Fn) -> list[tuple]:
        if f.calls is not None:
            return f.calls
        f.calls = []
        m = self.mods[f.path]
        ctx = Ctx(self, m, f.cls, {})
        out = []
        node = f.node
        # setup of a test class runs before every test of it
        if f.cls and f.name.startswith("test"):
            for s in ("setUp", "setup_method", "setUpClass", "setup_class"):
                sm = self.find_method(f.cls, s)
                if sm:
                    out.append((sm.id, sm.line, f"{s}()"))
        # fixtures asked for by the arguments
        asks = f.name.startswith("test") or f.fixture  # a helper's `page` argument is just a value, not a fixture request
        if asks:
            for d in node.decorator_list:  # @pytest.mark.usefixtures("db")
                if isinstance(d, ast.Call) and _dec_name(d).endswith("usefixtures"):
                    for a in d.args:
                        if isinstance(a, ast.Constant) and isinstance(a.value, str):
                            ux = self.fixture(a.value, f.path)
                            if ux and ux is not f:
                                out.append((ux.id, node.lineno, f"usefixtures {a.value}"))
        for a in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
            if a.arg in ("self", "cls") or not asks:
                continue
            fx = self.fixture(a.arg, f.path) if f.name != a.arg else None
            if fx and fx is not f:
                out.append((fx.id, node.lineno, f"fixture {a.arg}"))
            elif a.arg in BUILTIN_FIXTURES:
                out.append(("ext:" + BUILTIN_FIXTURES[a.arg], node.lineno, f"fixture {a.arg}"))
        ctx.prime(f)
        calls = [n for st in node.body for n in ast.walk(st) if isinstance(n, ast.Call)]  # not the decorators
        calls.sort(key=lambda n: (n.lineno, n.col_offset))
        for c in calls:
            r = self.expr(c.func, ctx)
            if not r:
                r = self._by_unique_name(c)
            if not r:
                continue
            snippet = (m.lines[c.lineno - 1].strip() if 0 < c.lineno <= len(m.lines) else "")[:110]
            if r[0] == "func":
                out.append((r[1].id, c.lineno, snippet))
            elif r[0] == "class":
                init = self.find_method(r[1], "__init__")
                out.append(((init.id if init else r[1].id), c.lineno, snippet))
            elif r[0] == "ext":
                # "handed": the browser object came in as an argument (a real one or a mock): it says nothing about what the test itself reaches
                out.append(("ext:" + r[1], c.lineno, snippet, "handed") if len(r) > 2 else ("ext:" + r[1], c.lineno, snippet))
        seen, uniq = set(), []
        for x in out:
            if (x[0], x[1]) not in seen:
                seen.add((x[0], x[1]))
                uniq.append(x)
        f.calls = uniq[:MAX_CALLS]
        return f.calls

    def _by_unique_name(self, c: ast.Call):
        """`x.some_unusual_method()` where x is something we could not follow: use it only if exactly one class defines that name."""
        if not isinstance(c.func, ast.Attribute):
            return None
        n = c.func.attr
        if n in GENERIC or n.startswith("_") or len(n) < 5:
            return None
        cand = self.methods_by_name.get(n) or []
        cand = [x for x in cand if not self.is_test(x.path, True) and x.path.rsplit("/", 1)[-1] != "conftest.py"]
        return ("func", cand[0]) if len(cand) == 1 else None


class Ctx:
    def __init__(self, proj: Project, mod: Mod, cls: Cls | None, vars_):
        self.proj, self.mod, self.cls, self.vars = proj, mod, cls, vars_

    def prime(self, f: Fn) -> None:
        """Types of the local names of a function: arguments (fixtures, annotations) and `x = Something(...)`."""
        proj, node = self.proj, f.node
        for a in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
            if a.arg in ("self", "cls"):
                continue
            t = None
            if a.annotation is not None:
                t = proj.expr(a.annotation, self)
                if t and t[0] == "class":
                    t = ("inst", t[1])
                elif t and t[0] != "ext":
                    t = None
            if not t:
                fx = proj.fixture(a.arg, f.path) if f.name != a.arg else None
                if fx and fx is not f:
                    t = proj.returns(fx)
                elif a.arg in BUILTIN_FIXTURES:
                    t = ("ext", BUILTIN_FIXTURES[a.arg], "handed")
            if t:
                self.vars[a.arg] = t
        stmts = [n for n in ast.walk(node) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.With, ast.AsyncWith, ast.For))]
        stmts.sort(key=lambda n: n.lineno)
        for s in stmts:
            pairs = []
            if isinstance(s, ast.Assign):
                pairs = [(t, s.value) for t in s.targets]
            elif isinstance(s, ast.AnnAssign) and s.value is not None:
                pairs = [(s.target, s.value)]
            elif isinstance(s, (ast.With, ast.AsyncWith)):
                pairs = [(i.optional_vars, i.context_expr) for i in s.items if i.optional_vars is not None]
            for target, value in pairs:
                if isinstance(target, ast.Name):
                    t = proj.expr(value, self)
                    if t and t[0] in ("inst", "ext"):
                        self.vars[target.id] = t
                    elif t and t[0] == "class" and isinstance(value, ast.Call) is False:
                        self.vars[target.id] = t


# ============================ JavaScript / TypeScript ============================
RE_JS_TEST = re.compile(r"""^[ \t]*(?:test|it)(?:\.(?:only|skip|fixme|slow|each))?\s*\(\s*(['"`])(.+?)\1""", re.M)
RE_JS_DESC = re.compile(r"""^[ \t]*(?:test\.)?describe(?:\.\w+)?\s*\(\s*(['"`])(.+?)\1""", re.M)
RE_JS_IMPORT = re.compile(r"""import\s+(?:(\w+)\s*,?\s*)?(?:\{([^}]*)\}|\*\s+as\s+(\w+))?\s*from\s*['"]([^'"]+)['"]|(?:const|let|var)\s+(?:(\w+)|\{([^}]*)\})\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""")


def _js_resolve(files: set[str], frm: str, spec: str) -> str | None:
    if not spec.startswith("."):
        return None
    base = os.path.normpath(os.path.join(os.path.dirname(frm), spec)).replace("\\", "/")
    for cand in [base, *[base + e for e in JS_EXT], *[f"{base}/index{e}" for e in JS_EXT]]:
        if cand in files:
            return cand
    return None


def _js_def_line(text_lines: list[str], name: str) -> int:
    rx = re.compile(rf"(?:function\*?\s+{re.escape(name)}\b|class\s+{re.escape(name)}\b|(?:const|let|var)\s+{re.escape(name)}\b|^\s*(?:async\s+)?{re.escape(name)}\s*\()")
    for i, ln in enumerate(text_lines, 1):
        if rx.search(ln):
            return i
    return 1


def scan_js(root: Path, files: list[str], tests: list[dict], syms: dict, calls: dict) -> None:
    fset = set(files)
    cache: dict[str, list[str]] = {}

    def lines_of(p):
        if p not in cache:
            try:
                cache[p] = (root / p).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                cache[p] = []
        return cache[p]

    for p in files:
        if not JS_TEST_FILE.search(p) or len(tests) >= MAX_TESTS:
            continue
        ls = lines_of(p)
        text = "\n".join(ls)
        if len(text) > MAX_SIZE:
            continue
        imports: dict[str, tuple[str | None, str]] = {}  # local name -> (project file or None, package spec)
        for m in RE_JS_IMPORT.finditer(text):
            default, named, star, spec, rdef, rnamed, rspec = m.groups()
            spec = spec or rspec
            names = [x for x in [default, star, rdef] if x]
            for part in (named or rnamed or "").split(","):
                part = part.strip()
                if part:
                    names.append(part.split(" as ")[-1].split(":")[-1].strip())
            tgt = _js_resolve(fset, p, spec)
            for n in names:
                imports[n] = (tgt, spec)
        starts = [(text.count("\n", 0, m.start()) + 1, m.group(2)) for m in RE_JS_TEST.finditer(text)]
        descs = [(text.count("\n", 0, m.start()) + 1, m.group(2)) for m in RE_JS_DESC.finditer(text)]
        for k, (line, name) in enumerate(starts):
            end = starts[k + 1][0] - 1 if k + 1 < len(starts) else len(ls)
            region = ls[line - 1:end]
            body = "\n".join(region)
            tid = f"{p}::{name}"
            sym = {"f": p, "q": name, "l": line, "k": "test", "y": os.path.dirname(p)}
            syms[tid] = sym
            suite = next((d[1] for d in reversed(descs) if d[0] < line), "")
            tests.append({"id": tid, "f": p, "q": name, "l": line, "cls": suite, "name": name, "params": False, "marks": []})
            out: list[tuple] = []
            seen = set()
            for m in re.finditer(r"\b(?:new\s+)?(\w+)(?:\s*\.\s*(\w+))?\s*\(", body):
                a, b = m.group(1), m.group(2)
                if a in JS_FRAMEWORK:
                    continue
                imp = imports.get(a)
                ln = line + body.count("\n", 0, m.start())
                snippet = region[ln - line].strip()[:110] if ln - line < len(region) else ""
                if imp and imp[0]:
                    q = b or a
                    sid = f"{imp[0]}::{q}"
                    if sid not in syms:
                        syms[sid] = {"f": imp[0], "q": q, "l": _js_def_line(lines_of(imp[0]), q), "k": "func", "y": os.path.dirname(imp[0])}
                    key = (sid, ln)
                elif imp:
                    pkg = "/".join(imp[1].split("/")[:2]) if imp[1].startswith("@") else imp[1].split("/")[0]
                    sid = "ext:" + pkg
                    key = (sid, 0)
                elif a == "cy":
                    sid, key = "ext:cypress", ("ext:cypress", 0)
                elif a in ("page", "browser", "context", "request"):
                    sid, key = "ext:playwright", ("ext:playwright", 0)
                else:
                    continue
                if key in seen:
                    continue
                seen.add(key)
                out.append((sid, ln, snippet))
            calls[tid] = out[:MAX_CALLS]


# ============================ the map ============================
def analyze(root: str) -> dict:
    t0 = time.time()
    proj = Project(root)
    proj.cfg = read_pytest_cfg(Path(root))
    files = proj.load()
    proj.parse_py(files)
    tests: list[dict] = []
    syms: dict[str, dict] = {}
    calls: dict[str, list] = {}

    def layer(path: str) -> str:
        return os.path.dirname(path)

    # --- python tests ---
    fp, cp = proj.cfg["funcs"], proj.cfg["classes"]
    test_fn: dict[str, Fn] = {}
    for path, m in proj.mods.items():
        if not proj.is_test(path, loose=True) or len(tests) >= MAX_TESTS:
            continue
        found: list[Fn] = [f for n, f in m.funcs.items() if name_matches(n, fp) and not f.fixture]
        for c in m.classes.values():
            unit = any(getattr(b, "attr", getattr(b, "id", "")) == "TestCase" for b in c.node.bases)
            if name_matches(c.name, cp) or unit:
                found += [f for n, f in c.methods.items() if name_matches(n, fp) or (unit and n.startswith("test"))]
        for f in sorted(found, key=lambda x: x.line):
            marks = []
            params = False
            for d in f.node.decorator_list:
                dn = _dec_name(d)
                if dn.endswith("parametrize"):
                    params = True
                elif ".mark." in dn:
                    marks.append(dn.split(".mark.")[-1])
            test_fn[f.id] = f
            names = {n.id for n in ast.walk(f.node) if isinstance(n, ast.Name)} | {a.arg for a in f.node.args.args}
            tests.append({"id": f.id, "f": path, "q": f.qual, "l": f.line, "cls": f.cls.name if f.cls else "", "name": f.name, "params": params, "marks": marks[:4],
                          "mock": bool(names & MOCKS)})

    # --- prestart: what the tests share (launching the browser, the database connection, a login...) ---
    def _self_dir(t: dict) -> bool:
        parts = set(x.lower() for x in t["f"].split("/")[:-1])
        return bool(parts & SELF_DIRS or any(SELF_DIR.match(x) for x in parts))

    base = [t for t in tests if t["id"] in test_fn and not _self_dir(t)]
    fixture_fns = {f.id: f for lst in proj.fixtures_by_name.values() for f in lst}
    asked: dict[str, int] = {}
    for t in base:
        for tgt in {c[0] for c in proj.calls_of(test_fn[t["id"]])}:
            if tgt in fixture_fns:
                asked[tgt] = asked.get(tgt, 0) + 1
    pre_items: list[dict] = []
    for fid, f in fixture_fns.items():
        auto, scope = fx_info(f)
        n = asked.get(fid, 0)
        pct = round(100 * n / len(base)) if base else 0
        if auto:
            why = "runs before every test (autouse)"
        elif scope in ("session", "package") and n >= 2 and pct >= 50:
            why = f"{scope}-scoped setup, used by {pct}% of the tests"
        elif len(base) >= 3 and pct >= 90:
            why = f"used by {pct}% of the tests"
        else:
            continue
        conf = f.path.rsplit("/", 1)[-1] == "conftest.py"
        item = {"id": fid, "why": why}
        if conf:
            item["dir"] = f.path.rsplit("/", 1)[0] if "/" in f.path else ""
        elif is_test_module(proj, f.path):
            item["file"] = f.path
        pre_items.append(item)
    for path, m in proj.conftests.items():
        for hn in HOOKS:
            if hn in m.funcs:
                pre_items.append({"id": m.funcs[hn].id, "why": "pytest hook: runs at the start of the session", "dir": m.path.rsplit("/", 1)[0] if "/" in m.path else ""})

    # --- the call tree of every test (and of everything it reaches) ---
    reached: set[str] = set()
    by_id: dict[str, Fn] = {}
    for m in proj.mods.values():
        for f in m.funcs.values():
            by_id[f.id] = f
        for c in m.classes.values():
            by_id[c.id] = None  # class marker (constructor without __init__)
            for f in c.methods.values():
                by_id[f.id] = f
    classes = {c.id: c for m in proj.mods.values() for c in m.classes.values()}
    stack = [t["id"] for t in tests if t["id"] in by_id] + [i["id"] for i in pre_items if i["id"] in by_id]
    while stack:
        i = stack.pop()
        if i in reached:
            continue
        reached.add(i)
        f = by_id.get(i)
        if not f:
            continue
        calls[i] = [list(x) for x in proj.calls_of(f)]
        for tgt, *_ in calls[i]:
            if not tgt.startswith("ext:") and tgt not in reached and tgt in by_id:
                stack.append(tgt)
    for i in reached:
        f = by_id.get(i)
        if f:
            k = "fixture" if f.fixture else ("method" if f.cls else "func")
            syms[i] = {"f": f.path, "q": f.qual, "l": f.line, "k": k, "y": layer(f.path)}
        elif i in classes:
            c = classes[i]
            syms[i] = {"f": c.path, "q": c.name, "l": c.line, "k": "class", "y": layer(c.path)}
    for t in tests:
        if t["id"] in syms:
            syms[t["id"]]["k"] = "test"
    for lst in calls.values():
        for tgt, *_ in lst:
            if tgt.startswith("ext:") and tgt not in syms:
                syms[tgt] = {"f": "", "q": tgt[4:], "l": 0, "k": "ext", "y": ""}

    # --- javascript / typescript tests ---
    jt: list[dict] = []
    scan_js(Path(root), files, jt, syms, calls)
    tests += jt
    for lst in [calls[t["id"]] for t in jt if t["id"] in calls]:
        for tgt, *_ in lst:
            if tgt.startswith("ext:") and tgt not in syms:
                syms[tgt] = {"f": "", "q": tgt[4:], "l": 0, "k": "ext", "y": ""}

    # --- product test cases or tests of the test program itself ---
    def reach(tid: str, direct: set | None = None, handed: set | None = None) -> set[str]:
        seen, st = set(), [tid]
        while st:
            i = st.pop()
            if i in seen:
                continue
            seen.add(i)
            for c in calls.get(i, []):
                if c[0].startswith("ext:"):
                    if len(c) < 4 and direct is not None:
                        direct.add(c[0][4:])
                    elif len(c) >= 4 and handed is not None:
                        handed.add(c[0][4:])
                if c[0] not in seen:
                    st.append(c[0])
        return seen

    for it in pre_items:
        d: set[str] = set()
        reach(it["id"], d)
        it["drivers"] = sorted(d & DRIVERS)
        it["parts"] = len(reach(it["id"])) - 1
    for t in tests:
        direct: set[str] = set()
        handed: set[str] = set()
        reach(t["id"], direct, handed)
        for it in pre_items:  # a browser launched by an autouse fixture is reached by every test below it, even if the test never asks for it
            if applies(it, t["f"]) and not _self_dir(t):
                direct |= set(it["drivers"])
        hit = sorted(direct & DRIVERS)
        via = sorted(handed & DRIVERS)
        parts = set(t["f"].lower().split("/")[:-1])
        if parts & SELF_DIRS or any(SELF_DIR.match(x) for x in parts):
            t["role"], t["why"] = "self", "in a folder of tests of the test program itself"
        elif hit:
            t["role"], t["why"] = "case", "reaches " + ", ".join(hit[:4])
        elif via and not t.get("mock"):
            t["role"], t["why"] = "case", "drives " + ", ".join(via[:3]) + " through its steps and pages"
        elif parts & CASE_DIRS:
            t["role"], t["why"] = "case", "in an end-to-end folder"
        else:
            t["role"], t["why"] = "self", "no browser, service or database is reached: it checks the program's own code"
    case_reached: set[str] = set()
    for t in tests:
        if t["role"] == "case":
            case_reached |= reach(t["id"])
    for it in pre_items:
        case_reached |= reach(it["id"])
    reached = case_reached  # coverage means: reached by a test case of the product

    # --- what no test reaches (helpers only: not the tests, not conftest) ---
    miss: dict[str, list[str]] = {}
    total = covered = 0
    by_dir: dict[str, list[int]] = {}
    for path, m in proj.mods.items():
        if proj.is_test(path) or path.rsplit("/", 1)[-1] in ("conftest.py", "setup.py"):
            continue
        items = [*m.funcs.values(), *[f for c in m.classes.values() for f in c.methods.values()]]
        for f in items:
            if f.name.startswith("_") or f.fixture:
                continue
            total += 1
            d = by_dir.setdefault(layer(path) or "(root)", [0, 0])
            d[0] += 1
            if f.id in reached or (f.cls and f.cls.id in reached):
                covered += 1
                d[1] += 1
            else:
                miss.setdefault(path, []).append(f.qual)
    miss_list = sorted(([p, q[:30]] for p, q in miss.items()), key=lambda x: -len(x[1]))[:MAX_MISS]
    return {"tests": tests[:MAX_TESTS], "cases": sum(1 for t in tests if t["role"] == "case"), "prestart": {"items": pre_items, "drivers": sorted({d for i in pre_items for d in i["drivers"]})}, "syms": syms, "calls": calls, "files": len(files), "pyFiles": len(proj.mods),
            "cov": {"total": total, "covered": covered, "dirs": sorted(([k, v[0], v[1]] for k, v in by_dir.items()), key=lambda x: -x[1]), "miss": miss_list},
            "truncated": len(tests) >= MAX_TESTS, "ms": int((time.time() - t0) * 1000)}


def _stamp(root: str) -> str:
    """A cheap fingerprint of the files the analysis reads: when it changes, the map is read again."""
    n = size = last = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        for fn in fns:
            if not fn.endswith((".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".ini", ".cfg", ".toml")):
                continue
            try:
                st = os.stat(os.path.join(dp, fn))
            except OSError:
                continue
            n += 1; size += st.st_size; last = max(last, st.st_mtime_ns)
    return f"{n}:{size}:{last}"


def get_map(root: str, force: bool = False) -> dict:
    stamp = _stamp(root)
    hit = _cache.get(root)
    if hit and not force and hit[0] == stamp:
        return hit[1]
    d = analyze(root)
    d["stamp"] = stamp
    d["at"] = int(time.time())
    _cache[root] = (stamp, d)
    return d
