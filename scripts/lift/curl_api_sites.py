"""Engine calls into the image's statically linked libcurl, by API entry.

The work list for binding an upstream x64 libcurl at its API entries
(docs/libcurl_binding_audit.md), the counterpart of lua_api_sites.py. It
decodes the image and reports:

  * the libcurl version the image carries (its DICT client banner) and the
    protocol handlers compiled in (the handler table of url.c);
  * every direct call/jmp from engine code (anything outside the libcurl
    block below) into libcurl, grouped by target, with the marshalling the
    entry needs across the 32-bit-guest / x64-native boundary;
  * engine calls that land on a libcurl function that is not an exported
    entry (none today: a binding would have to keep such a function lifted);
  * the arguments at every engine curl_easy_setopt, curl_easy_getinfo and
    curl_formadd site, on every path into the call: the option number, its
    argument class, the image's own Curl_setopt case for it and how many
    argument dwords that case reads, and each function pointer the engine
    hands to libcurl (the callbacks out of native libcurl into guest code);
  * reach-ins: engine immediates or relocated data pointing into libcurl code,
    engine references to libcurl's writable data, and engine memory operands
    based on a value a libcurl entry returned (followed through registers and
    stack slots of the calling function, not through object fields; read-only
    literals libcurl shares with the engine are not checked);
  * the imports libcurl code calls, by DLL, and the engine functions outside
    libcurl that call the same TLS and LDAP DLLs. OpenSSL ordinals are named
    from the libeay32.dll / ssleay32.dll next to the image when they are
    there, WS2_32 and WLDAP32 ordinals from C:\\Windows\\SysWOW64.

    python scripts/lift/curl_api_sites.py                     report to stdout
    python scripts/lift/curl_api_sites.py --tsv out.tsv       and the per-entry table as TSV
    python scripts/lift/curl_api_sites.py --functions-tsv F   and the inventory of the block as TSV
    python scripts/lift/curl_api_sites.py --image PATH        binary elsewhere

Exit status 1 when an engine call targets a libcurl function that is not an
export, when engine code or engine data references libcurl code or libcurl's
writable data, when the engine passes an option the image's Curl_setopt
does not handle, or when a path from a libcurl result ends at an indirect jump
(or the state limit) with the value still held. Indirect calls (function
pointers, vtables) are not followed.
Option and info names are upstream curl.h names (not in the image); the
numbers, classes and case behaviour come from the image.
"""
from __future__ import annotations

import argparse
import bisect
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

import image as image_mod
from image import IMAGE_BASE, ROOT, load_functions, load_image

# libcurl code in the image: one contiguous run of 638 functions. Below it is
# FaceFX (0x10f10230, called from FaceFX 0x10f0afb0); at its top the engine's
# remote-link code starts (0x10f42d20, called by engine 0x100a3460). Inside it
# every direct callee outside the run is CRT, zlib, an import or a folded
# trivial body; see the audit document for the evidence at each edge.
CURL_BLOCK = (0x10F10310, 0x10F42D20)
PROTOCOLS = 0x1183F4A0      # url.c protocols[]: NULL-terminated Curl_handler pointers
HANDLER_DWORDS = 17         # scheme, 13 function pointers, defport, protocol, flags
CURL_SETOPT = 0x10F18330    # Curl_setopt(data, option, va): curl_easy_setopt calls it at 0x10f10978
SETOPT_UNKNOWN = 0x10F1A12F # its default case: returns 0x30 (CURLE_UNKNOWN_OPTION)
SETSTROPT = 0x10F1C8C0      # Curl_setstropt: frees the old string, keeps Curl_cstrdup's copy
ALLOC_HOOKS = {             # stored by curl_global_init 0x10f10a08.. and curl_global_init_mem 0x10f10b01..
    0x119750CC: "Curl_cmalloc", 0x119750D0: "Curl_cfree", 0x119750D4: "Curl_crealloc",
    0x119750D8: "Curl_cstrdup", 0x119750DC: "Curl_ccalloc",
}
VERSION_RE = rb"CLIENT libcurl (\d+\.\d+\.\d+)\r\n"  # dict.c's banner; curl_version is not in the image
SYSTEM_DLLS = Path("C:/Windows/SysWOW64")  # ordinal names of WS2_32 / WLDAP32 imports (read only)


def in_curl(addr: int) -> bool:
    return CURL_BLOCK[0] <= addr < CURL_BLOCK[1]


# Option argument classes by number (curl.h CURLOPTTYPE_* bases, upstream ABI).
# The image agrees where checked: Curl_setopt's case for an OFF_T option reads
# two dwords (30120 at 0x10f1a095), every other case one.
def option_class(opt: int) -> str:
    if opt >= 30000:
        return "off_t"
    if opt >= 20000:
        return "function"
    if opt >= 10000:
        return "objectpoint"
    return "long"


# CURLINFO result classes by the 0xf00000 mask Curl_getinfo tests at 0x10f1cae8.
def info_class(info: int) -> str:
    return {0x100000: "string", 0x200000: "long", 0x300000: "double", 0x400000: "slist"}.get(info & 0xF00000, "?")


# Upstream curl.h names for the numbers the engine passes (not checked against source).
OPTION_NAMES = {
    47: "CURLOPT_POST", 60: "CURLOPT_POSTFIELDSIZE", 64: "CURLOPT_SSL_VERIFYPEER",
    80: "CURLOPT_HTTPGET", 81: "CURLOPT_SSL_VERIFYHOST", 10001: "CURLOPT_WRITEDATA",
    10002: "CURLOPT_URL", 10010: "CURLOPT_ERRORBUFFER", 10015: "CURLOPT_POSTFIELDS",
    10023: "CURLOPT_HTTPHEADER", 10024: "CURLOPT_HTTPPOST", 10036: "CURLOPT_CUSTOMREQUEST",
    10065: "CURLOPT_CAINFO", 10165: "CURLOPT_COPYPOSTFIELDS", 10173: "CURLOPT_USERNAME",
    10174: "CURLOPT_PASSWORD", 20011: "CURLOPT_WRITEFUNCTION",
}
INFO_NAMES = {0x200002: "CURLINFO_RESPONSE_CODE"}
FORM_NAMES = {1: "CURLFORM_COPYNAME", 10: "CURLFORM_FILE", 17: "CURLFORM_END"}

