"""Programs that only carry their code: Python made into an .exe with PyInstaller, and Electron apps (app.asar).

Python comes back as an outline: every module with its imports, classes, functions, their arguments and docstrings. Statements inside the functions are not restored.
Nothing from the program is executed: the byte code is read by a small parser of our own (Python's marshal could crash on a foreign version)."""
from __future__ import annotations

import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path

MEI = b"MEI\x0c\x0b\x0a\x0b\x0e"
STD = set(getattr(sys, "stdlib_module_names", ())) | {"distutils", "imp", "asyncore", "asynchat", "annotationlib", "compression", "tomllib", "zoneinfo", "graphlib", "pathlib", "importlib"}
CO_VARARGS, CO_VARKW = 4, 8


class Code:
    __slots__ = ("argc", "posonly", "kwonly", "flags", "consts", "names", "varnames", "name", "qualname", "line", "file")


class _Marshal:
    """Reads the marshal format of CPython 3.6 - 3.14 far enough to know names, constants and nesting."""

    def __init__(self, data: bytes, ver: tuple[int, int]):
        self.d, self.i, self.v, self.refs, self.depth = data, 0, ver, [], 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.d):
            raise ValueError("bad marshal data")
        self.i += n
        return self.d[self.i - n:self.i]

    def long(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def many(self, n: int) -> list:
        if n < 0 or n > len(self.d):
            raise ValueError("bad marshal data")
        return [self.obj() for _ in range(n)]

    def obj(self):
        self.depth += 1
        if self.depth > 300:
            raise ValueError("bad marshal data")
        try:
            return self._obj()
        finally:
            self.depth -= 1

    def _obj(self):
        c = self.take(1)[0]
        flag, t = c & 0x80, chr(c & 0x7F)
        slot = None
        if flag:
            slot = len(self.refs)
            self.refs.append(None)

        def keep(x):
            if slot is not None:
                self.refs[slot] = x
            return x
        if t == "r":
            k = self.long()
            return self.refs[k] if 0 <= k < len(self.refs) else None
        if t in "0NSTF.":
            return keep({"T": True, "F": False}.get(t))
        if t == "i":
            return keep(self.long())
        if t == "I":
            return keep(struct.unpack("<q", self.take(8))[0])
        if t == "l":
            n = self.long()
            digits = struct.unpack(f"<{abs(n)}H", self.take(abs(n) * 2))
            v = sum(x << (15 * k) for k, x in enumerate(digits))
            return keep(-v if n < 0 else v)
        if t == "g":
            return keep(struct.unpack("<d", self.take(8))[0])
        if t == "y":
            return keep(complex(*struct.unpack("<dd", self.take(16))))
        if t in "fx":
            for _ in range(2 if t == "x" else 1):
                self.take(self.take(1)[0])
            return keep(0.0)
        if t == "s":
            return keep(self.take(self.long()))
        if t in "utaA":
            return keep(self.take(self.long()).decode("utf-8", "replace"))
        if t in "zZ":
            return keep(self.take(self.take(1)[0]).decode("latin-1"))
        if t == ")":
            return keep(tuple(self.many(self.take(1)[0])))
        if t in "([<>":
            return keep(tuple(self.many(self.long())))
        if t == "{":
            while True:
                if self.obj() is None:
                    return keep({})
                self.obj()
        if t == ":":  # slice (3.14)
            return keep(tuple(self.many(3)))
        if t == "c":
            return keep(self.code())
        raise ValueError(f"unknown marshal type {t!r}")

    def code(self) -> Code:
        c = Code()
        v = self.v
        c.argc = self.long()
        c.posonly = self.long() if v >= (3, 8) else 0
        c.kwonly = self.long()
        if v < (3, 11):
            self.long()  # nlocals
        self.long()      # stacksize
        c.flags = self.long()
        self.obj()       # the byte code itself
        c.consts, c.names, c.varnames = self.obj() or (), self.obj() or (), self.obj() or ()
        if v < (3, 11):
            self.obj(), self.obj()  # freevars, cellvars
        else:
            self.obj()              # kinds of the locals
        c.file, c.name = self.obj(), self.obj()
        c.qualname = self.obj() if v >= (3, 11) else c.name
        c.line = self.long()
        self.obj()
        if v >= (3, 11):
            self.obj()
        return c


def load_code(data: bytes, ver: tuple[int, int]) -> Code | None:
    try:
        c = _Marshal(data, ver).obj()
    except (ValueError, struct.error, IndexError, TypeError, RecursionError, MemoryError):
        return None
    return c if isinstance(c, Code) else None


def _nested(c: Code) -> list[Code]:
    return [x for x in c.consts if isinstance(x, Code)]


def _all_names(c: Code, depth: int = 0) -> set[str]:
    out = {n for n in c.names if isinstance(n, str)}
    if depth < 12:
        for x in _nested(c):
            out |= _all_names(x, depth + 1)
    return out


def _doc(c: Code) -> str:
    d = c.consts[0] if c.consts else None
    return " ".join(d.split())[:160].replace('"""', "'''").replace("\\", "/") if isinstance(d, str) and " " in d.strip() else ""


def _imported(c: Code, depth: int = 0) -> tuple[set[str], set[str]]:
    """(names that may be modules, names of “from x import names”). Inside a function `answer.json()` leaves the name “json” too, so there a name counts only when an import can have made it."""
    lists = {n for t in c.consts if isinstance(t, tuple) and t and all(isinstance(n, str) for n in t) and set(t) <= set(c.names) for n in t}
    out = {n for n in c.names if isinstance(n, str) and (depth == 0 or "." in n or lists or n in c.varnames)}
    for x in _nested(c) if depth < 12 else []:
        a, b = _imported(x, depth + 1)
        out, lists = out | a, lists | b
    return out, lists


def _imports(c: Code, mod: str, package: bool, known: set[str], libs=()) -> tuple[list[str], list[str]]:
    """(modules of the same program, outside modules). Names are compared with the modules that exist, so the byte code of any Python version works."""
    names = _all_names(c)
    parent = mod if package else mod.rpartition(".")[0]
    own, out = set(), set()
    may, lists = _imported(c)
    own |= {f"{p}.{n}" for p in may for n in lists if f"{p}.{n}" in known} - {mod}
    for n in names:
        if not re.fullmatch(r"[A-Za-z_][\w.]*", n):
            continue
        rel = f"{parent}.{n}" if parent else ""
        if rel in known and rel != mod:
            own.add(rel)
        elif n in known and n != mod:
            own.add(n)
        elif n in may and n.split(".")[0] in libs:
            out.add(n.split(".")[0])
        elif n in may and n.split(".")[0] in STD:
            out.add(n if n in STD else n.split(".")[0])
    return sorted(own), sorted(out)


def _ident(n) -> str:
    return n if isinstance(n, str) and n.isidentifier() else "arg"


def outline(c: Code, mod: str, package: bool, known: set[str], libs=()) -> str:
    """The module as Python text that can be parsed: imports, classes, functions. Bodies are “...”."""
    own, std = _imports(c, mod, package, known, libs)
    lines = [f'"""{_doc(c) or mod}"""', "# Outline restored from the byte code by Immersa: names, arguments and docstrings are real, the bodies are not restored."]
    lines += [f"import {x}" for x in std]
    for x in own:
        a, _, b = x.rpartition(".")
        lines.append(f"from {a} import {b}" if a else f"import {b}")

    def emit(x: Code, pad: str, depth: int) -> None:
        for f in _nested(x):
            n = f.name if isinstance(f.name, str) else ""
            if not n.isidentifier():
                continue  # <lambda>, <listcomp>
            is_class = "__qualname__" in f.names or "__module__" in f.names and f.argc == 0
            if is_class:
                lines.extend(["", f"{pad}class {n}:"])
                before = len(lines)
                d = next((k for k in f.consts if isinstance(k, str) and " " in k.strip() and k != f.qualname), "") if "__doc__" in f.names else ""
                if d:
                    lines.append(f'{pad}    """{" ".join(d.split())[:160].replace(chr(34) * 3, "").replace(chr(92), "/")}"""')
                if depth < 4:
                    emit(f, pad + "    ", depth + 1)
                if len(lines) == before:
                    lines.append(f"{pad}    ...")
                continue
            v = [_ident(a) for a in f.varnames]
            n_pos = f.argc
            args = v[:n_pos]
            rest = v[n_pos + f.kwonly:]
            if f.flags & CO_VARARGS and rest:
                args.append("*" + rest.pop(0))
            elif f.kwonly:
                args.append("*")
            args += [a + "=None" for a in v[n_pos:n_pos + f.kwonly]]
            if f.flags & CO_VARKW and rest:
                args.append("**" + rest.pop(0))
            lines.extend(["", f"{pad}{'async ' if f.flags & 0x280 else ''}def {n}({', '.join(args)}):"])
            d = _doc(f)
            calls = [k for k in dict.fromkeys(f.names) if isinstance(k, str) and k.isidentifier() and not k.startswith("__")][:12]
            if d:
                lines.append(f'{pad}    """{d}"""')
            lines.append(f"{pad}    ..." + (f"  # uses: {', '.join(calls)}" if calls else ""))
    emit(c, "", 0)
    return "\n".join(lines) + "\n"


# ---------------- PyInstaller ----------------
def pyinstaller_cookie(data) -> int:
    """Position of the archive's cookie, or -1. data: bytes or mmap."""
    return data.rfind(MEI)


def _unzlib(b: bytes, limit: int = 64 << 20) -> bytes:
    d = zlib.decompressobj()
    out = d.decompress(b, limit)
    if d.unconsumed_tail:
        raise ValueError("too big")
    return out


def pyinstaller(data) -> dict:
    """{"python": (3, 12), "scripts": {name: code}, "modules": {name: (is package, code)}, "files": [names]}; ValueError when the archive is damaged or encrypted."""
    pos = pyinstaller_cookie(data)
    if pos < 0:
        raise ValueError("not a PyInstaller program")
    try:
        _, length, toc, toc_len, pyver, _lib = struct.unpack("!8sIIII64s", data[pos:pos + 88])
        start = pos + 88 - length
        if start < 0:
            raise ValueError("damaged archive")
        ver = (pyver // 100, pyver % 100) if pyver >= 100 else (pyver // 10, pyver % 10)
        raw, i, entries = data[start + toc:start + toc + toc_len], 0, []
        while i + 18 <= len(raw):
            size, off, clen, ulen, comp, kind = struct.unpack("!IIIIBc", raw[i:i + 18])
            if size < 18:
                raise ValueError("damaged archive")
            entries.append((raw[i + 18:i + size].split(b"\0")[0].decode("utf-8", "replace"), kind, start + off, clen, comp))
            i += size
    except struct.error as e:
        raise ValueError("damaged archive") from e
    out = {"python": ver, "scripts": {}, "modules": {}, "files": [], "encrypted": False}
    for name, kind, off, clen, comp in entries:
        blob = lambda: _unzlib(data[off:off + clen]) if comp else bytes(data[off:off + clen])  # noqa: E731, B023
        try:
            if kind == b"s":  # the program's own scripts (and PyInstaller's start-up code)
                if not name.startswith(("pyi", "_pyi", "_boot")):
                    c = load_code(blob(), ver)
                    if c:
                        out["scripts"][name] = c
            elif kind in (b"z", b"Z"):
                _pyz(blob(), ver, out)
            else:
                out["files"].append(name)
        except (ValueError, zlib.error):
            continue
    return out


def _pyz(z: bytes, ver, out: dict) -> None:
    if z[:4] != b"PYZ\0":
        return
    toc = _Marshal(z[struct.unpack("!i", z[8:12])[0]:], ver).obj()
    bad = 0
    for row in toc or ():
        try:
            name, (typ, pos, length) = row
        except (TypeError, ValueError):
            continue
        if typ == 3:  # a namespace package: no code
            continue
        try:
            c = load_code(_unzlib(z[pos:pos + length]), ver)
        except (zlib.error, ValueError):
            bad += 1
            continue
        if c:
            out["modules"][str(name)] = (typ == 1, c)
    if bad > 20 and not out["modules"]:
        out["encrypted"] = True


# modules every PyInstaller program carries along: not the program's own code
def third_party(modules: dict, scripts: dict) -> tuple[dict, dict[str, int]]:
    """(own modules, {library: number of modules}). Own = what the start scripts use, unless its files came from site-packages."""
    tops: dict[str, list[str]] = {}
    for m in modules:
        tops.setdefault(m.split(".")[0], []).append(m)
    libs, own = {}, {}
    used = set()
    known = set(modules)
    for n, c in scripts.items():
        for x in _imports(c, "", False, known)[0]:
            used.add(x.split(".")[0])
    for top, mods in tops.items():
        path = next((str(modules[m][1].file or "") for m in mods), "").replace("\\", "/")
        site = "site-packages/" in path or "dist-packages/" in path
        std = top in ("sitecustomize", "usercustomize") or top in STD or top.lstrip("_") in STD or top.startswith("_") and len(mods) == 1
        if std:
            continue
        if site or (top not in used and used):
            libs[top] = len(mods)
        else:
            own.update({m: modules[m] for m in mods})
    if not own and used:  # the program itself was installed as a package: the one its start script calls
        for top in used:
            if top in libs:
                own.update({m: modules[m] for m in tops[top]})
                libs.pop(top)
    return own, libs


def write_python(arc: dict, out: Path) -> dict:
    """Writes the outlines. -> {"own": [modules], "libs": {name: count}, "files": number}"""
    own, libs = third_party(arc["modules"], arc["scripts"])
    known = set(own)
    n, hosts = 0, {}
    for c in [*arc["scripts"].values(), *(c for _, c in own.values())]:
        _hosts(c, hosts)
    for name, c in arc["scripts"].items():
        f = out / (re.sub(r"[^\w.-]", "_", name) + ".py")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(outline(c, name, False, known, libs), encoding="utf-8")
        n += 1
    for name, (pkg, c) in own.items():
        parts = [re.sub(r"[^\w-]", "_", x) for x in name.split(".")]
        f = out.joinpath(*parts, "__init__.py") if pkg else out.joinpath(*parts[:-1], parts[-1] + ".py")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(outline(c, name, pkg, known, libs), encoding="utf-8")
        n += 1
    return {"own": sorted(own), "libs": libs, "files": n, "hosts": hosts}


def _hosts(c: Code, out: dict, depth: int = 0) -> None:
    """Addresses in the constants: the byte code is compressed inside the .exe, a search over the file does not see them."""
    for x in c.consts:
        if isinstance(x, Code) and depth < 12:
            _hosts(x, out, depth + 1)
        for s in ([x] if isinstance(x, str) else x if isinstance(x, tuple) else ()):
            if isinstance(s, str) and len(out) < 300:
                for m in re.finditer(r"\b(https?|wss?)://([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,})", s[:4000]):
                    out.setdefault(m.group(2).lower(), m.group(1))


# ---------------- Electron ----------------
def asar_files(path: Path) -> tuple[dict, int]:
    """({path in the archive: (offset, size)}, where the contents start)."""
    with open(path, "rb") as f:
        head = f.read(16)
        if len(head) < 16:
            raise ValueError("not an asar archive")
        four, size, _, jlen = struct.unpack("<IIII", head)
        if four != 4 or jlen > size or size > (256 << 20):
            raise ValueError("not an asar archive")
        tree = json.loads(f.read(jlen))
    out: dict = {}

    def walk(node: dict, pre: str, depth: int) -> None:
        for name, x in (node.get("files") or {}).items():
            if name in ("..", ".", "") or "/" in name or "\\" in name or ":" in name or depth > 60:
                continue
            if "files" in x:
                walk(x, pre + name + "/", depth + 1)
            elif "offset" in x and not x.get("unpacked"):
                out[pre + name] = (int(x["offset"]), int(x.get("size") or 0))
    walk(tree, "", 0)
    return out, 8 + size


CODE = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".vue", ".md", ".sql")


def write_asar(path: Path, out: Path, limit: int = 4000, max_size: int = 8 << 20) -> dict:
    """The app's own code out of app.asar. -> {"files", "libs": {package: version}, "package": package.json}"""
    files, base = asar_files(path)
    n, libs, pkg = 0, {}, {}
    with open(path, "rb") as f:
        for name, (off, size) in sorted(files.items()):
            m = re.fullmatch(r"(?:.*/)?node_modules/((?:@[^/]+/)?[^/]+)/package\.json", name)
            if m or name == "package.json":
                f.seek(base + off)
                try:
                    d = json.loads(f.read(min(size, 1 << 20)))
                except ValueError:
                    d = {}
                if m:
                    libs[m.group(1)] = str(d.get("version") or "")
                else:
                    pkg = d if isinstance(d, dict) else {}
            if "node_modules/" in name or not name.lower().endswith(CODE) or size > max_size or n >= limit:
                continue
            dst = out.joinpath(*(re.sub(r'[<>:"|?*]', "_", x) for x in name.split("/")))
            f.seek(base + off)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(f.read(size))
            n += 1
    return {"files": n, "libs": libs, "package": pkg}


def copy_code(src: Path, out: Path, limit: int = 4000) -> dict:
    """The same for an app that lies unpacked in resources/app."""
    import shutil
    n, libs = 0, {}
    for dp, dns, fns in os.walk(src):
        rel = os.path.relpath(dp, src).replace("\\", "/")
        if "node_modules" in dns:
            nm = Path(dp) / "node_modules"
            libs.update({d.name: "" for d in list(nm.iterdir())[:400] if d.is_dir() and not d.name.startswith((".", "@"))})
            dns.remove("node_modules")
        for fn in fns:
            if fn.lower().endswith(CODE) and n < limit and os.path.getsize(os.path.join(dp, fn)) < (8 << 20):
                d = out / rel
                d.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(os.path.join(dp, fn), d / fn)
                n += 1
    try:
        pkg = json.loads((src / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pkg = {}
    return {"files": n, "libs": libs, "package": pkg if isinstance(pkg, dict) else {}}


# ---------- Android manifest (binary XML) ----------
def apk_names(data: bytes) -> list[str]:
    """[package of the app, its application class] from a compiled AndroidManifest.xml. ValueError when it is not one."""
    try:
        if struct.unpack_from("<H", data, 0)[0] != 3:
            raise ValueError("not a compiled manifest")
        strings, found, pos = [], {}, struct.unpack_from("<H", data, 2)[0]
        while pos + 8 <= len(data):
            kind, _, size = struct.unpack_from("<HHI", data, pos)
            if size < 8:
                break
            if kind == 1 and not strings:
                n, _, flags, start = struct.unpack_from("<IIII", data, pos + 8)
                for i in range(min(n, 100_000)):
                    p = pos + start + struct.unpack_from("<I", data, pos + 28 + 4 * i)[0]
                    if flags & 0x100:  # UTF-8: length in characters, then in bytes; long ones take two bytes
                        p += 2 if data[p] & 0x80 else 1
                        ln = data[p]
                        ln, p = (((ln & 0x7F) << 8) | data[p + 1], p + 2) if ln & 0x80 else (ln, p + 1)
                        strings.append(data[p:p + ln].decode("utf-8", "replace"))
                    else:
                        ln = struct.unpack_from("<H", data, p)[0]
                        strings.append("" if ln & 0x8000 else data[p + 2:p + 2 + ln * 2].decode("utf-16-le", "replace"))
            elif kind == 0x102:
                tag, at, asize, count = struct.unpack_from("<IHHH", data, pos + 20)
                if strings[tag] in ("manifest", "application"):
                    for i in range(count):
                        _, name, raw = struct.unpack_from("<III", data, pos + 16 + at + i * asize)
                        if raw < len(strings):
                            found.setdefault((strings[tag], strings[name]), strings[raw])
                if strings[tag] == "application":
                    break
            pos += size
    except (struct.error, IndexError) as e:
        raise ValueError(f"damaged manifest: {e}") from None
    pkg, cls = found.get(("manifest", "package"), ""), found.get(("application", "name"), "")
    return [pkg, pkg + cls if cls.startswith(".") else cls]
