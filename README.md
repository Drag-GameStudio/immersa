<p align="center"><img src="web-src/logo.svg" width="72" alt="Immersa logo"></p>

# Immersa

**Vibe coding you actually understand.**

Say or type an idea. AI agents turn it into an architecture you can see and edit, write the code with **Claude Code**, and deploy it to your own server, while you stay in control of every step. Works on the PC and in a VR headset (Meta Quest, WebXR).

**Website:** https://drag-gamestudio.github.io/immersa/  ·  **Source:** https://github.com/Drag-GameStudio/immersa

> Version 1.1.0 · Windows 10/11 · Python 3.10+ · Claude Code (your Claude subscription, no API key)

![How Immersa works: idea → architecture → approved plan → live deploy](docs/demo.gif)

*The workflow in four steps (illustration).*

---

## Why

AI can write a whole app from one prompt, but you end up with code you don't understand: you can't tell what calls what, what changed, or what is safe to touch. The same happens when you open someone else's project.

Immersa keeps the speed of vibe coding and adds understanding and control:

- **See the system, not just files.** Components appear as linked cards: which service calls which, a map of backend requests, and the logic of every module.
- **Nothing happens behind your back.** Every change goes through a plan you approve. The chat only changes code. The server is touched only when you ask for it or press **Deploy**.
- **Every step is a version.** Each project is a Git repository with automatic commits, history, diffs and one-click restore.
- **The architecture follows the code.** Every saved version is compared with the previous one, and what changed in the code (technologies, endpoints, files, functions, known risks) changes in the architecture, in the same commit. Commits made in an IDE, pulls and branch switches are followed too. It is plain code: no AI, no tokens, and your own texts, cards and positions stay. The switch and *Sync now* are in Code → Versions.
- **Understand anyone's code fast.** Import an existing folder (read-only if you like): Immersa maps its services, links and logic.
- **No leftovers, ever.** After each task a script looks for rudiments, an AI pass reviews them, and the real ones go to a trash you can restore from.

- **Look inside a finished program.** Choose the folder of a compiled program (.exe, .dll, .jar, .apk): Immersa restores its architecture, logic and a readable copy of its code. The program is only read, never started.
- **Change it.** Say in the chat what should be different: Claude changes the code, Immersa builds and checks a changed copy. The original stays as it is.

## Features

The work is split into four "worlds" that follow the workflow:

1. **Architecture.** Components and connections, three setups (small / medium / large) with a load simulation, request map, risks.
2. **Logic.** Every component broken into modules, functions and step-by-step algorithms.
3. **Code.** The file tree, imports, routes and API calls. Claude writes the code after you approve a plan.
4. **DevOps.** Pricing for three tiers and one-click deploy, with four tabs:
   - **Deploy.** Build and run in Docker on this PC, or on your own Linux server added by IP and login. Live links to the frontend and backend.
   - **Secrets.** API keys are kept only on this PC. Claude sees just their names, and Git refuses any commit that contains a secret value.
     The domain is here too: an automatic HTTPS address (`<project>.<ip>.sslip.io`) through a shared Caddy, or your own.
   - **Containers.** State, logs, restart, and the data of the app (database and files).
   - **Tests.** Scenarios against the running app, the coverage map, and the load test.

   The rest works by itself: leftovers are tidied up after every task (see below), and the project memory with decisions, accounts and deploy facts is written during the work (open it in Settings).

**Coverage map.** Every time the tests change, the Tests tab and the chat show the coverage before and after: what is newly covered, what was covered before, what was lost and what has no test yet.

**Rate limits.** When the server limits requests, Claude adds a secret test key to the limiter before he writes the tests. Without the key everybody is limited as before, and the key never opens the sign-in.

Voice input uses Gemini speech-to-text (optional, free key).

## How it works

```
 Headset / PC ──http :8080 / https :8443──► gateway  (PIN, UI, API, live event stream)
                                               │ 127.0.0.1 + internal token
          ┌──────────────┬─────────────────────┼───────────────┐
      projects :8101   agent :8102          vcs :8103      speech :8104
      SQLite, project  Claude Code agents,  Git versions,  speech ↔ text
      data, code map   DevOps, tests,       history,       (Gemini)
                       hygiene              restore
```

