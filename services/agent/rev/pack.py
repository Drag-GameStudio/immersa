"""Writes the archives programs are packed in: PyInstaller, Electron (asar), .NET one-file. Each function makes the new file from the old one and the changed contents; what was not changed keeps its bytes.
unpack.py reads the same formats."""
from __future__ import annotations

import hashlib
import json
import marshal
import os
import re
import shutil
import struct
import zlib
from pathlib import Path

from . import unpack as U


class PackError(RuntimeError):
    pass


# ---------------- PE and ELF details a changed file needs ----------------
def unsign(data: bytearray) -> bool:
    """Removes the digital signature of a Windows program: it is not valid for a changed file. -> True when there was one"""
    if data[:2] != b"MZ":
        return False
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return False
    opt = pe + 24
    d = opt + (112 if struct.unpack_from("<H", data, opt)[0] == 0x20B else 96) + 8 * 4
    off, size = struct.unpack_from("<II", data, d)
    if not off or not size:
        return False
    struct.pack_into("<II", data, d, 0, 0)
    if off + size >= len(data):
        del data[off:]
    return True


# ---------------- PyInstaller ----------------
def _entries(data) -> tuple[int, int, list]:
    pos = U.pyinstaller_cookie(data)
    if pos < 0:
        raise PackError("not a PyInstaller program")
    _, length, toc, toc_len, _ver, _lib = struct.unpack("!8sIIII64s", data[pos:pos + 88])
    start = pos + 88 - length
    raw, i, out = data[start + toc:start + toc + toc_len], 0, []
    while i + 18 <= len(raw):
        size, off, clen, ulen, comp, kind = struct.unpack("!IIIIBc", raw[i:i + 18])
        if size < 18:
            raise PackError("damaged archive")
        out.append([raw[i + 18:i + size], kind, bytes(data[start + off:start + off + clen]), ulen, comp])
        i += size
    return start, pos, out


def _name(raw: bytes) -> str:
    return raw.split(b"\0")[0].decode("utf-8", "replace")


def _code(blob: bytes) -> bytes:
    """A module without the 16 bytes a .pyc file has in front of the code."""
    return blob[16:] if blob[2:4] == b"\r\n" else blob


