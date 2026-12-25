"""Карта кода: иерархия файлов, кто кого импортирует, HTTP-маршруты и кто их вызывает.

Только чтение — ни один файл проекта не изменяется. Работает на любых проектах (импортированных тоже)."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path, PurePosixPath

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt", ".cache",
             ".idea", ".vscode", "target", "coverage", ".vrsb", ".immersa_cache", "vendor", "Pods", "Library", "Temp", "obj", "bin", ".gradle",
             ".pytest_cache", ".mypy_cache", ".turbo", ".svelte-kit", "out", ".expo", ".angular", "site-packages", ".tox"}
LANG = {".py": "py", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "ts", ".tsx": "ts", ".vue": "vue", ".svelte": "svelte",
        ".go": "go", ".rs": "rs", ".java": "java", ".kt": "kt", ".cs": "cs", ".cpp": "cpp", ".cc": "cpp", ".c": "c", ".h": "c", ".hpp": "cpp",
        ".rb": "rb", ".php": "php", ".html": "html", ".css": "css", ".scss": "css", ".json": "json", ".yml": "yml", ".yaml": "yml",
        ".toml": "cfg", ".ini": "cfg", ".env.example": "cfg", ".md": "md", ".sql": "sql", ".lua": "lua", ".dart": "dart", ".swift": "swift",
        ".sh": "sh", ".ps1": "sh", ".bat": "sh", ".bash": "sh", ".cmd": "sh", ".zsh": "sh", ".ahk": "sh", ".vbs": "sh",
        ".ipynb": "py", ".gd": "gd", ".fs": "cs", ".vb": "cs", ".scala": "java", ".groovy": "java", ".m": "c", ".mm": "cpp", ".cxx": "cpp", ".ino": "cpp", ".ex": "ex", ".exs": "ex", ".r": "r", ".jl": "jl",
        ".hs": "hs", ".clj": "clj", ".pl": "pl", ".zig": "zig", ".nim": "nim", ".pas": "pas", ".sol": "sol", ".tf": "cfg", ".dockerfile": "docker", ".prisma": "sql", ".graphql": "sql", ".txt": "txt"}
SPECIAL = {"dockerfile": "docker", "docker-compose.yml": "docker", "makefile": "sh", "procfile": "cfg", "requirements.txt": "cfg",
           "package.json": "json", "pyproject.toml": "cfg"}
CODE = {"py", "js", "ts", "vue", "svelte", "html", "go", "rs", "java", "kt", "cs", "rb", "php", "dart", "swift", "c", "cpp",
        "sh", "lua", "sql", "gd", "ex", "r", "jl", "hs", "clj", "pl", "zig", "nim", "pas", "sol"}  # a folder of shell scripts is a project too
MAX_FILES, MAX_READ = 3000, 300_000
JS_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".json"]

RE_JS_IMP = re.compile(r"""(?:import\s[^'"]*?from\s*|import\s*\(\s*|require\s*\(\s*|export\s[^'"]*?from\s*|^\s*import\s*)['"]([^'"]+)['"]""", re.M)
RE_PY_FROM = re.compile(r"^[ \t]*from\s+(\.*[\w.]*)\s+import\s+(\([^)]*\)|[\w*, \t]+)", re.M)
RE_PY_IMP = re.compile(r"^[ \t]*import\s+([\w., \t]+)", re.M)
RE_C_INC = re.compile(r'^\s*#include\s+"([^"]+)"', re.M)
RE_ROUTE_PY = re.compile(r"""@\w+\.(get|post|put|patch|delete|route|websocket|api_route)\(\s*['"]([^'"]*)['"]""")
RE_PREFIX_PY = re.compile(r"""APIRouter\([^)]*prefix\s*=\s*['"]([^'"]+)['"]""")
RE_ROUTE_JS = re.compile(r"""\b(?:app|router|server|api|r|route|fastify|hono)\.(get|post|put|patch|delete|all|use)\(\s*['"`](/[^'"`]*)['"`]""")
RE_ROUTE_DJ = re.compile(r"""\b(?:path|re_path|url)\(\s*r?['"]([^'"]*)['"]""")   # url() is the pre-Django-2 spelling of re_path()
RE_CALL = re.compile(r"""(?:fetch|api|apiFetch|axios(?:\.(?:get|post|put|patch|delete))?|\$http\.\w+|http\.(?:get|post|put|patch|delete)|api\.(?:get|post|put|patch|delete)|request)\(\s*['"`]((?:https?://[^/'"`]+)?/[^'"`\s]*)['"`]""")
RE_CALL_METHOD = re.compile(r"""method\s*:\s*['"](\w+)['"]""")

_cache: dict[str, tuple[float, dict]] = {}


def lang_of(name: str) -> str:
    low = name.lower()
    if low in SPECIAL:
        return SPECIAL[low]
    return LANG.get(os.path.splitext(low)[1], "other")


def _dj_path(p: str) -> str:
    """A Django route pattern as a plain path: r'^profiles/(?P<username>\\w+)/?$' -> 'profiles/{username}'."""
    p = re.sub(r"\(\?P<(\w+)>[^)]*\)", r"{\1}", p)
    return p.replace("/?", "").lstrip("^/").rstrip("$").rstrip("/")


def norm_path(p: str) -> list[str]:
    p = re.sub(r"^https?://[^/]+", "", p.split("?")[0].split("#")[0])
    segs = []
    for s in p.strip("/").split("/"):
        if not s:
            continue
        if "${" in s or s.startswith((":", "{", "[", "<")) or s == "*":
            segs.append("*")
        else:
            segs.append(s.lower())
    return segs


def match(call: list[str], route: list[str]) -> bool:
    if len(call) != len(route):
        return False
    return all(a == b or a == "*" or b == "*" for a, b in zip(call, route))


def scan(root: str) -> dict:
    t0 = time.time()
    base = Path(root)
    files: list[dict] = []
    truncated = False
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        rel_dir = os.path.relpath(dp, base).replace("\\", "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        for fn in sorted(fns):
            if fn.startswith(".") and fn not in (".env.example",):
                continue
            if len(files) >= MAX_FILES:
                truncated = True
                break
            full = os.path.join(dp, fn)
            try:
                st = os.stat(full)
            except OSError:
                continue
            files.append({"p": f"{rel_dir}/{fn}" if rel_dir else fn, "s": st.st_size, "l": lang_of(fn), "m": int(st.st_mtime)})
        if truncated:
            break
    index = {f["p"]: i for i, f in enumerate(files)}
    lower_index = {f["p"].lower(): i for i, f in enumerate(files)}
    edges: set[tuple[int, int]] = set()
    routes: list[dict] = []
    calls: list[dict] = []

    texts: dict[int, str] = {}

    def resolve_js(src: str, spec: str) -> int | None:
        if spec.startswith("@/"):
            cand = "src/" + spec[2:]
        elif spec.startswith("~/"):
            cand = spec[2:]
        elif spec.startswith("."):
            cand = str(PurePosixPath(src).parent / spec)
        else:
            return None
        parts = []
        for s in cand.split("/"):
            if s == "..":
                if parts:
                    parts.pop()
            elif s and s != ".":
                parts.append(s)
        cand = "/".join(parts)
        for c in [cand, *(cand + e for e in JS_EXT), *(f"{cand}/index{e}" for e in JS_EXT)]:
            if c in index:
                return index[c]
        return None

    def resolve_py(src: str, mod: str, names: list[str]) -> list[int]:
        out = []
        dots = len(mod) - len(mod.lstrip("."))
        mod = mod.lstrip(".")
        if dots:
            basep = PurePosixPath(src).parent
            for _ in range(dots - 1):
                basep = basep.parent
            roots = [str(basep) if str(basep) != "." else ""]
        else:
            tops = {f["p"].split("/")[0] for f in files if "/" in f["p"]}
            near = [str(x) for x in PurePosixPath(src).parents if str(x) != "."]  # a program started from its own folder
            roots = list(dict.fromkeys(["", *sorted(tops), "src", "app", "backend", *near]))
        mpath = mod.replace(".", "/")
        for r in roots:
            pre = f"{r}/" if r else ""
            found = False
            for c in (f"{pre}{mpath}.py", f"{pre}{mpath}/__init__.py"):
                if mpath and c in index:
                    out.append(index[c])
                    found = True
            for n in names:  # from pkg import module
                c = f"{pre}{mpath + '/' if mpath else ''}{n}.py"
                if c in index:
                    out.append(index[c])
                    found = True
            if found:
                break
        return out

    for i, f in enumerate(files):
        if f["l"] not in CODE or f["s"] > MAX_READ:
            continue
        try:
            text = (base / f["p"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        f["n"] = text.count("\n") + 1
        lg = f["l"]
        if lg in ("cs", "java", "kt"):
            texts[i] = text
        if lg in ("js", "ts", "vue", "svelte", "html"):
            for m in RE_JS_IMP.finditer(text):
                j = resolve_js(f["p"], m.group(1))
                if j is not None and j != i:
                    edges.add((i, j))
        elif lg == "py":
            for m in RE_PY_FROM.finditer(text):
                names = [n.strip().split(" as ")[0] for n in re.sub(r"[()\n]", " ", m.group(2)).split(",") if n.strip()]
                for j in resolve_py(f["p"], m.group(1), names):
                    if j != i:
                        edges.add((i, j))
            for m in RE_PY_IMP.finditer(text):
                for mod in m.group(1).split(","):
                    for j in resolve_py(f["p"], mod.strip().split(" as ")[0], []):
                        if j != i:
                            edges.add((i, j))
        elif lg in ("c", "cpp"):
            for m in RE_C_INC.finditer(text):
                c = str(PurePosixPath(f["p"]).parent / m.group(1)).replace("\\", "/")
                j = lower_index.get(c.lower().lstrip("./"))
                if j is not None and j != i:
                    edges.add((i, j))
        # маршруты (бэкенд)
        if lg == "py":
            pm = RE_PREFIX_PY.search(text)
            prefix = pm.group(1) if pm else ""
            for m in RE_ROUTE_PY.finditer(text):
                method = m.group(1).upper().replace("ROUTE", "ANY").replace("API_ROUTE", "ANY")
                routes.append({"f": i, "method": method, "path": (prefix.rstrip("/") + "/" + m.group(2).lstrip("/")) or "/"})
            if f["p"].endswith("urls.py"):
                code = re.sub(r"(\"\"\"|\'\'\').*?\1", "", text, flags=re.S)   # the "how to add a URL" examples in the Django template docstring are not routes
                code = re.sub(r"(?m)^\s*#.*$", "", code)
                for m in RE_ROUTE_DJ.finditer(code):
                    routes.append({"f": i, "method": "ANY", "path": "/" + _dj_path(m.group(1))})
        if lg in ("js", "ts"):
            for m in RE_ROUTE_JS.finditer(text):
                if m.group(1) == "use" and "router" not in text[m.end():m.end() + 80].lower():
                    continue
                routes.append({"f": i, "method": m.group(1).upper().replace("ALL", "ANY").replace("USE", "ANY"), "path": m.group(2)})
            pp = f["p"]
            nm = re.search(r"(?:^|/)(?:src/)?app/(.*)/route\.(?:ts|js)$", pp) or re.search(r"(?:^|/)(?:src/)?pages/(api/.*)\.(?:ts|js)$", pp)
            if nm:
                routes.append({"f": i, "method": "ANY", "path": "/" + re.sub(r"/index$", "", nm.group(1))})
        # вызовы API (фронтенд и сервисы)
        if lg in ("js", "ts", "vue", "svelte", "html", "py"):
            for m in RE_CALL.finditer(text):
                window = text[m.end():m.end() + 200]
                mm = RE_CALL_METHOD.search(window)
                method = (mm.group(1) if mm else ("POST" if ".post(" in m.group(0) else "GET")).upper()
                line = text.count("\n", 0, m.start()) + 1
                calls.append({"f": i, "method": method, "path": m.group(1), "line": line})
    edges |= _typed_edges(files, texts)
    # связываем вызовы с маршрутами
    rsegs = [norm_path(r["path"]) for r in routes]
    http_edges = []
    for c in calls:
        cs = norm_path(c["path"])
        c["to"] = -1
        for k, r in enumerate(routes):
            if match(cs, rsegs[k]) and (r["method"] in ("ANY", c["method"]) or c["method"] == "GET" and r["method"] == "ANY"):
                c["to"] = k
                if r["f"] != c["f"]:
                    http_edges.append([c["f"], r["f"], k])
                break
    dirs = sorted({str(PurePosixPath(f["p"]).parent) for f in files if "/" in f["p"]})
    return {"root": root, "files": files, "dirs": dirs, "edges": sorted(map(list, edges)), "routes": routes, "calls": calls[:2000],
            "http": http_edges, "truncated": truncated, "scannedAt": int(time.time() * 1000), "ms": int((time.time() - t0) * 1000)}


RE_TYPE = re.compile(r"\b(?:class|struct|interface|enum|record|object)\s+([A-Z]\w+)")


def _typed_edges(files: list[dict], texts: dict[int, str], most: int = 40) -> set[tuple[int, int]]:
    """C#, Java and Kotlin do not import files: a file is linked to the files whose types it names. A type name that several files declare says nothing and is left out."""
    owner: dict[str, int] = {}
    for i, t in texts.items():
        for n in set(RE_TYPE.findall(re.sub(r"//.*|/\*.*?\*/", "", t))):
            owner[n] = -1 if n in owner and owner[n] != i else i
    out: set[tuple[int, int]] = set()
    for i, t in texts.items():
        hits = sorted({owner[w] for w in set(re.findall(r"\b[A-Z]\w+", t)) if w in owner} - {-1, i})
        out |= {(i, j) for j in hits[:most]}
    return out


def get_map(root: str, force: bool = False) -> dict:
    hit = _cache.get(root)
    if hit and not force and time.time() - hit[0] < 15:
        return hit[1]
    data = scan(root)
    _cache[root] = (time.time(), data)
    if len(_cache) > 12:
        _cache.pop(next(iter(_cache)))
    return data


def read_file(root: str, rel: str, limit: int = 400_000) -> dict:
    base = Path(root).resolve()
    f = (base / rel).resolve()
    if base not in f.parents and f != base:
        raise ValueError("File is outside the project folder")
    if not f.is_file():
        raise FileNotFoundError(rel)
    raw = f.read_bytes()[:limit]
    if b"\x00" in raw[:4000]:
        return {"path": rel, "binary": True, "size": f.stat().st_size, "text": ""}
    return {"path": rel, "binary": False, "size": f.stat().st_size, "truncated": f.stat().st_size > limit,
            "text": raw.decode("utf-8", "replace")}


_count_cache: dict[str, tuple[float, int]] = {}


def count_code(root: str, cap: int = 30) -> int:
    """Быстро: есть ли в папке код (до cap файлов). Кэш 10 с — вызывается на каждое открытие проекта."""
    hit = _count_cache.get(root)
    if hit and time.time() - hit[0] < 10:
        return hit[1]
    n = 0
    try:
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
            n += sum(1 for f in fns if lang_of(f) in CODE)
            if n >= cap:
                break
    except OSError:
        pass
    _count_cache[root] = (time.time(), min(n, cap))
    return min(n, cap)
