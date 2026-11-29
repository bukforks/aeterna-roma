"""Dump every guest thread of a running live.exe from outside: the thread's lift_ctx (live_main.c g_c, a TLS
variable) gives guest EIP and registers, g_ring/g_thread_transfers its last control transfers, and the guest
stack (identity-mapped, same address in live.exe) the dwords that fall inside the DLL image (return-address
candidates). Read-only: threads are suspended only while their context is read.

    python guest_threads.py <pid> [ring entries to show]
"""
import ctypes
import ctypes.wintypes as w
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image import IMAGE_BASE, IMAGE_PATH  # noqa: E402

pid = int(sys.argv[1])
SHOW = int(sys.argv[2]) if len(sys.argv) > 2 else 12
with open(IMAGE_PATH, "rb") as _f:  # the DLL's SizeOfImage bounds the return-address candidates
    _hdr = _f.read(0x1000)
LO = IMAGE_BASE
HI = IMAGE_BASE + struct.unpack_from("<I", _hdr, struct.unpack_from("<I", _hdr, 0x3C)[0] + 0x18 + 56)[0]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
psapi = ctypes.WinDLL("psapi", use_last_error=True)
dbg = ctypes.WinDLL("dbghelp", use_last_error=True)
k32.OpenProcess.restype = w.HANDLE
k32.OpenThread.restype = w.HANDLE
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
hp = k32.OpenProcess(0x0400 | 0x0010, False, pid)
assert hp, ctypes.get_last_error()


def read(a, n):
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t()
    if a and k32.ReadProcessMemory(hp, ctypes.c_void_p(a), buf, n, ctypes.byref(got)) and got.value == n:
        return buf.raw
    return None


def q(a):
    b = read(a, 8)
    return struct.unpack("<Q", b)[0] if b else None


# live.exe base and TLS directory
hmods = (w.HMODULE * 1024)()
need = w.DWORD()
psapi.EnumProcessModulesEx(hp, hmods, ctypes.sizeof(hmods), ctypes.byref(need), 3)
base = None
for i in range(need.value // 8):
    name = ctypes.create_unicode_buffer(260)
    psapi.GetModuleBaseNameW(hp, ctypes.c_void_p(hmods[i]), name, 260)
    if name.value.lower() == "live.exe":
        base = hmods[i]
pe = struct.unpack_from("<I", read(base + 0x3C, 4))[0]
tls_rva, _ = struct.unpack_from("<II", read(base + pe + 0x18 + 0x70 + 9 * 8, 8))
start_raw, end_raw, addr_index = struct.unpack_from("<QQQ", read(base + tls_rva, 24))
tls_index = struct.unpack("<I", read(addr_index, 4))[0]

dbg.SymSetOptions(0x2)
dbg.SymInitializeW(hp, None, True)


class SYMBOL_INFOW(ctypes.Structure):
    _fields_ = [("SizeOfStruct", w.ULONG), ("TypeIndex", w.ULONG), ("Reserved", ctypes.c_ulonglong * 2),
                ("Index", w.ULONG), ("Size", w.ULONG), ("ModBase", ctypes.c_ulonglong), ("Flags", w.ULONG),
                ("Value", ctypes.c_ulonglong), ("Address", ctypes.c_ulonglong), ("Register", w.ULONG),
                ("Scope", w.ULONG), ("Tag", w.ULONG), ("NameLen", w.ULONG), ("MaxNameLen", w.ULONG),
                ("Name", ctypes.c_wchar * 256)]


def tls_off(name):
    si = SYMBOL_INFOW()
    si.SizeOfStruct = 88
    si.MaxNameLen = 255
    if not dbg.SymFromNameW(hp, "live!" + name, ctypes.byref(si)):
        raise SystemExit(f"symbol {name} not found ({ctypes.get_last_error()})")
    if si.Flags & 0x4000:  # SYMFLAG_TLSREL
        return si.Address
    return si.Address - start_raw


OFF_C, OFF_RING, OFF_N = tls_off("g_c"), tls_off("g_ring"), tls_off("g_thread_transfers")
si = SYMBOL_INFOW()  # g_ring's element count: its symbol size / 4
si.SizeOfStruct = 88
si.MaxNameLen = 255
dbg.SymFromNameW(hp, "live!g_ring", ctypes.byref(si))
RING = si.Size // 4 or 64
print(f"live.exe {base:#x} tls_index {tls_index} offsets g_c {OFF_C:#x} g_ring {OFF_RING:#x} ({RING}) n {OFF_N:#x}")

# import tokens (live_main.c: IMPORT_BASE 0xfffe0000 + i * 8 indexes g_imp, struct import is 184 bytes:
# char dll[64], name[96]; const shim *sh; LONG64 calls; uint32_t iat; uint8_t is_d3d, is_present)
gi = SYMBOL_INFOW()
gi.SizeOfStruct = 88
gi.MaxNameLen = 255
G_IMP = gi.Address if dbg.SymFromNameW(hp, "live!g_imp", ctypes.byref(gi)) else 0
_names = {}


def tok(v):
    if not (G_IMP and 0xfffe0000 <= v < 0xfffe0000 + 8192 * 8 and v % 8 == 0):
        return None
    if v not in _names:
        rec = read(G_IMP + (v - 0xfffe0000) // 8 * 184, 184)
        if rec is None:
            return None
        dll = rec[:64].split(b"\0")[0].decode("latin1")
        name = rec[64:160].split(b"\0")[0].decode("latin1")
        calls = struct.unpack_from("<q", rec, 168)[0]
        _names[v] = f"{dll}!{name}" + (f"[{calls}]" if calls else "")
    return _names[v]


def fmt(v):
    t = tok(v)
    return f"{v:08x}({t})" if t else f"{v:08x}"


class TBI(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_long), ("Teb", ctypes.c_void_p), ("Pid", ctypes.c_void_p),
                ("Tid", ctypes.c_void_p), ("Affinity", ctypes.c_void_p), ("Prio", ctypes.c_long), ("BasePrio", ctypes.c_long)]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ThreadID", w.DWORD), ("th32OwnerProcessID", w.DWORD),
                ("tpBasePri", w.LONG), ("tpDeltaPri", w.LONG), ("dwFlags", w.DWORD)]


