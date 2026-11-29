#!/usr/bin/env python3
"""Module map of empire.retail.dll: one module for every canonical function.

Each function of the inventory (work/binary_contracts/function_contracts_part*.tsv)
is put in exactly one module of one of three groups: engine, third-party or
unassigned. The assignment is the ordered rule list RULES below, applied to the
row of work/funcid_*.tsv that supplies the function's name in the contract
tables. The typed-by-hand and lifted columns are joined on afterwards; they are
separate axes and are never added to each other.

  python scripts/build_module_map.py           write work/module_map/
  python scripts/build_module_map.py --check   exit 1 when those files are stale

Outputs (LF, ASCII, no timestamps; identical bytes for identical inputs):
  work/module_map/function_modules.tsv   address, module, group, rule
  work/module_map/modules.tsv            one row per module
  work/module_map/summary.md             tables, rules in order, reliability

Inputs are tracked files only, and the standard library is all that is needed:
  work/binary_contracts/function_contracts_part*.tsv   the function inventory
  work/funcid_*.tsv                                    naming rows
  port/recovered_types/contracts.json                  handwritten registry
  port/lifted/ledger_part*.tsv, manifest.json          lifted tier
  work/binary_contracts/vtable_class_contracts.tsv     vtable inventory
  work/binary_contracts/class_field_layouts.tsv        observed fields
  work/binary_contracts/rtti_contracts.tsv             RTTI complete-object locators
  work/indirect_call_vtables_after.tsv                 vtable slot targets

The typed and lifted columns move with every handwritten layer and every lifted
run, so the three files have to be regenerated then; scripts/test_module_map.py
fails until they are.
"""
from __future__ import annotations

import argparse
import collections
import csv
import fractions
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = "work/module_map"
OUTPUTS = ("function_modules.tsv", "modules.tsv", "summary.md")
COMMAND = "python scripts/build_module_map.py"

FUNCTION_COLUMNS = ("address", "module", "group", "rule")
MODULE_COLUMNS = ("module", "group", "functions", "bytes", "instructions", "typed_by_hand", "lifted_verified",
                  "lifted_insn_covered", "exports", "vtable_slot_functions")

ENGINE, THIRD_PARTY, UNASSIGNED = "engine", "third-party", "unassigned"
GROUPS = (ENGINE, THIRD_PARTY, UNASSIGNED)


class ModuleMapError(Exception):
    """The tracked inputs are inconsistent or hold something no rule covers."""


# --------------------------------------------------------------------------------------------------------------
# Rule data. Changing anything in this block changes the module map.

# Order in which scripts/build_whole_binary_contracts.py (_load_funcid_names) reads the naming tables: these six
# first, then every other work/funcid_*.tsv in sorted order. The first row for an address wins; rows named
# `unknown_opaque` are skipped.
NAMING_PRIORITY = ("funcid_w2_library.tsv", "funcid_w2_thunks.tsv", "funcid_w2_agents.tsv", "funcid_adjudicated.tsv",
                   "funcid_master.tsv", "funcid_batch1_final.tsv")
SKIPPED_NAME = "unknown_opaque"

# Evidence class of a naming row, from the table it comes from.
WAVE1_READ_TABLES = ("funcid_master.tsv", "funcid_adjudicated.tsv", "funcid_consolidated.tsv")
WAVE1_SHAPE_TABLES = ("funcid_small_stubs.tsv", "funcid_solo.tsv")
EVIDENCE_CLASSES = (
    ("ghidra_symbol", "Ghidra library or analysis symbol"),
    ("import_thunk", "import thunk"),
    ("ghidra_ambiguous", "ambiguous Ghidra label (FID conflict, switch case)"),
    ("mech_thunk", "mechanical jmp thunk"),
    ("agent_H", "wave-2 [H]"),
    ("agent_M", "wave-2 [M]"),
    ("agent_L", "wave-2 [L]"),
    ("agent_untiered", "wave-2 row without a tier"),
    ("w1_read", "wave-1 analyst read"),
    ("w1_prior", "wave-1 earlier analyst row carried into funcid_batch1_final.tsv"),
    ("w1_env_string", "wave-1 console-variable string"),
    ("w1_auto", "wave-1 rule engine (funcid_batch1_final.tsv)"),
    ("w1_shape", "wave-1 shape stub"),
    ("w1_superseded", "wave-1 superseded (funcid_batch1.tsv)"),
    ("other", "table without a class"),
)
WAVE2 = frozenset(("agent_H", "agent_M", "agent_L", "agent_untiered", "ghidra_symbol", "ghidra_ambiguous",
                   "mech_thunk", "import_thunk"))
# "[L] or weaker": the naming rows with the least behind them.
WEAK = frozenset(("agent_L", "w1_auto", "w1_prior", "w1_shape", "w1_superseded", "ghidra_ambiguous"))

# Raw subsystem tags folded into another tag before the rules run.
SUBSYSTEM_SYNONYMS = {
    "battle-end": "battle",
    "cinematic": "cine",
    "core(container)": "core",
    "core(dlmalloc)": "core",
    "core(math)": "core-math",
    "core(memory)": "core",
    "core(memory/string)": "core",
    "core(resource)": "core",
    "core(string)": "core",
    "net-ssl": "net",
    "os(sync)": "os",
    "os(win32)": "os",
    "render(fx)": "render",
    "script-lua": "script",
    "stl(exception)": "crt",
    "unit": "battle",
    "video": "cine",
}
# Tags that describe the shape of a small stub, not where it belongs.
SHAPE_SUBSYSTEMS = frozenset(("core(thunk)", "core(destructor)", "core(accessor)", "core(init)", "core(stub)",
                              "core(vtable)", "core(cleanup)", "core(singleton)", "core(method)"))
# The subsystem tags rule R18 accepts as engine modules. Any other tag stops the build.
ENGINE_MODULES = ("ai", "anim", "audio", "battle", "campaign", "cine", "core", "core-math", "fs", "input", "model",
                  "naval", "net", "os", "physics", "render", "replay", "script", "terrain", "ui", "vfx")

# Address bands (inclusive), read off the data: first and last function carrying the library's name token in its
# dense run. They are used only where a name token alone is ambiguous.
BAND_FACEFX = (0x10ED2C00, 0x10F10230)
BANDS_LUA = ((0x10F43C00, 0x10F54A40), (0x116CFA80, 0x116D7000))
BAND_LZMA = (0x10F54AC0, 0x10F5C750)
BAND_WWISE = (0x115CEC90, 0x11683050)

# Ghidra labels for a catch block or a switch case. They name a fragment of some other function.
ANALYSIS_LABEL = re.compile(r"symbol (?:Catch@|Catch_All@|switchD_)")
ATEXIT_CHAIN_NAME = "crt_static_init_or_dtor_chain"

