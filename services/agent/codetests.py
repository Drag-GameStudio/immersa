"""Tests of ANY kind of project: a bot, a script, a command-line tool, a library, a worker, an ML project, a desktop app, a game...

HTTP scenarios (devtool.py) need a running site. Everything else is tested where it lives: by tests in the project's own language, run on this PC. This module
  - finds which test tool fits the code (plans): pytest/unittest, node:test/jest/vitest/mocha/playwright, go, cargo, maven, gradle, dotnet, phpunit, rspec, dart/flutter;
    any other language or engine: a small file .immersa_cache/codetests.json says which command runs the tests and where the report is;
  - runs them without Claude and without tokens, reads the reports (JUnit, TRX, coverage in the common formats) and measures how much of the CODE the tests execute;
  - treats a skipped test as a failed one (a skipped test checks nothing) and asks for at least 80% coverage;
  - finds tests that only look like tests: switched off, without a check, with the project's own code replaced by a mock (static reading, audit()).
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from shared.winpath import which
from shared.config import IS_WIN
from shared.kinds import SKIP as _SKIP

from .quality import MIN_COVERAGE

CUSTOM = "codetests.json"          # in .immersa_cache: the test command of a language Immersa does not know
RUN_DIR = "testrun"                # in .immersa_cache: reports and the private Python environment, never committed
TIMEOUT = 1200
SKIP_DIRS = _SKIP | {".immersa", ".pytest_cache", "htmlcov", ".dart_tool", "Pods", "testrun"}
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test|[^/]*_spec|[^/]*\.(test|spec)|[^/]*(Test|Tests|Spec|IT)|conftest)\.[A-Za-z]+$")
TEST_DIR = re.compile(r"(^|/)(tests?|specs?|__tests__|e2e|testdata|fixtures|cypress)/", re.I)
LANGS = {"python": (".py",), "node": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"), "go": (".go",), "rust": (".rs",), "java": (".java", ".kt", ".scala", ".groovy"), "dotnet": (".cs", ".fs", ".vb"),
         "php": (".php",), "ruby": (".rb",), "dart": (".dart",)}


class TestError(Exception):
    """Something the user must know: the tests could not even start."""


@dataclass
class Plan:
    lang: str
    tool: str
    cmd: list[str]
    cwd: Path
    report: str = ""                     # how the results are read: junit | jest | gojson | cargo | trx | dartjson | rspec | exit
    files: list[Path] = field(default_factory=list)      # report files or folders
    coverage: list[tuple[str, Path]] = field(default_factory=list)  # (format, file or folder)
    env: dict = field(default_factory=dict)
    prepare: list[list[str]] = field(default_factory=list)          # commands to run first (install the dependencies once)
    after: list[list[str]] = field(default_factory=list)            # commands after the tests (build the coverage report)


# ---------------- the project ----------------
def is_test(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    return bool(TEST_FILE.search(rel) or TEST_DIR.search(rel))


def walk(root: Path, limit: int = 20000) -> list[str]:
    out: list[str] = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(fns):
            out.append((Path(dp) / f).relative_to(root).as_posix())
            if len(out) >= limit:
                return out
    return out


def sources(files: list[str]) -> dict[str, list[str]]:
    """Source files (not tests, not configs) by language."""
    out: dict[str, list[str]] = {}
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        for lang, exts in LANGS.items():
            if ext in exts and not is_test(f) and not re.search(r"(^|/)(setup|noxfile|conftest)\.py$|\.config\.[cm]?[jt]s$|\.d\.ts$|(^|/)migrations?/|\.min\.js$", f):
                out.setdefault(lang, []).append(f)
    return out


def _json(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def run_dir(root: Path) -> Path:
    d = root / ".immersa_cache" / RUN_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / ".gitignore").write_text("*\n", encoding="utf-8")  # reports and the test environment never reach the project's history
    return d


def _exe(name: str) -> str:
    return which(name) or ""


def _quiet(cmd: list[str], cwd: Path, timeout: int = 40) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout, creationflags=NOWIN)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def _venv_python(d: Path) -> Path | None:
    """The Python of an environment, when it really starts: an environment copied from another PC still has the file, but it points to a Python that is not there."""
    for rel in ("Scripts/python.exe", "bin/python"):
        if (d / rel).is_file() and _quiet([str(d / rel), "-c", "import sys"], d)[0] == 0:
            return d / rel
    return None


def system_python() -> str:
    """A normal Python: inside Immersa.exe sys.executable is Immersa itself and must never be started as Python."""
    if not getattr(sys, "frozen", False):
        return sys.executable
    for n in ("python3", "python", "py"):
        p = _exe(n)
        if p and "WindowsApps" not in p:
            return p
    return ""


def _python_plan(root: Path, out: Path, prepare: bool) -> Plan:
    py = next((p for p in (_venv_python(root / v) for v in (".venv", "venv", "env")) if p), None)
    prep: list[list[str]] = []
    if not py:  # the project has no environment of its own: a private one, so nothing is installed into the user's Python
        env = out / "env"
        py = _venv_python(env)
        if not py:
            base = system_python()
            if not base:
                raise TestError("Python is not installed on this PC, so the Python tests cannot run. Install it from python.org and try again.")
            prep.append([base, "-m", "venv", "--clear", str(env)])
            py = env / ("Scripts/python.exe" if IS_WIN else "bin/python")
        marks = [f for f in ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "dev-requirements.txt", "pyproject.toml", "setup.py", "setup.cfg") if (root / f).is_file()]
        stamp = "|".join(f"{f}:{(root / f).stat().st_mtime_ns}" for f in marks)
        if prep or _text(out / "env.stamp") != stamp or not (out / "env.stamp").is_file():
            pip = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "pytest", "coverage>=7.10"]
            for f in marks:
                if f.endswith(".txt"):
                    pip += ["-r", str(root / f)]
            prep.append(pip)
            if any(f in ("pyproject.toml", "setup.py") for f in marks) and re.search(r"\[build-system\]|\[project\]|setup\(", _text(root / "pyproject.toml") + _text(root / "setup.py")):
                prep.append([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-e", str(root)])
            prep.append(["@stamp", str(out / "env.stamp"), stamp])
    elif prepare and _quiet([str(py), "-c", "import pytest, coverage; assert tuple(map(int, coverage.__version__.split('.')[:2])) >= (7, 10)"], root)[0] != 0:
        prep.append([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "pytest", "coverage>=7.10"])
    rc = out / "coverage.rc"
    # patch = subprocess: a script or a bot is tested by starting it like a user does; the code that runs in that second process counts too
    rc.write_text("[run]\nparallel = True\ndata_file = " + str(out / "cov") + "\nsource = " + str(root) + "\npatch = subprocess\n" + ("" if IS_WIN else "sigterm = True\n") +
                  "omit =\n" + "".join(f"    {root / x}\n" for x in ("tests/*", "test/*", "*/tests/*", "*/test/*", "test_*.py", "*/test_*.py", "*_test.py", "conftest.py", "*/conftest.py", "setup.py", ".immersa_cache/*",
                                                                   ".venv/*", "venv/*", "env/*", "*/migrations/*", "*/node_modules/*", "node_modules/*", "build/*", "dist/*")) +
                  "[report]\nignore_errors = True\nskip_empty = True\n", encoding="utf-8")
    cov = [str(py), "-m", "coverage"]
    return Plan("python", "pytest", [*cov, "run", f"--rcfile={rc}", "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", f"--junitxml={out / 'python.xml'}"], root, "junit", [out / "python.xml"],
                [("coverage.py", out / "python-cov.json")], {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}, prep,
                [[*cov, "combine", f"--rcfile={rc}", "-q"], [*cov, "json", f"--rcfile={rc}", "-q", "-o", str(out / "python-cov.json")]])


def _text(f: Path) -> str:
    try:
        return f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _node_plan(root: Path, d: Path, files: list[str], out: Path) -> Plan:
    node = _exe("node")
    if not node:
        raise TestError("Node.js is not installed on this PC, so the JavaScript tests cannot run. Install it from nodejs.org and try again.")
    pkg = _json(d / "package.json")
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    tag = re.sub(r"[^A-Za-z0-9]+", "-", d.relative_to(root).as_posix()).strip("-") or "root"
    rep, cov = out / f"node-{tag}.xml", out / f"node-cov-{tag}"
    prep = []
    if deps and not (d / "node_modules").is_dir():
        tool = "pnpm" if (d / "pnpm-lock.yaml").is_file() and _exe("pnpm") else "yarn" if (d / "yarn.lock").is_file() and _exe("yarn") else "npm"
        prep.append([_exe(tool) or tool, *(["ci"] if tool == "npm" and (d / "package-lock.json").is_file() else ["install"])])

    def bin_(name: str, js: str) -> list[str]:  # run the tool's own .js with node: no .cmd wrapper, no shell, works the same everywhere
        return [node, str(d / "node_modules" / js)]
    has = lambda n: n in deps or (d / "node_modules" / n).is_dir()  # noqa: E731
    v8 = {"NODE_V8_COVERAGE": str(cov)}
    if has("vitest"):
        c = ["--coverage.enabled", "--coverage.all", "--coverage.reporter=json-summary", f"--coverage.reportsDirectory={cov}"] if has("@vitest/coverage-v8") or has("@vitest/coverage-istanbul") else []
        return Plan("node", "vitest", [*bin_("vitest", "vitest/vitest.mjs"), "run", "--reporter=junit", f"--outputFile={rep}", *c], d, "junit", [rep], [("istanbul", cov / "coverage-summary.json")] if c else [], {}, prep)
    if has("jest") or has("react-scripts"):
        j = out / f"jest-{tag}.json"
        return Plan("node", "jest", [*bin_("jest", "jest/bin/jest.js"), "--json", f"--outputFile={j}", "--coverage", "--coverageReporters=json-summary", f"--coverageDirectory={cov}"], d, "jest", [j],
                    [("istanbul", cov / "coverage-summary.json")], {"CI": "true"}, prep)
    if has("@playwright/test"):
        return Plan("node", "playwright", [*bin_("playwright", "@playwright/test/cli.js"), "test", "--reporter=junit"], d, "junit", [rep], [], {"PLAYWRIGHT_JUNIT_OUTPUT_NAME": str(rep), "PLAYWRIGHT_JUNIT_OUTPUT_FILE": str(rep), "CI": "true"}, prep)
    if has("cypress"):
        return Plan("node", "cypress", [*bin_("cypress", "cypress/bin/cypress"), "run", "--reporter", "junit", "--reporter-options", f"mochaFile={cov / 'cy-[hash].xml'}"], d, "junit", [cov], [], {}, prep)
    if has("mocha"):
        return Plan("node", "mocha", [*bin_("mocha", "mocha/bin/mocha.js"), "--recursive", "--reporter", "xunit", "--reporter-option", f"output={rep}", *_mocha_files(d)], d, "junit", [rep], [("v8", cov)], v8, prep)
    pre = d.relative_to(root).as_posix()
    mine = [f if pre == "." else f[len(pre) + 1:] for f in files if (pre == "." or f.startswith(pre + "/")) and is_test(f) and re.search(r"\.(test|spec)\.[cm]?[jt]s$|_test\.[cm]?[jt]s$|(^|/)(tests?|__tests__)/.*\.[cm]?[jt]s$", f)]
    mine = [f for f in mine if re.search(r"node:test|['\"]assert|\btest\s*\(|\bit\s*\(", _text(d / f))]
    ts = any(f.endswith("ts") for f in mine)
    return Plan("node", "node --test", [node, *(["--import", "tsx"] if ts and has("tsx") else []), "--test", "--test-reporter=junit", f"--test-reporter-destination={rep}", *mine], d, "junit", [rep], [("v8", cov)], v8, prep)


def _mocha_files(d: Path) -> list[str]:
    return [] if (d / "test").is_dir() or any((d / n).is_file() for n in (".mocharc.json", ".mocharc.js", ".mocharc.cjs", ".mocharc.yml", ".mocharc.yaml")) else [x for x in ("tests",) if (d / x).is_dir()]


def custom_cfg(root: Path) -> dict:
    return _json(root / ".immersa_cache" / CUSTOM)


def _inside(root: Path, rel: str) -> Path:
    p = (root / str(rel)).resolve()
    if p != root.resolve() and root.resolve() not in p.parents:
        raise TestError(f"{CUSTOM}: “{rel}” is outside the project folder")
    return p


def _custom_plans(root: Path, out: Path) -> list[Plan]:
    plans = []
    for i, c in enumerate(custom_cfg(root).get("commands") or []):
        if not isinstance(c, dict) or not isinstance(c.get("cmd"), list) or not c["cmd"] or not all(isinstance(x, str) for x in c["cmd"]):
            raise TestError(f"{CUSTOM}: every command needs \"cmd\": [\"program\", \"argument\", ...]")
        cv = c.get("coverage") if isinstance(c.get("coverage"), dict) else {}
        plans.append(Plan(str(c.get("lang") or "custom"), str(c.get("name") or Path(c["cmd"][0]).name), [_exe(c["cmd"][0]) or c["cmd"][0], *c["cmd"][1:]], _inside(root, c.get("cwd") or "."),
                          "junit" if c.get("junit") else "exit", [_inside(root, c["junit"])] if c.get("junit") else [], [(str(cv.get("format") or ""), _inside(root, cv["file"]))] if cv.get("file") else [],
                          {}, []))
    return plans


def plans(root: Path | str, prepare: bool = True) -> list[Plan]:
    """The commands that test this project, one per language / package that has code. Raises TestError when a tool that is needed is not installed."""
    root = Path(root)
    out = run_dir(root)
    custom = _custom_plans(root, out)
    if custom:
        return custom
    files = walk(root)
    names = set(files)
    src = sources(files)
    tests = {lang: [f for f in files if is_test(f) and f.lower().endswith(exts)] for lang, exts in LANGS.items()}
    have = lambda n: n in names  # noqa: E731
    res: list[Plan] = []
    if tests["python"]:
        res.append(_python_plan(root, out, prepare))
    if tests["node"]:
        dirs = []  # the packages (folders with a package.json) the test files belong to
        pk = sorted((os.path.dirname(f) for f in files if os.path.basename(f) == "package.json"), key=len, reverse=True)
        for t in tests["node"]:
            d = next((x for x in pk if not x or t.startswith(x + "/")), "")
            if d not in dirs:
                dirs.append(d)
        res += [_node_plan(root, root / d, files, out) for d in dirs]
    if tests["go"]:
        for f in [x for x in files if os.path.basename(x) == "go.mod"]:
            d = os.path.dirname(f)
            if any(t.startswith(d + "/") if d else True for t in tests["go"]):
                prof = out / f"go-{re.sub(r'[^a-z0-9]+', '-', d.lower()) or 'root'}.out"
                res.append(Plan("go", "go test", [_need("go", "Go"), "test", "-json", "-count=1", "-coverpkg=./...", f"-coverprofile={prof}", "./..."], root / d, "gojson", [], [("go", prof)]))
    if have("Cargo.toml") and (tests["rust"] or any("#[test]" in _text(root / f) or "#[cfg(test)]" in _text(root / f) for f in src.get("rust", [])[:300])):
        cargo = _need("cargo", "Rust")
        lcov = out / "rust.lcov"
        if _exe("cargo-llvm-cov"):
            res.append(Plan("rust", "cargo llvm-cov", [cargo, "llvm-cov", "--workspace", "--no-fail-fast", "--lcov", "--output-path", str(lcov)], root, "cargo", [], [("lcov", lcov)]))
        else:
            res.append(Plan("rust", "cargo test", [cargo, "test", "--workspace", "--no-fail-fast"], root, "cargo"))
    if tests["java"] or any("src/test/" in f for f in files):
        if have("pom.xml"):
            mvn = str(root / ("mvnw.cmd" if IS_WIN else "mvnw")) if have("mvnw.cmd" if IS_WIN else "mvnw") else _need("mvn", "Maven")
            res.append(Plan("java", "maven", [mvn, "-B", "-Dmaven.test.failure.ignore=true", "verify"], root, "junit", [root / "**/target/surefire-reports", root / "**/target/failsafe-reports"], [("jacoco", root / "**/target/site/jacoco*/jacoco.xml")]))
        elif have("build.gradle") or have("build.gradle.kts"):
            gw = str(root / ("gradlew.bat" if IS_WIN else "gradlew")) if have("gradlew.bat" if IS_WIN else "gradlew") else _need("gradle", "Gradle")
            jac = "jacoco" in _text(root / "build.gradle") + _text(root / "build.gradle.kts") + _text(root / "app/build.gradle") + _text(root / "app/build.gradle.kts")
            res.append(Plan("java", "gradle", [gw, "test", *(["jacocoTestReport"] if jac else []), "--continue", "--rerun-tasks"], root, "junit", [root / "**/build/test-results"], [("jacoco", root / "**/build/reports/jacoco/**/*.xml")] if jac else []))
    projs = [f for f in files if f.endswith((".csproj", ".fsproj", ".vbproj"))]
    if any(re.search(r"Microsoft\.NET\.Test\.Sdk|xunit|nunit|MSTest", _text(root / f), re.I) for f in projs):
        res.append(Plan("dotnet", "dotnet test", [_need("dotnet", ".NET SDK"), "test", "--logger", "trx", "--results-directory", str(out / "dotnet"), "--collect", "XPlat Code Coverage"], root, "trx", [out / "dotnet"], [("cobertura", out / "dotnet")]))
    if have("composer.json") and tests["php"]:
        php = _need("php", "PHP")
        res.append(Plan("php", "phpunit", [php, str(root / "vendor/bin/phpunit"), "--log-junit", str(out / "php.xml"), "--coverage-clover", str(out / "php-clover.xml")], root, "junit", [out / "php.xml"], [("clover", out / "php-clover.xml")],
                        {"XDEBUG_MODE": "coverage"}, [] if (root / "vendor/bin/phpunit").exists() else [[_need("composer", "Composer"), "install", "--no-interaction"]]))
    if tests["ruby"]:
        ruby = _need("ruby", "Ruby")
        b = ["-S", "bundle", "exec"] if have("Gemfile") else ["-S"]
        if any(f.endswith("_spec.rb") for f in files):
            res.append(Plan("ruby", "rspec", [ruby, *b, "rspec", "--format", "json", "--out", str(out / "rspec.json")], root, "rspec", [out / "rspec.json"], [("simplecov", root / "coverage/.last_run.json")]))
        else:
            res.append(Plan("ruby", "minitest", [ruby, *b, "rake", "test"], root, "exit", [], [("simplecov", root / "coverage/.last_run.json")]))
    if have("pubspec.yaml") and tests["dart"]:
        fl = "flutter:" in _text(root / "pubspec.yaml")
        res.append(Plan("dart", "flutter test" if fl else "dart test", [_need("flutter", "Flutter"), "test", "--machine", "--coverage", f"--coverage-path={out / 'dart.lcov'}"] if fl else [_need("dart", "Dart"), "test", "-r", "json"],
                        root, "dartjson", [], [("lcov", out / "dart.lcov")] if fl else []))
    return res


def _need(exe: str, title: str) -> str:
    p = _exe(exe)
    if not p:
        raise TestError(f"{title} is not installed on this PC (the command “{exe}” was not found), so its tests cannot run. Install it and try again.")
    return p


# ---------------- reports ----------------
def row(name: str, ok: bool, detail: str = "", ms: float = 0, **kw) -> dict:
    return {"name": str(name)[:240], "ok": bool(ok), "detail": str(detail)[:1500], "ms": round(ms), **kw}


def skipped_row(name: str, why: str, lang: str) -> dict:
    return row(name, False, "switched off (skipped)" + (f": {why.strip()[:300]}" if why and why.strip() else "") + " — a skipped test checks nothing, so it counts as failed", lang=lang, skipped=True)


def _expand(paths: list[Path], suffix: str) -> list[Path]:
    """Files of a report path: a file, a folder (searched), or a pattern with *."""
    out: list[Path] = []
    for p in paths:
        s = str(p)
        if "*" in s:
            i = next(k for k, x in enumerate(p.parts) if "*" in x)
            base = Path(*p.parts[:i])
            hit = sorted(base.glob("/".join(p.parts[i:]))) if base.is_dir() else []
        else:
            hit = [p]
        for h in hit:
            out += sorted(h.rglob("*" + suffix)) if h.is_dir() else [h] if h.is_file() else []
    return list(dict.fromkeys(out))


def _xml(f: Path):
    try:
        t = f.read_text(encoding="utf-8", errors="replace")
        if "<!ENTITY" in t:  # a report never declares entities: refuse a file that could expand into gigabytes
            return None
        return ET.fromstring(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t))
    except (OSError, ET.ParseError):
        return None


def _tag(e) -> str:
    return e.tag.rsplit("}", 1)[-1]


def read_junit(files: list[Path], lang: str) -> list[dict]:
    out = []
    for f in files:
        x = _xml(f)
        if x is None:
            continue
        for c in x.iter():
            if _tag(c) != "testcase":
                continue
            cls = (c.get("classname") or "").strip()
            name = (cls + " › " if cls and cls != "test" else "") + (c.get("name") or "?")
            kids = {_tag(k): k for k in c}
            bad = kids.get("failure") if "failure" in kids else kids.get("error")
            sk = kids.get("skipped")
            try:
                ms = float(c.get("time") or 0) * 1000
            except ValueError:
                ms = 0
            if bad is not None:
                out.append(row(name, False, ((bad.get("message") or "") + "\n" + (bad.text or "")).strip(), ms, lang=lang))
            elif sk is not None:
                out.append(skipped_row(name, (sk.get("message") or "") or (sk.text or ""), lang))
            else:
                out.append(row(name, True, "", ms, lang=lang))
    return out


def read_jest(f: Path) -> list[dict]:
    out = []
    d = _json(f)
    for s in d.get("testResults") or []:
        for a in s.get("assertionResults") or []:
            name = a.get("fullName") or a.get("title") or "?"
            st = a.get("status")
            if st == "passed":
                out.append(row(name, True, "", a.get("duration") or 0, lang="node"))
            elif st == "failed":
                out.append(row(name, False, "\n".join(a.get("failureMessages") or []), a.get("duration") or 0, lang="node"))
            else:
                out.append(skipped_row(name, st or "", "node"))
        if s.get("status") == "failed" and not s.get("assertionResults"):
            out.append(row(os.path.basename(s.get("name") or "test file"), False, s.get("message") or "the file could not be loaded", lang="node"))
    return out


def read_gojson(text: str) -> list[dict]:
    log: dict[tuple, list[str]] = {}
    out, seen, parents = [], set(), set()
    events = []
    for ln in text.splitlines():
        if ln.startswith("{"):
            try:
                events.append(json.loads(ln))
            except ValueError:
                continue
    for e in events:
        if "/" in (e.get("Test") or ""):
            parents.add((e.get("Package"), e["Test"].rsplit("/", 1)[0]))
    for e in events:
        k = (e.get("Package") or e.get("ImportPath") or "", e.get("Test") or "")
        if e.get("Action") in ("output", "build-output"):
            log.setdefault(k, []).append(e.get("Output") or "")
        elif e.get("Action") in ("pass", "fail", "skip") and k[1] and k not in seen:
            seen.add(k)
            txt = "".join(log.get(k, []))
            name = f"{k[0].rsplit('/', 1)[-1]} › {k[1]}"
            if e["Action"] == "skip":
                out.append(skipped_row(name, re.sub(r"(?m)^\s*(=== RUN|--- SKIP).*$", "", txt), "go"))
            elif k not in parents or e["Action"] == "fail":  # a test with subtests is counted through them
                out.append(row(name, e["Action"] == "pass", "" if e["Action"] == "pass" else txt[-1500:], float(e.get("Elapsed") or 0) * 1000, lang="go"))
        elif e.get("Action") == "fail" and not k[1] and not any(p == k[0] for p, _ in seen):
            out.append(row(f"{k[0].rsplit('/', 1)[-1]} › does not compile or start", False, ("".join(log.get(k, [])) + "".join(x for (p, t), v in log.items() if not t and str(p).startswith(k[0]) and p != k[0] for x in v))[-1500:], lang="go"))
    return out


def read_cargo(text: str) -> list[dict]:
    out = []
    det = {m.group(1): m.group(2).strip() for m in re.finditer(r"^---- (\S+) stdout ----\n(.*?)(?=^---- |^failures:|\Z)", text, re.M | re.S)}
    for m in re.finditer(r"^test (.+?)(?: - should panic)? \.\.\. (ok|FAILED|ignored)(?:, (.*))?", text, re.M):
        if m.group(2) == "ignored":
            out.append(skipped_row(m.group(1), m.group(3) or "", "rust"))
        else:
            out.append(row(m.group(1), m.group(2) == "ok", det.get(m.group(1), "") if m.group(2) != "ok" else "", lang="rust"))
    return out


def read_trx(files: list[Path]) -> list[dict]:
    out = []
    for f in files:
        x = _xml(f)
        for r in (x.iter() if x is not None else ()):
            if _tag(r) != "UnitTestResult":
                continue
            msg = "\n".join((e.text or "") for e in r.iter() if _tag(e) in ("Message", "StackTrace"))
            if r.get("outcome") == "Passed":
                out.append(row(r.get("testName") or "?", True, lang="dotnet"))
            elif r.get("outcome") in ("NotExecuted", "Inconclusive", "Pending"):
                out.append(skipped_row(r.get("testName") or "?", msg, "dotnet"))
            else:
                out.append(row(r.get("testName") or "?", False, msg or str(r.get("outcome")), lang="dotnet"))
    return out


def read_dartjson(text: str) -> list[dict]:
    names, err, out = {}, {}, []
    for ln in text.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("type") == "testStart":
            t = e.get("test") or {}
            names[t.get("id")] = (t.get("name"), (t.get("metadata") or {}).get("skipReason") or "")
        elif e.get("type") == "error":
            err.setdefault(e.get("testID"), []).append(str(e.get("error")))
        elif e.get("type") == "testDone" and not e.get("hidden"):
            n, why = names.get(e.get("testID")) or ("?", "")
            out.append(skipped_row(n, why, "dart") if e.get("skipped") else row(n, e.get("result") == "success", "\n".join(err.get(e.get("testID"), [])), lang="dart"))
    return out


def read_rspec(f: Path) -> list[dict]:
    out = []
    for e in _json(f).get("examples") or []:
        n = e.get("full_description") or "?"
        out.append(skipped_row(n, e.get("pending_message") or "", "ruby") if e.get("status") == "pending" else
                   row(n, e.get("status") == "passed", (e.get("exception") or {}).get("message") or "", float(e.get("run_time") or 0) * 1000, lang="ruby"))
    return out


# ---------------- coverage: {"file": (covered lines, all lines)} ----------------
def _v8(folder: Path, root: Path, all_files: list[str]) -> dict[str, tuple[int, int]]:
    """Coverage of plain JavaScript from what Node itself writes (NODE_V8_COVERAGE, child processes too): no extra package is needed."""
    used: dict[str, list[bool]] = {}
    texts: dict[str, str] = {}
    base = root.resolve()
    ok = {f for f in all_files if f.endswith((".js", ".mjs", ".cjs"))}
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        for r in _json(f).get("result") or []:
            u = str(r.get("url") or "")
            if not u.startswith("file:"):
                continue
            pth = unquote(urlparse(u).path)
            p = Path(pth[1:] if re.match(r"^/[A-Za-z]:", pth) else pth)
            try:
                rel = p.resolve().relative_to(base).as_posix()
            except (ValueError, OSError):
                continue
            if rel not in ok:
                continue
            txt = texts.setdefault(rel, _text(p))
            hit = [True] * len(txt)
            for fn in r.get("functions") or []:
                for rg in fn.get("ranges") or []:  # ranges are nested: a later (inner) one overrides the outer one
                    a, b = int(rg.get("startOffset") or 0), min(int(rg.get("endOffset") or 0), len(txt))
                    if b > a:
                        hit[a:b] = [bool(rg.get("count"))] * (b - a)
            cur = used.setdefault(rel, [False] * len(txt))
            used[rel] = [x or y for x, y in zip(cur, hit)]
    out = {}
    for rel in ok:
        txt = texts.get(rel) if rel in texts else _text(base / rel)
        pos = cov = tot = 0
        for ln in txt.splitlines(keepends=True):
            code = ln.strip()
            if code and not code.startswith(("//", "/*", "*")) and not re.fullmatch(r"[\])};,(]+", code):
                tot += 1
                s = pos + len(ln) - len(ln.lstrip())
                e = pos + len(ln.rstrip())
                cov += rel in used and all(used[rel][s:e])
            pos += len(ln)
        if tot:
            out[rel] = (cov, tot)
    return out


def read_coverage(fmt: str, path: Path, root: Path, all_files: list[str] | None = None) -> dict[str, tuple[int, int]] | None:
    """None = there is no (readable) report. An empty dict = a report without a single line of the project."""
    out: dict[str, tuple[int, int]] = {}

    def add(name, c, t):
        n = str(name).replace("\\", "/")
        r = root.resolve().as_posix().rstrip("/") + "/"
        n = n[len(r):] if n.lower().startswith(r.lower()) else n
        if t and not is_test(n):
            a, b = out.get(n, (0, 0))
            out[n] = (a + int(c), b + int(t))
    if fmt == "v8":
        return _v8(path, root, all_files or []) if path.is_dir() else None
    found = _expand([path], {"cobertura": ".xml", "jacoco": ".xml", "clover": ".xml"}.get(fmt, ""))
    if not found:
        return None
    for f in found:
        if fmt == "coverage.py":
            for n, d in (_json(f).get("files") or {}).items():
                s = d.get("summary") or {}
                add(n, s.get("covered_lines") or 0, s.get("num_statements") or 0)
        elif fmt == "istanbul":
            for n, d in _json(f).items():
                if n != "total" and isinstance(d, dict):
                    add(n, (d.get("lines") or {}).get("covered") or 0, (d.get("lines") or {}).get("total") or 0)
        elif fmt == "simplecov":
            r = _json(f).get("result") or {}
            v = r.get("line", r.get("covered_percent"))
            if v is None:
                return None
            add("(ruby)", round(float(v) * 100), 10000)
        elif fmt == "go":
            blocks: dict[str, tuple[int, bool]] = {}
            for m in re.finditer(r"^(\S+:\d+\.\d+,\d+\.\d+) (\d+) (\d+)$", _text(f), re.M):
                blocks[m.group(1)] = (int(m.group(2)), blocks.get(m.group(1), (0, False))[1] or int(m.group(3)) > 0)
            for k, (n, hit) in blocks.items():
                add(k.rsplit(":", 1)[0], n if hit else 0, n)
        elif fmt == "lcov":
            cur, c, t = "", 0, 0
            for ln in _text(f).splitlines():
                if ln.startswith("SF:"):
                    cur, c, t = ln[3:], 0, 0
                elif ln.startswith("DA:"):
                    t += 1
                    c += not re.match(r"^DA:\d+,0(,|$)", ln)
                elif ln == "end_of_record":
                    add(cur, c, t)
        elif fmt in ("cobertura", "clover", "jacoco"):
            x = _xml(f)
            if x is None:
                continue
            lines: dict[str, dict[str, bool]] = {}
            for e in x.iter():
                tg = _tag(e)
                if fmt == "cobertura" and tg == "class" or fmt == "clover" and tg == "file":
                    name = e.get("filename") or e.get("path") or e.get("name") or "?"
                    for ln in e.iter():
                        if _tag(ln) == "line" and (fmt == "cobertura" or ln.get("type") in ("stmt", None, "method", "cond")):
                            d = lines.setdefault(name, {})
                            k = ln.get("number") or ln.get("num") or "?"
                            d[k] = d.get(k, False) or int(float(ln.get("hits") or ln.get("count") or 0)) > 0
                elif fmt == "jacoco" and tg == "sourcefile":
                    for ct in e:
                        if _tag(ct) == "counter" and ct.get("type") == "LINE":
                            m_, c_ = int(ct.get("missed") or 0), int(ct.get("covered") or 0)
                            add(e.get("name"), c_, m_ + c_)
            for n, d in lines.items():
                add(n, sum(d.values()), len(d))
        else:
            return None
    return out


# ---------------- run ----------------
class Holder:
    """The process that runs now, so that Stop can end it."""
    proc: subprocess.Popen | None = None


def _run(cmd: list[str], cwd: Path, env: dict, on_line, holder: Holder | None, timeout: int) -> tuple[int, str]:
    e = {**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0", "IMMERSA_TEST_TOKEN": secrets.token_urlsafe(24), **env}  # a new test key for every run
    for k in ("PYTHONPATH", "PYTHONHOME", "IMMERSA_INTERNAL_TOKEN", "IMMERSA_OVERLAY"):  # nothing of Immersa itself leaks into the project's tests
        e.pop(k, None)
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NOWIN)
    except OSError as x:
        return 127, f"could not start {Path(cmd[0]).name}: {x}"
    if holder:
        holder.proc = p
    late = []

    def kill():
        late.append(1)
        from .runner import kill_tree
        kill_tree(p)
    tm = threading.Timer(timeout, kill)
    tm.start()
    buf: list[str] = []
    try:
        for raw in iter(p.stdout.readline, b""):
            ln = raw.decode("utf-8", "replace").rstrip("\r\n")
            buf.append(ln)
            if len(buf) > 60000:
                del buf[:10000]
            if on_line:
                on_line(ln)
        code = p.wait()
    finally:
        tm.cancel()
    if late:
        return 124, "\n".join(buf[-60:]) + f"\nstopped: the tests did not finish in {timeout // 60} minutes"
    return code, "\n".join(buf)


def _collect(pl: Plan, text: str) -> list[dict]:
    if pl.report == "junit":
        return read_junit(_expand(pl.files, ".xml"), pl.lang)
    if pl.report == "jest":
        return read_jest(pl.files[0])
    if pl.report == "trx":
        return read_trx(_expand(pl.files, ".trx"))
    if pl.report == "rspec":
        return read_rspec(pl.files[0])
    return {"gojson": read_gojson, "cargo": read_cargo, "dartjson": read_dartjson}.get(pl.report, lambda t: [])(text)


def _clear(root: Path, pl: Plan) -> None:
    """Old reports must not be read as today's result (a crash before the report is written would look green)."""
    for f in [*(x for x in _expand(pl.files, ".trx" if pl.report == "trx" else ".xml")), *(x for _, c in pl.coverage for x in _expand([c], ""))]:
        try:
            f.unlink()
        except OSError:
            pass
    d = run_dir(root)
    for f in d.glob("cov.*"):
        f.unlink(missing_ok=True)


