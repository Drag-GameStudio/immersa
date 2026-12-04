"""Secrets (API keys, tokens, passwords) of a project: stored only on this PC, never in git, never in the chat history.

- user-secrets.json (deploy folder) is the source of truth for what the user typed in; `apply()` writes it into deploy/.env, which compose
  reads and the deploy uploads to the user's own server. The same values go into the project's own `.env` for running the code locally.
- Claude only ever sees the NAMES (prompt_block): code reads them from the environment.
- A key pasted into the chat is cut out of the message before it is saved or shown to Claude (extract()).
- The version-control service refuses to commit a file that contains one of the stored values (leaks()).
"""
from __future__ import annotations

import json
import re
import secrets as _rnd
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SENSITIVE = re.compile(r"(KEY|TOKEN|SECRET|PASS|PWD|DSN|CREDENTIAL|PRIVATE|SALT|AUTH|DATABASE_URL)", re.I)
STORE = "user-secrets.json"
ROOT_IGNORE = [".env", ".env.*", "!.env.example"]
CACHE_IGNORE = ["deploy/user-secrets.json"]
DEPLOY_IGNORE = ["user-secrets.json"]


class SecretError(Exception):
    pass


def check(name: str, value: str | None = None) -> str:
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise SecretError("Name: letters, digits and _ only, e.g. OPENAI_API_KEY.")
    if value is not None:
        if not value.strip():
            raise SecretError("The value is empty.")
        if "\n" in value or "\r" in value:
            raise SecretError("One line only (for a multi-line key write \\n instead of line breaks).")
        if len(value) > 8000:
            raise SecretError("The value is too long.")
    return name


