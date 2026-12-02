"""Two campaign saves the game wrote (a profile's save_games\\*.save): their packed model unpacked and compared.

    python scripts/lift/save_compare.py A.save B.save     where the two differ: header times, records, string tables
    python scripts/lift/save_compare.py A.save            the save's times and sizes

The form is read from the lifted build's autosaves of 2026-12-01 (generated/lifted/battle_ticks/t2_end_turn and
t4_next_turn: save_games/auto_save.save, written by SavingGame 0x107e6da0's save): a save that does not fit it is
refused, not guessed at. Both files, and the model packed in each, are:
- bytes 0-3 CA AB 00 00; bytes 8-11 a time in Unix seconds, UTC, in the run as it saved (the model's is 9 s before
  the file's in both); bytes 12-15 the offset of the tables at the end;
- records from byte 16 to that offset;
- the tables: the record names (u16 count; each a u16 length and its ASCII text), the wide strings (u32 count; each a
  u16 length in characters, its UTF-16 text and a u32 index) and the strings (u32 count; each a u16 length, its ASCII
  text and a u32 index). The model's tables end at its last byte; the file's are followed by zero bytes up to its size.
The file's records hold a record named COMPRESSED_DATA (the image's string 0x11792e04, pushed at 0x106c2a8f) whose
first item is a byte array (0x46, then its length as a 7-bit varint, high group first) of a raw LZMA stream, followed
by a record named COMPRESSED_DATA_INFO (0x11792e14, pushed at 0x10de4395) of 12 bytes: 0x08 and the u32 size
unpacked, then 0x46 05 and the 5 LZMA property bytes. A record starts with 0x80 and its name's index, then its size
as such a varint. The model is that stream unpacked; it must have the size COMPRESSED_DATA_INFO gives.

The comparison lists the records' differing byte runs (a run ends where 64 equal bytes follow, at shifts of up to 16
bytes on either side, so a value whose length changed does not make the rest differ), and the tables' entries that
differ by index. What a record or a value means is not read: an offset is an offset in the unpacked model.
"""
from __future__ import annotations

import argparse
import datetime
import lzma
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"\xca\xab\x00\x00"
PACKED, INFO = "COMPRESSED_DATA", "COMPRESSED_DATA_INFO"
SHIFT, RESYNC = 16, 64  # a differing run ends at RESYNC equal bytes, found at shifts of up to SHIFT bytes


class Refused(ValueError):
    """The bytes are not in the form the module reads."""


@dataclass
class Tables:
    names: list[str]
    wide: dict[int, str]
    strings: dict[int, str]
    end: int


@dataclass
class Save:
    written: int  # the file's time (bytes 8-11)
    size: int
    padding: int  # zero bytes after the file's tables
    packed: int  # bytes of the LZMA stream
    model: bytes
    model_written: int
    tables: Tables  # the model's


def u16(data: bytes, at: int) -> int:
    return struct.unpack_from("<H", data, at)[0]


def u32(data: bytes, at: int) -> int:
    return struct.unpack_from("<I", data, at)[0]


def varint(data: bytes, at: int) -> tuple[int, int]:
    """A 7-bit varint, high group first, continued while the top bit is set: (value, offset after it)."""
    value = 0
    for i in range(at, min(at + 5, len(data))):
        value = value << 7 | data[i] & 0x7F
        if not data[i] & 0x80:
            return value, i + 1
    raise Refused(f"no varint at {at:#x}")


def tables(data: bytes) -> Tables:
    """The tables at the end of a file or a model: names, wide strings, strings."""
    if data[:4] != MAGIC:
        raise Refused(f"starts {data[:4].hex()}, not {MAGIC.hex()}")
    try:
        at = u32(data, 12)
        names = []
        n, at = u16(data, at), at + 2
        for _ in range(n):
            length = u16(data, at)
            names.append(data[at + 2:at + 2 + length].decode("ascii"))
            at += 2 + length
        wide, strings = {}, {}
        for table, width, codec in ((wide, 2, "utf-16-le"), (strings, 1, "ascii")):
            n, at = u32(data, at), at + 4
            for _ in range(n):
                length = u16(data, at) * width
                text = data[at + 2:at + 2 + length]
                if len(text) != length:
                    raise Refused(f"a string at {at:#x} runs past the end")
                table[u32(data, at + 2 + length)] = text.decode(codec)
                at += 2 + length + 4
    except (struct.error, UnicodeDecodeError) as error:
        raise Refused(f"the tables do not read: {error}") from None
    return Tables(names, wide, strings, at)