GLUE = "FaceFX engine-side glue"
CRT = "MSVC CRT/UCRT runtime"
STL = "MSVC STL instantiations (std_*)"
FACEFX = "FaceFX SDK (OC3Ent)"
WWISE = "Wwise SDK"
U_SUPERSEDED = "U: superseded placeholder names"
U_UNKNOWN = "U: subsystem 'unknown'"
U_ATEXIT = "U: wave-1 '_atexit chain' rows"
U_CRT_DEFAULT = "U: mechanical 'crt' default rows"
U_SHAPE = "U: shape-only small stubs"
U_FACEFX_CALLER = "U: wave-1 'calls FaceFX' rows"

Rule = collections.namedtuple("Rule", "id group module when test")


def _in(function, *bands) -> bool:
    return any(low <= function.value <= high for low, high in bands)


# Applied in this order; the first rule whose test holds assigns the function. The ids are labels kept from the
# survey that first wrote the rules down, which is why they do not count upwards.
RULES = (
    Rule("R0", UNASSIGNED, U_SUPERSEDED,
         "the name comes from `work/funcid_batch1.tsv`: the function's row in `work/funcid_batch1_final.tsv` is "
         "`unknown_opaque`, which the name resolution skips, so a superseded placeholder is all that is left",
         lambda f: f.evidence_class == "w1_superseded"),
    Rule("R1", UNASSIGNED, U_UNKNOWN,
         "the subsystem of the naming row is `unknown` or empty",
         lambda f: f.subsystem in ("unknown", "")),
    Rule("R2", UNASSIGNED, U_ATEXIT,
         "the name is `crt_static_init_or_dtor_chain`, the wave-1 fallback for a function that only reaches the "
         "`_atexit` chain; its `crt` tag is not an identification",
         lambda f: f.name == ATEXIT_CHAIN_NAME),
    Rule("R2b", UNASSIGNED, U_CRT_DEFAULT,
         "the naming row comes from `work/funcid_w2_library.tsv` with the tag `crt`, and the function is an export "
         "code target of the DLL or its Ghidra symbol is a catch-block or switch-case label (`Catch@`, "
         "`Catch_All@`, `switchD_`). That table tags every Ghidra symbol `crt` unless the name says FaceFX, curl "
         "or an import, so here the tag is a default and not a library identification",
         lambda f: f.source == "funcid_w2_library.tsv" and f.raw_subsystem == "crt"
         and (f.is_export or ANALYSIS_LABEL.search(f.evidence) is not None)),
    Rule("R3", UNASSIGNED, U_SHAPE,
         "the subsystem is one of the shape tags `core(thunk)`, `core(destructor)`, `core(accessor)`, "
         "`core(init)`, `core(stub)`, `core(vtable)`, `core(cleanup)`, `core(singleton)`, `core(method)`",
         lambda f: f.raw_subsystem in SHAPE_SUBSYSTEMS),
    Rule("R15", THIRD_PARTY, "Import thunks",
         "the naming row is an `imp_` import thunk of `work/funcid_w2_library.tsv`",
         lambda f: f.evidence_class == "import_thunk"),
    Rule("R4a", THIRD_PARTY, FACEFX,
         "subsystem `middleware-facefx`, and the function is an export code target, or lies in the band "
         "0x10ed2c00-0x10f10230, or carries a Ghidra symbol",
         lambda f: f.raw_subsystem == "middleware-facefx"
         and (f.is_export or _in(f, BAND_FACEFX) or f.evidence_class == "ghidra_symbol")),
    Rule("R4b", ENGINE, GLUE,
         "subsystem `middleware-facefx` on a wave-2 row outside that band",
         lambda f: f.raw_subsystem == "middleware-facefx" and f.evidence_class in WAVE2),
    Rule("R4c", UNASSIGNED, U_FACEFX_CALLER,
         "subsystem `middleware-facefx` on a wave-1 row outside that band: the tag records a callee "
         "(`call:FxName::GetNameEntry` and the like), not membership",
         lambda f: f.raw_subsystem == "middleware-facefx"),
    Rule("R5", THIRD_PARTY, "libcurl", "subsystem `net-curl`", lambda f: f.raw_subsystem == "net-curl"),
    Rule("R6", THIRD_PARTY, "jsoncpp", "subsystem `middleware-jsoncpp`",
         lambda f: f.raw_subsystem == "middleware-jsoncpp"),
    Rule("R7", THIRD_PARTY, "NvAPI/lglcd loader stubs",
         "subsystem `middleware-lglcd`, or the name starts with `nvapi_` or `lglcd_` (the naming tables disagree "
         "on which vendor SDK these stubs load)",
         lambda f: f.raw_subsystem == "middleware-lglcd" or f.lead in ("nvapi", "lglcd")),
    Rule("R8", THIRD_PARTY, "Lua",
         "subsystem `script` inside 0x10f43c00-0x10f54a40 or 0x116cfa80-0x116d7000",
         lambda f: f.subsystem == "script" and _in(f, *BANDS_LUA)),
    Rule("R9", THIRD_PARTY, "zlib", "the name starts with `zlib_` on a wave-2 row",
         lambda f: f.lead == "zlib" and f.evidence_class in WAVE2),
    Rule("R10", THIRD_PARTY, "LZMA SDK", "the name starts with `lzma_` inside 0x10f54ac0-0x10f5c750",
         lambda f: f.lead == "lzma" and _in(f, BAND_LZMA)),
    Rule("R11", THIRD_PARTY, "pugixml", "the name starts with `pugixml_`", lambda f: f.lead == "pugixml"),
    Rule("R12a", THIRD_PARTY, "libpng", "subsystem `render` and the name starts with `png_` on a wave-2 row",
         lambda f: f.subsystem == "render" and f.lead == "png" and f.evidence_class in WAVE2),
    Rule("R12b", THIRD_PARTY, "IJG libjpeg", "subsystem `render` and the name starts with `jpeg_` on a wave-2 row",
         lambda f: f.subsystem == "render" and f.lead == "jpeg" and f.evidence_class in WAVE2),
    Rule("R12c", THIRD_PARTY, "GLEW", "the name starts with `glew_`", lambda f: f.lead == "glew"),
    Rule("R13b", THIRD_PARTY, "Wwise Vorbis decoder", "subsystem `audio` and the name starts with `vorbis_`",
         lambda f: f.subsystem == "audio" and f.lead == "vorbis"),
    Rule("R13c", THIRD_PARTY, "TLSF allocator", "subsystem `audio` and the name starts with `tlsf_`",
         lambda f: f.subsystem == "audio" and f.lead == "tlsf"),
    Rule("R13d", THIRD_PARTY, "kissfft", "subsystem `audio` and the name starts with `kiss_` or `kf_`",
         lambda f: f.subsystem == "audio" and f.lead in ("kiss", "kf")),
    Rule("R13a", THIRD_PARTY, WWISE,
         "subsystem `audio`, and the name starts with `wwise_` or `ak_` or the function lies in "
         "0x115cec90-0x11683050",
         lambda f: f.subsystem == "audio" and (f.lead in ("wwise", "ak") or _in(f, BAND_WWISE))),
    Rule("R14", THIRD_PARTY, "dlmalloc", "the name starts with `dlmalloc_`", lambda f: f.lead == "dlmalloc"),
    Rule("R16", THIRD_PARTY, CRT, "subsystem `crt`", lambda f: f.subsystem == "crt"),
    Rule("R17", THIRD_PARTY, STL, "the name starts with `std_`", lambda f: f.lead == "std"),
    Rule("R18", ENGINE, None,
         "everything else: the engine module is the subsystem tag of the naming row",
         lambda f: True),
)