def run(root: Path | str, kind: str = "", on_line=None, on_row=None, holder: Holder | None = None, stopped=lambda: False, timeout: int = TIMEOUT) -> dict:
    """Runs every test of the project. -> the record shown in the Tests tab: rows, coverage per file, findings, ok. Blocking: call it in a thread."""
    root = Path(root).resolve()
    t0 = time.time()
    pls = plans(root)
    files = walk(root)
    src = sources(files)
    rows: list[dict] = []
    cov: dict[str, tuple[int, int]] = {}
    unknown: list[str] = []
    for pl in pls:
        _clear(root, pl)
        failed = ""
        for c in pl.prepare:
            if stopped():
                break
            if c[0] == "@stamp":
                Path(c[1]).write_text(c[2], encoding="utf-8")
                continue
            if on_line:
                on_line(f"preparing: {Path(c[0]).name} {' '.join(x for x in c[1:5] if not os.path.isabs(x))}…")
            code, txt = _run(c, pl.cwd, pl.env, on_line, holder, timeout)
            if code != 0:
                failed = txt
                break
        if stopped():
            break
        if failed:
            rows.append(row(f"{pl.tool} › prepare", False, "the dependencies could not be installed:\n" + failed[-1200:], lang=pl.lang))
            continue
        if on_line:
            on_line(f"running {pl.tool} ({pl.lang})…")
        code, txt = _run(pl.cmd, pl.cwd, pl.env, on_line, holder, timeout)
        if stopped():
            break
        got = _collect(pl, txt)
        if pl.report == "exit":
            got = [row(pl.tool, code == 0, "" if code == 0 else txt[-1500:], lang=pl.lang)]
        elif not got:
            got = [row(f"{pl.tool} › start", False, ("no test was found or the test program crashed" if code in (0, 5) else f"the test program stopped with code {code}") + ":\n" + txt[-1200:], lang=pl.lang)]
        elif code != 0 and all(r["ok"] for r in got):  # e.g. a crash after the last test, an error while collecting, a coverage limit of the project itself
            got.append(row(f"{pl.tool} › finish", False, f"every test passed but the test program ended with code {code}:\n" + txt[-1200:], lang=pl.lang))
        for r in got:
            rows.append(r)
            if on_row:
                on_row(r)
        for c in pl.after:
            _run(c, pl.cwd, pl.env, None, holder, 300)
        parts = [x for x in (read_coverage(f, p, root, src.get("node")) for f, p in pl.coverage) if x is not None]
        if parts:
            for part in parts:
                cov.update(part)
        elif kind != "tests":
            unknown.append(pl.lang)
    return record(root, kind, pls, rows, cov, unknown, src, files, time.time() - t0)