def pyinstaller_code(data) -> tuple[tuple, dict[str, bytes], dict[str, bytes]]:
    """(Python version, {script: code}, {module: code}), the code as it lies in the archive (marshal)."""
    _s, pos, ents = _entries(data)
    v = struct.unpack("!I", data[pos + 20:pos + 24])[0]
    scripts, mods = {}, {}
    for raw, kind, blob, _u, comp in ents:
        if kind == b"s":
            scripts[_name(raw)] = _code(zlib.decompress(blob) if comp else blob)
        elif kind in (b"z", b"Z"):
            z = zlib.decompress(blob) if comp else blob
            for name, (_t, p, n) in _toc(z):
                try:
                    mods[name] = _code(zlib.decompress(z[p:p + n]))
                except zlib.error:
                    continue
    return ((v // 100, v % 100) if v >= 100 else (v // 10, v % 10)), scripts, mods


def _toc(z: bytes) -> list:
    toc = U._Marshal(z[struct.unpack("!i", z[8:12])[0]:], (3, 8)).obj()
    toc = list(toc.items()) if isinstance(toc, dict) else list(toc)
    return [(n.decode() if isinstance(n, bytes) else n, tuple(v)) for n, v in toc]


def pyinstaller(data: bytes, scripts: dict[str, bytes], modules: dict[str, bytes]) -> bytes:
    start, pos, ents = _entries(data)
    left = set(scripts) | set(modules)
    body, toc = b"", b""
    for e in ents:
        raw, kind, blob, ulen, comp = e
        if kind == b"s" and _name(raw) in scripts:
            new = scripts[_name(raw)]
            left.discard(_name(raw))
            blob, ulen = (zlib.compress(new, 9) if comp else new), len(new)
        elif kind in (b"z", b"Z") and modules:
            z = zlib.decompress(blob) if comp else blob
            rows, cut = _toc(z), struct.unpack("!i", z[8:12])[0]
            add, out = b"", []
            for name, (t, p, n) in rows:
                if name in modules:
                    head = zlib.decompress(z[p:p + n])
                    m = zlib.compress((head[:16] if head[2:4] == b"\r\n" else b"") + modules[name], 9)
                    out.append((name, (t, cut + len(add), len(m))))
                    add += m
                    left.discard(name)
                else:
                    out.append((name, (t, p, n)))
            z = z[:8] + struct.pack("!i", cut + len(add)) + z[12:cut] + add + marshal.dumps(out, 2)
            blob, ulen = (zlib.compress(z, 9) if comp else z), len(z)
        toc += struct.pack("!IIIIBc", 18 + len(raw), len(body), len(blob), ulen, comp, kind) + raw
        body += blob
    if left:
        raise PackError("not in the program: " + ", ".join(sorted(left)))
    cookie = bytearray(data[pos:pos + 88])
    struct.pack_into("!III", cookie, 8, len(body) + len(toc) + 88, len(body), len(toc))
    out = bytearray(data[:start]) + body + toc + cookie
    tail = data[pos + 88:]
    if data[:4] == b"\x7fELF":  # the list of sections lies behind the archive
        grow, is64 = len(out) - (pos + 88), data[4] == 2
        at, fmt = (0x28, "<Q") if is64 else (0x20, "<I")
        sh = struct.unpack_from(fmt, out, at)[0]
        if sh >= pos + 88:
            struct.pack_into(fmt, out, at, sh + grow)
        out += tail
    elif data[:2] == b"MZ":
        signed = bytearray(data)
        out = out if not unsign(signed) else _nosign(out)
    else:
        out += tail
    return bytes(out)


def _nosign(out: bytearray) -> bytearray:
    pe = struct.unpack_from("<I", out, 0x3C)[0]
    opt = pe + 24
    struct.pack_into("<II", out, opt + (112 if struct.unpack_from("<H", out, opt)[0] == 0x20B else 96) + 32, 0, 0)
    return out


# ---------------- Electron ----------------
def _tree(path: Path) -> tuple[dict, int, bytes]:
    with open(path, "rb") as f:
        head = f.read(16)
        if len(head) < 16 or struct.unpack("<I", head[:4])[0] != 4:
            raise PackError("not an asar archive")
        _, size, _, jlen = struct.unpack("<IIII", head)
        raw = f.read(jlen)
    return json.loads(raw), 8 + size, raw


def _integrity(data: bytes) -> dict:
    size = 4 << 20
    return {"algorithm": "SHA256", "hash": hashlib.sha256(data).hexdigest(), "blockSize": size, "blocks": [hashlib.sha256(data[i:i + size]).hexdigest() for i in range(0, max(len(data), 1), size)]}


def asar(src: Path, dst: Path, changes: dict[str, bytes]) -> tuple[str, str]:
    """Writes the archive with the changed and new files. -> SHA-256 of the old and of the new list of files (Electron may check it)."""
    tree, base, raw = _tree(src)
    changes = dict(changes)
    order: list[tuple[dict, str]] = []

    def walk(node: dict, pre: str) -> None:
        for name, x in (node.get("files") or {}).items():
            if "files" in x:
                walk(x, pre + name + "/")
            elif "offset" in x and not x.get("unpacked"):
                order.append((x, pre + name))
            elif pre + name in changes:
                raise PackError(f"{pre + name} lies outside the archive (unpacked) and cannot be changed this way")
    walk(tree, "")
    checks = any("integrity" in x for x, _ in order)
    old = {n: (int(x["offset"]), int(x.get("size") or 0)) for x, n in order}
    new = [n for n in changes if n not in old]
    for n in new:
        node = tree
        *dirs, last = n.split("/")
        for d in dirs:
            node = node["files"].setdefault(d, {"files": {}})
            if "files" not in node:
                raise PackError(f"{n}: {d} is a file")
        node["files"][last] = x = {}
        order.append((x, n))
    order.sort(key=lambda t: old.get(t[1], (1 << 60, 0))[0])
    at = 0
    for x, n in order:
        size = len(changes[n]) if n in changes else old[n][1]
        x["size"], x["offset"] = size, str(at)
        if n in changes and checks:
            x["integrity"] = _integrity(changes[n])
        at += size
    j = json.dumps(tree, separators=(",", ":"), ensure_ascii=False).encode()
    pad = -len(j) % 4
    with open(src, "rb") as f, open(dst, "wb") as o:
        o.write(struct.pack("<IIII", 4, 8 + len(j) + pad, 4 + len(j) + pad, len(j)) + j + b"\0" * pad)
        for _x, n in order:
            if n in changes:
                o.write(changes[n])
                continue
            off, size = old[n]
            f.seek(base + off)
            while size:
                b = f.read(min(size, 1 << 20))
                if not b:
                    raise PackError("the archive is shorter than its list of files says")
                o.write(b)
                size -= len(b)
    return hashlib.sha256(raw).hexdigest(), hashlib.sha256(j).hexdigest()


def asar_same(a: Path, b: Path, changes) -> int:
    """How many files are byte for byte the same; PackError when a file that was not changed differs."""
    x, xb = U.asar_files(a)
    y, yb = U.asar_files(b)
    n = 0
    with open(a, "rb") as f, open(b, "rb") as g:
        for name, (off, size) in x.items():
            if name in changes:
                continue
            f.seek(xb + off)
            g.seek(yb + y.get(name, (0, 0))[0])
            if name not in y or y[name][1] != size or f.read(size) != g.read(size):
                raise PackError(f"changed by accident while writing: {name}")
            n += 1
    return n


# ---------------- .NET one-file ----------------
MARK = hashlib.sha256(b".net core bundle\n").digest()  # every one-file .NET program carries this mark next to the place of its list of files


class _Bundle:
    """The list of files at the end of a one-file program (HostModel, versions 1, 2 and 6)."""

    def __init__(self, data):
        m = data.find(MARK)
        if m < 8:
            raise PackError("not a one-file .NET program")
        self.at = m - 8
        self.pos = i = struct.unpack_from("<q", data, self.at)[0]
        if not 0 < i < len(data) - 12:
            raise PackError("not a one-file .NET program")
        self.major, self.minor, n = struct.unpack_from("<IIi", data, i)
        i += 12
        if self.major not in (1, 2, 6) or not 0 < n < 20000:
            raise PackError(f"a one-file format this version does not know ({self.major}.{self.minor})")

        def text() -> str:
            nonlocal i
            ln = shift = 0
            while True:
                b = data[i]
                i += 1
                ln |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            i += ln
            return bytes(data[i - ln:i]).decode("utf-8")
        self.id = text()
        self.head = bytes(data[i:i + 40]) if self.major >= 2 else b""  # where deps.json and runtimeconfig.json are, flags
        i += len(self.head)
        self.files = []
        for _ in range(n):
            off, size = struct.unpack_from("<qq", data, i)
            i += 16
            packed = 0
            if self.major >= 6:
                packed = struct.unpack_from("<q", data, i)[0]
                i += 8
            kind = data[i]
            i += 1
            self.files.append([text(), kind, off, size, packed])
        self.end = i

    def read(self, data, name: str) -> bytes:
        for n, _k, off, size, packed in self.files:
            if n == name:
                return zlib.decompress(data[off:off + packed], -15) if packed else bytes(data[off:off + size])
        raise PackError(f"{name} is not in the program")

    def write(self) -> bytes:
        def text(s: str) -> bytes:
            b, n, out = s.encode(), len(s.encode()), bytearray()
            while n >= 0x80:
                out.append(n & 0x7F | 0x80)
                n >>= 7
            return bytes(out) + bytes([n]) + b
        out = struct.pack("<IIi", self.major, self.minor, len(self.files)) + text(self.id) + self.head
        for name, kind, off, size, packed in self.files:
            out += struct.pack("<qq", off, size) + (struct.pack("<q", packed) if self.major >= 6 else b"") + bytes([kind]) + text(name)
        return out


def bundle_files(data) -> list[str]:
    return [f[0] for f in _Bundle(data).files]


def bundle_read(data, name: str) -> bytes:
    return _Bundle(data).read(data, name)


def bundle(data: bytes, changes: dict[str, bytes]) -> bytes:
    """The new contents go to the end of the file, then a new list of files; everything else stays where it was."""
    out = bytearray(data)
    unsign(out)
    b = _Bundle(out)
    left = set(changes)
    for f in b.files:
        if f[0] in changes:
            out += b"\0" * (-len(out) % 4096)
            f[2], f[3], f[4] = len(out), len(changes[f[0]]), 0
            out += changes[f[0]]
            left.discard(f[0])
    if left:
        raise PackError("not in the program: " + ", ".join(sorted(left)))
    out += b"\0" * (-len(out) % 16)
    struct.pack_into("<q", out, b.at, len(out))
    out += b.write()
    return bytes(out)


# ---------------- .jar ----------------
def jar(src: Path, dst: Path, changes: dict[str, bytes]) -> tuple[int, bool]:
    """-> (files that stayed the same, was the archive signed). A signature of the maker is not valid for a changed file, so it is taken out."""
    import zipfile
    left, n = dict(changes), 0
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as o:
        signed = [i.filename for i in z.infolist() if re.fullmatch(r"META-INF/[^/]+\.(SF|RSA|DSA|EC)", i.filename, re.I)]
        seen = set()
        for i in z.infolist():
            if i.filename in signed or i.filename in seen:
                continue
            seen.add(i.filename)
            body = z.read(i)
            if i.filename in left:
                body = left.pop(i.filename)
            elif i.filename.upper() == "META-INF/MANIFEST.MF" and signed:
                body = re.split(rb"\r?\n\r?\n", body, maxsplit=1)[0] + b"\r\n\r\n"  # the checksums of the single files belonged to the signature
            else:
                n += 1
            o.writestr(i, body, compress_type=i.compress_type)
        for name, body in left.items():
            o.writestr(name, body)
    return n, bool(signed)


def copy_program(src: Path, dst: Path, say=None) -> None:
    """A copy of the whole program folder; the program itself is never written to."""
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True, exist_ok=True)
    for dp, dns, fns in os.walk(src):
        rel = os.path.relpath(dp, src)
        out = dst if rel == "." else dst / rel
        out.mkdir(parents=True, exist_ok=True)
        dns[:] = [d for d in dns if not (Path(dp) / d).resolve().is_relative_to(dst.resolve())]
        for f in fns:
            shutil.copy2(Path(dp) / f, out / f, follow_symlinks=True)
