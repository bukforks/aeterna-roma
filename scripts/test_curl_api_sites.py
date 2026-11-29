#!/usr/bin/env python3
"""scripts/lift/curl_api_sites.py, the libcurl binding audit's tool (docs/libcurl_binding_audit.md).

The bytes below are copied from empire.retail.dll (TimeDateStamp 0x6480e696) at the addresses given, nothing else:

  - SETOPT: the dispatch of Curl_setopt 0x10f18330 (its first two compare levels), the byte index and jump table
    entries that option 64 and option 10002 select, the default case 0x10f1a12f and four case bodies (options 64,
    10001, 20011 and 10002);
  - TELEMETRY: 0x100d6b8a..0x100d6bdf of 0x100d6ac0, curl_easy_init and the five curl_easy_setopt calls after it;
  - WORKER: all of 0x10fb8dc0..0x10fb907d, the engine's curl multi worker loop, with the callee_pop_bytes that
    work/binary_contracts gives its 13 direct callees (checked against their ret instructions);
  - BANNER: the DICT client banner at 0x11844a34 that carries the libcurl version.

The expected values are what those bytes say: the option each site pushes, the case Curl_setopt jumps to for it,
the argument dwords that case reads and the functions it calls. A test of the whole report runs only where the
game image is present (it is not in a worktree without the junction, nor in CI); it checks the committed inventory
docs/libcurl_binding_audit_functions.tsv against a fresh one and the gates (exit 0).
"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import curl_api_sites as cas  # noqa: E402
from image import IMAGE_BASE, IMAGE_PATH  # noqa: E402

try:
    import capstone  # noqa: F401
    HAVE_CAPSTONE = True
except ImportError:
    HAVE_CAPSTONE = False

SETOPT = {
    0x10F18330: "8b44240883ec0853555633db573d112700000f8f0c0e00000f84ec0d000083c0fd3dd50000000f87d31d00000fb680a0a2f110"
                "ff248540a1f110",
    0x10F19154: "3d2b4e00000f8fd80c00000f848f0c000005eed8ffff3dd70000000f87ba0f00000fb680c4a4f110ff2485a4a3f110",
    0x10F1A2DD: "1a",
    0x10F1A1A8: "fc8cf110",
    0x10F1A4C4: "00",
    0x10F1A3A4: "c296f110",
    0x10F1A12F: "bb300000005f5e5d8bc35b83c408c3",
    0x10F18CFC: "8b4424245f5e5d8b088b4424108988600200008bc35b83c408c3",
    0x10F1913A: "8b4424245f5e5d8b088b4424108988380100008bc35b83c408c3",
    0x10F19DF4: "8b4424248b4c241c8b0089818001000085c0751a5f5ec78180010000398068118981940100008bc35d5b83c408c35fb801000000"
                "5e8981940100008bc35d5b83c408c3",
    0x10F196C2: "8b7c241c399f5404000074208b875004000085c0741050ff15d050971183c404899f50040000899f540400008b4424248db7c403"
                "0000ff3056e8c031000083c4088bd88b068987500400008bc35f5e5d5b83c408c3",
}
TELEMETRY = {
    0x100D6B8A: "e8119ae300ff35843193118bf0681227000056e8be9de300ff742450681f27000056e8af9de3006a016a4056e8a59de3006a026a"
                "5156e89b9de300837c2454108d4424400f4344244050685127000056e8819de300",
}
WORKER = {
    0x10FB8DC0: "83ec28578bf9e8658a32008bc8e88e2d310080bfb0000000000f84830200005356837f2000750e6affffb7b4000000ff150cf272"
                "118d475850ff15f0f17211ff47548d44240c50ff774cc744241400000000e8499df6ff83c40883f8ff7516908d44240c50ff774c"
                "e8339df6ff83c40883f8ff74eb8b44240c3b47500f84040200008d442414c74424140000000050ff774ce8e99bf6ff8bd883c408"
                "895c241885db0f84de0100000f1f8400000000008d442410c744241000000000506802002000ff7304e8f676f5ff8b5b0433d28b"
                "c383c40cf777188b471c8d0c528b34888d048883c0043bf07412660f1f4400003b5e0874078b76043bf075f433c93bf08b442410"
                "0f44f1996a006a308b4e1089411889511ce8a63d14ff8b4e108bd883c4088d4620894b088b4e14894b0c8b4e18894b108b4e1c89"
                "4b148d4b1850e8fd8713ff8a462c8d4f088843248b4630894328c70300000000c7430400000000394f047505895f04eb058b0189"
                "58048b0189038d442428894b0489198d4f10c746140000000083c6085650e88143b9ff8b47188b7424288b5c24308b54242c8d0c"
                "408b471c8d04888d4f143bf175203bd0751c8b46048d0c408b46088d04883bd00f849000000085db0f84880000008b43043b1a75"
                "0d89028b4304c70000000000eb0c8b0b8941048b4b048b0389018b73048d4b20e8c78c13ff53e8913c14ff8b4c243083c404ff4f"
                "208d41043bf075378b47188d5f148d510c895c241c89542420c7442424000000008d0c408b43088d04883bd074208b028d4c241c"
                "89442424e88b611bffeb0f8d4714894c24208944241c897424248b442418ff7004ff774ce89b9cf6ffff4f508d44241c50ff774c"
                "e80b9af6ff8bd88944242883c41085db0f852afeffffff4f548d475850ff15f4f1721180bfb0000000000f8581fdffff5e5b8d8f"
                "ac000000e843c315ffe8be8732008bc85f83c428e9a31b3200",
}
WORKER_POPS = {
    0x100F1700: 4, 0x100F1C80: 0, 0x100FCC50: 0, 0x100FCC80: 0, 0x101153B0: 0, 0x1016F190: 0, 0x10B4D2D0: 8,
    0x10F10580: 0, 0x10F22A40: 0, 0x10F22B60: 0, 0x10F22CC0: 0, 0x112CBB60: 0, 0x112E1830: 0,
}
BANNER = (0x11844A34, "434c49454e54206c69626375726c20372e32372e300d0a4d415443482025732025732025730d0a515549540d0a00")


class Mem:
    """Image bytes at their image offsets, from excerpts; zero elsewhere."""

    def __init__(self, excerpts: dict[int, str]):
        self.parts = [(va - IMAGE_BASE, bytes.fromhex(h)) for va, h in excerpts.items()]

    def __getitem__(self, key):
        if isinstance(key, int):
            return self[key:key + 1][0]
        out = bytearray(key.stop - key.start)
        for off, data in self.parts:
            lo, hi = max(off, key.start), min(off + len(data), key.stop)
            if lo < hi:
                out[lo - key.start:hi - key.start] = data[lo - off:hi - off]
        return bytes(out)


class Span:
    def __init__(self, lo: int, hi: int):
        self.ranges = ((lo, hi),)


class PureTest(unittest.TestCase):
    def test_option_classes(self):
        # The numbers engine code passes (docs/libcurl_binding_audit.md section 6) and 30120, whose case reads two dwords.
        self.assertEqual([cas.option_class(o) for o in (47, 81, 10001, 10174, 20011, 30120)],
                         ["long", "long", "objectpoint", "objectpoint", "function", "off_t"])

    def test_info_class(self):
        # The one CURLINFO the engine asks for (0x10fb8e7d), under Curl_getinfo's 0xf00000 mask.
        self.assertEqual(cas.info_class(0x200002), "long")

    def test_version_banner(self):
        addr, raw = BANNER
        self.assertEqual(cas.version(bytes.fromhex(raw), base=addr),
                         [(0x11844A34, "7.27.0", "CLIENT libcurl 7.27.0\r\nMATCH %s %s %s\r\nQUIT\r\n")])


@unittest.skipUnless(HAVE_CAPSTONE, "capstone is not installed")
class DecodeTest(unittest.TestCase):
    def setUp(self):
        self.md = cas.decoder()
        self.mem = Mem(SETOPT)

    def test_setopt_cases(self):
        cases = {opt: cas.trace_switch(self.md, self.mem, cas.CURL_SETOPT, opt) for opt in (64, 10001, 10002, 20011, 0xD9)}
        self.assertEqual({o: c[0] for o, c in cases.items()},
                         {64: 0x10F18CFC, 10001: 0x10F1913A, 10002: 0x10F196C2, 20011: 0x10F19DF4,
                          0xD9: cas.SETOPT_UNKNOWN})
        # sub esp, 8 and four pushes before the dispatch: the va pointer is then at [esp + 0x24].
        self.assertEqual(cases[64][1], 0x18)

    def test_case_bodies(self):
        reads = {}
        for case in (0x10F18CFC, 0x10F1913A, 0x10F19DF4, 0x10F196C2):
            reads[case] = cas.case_reads(self.md, self.mem, case, 0x18)
        self.assertEqual(reads[0x10F18CFC], ([0], []))
        self.assertEqual(reads[0x10F1913A], ([0], []))
        self.assertEqual(reads[0x10F19DF4], ([0], []))
        self.assertEqual(reads[0x10F196C2], ([0], [("ind", 0x119750D0), cas.SETSTROPT]))

    def test_pushed_arguments(self):
        flow = cas.Flow(self.md, Mem(TELEMETRY), Span(0x100D6B8A, 0x100D6BDF))
        got = {site: flow.args(site, 3, {}) for site in (0x100D6B9D, 0x100D6BAC, 0x100D6BB6, 0x100D6BC0, 0x100D6BDA)}
        self.assertTrue(all(len(v) == 1 for v in got.values()))
        args = {site: v[0] for site, v in got.items()}
        self.assertEqual({site: a[1] for site, a in args.items()},
                         {0x100D6B9D: 0x2712, 0x100D6BAC: 0x271F, 0x100D6BB6: 0x40, 0x100D6BC0: 0x51, 0x100D6BDA: 0x2751})
        self.assertEqual(args[0x100D6B9D][2], ("mem", 0x11933184))
        self.assertEqual((args[0x100D6BB6][2], args[0x100D6BC0][2]), (1, 2))
        # The handle is esi, set from curl_easy_init's result at 0x100d6b95.
        handle = args[0x100D6B9D][0]
        self.assertEqual((handle[0], handle[1].address, handle[1].op_str), ("reg", 0x100D6B95, "esi, eax"))

    def test_held_uses(self):
        # Both curl_multi_info_read results (0x10fb8e52, 0x10fb9030) reach the same three reads of CURLMsg +4:
        # push [ebx+4] and mov ebx, [ebx+4] through ebx, and push [eax+4] through eax reloaded at 0x10fb9016 from
        # the stack copy at [esp+0x18] (stored at 0x10fb8e5c; for the second result at 0x10fb9037, as [esp+0x28]
        # before add esp, 0x10).
        flow = cas.Flow(self.md, Mem(WORKER), Span(0x10FB8DC0, 0x10FB907D))
        for site in (0x10FB8E52, 0x10FB9030):
            uses, cut = cas.held_uses(flow, site, "curl_multi_info_read", WORKER_POPS)
            self.assertEqual(cut, [])
            self.assertEqual([(u[0], u[1]) for u in uses],
                             [(0x10FB8E82, "push dword ptr [ebx + 4]"), (0x10FB8E8A, "mov ebx, dword ptr [ebx + 4]"),
                              (0x10FB901A, "push dword ptr [eax + 4]")])
        # Without the callees' pop bytes esp is lost at the first call after the store, and the stack copy with it.
        uses, _ = cas.held_uses(flow, 0x10FB8E52, "curl_multi_info_read", {})
        self.assertEqual([u[0] for u in uses], [0x10FB8E82, 0x10FB8E8A])


@unittest.skipUnless(HAVE_CAPSTONE and IMAGE_PATH.is_file(), "needs capstone and the game image")
class ImageTest(unittest.TestCase):
    def test_report_gates_and_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            inventory = Path(tmp) / "functions.tsv"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = cas.main(["--functions-tsv", str(inventory)])
            text = out.getvalue()
            self.assertEqual(status, 0, text[-2000:])
            self.assertIn("entries 17 of 56 curl_* exports, call sites 55, engine functions 10", text)
            self.assertIn("option 20011 (CURLOPT_WRITEFUNCTION) -> 0x10f7bee0 function", text)
            self.assertIn("holding a libcurl result (followed from 8 calls that return one): 3\n", text)
            self.assertIn("10fb8dc0 @ 10fb901a  push dword ptr [eax + 4]", text)
            self.assertIn("WLDAP32.dll (16 of 16)", text)
            committed = (ROOT / "docs" / "libcurl_binding_audit_functions.tsv").read_text(encoding="utf-8")
            self.assertEqual(inventory.read_text(encoding="utf-8"), committed)


if __name__ == "__main__":
    unittest.main()
