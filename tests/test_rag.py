import tempfile
import unittest
from pathlib import Path

from services.agent import rag


def project() -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "src").mkdir()
    (d / "node_modules").mkdir()
    (d / "node_modules" / "x.js").write_text("function getUserById() {}")
    (d / ".env").write_text("API_KEY=supersecretvalue123")
    (d / "src" / "users.py").write_text("def get_user_by_id(user_id):\n    return db.query('select * from users where id=%s', user_id)\n" + "\n" * 3 + "def delete_account(user):\n    pass\n")
    (d / "src" / "payments.py").write_text("API_KEY = 'sk-live-abcdefghijkl'\ndef charge(card):\n    return stripe.charge(card)\n")
    (d / "README.md").write_text("# Dating app\nMatches are shown on the feed page.\n")
    return d


class Rag(unittest.TestCase):
    def test_identifier_and_words_meet(self):
        d = project()
        r = rag.snippets(d, "where do we get a user by id")
        self.assertIn("src/users.py", r)
        self.assertIn("get_user_by_id", r)

    def test_secrets_never_indexed_or_shown(self):
        d = project()
        r0 = rag.snippets(d, "supersecretvalue123 API_KEY")
        self.assertNotIn("supersecretvalue123", r0)
        self.assertNotIn(".env", r0)
        r = rag.snippets(d, "stripe charge card")
        self.assertIn("charge", r)
        self.assertNotIn("sk-live-abcdefghijkl", r)
        self.assertNotIn("node_modules", rag.snippets(d, "getUserById"))

    def test_incremental_refresh(self):
        d = project()
        self.assertEqual(rag.snippets(d, "zebra stripes"), "")
        import time
        (d / "src" / "zoo.py").write_text("def zebra_stripes():\n    return 1\n")
        rag.get(d).built = 0  # force the next call to look at the folder
        self.assertIn("zoo.py", rag.snippets(d, "zebra stripes"))

    def test_empty_inputs(self):
        self.assertEqual(rag.snippets("", "x"), "")
        self.assertEqual(rag.snippets(project(), "   "), "")


if __name__ == "__main__":
    unittest.main()
