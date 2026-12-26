"""Prompts for Claude Code and parsing its replies."""
from __future__ import annotations

import json
import re
from pathlib import Path

from shared.config import FULL_ACCESS, HOME, IS_WIN
from shared.schemas import for_ai

from .catalog import prompt_block as _catalog
from . import secrets_store as _SS
from . import memory as _MEM
from . import hygiene as _HY

CATALOG = _catalog()

SCHEMA = """{
 "title":"short name","summary":"2–3 sentences: what it is and who it is for",
 "kind":"web|bot|script|cli|lib|worker|ml|app|other",
 "cards":[{"id":"kebab-id","layer":0,"category":"platform|frontend|backend|database|engine|ai|auth|hosting|tools|assets|entry|core|module|data|external|config|output|other","name":"technology or component","why":"one sentence","alternatives":["…","…"]}],
 "links":[{"from":"caller","to":"callee","label":"REST /api/x, SQL, calls parse(), reads config.yaml, sends a message…","kind":"http|ws|sql|queue|sdk|file|cdn|call|event|cli|schedule"}],
 "setups":[{"id":"min","title":"Free","summary":"…","users":"up to 100 a day","monthlyCost":"$0","capacityRps":20,"baseLatencyMs":300,"choices":{"card-id":"technology or —"}},{"id":"mid",…},{"id":"max",…}],
 "endpoints":[{"group":"Auth","method":"POST","path":"/api/auth/login","desc":"…","auth":false,"flow":["client","api","db","api","client"]}],
 "warnings":[{"severity":"critical|high|medium|low","type":"security|architecture|performance|cost|reliability","title":"…","detail":"what the risk is","fix":"how to fix it","cards":["card-id"]}]
}"""

RULES = """JSON rules: 6–14 cards; layer 0 client, 1 entry/API/auth, 2 logic/services/AI, 3 data/infrastructure.
kind — first decide what the code IS: web (HTTP routes + front end), bot (chat / platform events), script (runs and exits, maybe on a schedule), cli (commands with arguments),
lib (imported by other programs), worker (queue / stream / file jobs), ml (data and models), app (desktop, mobile or game), other. It works for ANY code, not only web apps.
For every kind except web use the ROLE categories: entry (what starts it: a command, an event, a schedule, a user), core (the main logic), module (a part of it), data (files, database,
cache, state), external (a third-party API, SDK or service it calls), ai (a model), config (settings, secrets), output (what it produces: messages, files, reports), tools (build, test, run).
The cards are the REAL parts of this code (modules, processes, entry points), not generic technologies; their order of layers is entry → flow control → logic → data / external.
Only web apps get hosting, setups and endpoints: for any other kind endpoints and setups are empty arrays and warnings are about the code (bugs, error handling, secrets, races, tests).
links — who calls whom, only existing ids, every card in at least one link.
setups — web apps only: exactly three (min, mid, max) with realistic capacityRps and baseLatencyMs; choices — each card's technology in that setup ("—" if not needed). Other kinds: [].
endpoints — web apps only: 6–20 main requests GROUPED by group (Auth, Users, Content, Admin, Files…); flow — the request path by id there and back; auth — whether sign-in is required. No backend — empty array.
warnings — 3–8 real risks of THIS project: vulnerabilities (OWASP: injection, auth/IDOR, file upload, secrets, CORS, rate limits, XSS), architecture problems (single point of failure, bottlenecks, no cache/queues/backups/monitoring), cost.
Keep the ids of existing cards. Prefer free and open-source solutions. Write all human-readable text in English."""


LOGIC_SCHEMA = """{
 "modules":[{"id":"kebab-id","card":"architecture card id","name":"AuthService","kind":"ui|controller|service|model|repo|job|lib|config|command|handler|task|pipeline|util",
   "purpose":"one sentence","files":["relative/path/to/file.py"],"data":["User","Session"],
   "functions":[{"name":"login","signature":"login(email, password) -> Token","purpose":"…","steps":["step 1","step 2"],
                 "calls":["users-repo.get_by_email"],"errors":["401 wrong password"]}]}]
}"""

