"""RAG for the project: find the few code/doc passages that matter for a question instead of letting Claude open file after file.

Every tool turn of a Claude run re-reads the whole conversation (cheap only thanks to the cache), so "Grep → Read → Read → Read" costs more than one
retrieval. This is a local, offline index (BM25 over ~40-line chunks, identifier-aware: `getUserById`, `get_user_by_id` and "user by id" meet);
no embeddings and no network, so it works the same on a PC without a GPU and on a locked-down machine. It is rebuilt incrementally (only changed files).
Secrets are never indexed (.env, keys) and values that look like secrets are masked in the snippets."""
from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from pathlib import Path

EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".go", ".rs", ".java", ".kt", ".cs", ".rb", ".php", ".html", ".css", ".scss",
       ".sql", ".yml", ".yaml", ".toml", ".md", ".txt", ".sh", ".json", ".prisma", ".proto", ".graphql"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", "__pycache__", ".venv", "venv", "env", ".next", ".nuxt", "target", "vendor", "coverage", ".cache", ".idea",
             ".vscode", "out", "bin", "obj", ".pytest_cache", ".mypy_cache", "site-packages", "migrations_backup"}
SKIP_FILES = re.compile(r"(^\.env|secret|credential|id_rsa|\.pem$|\.key$|\.p12$|package-lock\.json$|yarn\.lock$|pnpm-lock\.yaml$|poetry\.lock$|\.min\.(js|css)$|\.map$)", re.I)
MASK = re.compile(r"(?i)((?:api[_-]?key|secret|passw(?:or)?d|token|private[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+|basic\s+)?)([^\s\"',;]{8,})")
PIECES = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[А-Яа-яЁёІіЇїЄєҐґ]+")
STOP = {"the", "and", "for", "with", "that", "this", "from", "into", "are", "not", "you", "can", "how", "what", "why", "does", "please", "make", "need", "want",
        "return", "import", "const", "class", "def", "function", "true", "false", "none", "null", "self", "var", "let", "new", "div", "span", "style",
        "який", "яка", "що", "як", "та", "для", "это", "как", "что", "для", "мне", "нужно", "надо", "можно"}
CHUNK, STEP, MAX_FILE, MAX_FILES = 45, 38, 300_000, 4000

_IDX: dict[str, "Index"] = {}


def tokens(text: str, keep_whole: bool = True) -> list[str]:
    out: list[str] = []
    for w in re.findall(r"[\wА-Яа-яЁёІіЇїЄєҐґ]{2,}", text):
        low = w.lower()
        parts = [p.lower() for p in PIECES.findall(w)]
        if len(parts) > 1 and keep_whole and len(low) >= 4:
            out.append(low)  # the whole identifier too: an exact name is the strongest signal
        out.extend(p for p in parts if len(p) >= 2)
    return [t for t in out if t not in STOP]


