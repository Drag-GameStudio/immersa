"""Takes real programs apart with the real tools. Not a unit test: it downloads the tools (about 900 MB) and the programs.

    python tests/real_programs.py [name...]          CI runs it on Windows (job "real programs")

Each program is an official release of an open-source project. It is only read, never started."""
import hashlib
import os
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-real-"))
from services.agent.rev import build as B  # noqa: E402
from services.agent.rev import tools as T  # noqa: E402
from shared.schemas import normalize_board  # noqa: E402

GH = "https://github.com/"
# name: (address, part of the technology, parts that must be found, a file that must come back, how the machine code was read)
PROGRAMS = {
    "7zr": (GH + "ip7z/7zip/releases/download/24.09/7zr.exe", "C", [], ".c"),
    "nuget": ("https://dist.nuget.org/win-x86-commandline/v6.11.0/nuget.exe", ".NET", ["NuGet"], ".cs"),
    "ripgrep": (GH + "BurntSushi/ripgrep/releases/download/14.1.1/ripgrep-14.1.1-x86_64-pc-windows-msvc.zip", "Rust", ["searcher"], ".c"),
    "fzf": (GH + "junegunn/fzf/releases/download/v0.56.3/fzf-0.56.3-windows_amd64.zip", "Go", ["src/tui", "matcher"], ".c"),
    "yt-dlp": (GH + "yt-dlp/yt-dlp/releases/download/2024.12.13/yt-dlp_x86.exe", "Python", ["extractor"], ".py"),
    "f-droid": ("https://f-droid.org/F-Droid.apk", "Android", ["org.fdroid"], ".java"),
    "jsoup": ("https://repo1.maven.org/maven2/org/jsoup/jsoup/1.18.3/jsoup-1.18.3.jar", "Java", ["jsoup"], ".java"),
}


def snapshot(d: Path) -> dict:
    return {str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest() for f in d.rglob("*") if f.is_file()}


def check(name: str, home: Path) -> list[str]:
    url, tech, parts, ext = PROGRAMS[name]
    prog, out = home / "programs" / name, home / "projects" / name
    prog.mkdir(parents=True)
    out.mkdir(parents=True)
    f = prog / url.rsplit("/", 1)[1]
    urllib.request.urlretrieve(url, f)
    if f.suffix == ".zip":
        with zipfile.ZipFile(f) as z:
            z.extractall(prog)
        f.unlink()
    before, t = snapshot(prog), time.time()
    facts = B.analyze(prog, out, say=lambda *a: None)
    board, logic = normalize_board(B.board(facts)), B.logic(facts)
    units = [u for p in facts["parts"] for u in p["units"]]
    back = [x for x in (out / "recovered").rglob("*" + ext)]
    print(f"{name}: {facts['tech']} | {len(units)} parts | {len(board['cards'])} cards | {len(back)} files {ext} | {time.time() - t:.0f} s | {', '.join(u['name'] for u in units[:8])}", flush=True)
    bad = []
    if tech not in facts["tech"]:
        bad.append(f"technology is '{facts['tech']}', expected {tech}")
    if len(units) < 3:
        bad.append(f"only {len(units)} parts")
    names = " ".join(u["name"] for u in units).lower()
    bad += [f"part '{p}' was not found" for p in parts if p.lower() not in names]
    if not back:
        bad.append(f"no {ext} files came back")
    ids = {c["id"] for c in board["cards"]}
    if any(x["from"] not in ids or x["to"] not in ids for x in board["links"]):
        bad.append("a link leads nowhere")
    if any(not (out / x).is_file() for m in logic["modules"] for x in m["files"]):
        bad.append("the logic names a file that does not exist")
    if snapshot(prog) != before:
        bad.append("THE PROGRAM WAS CHANGED")
    return bad + [f"note: {n}" for n in facts["notes"] if "could not" in n.lower()]


def main(names: list[str]) -> int:
    T.install(None, lambda s: print("  " + s, flush=True) if " of " not in s else None)
    if T.missing():
        print("Tools are missing:", T.missing())
        return 1
    failed = 0
    with tempfile.TemporaryDirectory(prefix="immersa-real-", ignore_cleanup_errors=True) as d:
        for n in names or PROGRAMS:
            try:
                bad = check(n, Path(d))
            except Exception as e:  # the next program is still checked
                bad = [f"{type(e).__name__}: {e}"]
            for b in bad:
                print(f"  FAIL {n}: {b}", flush=True)
            failed += bool(bad)
    print("OK" if not failed else f"{failed} program(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
