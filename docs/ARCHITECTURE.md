# Immersa architecture

Immersa turns an idea (spoken in VR, or typed on a PC) or an existing project folder into a running, hosted application. This page explains how it is built and why. The short version is in the [README](../README.md#how-it-works).

## 1. Process layout

```
 Headset / PC browser / desktop window
        │  http :8080 · https :8443 (PIN)
        ▼
   gateway ──────────── UI (web/), /api/* proxy, live event stream (SSE/WebSocket)
        │  127.0.0.1 + internal token
   ┌────┴─────────┬───────────────┬──────────────┐
 projects      agent            vcs           speech
 :8101         :8102            :8103         :8104
 SQLite,       Claude Code      Git: commit   speech ↔ text
 code map      runner, DevOps,  per step,
               deploy, tests,   history,
               hygiene, memory  restore,
                               GitHub, sync
```

| Service | Responsibility | State |
|---|---|---|
| gateway | The only network-facing service. PIN check, serves the UI, proxies `/api/*`, relays events | none |
| projects | Projects, chats, settings; the **code map** (files, imports, routes, API calls) | `data/vrsb.db`, mirrored to `<project>/.immersa_cache/` |
| agent | Runs Claude Code, plans, codes, deploys, tests, cleans up | per-project memory |
| vcs | One Git commit after every agent step; history, diffs, restore | the project's own Git repo |
| speech | Speech-to-text and text-to-speech | none |

`launcher.py` starts all five FastAPI services, restarts any that crash, and can restart them on request without closing the window.

**Why separate services?** A crash or a long agent run must not freeze the UI; services bind to `127.0.0.1` only; each can be replaced or scaled on its own. The cost is one more hop through the gateway, which is cheap on localhost.

## 2. Two clients, one backend

The PC UI (React, built with esbuild) and the VR UI (Three.js / WebXR) talk to the same gateway and see the same projects. Everything the agent does is streamed as events, so both clients show the same live progress. Sources are in `web-src/`; the built UI in `web/` is served by the gateway.

## 3. From project to understanding: the instant scan

Importing a project runs two plain-code steps (no AI, no network, no tokens):

1. `services/projects/codemap.py` walks the folder and builds the code map: files, languages, imports between files, HTTP routes (FastAPI, Flask, Express, Django, Next.js file routes) and API calls made by front ends. Calls and routes are matched, so a button in the UI can be linked to the endpoint it calls.
2. `services/agent/scripted.py` reads the code map and dependency files and produces the architecture view: technologies and the links between them, endpoints, code modules, and **risk findings** (debug mode on, hard-coded secret, open CORS, no health endpoint, …).

This takes milliseconds to a fraction of a second ([measurements](BENCHMARK.md)), so the user sees a map of an unknown project immediately and the AI is spent only where judgement is needed.

### A program without its source code

`services/agent/rev` builds the same view from a compiled program. The script does the measurable work, Claude only explains it:

1. `scan.py` lists the files and tells the program's own code from known libraries.
2. The program is read with free tools: ILSpy (C#), jadx (Java, Android), Rizin and Ghidra (machine code). PyInstaller and Electron archives are opened by our own readers in `unpack.py`.
3. `native.py` groups functions into parts by symbols, source paths left in messages, system calls and who calls whom.
4. `build.py` writes the board, the logic, `REPORT.md` and readable code in `recovered/`. This result is complete without AI.
5. Claude gets a brief and the read-only command `immersa-re`, names the parts and corrects the picture. If his answer is worse than the script's result, the script's result stays.

**Changes** (`rev/change.py`). Decompiled code rarely compiles as a whole, so the program is not recompiled as a whole. A changed file is compared with the restored one member by member, all unchanged bodies are cut out, the rest is compiled against the original file, and only the changed members are moved into it:

| Program | How |
|---|---|
| C# | `helpers/NetPatch.cs`: Roslyn compiles, Mono.Cecil moves the members; texts of `.resx` files too |
| Java | `helpers/JavaPatch.java`: javac and the class file API of the JDK |
| Python | `helpers/py_patch.py`, run by the Python version of the program: the function is replaced inside its module |
| Electron | `pack.py` writes the archive again, with its checksums |
| Android | Apktool with smali and resources; only changed files are taken; signed with a key of this PC |
| Machine code | `machine.py`: texts, bytes, and functions written anew in C (compiled by Zig, put into a new section) |

After every build the result is read back: any other method, file or byte that differs stops the build. The restored text of a changed method is compiled as well and compared with the original, which shows mistakes of the decompiler. A failed build leaves the last good copy. Claude can write only in `changes/`; the user starts the changed program himself. `tests/real_changes.py` builds programs, changes and runs them on Windows and Linux.

The program is never started or changed. Keys and passwords found in its texts are hidden. The rules given to Claude forbid bypassing licence checks and copy protection. The tools are downloaded from their official releases with fixed versions and SHA-256 checksums (`tools.py`): Rizin (LGPL), Ghidra and jadx (Apache 2.0), ILSpy and the .NET runtime (MIT), Eclipse Temurin (GPL with the Classpath Exception). They are separate programs in `data/re-tools`, not part of this repository.

## 4. The agent

- **Script first, AI at the decision points.** Detection, checks and bookkeeping are code. The model plans, writes code or judges.
- **Claude Code as the engine.** The agent service runs `claude -p --output-format stream-json` and streams each step to the UI.
- **Model routing.** Each approved plan is sized by code first (a tiny Haiku call only if unclear). Small and medium plans run on Sonnet, big or risky ones on the strongest model; the thinking budget follows the size. The user can choose any Claude model for all work or for each role (`shared/models.py`).
- **Context economy.** Before a task, files that probably matter are picked from the code map, so Claude opens them directly instead of searching. Long chats are compacted into a handoff summary at 80k tokens.
- **Structured outputs.** Plans and verdicts are JSON blocks, validated before they are applied.
- **Automatic versions.** `vcs` commits after every step, so any step can be undone.

## 5. Tests that can be trusted

Two engines, one rule: the code measures the tests, it does not believe them.

| | Web apps | Every other kind |
|---|---|---|
| Tests | HTTP scenarios in `.immersa_cache/deploy/tests.json`, run against the real containers | the project's own tests (pytest, Jest, go test, cargo, JUnit, xUnit…), or any command from `codetests.json` |
| Runner | `services/agent/devtool.py` | `services/agent/codetests.py` |
| Coverage | endpoints that a test calls with success (`quality.py`) | lines executed, child processes included |
| Gate | 80%, no test that proves nothing, a stack like production | 80%, no skipped test, no test that proves nothing |

A skipped test counts as failed. While the gate is not passed, Claude gets the exact list and repairs it, a limited number of rounds; a round that changes nothing ends the loop.

## 6. Versions, architecture and GitHub

- `services/vcs/archsync.py`: every version is compared with the one the architecture was last synced with. Two scans of the code are compared and only the difference is applied, so the user's own cards, texts and positions stay. The result is committed together with the code. Commits made outside Immersa are followed every 15 seconds, read-only for the repository. The sync state lives in `data/archsync/`.
- `services/vcs/github.py`: publish, push, pull, pull requests, clone. The token is given to Git through the environment of that one process. No force push, no rewritten history.

## 7. Safety boundaries

| Boundary | How it is enforced |
|---|---|
| Network | Only the gateway listens on the LAN, behind a PIN; other services are on 127.0.0.1 and need an internal token |
| Servers | A guard blocks server-changing actions unless the user asked for them. On a server Claude acts only through the `immersa-devops` command (`tools/`), which allows a fixed set of operations |
| Secrets | Kept in a per-project store, never committed (`.gitignore`), excluded from the cache mirror; the unused-secret check flags leftovers |
| User files | Cleanup never deletes anything in the user's project: leftovers are moved to `.immersa_cache/trash`, stay there for 30 days and come back with one click. Secrets are never touched |

## 8. Deployment and DevOps

The user adds a server (IP and login). Immersa checks it, sets it up (Docker and a reverse proxy), builds the project's containers, deploys, attaches a domain and shows the running containers and logs. Updates redeploy the changed services. A load test is part of the same flow, and a hygiene pass runs by itself after every task. In VR the same data is a curved "DevOps wall".

## 9. Install and packaging

`install.bat` runs `install.ps1`, which installs only what is missing (Python, Git, Node.js, Docker Desktop with WSL 2, OpenSSH, Claude Code). It prefers winget and falls back to downloading signed installers directly, so it also works on machines without winget. A record of what it installed (`.immersa-install.json`) lets `uninstall.ps1` remove only those things. Python dependencies live in a private `.venv`.

## 10. Known limits

- The instant scan is heuristic: it reads dependency files and common framework patterns, not every framework. Unknown frameworks produce fewer cards and routes, never a crash.
- Deploying needs the user's own server (or the local Docker engine); Immersa does not host applications itself.
- Coverage of a language is measured only when its coverage tool is installed (Rust needs `cargo-llvm-cov`, Java the JaCoCo plugin…); without it the gate says “not measured” and does not pass.
- Code generation quality is bounded by Claude Code and the plan the user approves.