snap = k32.CreateToolhelp32Snapshot(0x4, 0)
te = THREADENTRY32()
te.dwSize = ctypes.sizeof(te)
tids = []
ok = k32.Thread32First(snap, ctypes.byref(te))
while ok:
    if te.th32OwnerProcessID == pid:
        tids.append(te.th32ThreadID)
    ok = k32.Thread32Next(snap, ctypes.byref(te))
k32.CloseHandle(snap)

NAMES = "eax ecx edx ebx esp ebp esi edi".split()
for tid in tids:
    h = k32.OpenThread(0x0040 | 0x0002, False, tid)
    tbi = TBI()
    ntdll.NtQueryInformationThread(h, 0, ctypes.byref(tbi), ctypes.sizeof(tbi), None)
    k32.SuspendThread(h)
    try:
        arr = q(tbi.Teb + 0x58) if tbi.Teb else None
        blk = q(arr + 8 * tls_index) if arr else None
        cptr = q(blk + OFF_C) if blk else None
        if not cptr:
            continue
        cb = read(cptr, 0x28)
        ringb = read(blk + OFF_RING, 4 * RING)
        n = q(blk + OFF_N)
        r = struct.unpack_from("<8I", cb)
        eip = struct.unpack_from("<I", cb, 0x20)[0]
        stk = read(r[4], 0x1000) or b""
    finally:
        k32.ResumeThread(h)
    ring = struct.unpack(f"<{RING}I", ringb) if ringb else ()
    last = [ring[(n - 1 - i) % RING] for i in range(min(SHOW, n or 0, RING))] if ring else []
    rets = [v for v in struct.unpack(f"<{len(stk) // 4}I", stk) if LO <= v < HI][:16]
    print(f"tid {tid} transfers {n} eip {eip:#010x} {tok(eip) or ''} " + " ".join(f"{a}={v:08x}" for a, v in zip(NAMES, r)))
    print("    last transfers (newest first):", " ".join(fmt(x) for x in last))
    print("    guest stack DLL dwords:", " ".join(f"{x:08x}" for x in rets))