- **gateway** is the only service reachable from the network. It checks the PIN, serves the UI, proxies `/api/*` and relays service events to clients in real time.
- **projects** stores projects, chats and settings in `data/vrsb.db`, mirrored into each project's `.immersa_cache/`.
- **agent** runs Claude Code (`claude -p --output-format stream-json`) and streams every step. It does planning, coding, DevOps and tests.
- **vcs** handles Git: an automatic commit after each Claude step, history, diffs and restore.
- **speech** handles speech-to-text and text-to-speech.

`launcher.py` starts the five FastAPI services, restarts any that crash, and can restart them on request without closing the window.

### Agent design

- **Script first, AI at the decision points.** Detection, checks and bookkeeping are plain code. The model is called only to plan, write code or judge, and judging passes run without tools on a lighter model to save tokens.
- **Hard boundaries.** A server guard blocks server-changing actions unless the user asked for them. On the server, Claude can act only through the `immersa-devops` command (`tools/`), which allows only safe operations on the current project.
- **Token economy without losing quality.**
  - Each approved plan is sized (plain code first, a tiny Haiku call only when unclear). Small and medium plans run on Sonnet; big, risky or unclear ones go to the strongest model, and **Run with strongest model** forces it.
  - The thinking budget follows the task size, and big tasks are never capped.
  - Before a task, Immersa picks the files that most likely matter from the code map and the Logic world, so Claude opens them directly instead of searching the project.
  - Long chats are compacted into a detailed handoff summary at 80k tokens.
  - A meter in the chat shows the tokens spent today.
- **Structured outputs.** Plans and verdicts come back as JSON blocks that are validated before they are applied.
- **Hygiene in three layers.**
  1. Every coding prompt tells Claude to remove what it replaces and leave no temp or backup files.
  2. After each task, a script finds leftovers: temp and backup files, empty folders, unused secrets, Dockerfiles of removed services, and old settings.
  3. A short AI review marks each finding as a real leftover or as kept on purpose.

  Immersa's own leftovers are removed. Real leftovers in your project are moved to `.immersa_cache/trash` and kept there for 30 days; the chat says what was moved and has a **Restore** button. Saved secrets are never removed: the Secrets tab only says that nothing uses them.

## Install

**One click:** download [`immersa-setup.bat`](docs/immersa-setup.bat) (also on the website) and double-click it. It installs Git, downloads Immersa to `%USERPROFILE%\Immersa`, runs the installer below, adds a desktop shortcut and starts Immersa. In PowerShell the same thing is:

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/Drag-GameStudio/immersa/main/docs/setup.ps1 | iex"
```

**By hand:**

1. Download or clone this repository.
2. Run **`install.bat`** once and click **Yes** in the Windows admin prompt. It installs only what is missing:
   - Python 3.12, Git, Node.js LTS (through winget, or signed installers downloaded directly when winget is missing)
   - Docker Desktop with WSL 2, OpenSSH client
   - Claude Code
   - the Python packages
   - a firewall rule for the headset (ports 8080 and 8443)

   Restart the PC if it asks (after WSL / Docker were installed).
3. Sign in to Claude Code once: a window opens by itself, so sign in with your Claude account there.
   Docker needs **no** sign-in: when Docker Desktop opens the first time, accept the terms and press **Skip**.

Everything Immersa needs for Python goes into a private environment, the `.venv` folder inside the Immersa folder. Nothing is installed into your system Python.

## Uninstall

Run **`uninstall.bat`** in the Immersa folder and type `YES`. It removes Immersa (program, `.venv`, chats, saved keys, desktop shortcut, firewall rule) and **only the programs the Immersa installer added** (it keeps a record in `.immersa-install.json`). Python, Git, Node.js, Docker or Claude Code that were already on your PC before Immersa are not touched. Your projects folder and your servers are never deleted.

## Run

Run **`start.bat`**. It:
- starts Docker Desktop and waits for it
- checks that Claude Code is installed and signed in
- updates the Python packages if `requirements.txt` changed
- starts all services and opens **http://localhost:8080/pc**

Keep the window open. If Immersa is not installed yet, it runs the installer first.

- **PC:** http://localhost:8080/pc. Use ⚙ to choose the projects folder.
- **Headset:** `http://<PC IP>:8080` plus the PIN shown in the window. Do this once in the headset browser: `chrome://flags` → "Insecure origins treated as secure" → add this address → Enabled.
- **Restart without closing the window:** create `data/restart.request` containing service names (for example `agent gateway`) or `all`.

### Any code, not only web apps

