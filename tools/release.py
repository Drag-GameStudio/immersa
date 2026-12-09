"""Make a new release. The version number lives in ONE place: the file VERSION in the repository root. This script changes it, the number shown in
README.md and on the website, commits, and tags it. After you push the tag, GitHub builds the installer and the update that every installed
Immersa offers by itself (no installer needed for them).

  python tools/release.py patch            1.0.0 -> 1.0.1
  python tools/release.py minor            1.0.1 -> 1.1.0
  python tools/release.py major            1.1.0 -> 2.0.0
  python tools/release.py 1.4.2            an exact number
  add --push to push the branch and the tag at once, --dry-run to only show what would change
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def bump(cur: str, what: str) -> str:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", cur.strip())
    if not m:
        raise ValueError(f"VERSION must look like 1.2.3, found {cur!r}")
    a, b, c = (int(x) for x in m.groups())
    if what == "patch":
        return f"{a}.{b}.{c + 1}"
    if what == "minor":
        return f"{a}.{b + 1}.0"
    if what == "major":
        return f"{a + 1}.0.0"
    if re.fullmatch(r"\d+\.\d+\.\d+", what):
        return what
    raise ValueError("say patch, minor, major or an exact number like 1.4.2")


def _sub(path: Path, pattern: str, repl: str) -> bool:
    if not path.is_file():
        return False
    raw = path.read_bytes().decode("utf-8")
    new, n = re.subn(pattern, repl, raw, count=1)
    if n and new != raw:
        path.write_bytes(new.encode("utf-8"))  # bytes: the line endings of the file stay as they are
    return bool(n)


def apply_version(root: Path, new: str) -> list[str]:
    """Writes the number into VERSION and the two places that only display it. Returns what changed."""
    (root / "VERSION").write_text(new + "\n", encoding="utf-8")
    done = ["VERSION"]
    if _sub(root / "README.md", r"Version \d+\.\d+\.\d+", f"Version {new}"):
        done.append("README.md")
    if _sub(root / "docs" / "index.html", r"v\d+\.\d+\.\d+( · free)", rf"v{new}\1"):
        done.append("docs/index.html")
    return done


def git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"git {' '.join(args)} failed")
    return r.stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version", help="patch | minor | major | 1.2.3")
    ap.add_argument("--push", action="store_true", help="push the branch and the tag")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        cur = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        new = bump(cur, a.version)
    except (ValueError, OSError) as e:
        print("Error:", e)
        return 2
    if a.dry_run:
        print(f"Would change {cur} -> {new}: VERSION, README.md, docs/index.html, commit 'Release v{new}', tag v{new}")
        return 0
    try:
        if git("status", "--porcelain", "--untracked-files=no"):
            print("Error: there are uncommitted changes. Commit them first (or stash), then release.")
            return 2
        if git("tag", "--list", f"v{new}"):
            print(f"Error: the tag v{new} already exists.")
            return 2
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        done = apply_version(ROOT, new)
        git("add", *done)
        git("commit", "-m", f"Release v{new}")
        git("tag", "-a", f"v{new}", "-m", f"Immersa {new}")
    except RuntimeError as e:
        print("Error:", e)
        return 1
    print(f"Version {cur} -> {new} ({', '.join(done)}). Committed and tagged v{new} on {branch}.")
    if a.push:
        try:
            git("push", "origin", "HEAD")
            git("push", "origin", f"v{new}")
        except RuntimeError as e:
            print("Push failed:", e)
            return 1
        print("Pushed. GitHub is building the release now: https://github.com/Drag-GameStudio/immersa/actions")
    else:
        print(f"Publish it with:  git push origin HEAD && git push origin v{new}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
