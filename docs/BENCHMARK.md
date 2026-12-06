# Benchmark: the instant project scan

When you import a project, Immersa builds a map of it **before any AI call**: `codemap.scan()` (files, imports, routes, API calls) and `scripted.analyze()` (technologies, architecture, endpoints, modules, risks). This page measures that step on real open-source projects.

Reproduce:

```
git clone --depth 1 <repo> /tmp/bench/<name>        # any projects you like
python tools/bench_scan.py /tmp/bench/* --json out.json
python -m unittest discover tests -v                  # unit tests of the scanner
```

Machine: a Linux VM on a laptop, single process, cold run, no AI, no network.

## Results

| Project (stack) | Size on disk | Files mapped | Routes | Endpoints | Code modules | Scan | Analyze |
|---|---|---|---|---|---|---|---|
| django-realworld-example-app (Django) | 264 KB | 47 | 15 | 13 | 7 | 5 ms | 9 ms |
| microblog (Flask) | 396 KB | 70 | 27 | 24 | 6 | 7 ms | 7 ms |
| node-express-realworld-example-app (Express + Prisma) | 792 KB | 60 | 20 | 20 | 11 | 5 ms | 7 ms |
| nextjs-postgres-nextauth-tailwindcss-template (Next.js) | 380 KB | 44 | 2 | 10 | 2 | 5 ms | 7 ms |
| full-stack-fastapi-template (FastAPI + React) | 2.7 MB | 210 | 23 | 27 | 23 | 34 ms | 122 ms |

Whole import-and-understand step: **under 160 ms** on the largest project here.

## Accuracy check

Routes counted by the scanner compared with a separate `grep` of the route declarations in the source:

| Project | grep | Immersa | Note |
|---|---|---|---|
| full-stack-fastapi-template | 23 | 23 | match |
| microblog | 27 | 27 | match |
| node-express-realworld | 20 | 20 | match |
| django-realworld | 15 | 15 | counts every `url()` line, including `include()` mounts |

Detected technologies (what a person reading the repo would list):

| Project | Detected |
|---|---|
| django-realworld | Django, SQLite, Authentication |
| microblog | Flask, PostgreSQL, MySQL, Redis, Authentication |
| node-express-realworld | Express, SQL database via an ORM, Authentication |
| nextjs template | Next.js, React, Authentication |
| full-stack-fastapi-template | FastAPI, React, Vite, Tailwind CSS, PostgreSQL, Authentication, WebSockets, Docker (+ "Browser automation") |

Risk findings on django-realworld: debug mode on, hard-coded secret, no `/health` endpoint, SQLite in use. These are real (the project is a teaching example).

## What this benchmark found and fixed

Running it on real projects exposed three scanner defects, fixed in the same change and covered by `tests/test_scan.py`:

1. Legacy Django `url(r'^…')` routes were not recognised (0 routes found); the "how to add a URL" examples in Django's template docstring would have been counted as routes.
2. The word "next" inside a lock file was reported as Next.js on the FastAPI template.
3. `python-multipart` (a form parser) was reported as "File storage".

## Honest limits

- Five projects is a sanity check, not a statistical study. Routes were verified against grep; technologies were verified by reading the repos.
- Known imprecisions: the FastAPI template's Playwright end-to-end tests make it show "Browser automation"; microblog uses Elasticsearch through a code path the scanner does not recognise, so it is missed.
- Unknown frameworks produce fewer cards, never a crash. The AI planning step that follows is not measured here.