Immersa works on any code: a web app, a bot, a script, a command-line tool, a library, a worker, an ML project, a desktop app or a game. Each project has a **kind** (the chip in the top bar). It is guessed from the folder (`shared/kinds.py`), the AI confirms it when it builds the architecture, and you can change it by hand; a hand-picked kind is never overwritten.

- Every kind gets **Architecture** (the real parts by role: entry points, core logic, modules, data, external services, config, output), **Logic** (how the parts call each other) and **Code** (files and imports, for most languages).
- The parts that only make sense for a web app (DevOps, Servers, Optimize, the request map, hosting plans and load tests) are shown for web apps, and for projects whose kind is not known yet. A bot, a script or a library does not see them.
- A project of kind **Autotests** also gets a fourth tab, **Test run**: every test (pytest, unittest, Playwright, Cypress, Jest, Vitest) with the exact chain of calls it makes: test, fixture, step, page, component, then the outside world (a browser, a database driver, an API). Pick a test to see its call tree, press *Play* to watch the call travel along it, or *Play all*. It also shows which functions no test reaches. What every test shares (browser launch, the database connection and context, the login: autouse and session fixtures, `conftest` hooks) is pulled out into one dashed **Prestart** node in front of each test instead of being repeated inside every call tree. The tab has three views, switched with **Graph / Steps / List**: the detailed graph (one node per function); **Steps**, the test as a plain chain of what it does in the system, one step after another, named so that it is clear at once what happens ("Go to page «/accounts»", "Find textbox «Account»", "Type «2600» into textbox «Account»", "Click button «Search»", "Check text «Found»"); the test is split into groups: the main group **Test** holds the steps of the test body as nodes ("Open page «/login» in browser", "Fill textbox «Account» with ‹num›", "Click button «Submit»"; a step made of several actions is named after its function and summarised as "Open → Fill ×2 → Click", and a step that is too big is opened up into its own substeps), **Before the test** holds the Prestart and the fixtures, the plumbing (reading data, logging, helper calls) is not shown at all, only the active steps; the setup group is folded at first and the test starts where the work with the product starts (connections and preparation before the first real action are moved into the setup); every group can be folded and unfolded (or all at once), a big step can be opened (the arrow on the node, a double click, or *Open inside*): its substeps become the nodes, with a path at the top ("Test › Login") and *Up* to go back; the play button on a node (or *From selected step*) runs the test from that step, the steps before it counting as done; a click on a node lists what happens inside it with the file and line of every action (the Graph is cut at 70 nodes, this view walks the whole test); the plumbing (reading data, logging, helper calls) is collected into one dashed **Configuration** node ("Click «Save»", "Type into «#name»", "Open «/accounts»", with no jumps into other blocks), where a click on a step shows in the side panel where it is written (file, line, function), the line of code, where it goes (a file or an outside system) and the chain of calls the test takes to get there; and **List**, the same steps as plain lines. The Play animation works in all of them. Only tests of the product are shown by default: a test counts as a product test when it reaches a browser, a service (HTTP, SOAP, gRPC) or a database; a test that only checks the test program's own helpers (for example with a mock instead of a browser, or in a `unit/` folder) is hidden behind a checkbox, and you can move a whole file between the two groups. Nothing is executed: the chains are read from the code (`services/projects/testmap.py`). Python is followed through classes, fixtures and the objects that helpers return; JavaScript / TypeScript tests show the files and functions they use (one level). The tests are read again by themselves when a file of the project changes (when you open the tab or come back to the window), and the header shows when they were last read; *Rescan* forces it.
- Every kind that is not a web app has a **Tests** tab. *Run tests* runs the project's own tests on this PC without Claude and without tokens: Python (pytest, unittest), JavaScript / TypeScript (node:test, Jest, Vitest, Mocha, Playwright, Cypress), Go, Rust, Java / Kotlin (Maven, Gradle), .NET, PHP, Ruby, Dart / Flutter. For anything else (CMake, Godot, Unity, Lua...) the file `.immersa_cache/codetests.json` says which command to run. *Write tests with Claude* lets Claude write them and sends him back until every test passes, nothing is skipped and at least 80% of the code is covered; each kind has its own way of testing like in production (a bot gets real updates, a script is started as a process, a library is used through its public API...).

The version is shown next to the logo. When a newer version is tagged on GitHub, an **Update available** button appears there and opens the release page.