# Handwritten layers whose stated scope is one library: how many of the functions each first recorded does the
# rule list put in that library's module? `keyword` must occur in the layer's scope text in contracts.json.
LIBRARY_LAYERS = (
    (CRT, "CRT runtime helpers", (43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56)),
    ("Lua", "Lua 5.1", (75, 76, 77, 78)),
    (FACEFX, "FaceFX", (80, 81, 84, 85)),
    ("libcurl", "libcurl", (82, 83, 86)),
)

NEIGHBOURS_EACH_SIDE = 8        # address-neighbour agreement and the "enclosed" test look this far each way
SHARED_STUB_VTABLES = 100       # a function installed in this many vtables does not vote on a vtable's module
KIB, FOUR_KIB = 1024, 4096


# --------------------------------------------------------------------------------------------------------------
# Loading.

class Function:
    __slots__ = ("address", "value", "name", "size", "is_export", "vtable_count", "source", "raw_subsystem",
                 "subsystem", "evidence", "evidence_class", "lead", "typed", "lift_status", "insn_total",
                 "insn_covered", "group", "module", "rule")

    def __init__(self, address: str, name: str, source: str, raw_subsystem: str, evidence: str, *, size: int = 0,
                 is_export: bool = False, vtable_count: int = 0) -> None:
        self.address = address
        self.value = int(address, 16)
        self.name = name
        self.size = size
        self.is_export = is_export
        self.vtable_count = vtable_count
        self.source = source
        self.raw_subsystem = raw_subsystem
        self.subsystem = SUBSYSTEM_SYNONYMS.get(raw_subsystem, raw_subsystem)
        self.evidence = evidence
        self.lead = name.lstrip("_").split("_")[0].lower()
        self.evidence_class = evidence_class(source, self.lead, evidence)
        self.typed = False
        self.lift_status = ""
        self.insn_total = self.insn_covered = 0
        self.group = self.module = self.rule = ""


def evidence_class(source: str, lead: str, evidence: str) -> str:
    if source == "funcid_w2_library.tsv":
        if lead == "imp":
            return "import_thunk"
        if "FID_conflict" in evidence or "switchD" in evidence:
            return "ghidra_ambiguous"
        return "ghidra_symbol"
    if source == "funcid_w2_thunks.tsv":
        return "mech_thunk"
    if source == "funcid_w2_agents.tsv":
        tier = re.match(r"\[([HML])\]", evidence)
        return "agent_" + (tier.group(1) if tier else "untiered")
    if source in WAVE1_READ_TABLES:
        return "w1_read"
    if source == "funcid_environment_variables.tsv":
        return "w1_env_string"
    if source == "funcid_batch1_final.tsv":
        return "w1_prior" if "[prior:" in evidence else "w1_auto"
    if source in WAVE1_SHAPE_TABLES:
        return "w1_shape"
    if source == "funcid_batch1.tsv":
        return "w1_superseded"
    return "other"


def assign(function: Function) -> None:
    """Set group, module and rule from the first rule that holds."""
    for rule in RULES:
        if rule.test(function):
            module = rule.module
            if module is None:
                module = function.subsystem
                if module not in ENGINE_MODULES:
                    raise ModuleMapError(
                        f"{function.address} {function.name}: subsystem tag {function.raw_subsystem!r} is not a "
                        "known engine module; add a rule, a synonym or an engine module in "
                        "scripts/build_module_map.py")
            function.group, function.module, function.rule = rule.group, module, rule.id
            return
    raise AssertionError("the last rule always holds")


def norm_address(text: str) -> str | None:
    """`0x100EDD70`, `100edd70` -> `100edd70`; None when the text is not an address."""
    text = text.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not re.fullmatch(r"[0-9a-f]{7,8}", text):
        return None
    return f"{int(text, 16):08x}"


def read_tsv(path: Path) -> list[dict]:
    csv.field_size_limit(1 << 30)
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _parts(folder: Path, pattern: str) -> list[Path]:
    found = sorted(folder.glob(pattern), key=lambda p: (len(p.name), p.name))
    if not found:
        raise ModuleMapError(f"no {pattern} in {folder}")
    return found


def load_naming_rows(root: Path) -> dict[str, tuple[str, str, str, str]]:
    """address -> (table, name, subsystem, evidence) of the row that names it in the contract tables."""
    work = root / "work"
    others = sorted(p.name for p in work.glob("funcid_*.tsv") if p.name not in NAMING_PRIORITY)
    resolved: dict[str, tuple[str, str, str, str]] = {}
    for table in (*NAMING_PRIORITY, *others):
        path = work / table
        if not path.exists():
            continue
        # Opened exactly as scripts/build_whole_binary_contracts.py opens it.
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) < 2:
                    continue
                address = norm_address(parts[0])
                name = parts[1].strip()
                if address is None or not name or name == SKIPPED_NAME or address in resolved:
                    continue
                resolved[address] = (table, name, parts[2].strip() if len(parts) > 2 else "",
                                     parts[3].strip() if len(parts) > 3 else "")
    return resolved


def load_functions(root: Path) -> list[Function]:
    naming = load_naming_rows(root)
    functions: dict[str, Function] = {}
    for part in _parts(root / "work" / "binary_contracts", "function_contracts_part*.tsv"):
        for row in read_tsv(part):
            address = row["address"]
            if norm_address(address) != address or address in functions:
                raise ModuleMapError(f"{part.name}: bad or repeated address {address!r}")
            if address not in naming:
                raise ModuleMapError(f"{address}: no row in work/funcid_*.tsv names this function")
            table, name, subsystem, evidence = naming[address]
            if name != row["name"]:
                raise ModuleMapError(
                    f"{address}: the contract tables name it {row['name']!r} but work/{table} says {name!r}; "
                    "work/binary_contracts is out of step with work/funcid_*.tsv")
            functions[address] = Function(address, name, table, subsystem, evidence, size=int(row["bytes"]),
                                          is_export=row["is_export"] == "true",
                                          vtable_count=int(row["vtable_count"]))
    ledger: dict[str, dict] = {}
    for part in _parts(root / "port" / "lifted", "ledger_part*.tsv"):
        for row in read_tsv(part):
            ledger[row["address"]] = row
    if ledger.keys() != functions.keys():
        raise ModuleMapError("port/lifted/ledger_part*.tsv does not cover the function inventory row for row")
    for address, row in ledger.items():
        function = functions[address]
        function.lift_status = row["status"]
        function.insn_total, function.insn_covered = int(row["insn_total"]), int(row["insn_covered"])
    ordered = sorted(functions.values(), key=lambda f: f.value)
    for function in ordered:
        assign(function)
    return ordered