# Marshalling tags, per entry the engine calls:
#   handle    returns a CURL*/CURLM* the guest keeps in 32-bit fields (native allocation < 4 GiB)
#   lazy-init runs curl_global_init(3) when libcurl is not initialised (0x10f105a1..0x10f105ac)
#   global    process-wide cleanup: the next init installs the CRT allocator again (0x10f10a08..)
#   setopt    option-typed vararg: width and conversion by option class, callbacks get trampolines
#   info-out  writes through a guest pointer; width by CURLINFO class
#   form      (option, value) vararg pairs ending in CURLFORM_END; writes two httppost pointers
#             through guest slots that are 4 bytes wide (native writes would be 8)
#   slist     takes or returns a curl_slist* (native nodes, < 4 GiB)
#   int-out   writes an int through a guest pointer (same width both sides)
#   msg       returns a CURLMsg* the guest reads at +4 (guest record is 12 bytes)
#   calls-out runs transfers: native libcurl calls guest callbacks from inside
#   blocking  a whole transfer in one call (network, resolver thread)
TAGS = {
    "curl_easy_init": "handle lazy-init", "curl_easy_setopt": "setopt",
    "curl_easy_perform": "blocking calls-out", "curl_easy_cleanup": "", "curl_easy_reset": "",
    "curl_easy_getinfo": "info-out", "curl_slist_append": "slist", "curl_slist_free_all": "slist",
    "curl_formadd": "form", "curl_formfree": "", "curl_multi_init": "handle",
    "curl_multi_add_handle": "", "curl_multi_remove_handle": "", "curl_multi_perform": "int-out calls-out",
    "curl_multi_info_read": "msg int-out", "curl_multi_cleanup": "", "curl_global_cleanup": "global",
}
NARGS = {"curl_easy_setopt": 3, "curl_easy_getinfo": 3, "curl_formadd": 7, "curl_slist_append": 2}

# Names this audit verified by disassembly (address: (name, evidence)). The
# rest of the inventory comes from the export table, the hand models in
# port/recovered_types (read only) and the function_contracts labels.
AUDITED = {
    0x10F18330: ("Curl_setopt", "called by curl_easy_setopt with (data, option, &va) at 0x10f10978; option 20011 installs fwrite at +0x180 when NULL (0x10f19e0a); default case returns 0x30"),
    0x10F1C8C0: ("Curl_setstropt", "frees *slot through Curl_cfree, stores Curl_cstrdup(arg), 0x1b on failure"),
    0x10F1CAD0: ("Curl_getinfo", "called by curl_easy_getinfo at 0x10f1058c; dispatches on info & 0xf00000 (0x10f1cae8)"),
    0x10F178C0: ("Curl_init_userdefined", "out/in/err from __acrt_iob_func(1/0/2), fwrite and fread defaults (0x10f178e5, 0x10f178ee)"),
    0x10F17B10: ("Curl_open", "called by curl_easy_init with an out pointer at 0x10f105bc; fwrite default at +0x180 (0x10f17be2)"),
    0x10F1D030: ("Curl_client_write", "calls the write callback at data+0x180 (0x10f1d0e4, 0x10f1d147)"),
    0x10F233E0: ("multi_runsingle", "fills the 12-byte CURLMsg {1, easy, result} at 0x10f241aa..0x10f241b7 and queues it on multi+0x48"),
    0x10F24970: ("Curl_thread_create", "_beginthreadex(NULL, 0, fn, arg, 0, NULL) at 0x10f24980"),
    0x10F249A0: ("Curl_thread_join", "WaitForSingleObject(INFINITE) then CloseHandle"),
    0x10F12CC0: ("init_resolve_thread", "Curl_thread_create(getaddrinfo_thread 0x10f12c40, ...) at 0x10f12d95"),
    0x10F12C40: ("getaddrinfo_thread", "resolver thread start routine; calls Curl_getaddrinfo_ex 0x10f21530"),
    0x10F3FB40: ("FormAdd", "called by curl_formadd with (httppost**, last**, &va) at 0x10f403fd; option 0x11 ends the list (0x10f3fb9d)"),
    0x10F2B5E0: ("Curl_unencode_deflate_write", "inflateInit_(z, \"1.2.3\", 0x38) at 0x10f2b615"),
    0x10F2B690: ("Curl_unencode_gzip_write", "zlibVersion() against \"1.2.0.4\" at 0x10f2b6cf, then inflateInit2_(z, 47 or -15, \"1.2.3\", 0x38)"),
}


# --- image helpers (pure Python; the decoder is imported lazily) ------------