def record(root: Path, kind: str, pls: list[Plan], rows: list[dict], cov: dict, unknown: list[str], src: dict, files: list[str], secs: float) -> dict:
    tested = {p.lang for p in pls}
    missing = [] if kind == "tests" or "custom" in tested or custom_cfg(root).get("commands") else [lang for lang, fs in src.items() if lang not in tested and len(fs) >= (1 if not tested else 3)]
    c, t = sum(a for a, _ in cov.values()), sum(b for _, b in cov.values())
    pct = round(100 * c / t) if t else None
    findings = audit(root, files)
    bad = [x for x in findings if x["level"] == "bad"]
    need = kind != "tests"  # autotests check ANOTHER system: how much of their own code runs says nothing
    cov_ok = not need or (t > 0 and c * 100 >= MIN_COVERAGE * t and not unknown)
    low = sorted(((n, a, b) for n, (a, b) in cov.items() if a < b), key=lambda x: x[1] - x[2])
    return {"ok": bool(rows) and all(r["ok"] for r in rows) and cov_ok and not bad and not missing, "at": int(time.time() * 1000), "secs": round(secs, 1), "kind": kind,
            "tools": [f"{p.tool} ({p.lang})" for p in pls], "rows": sorted(rows, key=lambda r: r["ok"])[:1500], "total": len(rows), "passed": sum(r["ok"] for r in rows),
            "skipped": sum(bool(r.get("skipped")) for r in rows), "findings": sorted(findings, key=lambda x: x["level"] != "bad")[:60], "missing": missing,
            "coverage": {"needed": need, "pct": pct, "covered": c, "total": t, "target": MIN_COVERAGE, "ok": cov_ok, "unknown": sorted(set(unknown)),
                         "files": [{"file": n, "covered": a, "total": b} for n, a, b in low[:40]]},
            "cov": {n: [a, b] for n, (a, b) in sorted(cov.items(), key=lambda x: -x[1][1])[:500]}, "names": [r["name"] for r in rows][:3000], "testsHash": tests_hash(root, files)}  # for the coverage map (covmap.py)


