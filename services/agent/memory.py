"""Project memory: one Markdown file Claude reads at the start of EVERY task, so nothing is forgotten between chats.

<project>/.immersa/memory.md  (read-only projects: data/memory/<id>.md)
- "Facts" — rewritten by Immersa from the project's records: where it runs, addresses, add-ons, saved secret NAMES, last deploy.
- "Decisions" — append-only: approved plans, "remember …" from the user, and lines Claude adds itself.
Secret VALUES never go here — they live in the project's secrets (names only are listed).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from shared.config import DATA as DATA_DIR

A, B = "<!-- FACTS:START (written by Immersa, do not edit) -->", "<!-- FACTS:END -->"
HEAD = "# Project memory\n\nClaude reads this file at the start of every task. Add decisions under “Decisions”, one line each.\n\n"
MAX_PROMPT = 7000


def path(p: dict) -> Path:
    m = p.get("meta") or {}
    if m.get("readonly") or not p.get("workDir"):
        return DATA_DIR / "memory" / f"{p['id']}.md"
    return Path(p["workDir"]) / ".immersa" / "memory.md"


def read(p: dict) -> str:
    try:
        return path(p).read_text(encoding="utf-8")
    except OSError:
        return ""


def _write(p: dict, text: str) -> None:
    f = path(p)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    except OSError:
        pass


def accounts() -> list[str]:
    """Accounts and tokens the user connected in Immersa (account-wide, same for every project). Names and state only — never a value."""
    out = []
    try:
        from . import addons as AD, servers as SV, oracle as O  # late import: avoids a cycle at start-up
        if AD.cloudflare_token():
            acc = AD.cloudflare_account()
            out.append("- Cloudflare: API token connected" + (f" (account {acc[:8]}…)" if acc else "")
                       + ". Immersa publishes sites to Pages by script (DevOps → Add-ons). In a task where the user asked to deploy, the token is in the "
                         "environment variable CLOUDFLARE_API_TOKEN — never print it or write it to a file")
        act = O.state().get("hostId")
        for s in SV.listing():
            out.append(f"- Server “{s.get('name') or s.get('host')}” {s.get('host')} — {s.get('status')}{' (active)' if s.get('id') == act else ''}; "
                       "SSH access is held by Immersa: use `immersa-devops`, never ask for the password or key")
    except Exception:  # noqa: BLE001
        pass
    return out


def _facts(p: dict, secret_names: list[str]) -> str:
    m = p.get("meta") or {}
    dep = m.get("deploy") or {}
    orc = dep.get("oracle") or {}
    out = []
    if orc.get("ok"):
        out.append(f"- Backend/app deployed on the user's server {orc.get('ip', '')}: {orc.get('url', '')}"
                   + (f" (last deploy {time.strftime('%Y-%m-%d %H:%M', time.localtime(orc['at'] / 1000))})" if orc.get("at") else ""))
        svc = [s.get("name") for s in (orc.get("services") or []) if isinstance(s, dict)]
        if svc:
            out.append("- Services on the server: " + ", ".join(svc))
    for aid, u in (m.get("addons") or {}).items():
        if isinstance(u, dict) and u.get("use"):
            out.append(f"- Uses {aid}: {u.get('what', '')}" + (f" — {u['url']}" if u.get("url") else ""))
    for n in (orc.get("notes") or [])[:8]:
        out.append(f"- Deploy note: {str(n)[:300]}")
    tiers = (m.get("devops") or {}).get("tiers") or []
    act = (p.get("board") or {}).get("activeSetup")
    t = next((x for x in tiers if x.get("id") == act), None)
    if t:
        out.append(f"- Chosen hosting tier: {t.get('title') or act}")
    if secret_names:
        out.append("- Saved project secrets (values are in the environment, never in files): " + ", ".join(secret_names[:40]))
    dom = (dep.get("domain") or {}) if isinstance(dep.get("domain"), dict) else {}
    if dom.get("name"):
        out.append(f"- Domain: {dom.get('name')} ({dom.get('mode', '')}); its token is saved as a secret, not shown")
    acc = accounts()
    if acc:
        out.append("- Connected accounts (account-wide; the user already gave these — don't ask for them again):")
        out.extend("  " + a for a in acc)
    return "\n".join(out) or "- (nothing recorded yet)"


def refresh(p: dict, secret_names: list[str] | None = None) -> str:
    """Rewrite the Facts block from the project's records; keep everything else. Returns the full text."""
    txt = read(p)
    block = f"{A}\n## Facts\n{_facts(p, secret_names or [])}\n{B}"
    if A in txt and B in txt:
        txt = txt[:txt.index(A)] + block + txt[txt.index(B) + len(B):]
    else:
        rest = txt.replace(HEAD, "").strip()
        txt = HEAD + block + "\n\n" + (rest + "\n" if rest else "")
    if "## Decisions" not in txt:
        txt += "\n\n## Decisions\n"
    if txt != read(p):
        _write(p, txt)
    return txt


def add(p: dict, line: str) -> None:
    """Append one decision (deduplicated)."""
    line = re.sub(r"\s+", " ", (line or "").strip())[:500]
    if not line:
        return
    txt = read(p) or refresh(p)
    if line in txt:
        return
    if "## Decisions" not in txt:
        txt += "\n\n## Decisions\n"
    _write(p, txt.rstrip("\n") + f"\n- {time.strftime('%Y-%m-%d')}: {line}\n")


def prompt_block(p: dict, secret_names: list[str] | None = None) -> str:
    txt = refresh(p, secret_names)
    body = txt.replace(HEAD, "").replace(A, "").replace(B, "").strip()
    if len(body) > MAX_PROMPT:  # keep the facts and the NEWEST decisions
        head, _, dec = body.partition("## Decisions")
        dec = dec.strip().splitlines()
        keep = []
        size = len(head)
        for ln in reversed(dec):
            if size + len(ln) > MAX_PROMPT:
                break
            keep.insert(0, ln)
            size += len(ln)
        body = head + "## Decisions (newest)\n" + "\n".join(keep)
    where = path(p)
    rule = (f"PROJECT MEMORY — file {where}. It is the source of truth for earlier decisions: follow it, don't re-ask what it already answers. "
            "When the user decides something, states a preference, or you learn a durable fact (where a part runs, why a choice was made, an account or service in use), "
            "append ONE short dated line under “## Decisions” (only if you can edit files in this task). Never write a secret's value there — names only.")
    return f"{rule}\n{body}\n"


REMEMBER = re.compile(r"^\s*(запомни|запам'ятай|запамятай|remember|note that|запиши)\b[:,]?\s*(.+)", re.I | re.S)
