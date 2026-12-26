"""Carries a small compiled program over to C++, Python and Rust with the real compilers. Not a unit test: it downloads them (about 350 MB).

    python tests/real_ports.py [cpp|python|rust...]      CI runs it on Windows and Linux (job "real ports")

The new code is written by the test (that is Claude's work in Immersa). Checked is everything around it: the full reverse engineering, the list of steps,
compiling, the tests, starting the new program, the honest count of what was carried over, and that mistakes are noticed."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-real-"))
from services.agent.rev import build as B  # noqa: E402
from services.agent.rev import machine as M  # noqa: E402
from services.agent.rev import native as N  # noqa: E402
from services.agent.rev import port as PO  # noqa: E402
from services.agent.rev import tools as T  # noqa: E402

WIN = sys.platform == "win32"
WANT = ["price of 7 is 28", "fib 13", "sum 28", "many", "done"]

CPP = {"include/calc.h": "#pragma once\n#include <string>\nint price(int n);\nint fib(int n);\nstd::string word(int n);\nint show_price(int n);\n",
       "src/calc.cpp": '#include "calc.h"\n#include <cstdio>\n\nint factor = 4;\n\nint price(int n) { return n * factor; }\n\n// from: @price\nint show_price(int n) {\n    int p = price(n);\n    std::printf("price of %d is %d\\n", n, p);\n    if (p > 1000) std::printf("expensive\\n");\n    return p;\n}\n\n'
                       'int fib(int n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }\n\nstd::string word(int n) { return n > 5 ? "many" : "few"; }\n',
       "src/main.cpp": '#include "calc.h"\n#include <cstdio>\n#include <cstdlib>\n\nint main(int c, char **v) {\n    int n = c > 1 ? std::atoi(v[1]) : 3;\n    int s = show_price(n);\n    std::printf("fib %d\\nsum %d\\n%s\\ndone\\n", fib(n), s, word(n).c_str());\n}\n',
       "tests/calc.cpp": '#include "calc.h"\n#include <cstdio>\n\nint main() {\n    if (price(7) != 28 || fib(7) != 13 || word(5) != "few") { std::puts("wrong result"); return 1; }\n    return 0;\n}\n'}
PY = {"app/calc.py": 'FACTOR = 4\n\n\ndef price(n: int) -> int:\n    return n * FACTOR\n\n\n# from: @price\ndef show_price(n: int) -> int:\n    p = price(n)\n    print(f"price of {n} is {p}")\n    if p > 1000:\n        print("expensive")\n    return p\n\n\ndef fib(n: int) -> int:\n    return n if n < 2 else fib(n - 1) + fib(n - 2)\n\n\ndef word(n: int) -> str:\n    return "many" if n > 5 else "few"\n',
      "main.py": 'import sys\n\nfrom app import calc\n\n\ndef main() -> None:\n    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3\n    s = calc.show_price(n)\n    print("fib", calc.fib(n))\n    print("sum", s)\n    print(calc.word(n))\n    print("done")\n\n\nif __name__ == "__main__":\n    main()\n',
      "tests/__init__.py": "", "tests/test_calc.py": "import unittest\n\nfrom app import calc\n\n\nclass Calc(unittest.TestCase):\n    def test_values(self):\n        self.assertEqual((calc.price(7), calc.fib(7), calc.word(5)), (28, 13, \"few\"))\n"}
RS = {"src/lib.rs": 'const FACTOR: i32 = 4;\n\npub fn price(n: i32) -> i32 {\n    n.wrapping_mul(FACTOR)\n}\n\n// from: @price\npub fn show_price(n: i32) -> i32 {\n    let p = price(n);\n    println!("price of {n} is {p}");\n    if p > 1000 {\n        println!("expensive");\n    }\n    p\n}\n\npub fn fib(n: i32) -> i32 {\n    if n < 2 { n } else { fib(n - 1) + fib(n - 2) }\n}\n\npub fn word(n: i32) -> &\'static str {\n    if n > 5 { "many" } else { "few" }\n}\n',
      "src/main.rs": 'use calc::*;\n\nfn main() {\n    let n = std::env::args().nth(1).and_then(|x| x.parse().ok()).unwrap_or(3);\n    let s = show_price(n);\n    println!("fib {}\\nsum {s}\\n{}\\ndone", fib(n), word(n));\n}\n',
      "tests/calc.rs": 'use calc::*;\n\n#[test]\nfn values() {\n    assert_eq!((price(7), fib(7), word(5)), (28, 13, "few"));\n}\n'}
CODE = {"cpp": CPP, "python": PY, "rust": RS}
WRONG = {"cpp": ("src/calc.cpp", "return n * factor;", "return n * facto;", "facto"), "python": ("app/calc.py", "return n * FACTOR", "return n * (FACTOR", "calc.py("), "rust": ("src/lib.rs", "n.wrapping_mul(FACTOR)", "n.wrapping_mul(FACTO)", "FACTO")}
RESULT = {"cpp": ("src/calc.cpp", "return n * factor;", "return n * factor + 1;"), "python": ("app/calc.py", "return n * FACTOR", "return n * FACTOR + 1"), "rust": ("src/lib.rs", "n.wrapping_mul(FACTOR)", "n.wrapping_mul(FACTOR) + 1")}


def main(langs: list[str]) -> int:
    bad: list[str] = []
    with tempfile.TemporaryDirectory(prefix="immersa-ports-", ignore_cleanup_errors=True) as t:
        root = Path(t).resolve()
        prog, proj = root / "calc", root / "project"
        prog.mkdir()
        proj.mkdir()
        exe = prog / f"calc{T.EXE}"
        T.install(["cpp"], lambda s: None)
        subprocess.run([str(T.path("cpp")), "cc", "-O1", "-fno-inline", "-fno-sanitize=all", "-s", *(["-target", "x86_64-windows-gnu"] if WIN else ["-target", "x86_64-linux-musl"]), str(ROOT / "tests/samples/calc.c"), "-o", str(exe)], check=True)
        for f in prog.iterdir():
            if f != exe:
                f.unlink()
        facts = B.analyze(prog, proj, say=lambda *_: None, full=True)
        inv, st = PO.inventory(proj, facts), PO.steps(proj, facts)
        print(f"full: {len(inv)} functions, {sum(x['code'] for x in inv)} with pseudo-code, {len(st)} steps, notes: {facts['notes']}", flush=True)
        if sum(x["code"] for x in inv) < 0.9 * len(inv):
            bad.append("not all functions have pseudo-code")
        raw = exe.read_bytes()
        text = M.Image(raw).addr(raw.find(b"price of"))
        addr = next(x["offset"] for x in N.rizin(exe, root / "rz")["functions"] if any(q.get("to") == text for q in x.get("datarefs") or []))
        name = next(x["id"] for x in inv if x["id"].endswith(f"{addr:x}"))
        a = PO.analyze(proj, facts)
        print("analysis:", {x["id"]: (x["label"], x["score"]) for x in a["langs"]}, a["notes"], a["cost"], flush=True)
        for lang in langs or list(PO.LANGS):
            PO.create(proj, lang, facts)
            d = PO.folder(proj, lang)
            r = PO.check(proj, lang, lambda s: None if " of " in s else print("  " + s, flush=True))
            if not r["ok"]:
                bad.append(f"{lang}: the empty program does not compile: {r['errors']}")
            for rel, body in CODE[lang].items():
                f = d / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(body.replace("@price", name), encoding="utf-8")
            r = PO.check(proj, lang)
            print(PO.report(r, lang), f"{r['seconds']} s", flush=True)
            if not r["ok"] or r["coverage"]["done"] != 1 or not r["tests"]["run"] or r["tests"]["failed"]:
                bad.append(f"{lang}: {r}")
                continue
            cmd = [d / ".venv" / ("Scripts/python.exe" if WIN else "bin/python3"), r["exe"]] if lang == "python" else [r["exe"]]
            out = subprocess.run([*map(str, cmd), "7"], capture_output=True, text=True, timeout=60, cwd=d)
            old = subprocess.run([str(exe), "7"], capture_output=True, text=True, timeout=60)
            if out.stdout.splitlines() != WANT or old.stdout.splitlines() != WANT:
                bad.append(f"{lang}: printed {out.stdout!r} {out.stderr[:300]}, the original {old.stdout!r}")
            s = PO.start(proj, lang, 10)
            if not s["ok"]:
                bad.append(f"{lang}: start: {s}")
            for what, (rel, x, y), text in (("a wrong name", WRONG[lang][:3], WRONG[lang][3]), ("a wrong result", RESULT[lang], "test")):
                f = d / rel
                good = f.read_text(encoding="utf-8")
                f.write_text(good.replace(x, y, 1), encoding="utf-8")
                r = PO.check(proj, lang)
                if r["ok"] or text not in " ".join(r["errors"]):
                    bad.append(f"{lang}: {what} was not noticed: {r}")
                else:
                    print(f"  {what}: {r['errors'][0][:140]!r}", flush=True)
                f.write_text(good, encoding="utf-8")
            if not PO.check(proj, lang)["ok"]:
                bad.append(f"{lang}: not right again")
            for x in ("target", ".venv", "out"):
                shutil.rmtree(d / x, ignore_errors=True)
    print("OK" if not bad else "\n".join("FAIL " + b[:1500] for b in bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