def rtti_locators(root: Path) -> tuple[int, int]:
    """(RTTI complete-object locators in the image, how many of them name a `std` class or `type_info`)."""
    located = [row["mangled_name"] for row in read_tsv(root / "work" / "binary_contracts" / "rtti_contracts.tsv")
               if row["col_address"]]
    return len(located), sum(name == ".?AVtype_info@@" or name.endswith("@std@@") for name in located)


def typed_addresses(contracts: dict) -> list[str]:
    addresses = []
    for entry in contracts["functions"]:
        address = norm_address(entry["address"])
        if address is None:
            raise ModuleMapError(f"contracts.json: bad function address {entry['address']!r}")
        addresses.append(address)
    if len(set(addresses)) != len(addresses):
        raise ModuleMapError("contracts.json lists a function address twice")
    return addresses


# --------------------------------------------------------------------------------------------------------------
# Measurements.

def tally(functions) -> collections.Counter:
    c: collections.Counter = collections.Counter()
    for f in functions:
        verified = f.lift_status == "verified"
        c["functions"] += 1
        c["bytes"] += f.size
        c["instructions"] += f.insn_total
        c["typed_by_hand"] += f.typed
        c["typed_bytes"] += f.size if f.typed else 0
        c["typed_instructions"] += f.insn_total if f.typed else 0
        c["lifted_verified"] += verified
        c["lifted_insn_covered"] += f.insn_covered if verified else 0
        c["lifted_full"] += verified and f.insn_covered == f.insn_total
        c["exports"] += f.is_export
        c["vtable_slot_functions"] += f.vtable_count > 0
        c["kib"] += f.size >= KIB
        c["kib_bytes"] += f.size if f.size >= KIB else 0
        c["four_kib"] += f.size >= FOUR_KIB
        c["four_kib_bytes"] += f.size if f.size >= FOUR_KIB else 0
        c["ev_" + f.evidence_class] += 1
        c["weak"] += f.evidence_class in WEAK
    return c


def neighbour_agreement(functions) -> dict[str, collections.Counter]:
    """Per assigned module: how many of each function's nearest neighbours by address share its module."""
    result: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    modules = [f.module for f in functions]
    for i, f in enumerate(functions):
        if f.group == UNASSIGNED:
            continue
        low, high = max(0, i - NEIGHBOURS_EACH_SIDE), min(len(functions), i + NEIGHBOURS_EACH_SIDE + 1)
        same = sum(1 for j in range(low, high) if j != i and modules[j] == f.module)
        c = result[f.module]
        c["functions"] += 1
        c["same"] += same
        c["neighbours"] += high - low - 1
        c["half"] += 2 * same >= high - low - 1
    return result


def enclosed_unassigned(functions) -> dict[int, str]:
    """index -> module, for each unassigned function whose nearest assigned function on either side, at most
    NEIGHBOURS_EACH_SIDE functions away, is in one and the same module."""
    before: list[int | None] = []
    last = None
    for i, f in enumerate(functions):
        before.append(last)
        if f.group != UNASSIGNED:
            last = i
    after: list[int | None] = [None] * len(functions)
    last = None
    for i in range(len(functions) - 1, -1, -1):
        after[i] = last
        if functions[i].group != UNASSIGNED:
            last = i
    enclosed = {}
    for i, f in enumerate(functions):
        p, n = before[i], after[i]
        if f.group != UNASSIGNED or p is None or n is None:
            continue
        if (functions[p].module == functions[n].module and i - p <= NEIGHBOURS_EACH_SIDE
                and n - i <= NEIGHBOURS_EACH_SIDE):
            enclosed[i] = functions[p].module
    return enclosed


UNPLACED_NO_VOTE = "(unplaced: only non-function or shared-stub slots)"
UNPLACED_UNASSIGNED = "(unplaced: unassigned functions hold the largest share of the slot weight)"
UNPLACED_MIXED = "(unplaced: no module leads with at least half of the slot weight)"
ALL_VTABLES = "(all)"


def vtable_votes(root: Path, functions, contracts: dict) -> tuple[dict[str, collections.Counter], dict[str, set]]:
    """Vote every inventoried vtable to a module by its slot targets.

    A target installed in N vtables weighs 1/N; a target installed in SHARED_STUB_VTABLES or more does not vote
    (guard_check_icall, purecall and the folded return stubs say nothing about a class); every unassigned
    function votes for one common "unassigned" candidate. The vtable goes to a module only when that module
    alone is the heaviest candidate and holds at least half of the weight. Two candidates level at the top
    leave the vtable unplaced: no alphabetical tie-break decides a class.
    """
    by_address = {f.address: f for f in functions}
    slots: dict[str, set[str]] = collections.defaultdict(set)
    for row in read_tsv(root / "work" / "indirect_call_vtables_after.tsv"):
        target, vtable = norm_address(row["target"]), norm_address(row["vtable"])
        if target in by_address and vtable is not None:
            slots[vtable].add(target)
    field_entries: collections.Counter = collections.Counter()
    for row in read_tsv(root / "work" / "binary_contracts" / "class_field_layouts.tsv"):
        if row["access_kind"] != "vptr":
            field_entries[row["vtable"]] += 1
    pinned = {norm_address(v["address"]) for v in contracts["vtables"]}
    tallies: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    families: dict[str, set] = collections.defaultdict(set)
    for row in read_tsv(root / "work" / "binary_contracts" / "vtable_class_contracts.tsv"):
        vtable = row["vtable"]
        weights: collections.Counter = collections.Counter()
        for target in sorted(slots.get(vtable, ())):
            f = by_address[target]
            if f.vtable_count >= SHARED_STUB_VTABLES:
                continue
            weights["" if f.group == UNASSIGNED else f.module] += fractions.Fraction(1, max(1, f.vtable_count))
        if not weights:
            placed = UNPLACED_NO_VOTE
        else:
            top = max(weights.values())
            leaders = [candidate for candidate, weight in weights.items() if weight == top]
            if len(leaders) > 1 or (leaders[0] != "" and 2 * top < sum(weights.values())):
                placed = UNPLACED_MIXED
            elif leaders[0] == "":
                placed = UNPLACED_UNASSIGNED
            else:
                placed = leaders[0]
        c = tallies[placed]
        c["vtables"] += 1
        c["slots"] += int(row["slot_count"])
        c["hinted"] += not row["class_name"].startswith("vtable_")
        c["fields"] += int(row["observed_field_count"] or 0) > 1
        c["field_entries"] += field_entries[vtable]
        c["rtti"] += bool(row["rtti_col_address"])
        c["pinned"] += vtable in pinned
        families[placed].add(row["family_id"])
        families[ALL_VTABLES].add(row["family_id"])
    return tallies, families