def sections(image: bytes):
    pe = int.from_bytes(image[0x3C:0x40], "little")
    n = int.from_bytes(image[pe + 6:pe + 8], "little")
    table = pe + 24 + int.from_bytes(image[pe + 20:pe + 22], "little")
    for i in range(n):
        s = table + 40 * i
        name = image[s:s + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, rva, rsize, rptr = struct.unpack_from("<IIII", image, s + 8)
        flags = struct.unpack_from("<I", image, s + 36)[0]
        yield name, rva, vsize, rptr, rsize, flags


def writable(addr: int, image: bytes) -> bool:
    for _, rva, vsize, _, _, flags in sections(image):
        if IMAGE_BASE + rva <= addr < IMAGE_BASE + rva + vsize:
            return bool(flags & 0x80000000)
    return False


def file_offset(addr: int, image: bytes):
    for _, rva, vsize, rptr, rsize, _ in sections(image):
        if IMAGE_BASE + rva <= addr < IMAGE_BASE + rva + min(vsize, rsize):
            return addr - IMAGE_BASE - rva + rptr
    return None


def cstr(image: bytes, addr: int, limit: int = 200, base: int = IMAGE_BASE):
    """The printable NUL-terminated string at addr, or None."""
    off = addr - base
    if not 0 <= off < len(image):
        return None
    end = image.find(b"\0", off, off + limit)
    s = image[off:end if end >= 0 else off + limit]
    if len(s) >= 2 and all(32 <= c < 127 or c in (9, 10, 13) for c in s):
        return s.decode("ascii")
    return None


def exports(image: bytes) -> list[tuple[int, str]]:
    """(address, name) of every named export of the mapped image, in name order.

    Several FaceFX names can share one address (identical bodies folded)."""
    pe = int.from_bytes(image[0x3C:0x40], "little")
    rva, size = struct.unpack_from("<II", image, pe + 24 + 96)
    if not rva:
        return []
    n_funcs, n_names, funcs, names, ords = struct.unpack_from("<IIIII", image, rva + 20)
    out = []
    for i in range(n_names):
        name_rva = struct.unpack_from("<I", image, names + 4 * i)[0]
        ordinal = struct.unpack_from("<H", image, ords + 2 * i)[0]
        target = struct.unpack_from("<I", image, funcs + 4 * ordinal)[0]
        if not rva <= target < rva + size:  # not a forwarder
            out.append((IMAGE_BASE + target, cstr(image, IMAGE_BASE + name_rva)))
    return out


def imports(image: bytes) -> dict[int, tuple[str, str]]:
    """IAT slot -> (dll, name or #ordinal) of the mapped image."""
    pe = int.from_bytes(image[0x3C:0x40], "little")
    rva = struct.unpack_from("<I", image, pe + 24 + 104)[0]
    out = {}
    while rva:
        ilt, _, _, name_rva, iat = struct.unpack_from("<IIIII", image, rva)
        if not name_rva:
            break
        dll = cstr(image, IMAGE_BASE + name_rva)
        k = 0
        while True:
            e = struct.unpack_from("<I", image, (ilt or iat) + 4 * k)[0]
            if not e:
                break
            name = f"#{e & 0xFFFF}" if e & 0x80000000 else cstr(image, IMAGE_BASE + e + 2)
            out[IMAGE_BASE + iat + 4 * k] = (dll, name)
            k += 1
        rva += 20
    return out


def dll_ordinals(path: Path) -> dict[int, str]:
    """ordinal -> name from a DLL's export table (raw file, read only)."""
    if not path.is_file():
        return {}
    img = _map_any(path.read_bytes())
    pe = int.from_bytes(img[0x3C:0x40], "little")
    rva = struct.unpack_from("<I", img, pe + 24 + 96)[0]
    ordinal_base, _, n_names, _, names, ords = struct.unpack_from("<IIIIII", img, rva + 16)
    out = {}
    for i in range(n_names):
        name_rva = struct.unpack_from("<I", img, names + 4 * i)[0]
        out[ordinal_base + struct.unpack_from("<H", img, ords + 2 * i)[0]] = img[name_rva:img.index(b"\0", name_rva)].decode("ascii")
    return out


def _map_any(raw: bytes) -> bytes:
    """Map a PE32 file at RVA 0 (no base check)."""
    pe = struct.unpack_from("<I", raw, 0x3C)[0]
    n, opt_size = struct.unpack_from("<H", raw, pe + 6)[0], struct.unpack_from("<H", raw, pe + 20)[0]
    size_of_image, size_of_headers = struct.unpack_from("<II", raw, pe + 24 + 56)
    out = bytearray(size_of_image)
    out[:size_of_headers] = raw[:size_of_headers]
    table = pe + 24 + opt_size
    for i in range(n):
        vsize, rva, rsize, rptr = struct.unpack_from("<IIII", raw, table + 40 * i + 8)
        k = min(rsize, max(vsize, rsize), len(raw) - rptr)
        out[rva:rva + k] = raw[rptr:rptr + k]
    return bytes(out)


def handler_records(image: bytes, table: int = PROTOCOLS):
    """[(record address, scheme, defport, protocol bits)] from url.c's protocols[]."""
    out = []
    while True:
        rec = struct.unpack_from("<I", image, table - IMAGE_BASE)[0]
        if rec == 0:
            return out
        d = struct.unpack_from(f"<{HANDLER_DWORDS}I", image, rec - IMAGE_BASE)
        out.append((rec, cstr(image, d[0]), d[14], d[15]))
        table += 4


def record_start(image: bytes, loc: int, schemes: set[str]):
    """Start of the handler record holding the code pointer at loc, or None.

    A record is HANDLER_DWORDS dwords: a pointer to one of the scheme names of
    protocols[], then 13 pointers that are zero or point into the libcurl block.
    """
    for start in range(loc - 4, loc - 4 * 14, -4):
        d = struct.unpack_from(f"<{HANDLER_DWORDS}I", image, start - IMAGE_BASE)
        if cstr(image, d[0]) in schemes and all(v == 0 or in_curl(v) for v in d[1:14]) and start + 4 * 14 > loc:
            return start
    return None


def version(image: bytes, base: int = IMAGE_BASE) -> list[tuple[int, str, str]]:
    """[(address, version, banner)] for each libcurl DICT banner in the image."""
    return [(base + m.start(), m.group(1).decode(), cstr(image, base + m.start(), base=base))
            for m in re.finditer(VERSION_RE, image)]


# --- decoding ---------------------------------------------------------------

def decoder():
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = True
    return md


def one(md, image: bytes, addr: int):
    return next(md.disasm(image[addr - IMAGE_BASE:addr - IMAGE_BASE + 16], addr, 1))


JCC = ("je", "jne", "jg", "jge", "jl", "jle", "ja", "jae", "jb", "jbe")


def trace_switch(md, image: bytes, entry: int, value: int, limit: int = 64):
    """(case address, esp delta at the case) of a switch on the second cdecl argument.

    Follows the compare chains, range checks, byte index tables and jump tables
    the compiler emitted from the function entry, with the option in the
    register the function loads it into. None when the dispatch is not of that
    shape.
    """
    from capstone import x86_const as X
    eip, reg, val, flags, delta, target = entry, None, 0, None, 0, None
    for _ in range(limit):
        ins = one(md, image, eip)
        ops, m, nxt = ins.operands, ins.mnemonic, eip + ins.size
        on_reg = reg is not None and ops and ops[0].type == X.X86_OP_REG and ops[0].reg == reg
        if m == "push":
            delta += 4
        elif m == "pop":
            delta -= 4
            if on_reg:
                return None
        elif m == "sub" and ops[0].type == X.X86_OP_REG and ops[0].reg == X.X86_REG_ESP:
            delta += ops[1].imm
        elif reg is None:
            if m == "mov" and ops[0].type == X.X86_OP_REG and ops[1].type == X.X86_OP_MEM and \
                    ops[1].mem.base == X.X86_REG_ESP and ops[1].mem.index == 0 and ops[1].mem.disp == 8 + delta:
                reg, val = ops[0].reg, value & 0xFFFFFFFF
            elif m != "xor" or ops[0].type != X.X86_OP_REG or ops[0].reg in (X.X86_REG_EAX,):
                return None
        elif m == "cmp" and on_reg and ops[1].type == X.X86_OP_IMM:
            flags = (val, ops[1].imm & 0xFFFFFFFF)
        elif m in JCC and flags:
            a, b = flags
            sa, sb = (a - (1 << 32) if a >> 31 else a), (b - (1 << 32) if b >> 31 else b)
            if {"je": a == b, "jne": a != b, "jg": sa > sb, "jge": sa >= sb, "jl": sa < sb, "jle": sa <= sb,
                    "ja": a > b, "jae": a >= b, "jb": a < b, "jbe": a <= b}[m]:
                nxt = target = ops[0].imm
        elif m == "jmp" and ops[0].type == X.X86_OP_IMM:
            nxt = target = ops[0].imm
        elif m in ("add", "sub") and on_reg and ops[1].type == X.X86_OP_IMM:
            val = (val + (ops[1].imm if m == "add" else -ops[1].imm)) & 0xFFFFFFFF
            flags = None
        elif m == "movzx" and on_reg and ops[1].type == X.X86_OP_MEM and ops[1].mem.base == reg and ops[1].size == 1:
            val = image[(val + ops[1].mem.disp - IMAGE_BASE) & 0xFFFFFFFF]
        elif m == "jmp" and ops[0].type == X.X86_OP_MEM and ops[0].mem.index == reg and ops[0].mem.scale == 4:
            slot = (val * 4 + ops[0].mem.disp) & 0xFFFFFFFF
            nxt = target = int.from_bytes(image[slot - IMAGE_BASE:slot - IMAGE_BASE + 4], "little")
        elif on_reg or ins.group(X.X86_GRP_JUMP) or m in ("ret", "call"):
            return (target if target is not None else eip), delta
        eip = nxt
    return None


def case_reads(md, image: bytes, case: int, delta: int, arg: int = 3, limit: int = 80):
    """(dword offsets read through the arg-th cdecl argument, callees) of one case body.

    Linear from the case address, following unconditional jumps, to the first ret.
    Callees are function addresses or ("ind", slot) for call [slot].
    """
    from capstone import x86_const as X
    disp = 4 * arg + delta
    eip, regs, reads, callees, seen = case, set(), set(), [], set()
    for _ in range(limit):
        if eip in seen:
            break
        seen.add(eip)
        ins = one(md, image, eip)
        ops, m, nxt = ins.operands, ins.mnemonic, eip + ins.size
        if m == "mov" and ops[0].type == X.X86_OP_REG and ops[1].type == X.X86_OP_MEM and \
                ops[1].mem.base == X.X86_REG_ESP and ops[1].mem.index == 0 and ops[1].mem.disp == disp:
            regs.add(ops[0].reg)
        else:
            for op in ops:
                if op.type == X.X86_OP_MEM and op.mem.base in regs and op.mem.index == 0:
                    reads.add(op.mem.disp)
            if ops and ops[0].type == X.X86_OP_REG and m not in ("cmp", "test", "push"):
                regs.discard(ops[0].reg)
        if m == "push":
            delta += 4
            disp += 4
        elif m == "pop":
            delta -= 4
            disp -= 4
        elif m == "add" and ops[0].type == X.X86_OP_REG and ops[0].reg == X.X86_REG_ESP:
            disp -= ops[1].imm
        if m == "call":
            if ops[0].type == X.X86_OP_IMM:
                callees.append(ops[0].imm)
            elif ops[0].type == X.X86_OP_MEM and ops[0].mem.base == 0:
                callees.append(("ind", ops[0].mem.disp & 0xFFFFFFFF))
        if m == "ret":
            break
        if m == "jmp" and ops[0].type == X.X86_OP_IMM:
            nxt = ops[0].imm
        eip = nxt
    return sorted(reads), callees


class Flow:
    """Instructions of one function with predecessor edges, for backward walks."""

    def __init__(self, md, image: bytes, fn):
        from capstone import x86_const as X
        self.X, self.md = X, md
        self.insns = [i for lo, hi in fn.ranges for i in md.disasm(image[lo - IMAGE_BASE:hi - IMAGE_BASE], lo)]
        self.index = {i.address: k for k, i in enumerate(self.insns)}
        self.preds = defaultdict(list)
        self.succs = defaultdict(list)
        for k, i in enumerate(self.insns):
            if i.mnemonic not in ("jmp", "ret") and k + 1 < len(self.insns):
                self.preds[k + 1].append(k)
                self.succs[k].append(k + 1)
            if i.group(X.X86_GRP_JUMP) and i.operands and i.operands[0].type == X.X86_OP_IMM:
                t = self.index.get(i.operands[0].imm)
                if t is not None:
                    self.preds[t].append(k)
                    self.succs[k].append(t)

    def args(self, site: int, n: int, pops, max_paths: int = 32):
        """Distinct argument tuples of the call at site, one per path into it.

        Walks back from the call collecting pushes; pushes belonging to an
        earlier call are skipped by its add esp cleanup or its callee pop bytes
        (pops: callee address -> bytes). Each tuple element is an int
        (immediate), ("mem", addr) for push [addr], ("reg", insn) for a register
        and the instruction that last set it on that path, or ("op", text).
        """
        X = self.X
        out, stack = set(), [(self.index[site] - 1, 0, (), {}, 0)]
        paths = 0
        while stack and paths < max_paths:
            k, skip, got, pending, steps = stack.pop()
            while k >= 0 and steps < 200:
                i = self.insns[k]
                ops = i.operands
                if i.id == X.X86_INS_PUSH and len(got) < n:
                    if skip:
                        skip -= 1
                    else:
                        op = ops[0]
                        if op.type == X.X86_OP_IMM:
                            got += (op.imm & 0xFFFFFFFF,)
                        elif op.type == X.X86_OP_MEM and op.mem.base == 0 and op.mem.index == 0:
                            got += (("mem", op.mem.disp & 0xFFFFFFFF),)
                        elif op.type == X.X86_OP_REG:
                            got += (("reg", op.reg),)
                            pending = dict(pending)
                            pending.setdefault(op.reg, len(got) - 1)
                        else:
                            got += (("op", i.op_str),)
                elif i.id == X.X86_INS_POP:
                    skip += 1
                elif i.mnemonic == "add" and ops[0].type == X.X86_OP_REG and ops[0].reg == X.X86_REG_ESP:
                    skip += ops[1].imm // 4
                elif i.id == X.X86_INS_CALL and ops[0].type == X.X86_OP_IMM:
                    skip += pops.get(ops[0].imm, 0) // 4
                if pending and ops and ops[0].type == X.X86_OP_REG and ops[0].reg in pending and \
                        i.id != X.X86_INS_PUSH and i.mnemonic not in ("cmp", "test"):
                    pending = dict(pending)
                    slot = pending.pop(ops[0].reg)
                    got = got[:slot] + (("reg", i),) + got[slot + 1:]
                if pending and i.id == X.X86_INS_CALL and X.X86_REG_EAX in pending:
                    pending = dict(pending)
                    slot = pending.pop(X.X86_REG_EAX)
                    got = got[:slot] + (("reg", i),) + got[slot + 1:]
                if len(got) >= n and not pending:
                    break
                ps = self.preds.get(k, [])
                if not ps:
                    break
                for p in ps[1:]:
                    stack.append((p, skip, got, pending, steps + 1))
                k, steps = ps[0], steps + 1
            for reg, slot in pending.items():
                got = got[:slot] + (("op", self.md.reg_name(reg)),) + got[slot + 1:]
            out.add(got)
            paths += 1
        return sorted(out, key=repr)


MSG_EASY = 4  # CURLMsg easy handle: multi_runsingle stores it at +4 of the 12-byte record (0x10f241aa..0x10f241b7)


def held_uses(flow: Flow, site: int, label: str, pops, max_states: int = 50000):
    """Memory operands based on the value the libcurl call at site returned, on every path from the call.

    The value (eax after the call) is followed forward through the function's
    flow graph: register copies, esp-relative stack slots (stores, pushes,
    reloads and pops; esp is tracked through push, pop, add/sub esp and the pop
    bytes of direct callees, and slots are dropped after a call whose pop bytes
    are not known), and from a curl_multi_info_read CURLMsg* into the easy
    handle loaded from +4. Not followed: copies into other memory (object
    fields) and other functions. Returns (uses, cut): uses are (address, text,
    label of the value) for each instruction whose memory operand has the
    value as base or index (lea excluded); cut lists the indirect jumps where
    a path ended with the value still held, plus "states" when max_states ran
    out.
    """
    X = flow.X
    esp, reg_t, mem_t, imm_t = X.X86_REG_ESP, X.X86_OP_REG, X.X86_OP_MEM, X.X86_OP_IMM
    uses, cut, seen = {}, set(), set()
    work = [(flow.index[site] + 1, ((X.X86_REG_EAX, label),), (), 0)]
    while work:
        item = work.pop()
        if item in seen:
            continue
        if len(seen) >= max_states:
            cut.add("states")
            break
        seen.add(item)
        k, regs, slots, delta = item  # slot keys: displacement from the esp right after the call
        if k >= len(flow.insns):
            continue
        regs, slots = dict(regs), None if slots is None else dict(slots)
        ins = flow.insns[k]
        ops, m = ins.operands, ins.mnemonic

        def value(op):
            if op.type == reg_t:
                return regs.get(op.reg)
            if op.type == mem_t and op.mem.index == 0:
                if op.mem.base == esp:
                    return None if slots is None else slots.get(op.mem.disp - delta)
                if regs.get(op.mem.base) == "curl_multi_info_read" and op.mem.disp == MSG_EASY:
                    return "CURLMsg+4 (easy handle)"
            return None

        for op in ops:
            if op.type == mem_t and m not in ("lea", "nop") and (op.mem.base in regs or op.mem.index in regs):
                uses.setdefault(ins.address, (ins.address, f"{m} {ins.op_str}", regs.get(op.mem.base) or regs.get(op.mem.index)))
        if m == "ret":
            continue
        if m == "push":
            v, delta = value(ops[0]), delta + 4
            if slots is not None:
                slots.pop(-delta, None)
                if v:
                    slots[-delta] = v
        elif m == "pop":
            v = None if slots is None else slots.get(-delta)
            delta -= 4
            if ops[0].type == reg_t:
                regs.pop(ops[0].reg, None)
                if v:
                    regs[ops[0].reg] = v
        elif m in ("add", "sub") and ops[0].type == reg_t and ops[0].reg == esp and ops[1].type == imm_t:
            delta += ops[1].imm if m == "sub" else -ops[1].imm
        elif m == "call":
            for r in (X.X86_REG_EAX, X.X86_REG_ECX, X.X86_REG_EDX):
                regs.pop(r, None)
            target = ops[0].imm if ops[0].type == imm_t else None
            if target in pops:
                delta -= pops[target]
            else:
                slots = None
        elif m == "leave" or (ops and ops[0].type == reg_t and ops[0].reg == esp and m not in ("cmp", "test")):
            slots = None
        elif ops and ops[0].type == reg_t and m not in ("cmp", "test"):
            v = value(ops[1]) if m == "mov" and len(ops) == 2 else None
            regs.pop(ops[0].reg, None)
            if v:
                regs[ops[0].reg] = v
        elif ops and ops[0].type == mem_t and ops[0].mem.base == esp and ops[0].mem.index == 0 and \
                m not in ("cmp", "test") and slots is not None:
            v = value(ops[1]) if m == "mov" and len(ops) == 2 else None
            slots.pop(ops[0].mem.disp - delta, None)
            if v:
                slots[ops[0].mem.disp - delta] = v
        if slots is None:
            delta = 0
        else:
            slots = {key: v for key, v in slots.items() if key >= -delta}  # nothing below esp
        if not regs and not slots:
            continue
        if m == "jmp" and ops[0].type != imm_t:
            cut.add(f"{ins.address:08x}")
        state = (tuple(sorted(regs.items())), None if slots is None else tuple(sorted(slots.items())), delta)
        for s in flow.succs.get(k, ()):
            work.append((s,) + state)
    return sorted(uses.values()), sorted(cut)


def describe(arg, image: bytes, names: dict[int, str]) -> str:
    from capstone import x86_const as X
    if isinstance(arg, int):
        s = cstr(image, arg)
        return f"{arg:#x}" + (f" {s!r}" if s else "") + (f" <{names[arg]}>" if arg in names else "")
    kind, v = arg
    if kind == "mem":
        s = cstr(image, struct.unpack_from("<I", image, v - IMAGE_BASE)[0]) if IMAGE_BASE <= v < IMAGE_BASE + len(image) else None
        return f"[{v:#x}]" + (f"={s!r}" if s else "")
    if kind == "reg":
        ins = v
        text = f"{ins.mnemonic} {ins.op_str}"
        if ins.mnemonic == "call" and ins.operands[0].type == X.X86_OP_IMM:
            t = ins.operands[0].imm
            text = f"result of {names.get(t, hex(t))}"
        elif ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == X.X86_OP_IMM:
            text = describe(ins.operands[1].imm & 0xFFFFFFFF, image, names)
        return f"({text})"
    return str(v)


# --- the report -------------------------------------------------------------

def recovered_names() -> dict[int, tuple[str, str]]:
    """address -> (model function, file) from port/recovered_types/curl_*_ops.c comments (read only)."""
    out = {}
    for path in sorted((ROOT / "port" / "recovered_types").glob("curl_*_ops.c")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"/\* 0x([0-9a-f]{8})\b[^*]*\*/\s*\n(?:static\s+)?[\w\s*]+?\b(rome2_l\d+_\w+)\s*\(", text):
            out.setdefault(int(m.group(1), 16), (m.group(2), path.name))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tsv", help="write the per-entry table here")
    ap.add_argument("--functions-tsv", help="write the inventory of the libcurl block here")
    ap.add_argument("--image", type=Path, help="path of empire.retail.dll (default: the checkout's copy)")
    args = ap.parse_args(argv)
    if args.image:
        image_mod.IMAGE_PATH = args.image
    from capstone import x86_const as X
    from live_extra import load_extra

    image = load_image()
    md = decoder()
    contracts = {f.addr: f for f in load_functions()}
    fns = dict(contracts)
    for f in load_extra():
        fns.setdefault(f.addr, f)
    spans = sorted((lo, hi, f.addr) for f in fns.values() for lo, hi in f.ranges)
    export_list = exports(image)
    exp = {}
    for a, n in export_list:
        exp.setdefault(a, n)
    iat = imports(image)
    names = {a: n for a, n in exp.items() if in_curl(a)}  # other export names on folded bodies mislead
    pops = {a: f.pop_bytes for a, f in fns.items()}

    def owner(addr: int):
        i = bisect.bisect_right(spans, (addr, 1 << 40, 0)) - 1
        while i >= 0 and addr - spans[i][0] < 0x200000:
            if spans[i][0] <= addr < spans[i][1]:
                return spans[i][2]
            i -= 1
        return None

    def insns(fa):
        for lo, hi in fns[fa].ranges:
            yield from md.disasm(image[lo - IMAGE_BASE:hi - IMAGE_BASE], lo)

    status = 0
    print("libcurl block", f"[{CURL_BLOCK[0]:#x}, {CURL_BLOCK[1]:#x})",
          f"{sum(1 for a in fns if in_curl(a))} functions,",
          f"{sum(fns[a].size for a in fns if in_curl(a))} bytes")
    for addr, ver, banner in version(image):
        print(f"version {ver}: {banner!r} at {addr:#x} (file offset {file_offset(addr, image):#x})")
    recs = handler_records(image)
    print("protocols: " + ", ".join(f"{s} {port}" for _, s, port, _ in recs))
    curl_exp = {a: n for a, n in exp.items() if n.startswith("curl_")}
    print(f"exports: {len(export_list)} named, {len(curl_exp)} curl_*, all inside the block: "
          f"{all(in_curl(a) for a in curl_exp)}")

    # 1. writable data libcurl code references (the curl side of the shared state)
    curl_data = defaultdict(list)
    for fa in sorted(a for a in fns if in_curl(a)):
        for ins in insns(fa):
            for op in ins.operands:
                v = None
                if op.type == X.X86_OP_MEM and op.mem.base == 0:
                    v = op.mem.disp & 0xFFFFFFFF
                elif op.type == X.X86_OP_IMM and ins.id not in (X.X86_INS_CALL, X.X86_INS_JMP) and not ins.group(X.X86_GRP_JUMP):
                    v = op.imm & 0xFFFFFFFF
                if v is not None and IMAGE_BASE <= v < IMAGE_BASE + len(image) and writable(v, image):
                    curl_data[v].append(ins.address)

    # 2. candidate engine functions: rel32 into the block or a dword equal to a block or curl-data address;
    #    and candidate callers of the TLS and LDAP imports libcurl uses (thunks or call [slot])
    shared_dlls = ("LIBEAY32.dll", "SSLEAY32.dll", "WLDAP32.dll")
    slots = {a for a, (dll, _) in iat.items() if dll in shared_dlls}
    thunks = {}
    for a in fns:
        raw = image[a - IMAGE_BASE:a - IMAGE_BASE + 6]
        if raw[:2] == b"\xff\x25" and int.from_bytes(raw[2:], "little") in slots:
            thunks[a] = iat[int.from_bytes(raw[2:], "little")]
    shared_users = defaultdict(set)   # engine function -> {(dll, name)}
    cand = set()
    for m in re.finditer(rb"[\xe8\xe9]", image):
        off = m.start()
        if off + 5 > len(image):
            break
        tgt = (IMAGE_BASE + off + 5 + int.from_bytes(image[off + 1:off + 5], "little", signed=True)) & 0xFFFFFFFF
        if in_curl(tgt):
            cand.add(IMAGE_BASE + off)
        elif tgt in thunks:
            o = owner(IMAGE_BASE + off)
            if o is not None and not in_curl(o) and o not in thunks:
                shared_users[o].add(thunks[tgt])
    for slot in slots:
        for m in re.finditer(re.escape(slot.to_bytes(4, "little")), image):
            o = owner(IMAGE_BASE + m.start())
            if o is not None and not in_curl(o) and o not in thunks:
                shared_users[o].add(iat[slot])
    data_keys = {v.to_bytes(4, "little") for v in curl_data}
    for m in re.finditer(rb"(?=(..[\xf1-\xf4]\x10))", image, re.S):
        if in_curl(int.from_bytes(m.group(1), "little")):
            cand.add(IMAGE_BASE + m.start())
    for key in data_keys:
        for m in re.finditer(re.escape(key), image):
            cand.add(IMAGE_BASE + m.start())
    owners = {o for o in map(owner, cand) if o is not None and not in_curl(o)}

    sites = defaultdict(list)       # target -> [(function, site)]
    refs, data_refs = [], []        # engine immediates into curl code; engine refs to curl data
    for fa in sorted(owners):
        for ins in insns(fa):
            for op in ins.operands:
                if op.type == X.X86_OP_IMM:
                    v = op.imm & 0xFFFFFFFF
                    if in_curl(v):
                        if ins.id in (X.X86_INS_CALL, X.X86_INS_JMP):
                            sites[v].append((fa, ins.address))
                        elif not ins.group(X.X86_GRP_JUMP):
                            refs.append((fa, ins.address, v))
                    elif v in curl_data:
                        data_refs.append((fa, ins.address, v))
                elif op.type == X.X86_OP_MEM and op.mem.base == 0:
                    v = op.mem.disp & 0xFFFFFFFF
                    if in_curl(v):
                        refs.append((fa, ins.address, v))
                    elif v in curl_data:
                        data_refs.append((fa, ins.address, v))

    # 3. relocated dwords pointing into curl code, outside curl code and outside handler records
    #    (protocols[] and the records only libcurl code names, such as the HTTP-proxy variants)
    rec_spans = [(r, r + 4 * HANDLER_DWORDS) for r, _, _, _ in recs]
    schemes = {s for _, s, _, _ in recs}
    extra_recs = set()
    pe = int.from_bytes(image[0x3C:0x40], "little")
    reloc_rva, reloc_size = struct.unpack_from("<II", image, pe + 24 + 96 + 5 * 8)
    stray, stray_data, in_records = [], [], 0
    off = reloc_rva
    while off < reloc_rva + reloc_size:
        page, size = struct.unpack_from("<II", image, off)
        if size < 8:
            break
        for k in range(8, size, 2):
            e = struct.unpack_from("<H", image, off + k)[0]
            if e >> 12 == 3:
                loc = IMAGE_BASE + page + (e & 0xFFF)
                v = struct.unpack_from("<I", image, loc - IMAGE_BASE)[0]
                if in_curl(loc):
                    continue
                if in_curl(v):
                    start = None if any(lo <= loc < hi for lo, hi in rec_spans) else record_start(image, loc, schemes)
                    if start is not None:
                        extra_recs.add(start)
                        rec_spans.append((start, start + 4 * HANDLER_DWORDS))
                    if start is not None or any(lo <= loc < hi for lo, hi in rec_spans):
                        in_records += 1
                    else:
                        stray.append((loc, v))
                elif v in curl_data and not in_curl(owner(loc) or 0):
                    stray_data.append((loc, v))
        off += size

    rows = []
    for tgt in sorted(sites, key=lambda t: (-len(sites[t]), t)):
        name = exp.get(tgt, "NOT AN EXPORTED ENTRY")
        s = sites[tgt]
        rows.append((tgt, name, TAGS.get(name, "?"), len(s), len({f for f, _ in s}), " ".join(f"{a:08x}" for _, a in s[:3])))
    print(f"\n{'entry':8}  {'name':26} {'sites':>5} {'funcs':>5}  marshalling | example sites")
    for tgt, name, tags, n, nf, ex in rows:
        print(f"{tgt:08x}  {name:26} {n:5} {nf:5}  {tags or '-'} | {ex}")
    engine_fns = {f for s in sites.values() for f, _ in s}
    print(f"entries {len(rows)} of {len(curl_exp)} curl_* exports, call sites {sum(r[3] for r in rows)}, "
          f"engine functions {len(engine_fns)}: " + " ".join(f"{f:08x}" for f in sorted(engine_fns)))
    unknown = [r for r in rows if r[0] not in exp]
    if unknown:
        print("engine calls into libcurl functions that are not exports:", ", ".join(f"{r[0]:08x}" for r in unknown))
        status = 1

    # 4. arguments at the option-carrying sites
    flows = {}
    opt_rows = defaultdict(lambda: {"sites": [], "values": set()})
    callbacks = []
    print("\narguments (one line per distinct path into the call):")
    for tgt in sorted(sites):
        name = exp.get(tgt, "")
        if name not in NARGS:
            continue
        for fa, site in sorted(sites[tgt], key=lambda x: x[1]):
            flow = flows.setdefault(fa, Flow(md, image, fns[fa]))
            for got in flow.args(site, NARGS[name], pops):
                text = " | ".join(describe(a, image, names) for a in got)
                print(f"  {site:08x} {name:18} {text}")
                if name == "curl_easy_setopt" and len(got) == 3 and isinstance(got[1], int):
                    row = opt_rows[got[1]]
                    row["sites"].append(site)
                    row["values"].add(describe(got[2], image, names))
                    if option_class(got[1]) == "function":
                        v = got[2]
                        if isinstance(v, int):
                            callbacks.append((site, got[1], v))
                        else:
                            callbacks.append((site, got[1], None))

    print(f"\ncurl_easy_setopt options ({len(opt_rows)}): number, class, upstream name, sites, "
          "Curl_setopt case, argument dwords it reads, what it keeps")
    for opt in sorted(opt_rows):
        r = opt_rows[opt]
        traced = trace_switch(md, image, CURL_SETOPT, opt)
        if traced is None:
            case, reads, kept = None, [], "?"
        else:
            case, delta = traced
            reads, callees = case_reads(md, image, case, delta)
            kept = ("a copy (Curl_setstropt)" if SETSTROPT in callees else
                    "a copy (Curl_cmalloc)" if ("ind", 0x119750CC) in callees else "the value")
        if case == SETOPT_UNKNOWN or case is None:
            status = 1
        print(f"  {opt:5} {option_class(opt):11} {OPTION_NAMES.get(opt, '?'):24} {len(r['sites']):2}  "
              f"{case if case is None else hex(case)}  reads {reads}  keeps {kept}  values: {'; '.join(sorted(r['values']))}")
    print("callbacks handed to libcurl (function options):")
    for site, opt, v in callbacks:
        if v is None:
            print(f"  {site:08x} option {opt}: value not an immediate")
            continue
        f = fns.get(v)
        print(f"  {site:08x} option {opt} ({OPTION_NAMES.get(opt, '?')}) -> {v:#x}"
              f" {'function, ret pops ' + str(f.pop_bytes) + ' bytes' if f else 'NOT A FUNCTION START'}")

    # 5. engine memory operands based on a libcurl result, from each call that returns a pointer, along the
    #    calling function's flow graph through registers and stack slots (held_uses; not through object fields)
    returns_ptr = {n for n in TAGS if "handle" in TAGS[n] or n in ("curl_slist_append", "curl_multi_info_read")}
    reach, cuts = {}, set()
    for tgt in sorted(sites):
        if exp.get(tgt) not in returns_ptr:
            continue
        for fa, site in sites[tgt]:
            flow = flows.setdefault(fa, Flow(md, image, fns[fa]))
            found, cut = held_uses(flow, site, exp[tgt], pops)
            cuts.update(f"{fa:08x} {c}" for c in cut)
            for at, text, src in found:
                reach.setdefault(at, (fa, at, src, text))
    print(f"\nengine memory operands through a register or stack slot holding a libcurl result "
          f"(followed from {sum(len(sites[t]) for t in sites if exp.get(t) in returns_ptr)} calls that return one): {len(reach)}")
    for fa, at, src, text in (reach[a] for a in sorted(reach)):
        print(f"  {fa:08x} @ {at:08x}  {text}   (value from {src})")
    if cuts:
        print("  paths not followed to their end: " + ", ".join(sorted(cuts)))
        status = 1
    print(f"engine immediates/displacements into libcurl code: {len(refs)}")
    for fa, at, v in refs[:20]:
        print(f"  {fa:08x} @ {at:08x} -> {v:08x}")
    print(f"engine references to libcurl's writable data: {len(data_refs)}")
    for fa, at, v in data_refs[:20]:
        print(f"  {fa:08x} @ {at:08x} -> {v:08x}")
    print(f"relocated pointers into libcurl code: {in_records} inside {len(recs)} protocols[] handler records and "
          f"{len(extra_recs)} others, {len(stray)} elsewhere")
    for r in sorted(extra_recs):
        d = struct.unpack_from(f"<{HANDLER_DWORDS}I", image, r - IMAGE_BASE)
        print(f"  handler record {r:08x}: {cstr(image, d[0])} port {d[14]} protocol {d[15]:#x}")
    for loc, v in stray[:20]:
        print(f"  {loc:08x} -> {v:08x}")
    print(f"relocated pointers to libcurl's writable data outside libcurl code: {len(stray_data)}")
    for loc, v in stray_data[:20]:
        print(f"  {loc:08x} -> {v:08x}")
    if refs or data_refs or stray or stray_data:
        status = 1
    print("libcurl writable data: " + ", ".join(
        f"{v:08x}{' ' + ALLOC_HOOKS[v] if v in ALLOC_HOOKS else ''} ({len(a)}x)" for v, a in sorted(curl_data.items())))

    # 6. what libcurl code calls outside the block
    folder = (args.image or image_mod.IMAGE_PATH).parent
    ordinal_names = {"LIBEAY32.dll": dll_ordinals(folder / "libeay32.dll"), "SSLEAY32.dll": dll_ordinals(folder / "ssleay32.dll"),
                     "WS2_32.dll": dll_ordinals(SYSTEM_DLLS / "ws2_32.dll"), "WLDAP32.dll": dll_ordinals(SYSTEM_DLLS / "wldap32.dll")}
    by_dll = defaultdict(set)
    other = defaultdict(set)
    for fa in sorted(a for a in fns if in_curl(a)):
        for ins in insns(fa):
            for op in ins.operands:  # call [slot], or mov reg, [slot] for a later call reg (0x10f3a362)
                if op.type == X.X86_OP_MEM and op.mem.base == 0 and op.mem.index == 0 and (op.mem.disp & 0xFFFFFFFF) in iat:
                    by_dll[iat[op.mem.disp & 0xFFFFFFFF]].add(fa)
            if ins.id not in (X.X86_INS_CALL, X.X86_INS_JMP) or not ins.operands:
                continue
            op = ins.operands[0]
            if op.type == X.X86_OP_IMM and not in_curl(op.imm) and op.imm in fns:
                t = op.imm
                thunk = image[t - IMAGE_BASE:t - IMAGE_BASE + 2] == b"\xff\x25"
                slot = struct.unpack_from("<I", image, t - IMAGE_BASE + 2)[0] if thunk else None
                if thunk and slot in iat:
                    by_dll[iat[slot]].add(fa)
                else:
                    other[t].add(fa)
    dlls = defaultdict(list)
    for (dll, name), fs in by_dll.items():
        dlls[dll].append((name, len(fs)))
    def named(dll, n):
        table = ordinal_names.get(dll, {})
        return f"{n}={table[int(n[1:])]}" if n.startswith("#") and int(n[1:]) in table else n

    imported = defaultdict(int)
    for dll, _ in iat.values():
        imported[dll] += 1
    print("\nimports libcurl code calls, of the image's imports from that DLL "
          "(ordinal names from the DLLs next to the image, and SysWOW64):")
    for dll in sorted(dlls):
        items = sorted(dlls[dll])
        print(f"  {dll} ({len(items)} of {imported[dll]}): " + ", ".join(named(dll, n) for n, _ in items))

    def body(t):
        f = fns[t]
        raw = image[t - IMAGE_BASE:t - IMAGE_BASE + f.size]
        return f"{f.size} bytes: {raw.hex()}" if f.size <= 8 else f"{f.size} bytes"
    print(f"other callees outside the block ({len(other)}; labels from function_contracts): " + ", ".join(
        f"{t:08x} {fns[t].name} ({body(t)})" for t in sorted(other)))
    print(f"engine functions outside libcurl calling {', '.join(shared_dlls)}: {len(shared_users)}")
    for o in sorted(shared_users):
        print(f"  {o:08x}: " + ", ".join(f"{dll} {named(dll, n)}" for dll, n in sorted(shared_users[o])))

    if args.tsv:
        with open(args.tsv, "w", newline="\n", encoding="utf-8") as fh:
            fh.write("entry\tname\tmarshalling\tengine_sites\tengine_functions\texample_sites\n")
            for tgt, name, tags, n, nf, ex in rows:
                fh.write(f"{tgt:08x}\t{name}\t{tags}\t{n}\t{nf}\t{ex}\n")
    if args.functions_tsv:
        rec_names = recovered_names()
        engine_count = {t: len(s) for t, s in sites.items()}
        with open(args.functions_tsv, "w", newline="\n", encoding="utf-8") as fh:
            fh.write("address\tbytes\tname\tconfidence\tengine_sites\tsources\n")
            for a in sorted(x for x in fns if in_curl(x)):
                f = fns[a]
                label = contracts[a].name if a in contracts else ""
                sources = []
                if a in exp:
                    name, conf = exp[a], "high"
                    sources.append("export table")
                elif a in AUDITED:
                    name, conf = AUDITED[a][0], "high"
                    sources.append("this audit: " + AUDITED[a][1])
                elif a in rec_names:
                    name, conf = re.sub(r"^rome2_l\d+_", "", rec_names[a][0]), "medium"
                else:
                    name, conf = (label, "low") if label.startswith(("curl_", "curlx_")) else ("", "none")
                if a in rec_names:
                    sources.append(f"port/recovered_types/{rec_names[a][1]}: {rec_names[a][0]}")
                sources.append(f"function_contracts: {label}" if label else "port/lifted_live/extra_functions.tsv (no label)")
                fh.write(f"{a:08x}\t{f.size}\t{name}\t{conf}\t{engine_count.get(a, 0)}\t{' | '.join(sources)}\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