def tests_hash(root: Path, files: list[str]) -> str:
    """Changes when a test file changes (also a helper or test data in the tests folder), not when the program changes."""
    h, n = hashlib.sha1(), 0
    for f in files:
        if is_test(f):
            try:
                if (root / f).stat().st_size < 2_000_000:
                    h.update(f.encode() + b"\0" + (root / f).read_bytes().replace(b"\r\n", b"\n") + b"\0")
                    n += 1
            except OSError:
                pass
    return h.hexdigest()[:12] if n else ""


# ---------------- tests that only look like tests ----------------
OFF = [(re.compile(p), lang) for p, lang in (
    (r"@(?:pytest\.mark|mark)\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail)\(|@(?:unittest\.)?(?:skip|skipIf|skipUnless|expectedFailure)\b|\bself\.skipTest\(|\bSkipTest\(", "python"),
    (r"\b(?:it|test|describe|context|suite)\.(?:skip|todo|fixme)\b|\bx(?:it|test|describe)\s*\(|\bthis\.skip\(\)|\{\s*skip\s*:\s*(?:true|['\"])", "node"),
    (r"\bt\.Skip(?:f|Now)?\(", "go"), (r"#\[ignore", "rust"), (r"@(?:Disabled|Ignore)\b", "java"), (r"\[(?:Ignore|Explicit)\b|\bSkip\s*=\s*\"", "dotnet"),
    (r"markTest(?:Skipped|Incomplete)\(", "php"), (r"\bskip\s*['\"(]|\bpending\b|\bx(?:it|describe)\b", "ruby"), (r"\bskip:\s*(?:true|['\"])", "dart"))]
