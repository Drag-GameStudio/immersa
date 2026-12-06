"""Tests for the instant (no-AI) project scan. Run:  python -m unittest discover tests -v"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.projects import codemap as CM      # noqa: E402
from services.agent import scripted as SC        # noqa: E402


def make(files: dict[str, str]) -> str:
    root = Path(tempfile.mkdtemp(prefix="immersa-test-"))
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return str(root)


def routes(root: str) -> set[tuple[str, str]]:
    return {(r["method"], r["path"]) for r in CM.scan(root).get("routes", [])}


def names(root: str) -> set[str]:
    res = SC.analyze({"id": "t", "title": "t"}, CM.scan(root), root)
    stack = res.get("stack") or {}
    return {c.get("name") for c in (stack.get("cards") or stack.get("components") or [])}


class Routes(unittest.TestCase):
    def test_fastapi_prefix(self):
        r = make({"app/api.py": "router = APIRouter(prefix='/items')\n@router.get('/{id}')\ndef a(): ...\n"})
        self.assertIn(("GET", "/items/{id}"), routes(r))

    def test_flask_route(self):
        r = make({"app.py": "@app.route('/ping')\ndef p(): ...\n"})
        self.assertIn(("ANY", "/ping"), routes(r))

    def test_express(self):
        r = make({"server.js": "app.post('/login', h)\nrouter.get('/users', h)\n"})
        self.assertTrue({("POST", "/login"), ("GET", "/users")} <= routes(r))

    def test_django_path_and_legacy_url(self):
        r = make({"x/urls.py": "urlpatterns = [path('a/', v), url(r'^profiles/(?P<username>\\w+)/?$', v)]\n"})
        paths = {p for _, p in routes(r)}
        self.assertIn("/a", paths)
        self.assertIn("/profiles/{username}", paths)

    def test_django_docstring_examples_are_not_routes(self):
        r = make({"x/urls.py": '"""\n    2. Add a URL to urlpatterns:  url(r\'^blog/\', include(\'blog.urls\'))\n"""\nurlpatterns = []\n'})
        self.assertEqual(routes(r), set())


class Analysis(unittest.TestCase):
    def test_detects_stack(self):
        r = make({"requirements.txt": "fastapi\nredis\npsycopg2\n", "main.py": "from fastapi import FastAPI\n"})
        n = names(r)
        self.assertTrue({"FastAPI", "Redis", "PostgreSQL"} <= n, n)

    def test_next_word_is_not_nextjs(self):
        r = make({"package-lock.json": '{"next": "x"}', "package.json": '{"dependencies": {"express": "4"}}', "a.js": "const app = require('express')()\n"})
        self.assertNotIn("Next.js", names(r))

    def test_multipart_is_not_file_storage(self):
        r = make({"requirements.txt": "fastapi\npython-multipart\n"})
        self.assertNotIn("File storage", names(r))

    def test_empty_project_does_not_crash(self):
        self.assertIsInstance(SC.analyze({"id": "t", "title": "t"}, CM.scan(make({})), make({})), dict)


if __name__ == "__main__":
    unittest.main()