API docs of each service: `http://127.0.0.1:<port>/docs` (this PC only).

## Settings

**Keys** (⚙ → Keys): paste API keys here; they are saved to `.env` on this PC and work right away, without a restart. Today this is only the free Google Gemini key for voice. Everything else works without it, and pressing the mic without a key opens this tab by itself.

Other settings live in `.env` (copied from `.env.example` on the first install):

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEY` | Voice input only (free key: https://aistudio.google.com/apikey) |
| `CLAUDE_FULL_ACCESS` | `1`: Claude may work across the whole computer (the network is PIN-protected) |
| `CLAUDE_MODEL_FAST` / `CLAUDE_MODEL_LIGHT` / `CLAUDE_MODEL_SMART` | Models for routine work, cheap checks and hard tasks (default `sonnet` / `haiku` / Claude Code default) |
| `CLAUDE_EXTRA_ARGS` | Extra arguments for the `claude` command |
| `HTTP_PORT` / `PORT` | HTTP (8080) and HTTPS (8443) ports |

## Build the UI from source

The built UI is already in `web/`. To change it, run:

```
cd web-src
npm install
npm run build      # → ../web/app
```

## Saved tests and settings backup

- **DevOps → Tests.** Claude writes HTTP scenario tests for the running site **once** (sign-up, sign-in, protected pages, bad input) and saves them in the project (`.immersa_cache/deploy/tests.json`). After that the **Run tests** button runs them in seconds, without Claude and without tokens, and shows every scenario with its result. *Rewrite with Claude* replaces them when the site changes.
  - **The tests are measured, not trusted.** An endpoint counts as covered only when a test sends it a request that must succeed; at least **80%** of the app's functions must be covered. Tests that prove nothing (no steps, "200 or 404", a mock, switched off, data nobody removes) are listed. While something is wrong, Claude is sent back to fix it (*Raise quality with Claude* does the same by hand).
  - **Nothing is skipped.** On this PC every test runs. On the real site a test that would leave data behind is not run and is shown as a problem, never as passed.
  - **Like in production.** The tests use the built containers, the real database and the real sign-in; a debug mode, a development server or switched-on mocks in the tested stack are reported.
- **Settings → Backup.** *Export* saves the projects folder, the list of projects, your servers and interface preferences to one JSON file in your Downloads folder; *Import* restores them on a new PC or after reinstalling Windows (projects come back from their own `.immersa_cache`). API keys and the SSH keys to your servers are included only if you tick *Include keys*; passwords are never stored.

## GitHub

Code → **Versions** has a GitHub card for every project: *Publish* creates a repository (private by default) and pushes every version, *Connect* links an existing one, then *Push*, *Pull* and *Pull request*; it shows what is not pushed or pulled yet, open pull requests and the state of GitHub Actions. *Push every saved version by itself* does it after each step. *Import → Download from GitHub* clones a repository and opens it as a project.

- Sign-in: a token in **Settings → Keys** (fine-grained: *Contents* and *Pull requests* read and write, plus *Administration* to create repositories), or the GitHub CLI if you are signed in there. The token stays on this PC, is given to Git only for the moment of the push and never appears in addresses, logs or messages; other programs that Immersa starts do not get it.
- Nothing is ever force-pushed. When both sides changed, a normal merge is made; if the same lines changed, nothing is touched and you are told which files.
- The project's versions include `.immersa_cache` with your chat with Claude, so pushing to a **public** repository asks first.

## Documentation and tests

- [Architecture](docs/ARCHITECTURE.md): services, agent design, safety boundaries, deployment.
- [Benchmark](docs/BENCHMARK.md): the instant (no-AI) project scan measured on real open-source projects (under 160 ms; route counts match `grep`).
- Tests: `pip install -r requirements-dev.txt`, then `python -m unittest discover tests -v` (Node.js is needed too). Benchmark: `python tools/bench_scan.py <folder>`.

## Project structure

```
launcher.py          starts and watches the services
install.bat/.ps1     one-time installer
uninstall.bat/.ps1   removes Immersa and only what the installer added
start.bat/.ps1       starter
services/
  gateway/           network entry, PIN, UI, API proxy, event stream
  projects/          projects, chats, settings (SQLite), code map
  agent/             Claude Code runner, prompts, planning, DevOps, deploy, tests and coverage, hygiene, memory
  vcs/               Git versions
  speech/            speech ↔ text
