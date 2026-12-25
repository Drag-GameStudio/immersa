"""Changes in machine code (C, C++, Rust, Go, Delphi). The program as a whole cannot be compiled again: its source code is gone. What can be done, and is done here:
  texts   a text is replaced; a longer one gets a new place and the code that uses the old one is pointed to it
  bytes   single instructions or numbers, given with the old bytes, so a mistake cannot hit the wrong place
  *.c     a function is written anew in C: it is compiled, put into a new section, and the old function starts with a jump to it
Everything outside the changed places stays byte for byte the same; that is checked at the end."""
from __future__ import annotations

import json
import re
import struct
import subprocess
from pathlib import Path

from . import tools as T
from .pack import unsign


class MachineError(RuntimeError):
    pass


HEAD_ROOM = 0x1000

NOTE = re.compile(r"^\s*//\s*(replace|original)\s+(0x[0-9a-fA-F]+)\s*$")
HEAD = """/* added by Immersa in front of your code */
typedef signed char int8_t; typedef unsigned char uint8_t; typedef short int16_t; typedef unsigned short uint16_t; typedef int int32_t; typedef unsigned int uint32_t; typedef long long int64_t; typedef unsigned long long uint64_t;
typedef __SIZE_TYPE__ size_t; typedef __PTRDIFF_TYPE__ ptrdiff_t; typedef __INTPTR_TYPE__ intptr_t; typedef __UINTPTR_TYPE__ uintptr_t;
#define NULL ((void*)0)
typedef unsigned char undefined; typedef unsigned char undefined1; typedef unsigned short undefined2; typedef unsigned int undefined4; typedef unsigned long long undefined8; typedef unsigned char byte; typedef unsigned int uint; typedef unsigned short ushort; typedef long long longlong; typedef unsigned long long ulonglong;
"""
MEM = {  # what a compiler calls by itself; used when the program has no such function
    "memcpy": "void *memcpy(void *d, const void *s, __SIZE_TYPE__ n) { volatile unsigned char *a = d; const unsigned char *b = s; while (n--) *a++ = *b++; return d; }",
    "memmove": "void *memmove(void *d, const void *s, __SIZE_TYPE__ n) { volatile unsigned char *a = d; const unsigned char *b = s; if ((unsigned char *)d < b) while (n--) *a++ = *b++; else while (n--) a[n] = b[n]; return d; }",
    "memset": "void *memset(void *d, int c, __SIZE_TYPE__ n) { volatile unsigned char *a = d; while (n--) *a++ = (unsigned char)c; return d; }",
    "memcmp": "int memcmp(const void *x, const void *y, __SIZE_TYPE__ n) { const unsigned char *a = x, *b = y; for (; n--; a++, b++) if (*a != *b) return *a - *b; return 0; }",
    "strlen": "__SIZE_TYPE__ strlen(const char *s) { const volatile char *p = s; while (*p) p++; return p - s; }",
}