ONLY = re.compile(r"\b(?:it|test|describe)\.only\s*\(|\bf(?:it|describe)\s*\(")
NEG = re.compile(r"raises|assertRaises|toThrow|rejects|throws|should_panic|is_err|returncode|exit_?code|invalid|wrong|empty|missing|unknown|error|fail|denied|refus|negative|bad_|malformed", re.I)


def _own_modules(files: list[str]) -> set[str]:
    out = set()
    for f in files:
        if f.endswith(".py") and not is_test(f):
            parts = re.sub(r"^(src|lib)/", "", f)[:-3].split("/")
            out.add(parts[0])
    return out


CHECK_CALL = re.compile(r"^(assert|expect|raises|fail|check|verify|should|ensure)", re.I)


def _py_audit(rel: str, text: str, own: set[str], add) -> None:
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        add(rel, e.lineno or 1, "broken", "bad", f"does not parse: {e.msg}")
        return
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test") and not any("fixture" in ast.dump(d) for d in fn.decorator_list):
            checks = any(isinstance(n, ast.Assert) or isinstance(n, ast.Call) and CHECK_CALL.match(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) for n in ast.walk(fn))
            true_only = [n for n in ast.walk(fn) if isinstance(n, ast.Assert) and isinstance(n.test, ast.Constant) and n.test.value]
            if not checks:
                add(rel, fn.lineno, "no-check", "bad", f"{fn.name} checks nothing (there is no assert)")
            elif true_only:
                add(rel, true_only[0].lineno, "always-true", "bad", f"{fn.name} asserts a constant, it can never fail")
        if isinstance(fn, ast.Call):
            nm = fn.func.attr if isinstance(fn.func, ast.Attribute) else getattr(fn.func, "id", "")
            tgt = fn.args[0].value if fn.args and isinstance(fn.args[0], ast.Constant) and isinstance(fn.args[0].value, str) else ""
            if nm in ("patch", "setattr") and "." in tgt and tgt.split(".")[0] in own:
                add(rel, fn.lineno, "own-mock", "bad", f"replaces the project's own code with a mock ({tgt}): the real code is not tested")


