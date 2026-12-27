# Changelog

## Unreleased

**VR looks like the PC app**
- The same colours, font and brackets as on the PC. The stars, glow, rings and the old name are gone from the headset.
- Links leave a card at its side and pass behind other cards, so they no longer cross the text. The arrow touches the card it points at.
- Card names take two lines instead of being cut, and the number of risks is written on the card.
- The buttons of a section are in the main panel in front of you; the separate menu on the side is gone. Windows no longer cover each other.
- While a request runs, the cards it does not touch are dimmed and only the current step is named.
- Windows stand in new places. Cards you placed yourself stay where they are; “Arrange” puts them in the new order.

**The architecture says what is really there**
- After a deploy the real site is asked. “Not deployed yet” and “No HTTPS” disappear from the cards and risks when the site answers with a valid certificate. Projects that are live already are corrected when they are opened.
- The “planned” tiles and the “Check code” button are gone from DevOps. Parts without a container of their own are listed inside the container of the app.
- A deploy from the chat now publishes the HTTPS address too, as the Deploy button does.
- Labels of links on the map no longer run under the cards.

**A new look**
- What is selected stands in brackets, the brackets of the logo. Colour is only used where it says something: a state or a kind of component. No glass, glow, gradients or pills.
- The light theme is a real one now, not the dark one inverted. All text colours of both themes are checked for contrast in the tests.
- Projects are a list: name, summary, size, risks, date. The project comes first in the bar, its sections after it.
- The font (Golos Text, with Cyrillic) comes with the program. No internet is needed for it.
- The map uses the whole window when it is fitted; modules of a project with one component stand in columns.

**A finished program in another language**
- Code → Port to another language: first a free analysis tells for C++, Python and Rust whether the program can be carried over fully, in part or not at all, why, and what it will roughly cost. Then you choose the language.
- All functions are restored first, then Claude carries the program over in steps. After every step the compiler and the tests decide; errors are repaired twice, then the work stops and says so. Finished steps stay.
- The result is a new program in `port/<language>/`. Immersa counts what is carried over, what was left out and why, and what is missing.
- Installers, packed and protected programs are not carried over, and protection is not removed.

**Changing a finished program**
- Write in the chat of a program taken apart what should be different. Claude changes the restored code in `changes/`, Immersa builds a changed copy in `build/`. The original program is never touched.
- Works for C# (also programs in one file, and the texts of windows), Java, Python (PyInstaller), Electron, Android and machine code (texts, single instructions, functions written anew in C).
- Only the changed methods are compiled. All others keep the code of their makers, and every build checks that.
- Mistakes of the decompiler are found: the restored code of a changed method is compared with the original, and differences are shown.
- Code → Build, Start, Open folder; every changed file can be taken back. Changes are saved in the versions of the project and stay after “Take apart again”.

**The architecture of a finished program**
- Home → Take a program apart: choose the folder of a program without its source code (.exe, .dll, .jar, .apk, Electron, Unity) and get its inner architecture, logic, a file map and a report.
- C#, Java and Electron apps come back as source code, Python programs as outlines, machine code (C, C++, Rust, Go, Delphi) as parts with pseudo-code of their key functions.
- The free tools it needs (Rizin, Ghidra, ILSpy, jadx) are installed with Immersa, with fixed versions and checked checksums. Claude uses them through one read-only command, `immersa-re`.
- The program is only read: never started, never changed. The result lives in a project folder of its own.

**Models**
- Every Claude model can be chosen: Opus, Sonnet, Haiku and Fable, all versions that still work. One for all work (in the chat or in Settings → Models), or another one for everyday work, big tasks and simple checks.
- Run costs are counted with the current price of each model.

**Projects**
- A new project asks for its name. In the headset you say it.

**Tests**
- The coverage map: every time the tests change, the Tests tab and the chat show the coverage before and after, and what is newly covered, covered before, lost, or still without a test. By endpoint for web apps, by file for everything else.
- A server with a rate limiter gets a test key. Immersa finds the limiter in the code and Claude adds the key before he writes the tests, and again when tests are answered with 429. The key opens the limiter only, never the sign-in.

**Fewer tabs**
- DevOps has four tabs instead of nine: Deploy (with the domain), Secrets, Containers (with the data) and Tests (with the load test).
- Tidy works by itself after every task. Leftovers go to a trash that is kept for 30 days, and the chat has a Restore button.
- The project memory is in Settings. Optimize opens from Servers.

**Fixed**
- “Run tests” checks the server only after a finished deploy. A site that does not open is one clear message, not a failure of every test, and the last results are kept.
- A project whose folder is gone no longer stops the server alerts of the other projects.
- Every failure is in the list of tests, Immersa's own checks after the tests included, and a click on the red line opens it. A project without Postgres no longer fails the leftover check: it says “not checked”.
- An empty project folder no longer replaces the project on the server, `immersa-devops config` no longer uploads the project, and every upload keeps the version before in `~/apps-previous`.
- Immersa starts after its folder was moved to another PC: a `.venv` of the old PC is made again, a projects folder that is gone is named, and Docker Desktop is found where the per-user installer puts it.

## 1.1.0

**Tests that can be trusted**
- Nothing is skipped any more. A test that did not check anything is shown as a problem, never as passed.
- Coverage is measured by the code: a function of the app counts only when a test really uses it. The minimum is 80%; Claude is sent back to work until it is reached.
- Tests run like in production: the built containers, the real database, no mocks. A debug mode, a development server or mocks in the tested stack are reported.
- Tests that prove nothing are found: no steps, “200 or 404”, a constant assert, the project's own code replaced by a mock, data nobody removes.

**Any kind of project**
- A Tests tab for bots, scripts, command-line tools, libraries, workers, ML, apps and games: Python, JavaScript / TypeScript, Go, Rust, Java / Kotlin, .NET, PHP, Ruby, Dart / Flutter, and any other language with its own command.
- Claude writes code and tests for the kind the project really is, not for a web app.
- .NET projects, browser extensions, firmware and folders of shell scripts are recognised.

**The architecture follows the code**
- Every saved version updates the cards, endpoints, modules, functions and known risks from what changed in the code, in the same commit. Commits from an IDE, pulls and branch switches are followed too. No AI, no tokens.

**GitHub**
- Publish, connect, push, pull, pull requests, the state of the checks, download a repository as a project, push every version by itself.

**Fixed**
- A part of the built interface was missing from the repository, so a fresh clone showed a blank page.
- Saving a version in an imported repository failed silently when Git had no user name.
- The Test run tab: unrecognised calls are shown, every step with something inside can be opened.

Updating from 1.0 needs the full installer once.