# ---------------- the program ----------------
class Image:
    """A program file with what is needed to change it: addresses, sections, imports, relocations."""

    def __init__(self, data: bytes):
        self.d, self.touched, self.notes = bytearray(data), [], []
        self.size0 = len(data)
        self.imports: dict[str, int] = {}  # name -> address of the pointer the loader fills in
        self.relocs: list[tuple[int, int, int]] = []  # (address, type, place of the entry in the file)
        if data[:2] == b"MZ":
            self._pe()
        elif data[:4] == b"\x7fELF":
            self._elf()
        else:
            raise MachineError("only Windows and Linux programs can be changed")

    # ---- Windows
    def _pe(self) -> None:
        import pefile
        self.kind = "pe"
        if unsign(self.d):
            self.notes.append("The digital signature of the maker was removed: it is not valid for a changed file. Windows may show “unknown publisher”.")
        self.size0 = len(self.d)
        pe = pefile.PE(data=bytes(self.d), fast_load=True)
        m = pe.FILE_HEADER.Machine
        if m not in (0x14C, 0x8664):
            raise MachineError("only programs for Intel / AMD processors can be changed")
        self.bits, self.base = 64 if m == 0x8664 else 32, pe.OPTIONAL_HEADER.ImageBase
        self.sections = [(self.base + s.VirtualAddress, max(s.Misc_VirtualSize, 1), s.PointerToRawData, s.SizeOfRawData, bool(s.Characteristics & 0x20000000)) for s in pe.sections]
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY[x] for x in ("IMAGE_DIRECTORY_ENTRY_IMPORT", "IMAGE_DIRECTORY_ENTRY_BASERELOC")])
        for lib in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            for i in lib.imports:
                if i.name:
                    self.imports.setdefault(i.name.decode("latin-1"), i.address)
        for blk in getattr(pe, "DIRECTORY_ENTRY_BASERELOC", []):
            for e in blk.entries:
                if e.type:
                    self.relocs.append((self.base + e.rva, e.type, e.struct.get_file_offset()))
        self.pe_off = pe.DOS_HEADER.e_lfanew
        self.overlay = pe.get_overlay_data_start_offset()
        self.align, self.file_align = pe.OPTIONAL_HEADER.SectionAlignment, pe.OPTIONAL_HEADER.FileAlignment
        self.aslr = bool(pe.OPTIONAL_HEADER.DllCharacteristics & 0x40)
        self.top = max(a + (s + self.align - 1) // self.align * self.align for a, s, *_ in self.sections)
        pe.close()

    # ---- Linux
    def _elf(self) -> None:
        import io

        from elftools.elf.elffile import ELFFile
        self.kind = "elf"
        e = ELFFile(io.BytesIO(bytes(self.d)))
        if e.header.e_machine not in ("EM_386", "EM_X86_64"):
            raise MachineError("only programs for Intel / AMD processors can be changed")
        self.bits, self.base = e.elfclass, 0
        self.aslr = e.header.e_type == "ET_DYN"
        seg = [s for s in e.iter_segments() if s.header.p_type == "PT_LOAD"]
        self.sections = [(s.header.p_vaddr, s.header.p_memsz, s.header.p_offset, s.header.p_filesz, bool(s.header.p_flags & 1)) for s in seg]
        self.align, self.file_align = 0x1000, 0x1000
        low = self.sections[0][0] - self.sections[0][2]  # behind everything in memory and in the file; in front: room for the table of segments
        self.top = max(max((a + s + 0xFFF) // 0x1000 * 0x1000 for a, s, *_ in self.sections), (low + len(self.d) + 0xFFF) // 0x1000 * 0x1000) + HEAD_ROOM
        self.overlay = None
        from elftools.elf.relocation import RelocationSection
        jump = (6, 7)  # GLOB_DAT, JUMP_SLOT: the same numbers for 32 and 64 bits
        for s in e.iter_sections():
            if isinstance(s, RelocationSection) and s.header.sh_link:
                sym = e.get_section(s.header.sh_link)
                for r in s.iter_relocations():
                    if r["r_info_type"] in jump and r["r_info_sym"] and sym.get_symbol(r["r_info_sym"])["st_info"]["type"] in ("STT_FUNC", "STT_NOTYPE", "STT_GNU_IFUNC"):
                        self.imports.setdefault(sym.get_symbol(r["r_info_sym"]).name, r["r_offset"])

    def off(self, addr: int) -> int:
        for a, vs, off, size, _x in self.sections:
            if a <= addr < a + min(size, max(vs, size)):
                return off + addr - a
        raise MachineError(f"address 0x{addr:x} is not in the file")

    def addr(self, off: int) -> int:
        for a, _vs, o, size, _x in self.sections:
            if o <= off < o + size:
                return a + off - o
        return 0

    def put(self, off: int, new: bytes) -> None:
        self.d[off:off + len(new)] = new
        self.touched.append((off, off + len(new)))

    def drop_relocs(self, addr: int, n: int) -> None:
        """Windows must not “correct” an address inside the bytes that are now something else."""
        for a, t, at in self.relocs:
            if addr - (7 if t == 10 else 3) <= a < addr + n:
                old = struct.unpack_from("<H", self.d, at)[0]
                self.put(at, struct.pack("<H", old & 0xFFF))

    def add(self, code: bytes, data: bytes, at: int, data_at: int) -> None:
        """Two new sections: code and texts (read, run) and variables (read, write)."""
        parts = [(at, code, True)] + ([(data_at, data, False)] if data else [])
        if self.kind == "elf":
            return self._segments(parts)
        p = self.pe_off
        n = struct.unpack_from("<H", self.d, p + 6)[0]
        opt = p + 24
        table = opt + struct.unpack_from("<H", self.d, p + 20)[0]
        head = struct.unpack_from("<I", self.d, opt + 60)[0]
        first = min(s[2] for s in self.sections if s[2])
        if table + (n + len(parts)) * 40 > min(head, first) or any(self.d[table + n * 40:table + (n + len(parts)) * 40]):
            raise MachineError("there is no room for a new section in this file")
        if self.overlay is not None:
            self.notes.append("The program carries data behind its code (an installer or an archive). If it does not find them after the change, undo the change of its functions.")
        for k, (addr, body, run) in enumerate(parts):
            self.d += b"\0" * (-len(self.d) % self.file_align)
            off, size = len(self.d), (len(body) + self.file_align - 1) // self.file_align * self.file_align
            self.d += body + b"\0" * (size - len(body))
            self.put(table + (n + k) * 40, struct.pack("<8sIIIIIIHHI", b".im" + (b"code" if run else b"data"), len(body), addr - self.base, size, off, 0, 0, 0, 0, 0x60000020 if run else 0xC0000040))
        self.put(p + 6, struct.pack("<H", n + len(parts)))
        last, body, _ = parts[-1]
        self.put(opt + 56, struct.pack("<I", (last - self.base + len(body) + self.align - 1) // self.align * self.align))

    def _segments(self, parts: list) -> None:
        """Linux: the table of segments has no free rows, so a longer copy of it goes to the front of the new code."""
        big = self.bits == 64
        row = 56 if big else 32
        at, num = struct.unpack_from("<Q" if big else "<I", self.d, 0x20 if big else 0x1C)[0], struct.unpack_from("<H", self.d, 0x38 if big else 0x2C)[0]
        rows = [bytearray(self.d[at + i * row:at + (i + 1) * row]) for i in range(num)]
        loads = [i for i, r in enumerate(rows) if struct.unpack_from("<I", r)[0] == 1]
        a0, _s, o0, *_ = self.sections[0]
        need = (num + len(parts)) * row
        if need > HEAD_ROOM:
            raise MachineError("there is no room for a new section in this file")
        # the place in the file and the address must have the same distance as in the first segment: the system finds the table that way
        first = parts[0][0] - HEAD_ROOM - a0 + o0
        if first - len(self.d) > 256 << 20:
            raise MachineError("this program reserves too much memory for a new section")
        self.d += b"\0" * max(0, first - len(self.d))
        new = []
        for k, (addr, body, run) in enumerate(parts):
            addr, body = (addr - HEAD_ROOM, bytes(HEAD_ROOM) + body) if k == 0 else (addr, body)
            off = addr - a0 + o0
            self.d += b"\0" * (off - len(self.d)) + body
            flags = 5 if run else 6
            new.append(bytearray(struct.pack("<IIQQQQQQ", 1, flags, off, addr, addr, len(body), len(body), 0x1000) if big else struct.pack("<IIIIIIII", 1, off, addr, addr, len(body), len(body), flags, 0x1000)))
        for r in rows:
            if struct.unpack_from("<I", r)[0] == 6:  # the table describes itself
                r[:] = struct.pack("<IIQQQQQQ", 6, 4, first, parts[0][0] - HEAD_ROOM, parts[0][0] - HEAD_ROOM, need, need, 8) if big else struct.pack("<IIIIIIII", 6, first, parts[0][0] - HEAD_ROOM, parts[0][0] - HEAD_ROOM, need, need, 4, 4)
        rows[loads[-1] + 1:loads[-1] + 1] = new
        self.put(first, b"".join(rows))
        self.put(0x20 if big else 0x1C, struct.pack("<Q" if big else "<I", first))
        self.put(0x38 if big else 0x2C, struct.pack("<H", len(rows)))

    def fixed(self) -> None:
        """The program is loaded where it was linked to: needed when the new code contains absolute addresses."""
        if self.kind == "elf" and self.aslr:
            raise MachineError("the new code contains tables of addresses, which this program cannot load. Write it without arrays of texts or of functions.")
        if self.kind == "pe" and struct.unpack_from("<H", self.d, self.pe_off + 22)[0] & 0x2000:
            raise MachineError("a new function with absolute addresses cannot go into a library (.dll): Windows may load it at another place. " + ("In a 32-bit library only texts and bytes can be changed" if self.bits == 32 else "Write it without arrays of texts or of functions"))
        if self.kind == "pe" and self.aslr:
            at = self.pe_off + 24 + 70
            self.put(at, struct.pack("<H", struct.unpack_from("<H", self.d, at)[0] & ~0x60))
            self.notes.append("The program is now always loaded at the same address (the new code needs it).")

    def finish(self) -> bytes:
        if self.kind == "pe":
            at = self.pe_off + 24 + 64
            struct.pack_into("<I", self.d, at, 0)
            total = 0
            b = bytes(self.d) + b"\0" * (-len(self.d) % 4)
            for (v,) in struct.iter_unpack("<I", b):
                total += v
            while total >> 16:
                total = (total & 0xFFFF) + (total >> 16)
            self.put(at, struct.pack("<I", total + len(self.d)))
        return bytes(self.d)


# ---------------- texts ----------------
def text(img: Image, t: dict, fixed: bool, extra: list) -> str:
    old, new = str(t.get("old") or ""), str(t.get("new") if t.get("new") is not None else "")
    if not old or "\0" in old + new:
        raise MachineError("a change of a text needs “old” and “new”")
    hits = []
    for enc in ("utf-8", "utf-16-le"):
        b, i = old.encode(enc), -1
        if t.get("at") is not None:
            i = int(str(t["at"]), 0)
            hits += [(i, enc)] if bytes(img.d[i:i + len(b)]) == b else []
            continue
        while (i := img.d.find(b, i + 1)) >= 0 and len(hits) < 50:
            z = 1 if enc == "utf-8" else 2
            whole = fixed or img.d[i + len(b):i + len(b) + z] == b"\0" * z and (z == 2 or i == 0 or img.d[i - 1] < 32 or img.d[i - 1] >= 127)
            if whole:
                hits.append((i, enc))
    if not hits:
        raise MachineError(f"the text “{old[:60]}” was not found" + (" at this place" if t.get("at") is not None else " as a whole text. Take it exactly as `immersa-re strings` shows it"))
    if len(hits) > 1 and not t.get("all"):
        raise MachineError(f"the text “{old[:60]}” is in the file {len(hits)} times: " + ", ".join(hex(h[0]) for h in hits[:12]) + ". Say which one with “at”, or “all”: true")
    for i, enc in hits:
        a, b = old.encode(enc), new.encode(enc)
        if len(b) <= len(a):
            img.put(i, b + (" ".encode(enc) if fixed else b"\0") * ((len(a) - len(b)) // (len(" ".encode(enc)) if fixed else 1)))
            continue
        if fixed:
            raise MachineError(f"“{new[:60]}” is longer than the old text. In a Go or Rust program a text cannot become longer: its length is in the code")
        uses = _uses(img, img.addr(i))
        if not uses:
            raise MachineError(f"“{new[:60]}” is longer than the old text, and the place that uses the text was not found. Make it at most {len(a) // (1 if enc == 'utf-8' else 2)} characters long")
        extra.append((b + b"\0\0", uses))
    return f"text “{old[:50]}” → “{new[:50]}”"


def _uses(img: Image, addr: int) -> list[tuple[int, str]]:
    """Places in the code and in tables that point to an address: (place in the file, how)."""
    if not addr:
        return []
    out = [(img.off(a), "abs64" if t == 10 else "abs32") for a, t, _ in img.relocs if t in (3, 10) and int.from_bytes(img.d[img.off(a):img.off(a) + (8 if t == 10 else 4)], "little") == addr]
    for _a, _vs, off, size, run in img.sections if not img.aslr and not img.relocs and addr < 1 << 31 else []:
        if run:  # always loaded at one address: `mov reg, address` or `push address`
            code = bytes(img.d[off:off + size])
            i, b = -1, struct.pack("<I", addr)
            while (i := code.find(b, i + 1)) > 0:
                if 0xB8 <= code[i - 1] <= 0xBF or code[i - 1] == 0x68 or i > 1 and code[i - 2] in (0xC7, 0x48) and code[i - 1] & 0xF8 == 0xC0:
                    out.append((off + i, "abs32"))
    if img.bits == 64:
        for a, _vs, off, size, run in img.sections:
            if run:
                for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", bytes(img.d[off:off + size])):
                    p = m.start() + 3
                    if p + 4 <= size and a + p + 4 + struct.unpack_from("<i", img.d, off + p)[0] == addr:
                        out.append((off + p, "rel32"))
    return out


# ---------------- C functions ----------------
class _Obj:
    """An object file of the C compiler: sections, symbols, relocations — the same for Windows (COFF) and Linux (ELF)."""

    def __init__(self, raw: bytes):
        self.sec, self.sym, self.rel = [], [], []  # (name, bytes, size, write, run) / (name, section or None, value) / (section, offset, type, symbol, addend)
        (self._elf if raw[:4] == b"\x7fELF" else self._coff)(raw)

    def _coff(self, d: bytes) -> None:
        n, symat, nsym = struct.unpack_from("<H", d, 2)[0], *struct.unpack_from("<II", d, 8)
        strs = symat + nsym * 18
        cut = lambda at: d[strs + at:d.index(b"\0", strs + at)].decode("latin-1")  # noqa: E731
        for k in range(n):
            nm, _vs, _va, size, off, roff, _l, nrel, _nl, ch = struct.unpack_from("<8sIIIIIIHHI", d, 20 + k * 40)
            nm = nm.rstrip(b"\0").decode("latin-1")
            nm = cut(int(nm[1:])) if nm.startswith("/") else nm
            drop = bool(ch & 0xA00) or nm.startswith((".pdata", ".xdata", ".debug", ".llvm", ".comment"))
            bss = bool(ch & 0x80)
            self.sec.append((nm, b"" if bss else d[off:off + size], 0 if drop else size, bool(ch & 0x80000000), bool(ch & 0x20000000), max(1, 1 << (((ch >> 20) & 15) - 1) if (ch >> 20) & 15 else 16)))
            for r in range(nrel if not drop else 0):
                va, s, t = struct.unpack_from("<IIH", d, roff + r * 10)
                self.rel.append((k, va, ("c", t), s, None))
        k = 0
        while k < nsym:
            raw, val, sec, _ty, cls, aux = struct.unpack_from("<8sIhHBB", d, symat + k * 18)
            nm = cut(struct.unpack("<I", raw[4:])[0]) if raw[:4] == b"\0\0\0\0" else raw.rstrip(b"\0").decode("latin-1")
            self.sym.append((nm, sec - 1 if sec > 0 else None, val))
            self.sym += [("", None, 0)] * aux
            k += 1 + aux

    def _elf(self, d: bytes) -> None:
        import io

        from elftools.elf.elffile import ELFFile
        from elftools.elf.relocation import RelocationSection
        e = ELFFile(io.BytesIO(d))
        for s in e.iter_sections():
            h = s.header
            keep = bool(h.sh_flags & 2) and not s.name.startswith(".eh_frame")
            self.sec.append((s.name, b"" if h.sh_type == "SHT_NOBITS" else s.data(), h.sh_size if keep else 0, bool(h.sh_flags & 1), bool(h.sh_flags & 4), max(1, h.sh_addralign)))
        for s in e.get_section_by_name(".symtab").iter_symbols():
            i = s.entry.st_shndx
            self.sym.append((s.name, i if isinstance(i, int) else None, s.entry.st_value))
        for s in e.iter_sections():
            if isinstance(s, RelocationSection) and self.sec[s.header.sh_info][2]:
                for r in s.iter_relocations():
                    self.rel.append((s.header.sh_info, r["r_offset"], ("e" if e.elfclass == 64 else "i", r["r_info_type"]), r["r_info_sym"], r["r_addend"] if s.is_RELA() else None))


def compile_c(img: Image, src: str, name: str, work: Path, hold=None) -> _Obj:
    f, o = work / "patch.c", work / "patch.o"
    f.write_text(HEAD + f'#line 1 "{name}"\n' + src, encoding="utf-8")
    o.unlink(missing_ok=True)
    target = ("x86_64" if img.bits == 64 else "x86") + ("-windows-gnu" if img.kind == "pe" else "-linux-musl")
    env = {**T.env(work / "home"), "ZIG_GLOBAL_CACHE_DIR": str(work / "zig"), "ZIG_LOCAL_CACHE_DIR": str(work / "zig")}
    p = subprocess.run([str(T.path("zig")), "cc", "-target", target, "-c", "-O1", "-ffreestanding", "-fno-stack-protector", "-fno-sanitize=all", "-fno-asynchronous-unwind-tables", "-fno-jump-tables", "-fno-builtin", "-mno-stack-arg-probe" if img.kind == "pe" else "-fPIC", "-fvisibility=hidden",
                        "-w", "-g0", "-std=gnu11", str(f), "-o", str(o)], cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode or not o.is_file():
        err = [x for x in p.stderr.splitlines() if re.search(r"error|undefined", x)] or p.stderr.splitlines()[-5:]
        raise MachineError("\n".join(x.strip()[:300] for x in err[:20]) or "the C compiler gave no result")
    return _Obj(o.read_bytes())


def functions(img: Image, files: dict[str, str], sizes, work: Path, extra: list, hold=None) -> list[str]:
    """Compiles the C files, lays them out behind the program and redirects the replaced functions. sizes(address) -> length of the old function, 0 when there is none."""
    done: list[str] = []
    known: dict[str, int] = {}
    swap: list[tuple[str, int, str]] = []
    src = ""
    for name, t in files.items():
        lines = t.replace("\r\n", "\n").split("\n")
        for i, x in enumerate(lines):
            m = NOTE.match(x)
            if not m:
                continue
            decl = " ".join(lines[i + 1:i + 6])
            f = re.search(r"([A-Za-z_]\w*)\s*\(", re.sub(r"__attribute__\s*\(\(.*?\)\)", "", decl)) or re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*;", decl)
            if not f:
                raise MachineError(f"{name}({i + 1}): a declaration must follow “// {m[1]} {m[2]}”")
            if m[1] == "replace":
                swap.append((f[1], int(m[2], 16), f"{name}({i + 1})"))
            else:
                known[f[1]] = int(m[2], 16)
        src += f'\n#line 1 "{name}"\n' + t + "\n"
    if files and not swap:
        raise MachineError("no function is replaced: put a line “// replace 0x401000” in front of the new function")
    code, data = bytearray(), bytearray()
    at = img.top
    if files:
        obj = compile_c(img, src, next(iter(files)), work, hold)
        und = {obj.sym[r[3]][0] for r in obj.rel if obj.sym[r[3]][1] is None}
        plain = lambda s: s[1:] if img.kind == "pe" and img.bits == 32 and s.startswith("_") else s  # noqa: E731
        short = lambda s: re.sub(r"@\d+$", "", plain(s).removeprefix("__imp_"))  # noqa: E731
        need = [n for n in MEM if n in {plain(u) for u in und} and n not in known and n not in img.imports]
        if need:
            obj = compile_c(img, src + '\n#line 1 "memory"\n' + "\n".join(MEM[n] for n in need), next(iter(files)), work, hold)
        place = {}
        for run in (True, False):
            buf = code if run else data
            for k, (_n, body, size, write, _x, al) in enumerate(obj.sec):
                if size and write != run:
                    buf += b"\0" * (-len(buf) % max(al, 16))
                    place[k] = (run, len(buf))
                    buf += body + b"\0" * (size - len(body))
        stubs: dict[str, int] = {}
        code += b"\0" * (-len(code) % 16)
        ptr = 8 if img.bits == 64 else 4
        und = sorted({obj.sym[r[3]][0] for r in obj.rel if obj.sym[r[3]][1] is None})
        bad = []
        for u in und:
            s = short(u)
            if plain(u) in known or s in known:
                continue
            if s in img.imports:
                if img.bits == 32 and img.kind == "elf" and img.aslr:
                    raise MachineError(f"{s}: system functions cannot be called from a new function of a 32-bit position-independent program")
                if "__imp_" not in u:
                    stubs[u] = len(code)
                    v = img.imports[s]
                    code += b"\xff\x25" + (struct.pack("<i", v - (at + len(code) + 6)) if img.bits == 64 else struct.pack("<I", v)) + b"\xcc\xcc"
            else:
                bad.append(s)
        if bad:
            raise MachineError("the program does not have: " + ", ".join(bad) + ". Declare it with “// original 0xaddress” in front, or write it yourself; only system functions the program already uses can be called by name")
        got: dict[str, int] = {}
        code += b"\0" * (-len(code) % 16)
        gots = sorted({r[3] for r in obj.rel if r[2] in (("e", 9), ("e", 41), ("e", 42), ("i", 3), ("i", 43))})
        if gots and img.bits == 32:
            raise MachineError("this construction is not supported in a 32-bit Linux program: make variables and helper functions static")
        for g in gots:
            got[g] = len(code)
            code += bytes(ptr)
        data_at = at + (len(code) + img.align - 1) // img.align * img.align
        fixed = img.bits == 32 and img.kind == "pe"

        def value(k: int) -> int:
            nm, sec, val = obj.sym[k]
            if sec is not None:
                if sec not in place:
                    raise MachineError(f"unsupported construction in the C code ({obj.sec[sec][0]})")
                run, o = place[sec]
                return (at if run else data_at) + o + val
            if nm in stubs:
                return at + stubs[nm]
            v = known.get(plain(nm), known.get(short(nm)))
            return v if v is not None else img.imports[short(nm)]
        for g, o in got.items():
            struct.pack_into("<Q", code, o, value(g))
            fixed = True
        if got and img.kind == "elf" and img.aslr:
            # addresses in a table would need the loader: `mov reg, [table]` becomes `lea reg, [place]`
            for s, off, t, sym, _a in obj.rel:
                if t in (("e", 9), ("e", 41), ("e", 42)):
                    run, o = place[s]
                    b = code if run else data
                    if b[o + off - 2] != 0x8B:
                        raise MachineError("this construction is not supported here: make variables and helper functions static")
                    b[o + off - 2] = 0x8D
            fixed = False
        for s, off, (f, t), sym, add in obj.rel:
            run, o = place[s]
            buf, p = (code, at) if run else (data, data_at)
            o += off
            p += o
            v = value(sym)
            cur = struct.unpack_from("<i", buf, o)[0]
            if f == "c" and img.bits == 64 and 4 <= t <= 9:
                r = v + cur - p - 4 - (t - 4)
            elif f == "c" and img.bits == 64 and t == 3:
                r = v + cur - img.base
            elif f == "c" and (img.bits == 32 and t == 20):
                r = v + cur - p - 4
            elif f == "c" and (img.bits == 32 and t == 6 or img.bits == 64 and t == 2):
                r, fixed = v + cur, True
            elif f == "c" and img.bits == 64 and t == 1:
                struct.pack_into("<Q", buf, o, (v + struct.unpack_from("<Q", buf, o)[0]) & (2**64 - 1))
                fixed = True
                continue
            elif f == "e" and t in (2, 4):
                r = v + add - p
            elif f == "e" and t in (9, 41, 42):
                r = (v if img.aslr else at + got[sym]) + add - p
            elif f == "e" and t == 1:
                struct.pack_into("<Q", buf, o, v + add)
                fixed = True
                continue
            elif f == "e" and t in (10, 11):
                r, fixed = v + add, True
            elif f == "i" and t in (2, 4):
                r = v + cur - p
            elif f == "i" and t == 1:
                r, fixed = v + cur, True
            else:
                raise MachineError(f"unsupported construction in the C code (relocation {t}): make variables and helper functions static")
            struct.pack_into("<I", buf, o, r & 0xFFFFFFFF)
        if fixed:
            img.fixed()
        names = {plain(n): k for k, (n, sec, _v) in enumerate(obj.sym) if sec is not None and n}
        names.update({short(n): k for k, (n, sec, _v) in enumerate(obj.sym) if sec is not None and n})
        for fn, addr, where in swap:
            if fn not in names:
                raise MachineError(f"{where}: function {fn} was not compiled (is it “static” and unused?)")
            size = sizes(addr)
            if size < 5:
                raise MachineError(f"{where}: " + (f"there is no function at 0x{addr:x}" if not size else f"the function at 0x{addr:x} is too short to be replaced ({size} bytes)"))
            o = img.off(addr)
            img.drop_relocs(addr, 5)
            img.put(o, b"\xe9" + struct.pack("<i", value(names[fn]) - addr - 5))
            done.append(f"function 0x{addr:x} ({fn})")
    for body, uses in extra:
        code += b"\0" * (-len(code) % 8)
        v = at + len(code)
        code += body
        for o, how in uses:
            img.put(o, struct.pack("<i", v - img.addr(o) - 4) if how == "rel32" else struct.pack("<Q" if how == "abs64" else "<I", v))
    if code:
        img.add(bytes(code), bytes(data), at, at + (len(code) + img.align - 1) // img.align * img.align)
    return done


def patch(data: bytes, traces: list[str], spec: str, sources: dict[str, str], sizes, work: Path, hold=None) -> tuple[bytes, dict]:
    """-> (the changed program, report)"""
    img = Image(data)
    clean = bytes(img.d)
    fixed = any(t.startswith(("Go", "Rust")) for t in traces)
    rep = {"changed": [], "added": [], "removed": [], "warnings": [], "doubts": [], "errors": [], "same": 0}
    try:
        d = json.loads(spec) if spec.strip() else {}
        if not isinstance(d, dict) or set(d) - {"texts", "bytes"}:
            raise ValueError("it must be {\"texts\": [...], \"bytes\": [...]}")
    except ValueError as e:
        raise MachineError(f"native.json: {e}") from e
    extra: list = []
    for t in d.get("texts") or []:
        rep["changed"].append(text(img, t, fixed, extra))
    for b in d.get("bytes") or []:
        try:
            at, old, new = int(str(b["at"]), 0), bytes.fromhex(str(b["old"])), bytes.fromhex(str(b["new"]))
        except (KeyError, ValueError, TypeError) as e:
            raise MachineError("a change of bytes needs “at” (address), “old” and “new” as hexadecimal numbers") from e
        o = img.off(at)
        if not old or len(old) != len(new):
            raise MachineError(f"bytes at 0x{at:x}: “old” and “new” must have the same length")
        if bytes(img.d[o:o + len(old)]) != old:
            raise MachineError(f"bytes at 0x{at:x}: the program has {bytes(img.d[o:o + len(old)]).hex(' ')} there, not {old.hex(' ')}")
        img.drop_relocs(at, len(new)) if any(at - 7 <= a < at + len(new) for a, _t, _p in img.relocs) else None
        img.put(o, new)
        rep["changed"].append(f"{len(new)} bytes at 0x{at:x}")
    rep["changed"] += functions(img, sources, sizes, work, extra, hold)
    if not rep["changed"]:
        rep["warnings"].append("no code was changed")
    out = img.finish()
    # nothing else may differ
    at = 0
    for a, b in sorted(img.touched):
        if a < len(clean) and out[at:min(a, len(clean))] != clean[at:min(a, len(clean))]:
            raise MachineError("changed by accident while writing")
        at = max(at, b)
    if at < len(clean) and out[at:len(clean)] != clean[at:]:
        raise MachineError("changed by accident while writing")
    rep["same"] = len(clean) - sum(b - a for a, b in img.touched if a < len(clean))
    rep["warnings"] += img.notes
    return out, rep
