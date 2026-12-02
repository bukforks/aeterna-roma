"""Holds the live runtime's own code to what it stands in for.

    python scripts/lift/check_live_rt.py [--quick] [--cases N]

port/lifted_live/live_rt.c is the code the live build adds to lift_rt.c, and neither ledger runs it
(docs/lifted_tier.md, "Not covered by either ledger"): the LOCK-prefixed read-modify-writes live_ops.py emits
(live_lock_*), lift_leave's real transfer (live_jump), lift_stub_insn on the host, the page rules
(live_access_fault, live_env_access_fault) and, in live_ops.py itself, the inline leaves (INLINE_LEAFS) that
replace four calls. The differential program port/lifted_live/test_live_rt.c compares each with what it replaces
(its header says how): the host's own instruction, the MXCSR and the x87 control and status words where the runner
resumes and the registers the jump buffer holds (the CRT's longjmp as the control), the host's CPUID / RDTSC /
RDTSCP / XGETBV, the page rules on the runner's pages, and the lifted callee entered through its call and left
through its ret.

The inline leaves need the game image (their callees are lifted from it, lifter.lift_function, the form the ledger
verified) and are skipped under --quick and without the image. Then the check proves it can fail: each mutant
below changes one line of a copy of live_rt.c (or of the leaves' snippets), and the program built with it must
report a mismatch in the part the mutant is in. A mutant whose line live_rt.c no longer has fails the check, so
the list follows the source.

The sources are copied into generated/lifted/live_rt_check/src and built there with the runtime's flags
(toolchain.RUNTIME_CFLAGS); the generated leaves with the generated code's (toolchain.GENERATED_CFLAGS).
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import toolchain  # noqa: E402
from image import GENERATED, IMAGE_PATH, ROOT  # noqa: E402

LIVE_DIR = ROOT / "port" / "lifted_live"
WORK = GENERATED / "live_rt_check"
LEAVES = "live_rt_leaves.c"
MUTANT_CASES = 2000

# (part whose mismatch must show, what it breaks, line of live_rt.c, its replacement)
MUTANTS = (
    ("lock", "CMPXCHG's flags from the subtraction the other way round",
     "(void)lift_sub##bits(c, acc, old);", "(void)lift_sub##bits(c, old, acc);"),
    ("lock", "OR's flags from the value before the OR", "(S)src) | src);", "(S)src));"),
    ("leave", "lift_leave transfers with the CRT's longjmp, whose FNCLEX clears the x87 exception flags",
     "((live_jump_fn)(void *)live_jump)(c->jb, LIVE_JMP_TRANSFER);", "longjmp(c->jb, LIVE_JMP_TRANSFER);"),
    ("leave", "live_jump does not restore XMM15", "0xf3, 0x44, 0x0f, 0x6f, 0xb9, 0xf0, 0x00, 0x00, 0x00,",
     "0x90, 0x90, 0x90, 0x90, 0x90, 0x90, 0x90, 0x90, 0x90,"),
    ("stub", "CPUID's EBX from EDX", "c->r[LM_EBX] = (uint32_t)r[1];", "c->r[LM_EBX] = (uint32_t)r[3];"),
    ("fault", "a straddling access faults at its first byte", "*fault_addr = last & ~(LM_PAGE - 1u);",
     "*fault_addr = addr;"),
    ("fault", "an x87 environment image faults where the trial model has no page",
     "return live_access_fault(env, addr, len, fault_addr);", "return lm_access_fault(env, addr, len, fault_addr);"),
    ("fault", "an x87 environment image straddling into an unmapped page faults at that page's first byte",
     "*fault_addr = last;", "*fault_addr = last & ~(LM_PAGE - 1u);"),
)
# A mutant of the generated snippets: each leaf's result goes to EDX instead of EAX.
LEAF_MUTANT = ("leaf", "the snippets write EDX where the callee writes EAX", "c->r[LM_EAX] = ", "c->r[LM_EDX] = ")

PART_LINE = re.compile(r"^(lock|leave|stub|fault|leafs)\s+(.*)$")
TOTAL = re.compile(r"^test_live_rt: (\d+) cases, (\d+) mismatches$")


class CheckError(RuntimeError):
    pass


def stage(dest: Path, mutation: tuple[str, str] | None = None) -> Path:
    """Copies the runtime and live_rt.c with live.h to dest (as port/ lays them out); returns dest's live_rt.c."""
    shutil.rmtree(dest, ignore_errors=True)
    (dest / "lifted_runtime").mkdir(parents=True)
    (dest / "lifted_live").mkdir(parents=True)
    for path in toolchain.RUNTIME_DIR.iterdir():
        if path.suffix in (".c", ".h"):
            shutil.copyfile(path, dest / "lifted_runtime" / path.name)
    for name in ("live_rt.c", "live.h", "test_live_rt.c"):
        shutil.copyfile(LIVE_DIR / name, dest / "lifted_live" / name)
    rt = dest / "lifted_live" / "live_rt.c"
    if mutation is not None:
        text = rt.read_text(encoding="utf-8")
        if text.count(mutation[0]) != 1:
            raise CheckError(f"mutant line not found exactly once in live_rt.c ({text.count(mutation[0])} times): {mutation[0]}")
        rt.write_text(text.replace(mutation[0], mutation[1]), encoding="utf-8", newline="\n")
    return rt


