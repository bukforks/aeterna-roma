"""docs/live_import_policy.md, the ledger of live.exe's answers that differ from what the original 32-bit process gets,
held to live.exe's shim table.

    python -m unittest scripts/test_live_import_policy.py

A constant-answer shim gives the guest the same answer whatever it asks and calls nothing: its body in
port/lifted_live/live_main.c (SHIM(name) { ... }) is, apart from comments and (void) casts, stores of constants to the
thread's last error or to an out-argument the guest passed, and one return of a constant. Every row of g_shims whose
function is one (sh_ret0, sh_ret1, sh_ret_mmsys_baddev, sh_wsa_enotsock, ... and any written later), and every row of
openssl_shims.c's OPENSSL_ROWS (each answers none, zero or one), must be named in a row of one of the ledger's tables:
its name as the shim table gives it, in backticks (`_BinkOpen@8`, `#151`, `IDirectInput8W#4`), in a row that also
names its DLL when the shim row gives one, and cites its shim's file and line (live_main.c:N or openssl_shims.c:N).
The ledger gives the line numbers of its own commit; this test does not hold them to later edits of the code.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "port" / "lifted_live"
LEDGER = ROOT / "docs" / "live_import_policy.md"

CONST = r"(?:\(\s*(?:uint32_t|DWORD|LONG)\s*\)\s*)?(?:0x[0-9a-fA-F]+u?|\d+u?|[A-Z][A-Z0-9_]*)"
STATEMENTS = tuple(re.compile(p) for p in (
    r"\(void\)\s*[ca]",
    rf"wr32\(\s*FS_BASE\s*\+\s*TEB_LAST_ERROR\s*,\s*{CONST}\s*\)",
    rf"(?:if\s*\(\s*a\[\d+\]\s*!=\s*0u\s*\)\s*)?wr32\(\s*a\[\d+\]\s*,\s*{CONST}\s*\)"))
RETURN = re.compile(rf"return\s+{CONST}")
ROW = re.compile(r"\b(SF|S|SDF|SD)\((?:\"([^\"]+)\"\s*,\s*)?(\w+)\s*,\s*\d+\)"
                 r"|\{\s*(NULL|\"[^\"]*\")\s*,\s*\"([^\"]+)\"\s*,\s*\d+u?\s*,\s*(\w+)\s*,")


def shim_bodies(text: str) -> dict[str, str]:
    """SHIM(name) -> its body, for every shim of the file."""
    out = {}
    for m in re.finditer(r"^SHIM\((\w+)\)\s*\{", text, re.M):
        i, depth = m.end(), 1
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out[m.group(1)] = text[m.end():i - 1]
    return out


def constant(body: str) -> bool:
    body = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", body, flags=re.S))
    statements = [s.strip() for s in body.split(";") if s.strip()]
    return bool(statements) and RETURN.fullmatch(statements[-1]) is not None \
        and all(any(p.fullmatch(s) for p in STATEMENTS) for s in statements[:-1])


def shim_rows(text: str) -> list[tuple[int, str | None, str, str]]:
    """(line, DLL or None, name, function) of every row of g_shims."""
    start = text.index("static const shim g_shims[] = {")
    table = text[start:text.index("};", start)]
    first = text.count("\n", 0, start) + 1
    out = []
    for m in ROW.finditer(table):
        line = first + table.count("\n", 0, m.start())
        if m.group(1):
            out.append((line, m.group(2) if m.group(1) in ("SD", "SDF") else None, m.group(3), "sh_" + m.group(3)))
        else:
            out.append((line, None if m.group(4) == "NULL" else m.group(4).strip('"'), m.group(5), m.group(6)))
    return out


def openssl_rows(text: str) -> list[tuple[int, str, str, str]]:
    """(line, DLL, #ordinal, export name) of every row of OPENSSL_ROWS."""
    return [(text.count("\n", 0, m.start()) + 1, f"{m.group(1)}.dll", f"#{m.group(2)}", m.group(3))
            for m in re.finditer(r"^\s*R\((\w+),\s*(\d+),\s*(\w+),\s*(none|zero|one)\)", text, re.M)]


def ledger_rows(text: str) -> list[tuple[set[str], str]]:
    """(the backticked names, the row's text) of every table row of the ledger."""
    return [(set(re.findall(r"`([^`]+)`", line)), line) for line in text.splitlines()
            if line.startswith("|") and not re.fullmatch(r"\|[-| ]+\|", line)]


def constant_rows() -> list[tuple[str, str | None, str, str]]:
    """(file, DLL or None, name, function) of every constant-answer row of live.exe's shim tables."""
    main = (LIVE / "live_main.c").read_text(encoding="utf-8")
    bodies = shim_bodies(main)
    out = [("live_main.c", dll, name, fn) for _, dll, name, fn in shim_rows(main) if fn[3:] in bodies and constant(bodies[fn[3:]])]
    ossl = (LIVE / "openssl_shims.c").read_text(encoding="utf-8")
    return out + [("openssl_shims.c", dll, ordinal, f"ossl ({export})") for _, dll, ordinal, export in openssl_rows(ossl)]


class ParserTests(unittest.TestCase):
    """The parse finds what it is meant to: without it the ledger test below would pass on nothing."""

    def test_every_row_of_g_shims_is_read(self):
        text = (LIVE / "live_main.c").read_text(encoding="utf-8")
        table = text[text.index("static const shim g_shims[] = {"):]
        table = table[:table.index("};")]
        written = len(re.findall(r"\b(?:SF|S|SDF|SD)\(", table)) + len(re.findall(r"\{\s*(?:NULL|\")", table))
        self.assertEqual(len(shim_rows(text)), written)

    def test_constant_answer_shims_are_told_from_the_others(self):
        bodies = shim_bodies((LIVE / "live_main.c").read_text(encoding="utf-8"))
        for name in ("ret0", "ret1", "ret_mmsys_baddev", "ret_nt_unsuccessful", "wsa_enotsock", "SetupDiGetClassDevsW",
                     "getaddrinfo", "IDirectInput8W_EnumDevices", "RegSetValueExW", "SteamAPI_Init"):
            self.assertTrue(constant(bodies[name]), name)
        for name in ("WSAGetLastError", "WSASetLastError", "htonl", "CoCreateInstance", "SteamAPI_Shutdown",
                     "GetTickCount", "BinkGetError", "IGameExplorer_change"):
            self.assertFalse(constant(bodies[name]), name)

    def test_the_openssl_rows_are_read(self):
        rows = openssl_rows((LIVE / "openssl_shims.c").read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 15)
        self.assertIn(("SSLEAY32.dll", "#183", "SSL_library_init"), [r[1:] for r in rows])


class LedgerTests(unittest.TestCase):
    def test_every_constant_answer_shim_has_a_row(self):
        rows = ledger_rows(LEDGER.read_text(encoding="utf-8"))
        missing = []
        for file, dll, name, fn in constant_rows():
            found = [line for names, line in rows if name in names and f"{file}:" in line
                     and (dll is None or dll.lower().removesuffix(".dll") in line.lower() or dll == "com")]
            if not found:
                missing.append(f"{dll + '!' if dll else ''}{name} ({file}, {fn})")
        self.assertEqual(missing, [], "constant-answer shims the ledger has no row for")


if __name__ == "__main__":
    unittest.main()