# ---------- files ----------
def _read_json(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load_user(w: Path) -> dict[str, str]:
    return {k: v for k, v in _read_json(w / STORE).items() if isinstance(v, str)}


def _save_user(w: Path, d: dict[str, str]) -> None:
    w.mkdir(parents=True, exist_ok=True)
    (w / STORE).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _unq(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def read_env(f: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.replace("export ", "").strip()
        if NAME_RE.match(k):
            out[k] = _unq(v)
    return out


def _set_lines(f: Path, items: dict[str, str]) -> None:
    """Replace `NAME=…` lines in an env file (keeping everything else) and append the missing ones."""
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    done = set()
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k = s.split("=", 1)[0].replace("export ", "").strip()
        if k in items:
            lines[i] = f"{k}={items[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in items.items() if k not in done]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _drop_line(f: Path, name: str) -> None:
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    keep = [ln for ln in lines if ln.strip().split("=", 1)[0].replace("export ", "").strip() != name]
    if keep != lines:
        f.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")


def _ensure_lines(f: Path, wanted: list[str]) -> None:
    try:
        cur = f.read_text(encoding="utf-8", errors="replace").splitlines() if f.exists() else []
    except OSError:
        return
    have = {ln.strip() for ln in cur}
    add = [x for x in wanted if x not in have]
    if add:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(cur + ([""] if cur and cur[-1].strip() else []) + add) + "\n", encoding="utf-8")


def ensure_gitignore(work_dir: str | Path, w: Path) -> None:
    """Keep the files with secrets out of git — also in projects that were created before this feature."""
    wd = Path(work_dir)
    if wd.is_dir():
        _ensure_lines(wd / ".gitignore", ROOT_IGNORE)
        if (wd / ".immersa_cache").is_dir():
            _ensure_lines(wd / ".immersa_cache" / ".gitignore", CACHE_IGNORE)
    _ensure_lines(w / ".gitignore", DEPLOY_IGNORE)


def apply(w: Path) -> None:
    """Write the user's secrets into deploy/.env (replacing the same names, adding the rest). Called before every deploy as well."""
    u = load_user(w)
    if u:
        _set_lines(w / ".env", u)


def mirror(work_dir: str | Path, w: Path) -> None:
    """The same values in the project's own .env, so the code also runs locally. (.env is git-ignored.)"""
    u = load_user(w)
    wd = Path(work_dir)
    if u and wd.is_dir():
        _set_lines(wd / ".env", u)
        ensure_gitignore(wd, w)


# ---------- the list shown in DevOps ----------
def mask(v: str) -> str:
    if not v:
        return ""
    return "••••" + (v[-4:] if len(v) >= 14 else "")


def list_all(work_dir: str | Path, w: Path) -> dict:
    env = read_env(w / ".env")
    user = load_user(w)
    gen = _read_json(w / "secrets.json")
    wanted: dict[str, str] = {}
    for f in (Path(work_dir) / ".env.example", w / ".env.example"):
        for k in read_env(f):
            wanted.setdefault(k, str(f.name))
    rows = []
    for k in dict.fromkeys([*user, *env, *wanted]):
        v = user.get(k, env.get(k, ""))
        auto = (v == "__GEN__" or k in gen) and k not in user
        src = "you" if k in user else "generated" if auto else "app config"
        sens = bool(SENSITIVE.search(k)) or k in user or auto
        state = "auto" if auto else "set" if v else "needed" if k in wanted else "empty"
        rows.append({"name": k, "source": src, "state": state, "sensitive": sens,
                     "hint": ("generated for you" if auto else mask(v)) if sens else (v[:60] if v else ""), "canDelete": not auto})
    rows.sort(key=lambda r: ({"needed": 0, "empty": 1}.get(r["state"], 2), not r["sensitive"], r["name"]))
    return {"secrets": rows, "git": tracked_env(work_dir)}


def tracked_env(work_dir: str | Path) -> list[str]:
    """Files named .env that are already inside this project's git history/index — they should be removed and the keys replaced."""
    import shutil
    import subprocess
    git = shutil.which("git")
    wd = Path(work_dir)
    if not git or not (wd / ".git").exists():
        return []
    try:
        r = subprocess.run([git, "ls-files", "--", ".env", "*/.env", ".immersa_cache/deploy/.env", ".immersa_cache/deploy/user-secrets.json",
                            ".immersa_cache/deploy/secrets.json"], cwd=str(wd), capture_output=True, timeout=15)
        return [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


# ---------- changes ----------
def put(work_dir: str | Path, w: Path, name: str, value: str) -> None:
    name = check(name, value)
    u = load_user(w)
    u[name] = value.strip()
    _save_user(w, u)
    gen = _read_json(w / "secrets.json")
    if name in gen:  # a generated value that the user replaced — keep the new one after rebuilds
        gen[name] = u[name]
        (w / "secrets.json").write_text(json.dumps(gen), encoding="utf-8")
    apply(w)
    mirror(work_dir, w)
    ensure_gitignore(work_dir, w)


def remove(work_dir: str | Path, w: Path, name: str) -> None:
    name = check(name)
    if name in _read_json(w / "secrets.json"):
        raise SecretError("This one was generated for the database or the app — changing it would lock the app out. Replace it with a new value instead.")
    u = load_user(w)
    u.pop(name, None)
    _save_user(w, u)
    _drop_line(w / ".env", name)
    wd = Path(work_dir)
    if (wd / ".env").exists():
        _drop_line(wd / ".env", name)


def generate(work_dir: str | Path, w: Path, name: str) -> None:
    put(work_dir, w, name, _rnd.token_urlsafe(32).replace("-", "x").replace("_", "y"))


def reveal(w: Path, name: str) -> str:
    name = check(name)
    return load_user(w).get(name) or read_env(w / ".env").get(name, "")


def parse_bulk(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.replace("export ", "", 1).split("=", 1)
        k, v = k.strip(), _unq(v)
        if NAME_RE.match(k) and v:
            out[k] = v
    return out


# ---------- keys pasted into the chat ----------
# (regex, variable name) — checked in this order; the first that matches a piece of text wins
PATTERNS = [
    (r"sk-ant-[A-Za-z0-9_-]{20,}", "ANTHROPIC_API_KEY"),
    (r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}", "OPENAI_API_KEY"),
    (r"github_pat_[A-Za-z0-9_]{30,}|gh[pousr]_[A-Za-z0-9]{30,}", "GITHUB_TOKEN"),
    (r"xkeysib-[A-Za-z0-9-]{40,}", "BREVO_API_KEY"),
    (r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}", "SENDGRID_API_KEY"),
    (r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}", "STRIPE_SECRET_KEY"),
    (r"whsec_[A-Za-z0-9]{16,}", "STRIPE_WEBHOOK_SECRET"),
    (r"AIza[0-9A-Za-z_-]{35}", "GOOGLE_API_KEY"),
    (r"AKIA[0-9A-Z]{16}", "AWS_ACCESS_KEY_ID"),
    (r"xox[baprs]-[A-Za-z0-9-]{10,}", "SLACK_TOKEN"),
    (r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b", "TELEGRAM_BOT_TOKEN"),
    (r"hf_[A-Za-z0-9]{30,}", "HF_TOKEN"),
]
ASSIGN = re.compile(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]{2,63})[ \t]*[=:][ \t]*[\"']?([^\s\"']{8,})[\"']?[ \t]*$")


INLINE = re.compile(r"(?<![\w\[])([A-Z][A-Z0-9_]{2,63})[ \t]*=[ \t]*[\"']?([^\s\"']{8,})[\"']?")


def extract(text: str, existing: dict[str, str] | None = None) -> tuple[str, list[tuple[str, str]]]:
    """Cut API keys out of a chat message. Returns the message with `[🔑 NAME]` instead of each key and the (name, value) pairs found."""
    existing = existing or {}
    found: list[tuple[str, str]] = []

    def name_for(base: str, val: str) -> str:
        for k, v in list(existing.items()) + found:
            if v == val:
                return k
        n, i = base, 2
        taken = {k for k, _ in found} | set(existing)
        while n in taken:
            n, i = f"{base}_{i}", i + 1
        found.append((n, val))
        return n

    def assign(m: re.Match) -> str:
        k, v = m.group(1), m.group(2)
        if not SENSITIVE.search(k) or v.startswith("[🔑") or v.lower() in ("changeme", "your-key-here", "xxxxxxxx"):
            return m.group(0)
        return f"{k}=[🔑 {name_for(k.upper(), v)}]"

    out = ASSIGN.sub(assign, text or "")
    out = INLINE.sub(assign, out)
    for rx, base in PATTERNS:
        out = re.sub(rx, lambda m, b=base: f"[🔑 {name_for(b, m.group(0))}]", out)
    return out, [(k, v) for k, v in found if k not in existing or existing[k] != v]


# ---------- for Claude and for git ----------
def prompt_block(work_dir: str | Path, w: Path) -> str:
    names = [k for k in dict.fromkeys([*load_user(w), *read_env(w / ".env")]) if SENSITIVE.search(k) or k in load_user(w)]
    if not names:
        return ("Secrets: if the app needs an API key, read it from an environment variable, list the NAME (no value) in .env.example, and tell the user to add the key "
                "with the 🔑 button in the chat (or DevOps → Secrets). Never ask them to paste a key as plain text and never write a key into code or docs.")
    return ("Secrets: the user's API keys are stored on their PC and are NOT shown to you — only the variable names: " + ", ".join(names[:40]) +
            ". Use them by name: read from the environment (os.environ / process.env), list the NAME (no value) in .env.example and pass it to the containers through "
            "docker-compose `environment:` (the deploy .env already holds the values). Never write a key's value into code, docs, logs or any file that is committed, never print it, "
            "and don't read deploy/.env or user-secrets.json. If a new key is needed, name the variable and tell the user to add it with the 🔑 button.")


def leaks(work_dir: str | Path, files: list[str]) -> dict[str, list[str]]:
    """file → names of stored secrets whose value appears inside it (so it must not be committed)."""
    wd = Path(work_dir)
    vals = {k: v for k, v in load_user(wd / ".immersa_cache" / "deploy").items() if len(v) >= 8}
    out: dict[str, list[str]] = {}
    if not vals:
        return out
    for rel in files[:600]:
        fp = wd / rel
        try:
            if not fp.is_file() or fp.stat().st_size > 2_000_000:
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        hit = [k for k, v in vals.items() if v in txt]
        if hit:
            out[rel] = hit
    return out