def leaves_source(mutation: tuple[str, str] | None = None) -> str:
    """lifted_<entry> of each inline leaf's callee, as the ledger verified it, and the snippet live_ops.py puts in
    place of its call, with the table test_live_rt.c reads."""
    import live_ops
    import lifter
    import ops
    from image import function_index
    from meta import build_meta

    index = function_index()
    out = ["/* Generated by scripts/lift/check_live_rt.py: the inline leaves and their callees. */", '#include "live.h"',
           "typedef struct live_rt_leaf {", "    uint32_t entry;", "    void (*lifted)(lift_ctx *c);",
           "    void (*snippet)(lift_ctx *c);", "} live_rt_leaf;", ""]
    rows = []
    for entry in sorted(live_ops.INLINE_LEAFS):
        if entry not in index:
            raise CheckError(f"inline leaf {entry:08x} is not a function of the inventory")
        lifted = lifter.lift_function(build_meta(index[entry]))
        if lifted.thunks or lifted.unsupported or lifted.n_insn > 64:
            raise CheckError(f"inline leaf {entry:08x}: its callee has thunks, untranslated instructions or more than 64 "
                             "instructions, which this check does not run")
        e = ops.Emitter(set())
        e.begin()
        live_ops.INLINE_LEAFS[entry](e, None)
        body = " ".join(e.body)
        if mutation is not None:
            if mutation[0] not in body:
                raise CheckError(f"leaf mutant: the snippet of {entry:08x} has no {mutation[0]!r}")
            body = body.replace(mutation[0], mutation[1], 1)
        out += [lifted.code, f"static void snippet_{entry:08x}(lift_ctx *c) {{", f"    {{ {body} }}", "}", ""]
        rows.append(f"    {{0x{entry:08x}u, lifted_{entry:08x}, snippet_{entry:08x}}},")
    out += ["const live_rt_leaf live_rt_leafs[] = {", *rows, "};",
            f"const uint32_t live_rt_leaf_count = {len(rows)}u;", ""]
    return "\n".join(out)


def build(src: Path, tag: str, leaves: str | None) -> Path:
    """test_<tag>.exe from src's live_rt.c, test_live_rt.c and, when given, the leaves' source."""
    obj = WORK / "obj"
    obj.mkdir(parents=True, exist_ok=True)
    runtime, live = src / "lifted_runtime", src / "lifted_live"
    objs = [obj / f"live_rt_{tag}.obj", obj / f"test_live_rt_{tag}.obj"]
    toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, "/c", f"/I{runtime}", f"/Fo{objs[0]}", str(live / "live_rt.c")], cwd=obj)
    define = ["/DLIVE_RT_LEAFS"] if leaves is not None else []
    toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, *define, "/c", f"/I{runtime}", f"/Fo{objs[1]}",
                        str(live / "test_live_rt.c")], cwd=obj)
    if leaves is not None:
        (live / LEAVES).write_text(leaves, encoding="ascii", newline="\n")
        objs.append(obj / f"leaves_{tag}.obj")
        toolchain.run_tool(["cl", *toolchain.GENERATED_CFLAGS, "/c", f"/I{runtime}", f"/I{live}", f"/Fo{objs[-1]}",
                            str(live / LEAVES)], cwd=obj)
    exe = WORK / f"test_{tag}.exe"
    toolchain.link_exe(exe, objs)
    return exe