LOGIC_RULES = """Code logic — EVERY architecture item is covered: 1–4 modules per card, 1–6 key functions per module.
steps — the real algorithm (3–7 short steps, with checks and error handling). calls — "module-id.function" or "module-id".
files — where the module lives (or will live) in the project. Never invent card ids. Write the text in English."""

DEVOPS_SCHEMA = """{
 "currency":"USD","updated":"YYYY-MM-DD",
 "tiers":[{"id":"min","title":"Free","monthlyUsd":0,"users":"up to 1,000 a month","rps":20,"p95Ms":450,"uptime":"~99%","coldStart":"yes, up to 30 s",
   "services":[{"card":"card id or \"vm\"","kind":"host|service|api","target":"local|server","provider":"Your server","plan":"VPS 2 vCPU / 4 GB / 80 GB","priceUsd":15,"limits":"2 vCPU / 4 GB RAM / 80 GB disk","url":"https://…/pricing"}],
   "notes":["what limits this tier"]},{"id":"mid",…},{"id":"max",…}],
 "pipeline":[{"step":"CI/CD","tool":"GitHub Actions","priceUsd":0,"note":"2,000 min/month free"}],
 "sources":[{"title":"Provider price page","url":"https://…/pricing"}]
}"""

DEVOPS_RULES = """Exactly three tiers: min — $0 on This PC OR the smallest sensible VPS (1-2 GB RAM), mid — sensible production for a small
business, max — high load. Tier titles: "Free", "Standard", "Scale".
""" + CATALOG + """
Each tier's services[] carries "target" = "local" or "server" for the host line (from the catalog) and "kind":"host" for it.
VPS sizes: pick vCPU / RAM / disk for the expected load and the app's memory footprint. For the price use TYPICAL CURRENT monthly
prices of mainstream VPS providers found with web search (e.g. Hetzner Cloud, DigitalOcean, Vultr, Contabo): put the size and the
provider you took the price from into limits ("2 vCPU / 4 GB / 80 GB ≈ $15, Hetzner CX22"). The user may use any provider; the
price is an estimate. List sources.
monthlyUsd — the sum of priceUsd of the tier's services. rps/p95Ms/users — realistic expected performance on that VPS size.
For "max" say honestly in notes that one server has no automatic failover. Write the text in English."""

PLAN_RULE = """PLAN MODE. You change nothing right now: no file edits, no commands that change the system, and NO stack-json/logic-json/devops-json blocks.
• If the message is a question or discussion that needs no changes, just answer (briefly, up to ~6 sentences).
• If ANY change is needed (architecture, logic, pricing, project files, commands on the PC), write a plan and return it in a block:
```plan
Goal: …
1. … (what exactly changes)
2. …
Affects: architecture / logic / files …
```
One short sentence before the block. The plan is concrete steps, no fluff. The user approves it, then you carry it out."""


def is_ro(p: dict) -> bool:
    return bool((p.get("meta") or {}).get("readonly"))


def access_line(p: dict) -> str:
    if (p.get("meta") or {}).get("compiled"):
        from .rev.claude import rules
        return rules(p)
    if is_ro(p):
        return ("The project was imported READ-ONLY: read and analyze files as much as you need, but do not modify, create or delete "
                "anything in the project folder and do not run commands that change it.")
    if FULL_ACCESS:
        return (f"You have full access to the user's computer (Windows, home folder {HOME}): files, commands, programs. "
                "Ask first before irreversible actions (deleting, overwriting something important, sending data outside).")
    return "Do not change files unless explicitly asked."


def worlds_context(p: dict) -> str:
    m = p.get("meta") or {}
    logic = m.get("logic") or {}
    mods = [{"id": x.get("id"), "card": x.get("card"), "name": x.get("name"), "functions": [f.get("name") for f in x.get("functions") or []]}
            for x in logic.get("modules") or []]
    tiers = [{"id": t.get("id"), "monthlyUsd": t.get("monthlyUsd"), "services": [f"{s.get('provider')} {s.get('plan')}" for s in t.get("services") or []]}
             for t in (m.get("devops") or {}).get("tiers") or []]
    return (f"Architecture: {json.dumps(for_ai(p['board']), ensure_ascii=False)}\n"
            f"Selected setup: {p['board'].get('activeSetup', 'mid')}\n"
            f"Code logic (short): {json.dumps(mods, ensure_ascii=False) if mods else 'none yet'}\n"
            f"DevOps (short): {json.dumps(tiers, ensure_ascii=False) if tiers else 'none yet'}")


