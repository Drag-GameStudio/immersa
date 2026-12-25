# Changelog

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