class Index:
    def __init__(self, root: Path):
        self.root = root
        self.files: dict[str, tuple[float, int]] = {}        # path -> (mtime, size)
        self.chunks: list[dict] = []                          # {path, s, e, text, tf, n}
        self.df: Counter = Counter()
        self.avg = 1.0
        self.built = 0.0

    def _walk(self):
        n = 0
        for dp, dns, fns in os.walk(self.root):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not (d.startswith(".") and d not in (".immersa_cache",))]
            rel_dir = Path(dp).relative_to(self.root)
            if rel_dir.parts[:1] == (".immersa_cache",) and rel_dir.parts[1:2] not in ((), ("deploy",)):
                dns[:] = []
                continue
            for fn in fns:
                p = Path(dp) / fn
                if p.suffix.lower() not in EXT or SKIP_FILES.search(fn):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size > (60_000 if p.suffix.lower() == ".json" else MAX_FILE):
                    continue
                n += 1
                if n > MAX_FILES:
                    return
                yield p.relative_to(self.root).as_posix(), st.st_mtime, st.st_size

    def refresh(self) -> None:
        seen: dict[str, tuple[float, int]] = {}
        changed: list[str] = []
        for rel, mt, sz in self._walk():
            seen[rel] = (mt, sz)
            if self.files.get(rel) != (mt, sz):
                changed.append(rel)
        gone = set(self.files) - set(seen)
        if not changed and not gone:
            self.built = time.time()
            return
        drop = gone | set(changed)
        self.chunks = [c for c in self.chunks if c["path"] not in drop]
        for rel in changed:
            self.chunks.extend(self._chunk(rel))
        self.files = seen
        self.df = Counter()
        for c in self.chunks:
            self.df.update(c["tf"].keys())
        self.avg = (sum(c["n"] for c in self.chunks) / len(self.chunks)) if self.chunks else 1.0
        self.built = time.time()

    def _chunk(self, rel: str) -> list[dict]:
        try:
            lines = (self.root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        out = []
        ptoks = tokens(rel.replace("/", " ").replace(".", " "))
        i = 0
        while i < len(lines):
            seg = lines[i:i + CHUNK]
            text = "\n".join(seg)
            if text.strip():
                tf = Counter(tokens(text))
                for t in ptoks:  # the path counts: "auth/routes.py" answers a question about auth routes
                    tf[t] += 3
                out.append({"path": rel, "s": i + 1, "e": i + len(seg), "text": text, "tf": tf, "n": sum(tf.values()) or 1})
            if i + CHUNK >= len(lines):
                break
            i += STEP
        return out

    def search(self, query: str, k: int = 6) -> list[dict]:
        q = [t for t in dict.fromkeys(tokens(query))]
        if not q or not self.chunks:
            return []
        N, k1, b = len(self.chunks), 1.4, 0.72
        idf = {t: math.log(1 + (N - self.df.get(t, 0) + 0.5) / (self.df.get(t, 0) + 0.5)) for t in q if self.df.get(t)}
        if not idf:
            return []
        scored = []
        for c in self.chunks:
            s = 0.0
            for t, w in idf.items():
                f = c["tf"].get(t)
                if f:
                    s += w * f * (k1 + 1) / (f + k1 * (1 - b + b * c["n"] / self.avg))
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        return [dict(c, score=round(s, 2)) for s, c in scored[:k * 3]]


def get(root: str | Path) -> Index:
    key = str(root)
    ix = _IDX.get(key)
    if ix is None:
        ix = _IDX[key] = Index(Path(root))
        if len(_IDX) > 6:  # a few projects at a time are enough
            _IDX.pop(next(iter(_IDX)))
    if time.time() - ix.built > 5:
        ix.refresh()
    return ix


def mask(text: str) -> str:
    return MASK.sub(lambda m: m.group(1) + "***", text)


def snippets(root: str | Path, query: str, k: int = 5, budget: int = 5000, per: int = 1500) -> str:
    """The best passages for the question as ready-to-read text (empty when nothing matches). Neighbouring chunks of one file are merged."""
    if not root or not Path(root).exists() or not (query or "").strip():
        return ""
    hits = get(root).search(query, k)
    picked: list[dict] = []
    for h in hits:
        if len(picked) >= k:
            break
        near = next((x for x in picked if x["path"] == h["path"] and not (h["e"] < x["s"] - 3 or h["s"] > x["e"] + 3)), None)
        if near:  # overlapping/adjacent: extend the passage instead of repeating it
            if h["s"] < near["s"]:
                head = h["text"].split("\n")[: near["s"] - h["s"]]
                near["text"], near["s"] = "\n".join(head) + "\n" + near["text"], h["s"]
            elif h["e"] > near["e"]:
                add = h["e"] - near["e"]
                near["text"] += "\n" + "\n".join(h["text"].split("\n")[-add:])
                near["e"] = h["e"]
            continue
        picked.append(dict(h))
    out, used = [], 0
    for h in picked:
        body = mask(h["text"])[:per]
        piece = f"### {h['path']}:{h['s']}-{h['e']}\n{body}"
        if used + len(piece) > budget:
            break
        out.append(piece)
        used += len(piece)
    return "\n\n".join(out)


def hint(root: str | Path, query: str, k: int = 5, budget: int = 4500) -> str:
    s = snippets(root, query, k, budget)
    if not s:
        return ""
    return ("\n\nRetrieved passages that most likely matter (found by searching the project, already read for you — answer from them when they are enough, "
            "open a whole file only if you must; `path:lines` says where each comes from):\n" + s)
