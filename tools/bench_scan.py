"""Benchmark of the instant (no-AI) project scan on real open-source projects.

Usage:  python tools/bench_scan.py <folder> [<folder> ...]  [--json out.json]
For every folder it runs the same two functions Immersa runs when you import a project:
  services.projects.codemap.scan()  - the file map: files, imports, routes, API calls
  services.agent.scripted.analyze() - technologies, architecture cards and links, endpoints, code modules, risk findings
and prints how long that took and what it found. No AI, no network, no tokens.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.projects import codemap as CM          # noqa: E402
from services.agent import scripted as SC            # noqa: E402


def run(folder: str) -> dict:
    root = str(Path(folder).resolve())
    t0 = time.perf_counter()
    cmap = CM.scan(root)
    t1 = time.perf_counter()
    res = SC.analyze({"id": "bench", "title": Path(root).name}, cmap, root)
    t2 = time.perf_counter()
    stack = res.get("stack") or {}
    logic = res.get("logic") or {}
    cards = stack.get("cards") or stack.get("components") or []
    risks = stack.get("risks") or stack.get("warnings") or []
    return {
        "project": Path(root).name,
        "files": len(cmap.get("files") or []),
        "routes": len(cmap.get("routes") or []),
        "import_edges": len(cmap.get("edges") or []),
        "components": [c.get("name") for c in cards],
        "endpoints": len(stack.get("endpoints") or []),
        "modules": len(logic.get("modules") or []),
        "risks": [r.get("title") or r.get("name") or str(r)[:60] for r in risks],
        "scan_ms": round((t1 - t0) * 1000),
        "analyze_ms": round((t2 - t1) * 1000),
    }


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--json"]
    out = None
    if "--json" in sys.argv:
        out = args.pop()
    rows = [run(a) for a in args]
    for r in rows:
        print(f"{r['project']:42} files {r['files']:5} routes {r['routes']:4} modules {r['modules']:3} endpoints {r['endpoints']:3} "
              f"risks {len(r['risks']):2}  scan {r['scan_ms']:5} ms + analyze {r['analyze_ms']:5} ms")
        print("   components:", ", ".join(map(str, r["components"])) or "-")
        print("   risks:", "; ".join(map(str, r["risks"])) or "-")
    if out:
        Path(out).write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