def run(exe: Path, cases: int) -> tuple[int, list[str]]:
    proc = subprocess.run([str(exe), str(cases)], capture_output=True, text=True, errors="replace", timeout=600)
    lines = proc.stdout.splitlines()
    if not lines or not TOTAL.match(lines[-1]):
        raise CheckError(f"{exe.name} did not finish (exit code {proc.returncode & 0xffffffff:#x}):\n"
                         + "\n".join(lines[-12:]) + proc.stderr[-2000:])
    return proc.returncode, lines


def mutant_caught(lines: list[str], part: str) -> bool:
    first = next((line for line in lines if line.startswith("MISMATCH ")), "")
    return first.startswith(f"MISMATCH {part}")


def check(quick: bool, cases: int) -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    leaves, why = None, ""
    if quick:
        why = "--quick"
    elif not IMAGE_PATH.exists():
        why = f"no game image at {IMAGE_PATH}"
    else:
        try:
            leaves = leaves_source()
        except ImportError as error:
            why = f"the lifter does not import ({error})"
    stage(WORK / "src")
    code, lines = run(build(WORK / "src", "main", leaves), cases)
    for line in lines:
        if PART_LINE.match(line) or line.startswith("MISMATCH "):
            print(line)
    if why:
        print(f"leafs   not run: {why}")
    total = TOTAL.match(lines[-1])
    if code != 0 or total.group(2) != "0":
        print(f"live-rt: FAILED: {total.group(2)} of {total.group(1)} comparisons differ (exit code {code})")
        return 1

    missed = []
    skipped = {m.group(1) for m in map(PART_LINE.match, lines) if m and m.group(2).startswith("SKIPPED")}
    mutants = [(part, what, (old, new), None) for part, what, old, new in MUTANTS if part not in skipped]
    if leaves is not None:
        mutants.append((LEAF_MUTANT[0], LEAF_MUTANT[1], None, (LEAF_MUTANT[2], LEAF_MUTANT[3])))
    for n, (part, what, rt_mutation, leaf_mutation) in enumerate(mutants):
        src = WORK / f"mutant_{n}"
        stage(src, rt_mutation)
        m_exe = build(src, f"mutant_{n}", leaves_source(leaf_mutation) if leaf_mutation else leaves)
        m_code, m_lines = run(m_exe, MUTANT_CASES)
        caught = m_code == 1 and mutant_caught(m_lines, part)
        print(f"mutant  {part}: {what}: {'caught' if caught else 'NOT CAUGHT'}")
        if not caught:
            missed.append(f"{part}: {what}")
    if missed:
        print(f"live-rt: FAILED: {len(missed)} of {len(mutants)} mutants not caught ({'; '.join(missed)})")
        return 1
    print(f"live-rt: live_rt.c behaves as what it stands in for over {total.group(1)} cases; {len(mutants)} of "
          f"{len(mutants)} mutants caught" + (f" (inline leaves not run: {why})" if why else ""))  # the gate shows this line
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="without the inline leaves, which need the game image")
    ap.add_argument("--cases", type=int, default=20000, help="random cases per helper (default 20000)")
    args = ap.parse_args(argv)
    try:
        return check(args.quick, args.cases)
    except (toolchain.BuildError, CheckError, subprocess.TimeoutExpired) as error:
        print(str(error)[-6000:], file=sys.stderr)
        print("live-rt: FAILED: the comparison did not run")
        return 1


if __name__ == "__main__":
    sys.exit(main())
