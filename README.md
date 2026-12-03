# Immersa

Say or type an idea → **Claude Code** (on your subscription, no API key) designs the system → you explore it in VR (Quest 2) or on the PC → Claude writes the code → Immersa deploys it in containers (on this PC or a free Oracle Cloud VM) and tests it.

The four worlds follow the workflow:

1. **Architecture** — components, connections, three setups with a load simulation, request map, risks.
2. **Logic** — every component broken into modules, functions and step-by-step algorithms.
3. **Code** — the full file tree, imports, routes and API calls; Claude writes the code after you approve a plan.
4. **DevOps** — pricing for three tiers, one-click deploy (this PC or Oracle Cloud), live servers map, tests with a live progress view.

Every change goes through a plan you approve first. Each project is a Git repository with history and one-click restore.

## Services
```
 Headset / PC ──http :8080 / https :8443──► gateway  (PIN, frontend, API, SSE event bus)
                                               │ 127.0.0.1 + internal token
          ┌──────────────┬─────────────────────┼───────────────┐
      projects :8101   agent :8102          vcs :8103      speech :8104
      SQLite + project Claude Code CLI,     Git: versions, speech ↔ text
      .immersa_cache   DevOps, tests        history,       (Gemini)
                                            restore
```
- **gateway** — the only service reachable from the network. Checks the PIN, serves the VR/PC UI, proxies `/api/*`, relays service events to clients in real time.
- **projects** — projects, chats and settings in `data/vrsb.db`, mirrored into each project's `.immersa_cache`.
- **agent** — runs `claude -p --output-format stream-json`, keeps the session, streams every step; DevOps (Docker, Oracle Cloud, Cloudflare tunnel) and tests.
- **vcs** — Git: autocommit after each Claude step, history, diffs, restore.
- **speech** — speech-to-text and text-to-speech.

API docs for each service: `http://127.0.0.1:<port>/docs` (this PC only).

## Run
`start.bat` finds Python 3.10+, creates `.venv`, installs dependencies and starts `launcher.py`, which brings the services up, restarts crashed ones and writes `logs/services.log`. Keep the window open.

- PC: http://localhost:8080/pc  (⚙ — choose the projects folder)
- Headset: `http://<PC IP>:8080` + the PIN from the window (once: `chrome://flags` → “Insecure origins treated as secure” → this address → Enabled).
- Restart without closing the window: create `data/restart.request` containing service names or `all`.

## Settings (.env)
`GEMINI_API_KEY` — voice only; `CLAUDE_FULL_ACCESS=1` — Claude may work across the whole computer (the network is PIN-protected); `CLAUDE_MODEL_FAST` (default `sonnet`), `CLAUDE_MODEL_SMART`, `CLAUDE_EXTRA_ARGS` — optional; `ORACLE_REGION` — Oracle sign-in region.

## Where things live
- `data/vrsb.db` — projects, chats, settings; `data/oracle/` — your Oracle VM state and SSH key; `data/bin/` — downloaded cloudflared.
- Projects folder (⚙) — your code plus, in every project, **`.immersa_cache/`**: `project.json` (architecture, logic, pricing, plan), `chat.json`, `BUILD_PROMPT.md`, `architecture.json`, and `deploy/` (Dockerfiles, compose, `.env`, `tests.json`, `DEVOPS.md`). Importing a folder that already has `.immersa_cache` restores everything without re-analysis.
- `tools/immersa-devops` — the command Claude uses to deploy, inspect and test (only safe operations on the current project).
- `logs/` — service logs and Claude runs.