def audit(root: Path, files: list[str] | None = None) -> list[dict]:
    """[{"test": file:line, "rule", "level", "text"}] by reading the test files; nothing is run."""
    root = Path(root)
    files = files if files is not None else walk(root)
    own = _own_modules(files)
    out: list[dict] = []

    def add(rel, line, rule, level, text):
        out.append({"test": f"{rel}:{line}", "rule": rule, "level": level, "text": text})
    tests = [f for f in files if is_test(f) and not re.search(r"(^|/)(fixtures|testdata)/", f)]
    neg = n = 0
    for f in tests:
        lang = next((k for k, e in LANGS.items() if f.lower().endswith(e)), "")
        if not lang:
            continue
        text = _text(root / f)[:400_000]
        if not text.strip():
            continue
        n += 1
        neg += bool(NEG.search(text))
        comment = "#" if lang in ("python", "ruby") else "//"
        for i, ln in enumerate(text.splitlines(), 1):
            s = ln.strip()
            if s.startswith((comment, "*", "/*")):
                continue
            if any(lg == lang and rx.search(re.sub(r"(\"\"\"|''').*", "", ln)) for rx, lg in OFF):
                add(f, i, "disabled", "bad", "a test is switched off (skip): fix it or delete it")
            if lang == "node" and ONLY.search(ln):
                add(f, i, "only", "bad", "“.only” switches off every other test of the file")
            if lang == "node" and re.search(r"\b(?:jest|vi)\.(?:mock|doMock)\(\s*['\"]\.", ln):
                add(f, i, "own-mock", "bad", "replaces the project's own module with a mock: the real code is not tested")
        if lang == "python":
            _py_audit(f, text, own, add)
        elif lang == "node" and re.search(r"\b(?:test|it)\s*\(", text) and not re.search(r"\bexpect\s*\(|\bassert\b|\bt\.assert|\.should\b", text):
            add(f, 1, "no-check", "bad", "the tests of this file check nothing (no expect / assert)")
    if n and not neg:
        add("tests", 0, "no-negative", "weak", "there is no negative test: wrong input, missing files, errors")
    return out[:200]