shared/              config and helpers used by all services
tools/               immersa-devops (deploy operations) and immersa-re (looks inside a compiled program), the commands Claude uses; bench_scan.py
tests/               unit tests of the project scanner
web-src/             UI source (React, Three.js / WebXR)
web/                 built UI served by the gateway
docs/                website (static, host it anywhere), one-click setup, images for this README
```

## Where your data lives (never committed)

- `data/vrsb.db`: projects, chats and settings. `data/oracle/`: server state and SSH key. `data/memory/`: memory of read-only projects.
- Your projects folder (⚙) holds your code, plus a `.immersa_cache/` folder in every project with the architecture, logic, plan, chat, memory and `deploy/` (Dockerfiles, compose, `.env`, tests, `DEVOPS.md`). Importing a folder that already has `.immersa_cache/` restores everything without re-analysis.
- `logs/`: service logs and Claude runs.

The internal prefix `vrsb` (database name, server containers `vrsb-edge`, `vrsb-pg`, `VRSB_PORT`) is kept on purpose, so servers deployed with earlier versions keep working.

## Security notes

- Only the gateway listens on the network, and it is protected by a PIN. Internal services accept only local calls with an internal token.
- Secrets never go into Git or the chat history. A key pasted into the chat is cut out before it is saved or shown to Claude.
- Deploy goes over SSH to a server you own. Immersa does not use any cloud account of its own.

## License

MIT. See [LICENSE](LICENSE).

## Windows installer (.exe)

Branch `exe`: Immersa as a normal Windows program - one `Immersa-Setup.exe`, no Python or git needed to run it.

- Install: run `Immersa-Setup.exe`. It installs to `Program Files\Immersa`, adds Start menu / desktop shortcuts and (optional checkbox) the requirements: Git, Node.js, Docker Desktop, SSH client, Claude Code, firewall rule.
- Your data (chats, keys, settings) lives in `%LOCALAPPDATA%\Immersa`, so an update never touches it.
- **Updating needs no installer.** The version badge next to the logo offers **Update now**: the program downloads the new files (about 0.5 MB), checks them with its own self-test, switches to them and restarts its services. Only an update that changes the program itself (a new Python library) comes as an installer, and the program picks the right way by itself. If an update ever misbehaves: `Immersa.exe --reset-update` goes back to the version built into the program.
- Uninstall: Windows Settings > Apps. It asks whether to delete your data too; it removes only what the installer added; your projects are never deleted.
- Build (automatic): every push to `main` or `exe` builds it on GitHub Actions (`.github/workflows/build-exe.yml`, tested by starting the built exe). A push to `main` also refreshes the release `latest`, which the site's Download button points to; a `v*` tag makes a named release. Locally: `powershell -File packaging\build.ps1` (needs Python 3.10+ and Inno Setup 6).

### Versions and releases

The version number lives in **one file: `VERSION`** in the repository root (the exe's properties, the installer, the app and CI all read it; `tools/release.py` also refreshes the number printed in this README and on the website).

```
python tools/release.py patch --push      # 1.0.0 -> 1.0.1   (minor: 1.1.0, major: 2.0.0, or an exact number like 1.4.2)
```

That changes `VERSION`, commits, tags `v1.0.1` and pushes. GitHub then builds `Immersa-Setup.exe` and `Immersa-update.zip`, and every installed Immersa offers the update by itself. Every push to `main` also publishes a build under the release `latest`; the tag must match `VERSION` or the build stops with a hint.

### Windows warnings (SmartScreen / antivirus)
Unsigned programs from a new publisher always show "Windows protected your PC". What the build already does to look less suspicious: onedir (not a self-extracting single file), no UPX packing, file version info and an icon, installer without an admin prompt. The warning itself disappears only with a code-signing certificate: free for open source via SignPath Foundation (signpath.org), or Azure Trusted Signing. If Defender flags a build by mistake, send it to https://www.microsoft.com/wdsi/filesubmission (false positive).

### Three ways to get it (site)
- **.exe** (`Immersa-Setup.exe`): installer, Immersa opens in its own window (no console).
- **Portable .zip** (`Immersa-Portable.zip`): unzip and run; `Immersa.exe` = window, `Immersa-cli.exe` = server in a console.
- **.bat** (`immersa-setup.bat`): downloads the source and installs the dependencies.
The two files are built on every push to `main` and attached to the release `latest`.