def unpack(raw: bytes) -> Save:
    """A save file's model, unpacked, with what the file says about it."""
    outer = tables(raw)
    if any(raw[outer.end:]):
        raise Refused(f"bytes other than zero after the tables (from {outer.end:#x})")
    if PACKED not in outer.names or INFO not in outer.names:
        raise Refused(f"no {PACKED} or {INFO} among the record names {outer.names}")
    k, ki = outer.names.index(PACKED), outer.names.index(INFO)
    if max(k, ki) >= 0x80:
        raise Refused("a record name index of 0x80 or more")
    found = []
    for m in re.finditer(re.escape(bytes((0x80, k))), raw[:u32(raw, 12)]):
        try:
            size, at = varint(raw, m.end())
            if raw[at] != 0x46:
                continue
            n, data = varint(raw, at + 1)
            info = data + n
            if raw[info:info + 4] != bytes((0x80, ki, 0x0C, 0x08)) or raw[info + 8:info + 10] != b"\x46\x05":
                continue
            if info + 15 != at + size:
                continue
            found.append((data, n, u32(raw, info + 4), raw[info + 10:info + 15]))
        except (Refused, IndexError):
            continue
    if len(found) != 1:
        raise Refused(f"{len(found)} {PACKED} records followed by {INFO}, not 1")
    data, n, size, props = found[0]
    d = props[0]
    if d >= 9 * 5 * 5:
        raise Refused(f"LZMA property byte {d:#x}")
    lzma1 = {"id": lzma.FILTER_LZMA1, "lc": d % 9, "lp": d // 9 % 5, "pb": d // 45, "dict_size": u32(props, 1)}
    try:
        model = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma1]).decompress(raw[data:data + n], max_length=size + 1)
    except lzma.LZMAError as error:
        raise Refused(f"the {PACKED} stream does not unpack: {error}") from None
    if len(model) != size:
        raise Refused(f"the stream unpacks to {len(model)} bytes, {INFO} says {size}")
    inner = tables(model)
    if inner.end != len(model):
        raise Refused(f"the model's tables end at {inner.end:#x}, its size is {len(model):#x}")
    return Save(u32(raw, 8), len(raw), len(raw) - outer.end, n, model, u32(model, 8), inner)


def runs(a: bytes, b: bytes, start: int, stop_a: int, stop_b: int) -> list[tuple[int, int, int, int]]:
    """The differing byte runs of a[start:stop_a] and b[start:stop_b]: (offset in a, length, offset in b, length). A
    run that finds no resync takes the rest of both."""
    out, i, j = [], start, start
    while i < stop_a and j < stop_b:
        n = min(1 << 16, stop_a - i, stop_b - j)
        if a[i:i + n] == b[j:j + n]:
            i, j = i + n, j + n
            continue
        lo, hi = 0, n  # the first differing byte of the block: a[i:i+lo] == b[j:j+lo], a[i:i+hi] != b[j:j+hi]
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if a[i:i + mid] == b[j:j + mid] else (lo, mid)
        i, j = i + lo, j + lo
        resync = next(((i + k + da, j + k + db) for k in range(1 << 12) for da in range(SHIFT + 1) for db in range(SHIFT + 1)
                       if i + k + da + RESYNC <= stop_a and j + k + db + RESYNC <= stop_b
                       and a[i + k + da:i + k + da + RESYNC] == b[j + k + db:j + k + db + RESYNC]), (stop_a, stop_b))
        out.append((i, resync[0] - i, j, resync[1] - j))
        i, j = resync
    if i < stop_a or j < stop_b:  # one side is longer
        out.append((i, stop_a - i, j, stop_b - j))
    return out


def when(t: int) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def describe(name: str, s: Save) -> str:
    return (f"{name}: file written {when(s.written)}, {s.size} bytes ({s.padding} zero after its tables); "
            f"model written {when(s.model_written)}, {len(s.model)} bytes unpacked from {s.packed}; "
            f"{len(s.tables.names)} record names, {len(s.tables.wide)} wide strings, {len(s.tables.strings)} strings")


def differ(a: dict[int, str], b: dict[int, str]) -> list[tuple[int, str | None, str | None]]:
    return [(k, a.get(k), b.get(k)) for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


def compare(a: Save, b: Save) -> list[str]:
    body = runs(a.model, b.model, 16, u32(a.model, 12), u32(b.model, 12))
    lines = [f"records (bytes 16 to the tables): {len(body)} differing run(s)"]
    for i, n, j, m in body:
        lines.append(f"  A {i:#x}+{n}: {a.model[i:i + min(n, 32)].hex(' ')}{' ...' if n > 32 else ''}")
        lines.append(f"  B {j:#x}+{m}: {b.model[j:j + min(m, 32)].hex(' ')}{' ...' if m > 32 else ''}")
    same = a.tables.names == b.tables.names
    lines.append(f"record names: {'the same' if same else 'differ'} ({len(a.tables.names)}, {len(b.tables.names)})")
    for label, ta, tb in (("wide strings", a.tables.wide, b.tables.wide), ("strings", a.tables.strings, b.tables.strings)):
        d = differ(ta, tb)
        lines.append(f"{label}: {len(ta)} and {len(tb)}, {len(d)} index(es) differ")
        lines += [f"  {k}: A {va!r} B {vb!r}" for k, va, vb in d]
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("saves", nargs="+", type=Path, metavar="SAVE")
    args = ap.parse_args(argv)
    if len(args.saves) > 2:
        ap.error("one save, or two to compare")
    saves = []
    for name, path in zip("AB", args.saves):
        try:
            saves.append(unpack(path.read_bytes()))
        except Refused as error:
            print(f"save_compare: {path}: {error}", file=sys.stderr)
            return 2
        print(f"{describe(name, saves[-1])} ({path})")
    if len(saves) == 2:
        print("\n".join(compare(*saves)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