# ---------------- for Claude ----------------
COV_HINT = {"rust": "install the coverage tool once: cargo install cargo-llvm-cov", "node": "add the coverage package of the test tool (for vitest: @vitest/coverage-v8)", "java": "add the JaCoCo plugin to the build",
            "dotnet": "add the package coverlet.collector to the test project", "php": "enable Xdebug or PCOV in PHP", "ruby": "add the simplecov gem", "dart": "coverage needs a Flutter project"}


HOW = {
    "bot": "Start the bot's REAL dispatcher / handlers and send it real updates (messages, commands, button presses, photos, edits), check what it answers and what it stores. The only thing that may be replaced is "
           "the platform's network API (Telegram, Discord...): use a small local HTTP server that speaks the same protocol and records the calls, never a patched handler. Cover: every command, the conversation states in "
           "order and out of order, two users at once, a repeated update, an unknown command, a too long text, a network error of the platform, a restart in the middle of a conversation.",
    "script": "Start the script exactly like the user or the scheduler does: a separate process with its real command line, in a temporary folder with real input files; check the exit code, the output, the files and what is in "
              "them. Cover: a normal run, a second run over the same data, no input, broken input, no rights / missing file, a wrong argument, an interrupted run that is started again.",
    "cli": "Run the real command in a separate process for EVERY subcommand and option: exit code, stdout, stderr, files. Cover: --help, wrong and missing arguments, a pipe on stdin, paths with spaces and non-Latin letters, "
           "an unknown command, conflicting options.",
    "lib": "Use only the PUBLIC API, imported the way a user of the package imports it (after a normal install), with real values. Cover every exported function and class, the examples of the README, border values, wrong types, "
           "the documented exceptions, use from several threads when the library allows it.",
    "worker": "Send real jobs through the real queue / folder / stream (a real broker in a container or the same embedded store as in production) to the real worker process and wait for the result. Cover: a normal job, a broken job, "
              "the same job twice (idempotence), an order of jobs, a retry after an error, a stop in the middle of a job, a full queue.",
    "ml": "Run the real pipeline end to end on a small REAL sample kept in the tests folder: load, prepare, train a few steps, save, load again, predict. Check shapes, ranges, that the loss goes down, that a saved model gives the same "
          "answers, a fixed seed gives a fixed result, metrics are above a sane minimum. Negative: empty data, missing columns, NaN, a wrong shape, a missing model file.",
    "app": "Test the real logic of the app without replacing it: state, saving and loading, rules, calculations; then start the real program (headless / offscreen when the toolkit can: QT_QPA_PLATFORM=offscreen, SDL_VIDEODRIVER=dummy, "
           "Xvfb, an emulator, the engine's own headless test mode), go through the main screens and check that it closes cleanly. Negative: a broken save file, wrong input, no network, a very small window.",
    "tests": "This project IS a set of automated tests for another system. Do not write tests of the tests: repair the listed problems (switched-off tests, tests without a check) and add missing scenarios for the system under test.",
    "web": "Start the real server process on a free port with the production settings and talk to it over HTTP like a browser does; use the real database engine (in a container or the embedded one), check the answers and the stored data.",
    "other": "Start the real program the way its user does and check what comes out: exit code, output, files, state.",
}
RULES = """RULES (Immersa checks them by code after you)
  1. LIKE IN PRODUCTION: the tests run the real code with real data, real files, real processes. Never mock, patch or stub the project's own code. Only a third-party network service may be replaced, and only at the network
     border (a local server that speaks its protocol). Real configuration, no debug switches, no "if testing" branches in the program.
  2. AT LEAST 80% of the lines of the program must be executed by the tests (aim for 90%). Every function a user can reach gets a test. Never add a file to an ignore list or a "no cover" comment to raise the number.
  3. NOTHING IS SKIPPED: no skip, skipif, xfail, todo, ignore, .only. A test that cannot run on this PC counts as failed. No test without a check, no check that is always true.
  4. NEGATIVE TESTS for every feature: wrong, empty, huge and malformed input, missing files and rights, errors of the outside world, repeated and out-of-order actions.
  5. Independent and repeatable: temporary folders, free ports, no order between tests, no sleep longer than needed (wait for a condition), everything a test starts is stopped again, no traces outside the temporary folder.
  6. A failing test must mean a real defect. If the program is wrong, FIX THE PROGRAM (small, in its own style) and keep the test; never weaken a test to make it pass.
  7. Use the test tool the project already has; otherwise the standard one of the language (pytest; node:test, jest or vitest; go test; cargo test; JUnit; xUnit; PHPUnit; RSpec; dart test). Tests live in the project's tests folder and
     are normal project files. Add what they need to the project's own development dependencies.
  8. A RATE LIMITER of the program (HTTP throttling, brute-force protection) must know the test key: a request whose header X-Immersa-Test equals the non-empty environment variable IMMERSA_TEST_TOKEN skips the limiter, and
     only the limiter (constant-time comparison). Add it to the program if it is missing. The tests get the variable from Immersa; test the limiter itself too: without the key and with a wrong key it still refuses."""
