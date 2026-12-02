"""Tests of scripts/lift/d3d_attribute.py on events made up in the form tracerpt decodes them (watch_d3d.events): the
lines are watch_d3d.record's own, each with the DXGI call it was made in. The event form is that of the original's trace
of 2026-11-30 (X:\\Sandbox\\aeterna-k\\records\\original_20261130_210657.etl, its IDXGIFactory_CreateSwapChain start
event, EventID 218); the ids, tasks and fields here are made up for the test.

    python -m unittest scripts/test_d3d_attribute.py
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import d3d_attribute  # noqa: E402
import watch_d3d  # noqa: E402

DXGI, D3D11 = "Microsoft-Windows-DXGI", "Microsoft-Windows-Direct3D11"
TYPES = {(DXGI, "1", "0"): ("IDXGIFactory_CreateSwapChain", {"pDevice": "Pointer"}),
         (DXGI, "2", "0"): ("IDXGIAdapter_EnumOutputs", {"Output": "UInt32"}),
         (DXGI, "3", "0"): ("IDXGISwapChain_Present", {"SyncInterval": "UInt32"}),
         (DXGI, "4", "0"): ("Output", {"VidPnSourceID": "UInt32"}),
         (D3D11, "5", "0"): ("Texture2D", {"Width": "UInt32"}),
         (DXGI, "6", "0"): ("IDXGIFactory_MakeWindowAssociation", {"hWnd": "Pointer", "Flags": "UInt32"})}
IDS = {task: eid for (_, eid, _), (task, _) in TYPES.items()}


def event(task: str, opcode: str = "1", pid: str = "7", tid: str = "70", **data: str) -> str:
    provider = next(p for (p, eid, _), (t, _) in TYPES.items() if t == task)
    fields = "".join(f'\t\t<Data Name="{k}">{v}</Data>\n' for k, v in data.items())
    return (f'<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">\n\t<System>\n\t\t<Provider Name="{provider}" />\n'
            f"\t\t<EventID>{IDS[task]}</EventID>\n\t\t<Version>0</Version>\n\t\t<Opcode>{opcode}</Opcode>\n"
            f'\t\t<Execution ProcessID="{pid}" ThreadID="{tid}" ProcessorID="0" />\n\t</System>\n\t<EventData>\n{fields}\t</EventData>\n</Event>')


EVENTS = [
    event("Texture2D", Width="16"),                                    # no call open: a Direct3D 11 call's
    event("IDXGIFactory_CreateSwapChain", pDevice="0x1"),
    event("IDXGIAdapter_EnumOutputs", Output="0"),                     # DXGI's own call inside CreateSwapChain
    event("Output", VidPnSourceID="0"),
    event("IDXGIAdapter_EnumOutputs", "2", m_Ret="0"),
    event("IDXGISwapChain_Present", tid="71", SyncInterval="1"),       # another thread's call does not hold this one's lines
    event("Texture2D", Width="2560"),
    event("Texture2D", pid="8", Width="1"),                            # another process
    event("IDXGIFactory_CreateSwapChain", "2", m_Ret="0"),
    event("IDXGISwapChain_Present", tid="71", opcode="2", m_Ret="0"),
    event("IDXGISwapChain_Present", SyncInterval="1"),
    event("Texture2D", Width="2560"),
    event("IDXGISwapChain_Present", "2", m_Ret="0"),
]


class AttributeTests(unittest.TestCase):
    def test_each_line_with_the_call_it_was_made_in(self):
        lines = d3d_attribute.attributed(EVENTS, "7", TYPES, 64)
        self.assertEqual(lines, [
            ("1 create Texture2D(Width=16)", "no DXGI call"),
            ("1 create Output(VidPnSourceID=0)", "IDXGIFactory::CreateSwapChain > IDXGIAdapter::EnumOutputs"),
            ("1 create Texture2D(Width=2560)", "IDXGIFactory::CreateSwapChain"),
            ("1 IDXGIFactory::CreateSwapChain(pDevice=*) = 0", "IDXGIAdapter::EnumOutputs"),
            ("2 IDXGISwapChain::Present(SyncInterval=1) = 0", ""),
            ("1 create Texture2D(Width=2560)", "IDXGISwapChain::Present"),
            ("1 IDXGISwapChain::Present(SyncInterval=1) = 0", ""),
        ])

    def test_the_lines_are_watch_d3d_s_record(self):
        with mock.patch.object(watch_d3d, "events", lambda etl: iter(EVENTS)):
            record, unknown = watch_d3d.record(Path("x.etl"), "7", TYPES, 64)
        self.assertEqual(unknown, 0)
        self.assertEqual([line for line, _ in d3d_attribute.attributed(EVENTS, "7", TYPES, 64)], record)

    def test_through_and_the_record_check(self):
        lines = d3d_attribute.attributed(EVENTS, "7", TYPES, 64)
        self.assertEqual(d3d_attribute.through(lines, d3d_attribute.PRESENT), lines[:5])
        self.assertEqual(d3d_attribute.through(lines, None), lines)
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / "lifted.txt"
            record.write_text("".join(f"{line}\n" for line, _ in lines) + "1 more\n", encoding="utf-8")
            self.assertEqual(d3d_attribute.checked(lines[:5], record), "", "the record goes on past the part")
            record.write_text("".join(f"{line}\n" for line, _ in lines[:2]), encoding="utf-8")
            self.assertIn("is not the record of this trace: the same for 2 lines, then record: (no more)", d3d_attribute.checked(lines, record))
        self.assertEqual(d3d_attribute.checked(lines, None), "")

    def test_differences_name_what_each_line_was_made_in(self):
        original = d3d_attribute.attributed(EVENTS, "7", TYPES, 32)
        lifted = [pair for pair in original if "Width=16" not in pair[0]]
        self.assertEqual(d3d_attribute.differences(original, lifted),
                         ["delete original[0:1] lifted[0:0]", "  original      0  1 create Texture2D(Width=16)\n          made in: no DXGI call"])
        self.assertEqual(d3d_attribute.differences(original, original), [])


if __name__ == "__main__":
    unittest.main()