def library_layers(functions, contracts: dict, typed: set[str]) -> list[tuple[str, tuple, int, int, str]]:
    """For each entry of LIBRARY_LAYERS: (module, layers, functions first recorded, landed in it, the rest)."""
    by_address = {f.address: f for f in functions}
    first_layer: dict[str, int] = {}
    scopes: dict[int, str] = {}
    numbered = sorted((int(m.group(1)), key) for key in contracts
                      for m in [re.fullmatch(r"rea_layer(\d+)_evidence", key)] if m)
    for layer, key in numbered:
        record = contracts[key]
        scopes[layer] = record.get("scope", "")
        for entry in record.get("new_records") or record.get("records") or []:
            path = entry.get("retained_local_path", "") if isinstance(entry, dict) else ""
            found = re.search(r"fn-([0-9a-f]{8})\.json", path)
            if found and found.group(1) in typed:
                first_layer.setdefault(found.group(1), layer)
    rows = []
    for module, keyword, layers in LIBRARY_LAYERS:
        for layer in layers:
            if keyword not in scopes.get(layer, ""):
                raise ModuleMapError(f"contracts.json: the scope of layer {layer} does not mention {keyword!r}; "
                                     "correct LIBRARY_LAYERS in scripts/build_module_map.py")
        landed: collections.Counter = collections.Counter()
        for address, layer in first_layer.items():
            if layer in layers:
                landed[by_address[address].module if address in by_address else "(outside the inventory)"] += 1
        rest = ", ".join(f"{name} {count}" for name, count in sorted(landed.items(), key=lambda kv: (-kv[1], kv[0]))
                         if name != module)
        rows.append((module, layers, sum(landed.values()), landed[module], rest or "-"))
    return rows


# --------------------------------------------------------------------------------------------------------------
# Rendering.

def share(part: int, whole: int) -> str:
    """Percentage cut, not rounded, to two decimals: a count that falls short never reads 100.00%."""
    if not whole:
        return "-"
    hundredths = part * 10000 // whole
    return f"{hundredths // 100}.{hundredths % 100:02d}%"


def n(value: int) -> str:
    return f"{value:,}"