CUSTOM_HELP = """If the language or engine has another test tool (C/C++ with CMake, Godot, Unity, Lua, Elixir, a shell script...), write the file .immersa_cache/codetests.json, Immersa will run it:
{"commands": [{"name": "ctest", "lang": "c++", "cmd": ["ctest", "--test-dir", "build", "--output-junit", "junit.xml"], "cwd": ".", "junit": "build/junit.xml", "coverage": {"format": "cobertura", "file": "build/coverage.xml"}}]}
("cmd" is a list, no shell; "junit" is optional: without it the exit code decides; coverage formats: cobertura, lcov, clover, jacoco)."""


def problems_text(rec: dict) -> str:
    """What is still wrong, as text for Claude. Empty when everything is fine."""
    out = []
    bad = [r for r in rec["rows"] if not r["ok"]]
    if not rec["total"]:
        out.append("There are no tests yet.")
    if bad:
        out.append(f"FAILED OR SKIPPED ({len(bad)} of {rec['total']}):\n" + "\n".join(f"  - {r['name']}\n      " + "\n      ".join(r["detail"].splitlines()[-14:])[:1200] for r in bad[:15]))
    if rec["missing"]:
        out.append("NO TESTS AT ALL for the code in: " + ", ".join(rec["missing"]))
    c = rec["coverage"]
    if c["needed"] and rec["total"] and not c["ok"]:
        out.append((f"COVERAGE is {c['pct']}%, the minimum is {c['target']}%." if c["pct"] is not None else "COVERAGE could not be measured.") +
                   (" No coverage report for: " + ", ".join(c["unknown"]) + " (" + "; ".join(COV_HINT.get(x, "add its coverage report to codetests.json") for x in c["unknown"]) + ")." if c["unknown"] else "") +
                   (" Least covered files:\n" + "\n".join(f"  - {f['file']}: {f['covered']} of {f['total']} lines" for f in c["files"][:20]) if c["files"] else ""))
    f = [x for x in rec["findings"] if x["level"] == "bad"]
    if f:
        out.append("TESTS THAT PROVE NOTHING:\n" + "\n".join(f"  - {x['test']}: {x['text']}" for x in f[:25]))
    return "\n\n".join(out)


def prompt(head: str, kind: str, rec: dict | None, first: bool) -> str:
    todo = problems_text(rec) if rec else "There are no tests yet."
    return f"""{head}

{"Write the automated tests of this project." if first else "The tests of this project are not good enough yet. Repair them and add what is missing."} Kind of project: {kind or "unknown"}.
HOW TO TEST THIS KIND: {HOW.get(kind, HOW["other"])}

{RULES}
{CUSTOM_HELP}

STATE NOW (measured by Immersa):
{todo[:9000]}

Work: read the code first, list for yourself what a user can do with it, then write the tests. You do not have to run them: Immersa runs them right after you, measures the coverage and tells you what failed.
Do not commit. Final answer, max 6 lines: what is tested, which real defects you found and fixed, what cannot be tested and why."""