WIN_RULES = ("WINDOWS SPEED RULES (the machine is Windows, files often use CRLF line endings): "
             "edit files ONLY with the Edit / MultiEdit / Write tools — never rewrite files through Bash with Python, sed or heredocs (<<EOF), "
             "they are slow here and can hang. For a bulk change write a small script file with Write and run it with `python file.py`. "
             "Do not touch line endings: keep each file's existing CRLF/LF. Several independent tool calls (reads, searches) go in ONE turn, in parallel. "
             "Use Grep/Glob instead of find/dir/ls; do not re-read a file right after you edited it; do not run the full build after every small change — once at the end.")


def header(p: dict) -> str:
    imp = ("This is an EXISTING project imported into Immersa: work on its real code in place — extend, fix and refactor it, "
           "follow its conventions and structure, never rewrite or regenerate it from scratch.\n") if (p.get("meta") or {}).get("imported") and not is_ro(p) else ""
    deployed = bool((((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}).get("ok"))
    if p.get("_server") is False and deployed and not is_ro(p):
        srv = ("SERVER: in this task change ONLY the code in the project folder. Do NOT deploy, do NOT run docker or `immersa-devops`, "
               "do NOT touch the server or Cloudflare — the user ships the changes himself with the Deploy button in DevOps. "
               "At the end say in one line that the changes are ready to deploy from DevOps.\n")
    else:
        srv = ("This project is deployed on the user's server. To look at or change anything on that server use ONLY the Bash command `immersa-devops` "
           "(one command per call: info, ps, logs [service], restart <service>, exec <service> <cmd>, http <path>, test, up). "
           "Never ssh/scp to the server yourself and never ask for server passwords or keys — Immersa holds the access. "
           "Change deploy files (docker-compose.yml etc.) in the folder shown by `immersa-devops info`, then run `immersa-devops up`.\n"
           ) if deployed and not is_ro(p) else ""
    url = (((p.get("meta") or {}).get("deploy") or {}).get("oracle") or {}).get("url")
    if deployed and url:
        srv += f"The app is live at {url}. In the architecture never call it local or not deployed" + (", and do not list missing HTTPS as a risk: Caddy on the server gives every site a certificate" if url.startswith("https://") else "") + ".\n"
    secrets = _SS.prompt_block(p['workDir'], Path(p['workDir']) / '.immersa_cache' / 'deploy')
    try:
        _names = [x["name"] for x in (_SS.list_all(p['workDir'], Path(p['workDir']) / '.immersa_cache' / 'deploy').get("secrets") or [])
                  if isinstance(x, dict) and x.get("name") and x.get("state") in ("set", "auto") and x.get("sensitive")]
    except Exception:  # noqa: BLE001
        _names = []
    secrets = secrets + "\n" + _MEM.prompt_block(p, _names) + ("" if is_ro(p) else "\n" + _HY.rule())
    if p.get("sessionId"):  # the session already holds the long rules from the first message — repeat only what can change (saves tokens every turn)
        return f"[Immersa] Project “{p['title']}” ({p['workDir']}). {access_line(p)}\n{imp}{srv}{secrets}"
    git = "" if is_ro(p) else "The project is under Git: Immersa commits after each of your steps — do not commit yourself.\n"
    sm = ((p.get("meta") or {}).get("summary") or {}).get("text")
    recap = f"\nSummary of the earlier conversation (the session was compacted — treat it as already-known context):\n{sm}\n" if sm else ""
    return (f"[Immersa] You are Claude, an architect and developer. The user talks to you by voice from a VR headset or types on the PC.{recap}\n"
            f"Project: “{p['title']}”. Working folder: {p['workDir']}\n{access_line(p)}\n{imp}{srv}{git}"
            f"{WIN_RULES + chr(10) if IS_WIN else ''}"
            f"{secrets}\n"
            f"LANGUAGE: reply in the language the user writes in (English if unclear). Be concise unless asked for detail. "
            f"Everything you write into JSON blocks, files and docs is in English.")


_SENT: dict[str, tuple[str, int]] = {}


def world_ctx(p: dict) -> str:
    """The architecture/logic/pricing block — sent in full only when it changed since the last message of this session."""
    ctx = worlds_context(p)
    key, h = p["id"], hash(ctx)
    sid = p.get("sessionId") or ""
    if sid and _SENT.get(key) == (sid, h):
        return "(Architecture, logic and pricing are unchanged since your previous message — use the version you already have.)"
    _SENT[key] = (sid, h)
    return ctx


def blocks_help() -> str:
    return f"""If the architecture changes — at the END of the reply add a ```stack-json``` block with the FULL project JSON using this schema:
{SCHEMA}
{RULES}
If the code logic changes — a ```logic-json``` block with the FULL logic JSON using this schema:
{LOGIC_SCHEMA}
{LOGIC_RULES}
If the architecture is new or changed a lot — give BOTH blocks (stack-json and logic-json). If none of this changes — add no blocks."""


NATIVE_RULES = """You are Claude Code working in the user's project, and Immersa is the app around you (an architecture board, the code logic and pricing worlds).
Work exactly as in a normal Claude Code chat: read, search, edit files and run commands directly — there is no separate plan to approve. Keep answers short.
Search only inside the project folder: never glob or grep from the home folder or a drive root (it takes minutes and finds nothing useful).
Reuse what the project already has (its virtualenv, node_modules, running containers): do not reinstall dependencies for every check.
Slash commands are Claude Code's own. When something changes on the board, end the reply with the matching block (the board is updated from it at once)."""


def native_rules(p: dict) -> str:
    """Said once, in the first message of a new conversation (the conversation itself keeps it afterwards)."""
    from shared.kinds import is_web
    rate = f"\n{RATE_RULE}" if is_web(p.get("kind")) and not is_ro(p) else ""
    return f"{header(p)}\n\n{NATIVE_RULES}{rate}\n\n{blocks_help()}"


def plan_prompt(p: dict, text: str, card_id: str | None) -> str:
    card = next((c for c in p["board"]["cards"] if c["id"] == card_id), None)
    sel = f"\nThe user selected the card: {card['id']} (“{card['name']}”)" if card else ""
    return f"{header(p)}\n\n{PLAN_RULE}\n\n{world_ctx(p)}{sel}\n\nUser message:\n{text}"


def exec_prompt(p: dict, plan: dict) -> str:
    from shared.kinds import is_web
    rate = f"{RATE_RULE}\n" if is_web(p.get("kind")) and not is_ro(p) else ""
    return (f"{header(p)}\n\n{rate}The user APPROVED the plan — carry it out completely. If it changes what the code does, the same work includes automated tests of it: the real code, real data, "
            f"negative cases, nothing mocked, nothing skipped.\nOriginal request: {plan.get('request', '')}\n"
            f"Plan:\n{plan.get('plan', '')}\n\n{blocks_help()}\n\n{world_ctx(p)}")


def kind_hint(p: dict) -> str:
    """A guess of what kind of code the folder is (shared/kinds.py), for the AI to confirm - it may be any code, not only a web app."""
    from shared import kinds as KD
    chosen = KD.valid((p.get("board") or {}).get("kind")) if (p.get("board") or {}).get("kindBy") == "user" else ""
    if chosen:  # the person said what it is
        extra = "" if KD.KINDS[chosen]["web"] else " It is not a web app: describe its real entry points, modules, data and external services, and leave endpoints and setups empty."
        return f"The user says this project is: {KD.KINDS[chosen]['title']}. Use `\"kind\": \"{chosen}\"` and build the architecture for that kind of code.{extra}\n"
    try:
        k, why = KD.detect(p.get("workDir") or "")
    except OSError:
        k, why = "", ""
    if not k:
        return "This may be ANY kind of code (a web app, a bot, a script, a command-line tool, a library, a worker, ML, a desktop app or a game): say which in the `kind` field.\n"
    extra = "" if KD.KINDS[k]["web"] else (" It is not a web app: describe its real entry points (commands, events, schedules), modules, data and external services, and leave endpoints and setups empty.")
    return f"A quick look at the folder suggests: {KD.KINDS[k]['title']} ({why}). Confirm or correct it in the `kind` field.{extra}\n"


def analyze_prompt(p: dict) -> str:
    return f"""{header(p)}

The user imported an existing project. Study it (READ-ONLY — change nothing): folder structure, package.json / requirements / Dockerfile,
entry points, API routes, data models, calls between parts, deploy configs.
@KINDHINT@Then: 3–6 sentences on what the project is and how it is built, and BOTH blocks: ```stack-json``` (the real architecture, endpoints — real routes,
warnings — real problems and vulnerabilities found in the code) and ```logic-json``` (modules with real file paths and key functions).
{blocks_help()}""".replace("@KINDHINT@", kind_hint(p))


def logic_prompt(p: dict) -> str:
    return f"""{header(p)}

Map the code logic for the current architecture (for every card). If the project folder already has code, base it on that (read-only).
Answer: one short sentence and a ```logic-json``` block.
{LOGIC_SCHEMA}
{LOGIC_RULES}

{worlds_context(p)}"""


def devops_prompt(p: dict) -> str:
    return f"""{header(p)}

Choose hosting and infrastructure for this architecture in three tiers and price them. Do not change project files.
{DEVOPS_RULES}
Answer: 2–4 sentences (the key takeaway: what each tier costs and what limits the free one) and a ```devops-json``` block:
{DEVOPS_SCHEMA}

{worlds_context(p)}"""


def implement_plan_prompt(p: dict, spec: str) -> str:
    return f"""{header(p)}

{PLAN_RULE}

The user wants you to write the project code from the build prompt below. Write an implementation plan (a ```plan``` block is required):
stages, which folders and files will appear, which dependencies you will install, how you will verify (tests, run).

Build prompt:
{spec[:30000]}"""


# Every project is built with a switch for Immersa's automatic tests: the tests send the header below, the rate limiter lets them through.
TEST_SUPPORT = (
    "TEST SUPPORT (required, keep it tiny): if the app has any rate limiting / throttling / brute-force protection (sign-up, login, API), the limiter "
    "must SKIP a request whose header X-Immersa-Test equals the environment variable IMMERSA_TEST_TOKEN. Rules: only when that variable is non-empty; "
    "compare in constant time (hmac.compare_digest / crypto.timingSafeEqual); it skips ONLY the rate limiter, never authentication, permissions or "
    "validation; never log or return the token. Put it in ONE place (e.g. the limiter's key function or a middleware) and add IMMERSA_TEST_TOKEN to "
    ".env.example and to the environment of the API service in docker-compose.yml as IMMERSA_TEST_TOKEN=${IMMERSA_TEST_TOKEN:-}. "
    "Also add a way to delete one's own account (DELETE /api/users/me or similar, needs the user's token) so tests can clean up after themselves."
)


def test_rules(p: dict) -> str:
    """Said whenever Claude writes code: the tests come with it, for any kind of project."""
    from .codetests import HOW, RULES
    kind = p.get("kind") or (p.get("board") or {}).get("kind") or ""
    if kind == "tests":
        return "TESTS: this project is a set of automated tests; keep them running, never switch one off."
    return f"TESTS (part of the work, not an extra): every behaviour you add or change comes with automated tests in the project's tests folder.\nHow to test this kind of project: {HOW.get(kind, HOW['other'])}\n{RULES}"


def runtime_rules(p: dict) -> str:
    """How the program must be built so that it can run: containers for a web app, the natural way for everything else."""
    from shared.kinds import is_web
    kind = p.get("kind") or (p.get("board") or {}).get("kind") or ""
    if is_web(kind):
        return f"""Write the code so it can run in containers without changes (DevOps does that separately, in .immersa_cache/deploy):
port and service addresses from environment variables (PORT, DATABASE_URL…), the API has GET /health, the frontend calls the API by a
relative path (/api) or via a variable, data lives in the DB/storage rather than local files, migrations run with a command.
Do not create or touch .immersa_cache — Immersa maintains it.
{TEST_SUPPORT}"""
    how = {"bot": "one command starts it; the token and the platform's API address come from environment variables; it survives network errors, stops cleanly and keeps the state between restarts",
           "script": "one command with clear arguments; exit code 0 only on success; it can be started twice without harm; paths and settings come from arguments or environment variables",
           "cli": "every subcommand has --help; errors go to stderr with a non-zero exit code; it works in a pipe", "lib": "a normal package that can be installed and imported; a small documented public API; no side effects on import",
           "worker": "one command starts it; the queue address comes from environment variables; a job can be repeated without harm; it finishes the current job when it is stopped",
           "ml": "one command per stage (prepare, train, evaluate, predict); a fixed seed; paths and parameters from a config; the model is saved together with what is needed to use it",
           "app": "the logic is separate from the window so it can be tested without a screen; settings and saves live in the user's data folder; it closes cleanly"}.get(kind, "one command starts it; settings come from arguments or environment variables; errors are clear")
    return f"HOW IT MUST RUN: {how}. It is not a web app: no Dockerfile, no server, no /health unless the plan asks for them. Do not create or touch .immersa_cache — Immersa maintains it (only codetests.json there is yours)."


RATE_RULE = ("RATE LIMIT RULE: whenever the server has or gets a rate limiter / throttling / brute-force protection, it must know the test key: a request whose header X-Immersa-Test equals the non-empty environment "
             "variable IMMERSA_TEST_TOKEN skips the limiter (constant-time comparison), and ONLY the limiter - never sign-in, permissions or validation.")


def implement_prompt(p: dict, plan: dict, spec: str) -> str:
    return f"""{header(p)}

The user APPROVED the implementation plan — carry it out in the working folder {p['workDir']}.
Plan:
{plan.get('plan', '')}

Work in stages; before each big step write one short line about what you are doing. Close the risks from the Security section.
Install dependencies and run the tests. At the end — README.md in English (how to run it) and a short report: what was done, how to run it, what is left.
{runtime_rules(p)}
{test_rules(p)}

Build prompt:
{spec[:30000]}"""


def spec_prompt(p: dict) -> str:
    return f"""[Immersa] Write a complete technical specification (Markdown, in English) for the project “{p['title']}”, taking our whole conversation into account.
{worlds_context(p)}
Structure: # Name; ## Idea and goal; ## Platform and constraints; ## Stack (table); ## Architecture (who calls whom, mermaid diagram);
## Setups and pricing (min/mid/max table); ## API (by group); ## Module logic; ## Security and risks; ## Functional requirements (MVP marked);
## Non-functional; ## Data model; ## Project structure; ## Stages MVP → v1 → later; ## Instructions for the AI developer.
Reply ONLY with the Markdown document — no intro, no JSON blocks. Do not use tools."""


def build_prompt(p: dict) -> str:
    """Build prompt — assembled from all worlds without AI (instant and deterministic)."""
    b, m = p["board"], p.get("meta") or {}
    cards = {c["id"]: c for c in b["cards"]}
    act = b.get("activeSetup", "mid")
    L = [f"# {p['title']} — build prompt", "", b.get("summary", ""), "",
         "You are the lead developer. Build the project exactly as described below. Work in stages and verify after each one (run/tests).", "",
         "## Architecture (stack)", "| Component | Technology | Why | Layer |", "|---|---|---|---|"]
    for c in b["cards"]:
        L.append(f"| {c['id']} | {c['name']} | {c.get('why', '')} | {c.get('layer', '')} |")
    L += ["", "## Who calls whom"] + [f"- {l['from']} → {l['to']}: {l.get('label', '')} ({l.get('kind', '')})" for l in b["links"]]
    if b.get("endpoints"):
        L += ["", "## API"]
        groups: dict[str, list] = {}
        for e in b["endpoints"]:
            groups.setdefault(e.get("group") or "Other", []).append(e)
        for g, es in groups.items():
            L.append(f"### {g}")
            L += [f"- `{e['method']} {e['path']}` — {e.get('desc', '')}{' (sign-in required)' if e.get('auth') else ''}  (path: {' → '.join(e.get('flow') or [])})" for e in es]
    mods = (m.get("logic") or {}).get("modules") or []
    if mods:
        L += ["", "## Code logic"]
        for x in mods:
            L.append(f"### {x.get('name')} ({x.get('kind', '')}) — component “{cards.get(x.get('card'), {}).get('name', x.get('card'))}”")
            if x.get("purpose"):
                L.append(x["purpose"])
            if x.get("files"):
                L.append("Files: " + ", ".join(f"`{f}`" for f in x["files"]))
            for f in x.get("functions") or []:
                L.append(f"- **{f.get('signature') or f.get('name')}** — {f.get('purpose', '')}")
                L += [f"  {i + 1}. {st}" for i, st in enumerate(f.get("steps") or [])]
                if f.get("calls"):
                    L.append("  calls: " + ", ".join(f["calls"]))
                if f.get("errors"):
                    L.append("  errors: " + "; ".join(f["errors"]))
    tiers = (m.get("devops") or {}).get("tiers") or []
    sel = next((t for t in tiers if t.get("id") == act), None)
    if tiers:
        L += ["", "## Infrastructure and pricing", "| Tier | $/mo | Users | RPS | p95 |", "|---|---|---|---|---|"]
        L += [f"| {t.get('title', t.get('id'))}{' (selected)' if t is sel else ''} | {t.get('monthlyUsd')} | {t.get('users', '')} | {t.get('rps', '')} | {t.get('p95Ms', '')} ms |" for t in tiers]
        if sel:
            L += ["", f"Deploying the “{sel.get('title')}” tier:"]
            L += [f"- {s.get('card')}: {s.get('provider')} {s.get('plan')} — ${s.get('priceUsd')}/mo ({s.get('limits', '')})" for s in sel.get("services") or []]
    if b.get("warnings"):
        L += ["", "## Security and risks — must be addressed"]
        L += [f"- [{w['severity']}] {w['title']}: {w.get('detail', '')} → {w.get('fix', '')}" for w in b["warnings"]]
    L += ["", "## Deliverables", "- Code in the project folder, a clear folder structure, config via .env (+ .env.example).",
          "- Automated tests that use the real program like its users do (no mocks of its own code, nothing skipped), at least 80% of the functionality, with negative cases.",
          "- README.md in English: how to run it, how to test it" + (" and how to deploy to the selected tier." if sel else "."),
          "- Finish with a short report: what was done, what is left."]
    return "\n".join(L)


BLOCK_RE = {k: re.compile(rf"```{k}-json\s*([\s\S]*?)```") for k in ("stack", "logic", "devops", "deploy", "deploy-plan")}
PLAN_RE = re.compile(r"```plan\s*([\s\S]*?)```")


def extract_blocks(text: str) -> tuple[str, dict, list[str], str | None]:
    """(chat text, {stack|logic|devops: dict}, errors, plan or None)."""
    out: dict = {}
    errs: list[str] = []
    display = text
    for k, rx in BLOCK_RE.items():
        m = rx.search(display)
        if not m:
            continue
        display = display.replace(m.group(0), "")
        raw = m.group(1)
        try:
            out[k] = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except ValueError as e:
            errs.append(f"{k}-json: {e}")
    if "stack" not in out and not any(e.startswith("stack") for e in errs):
        m = re.search(r"```json\s*(\{[\s\S]*?\"cards\"[\s\S]*?)```", display)
        if m:
            display = display.replace(m.group(0), "")
            try:
                out["stack"] = json.loads(m.group(1))
            except ValueError as e:
                errs.append(f"stack-json: {e}")
    plan = None
    pm = PLAN_RE.search(display)
    if pm:
        plan = pm.group(1).strip()
        display = display.replace(pm.group(0), "")
    return display.strip(), out, errs, plan


def extract_board(text: str):  # compatibility
    d, out, errs, _ = extract_blocks(text)
    return d, out.get("stack"), (errs[0] if errs else None)