def table(header: list[str], rows: list[list], left: int = 1) -> list[str]:
    """Markdown table; the first `left` columns are text, the rest are right-aligned numbers."""
    lines = ["| " + " | ".join(header) + " |",
             "| " + " | ".join("---" if i < left else "---:" for i in range(len(header))) + " |"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return lines


def layer_list(layers: tuple) -> str:
    """(43, 44, 45, 80) -> '43-45, 80'."""
    runs, start, prev = [], layers[0], layers[0]
    for layer in layers[1:] + (None,):
        if layer != prev + 1:
            runs.append(str(start) if start == prev else f"{start}-{prev}")
            start = layer
        prev = layer
    return ", ".join(runs)


def module_order(tallies: dict[str, collections.Counter], groups: dict[str, str]) -> list[str]:
    """Engine, third-party, unassigned; inside a group the largest module first."""
    return sorted(tallies, key=lambda m: (GROUPS.index(groups[m]), -tallies[m]["functions"], m))


def build(root: Path = ROOT) -> dict[str, bytes]:
    """Read the tracked inputs and return {file name: content} for the three outputs."""
    functions = load_functions(root)
    contracts = json.loads((root / "port" / "recovered_types" / "contracts.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "port" / "lifted" / "manifest.json").read_text(encoding="utf-8"))
    registered = typed_addresses(contracts)
    typed = set(registered)
    for f in functions:
        f.typed = f.address in typed
    in_inventory = sum(f.typed for f in functions)

    groups = {f.module: f.group for f in functions}
    by_module: dict[str, list[Function]] = collections.defaultdict(list)
    for f in functions:
        by_module[f.module].append(f)
    tallies = {module: tally(members) for module, members in by_module.items()}
    order = module_order(tallies, groups)
    total = tally(functions)
    group_tallies = {g: tally([f for f in functions if f.group == g]) for g in GROUPS}

    statuses = collections.Counter(f.lift_status for f in functions)
    if dict(statuses) != {k: v for k, v in manifest["status_counts"].items() if v}:
        raise ModuleMapError("port/lifted/manifest.json status_counts disagree with the ledger rows")

    function_rows = ["\t".join(FUNCTION_COLUMNS)]
    function_rows += ["\t".join((f.address, f.module, f.group, f.rule)) for f in functions]
    function_modules = ("\n".join(function_rows) + "\n").encode("ascii")

    module_rows = ["\t".join(MODULE_COLUMNS)]
    for module in order:
        c = tallies[module]
        module_rows.append("\t".join([module, groups[module]] + [str(c[column]) for column in MODULE_COLUMNS[2:]]))
    modules = ("\n".join(module_rows) + "\n").encode("ascii")

    summary = render_summary(root, functions, contracts, registered, in_inventory, tallies, groups, order, total,
                             group_tallies, statuses, hashlib.sha256(function_modules).hexdigest())
    return {"function_modules.tsv": function_modules, "modules.tsv": modules, "summary.md": summary}


def render_summary(root, functions, contracts, registered, in_inventory, tallies, groups, order, total,
                   group_tallies, statuses, fingerprint) -> bytes:
    typed = set(registered)
    out: list[str] = []
    add = out.append
    counts = collections.Counter(groups.values())
    unassigned = group_tallies[UNASSIGNED]

    add("# Module map of empire.retail.dll")
    add("")
    add(f"Generated by `{COMMAND}` from tracked files. Do not edit by hand.")
    add("")
    add("**Regenerate when an input moves.** The typed-by-hand columns change with every handwritten layer "
        "(`port/recovered_types/contracts.json`), the lifted columns with every lifted-tier run (`port/lifted/`), "
        "and the assignment itself with every change to the function inventory or the naming tables "
        "(`work/binary_contracts/`, `work/funcid_*.tsv`). After any of those, run "
        f"`{COMMAND}` and commit the three files of `{OUT_DIR}/` with the change. "
        f"`{COMMAND} --check` and `scripts/test_module_map.py` fail while the files are stale.")
    add("")
    out.extend(table(["file", "content"], [
        ["`function_modules.tsv`", "one row per canonical function, ascending by address: `address`, `module`, "
                                   "`group`, `rule`"],
        ["`modules.tsv`", "one row per module: " + ", ".join(f"`{c}`" for c in MODULE_COLUMNS[1:])],
        ["`summary.md`", "this file"],
    ], left=2))
    add("")
    add("## How to read it")
    add("")
    add(f"- Every one of the {n(total['functions'])} canonical functions is in exactly one module. A module "
        f"belongs to one group: `{ENGINE}` (code of the game engine), `{THIRD_PARTY}` (statically linked "
        f"libraries, the compiler runtime and import thunks) or `{UNASSIGNED}` (no usable evidence; the reason is "
        "the module name).")
    located, library = rtti_locators(root)
    add("- A module label is an inference from the naming tables. The image has no link map and no debug symbols, "
        f"and {library} of its {located} RTTI complete-object locators name a `std` class or `type_info` "
        "(`work/binary_contracts/rtti_contracts.tsv`), so nothing here is ground truth. The section on reliability "
        "says what was measured.")
    add("- No function is forced into a module. A function that merely sits between two functions of one module "
        "stays unassigned and is counted as enclosed, not as a member.")
    add("- Three axes stand side by side and are never added together. *Typed by hand* counts functions of "
        "`port/recovered_types/contracts.json`. *Lifted verified* counts functions whose machine-translated C "
        "matched the original bytes in every comparable trial (`port/lifted/`); *lifted instructions covered* "
        "counts the instructions of those functions that a matching trial reached. The third axis, a static "
        "contract row per function, is the inventory itself.")
    add(f"- *Typed by hand* here is {n(in_inventory)}, not {n(len(registered))}: {n(len(registered))} functions "
        f"are registered in `contracts.json`, {n(in_inventory)} of them are rows of the inventory, and "
        f"{n(len(registered) - in_inventory)} are bodies outside it "
        "(`work/binary_contracts/non_proc_curated_slots.tsv`) that have no module.")
    add("- Instruction counts come from the lifted ledger. Percentages are cut, not rounded, to two decimals.")
    add("")
    add("## Totals")
    add("")
    not_verified = [f for f in functions if f.lift_status != "verified"]
    where = collections.Counter(f.module for f in not_verified)
    out.extend(table(["quantity", "value"], [
        ["canonical functions", n(total["functions"])],
        ["function body bytes", n(total["bytes"])],
        ["instructions", n(total["instructions"])],
        ["modules", f"{len(tallies)} ({counts[ENGINE]} engine, {counts[THIRD_PARTY]} third-party, "
                    f"{counts[UNASSIGNED]} unassigned)"],
        ["functions registered in `contracts.json`", n(len(registered))],
        ["... that are inventory rows (typed by hand)", n(in_inventory)],
        ["... that are outside the inventory", n(len(registered) - in_inventory)],
        ["lifted verified", n(statuses["verified"])],
        ["lifted not verified", n(len(not_verified)) + (
            " (" + ", ".join(f"{k} {v}" for k, v in sorted(statuses.items()) if k != "verified") + "; "
            + ", ".join(f"{m} {c}" for m, c in sorted(where.items(), key=lambda kv: (-kv[1], kv[0]))) + ")"
            if not_verified else "")],
        ["lifted instructions covered", n(total["lifted_insn_covered"])],
        ["export code targets", n(total["exports"])],
        ["functions installed in a vtable slot", n(total["vtable_slot_functions"])],
        ["SHA-256 of `function_modules.tsv`", f"`{fingerprint}`"],
    ], left=1))
    add("")
    add("The SHA-256 covers the assignment alone: it changes when a function changes module, group or rule and "
        "stays the same when only typed or lifted counts move.")
    add("")
    add("## Roll-up by group")
    add("")
    rows = []
    for g in (*GROUPS, None):
        c = group_tallies[g] if g else total
        rows.append([g or "**total**", counts[g] if g else len(tallies), n(c["functions"]),
                     share(c["functions"], total["functions"]), n(c["bytes"]), share(c["bytes"], total["bytes"]),
                     n(c["instructions"]), n(c["typed_by_hand"]), share(c["typed_by_hand"], c["functions"]),
                     n(c["lifted_verified"]), n(c["lifted_insn_covered"]),
                     share(c["lifted_insn_covered"], c["instructions"])])
    out.extend(table(["group", "modules", "functions", "% of functions", "bytes", "% of bytes", "instructions",
                      "typed by hand", "typed %", "lifted verified", "lifted instructions covered", "covered %"],
                     rows))
    add("")
    add("## Modules")
    add("")
    add("Engine modules first, then third-party, then the unassigned sub-buckets; inside a group the module with "
        "the most functions comes first. `modules.tsv` holds the same rows.")
    add("")
    rows = []
    for module in (*order, None):
        c = tallies[module] if module else total
        rows.append([module or "**total**", groups[module] if module else "", n(c["functions"]), n(c["bytes"]),
                     n(c["instructions"]), n(c["typed_by_hand"]), share(c["typed_by_hand"], c["functions"]),
                     n(c["lifted_verified"]), n(c["lifted_insn_covered"]),
                     share(c["lifted_insn_covered"], c["instructions"]), n(c["exports"]),
                     n(c["vtable_slot_functions"])])
    out.extend(table(["module", "group", "functions", "bytes", "instructions", "typed by hand", "typed %",
                      "lifted verified", "lifted instructions covered", "covered %", "exports",
                      "vtable-slot functions"], rows, left=2))
    add("")
    add("## Assignment rules, in the order they are applied")
    add("")
    add("The name of a function in the contract tables comes from one row of `work/funcid_*.tsv`: the first row "
        "for its address when the tables are read in the order "
        + ", ".join(f"`{t}`" for t in NAMING_PRIORITY)
        + f", then every other `funcid_*.tsv` in sorted order, skipping rows named `{SKIPPED_NAME}` "
        "(`scripts/build_whole_binary_contracts.py`, `_load_funcid_names`). The generator repeats that resolution "
        "and stops if any name differs from the contract tables. The rules read that row's subsystem tag and "
        "evidence text, the name, the address, and whether the function is an export code target. \"Wave 2\" is "
        "a row of `funcid_w2_library.tsv`, `funcid_w2_thunks.tsv` or `funcid_w2_agents.tsv`; every other table is "
        "wave 1. The first rule that holds assigns the function. Rule ids are labels kept from the survey that "
        "first wrote the rules down, so they do not count upwards.")
    add("")
    fired = collections.Counter(f.rule for f in functions)
    rows = [[i + 1, rule.id, rule.when, rule.group,
             rule.module or f"the subsystem tag ({len([m for m in tallies if m in ENGINE_MODULES])} modules)",
             n(fired[rule.id])] for i, rule in enumerate(RULES)]
    out.extend(table(["order", "rule", "holds when", "group", "module", "functions"], rows, left=5))
    add("")
    raw = collections.Counter(f.raw_subsystem for f in functions)
    add("Subsystem tags folded into another tag before the rules run (functions carrying the tag): "
        + "; ".join(f"`{tag}` to `{SUBSYSTEM_SYNONYMS[tag]}` ({n(raw[tag])})" for tag in sorted(SUBSYSTEM_SYNONYMS))
        + ". Rule R18 accepts only these tags as engine modules: "
        + ", ".join(f"`{m}`" for m in ENGINE_MODULES)
        + ". Any other tag stops the generator until a rule is written for it.")
    add("")
    add("The address bands were read off the data (first and last function carrying the library's name token in "
        "its dense run), not taken from a link map.")
    add("")
    add("## The unassigned bucket")
    add("")
    add(f"{n(unassigned['functions'])} functions ({share(unassigned['functions'], total['functions'])}) holding "
        f"{n(unassigned['bytes'])} bytes ({share(unassigned['bytes'], total['bytes'])}) have no usable module "
        "evidence. Each sub-bucket is the rule that put the function there.")
    add("")
    enclosed = enclosed_unassigned(functions)
    enclosed_by_bucket = collections.Counter(functions[i].module for i in enclosed)
    rows = []
    for module in (*[m for m in order if groups[m] == UNASSIGNED], None):
        c = tallies[module] if module else unassigned
        rows.append([module or "**total**", next(r.id for r in RULES if r.module == module) if module else "",
                     n(c["functions"]), n(c["bytes"]), n(c["instructions"]), n(c["typed_by_hand"]), n(c["kib"]),
                     n(c["kib_bytes"]), share(c["lifted_insn_covered"], c["instructions"]),
                     n(c["vtable_slot_functions"]), n(c["exports"]),
                     n(enclosed_by_bucket[module] if module else len(enclosed))])
    out.extend(table(["sub-bucket", "rule", "functions", "bytes", "instructions", "typed by hand",
                      "functions >= 1 KiB", "bytes in them", "lifted covered %", "vtable-slot functions",
                      "exports", "enclosed by one module"], rows, left=2))
    add("")
    add(f"*Enclosed by one module*: the nearest assigned function on each side, at most {NEIGHBOURS_EACH_SIDE} "
        "functions away in address order, belongs to one and the same module. These are probable members of "
        "that module. They are not counted in it anywhere in this file; the table below shows what each module "
        "would gain if they were confirmed.")
    add("")
    gain: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for i, module in enclosed.items():
        f = functions[i]
        c = gain[module]
        c["functions"] += 1
        c["bytes"] += f.size
        c["instructions"] += f.insn_total
        c["kib"] += f.size >= KIB
        c["typed"] += f.typed
    rows = [[module, groups[module], n(c["functions"]), n(c["bytes"]), n(c["instructions"]), n(c["kib"]),
             n(c["typed"]), n(tallies[module]["functions"]), n(tallies[module]["bytes"])]
            for module, c in sorted(gain.items(), key=lambda kv: (-kv[1]["bytes"], kv[0]))]
    rows.append(["**total**", "", n(len(enclosed)), n(sum(c["bytes"] for c in gain.values())),
                 n(sum(c["instructions"] for c in gain.values())), n(sum(c["kib"] for c in gain.values())),
                 n(sum(c["typed"] for c in gain.values())), "", ""])
    out.extend(table(["enclosing module", "group", "enclosed unassigned functions", "bytes", "instructions",
                      "of which >= 1 KiB", "typed by hand", "module functions today", "module bytes today"],
                     rows, left=2))
    add("")
    add("## Reliability of the rules")
    add("")
    add("Nothing in the repository says which module a function truly belongs to, so the rules cannot be scored "
        "against ground truth. Three things were measured instead.")
    add("")
    add("### 1. What stands behind the naming rows")
    add("")
    add("The rules can be no better than the row they read. Evidence class of the naming row, per group; "
        "\"[L] or weaker\" is wave-2 [L], the wave-1 rule engine, wave-1 rows carried into "
        "`funcid_batch1_final.tsv`, wave-1 shape stubs, superseded names and ambiguous Ghidra labels.")
    add("")
    used = [(key, label) for key, label in EVIDENCE_CLASSES if total["ev_" + key]]
    rows = [[label] + [n(group_tallies[g]["ev_" + key]) for g in GROUPS] + [n(total["ev_" + key])]
            for key, label in used]
    rows.append(["**[L] or weaker**"] + [n(group_tallies[g]["weak"]) for g in GROUPS] + [n(total["weak"])])
    rows.append(["**[L] or weaker, share of the group**"]
                + [share(group_tallies[g]["weak"], group_tallies[g]["functions"]) for g in GROUPS]
                + [share(total["weak"], total["functions"])])
    out.extend(table(["evidence class of the naming row", *GROUPS, "all"], rows))
    add("")
    add("### 2. Address-neighbour agreement")
    add("")
    add("A linker lays the code of one object file out in one run, so a correct label should agree with its "
        f"neighbours far more often than chance. For each assigned function the {2 * NEIGHBOURS_EACH_SIDE} "
        f"nearest functions by address ({NEIGHBOURS_EACH_SIDE} each side, unassigned ones included) are compared "
        "with it. *Chance* is the module's share of all functions. A low figure means the label is scattered "
        "over the image; it does not say which labels are wrong.")
    add("")
    agreement = neighbour_agreement(functions)
    rows = []
    for module in order:
        if groups[module] == UNASSIGNED:
            continue
        c = agreement[module]
        rows.append([module, groups[module], n(c["functions"]), share(c["same"], c["neighbours"]),
                     share(c["half"], c["functions"]), share(c["functions"], total["functions"])])
    everything = collections.Counter()
    for c in agreement.values():
        everything.update(c)
    rows.append(["**all assigned functions**", "", n(everything["functions"]),
                 share(everything["same"], everything["neighbours"]),
                 share(everything["half"], everything["functions"]), ""])
    out.extend(table(["module", "group", "functions", "neighbours in the same module",
                      "functions with at least half of their neighbours in it", "chance"], rows, left=2))
    add("")
    add("### 3. Handwritten layers whose scope is one library")
    add("")
    add("A handwritten layer is chosen by reading code, independently of the naming tables. For the layers whose "
        "stated scope in `contracts.json` is a single library, the table counts the typed functions each layer "
        "was the first to record and where the rules put them. A function that lands elsewhere is not "
        "necessarily mislabelled: these layers also type the runtime helpers and import thunks the library "
        "calls. The layer list is fixed in the generator (`LIBRARY_LAYERS`).")
    add("")
    rows = [[module, layer_list(layers), n(recorded), n(landed), share(landed, recorded), rest]
            for module, layers, recorded, landed, rest in library_layers(functions, contracts, typed)]
    out.extend(table(["library module", "layers", "typed functions first recorded", "landed in the module",
                      "share", "landed elsewhere"], rows, left=2))
    add("")
    add("### Known weak points")
    add("")
    crt_in_wwise = sum(1 for f in functions if f.module == CRT and _in(f, BAND_WWISE)
                       and f.evidence_class in ("ghidra_symbol", "ghidra_ambiguous"))
    core = tallies["core"]
    add(f"- `core` is a catch-all, not a subsystem: {n(core['functions'])} functions, "
        f"{share(core['weak'], core['functions'])} of them named by a row that is [L] or weaker.")
    add(f"- {n(crt_in_wwise)} functions inside the Wwise band 0x{BAND_WWISE[0]:08x}-0x{BAND_WWISE[1]:08x} are in "
        f"`{CRT}` because a Ghidra function-ID match named them. They sit in the middle of another library and "
        "may be false matches.")
    add(f"- The unassigned bucket is {share(unassigned['functions'], total['functions'])} of the functions but "
        f"{share(unassigned['bytes'], total['bytes'])} of the bytes: {n(unassigned['kib'])} of the "
        f"{n(total['kib'])} functions of 1 KiB or more are in it. The byte totals of the assigned modules are "
        "lower bounds for that reason.")
    add("- The only accuracy check of the wave-2 names recorded in the repository is one audit of sampled shards "
        "(`progress.md`: 81 of 96 names ok). No per-module audit of the subsystem tags exists.")
    outside = [f for f in functions if f.module == FACEFX and not _in(f, BAND_FACEFX)]
    add("- A folded stub has one address and many owners. Identical-code folding leaves small bodies that carry a "
        "FaceFX export name or a runtime name and are installed in thousands of vtables; the map gives each one "
        f"module all the same. {n(sum(f.is_export for f in outside))} export targets of `{FACEFX}` lie outside the "
        f"band 0x{BAND_FACEFX[0]:08x}-0x{BAND_FACEFX[1]:08x}, and {n(sum(not f.is_export for f in outside))} more "
        "functions outside it are in that module on a Ghidra symbol alone, which for a jump stub is the name of "
        "the function it jumps to.")
    add("")
    add("## Vtables by module")
    add("")
    votes, families = vtable_votes(root, functions, contracts)
    add(f"Each of the {n(sum(c['vtables'] for c in votes.values()))} vtables of "
        "`work/binary_contracts/vtable_class_contracts.tsv` is voted to a module by its slot targets "
        "(`work/indirect_call_vtables_after.tsv`). A target installed in N vtables weighs 1/N. A target installed "
        f"in {SHARED_STUB_VTABLES} or more vtables does not vote. All unassigned functions vote as one candidate. "
        "The vtable goes to a module only when that module alone is the heaviest candidate and holds at least "
        "half of the weight; two candidates level at the top leave it unplaced. A vtable is not a recovered "
        "class: *name hint* is a family label, *observed fields* are offsets seen in code, and *hand-pinned* is "
        "first-slot identity in `contracts.json`.")
    add("")
    vote_total: collections.Counter = collections.Counter()
    for c in votes.values():
        vote_total.update(c)
    rows = []
    for module in sorted(votes, key=lambda m: (-votes[m]["vtables"], m)):
        c = votes[module]
        rows.append([module, groups.get(module, ""), n(c["vtables"]), n(len(families[module])), n(c["slots"]),
                     n(c["hinted"]), n(c["fields"]), n(c["field_entries"]), n(c["rtti"]), n(c["pinned"])])
    rows.append(["**total**", "", n(vote_total["vtables"]), n(len(families[ALL_VTABLES])) + " distinct",
                 n(vote_total["slots"]), n(vote_total["hinted"]), n(vote_total["fields"]),
                 n(vote_total["field_entries"]), n(vote_total["rtti"]), n(vote_total["pinned"])])
    out.extend(table(["module", "group", "vtables", "families", "slots", "with a name hint",
                      "with observed fields beyond the vptr", "non-vptr field entries", "with an RTTI locator",
                      "hand-pinned"], rows, left=2))
    add("")
    add("A family can reach more than one module, so the family column does not add up to the distinct total.")
    add("")
    add("## Typed and lifted coverage by module")
    add("")
    add("*Not typed* is the module minus its typed-by-hand functions. *Lifted in full* counts verified functions "
        "whose every instruction was reached by a matching trial. These are measurements, not a work list: "
        "`CLAUDE.md` freezes the handwritten layers and keeps hand reconstruction to Creative Assembly's own "
        "engine code.")
    add("")
    rows = []
    for module in (*order, None):
        c = tallies[module] if module else total
        rows.append([module or "**total**", groups[module] if module else "",
                     n(c["functions"] - c["typed_by_hand"]), n(c["bytes"] - c["typed_bytes"]),
                     n(c["instructions"] - c["typed_instructions"]), n(c["kib"]), n(c["kib_bytes"]),
                     n(c["four_kib"]), n(c["four_kib_bytes"]), n(c["lifted_full"]),
                     share(c["lifted_full"], c["functions"])])
    out.extend(table(["module", "group", "functions not typed", "bytes not typed", "instructions not typed",
                      "functions >= 1 KiB", "bytes in them", "functions >= 4 KiB", "bytes in them",
                      "lifted in full", "share of functions"], rows, left=2))
    add("")
    for line in out:
        if line != line.rstrip():
            raise AssertionError("trailing whitespace in summary.md: " + line)
    return ("\n".join(out)).encode("ascii")


# --------------------------------------------------------------------------------------------------------------
# Command line.

def stale(artifacts: dict[str, bytes], out_dir: Path) -> list[str]:
    """Names of the outputs whose bytes on disk are not the ones in `artifacts`."""
    names = []
    for name in OUTPUTS:
        path = out_dir / name
        if not path.is_file() or path.read_bytes() != artifacts[name]:
            names.append(name)
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the module map of empire.retail.dll from tracked files.")
    parser.add_argument("--check", action="store_true",
                        help="write nothing; exit 1 when the files on disk differ from what would be generated")
    parser.add_argument("--out-dir", type=Path, default=ROOT / OUT_DIR, help=f"output directory (default {OUT_DIR})")
    args = parser.parse_args(argv)
    try:
        artifacts = build()
    except ModuleMapError as error:
        print(f"build_module_map: {error}", file=sys.stderr)
        return 2
    changed = stale(artifacts, args.out_dir)
    shown = OUT_DIR if args.out_dir == ROOT / OUT_DIR else args.out_dir.as_posix()
    if args.check:
        for name in changed:
            print(f"{shown}/{name} is stale: run {COMMAND}", file=sys.stderr)
        return 1 if changed else 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name in changed:
        (args.out_dir / name).write_bytes(artifacts[name])
    for name in OUTPUTS:
        print(f"{shown}/{name}: {len(artifacts[name]):,} bytes, "
              + ("written" if name in changed else "already current"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
