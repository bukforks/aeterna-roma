"""Tests for scripts/lift/save_compare.py: the lane's two lifted autosaves (when this checkout has them) and saves made
here in the form the module reads."""
from __future__ import annotations

import lzma
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lift"))
import save_compare  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "generated" / "lifted" / "battle_ticks"
AUTOSAVE = Path("profile", "The Creative Assembly", "Rome2", "save_games", "auto_save.save")
T2_SHA = "d2d1862e9c33c9f0dcfd5409a226bfb4294243bc40c745e79fc66ad126750365"  # gameplay_ladder.json, rung save
T4_SHA = "604ae99f220a1df898ae059116bff60468303d1159ee2073eb66ffd50c6e41b9"  # ed22fd8's message
NAMES = ["CAMPAIGN_SAVE_GAME", "SAVE_GAME_HEADER", "DATE", "MAPS", "COMPRESSED_DATA", "COMPRESSED_DATA_INFO"]


def autosave(run: str, sha: str) -> bytes:
    path = RUNS / run / AUTOSAVE
    if not path.is_file():
        raise unittest.SkipTest(f"no {path}")
    data = path.read_bytes()
    import hashlib  # noqa: PLC0415
    if hashlib.sha256(data).hexdigest() != sha:
        raise unittest.SkipTest(f"{path} is not the recorded save")
    return data


class LiftedAutosaves(unittest.TestCase):
    """t2_end_turn's and t4_next_turn's autosaves: the same build, switches and clicks, two runs."""

    def test_two_runs_of_the_same_input(self) -> None:
        a = save_compare.unpack(autosave("t2_end_turn", T2_SHA))
        b = save_compare.unpack(autosave("t4_next_turn", T4_SHA))
        self.assertEqual((a.written, a.model_written, len(a.model), a.packed, a.padding), (0x6B0EC7C2, 0x6B0EC7B9, 19989041, 4675453, 304936))
        self.assertEqual((b.written, b.model_written, len(b.model), b.packed, b.padding), (0x6B0ECFD9, 0x6B0ECFD0, 19989042, 4675447, 304942))
        self.assertEqual(save_compare.runs(a.model, b.model, 16, 0x12C8C6E, 0x12C8C6E),
                         [(0x1B8C54, 7, 0x1B8C54, 7), (0x1CA038, 1, 0x1CA038, 1), (0x1CA224, 1, 0x1CA224, 1), (0x1CA410, 1, 0x1CA410, 1)])
        self.assertEqual(a.model[0x1B8C54:0x1B8C5B].hex(), "0500030c000326")
        self.assertEqual(b.model[0x1B8C54:0x1B8C5B].hex(), "2700030c00033b")
        self.assertEqual(save_compare.differ(a.tables.strings, b.tables.strings),
                         [(203, "c49a42b0-4c4f-461d-9078-7165bcd5d21d20261213549", "c49a42b0-4c4f-461d-9078-7165bcd5d21d202612134010")])
        self.assertEqual((a.tables.names, a.tables.wide), (b.tables.names, b.tables.wide))

    def test_the_loaded_copy_is_the_same(self) -> None:
        """t3_load ran on a copy of t2's profile and did not write its autosave again."""
        a = save_compare.unpack(autosave("t2_end_turn", T2_SHA))
        c = save_compare.unpack(autosave("t3_load", T2_SHA))
        self.assertEqual(save_compare.compare(a, c)[0], "records (bytes 16 to the tables): 0 differing run(s)")


def vint(n: int) -> bytes:
    groups = [n & 0x7F]
    while n > 0x7F:
        n >>= 7
        groups.append(n & 0x7F | 0x80)
    return bytes(reversed(groups))


def form(time: int, records: bytes, names: list[str], wide: dict[int, str], strings: dict[int, str]) -> bytes:
    out = save_compare.MAGIC + bytes(4) + struct.pack("<II", time, 16 + len(records)) + records
    out += struct.pack("<H", len(names)) + b"".join(struct.pack("<H", len(n)) + n.encode("ascii") for n in names)
    out += struct.pack("<I", len(wide)) + b"".join(struct.pack("<H", len(s)) + s.encode("utf-16-le") + struct.pack("<I", k) for k, s in wide.items())
    out += struct.pack("<I", len(strings)) + b"".join(struct.pack("<H", len(s)) + s.encode("ascii") + struct.pack("<I", k) for k, s in strings.items())
    return out


def model(records: bytes, strings: dict[int, str], time: int = 1000) -> bytes:
    return form(time, records, ["ROOT", "A"], {0: "wide"}, strings)


def packed(inner: bytes, time: int = 2000, padding: int = 100, declared: int | None = None) -> bytes:
    stream = lzma.compress(inner, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA1, "lc": 3, "lp": 0, "pb": 2, "dict_size": 1 << 16}])
    info = bytes((0x80, 5, 0x0C, 0x08)) + struct.pack("<I", len(inner) if declared is None else declared) + b"\x46\x05\x5d" + struct.pack("<I", 1 << 16)
    body = b"\x46" + vint(len(stream)) + stream + info
    return form(time, b"\x80\x04" + vint(len(body)) + body, NAMES, {0: "Summer"}, {0: "rom_rome"}) + bytes(padding)


RECORDS = bytes(range(256)) * 64


class Form(unittest.TestCase):
    def test_a_save_unpacks_to_its_model(self) -> None:
        inner = model(RECORDS, {1: "x", 7: "y"})
        s = save_compare.unpack(packed(inner))
        self.assertEqual((s.model, s.written, s.model_written, s.padding), (inner, 2000, 1000, 100))
        self.assertEqual((s.tables.names, s.tables.wide, s.tables.strings), (["ROOT", "A"], {0: "wide"}, {1: "x", 7: "y"}))

    def test_differences_in_records_and_strings(self) -> None:
        changed = bytearray(RECORDS)
        changed[300] ^= 1
        longer = bytes(changed[:5000]) + b"\x01" + bytes(changed[5000:])  # a value one byte longer: the rest resyncs
        a = save_compare.unpack(packed(model(RECORDS, {1: "x", 7: "y"})))
        b = save_compare.unpack(packed(model(longer, {1: "x", 7: "z", 9: "w"})))
        runs = save_compare.runs(a.model, b.model, 16, 16 + len(RECORDS), 16 + len(longer))
        self.assertEqual(runs, [(16 + 300, 1, 16 + 300, 1), (16 + 5000, 0, 16 + 5000, 1)])
        self.assertEqual(save_compare.differ(a.tables.strings, b.tables.strings), [(7, "y", "z"), (9, None, "w")])
        self.assertEqual(save_compare.runs(a.model, a.model, 16, 16 + len(RECORDS), 16 + len(RECORDS)), [])
        tail = save_compare.unpack(packed(model(RECORDS + b"\x05\x06", {})))  # records two bytes longer at their end
        self.assertEqual(save_compare.runs(a.model, tail.model, 16, 16 + len(RECORDS), 16 + len(RECORDS) + 2),
                         [(16 + len(RECORDS), 0, 16 + len(RECORDS), 2)])

    def test_what_is_refused(self) -> None:
        good = packed(model(RECORDS, {}))
        for name, data in (("magic", b"\xcb" + good[1:]), ("padding", good[:-1] + b"\x01"),
                           ("declared size", packed(model(RECORDS, {}), declared=len(model(RECORDS, {})) - 1)),
                           ("model tables", packed(model(RECORDS, {}) + b"\x00"))):
            with self.subTest(name), self.assertRaises(save_compare.Refused):
                save_compare.unpack(data)


if __name__ == "__main__":
    unittest.main()
