# Lifted tier: mechanically lifted functions, verified against the original bytes

The handwritten tier in `port/recovered_types/` models functions by hand with
named layouts. This tier is generated: every canonical function is translated
instruction by instruction into C, and the C is differential-tested against
the original machine code running on the host CPU. It pins behaviour with raw
offsets, not named types, and is always reported separately from handwritten
work.

`port/lifted_runtime/lift_model.h` is the authoritative contract for trial
inputs, stubs and the digest. This document describes everything around it.

## What a verified function means

For a function `F` and a seed, both sides start from the same register,
x87/SSE and memory state, run until control leaves `F` for good, and produce a
64-bit digest over every call `F` made (target, registers, stack words,
x87/SSE state), the terminal event, the final machine state and every memory
byte that changed. `F` is **verified** when

- every instruction in its body ranges was translated,
- at least 8 trials were comparable (see "Excluded trials"), and
- every comparable trial has the same terminal record and digest on both sides.

Callees are never executed. Each call is an event followed by a deterministic
stub, so every function is verified in isolation. Instruction coverage
(executed instruction addresses / instructions in the body, over matching
trials) is recorded per function; a verified function with low coverage is a
weaker claim and the ledger says so.

x87 and SIMD instructions are not re-expressed in C. The generated code
executes the same instruction on the host through a small thunk, so their
semantics are the CPU's on both sides. Integer, control-flow, stack, string and
memory semantics are plain C and are what the differential test checks.

## Layout

| Path | Role |
| --- | --- |
| `port/lifted_runtime/lift_model.h` | Shared model (both sides) |
| `port/lifted_runtime/lift_rt.h`, `lift_rt.c` | Lifted-side runtime: CPU context, guest memory, flags, events, thunk support |
| `port/lifted_runtime/lift_main.c` | Lifted runner: links one generated batch, runs jobs, prints results |
| `tests/lift_ref/ref_dbg.c` | Reference debugger (32-bit) |
| `tests/lift_ref/ref_child.c` | Inert 32-bit child the reference hijacks |
| `scripts/lift/` | Lifter (Python + capstone), job/metadata writer, batch verification, driver and ledger, self-tests |
| `scripts/test_lift_*.py` | Public Python tests (no image needed) |
| `generated/lifted/` | Generated C, binaries, per-batch results (git-ignored, regenerable) |
| `port/lifted/ledger_part*.tsv`, `manifest.json` | Committed result ledger |
| `port/lifted/trials_part*.tsv` | The extra trials behind the ledger's coverage, by function |
| `scripts/lift/live_verify.py`, `port/lifted/live_*.tsv`, `live_manifest.json` | The code the live build runs beyond the inventory ledger: extra functions, hot functions in their `/O2` form (see "Live build") |

Generated C is never committed: it is a mechanical transformation of the
original code and stays local, like `src_canonical_out/`.

Function inventory: `work/binary_contracts/function_contracts_part{1,2}.tsv`
(81,280 rows; `address`, `body_ranges` as `lo-hi` inclusive joined by `;`,
`sha256`, `callee_pop_bytes`, `return_type`). Image:
`Total War Rome II/empire.retail.dll`, mapped at `0x10000000` as the loader
would lay it out, with no relocation or import processing.

## Trial protocol (both sides)

Setup for `(function, seed)`:

- General registers from `lm_init_gpr`; `EIP` = entry; `EFLAGS` =
  `LM_EFLAGS_INIT`; x87/SSE state from `lm_init_fx`; the upper halves of
  `YMM0..7` from `lm_init_ymm_hi` for a function with `LM_F_YMM` and zero for
  every other (see "Model features").
- Memory: image pages hold image bytes; arena pages hold `lm_fill_page(seed)`;
  the TEB page at `fs_base` holds the page given in the environment file (zeros
  when `fs_base == 0`). Arena and image pages materialise on first access. `FS`
  addresses are `fs_base + offset`; every other segment has base 0.

Running:

1. Control stays inside the body ranges until an instruction transfers outside
   them, faults, or raises an exception. A `call`/`jmp`/`ret` whose target is
   inside the body is ordinary control flow (recursion runs for real).
2. **Leaving the body** at target `T`: let `w` be the dword at `[ESP]` (read
   only when model-valid). If `w` is the return address of a `call` instruction
   in the body (a *call site*), this is a **call event**: hash `lm_hash_call`
   (with `r[ESP]` as it is now, and the eight stack words above the return
   address) and, for a function with `LM_F_YMM`, `lm_hash_ymm_hi`, then apply
   the stub: `EAX/ECX/EDX` from `lm_stub_call_regs`,
   `ESP += 4 + pop_bytes(site)`, `lm_fx_push(lm_stub_call_st0)` when
   `fp_ret(site)`, `EIP = w`, stub counter `n += 1`. Otherwise the trial ends
   with `LM_T_LEAVE(T)`. The classification depends only on `(T, [ESP])`, so
   both sides classify identically without knowing which instruction left.
3. **Stubbed instructions** (`cpuid`, `rdtsc`, `rdtscp`, `xgetbv`): hash
   `lm_hash_insn`, write `lm_stub_insn_regs` (`cpuid`: all four; `rdtsc` and
   `xgetbv`: `EAX`, `EDX`; `rdtscp`: `EAX`, `EDX`, `ECX`), skip the
   instruction, `n += 1`. `int n` (other than `int3`), `syscall` and
   `sysenter` end the trial with `LM_T_EXC(LM_X_TRAP)`; they are never executed.
4. **Faults**: an access to a page that is not model-valid ends the trial with
   `LM_T_FAULT(eip, lm_access_fault address)`: the first byte of the access
   when its page is invalid, otherwise the start of the next page. The x87
   environment and state images are the exception (`lm_env_access_fault`): the
   CPU checks an image's last byte first, so an image that starts on a valid
   page and ends on an invalid one faults at the address of its last byte
   (measured for `fnstenv`, `fldenv`, `fnsave` and `frstor`). A
   general-protection fault (for
   example an aligned SSE access to an unaligned address) is
   `LM_T_FAULT(eip, 0xffffffff)`. Instructions are atomic: a faulting
   instruction changes nothing (a `rep` instruction keeps completed
   iterations). Divide errors, `int3` in the body, illegal and privileged
   instructions and unmasked FP exceptions end the trial with `LM_T_EXC`.
5. At the end: hash `lm_hash_terminal`, for a function with `LM_F_YMM`
   `lm_hash_ymm_hi`, then the memory record over all bytes that differ from
   their pristine value, ascending by address.

**Step mode** runs the same protocol with a step budget `B`. Every completed
instruction counts one step (each `rep` iteration is one step; a `rep` with
`ECX == 0` is one step; a stubbed instruction is one step; a faulting
instruction is none). After each step: handle leaving the body (rule 2), then
if `steps >= B` end with `LM_T_STEP(eip)`. The budget is only looked at after a
step, so `B = 0` behaves like `B = 1`. The host CPU counts the same way under
the trap flag (measured: `rep movsd` with `ECX = 3` is 3 steps, with `ECX = 0`
1 step, `rep stosb` with `ECX = 0x2800` is 0x2800 steps).

### Input overrides

A trial may carry a list of *input overrides* (`lm_override` in
`lift_model.h`). Each replaces one input the seed would otherwise decide, and
both sides apply the list identically. An override is an input, never a
result: it says what a register, a memory dword or a stub holds, and the trial
then runs and is compared like any other. A trial is `(function, seed,
override list)`; the empty list is the trial of the seed alone, and its result
line and digest are exactly what they were before overrides existed.

| Letter | Kind | `a` | `b` | `v` replaces |
| --- | --- | --- | --- | --- |
| `r` | `LM_OVR_REG` | register 0..7 (`EAX ECX EDX EBX ESP EBP ESI EDI`) | 0 | its initial value |
| `m` | `LM_OVR_MEM` | address | 0 | the pristine dword at `a` (little-endian) |
| `c` | `LM_OVR_CALL` | stub counter `n` of a call event | 0 `EAX`, 1 `ECX`, 2 `EDX`, 3..5 `ST(0)` parts | that part of the stub's result |
| `i` | `LM_OVR_INSN` | stub counter `n` of a stubbed instruction | 0 `EAX`, 1 `EBX`, 2 `ECX`, 3 `EDX` | that register of `lm_stub_insn_regs` |
| `x` | `LM_OVR_XMM` | dword 0..31 of `XMM0..7` (`XMMk` is dwords `4k..4k+3`) | 0 | that dword of the initial state |
| `s` | `LM_OVR_ST` | x87 register slot 0..7 (`ST(a)` at entry) | 0 low dword of the mantissa, 1 high dword, 2 sign and exponent | that part of the initial 80-bit value |
| `f` | `LM_OVR_FLAGS` | 0 | 0 | the initial `CF PF AF ZF SF DF OF` (`v & LM_EFLAGS_OVR`) |

Rules, all implemented by the `lm_ovr_*` functions of `lift_model.h`:

- Overrides apply in list order; where two name the same input, the later one
  wins. A list has at most `LM_OVR_MAX` (1024) entries.
- **Registers, flags, x87/SSE** replace values in the state `lm_init_gpr`,
  `LM_EFLAGS_INIT` and `lm_init_fx` produce. `r 4` moves the stack: the return
  address the trial starts with is then whatever memory holds at the new `ESP`.
  An `f` override changes the seven listed flags and nothing else. An `s`
  override also marks the register as in use in the tag word (`lm_init_fx`
  starts with an empty x87 stack); parts it does not name stay what
  `lm_init_fx` put in the slot. Sign and exponent are 16 bits.
- **Memory** overrides are part of a page's *pristine* contents. Whenever a
  page materialises, on either side and in whatever order, the bytes of every
  memory override that fall on it are written over the image bytes or the
  seed's fill. A dword that straddles two pages is applied to each page when
  that page materialises, so the result does not depend on which comes first.
  The address may lie anywhere in the arena (the stack included: `m 5ff00000`
  is the return address, `m 5ff00004` the first stack argument) or on an image
  page. Since the override is the pristine value, the memory record lists a
  byte only when the trial leaves it different from the overridden value, and
  the reference puts the image bytes back after the trial.
- **Call stubs**: for the call event whose stub counter is `a`, parts 0..2
  replace `EAX`, `ECX`, `EDX` of `lm_stub_call_regs`; parts 3..5 replace the low
  mantissa dword, the high mantissa dword and the sign and exponent of the
  value `lm_stub_call_st0` would push, and matter only at an `fp_ret` site.
  **Stubbed instructions**: parts replace registers of `lm_stub_insn_regs`
  before the instruction's kind decides which of them are written. The counter
  is the shared one (`n` of the `call` and `insn` trace lines); an override
  whose counter names an event of the other kind, or no event, has no effect
  on what runs.
- **Digest**: a trial with overrides starts its digest with `lm_hash_overrides`:
  a tag, the list as given (count, then kind, `a`, `b`, `v` of each), and
  `lm_hash_state` of the overridden initial registers, flags and x87/SSE state.
  Both sides hash the list they parsed and the state they are about to run, so
  a side that applied an override differently, or not at all, differs in the
  digest even when the function never looks at the input. Memory overrides are
  covered by the list.
- **Refused**: a memory override whose first or last byte is outside the arena
  and the image (the TEB page included), or on a page that holds bytes of the
  function's own body ranges, makes the trial `LM_S_HARNESS` on both sides
  without running it. The reference shows the body's pages through the exec
  view and serves the TEB through `FS` only, so neither side could give such
  an override the same meaning. A malformed override (unknown letter, `a` or
  `b` out of range) is a malformed job line.

### Per-function metadata

Computed once by the lifter and given to both sides:

- body ranges;
- call sites: return address -> `pop_bytes`, `fp_ret`. For a direct call to a
  contract row, `pop_bytes` = `callee_pop_bytes` and `fp_ret` = return type is
  `float`, `double` or `float10`. For every other call `pop_bytes` = 0 and
  `fp_ret` = the instruction at the return address is an x87 instruction that
  consumes `ST(0)` (anything starting with `f` except loads, constants and
  control-word instructions). These only shape what the code after the call
  sees; both sides read the same table, so the choice cannot cause a mismatch;
- stubbed instructions: address, length, kind (`LM_INSN_*`);
- data windows: ranges on the body's pages, outside the body, that the function
  addresses through an absolute memory-operand displacement (jump and lookup
  tables in `.text`), each extended to the next function start or 1024 bytes;
- model features (`LM_F_*`, `meta.features_of`): `LM_F_YMM` when an
  instruction of the body is VEX-encoded, `LM_F_X87_ENV` when the body has
  `fnstenv` or `fnsave`.

### Model features: YMM state and x87 environment images

Model version 2 adds two pieces of state that only a few functions can
observe. Each is switched on per function by a bit of the mask on the job's
`M` line. A function without the bit runs exactly as under version 1 and has
the same digests, so nothing changes for the rest of the inventory.

**`LM_F_YMM` (1): the body has a VEX-encoded instruction.** Only VEX-encoded
instructions read or change the upper halves of `YMM0..7`; a legacy SSE
instruction leaves them alone. So only such a function can observe them, and
only for such a function are they part of the trial:

- at the start of a trial they are `lm_init_ymm_hi(seed)`; for every other
  function they are zero and no translated instruction can tell;
- `lm_hash_ymm_hi` (128 bytes, register order) follows every call record and
  the terminal record;
- callee and instruction stubs leave them alone.

The inventory has 5 such functions with 22 VEX-encoded instructions, of eight
mnemonics: `vmovdqu`, `vpshufd`, `vpcmpeqb`, `vpcmpeqw`, `vpxor`, `vpmovmskb`
(128- and 256-bit forms), `vpermq` and `vzeroupper`. These are the translated
set; any other VEX-encoded instruction is untranslated. A VEX-128 form zeroes
the upper half of its destination and `vzeroupper` all of them, as the CPU
does.

**`LM_F_X87_ENV` (2): the body stores an x87 environment image** (`fnstenv`,
28 bytes, or `fnsave`, 108 bytes; layout at "x87 environment image" in
`lift_model.h`). Control, status and tag words and the registers are plain x87
state. The last-instruction fields are not, and for them the model is what the
reference CPU does (measured on the development machine, the same in fast and
step mode):

- FIP is the address (of the first prefix byte) of the last executed x87
  instruction that is not a control instruction. Control instructions are
  `fnstcw`, `fldcw`, `fnstsw`, `fnclex`, `fninit`, `fnstenv`, `fldenv`,
  `fnsave`, `frstor`, `wait` and the no-ops `feni`, `fdisi`, `fsetpm`; MMX
  instructions and `emms` do not count either. `fnop`, `ffree`, `fincstp`,
  `fxam`, `fcomi` and the like do;
- FOP and FDP change only when such an instruction leaves an unmasked
  exception pending: FOP becomes the low three bits of its first opcode byte
  followed by its ModRM byte (`d8 76 10` gives `076`, `de f9` gives `6f9`),
  FDP the offset of its memory operand without the segment base
  (`fs:[0x700]` gives `700`); a register form leaves FDP alone;
- the selectors FCS and FDS are stored as zero and the upper words of the
  FCW, FSW, FTW and FDS dwords as `ffff`;
- all three fields are zero at the start of a trial (the image there is
  `7f02ffff 0000ffff ffffffff 00000000 00000000 00000000 0000ffff`); `fninit`
  and `fnsave` zero them, `fldenv` and `frstor` load them from the image (FOP
  from its low 11 bits), callee stubs leave them alone.

A function can only observe these fields by storing an image, which the
memory record then covers; that is why they are tracked for functions with
this bit only and are not in `lm_hash_fx`. `fldenv` and `frstor` are
translated in every function. The masking that `fnstenv` and `fnsave` do, the
reinitialisation after `fnsave` and the re-evaluation of the summary bits
after `fldenv` and `frstor` are the CPU's own on both sides. The forms with an
operand-size prefix (14- and 94-byte images) are not translated; neither are
`fxsave`, `fxrstor` and the `xsave` family.

Processors differ in these fields: older ones update FDP with every memory
operand and store the selectors. CPUID does not settle it (on the development
machine `CPUID.(EAX=7,ECX=0):EBX` is `239c27a9`: bit 13, "FCS and FDS
deprecated", is set and bit 6, "FDP updated only on exceptions", is clear,
while FDP is in fact only updated on exceptions on both core classes), so the
reference decides by experiment (see "Reference side").

The inventory has 4 functions with these instructions (`fnstenv`/`fldenv` in
three, `fnsave`/`frstor` in one). 7,218 functions contain an x87 instruction
at all; they are unaffected.

Seeded trials hardly reach the new instructions in the image: the AVX2 paths
of the five functions sit behind CPU-feature variables in the image's data,
which hold their file value in every trial, and the `fnsave` path needs
special operands (measured with 16 seeds: none of the 22 VEX-encoded
instructions and neither `fnsave` nor `frstor` is reached; the three
`fnstenv`/`fldenv` pairs are). Their semantics are pinned by the hand-encoded
cases of `selftest_e2e.py` instead, which put every translated form through
both sides, and `selftest_lift.py` checks that every thunk the lifter makes
for a VEX-encoded or environment instruction of the image (16 thunks) is one
of those the cases run. A one-off check outside the tools, with the two
variables (`[0x1212564c]` = 5, bit 5 of `[0x119ebd90]`) set in a scratch copy
of the image, reached all 22 VEX-encoded instructions and matched in 597 of
597 comparable trials of the five functions (64 seeds, fast and step mode).

### Job, result and environment files

Plain text, one record per line, hex without `0x` unless noted.

Job file:

```
F <entry> <n_ranges> <n_calls> <n_stubs> <n_windows>
M <features>                     LM_F_* mask; only written when it is not 0
R <lo> <hi_exclusive>
C <return_addr> <pop_bytes_dec> <fp_ret 0|1>
I <addr> <len_dec> <kind_dec>
W <lo> <hi_exclusive>
T <seed> <mode 0=fast 1=step> <budget_dec>
P <kind letter> <a> <b> <v>
E
```

`F` opens a function, `E` closes it, `T` lines are its trials. The `M` line
follows the `F` line directly; a mask with an unknown bit is an error on both
sides. `P` lines are the input overrides of the `T` line above them, in list
order (see "Input overrides"); a `P` line before the first `T` line of a
function is an error.

Result line, same on both sides:

```
<entry> <seed> <mode> <status_dec> <tkind_dec> <a> <b> <digest 16 hex> <steps_dec> [<override id 16 hex>]
```

Hex fields are lowercase without padding; the digest always has 16 digits.
`steps` is 0 in fast mode. A line whose status is not `LM_S_OK` carries no
terminal record (the reference prints zeros), so lines are compared only when
both statuses are `LM_S_OK`. One line is written per `T` line, in job order.
The tenth field is present exactly when the trial has overrides: `lm_ovr_id`,
the FNV-1a 64 of the list (count, then kind, `a`, `b`, `v` of each as dwords).
`(entry, seed, mode, override id)` names a trial; `meta.override_id` computes
the same number in Python.

The runner's coverage file (`--cov`) has one line per trial it ran, in job
order, and one per function:

```
T <entry> <seed> <mode> <insns_dec> <n_covered_dec> <bitmap hex> <events_dec> <pages_dec> [<override id 16 hex>]
F <entry> <n_insn_dec> <n_covered_dec> <bitmap hex>
```

Bit `k` of the bitmap (byte `k / 8`, bit `k % 8`) is the function's `k`-th
instruction in ascending address order; a function without instructions has
the bitmap `-`. `insns` is the number of instructions the trial completed,
`events` its call events and stubbed instructions, `pages` the guest pages it
materialised. `F` is the union over the function's trials in this file.

Both tools accept `--trace <entry> <seed>`. They then run only the trials of
that function and seed, with and without overrides (their result lines are
still written; an entry of 0 selects every trial of the job file) and print,
on standard output, every event, the terminal state and each differing memory
byte, so a mismatch can be diffed:

```
trial <entry %08x> <seed %08x> <mode> [<override id 16 hex>]
page <addr %08x>                               lazy page materialised (not compared, see below)
call <n> target=%08x site=%08x eax=%08x ecx= edx= ebx= esp= ebp= esi= edi= df=<0|1> fx=<16 hex> stack=<w0>,...,<w7>
insn <n> kind=<dec> addr=%08x
step <steps so far> <eip %08x> eax=... df=     state before each step (step mode)
term kind=<dec> a=%08x b=%08x eax=... df=
fx fcw=%04x fsw=%04x ftw=%02x mxcsr=%08x
st<0..7> <20 hex>                              FXSAVE register slots, in image order
xmm<0..7> <32 hex>
ymmh<0..7> <32 hex>                            upper halves (function with LM_F_YMM only)
mem <addr %08x> <byte %02x>                    one per differing byte, ascending
end status=<dec> digest=<16 hex> steps=<dec>
```

`n` is the stub counter before the event, `site` the return address, `esp` on
a `call` line the value hashed by `lm_hash_call`, and `fx=` the FNV-1a 64 of
`lm_hash_fx` over the x87/SSE state alone. A `call` line of a function with
`LM_F_YMM` ends with ` ymmh=<16 hex>`, the FNV-1a 64 of the 128 bytes of the
upper halves. Registers on the `term` line are the
ones hashed by `lm_hash_terminal`. For a trial without `LM_S_OK` the lines
between `trial` and `end` are whatever happened before it was given up. Both
sides print `page` lines, but when a page materialises is a detail of each
side (the reference touches a page when the CPU faults on it, the runner when
it checks an access), so a comparison leaves them out; every other line is the
same text on both sides.

Environment file, written by the reference when its run ends and read by the
lifted runner (`--env`):

```
fs_base <hex>
image_size <hex>                 image file size rounded up to a page
teb <8192 hex digits>            the TEB page
foreign <lo> <hi_exclusive>      one line per range, ascending
```

`fs_base` is `7efdd000`. The TEB page is zero except for the dwords 32-bit
code reads through `FS`: `+0` `ffffffff` (empty handler chain), `+4`
`60000000` and `+8` `5fe00000` (stack bounds), `+18` `7efdd000` (self),
`+20`/`+24` `1000`/`1004` (ids), `+2c` `5fd00000` (thread-local storage array)
and `+30` `5fc00000` (PEB), the last two in the arena, so what they point at
is seed-shaped like any other arena memory. These three records are the same
in every run.

The reference refuses a child that keeps accessible memory of its own outside
two zones, `10000-1000000` and `7e000000-80000000`. The foreign ranges are

- every range of the low zone in which a child of this run had accessible
  memory (system views, its TEB and PEB, the read-only top of the 64-bit
  stack), merged over all children the run started, and
- the whole high zone. The TEB page lies in it on purpose, so an `FS`-relative
  access that misses the page is foreign rather than a fault (the reference
  child has unrelated memory next to its real TEB).

A model-valid page is never foreign. An address of the low zone that is not
listed has nothing accessible behind it in any child of the run, so it faults
there exactly as the model says and the trial is compared. Which low ranges
are listed depends on where the system placed things in the child, so a trial
that faults in the low zone can be comparable in one run and excluded in
another; its result never differs.

### Excluded trials

- `LM_S_TIMEOUT`: the reference ran past its wall-clock limit (fast mode).
- `LM_S_FOREIGN`: on the lifted side a faulting address lies in a foreign range,
  where the reference child has real memory instead of a fault.
- `LM_S_BUDGET`: the lifted side's safety limits (50,000,000 instructions in
  fast mode, 8,192 materialised pages, 250,000 call and stub events).
- `LM_S_UNSUPPORTED`: the lifted side reached an instruction that was not
  translated, control entered the middle of an instruction, or the trial
  changed bytes of the function's own body. The original then runs the new
  bytes, which the translation of the old ones cannot follow; the lifted side
  checks for it when the trial ends.
- `LM_S_HARNESS`. On the reference side it covers a child that died or could
  not be trusted any more (it is replaced and the run goes on), a function
  whose description cannot be used (no body range, a range or window outside
  the image, a stubbed instruction outside the body), and an access to the TEB
  page by flat address: the reference serves the TEB only through `FS`. On
  both sides it is also the status of a trial with a refused memory override
  (see "Input overrides"). No trial behind the ledger has overrides yet, so
  this affects 0 of its trials; the end-to-end self-test has 10 such trials
  (5 addresses, each in fast and in step mode).

A function with fewer than 8 comparable fast trials is retried in step mode,
and with more seeds when that is not enough (see "Driver and ledger").
A fast trial that does not match is re-run in step mode too, because the
reference's fast mode has known differences from the model (see "Reference
side"). When the step trial of the same seed ends at a terminal other than
`LM_T_STEP` and matches, the fast difference was the reference's and the trial
counts as matched; otherwise the mismatch stands.

## Reference side

`ref_dbg.exe` (32-bit) starts `ref_child.exe` under `DEBUG_ONLY_THIS_PROCESS`,
takes the thread at the loader breakpoint and never lets the child run its own
code again. It then:

- reserves the image range and the arena in the child, writes the image, and
  keeps image pages `PAGE_NOACCESS` and arena pages uncommitted so the first
  touch of a page is a debug event (commit, fill, record, continue). The child
  is linked without a CRT at a fixed low base (`0x00400000`, `/NXCOMPAT`,
  `/DYNAMICBASE:NO`); a child that has anything in either range is discarded
  and another one started;
- **takes all access away from every other region of the child** (its image,
  the system DLLs, stacks and heaps become `PAGE_NOACCESS`). The committed top
  of the 64-bit stack stays read-only because the system reads it when it gets
  or sets a WOW64 thread context. What the system does not allow to be
  re-protected (shared read-only views, the PEB/TEB block, shared user data)
  must be non-executable and lie inside the two zones. It then walks the
  whole address space with `VirtualQueryEx`, again every time an exec view is
  installed, and requires that nothing outside the current exec view is
  executable, and it checks that jumping to a non-executable page raises an
  execute fault (DEP active). It refuses to run trials otherwise. Guest code
  can therefore only ever execute bytes of the function under test. The same
  walk records what is still accessible in the low zone; those ranges go into
  the environment file as foreign;
- checks once per child that an x87/SSE state from `lm_init_fx` survives a
  resume unchanged (the hashed FXSAVE fields round-trip bit for bit through
  `CONTEXT_EXTENDED_REGISTERS`);
- reads and writes the upper halves of `YMM0..7` through the extended-state
  part of the thread context (`CONTEXT_XSTATE` with the AVX feature, in a
  context of its own that carries nothing else), which works for a 32-bit
  debugger and a 32-bit child, and checks once per child that a pattern
  written there survives a resume bit for bit, that writing it leaves the
  FXSAVE image alone, that writing the FXSAVE image leaves it alone, and that
  the child ends the probe with all upper halves zero. Before a trial of a
  function with `LM_F_YMM` it writes `lm_init_ymm_hi`; before any other trial
  it writes zeros when a function with `LM_F_YMM` has run in this child since
  they were last zero (nothing else changes them). It reads them at every
  call event and terminal of a function with `LM_F_YMM`. Measured cost: 37
  microseconds per write and 23 per read. A function with `LM_F_YMM` on a
  machine without AVX2, or whose system does not keep YMM state, ends the run
  with an error;
- before the first trial of a function with `LM_F_X87_ENV`, stores two x87
  environment images in its own process, one after an instruction that raised
  nothing and one after an instruction that left an unmasked exception
  pending, and ends the run with an error unless both follow the rules of
  "Model features";
- writes the model TEB page over the child's real TEB page, which is where
  `FS`-relative accesses land. The real page is at a different address in
  every child; the address `fs_base` itself is only reserved, and a trial that
  touches it by flat address ends as `LM_S_HARNESS`. Memory differences on the
  page are reported at `fs_base` addresses;
- for each function installs the *exec view* on the body's pages: original
  bytes inside body ranges and data windows, `0xCC` everywhere else and on the
  first byte of each stubbed instruction (step mode: original bytes on the whole
  page, stubbed instructions still `0xCC`); pages are `PAGE_EXECUTE_READWRITE`;
- drives each trial through debug events only and never passes an exception on
  to the child: execute faults and filler breakpoints are "left the body" (in
  step mode `EIP` is checked after every step instead), read/write faults are
  lazy pages or `LM_T_FAULT`, other exceptions map through `lm_exc_class`.
  `a` is the exception address for breakpoints and `EIP` otherwise. An execute
  fault at an address other than `EIP` (an instruction that runs off the end
  of the body's pages) is `LM_T_FAULT(eip, address)`. When a stub hands
  control to an address outside the body (a call whose return address is a
  jump table), rule 2 is applied again before the thread is resumed;
- in fast mode gives up a trial `--timeout-ms` (default 50) after it started:
  the thread is suspended and sent to an unmapped address, where it also waits
  between trials. Step mode has no wall-clock limit, only the budget;
- sets and reads x87/SSE state through `CONTEXT_EXTENDED_REGISTERS` (FXSAVE
  image), and restores touched pages, the TEB page and the exec view between
  trials;
- reports `LM_S_HARNESS` for a trial during which the child died or stopped
  answering, starts a new child and goes on. A new child is equivalent to the
  old one except for what it keeps in the low zone, which is added to the
  foreign ranges, so results do not depend on when that happens.

Trap flag: in step mode the flags image stored by `pushf`/`pushfd` is
corrected so the harness's trap flag never reaches guest memory; in fast mode
a single-step trap caused by the guest setting the flag itself is absorbed and
the flag cleared.

Known differences from the model, all of which show up as a mismatch or an
excluded trial rather than silently:

- fast mode: a read of a byte on a body page that is outside the body ranges
  and data windows sees `0xCC`, not the image byte, and a write of `0xCC` to
  such a byte is not reported as a difference. Step mode has neither
  restriction, so the driver re-runs a fast trial that does not match in step
  mode (see "Excluded trials");
- fast mode: a jump or return from inside the body into a data window executes
  the window's bytes instead of ending with `LM_T_LEAVE` (a stub's return into
  a window is handled, see above);
- a trial that overwrites instructions of the function itself runs the new
  bytes. The lifted side cannot and reports `LM_S_UNSUPPORTED`;
- an `FS`-relative access outside the TEB page reaches whatever the child has
  next to its real TEB (foreign on the lifted side when it is within the high
  zone of `fs_base`); a write there is not undone;
- `popfd` that sets `AC` makes later unaligned accesses raise an alignment
  exception (`LM_X_OTHER`).

The reference CPU is the host CPU. Undefined-flag behaviour and the results of
approximate instructions are therefore the host's; `manifest.json` records the
CPU brand string. On a hybrid CPU the core classes are not identical: on the
development machine (Raptor Lake) an access that wraps past `0xffffffff` is
reported at its first byte on a performance core, as the model has it, and at
address 0 or as a general-protection fault on an efficiency core. `ref_dbg`
therefore restricts itself and the child to the most capable core class among
the processors it may use; the lifted runner has to run on the same class.

`ref_dbg` instances are independent, so several can run at once. Build with
`python scripts/lift/build_ref.py` (output in `generated/lifted/ref/`); test
with `python scripts/lift/selftest_ref.py` (hand-encoded snippets checked
against an independent Python port of the model, then a few thousand functions
of the game image when it is present). Two reference runs of the same job
agree on every line except where a wall-clock timeout or a child's own memory
in the low zone is involved; the self-test checks exactly that.

## Lifted side

Each function becomes `void lifted_<entry>(lift_ctx *c)`: a dispatch `switch`
on the guest instruction address with one label per instruction, so direct
jumps are `goto` and indirect transfers re-enter the dispatch. Requirements:

- set `c->eip` before each instruction (fault reporting, coverage, steps);
- probe every memory access of an instruction before changing any state, so a
  fault leaves the pre-instruction state;
- compute documented flags exactly; where the manual says undefined, follow
  the host CPU (the differential test decides);
- x87 instructions run through generated leaf thunks (`<bytes with the memory
  operand rewritten to [rcx]>; ret`) against the live host x87 state, which is
  the guest x87 state for the duration of a trial;
- SIMD instructions run through generated thunks that load guest `XMM0..7`
  from the context, execute the original instruction with its memory operand
  rewritten to `[r8]` and any general register loaded into the same-numbered
  host register, then store the registers (and returned flags or general
  register) back. Thunks are leaf code in an executable section and keep `rsp`
  unchanged; host faults inside a thunk are caught and reported as the guest
  fault at `c->eip`;
- VEX-encoded instructions run through thunks of the same kind that first
  join guest `YMM0..7` from the context's `XMM` and upper-half arrays and
  split them again afterwards, and execute `vzeroupper` before the host's own
  SSE code runs again. The instruction is re-encoded with a three-byte VEX
  prefix and its memory operand at `[r8]`. Only the encoding 32-bit code
  normally has is taken: the prefix bits that would name a register above 7 on
  the host (which a 32-bit CPU ignores) must be clear, and there is no
  operand-size, repeat or lock prefix in front. The runner ends with an error
  before the first trial when a batch has such a thunk, or a function
  `LM_F_YMM`, and the host lacks AVX2 or a system that keeps YMM state;
- `fnstenv`, `fnsave`, `fldenv` and `frstor` run as x87 leaf thunks. In a
  function with `LM_F_X87_ENV` the generated code reports every x87
  instruction that is not a control instruction to the runtime
  (`lift_x87_track`), which keeps the guest's FIP, FOP and FDP: the host's own
  are host addresses. It writes them over the host's in a stored image and
  takes them from a loaded one. Whether an instruction left an unmasked
  exception pending is read from the status word afterwards: every instruction
  that counts raises a pending exception instead of executing, so a summary
  bit that is set after one was set by it;
- guest pages are host allocations aligned to 4096 so alignment-sensitive
  instructions fault exactly when they would natively;
- when a trial ends, check whether a changed byte lies in the function's own
  body; such a trial is `LM_S_UNSUPPORTED`.

The runtime builds without `/guard:cf` (thunks are called through data
pointers) and is not part of the handwritten test graph. Test with
`python scripts/lift/selftest_lift.py`. Its stages: `flags` runs every integer
flag helper against the real instruction on the host CPU; `vectors` lifts and
runs 6,000 random register-only instructions, and every SETcc, CMOVcc and Jcc
under every combination of the flags it can read (1,536 more), against the
same bytes executed on the host; `synthetic` runs hand-encoded snippets against
expected terminals, registers, memory, events, coverage and step counts;
`real` lifts the whole inventory and builds and runs a sample of it when the
game image is present.

## Driver and ledger

`python scripts/lift/driver.py run` selects functions (`--all`, `--index`,
`--addr`, `--list`, `--entries`, `--smallest`, `--stride`; the union of what
is given), splits them into batches of 400 (`--batch-size`) and verifies the
batches in a pool of 24 worker processes (`--workers`). One batch
(`scripts/lift/batch_verify.py`):

1. lifts its functions, writes the job file with 16 fast trials per function
   (`meta.seed_for(address, 0..15)`, `--seeds`) and builds the runner;
2. runs `ref_dbg` on the job file, then the runner, with the reference's
   environment file, on the trials the reference finished with `LM_S_OK` (the
   others are excluded whatever the lifted side would report);
3. compares the result lines: a trial is *comparable* when both statuses are
   `LM_S_OK` and *matched* when terminal kind, `a`, `b`, digest and steps are
   all equal;
4. re-runs in step mode every seed of a function with fewer than 8 comparable
   fast trials (budget 4000, `--step-budget`) and every fast trial that did
   not match (budget 100000, `--confirm-budget`);
5. finds and confirms extra trials for the verified functions that are not
   reached in full (see "Extra trials");
6. writes `result.json` with one row per function, including the result lines
   of every mismatching trial.

Functions that come out of this with fewer than 8 comparable trials go through
a second round: the same steps with 64 seeds (`--retry-seeds`;
`meta.seed_for(address, 0..63)`, so the first 16 are the trials already run).
Nothing else changes: the function is verified when at least 8 of those trials
are comparable and every comparable one matches. The round exists for
functions most of whose trials are excluded, for example because they fault at
an address where the reference child has memory of its own.

A batch lives in `generated/lifted/batches/<key>/`. The key hashes the sources
of both sides, the lifter and `batch_verify.py`, the columns of the contract
tables this tier reads (`address`, `body_ranges`, `sha256`, `callee_pop_bytes`,
`return_type`; the others change with every handwritten layer), the mapped
image, the trial parameters and the batch's function list; a finished
batch is skipped until one of them changes. `driver.py clean` removes the
directories of other tool versions. Where two results cover a function, the
second round's replaces the first round's and a newer one an older one, except
that a mismatch is never replaced.

Function status:

- `unsupported`: an instruction of the body was not translated (`note` names
  the mnemonics). Trials still run and are counted;
- `mismatch`: a comparable trial, first or extra, differs and its step-mode
  re-run did not clear it;
- `verified`: at least 8 comparable trials and all of them match. `mode` is
  `fast` when the fast trials carry the claim and `step` when the step-mode
  retry does; a step trial that ends at its budget verifies only the steps it
  ran;
- `uncomparable`: fewer than 8 comparable trials in both modes, in the second
  round too (`note` gives the exclusion counts);
- `untested`: no batch result for the current tools.

`driver.py ledger` merges the batch results of the current tools into
`port/lifted/ledger_part1.tsv` and `ledger_part2.tsv` (every inventory row,
ascending by address, split where the contract tables are split):

```
address  bytes_sha256  lift_sha256  status  mode  trials  matched  insn_total  insn_covered  extra  insn_static  insn_covered_static  note
```

`bytes_sha256` is the contract row's hash and `lift_sha256` hashes the
generated C of the function. `trials` and `matched` count the comparable and
the matching first trials of `mode`; `insn_covered` counts the instructions
reached by matching trials, first and extra; `extra` is the number of extra
trials listed for the function (see "Extra trials"); `insn_static` and
`insn_covered_static` are the same counts over the instructions a static path
from the entry leads to (see "Static reachability"). `note` starts with `64 seeds` for a row of the second
round; an empty field is written as `-`. `port/lifted/manifest.json` records
the counts per status, the coverage histogram of verified functions, the
instruction totals (all instructions, those reached by matching trials of
verified functions, and the number of verified functions reached in full), the
model version, the trial parameters with
the number of functions per seed count, the reference CPU's brand string, the
Python, capstone and MSVC versions and the hash of every tool source.

Results are not bit-reproducible between runs: which fast trials the reference
times out depends on machine load, and which low-zone faults are comparable
depends on the reference child (see the environment file). Both only move
trials between comparable and excluded, so `trials`, `matched`,
`insn_covered` and, for a function near the limit of 8, the seed count can
differ from run to run; a trial that is comparable in two runs has the same
result in both.

`driver.py report` prints the same counts with throughput, exclusion totals
and the untranslated mnemonics ranked by the functions they block.
`driver.py mismatches` rebuilds the mismatching functions, traces the first
mismatching trial of each on both sides (in step mode, and in fast mode when
that is where it differed) and groups the functions by the instruction that
ran last before the traces part and the first field that differs.

`python scripts/lift/selftest_e2e.py` is the end-to-end test that needs no game
image: hand-encoded snippets for every kind of event, terminal and memory
record, every translated VEX-encoded form and the x87 environment instructions
(with operands that straddle a page and operands that fault) go through both
sides, and result lines and traces must be equal. Its
`overrides` suite has a snippet for every kind of input override and checks,
on the reference's trace, that the override produced what it must: a register
override that turns a faulting trial into a returning one, a memory override
that does the same, a dword across two pages that materialise in the opposite
order, overlapping dwords, an image page (and that the next trial sees the
image again), the stack, the three registers and the `ST(0)` parts of a call
stub, the registers of stubbed instructions, initial `XMM` and x87 values,
the flags, and the five kinds of refused memory override.
Its `search` stage runs the directed search on snippets no seed reaches in
full: it has to find overrides that reach every instruction, find the same
ones when it runs again, and the reference has to confirm every trial found.
Its last stage, `canary`, is the positive control of the comparison itself. It
runs `batch_verify.verify_batch`, without extra trials and directed search, on
a small synthetic image, and again with
the reference on a copy of that image in which five functions differ by one
byte from the bytes that were lifted. The first run must verify them. The
second must report exactly those five as mismatches: one through a register of
the terminal record, one through a register at a call event, one through a
byte of changed memory, one through the fault address, and one whose step-mode
re-run stops at its budget before the difference and so must clear nothing. A
function whose trials the lifted side gives up must be `uncomparable` in both
runs. Two more functions differ in something the record does not hold (a
status flag at a call, and memory that only a callee could read); they come
out `verified`, which pins the two model gaps described under "What the
differential test does not see".
`scripts/test_lift_driver.py` covers the comparison and status rules, the
choice of extra trials and the text forms of trials and overrides.

### Extra trials

The first 16 seeds reach under half of the instructions. After a batch's
functions have their status, every **verified** function that its matching
trials do not reach in full gets extra trials (`batch_verify.py`,
`explore`, `choose_trials`, `extra_stage`):

1. **Explore, lifted side only.** The seeds `seed_for(address, 16..16+4095)`
   (`--explore-seeds`, 4096) and the first seeds on which the reference ran
   out of time are run by the runner alone, in step mode with a budget of
   20000 steps (`--explore-budget`), which costs no reference time (measured
   on 60 functions with 1024 seeds each: of 61,440 trials 1,475 run into this
   budget; ten times the budget makes 3 more trials usable and takes 2.9 times
   as long). A trial
   is a candidate when it ends at a real terminal, not at the budget, and its
   call events, stubbed instructions and materialised pages together are at
   most 4000 (`EXTRA_COST_MAX`: each is a debugger round trip on the
   reference). For every distinct coverage bitmap the cheapest candidate is
   kept, then the one with the lowest seed index.
2. **Choose.** Greedy set cover: repeatedly the candidate that adds the most
   instructions to what is reached so far; among equals the cheapest, then the
   lowest seed index; at most 64 trials per function over all rounds
   (`--extra-max`).
3. **Confirm on the reference.** Exactly the chosen trials are run like first
   trials: `ref_dbg` in fast mode with a wall-clock limit of 2000 ms
   (`--extra-timeout-ms`), then the runner on the ones the reference finished,
   many trials per process. A chosen trial that does not match is re-run in
   step mode (budget 100000) and judged by the rule for first trials: it counts
   as matched when the stepped trial reaches a real terminal and matches;
   otherwise **the function is a mismatch**, whatever its first trials said.
   Nothing the exploration saw is used as a result: coverage comes from the
   runner's run of the confirmed trial.
4. Steps 2 and 3 repeat up to 3 times (`EXTRA_ROUNDS`) with the candidates not
   yet tried, which makes up for trials the reference excluded.

Only an extra trial that matched counts, and one is *used* when it adds an
instruction to what the trials before it reached. Extra trials never make a
function verified: the status rules above look at the first trials only. The
second round (64 seeds) explores the seeds after its own.

The exploration is deterministic; which chosen trials the reference times out
is not. The trials behind a ledger are therefore written down
(`port/lifted/trials_part1.tsv`, `trials_part2.tsv`, split like the ledger):

```
address  trials
```

one line per function with extra trials, ascending by address; `trials` is a
space-separated list in the order the trials were run. A trial reads
`<seed index>` or `<seed index>/<override>,<override>,...` with an override
written `<letter><a>[.<b>]=<v>` (hex, `.b` left out when 0), for example
`17/r6=30000400,m5ff00004=0,c1.2=5`. For a verified function the list is its
used extra trials; for a function an extra trial made a mismatch it also has
the mismatching ones. `driver.py run --replay` explores nothing and runs
exactly the listed trials after the first trials of each function, so the
coverage the ledger states can be checked from committed files; a replayed
batch has its own key, which includes the listed trials.
`driver.py trial <entry> <trial>...` runs named trials of one function on both
sides (`--lifted-only` for the runner alone, `--step <budget>` for step mode)
and prints result, coverage bitmap and cost of each.

The ledger's `extra` column is the number of trials listed for the function;
`trials` and `matched` keep counting the first trials only. The manifest has
`extra_trials` (functions, trials, and row count and hash of each trials
file), `instructions_covered_by_first_trials` and the parameters above.

Measured on the whole inventory with the tools of `dc5a782`, before the
directed search and the YMM / x87-environment model (16 workers, 1850 s wall, of which the
exploration is 21,150 of 29,217 process-seconds): 154,850,857 lifted-only
trials explored for the 37,800 verified functions their first trials do not
reach in full; 64,784 trials chosen and run on the
reference, 64,778 matched, 6 excluded (4 `ref_harness`, 2 `lift_foreign`),
none mismatched, none timed out, 1 matched only in step mode. The 64,778
matching ones are used by 29,689 functions (14,622 of them use one, 45 use
20 or more, 1 reached the limit of 64) and complete 13,064. Instructions reached by matching
trials of verified functions went from 2,964,656 (45.1%, first trials alone)
to 4,497,259 of 6,570,415 (68.4%), and the verified functions reached in full
from 43,471 to 56,535. A replay of 6,000 functions (`run --stride 6000
--replay`) gave every one of them the status and `insn_covered` of the
ledger; one function used one extra trial fewer, because a first trial the
reference had timed out in the ledger's run finished in the replay.

### Directed search

Seeds reach what random inputs reach. What is left behind a branch is most
often decided by a value no seed changes (a global, a field read through a
loaded pointer, a stack local, a call stub's result). For every verified
function that its first and extra trials still do not reach in full, and none
of whose extra trials mismatched, `batch_verify.directed_search` looks for
input overrides that go further (`scripts/lift/search.py`):

1. **Records.** The trials found so far (first the 16 seeds and the used
   extra trials) run again on the lifted side with exploration records
   (`runner --explore`; `lift_rt.h`, "exploration records"). A trial runs the
   same with and without them; the record lists the input cells it consumed
   (memory read before it was written, with the value read, and every stub
   result), for every conditional instruction and table jump how often it went
   each way and the operands of the instruction that last set the flags, and
   the registers when the trial ended.
2. **Plan.** `search.Planner` proposes trials that differ from a recorded one
   by one more override: a fresh arena pointer for the cell behind a faulting
   address (fault repair), a value that makes a one-sided comparison go the
   other way (branch flip), each case not reached of a table jump (switch), the
   other way at once for a branch a budget-bound trial took many times (loop),
   a divisor that divides (divide error). Which cell is behind a register is
   found by following the register back over straight-line code to the load,
   the call or the function entry that gave it its value; a cell of equal
   value is the fallback. Planning is deterministic: the same records give the
   same proposals in the same order.
3. **Run, lifted side only.** Up to 256 proposals per function and round
   (`SEARCH_ROUND_TRIALS`), at most 4096 per function over all rounds
   (`--search-trials`), in step mode with the exploration budget. A proposal
   that reaches an instruction nothing reached before is a gain; the best 8
   gains of a round (`SEARCH_WINNERS`, greedy cover as for extra trials) are
   the next round's parents. A proposal the reference could not be asked to
   confirm (not a real terminal, or over `EXTRA_COST_MAX`) can still be
   searched on from: the best 2 of those join the parents. At most 32 rounds
   (`--search-rounds`; 0 turns the search off).
4. **Confirm on the reference.** The gains go through the extra-trial stage
   (`extra_stage`, kind `directed`), at most 64 per function (`--search-max`),
   under the same rules: only a matching trial counts, and one that still
   differs after its step-mode re-run makes the function a mismatch.

The used directed trials are listed in the trials files after the function's
further seeds: they are the tokens with overrides, and `run --replay` runs the
two groups in that order. The manifest's `extra_trials` also counts the trials
with overrides and the functions that have one, and
`instructions_covered_without_directed_search` is the coverage before this
stage. A record the planner cannot read costs proposals, not a result
(`search_plan_errors` in a batch's `trials` counts).

Measured on the whole inventory, in the run behind the committed ledger
(2026-11-28, 24 workers; 24 batches spread over the inventory first, 221 s
wall, then the other 180 and the second round, 1,327 s wall; lifted-side
exploration 23,422 of 33,774 batch-seconds): all 81,280 functions verified,
0 mismatching. Instructions reached by matching trials of verified functions:
2,965,854 (45.1%) by the first trials alone, 4,497,854 (68.5%) with the
further seeds, 5,576,151 of 6,570,415 (84.9%) with the directed search;
functions reached in full: 43,471, 56,536 and 67,121. Further seeds: 64,787
run on the reference, 64,782 matched, 5 excluded (4 `ref_harness`, 1
`ref_timeout`), none mismatched. Directed search: 526,496 parent trials run
again with records, 1,096,826 proposals run on the lifted side, 0 planning
errors; 50,875 found trials run on the reference, 50,854 matched, 21 excluded
(18 `ref_harness`, 3 `lift_foreign`), none mismatched; they are used by
19,392 functions. The trials files list 115,636 trials of 36,034 functions,
50,854 of them with overrides. Of the 6,570,415 instructions 6,570,284 are
statically reachable (outside: 2 padding, 129 without a static path).

Trials from a longer search (2026-12-01). The 1,768 inventory functions a
battle run executed in part where no matching trial reached
(`live_verify.py live-gaps`, below) were run again with
`--search-rounds 64 --search-trials 16384 --search-max 1024
--explore-seeds 32768 --extra-max 256`, batches of their own: all verified,
none mismatching (5,102 further seeds and 4,889 directed trials run on the
reference; 21 excluded, 15 `ref_harness` and 6 `lift_foreign`). Their
matching trials reached 421,899 of the 651,113 instructions of those
functions; the ledger's rows had 403,996. More rounds and proposals alone
changed little: a pilot on the 24 largest gaps with only the first two
options reached 22,837 instructions against the ledger's 22,466; raising the
reference caps gave 23,362, and 32,768 explored seeds 24,225. The search
of a function ends when a round reaches nothing new or the planner proposes
nothing, here after at most 1,487 proposals, far from 16,384.
`scripts/lift/merge_trials.py` appends the trials such a run used to the
trials files (6,495 trials of 1,102 functions, and 66 of 2 functions from the
pilot), skipping any function that run did not verify, and the ledger is then
made as always: `driver.py run --all --replay` with the default parameters,
which the manifest's `trial_parameters` state, and `driver.py ledger`. The
result: 5,605,036 of 6,570,415 instructions (85.3%) reached, 67,215 functions
in full, 0 mismatching; 117,773 trials of 36,031 functions, 50,897 with
overrides. Five functions reach less than before (10107ca0 371 to 306,
1011c450 313 to 169, 1012b9e0 222 to 123, 10bb6a60 230 to 105, 116cef80 276
to 269): the old rows were in step mode, because fewer than 8 first trials
finished within the reference's 50 ms; in this replay 8 or 9 did, so no
step-mode round ran. Replaying them again with 8 and 4 workers gave the same.

### Static reachability

`insn_total` counts every instruction of the body ranges, including padding
and table data decoded as instructions. `scripts/lift/flow.py` gives each
instruction its static successors (fall-through, direct jumps and conditional
branches inside the body, the instruction after every call, a direct call's
target inside the body, and the cases of jump tables recovered from the
image), and `static_reach` marks what a path of such edges leads to from the
entry. That set is the second denominator: ledger columns `insn_static` (its
size) and `insn_covered_static` (those of it that matching trials reach), and
the manifest's `static_reachability` (totals, the coverage histogram of
verified functions over it, and the instructions outside it by class:
`padding`, `table data`, `no static path`). `flow.py` is part of the batch
key; `frontier.py` and the directed search use the same graph.

### Coverage frontier

`python scripts/lift/frontier.py [--probe] [--first-trials]` reads the batch
results of the current tools and puts every instruction that matching trials
of a verified function do not reach into one class:

- **excluded**: a trial reached it, but the trial was excluded (by reason).
  The reference does not say where a trial it gave up had been, so `--probe`
  runs those trials on the lifted side alone, in step mode;
- **frontier**: no trial reached it and it is the static successor of an
  instruction that was reached. The class says what stopped the trials there:
  a conditional branch one side of which was never taken (split by loop
  entry or back edge, loop exit, and other branches, and by where the
  condition's value comes from), a jump table target never selected, a fault
  at the instruction before it (by the faulting address: null or small
  integer, float pattern, below the image, between image and arena, above the
  arena, upper half; and by where the pointer came from), an exception, a
  call into the body that does not come back, a step budget;
- **behind**: reachable from frontier instructions only through other
  unreached instructions; counted for the class of the nearest one;
- **detached**: no static path from the entry (padding, table data decoded as
  instructions, code only exception tables lead to).

Where a value comes from is found by a backward scan over straight-line code
(call stub result, field loaded through a pointer and where that pointer came
from, stack slot, global, register argument, x87/SSE comparison, constant);
it is a classification for planning, not a proof. `--first-trials` leaves the
extra trials out, which is the measurement before them. The tool feeds nothing
into the ledger and is not part of the batch key.

Measured on the run behind the ledger of `dc5a782`, before the directed
search, and not run again since (`--probe`; unreached instructions of
verified functions, frontier classes with what lies behind them):

| Class | First trials alone | With extra trials |
| --- | ---: | ---: |
| conditional branch, one side never taken | 1,447,342 | 825,324 |
| fault: null or small integer | 1,030,504 | 499,373 |
| conditional loop entry or back edge | 480,233 | 508,844 |
| excluded: reference timeout | 199,543 | 26,030 |
| fault: upper half (unshaped value) | 172,985 | 56,418 |
| conditional loop exit | 64,197 | 44,271 |
| switch target never selected | 55,401 | 35,416 |
| fault: below the image | 41,649 | 21,525 |
| fault: above the arena (unshaped value) | 40,156 | 11,793 |
| fault: float pattern | 27,346 | 8,123 |
| fault: image to arena gap | 19,735 | 11,032 |
| exception: divide error | 13,016 | 17,992 |
| excluded: lifted foreign address | 7,841 | 15 |
| call into the body does not come back | 2,264 | 1,277 |
| fault: general protection (alignment) | 1,810 | 4,478 |
| detached: no static path from the entry | 456 | 123 |
| excluded: reference harness | 256 | 256 |
| excluded: lifted budget | 158 | 0 |
| detached: padding | 3 | 2 |
| all, in functions not reached in full | 3,604,895 in 37,800 | 2,072,292 in 24,736 |

A class can grow: an instruction moves to the class of the frontier it is now
behind. Of what is left, the deciding value is most often a global (406,229
instructions, 19.6%; a conditional branch on one 173,552, a null or small
pointer loaded from one 170,211), which no seed changes because image data is
the same in every trial; then a field read through a loaded pointer
(282,243), a stack local (258,785) and a call stub's result or a field of it
(255,819). Those are what input overrides are for.

## Live build

The ledger verifies the C this tier generates for the inventory, compiled
`/Od` and linked with `lift_rt.c`. `scripts/lift/build_live.py` links more
than that into `lifted.dll`:

| Code | Functions | What differs from the verified C |
| --- | ---: | --- |
| inventory, cold (`core/batch*.c`) | 80,090 | nothing: the same lifter and flags; `live_rt.c` replaces `lift_leave`, `lift_stub_insn` and the page-validity rules of `lift_rt.c` (`lm_access_fault`, `lm_env_access_fault`) |
| inventory with atomic forms (`core/atomic.tsv`), cold | 442 | lifted again under `live_ops.atomic()`: LOCK-prefixed instructions and XCHG with memory call `live_lock_*` (in `live_rt.c`), and calls to the four `live_ops.INLINE_LEAFS` are replaced by C. VEX-encoded and x87-environment instructions keep the trial tier's forms (`LM_F_YMM`, `LM_F_X87_ENV`) |
| hot (`hot_functions.tsv`) | 937 (926 inventory, 33 of them in `atomic.tsv` and 3 the native stand-ins' fallbacks; 11 extra, 1 of them in `atomic.tsv`); 537 of them the battle-phase rows `scripts/lift/hot_list.py` chose, 144 from `battle_profile.tsv`, 213 from `battle_profile_hot.tsv` and 180 from `battle_profile_hot2.tsv` | lifted under `atomic()` and `fast_sse()` (common SSE forms as `live_sse.h` intrinsics instead of thunks) and compiled `/O2` against `port/lifted_live/fast_inc/lift_rt.h` |
| extra (`extra_functions.tsv`) | 11,827 | not in the inventory, so not in the ledger; lifted under `atomic()` |
| leave by return (every `core/*.c`) | all of the above | the text is the one each row names; its compile gets `/FIlive_only.h` (`build_live.LIVE_ONLY_CFLAGS`, not a ledger's flags), so a function leaves by returning to `run()` instead of calling `lift_leave`; the atomic forms of the native stand-ins' functions keep `lift_leave`, called as `(lift_leave)(c)` |
| native stand-ins (`live_ops.NATIVE`) | 3 | hand-written C, checked by `check_native.py` against the original bytes and the lifted functions, and admitted by `verify_native.py` (`port/native/admitted.json`: the lifted functions' ledger rows, both harnesses on randomised calls and on calls recorded from the Pydna replay, its 388 ticks identical off and on); `1156a650` and `1018ce70` are on unless live.exe is given `--native 0`, which hands every call to the lifted function; `1156d710` is admitted but off unless live.exe is given `--native-on 1156d710` (`live_main.c` `g_native_default_off`, `b03b7c2`) |

`scripts/lift/live_verify.py` tests the extra and the hot functions with the
same harness and rules as the ledger:

- `extra` verifies every row of `extra_functions.tsv` like an inventory
  function (16 seeds, the 64-seed second round, extra trials, directed
  search). `verify_batch` finds them through a function index the worker
  installs, the way the canary runs on its synthetic inventory. Callee stack
  bytes come from the inventory as for any other function; an extra's own
  `pop_bytes` is 0 (`live_extra.load_extra`), which only matters to its
  callers.
- `hot` builds the hot functions the way `build_live.compile_core` builds
  `core/live_hot_NN.c`: lifted with `live_ops.fast_sse()`, compiled with
  `LIVE_GEN_CFLAGS`, `fast_inc` ahead of the runtime and `live_sse.h`
  included after `lift_rt.h`, and linked with the tier's own runner and
  `lift_rt.c`. Each function runs the trials its `/Od` row stands on: its
  seeds (16, or 64 for a second-round row) and the trials the trials files
  list for it. Nothing is explored: `fast_inc`'s inline paths do not report to
  the exploration hooks, and the point is the same trials in the other build.
  A hot function whose live form has `atomic()` forms is checked without them,
  as the trial tier lifts those instructions (`form` `no-atomic`). The
  `live_lock_*` helpers take the operand as one host range, which only the
  live build's contiguous guest memory gives, and an inlined leaf call is no
  call event, which the trial model stubs. `live_verify.live_form`
  reproduces `build_live.write_extra`; on the build of this ledger its text
  equals `core/live_hot_NN.c` for all 400 functions.
- `ledger` writes `port/lifted/live_extra_ledger.tsv` (the ledger's columns
  plus `body_ranges`, `found_by` and `live_form`: `same` when the live build's
  `atomic()` lifting gives the verified C, `atomic` when it does not, `hot`),
  `live_extra_trials.tsv` (like `trials_part*.tsv`), `live_hot_ledger.tsv`
  (`form`; `live_sha256` of the live form; `checked_sha256` of the C that ran;
  `ledger_insn_covered`, what the `/Od` row reaches) and `live_manifest.json`.
  The inventory ledger and its manifest are left alone, so their hashes and
  the README row do not move. Batches are kept in
  `generated/lifted/live_batches/`, keyed by the tier's tool hash, the body
  ranges of their functions and, for `hot`, the hashes of
  `fast_inc/lift_rt.h`, `live_sse.h`, `live_ops.py` and `LIVE_GEN_CFLAGS`.
  `scripts/test_lift_live_ledger.py` (in `gate.py`'s ledger step) fails when
  the extra table, the hot list or one of those files changed without a new
  run.

Results of 2026-11-28, on the tools of the ledger above:

- `extra`: all 11,827 extra functions verified (3 in the 64-seed round), none
  mismatching or uncomparable; 189,005 comparable first trials, all matching.
  Their matching trials reach 250,714 of 269,317 instructions (93.1%), 11,436
  functions in full, with 5,904 further trials of 3,225 functions (3,906 of
  them directed). The live build's `atomic()` lifting changes the C of 148 of
  them (`live_form` `atomic`; 134 found by relocation, 14 by call); 2 are hot.
- `hot`: all 400 hot functions verified in their `/O2` form, none mismatching:
  6,225 comparable first trials, all matching; 65,927 of 85,224 instructions
  reached, 204 functions in full. 350 are checked in exactly the form the live
  build compiles, 50 without their atomic forms (48 call an inlined leaf, 7
  have LOCK-prefixed instructions, 5 both). 399 reach exactly what their `/Od`
  row reaches. The other, `0x1158e490`, reaches 165 instructions instead of
  150: one of its first trials was excluded in the ledger's run (15
  comparable) and comparable here, and a replay of its `/Od` form
  (`driver.py run --entries 1158e490 --replay`) now reaches 165 too.

Results of 2026-12-01, with the 144 battle-phase rows (`hot_list.py --share 0.001`: cold functions holding at
least 0.1% of the main thread's or all threads' lifted cycles in ticks 276-387 of the profiled Pydna replay):

- `hot`: all 544 verified in their `/O2` form, none mismatching: 8,490 comparable first trials, all matching;
  94,533 of 123,887 instructions reached, 284 functions in full; 493 checked in exactly the live form, 51
  without their atomic forms (of the new rows 143 and 1, `0x11442750`). The new rows: 2,264 trials, 28,606 of
  38,663 instructions, 80 in full. 543 reach what their `/Od` row reaches; the other is still `0x1158e490`.
  One earlier row, `0x11630120`, has 11 comparable trials where the run above had 10.
- `extra` was run again only so that `ledger` had its batches: all 11,827 verified again, none with another
  status, but 253 rows came out with another count of comparable first trials (for example `0x1000a8f0` 15, not
  16; 188,743 in all, not 189,005), 3 of them also with other further trials (3 lines of `live_extra_trials.tsv`).
  The table did not change, so the committed extra ledger and the `extra` part of `live_manifest.json` are kept
  from the run above.

Results of 2026-12-01, with the 213 second-round rows (`hot_list.py --profile
port/lifted_live/battle_profile_hot.tsv --share 0.0005 --extra`: the same window of the profiled replay on the build
with the first 144 rows; 206 inventory and 7 extra functions, holding 16.9% of the main thread's lifted cycles there):

- `hot`: all 757 verified in their `/O2` form, none mismatching: 11,792 comparable first trials, all matching;
  126,163 of 160,006 instructions reached, 410 functions in full; 688 exact, 69 without their atomic forms. The new
  rows: 3,307 trials, 31,630 of 36,119 instructions, 126 in full, 195 exact and 18 without atomic forms. 756 reach
  what their `/Od` row reaches (not `0x1158e490`). Four earlier rows came out with other trial counts, all still
  verified: `0x112ce6b0` 8 comparable trials by fast comparison where the run above had 16 by single-stepping,
  `0x1147c6a0` 12 (11), `0x1153b5a0` and `0x115f28a0` 16 (15). The batches are cut by address, 25 functions each,
  so with more rows a function shares its batch with other functions; whether that is why its count of comparable
  trials moved is not established.
- The 7 extra functions are now `hot` in `live_extra_ledger.tsv` (`10464a90`, `10471be0`, `104eb320`, `104eec50`,
  `11464630`, `11596c20` were `same`, `114c90b0` `atomic`); every other column of that ledger and of
  `live_extra_trials.tsv` is kept from the 2026-11-28 run, for the reason above (`ledger` took the extra batches
  of the first-round run again).

Results of 2026-12-01, the integration of the two lanes above (the 757 rows of the hot list with the trials of the
longer search and the `live_ops.py` of "Directed search", which lifts VEX and x87-environment instructions as the
trial tier does):

- `hot`, all 757 run again in 31 batches (6 min 7 s, 16 workers): all verified in their `/O2` form, none
  mismatching: 11,789 comparable first trials, all matching; 131,673 of 160,006 instructions reached, 432 functions
  in full; 688 exact, 69 without their atomic forms. 756 reach what their `/Od` row reaches (not `0x1158e490`).
  The `live_sha256` of the 357 battle-phase rows is the one the run above wrote. Against that run, 47 of them reach
  more instructions with the new trials (62,807 of 74,782, 218 in full; 60,236 before) and one has one comparable
  trial fewer; of the 400 earlier rows, `0x1153b5a0` and `0x115f28a0` have 15 comparable trials (16 in the last
  run of each lane, 15 in the 2026-11-28 ledger and in the 544-row run). Why the count moves between runs is not
  established.
- `ledger` took the extra batches of the run of "Directed search": `live_extra_ledger.tsv` and
  `live_extra_trials.tsv` came out byte for byte as that run's with the 7 `hot` forms above.

Results of 2026-12-02, with the 180 third-round rows (`hot_list.py --profile
port/lifted_live/battle_profile_hot2.tsv --share 0.0005 --extra`: ticks 280-387 of the profiled replay on the build
with the 757 rows above; 178 inventory and 2 extra functions, 27,087 instructions, holding 15.2% of the main thread's
lifted cycles there and 5.8% of all threads'):

- `hot`, all 937 in 39 batches (5 min 3 s, 16 workers): all verified in their `/O2` form, none mismatching: 14,650
  comparable first trials, all matching; 155,393 of 187,093 instructions reached, 577 functions in full; 862 exact,
  75 without their atomic forms. 936 reach what their `/Od` row reaches (not `0x1158e490`). The new rows: 2,860
  trials, 23,720 of 27,087 instructions, 145 in full, 174 exact and 6 without atomic forms, all reaching what their
  `/Od` row reaches; `0x115bbbe0` runs 64 seeds, as its ledger row did. Three earlier rows came out with other
  counts of comparable trials, still verified: `0x113725c0` 12 (13 in the run above), `0x1153b5a0` and
  `0x115f28a0` 16 (15).
- `ledger` took the extra batches the lane was seeded with: in `live_extra_ledger.tsv` only the live form of the 2
  extra functions changed (`104e4e10` and `1114a300`, `same` before, now `hot`); `live_extra_trials.tsv` is
  unchanged.

### What a profiled run executes

`live_verify.py coverage` weighs every function by the processor time a
profiled run spent in it (`profile_live.py`; helpers it calls included) and
puts it in one class by what tests the code that ran. By default it reads
`port/lifted_live/startup_profile.tsv`, the per-function sums of the newest
profile: main's build of 2026-11-28 11:56 from start-up to the game's
"TIME TO FIRST FRAME" (303 s under the profiler). 1,362 lifted functions were
sampled; lifted code took 46.5% of the processor time (its own instructions
37.1%, helpers 9.4%), the runner and its shims 52.2%. Shares of the lifted
time:

| Class | Inventory ledger only | With the live ledgers |
| --- | ---: | ---: |
| cold, the verified C, reached in full | 12.10% (753) | 12.16% (767) |
| cold, the verified C, reached in part | 11.48% (291) | 11.52% (293) |
| hot, the `/O2` form verified | - | 56.50% (236) |
| hot, the `/O2` form verified without its atomic forms | - | 19.72% (46) |
| hot, only the `/Od` form verified | 74.66% (281) | - |
| cold with atomic forms, only the trial form verified | 0.10% (19) | 0.11% (20) |
| no differential trials (extra functions) | 1.65% (18) | - |

So before this, the code that ran had itself matched the reference for 23.6%
of the lifted time (11.0% of all processor time): the hot functions alone take
76.2%, and none of them had run in the form the live build compiles. With the
live ledgers it is 80.2% (37.3% of all processor time), and 99.9% when the 46
hot functions checked without their atomic forms count. In both columns a
function counts as a whole: the share in functions whose trials reach every
instruction is 12.1% before and 31.6% after. Which of a function's
instructions a live run executes is not recorded (the runner keeps a reached
byte per instruction but prints only the total), so a finer measure needs a
new profile. The profile covers start-up only: battle loading, where the two
native stand-ins and the battle-load rows of `hot_functions.tsv` run, is not
in it. The `steps` column of `hot_functions.tsv` comes from a `--profile-top`
run whose total the file does not keep, so it gives no share.

Not covered by either ledger: the atomic forms themselves (`live_lock_*` in
`live_rt.c` and the four `INLINE_LEAFS` snippets of `live_ops.py`),
`live_rt.c`'s replacements of `lift_leave`, `lift_stub_insn` and the two
page-validity rules, and the runner's dispatch between functions.
`scripts/lift/check_live_rt.py` (gate step live-rt) holds all but the dispatch
to what they stand in for, outside the ledgers: `live_lock_*` against the
host's LOCK instructions, `lift_leave`, `lift_stub_insn`, `live_access_fault`
and `live_env_access_fault`, and each `INLINE_LEAFS` snippet against its lifted
callee (not under `--quick`); mutants of `live_rt.c` must each be caught. The
dispatch stays uncovered.

Until 2026-12-01 the live build had forms of its own for the VEX-encoded
instructions (`live_v*`, AVX2 intrinsics on a YMM image) and for FNSTENV and
FLDENV (`live_x87_*`) in 8 inventory functions; they are gone, and those
functions run the C the ledger verified. Two things the trial form needed in
the live build: `lift_mptr_env` checks an environment image with
`lm_env_access_fault`, whose page rule is the trial model's (image, arena
`0x20000000`-`0x60000000`, TEB page), so the live build replaces it as it does
`lm_access_fault` (`live_env_access_fault`: the runner's pages, the image's
last byte checked first). Without that, the first menu run stopped at the
FNSTENV at `0x116b89e7` with its image on the stack at `0x6fffc854`.

`lift_leave` goes back to the dispatch loop through `live_jump`, a thunk that
loads the registers the jump buffer holds and jumps, where the CRT's `longjmp`
also reloads the MXCSR and the x87 control word setjmp saved and runs FNCLEX.
The x87 status word (exception flags, condition codes, TOP) now stays the
guest's across a transfer, as on the processor. The guest reads it there: the
C runtime's math exits jump from the acos, asin and log10 cores (`0x116a0c88`,
`0x116a0d98`, `0x116b8348`) to `0x116b327b`, which, when the saved control word
is not `0x27f` and masks the precision exception, reads FNSTSW at `0x116b328c`
and calls `0x116b3187` with EAX 8 when the precision flag is set
(`0x116b3294`). In the battle run of 2026-12-01 (built with `longjmp`)
`0x116b3285` and `0x116b328c` ran and `0x116b3294` never did; in a menu run
with `live_jump` (180 frames) all three ran 128 times. What the original does
there is not measured. `check_live_rt.py` tests five status words across
`lift_leave` (an inexact FDIV's precision flag, C0, C3, TOP 7, C0 with TOP 6)
and the registers where it lands against a jump buffer filled by hand, with
the CRT's `longjmp` as the control; a `lift_leave` built on `longjmp` fails it.

Since 2026-12-02 a generated function does not call `lift_leave` at all: every
one leaves at one place, `leave: lift_leave(c); goto dispatch;` (`lifter.py`),
and `port/lifted_live/live_only.h`, forced into each core object's compile
after `lift_rt.h`, defines `lift_leave(c)` as `return`. `run()` then goes on
at `c->eip`, as it did where `live_jump` landed; the guest state is the same,
since neither reloads the MXCSR or the x87 control word or clears the x87
status word. The generated text, the ledgers' flags and what `live_verify.py`
compiles do not change; `live_deps.py` records `live_only.h` as a header of
every core object. A native stand-in (`port/native/live_native.c`) still
expects the atomic form it hands a call to never to return, so `build_live.py`
writes those two forms' leave as `(lift_leave)(c)`, which the macro does not
take. `lift_leave` itself stays for the stand-ins, the shims that transfer
(`RaiseException`, `RtlUnwind`) and the levels of `guest_call`, and the
`LIVE_JMP_STOP` paths keep the CRT's `longjmp`; the `MxCsr` and `FpCsr` such a
`longjmp` reloads are no longer refreshed at every transfer, which `guest_fault`
does not depend on (it loads the guest's x87 state and MXCSR from `c->fx`).
In ticks 280-387 of the profiled Pydna replay before it (`battle_profile_hot2.tsv`),
`lift_leave` and its jump took 0.7% of the main thread's processor time.

What a live run executed that no trial reached: `live.exe --cov-out <file>`
(build_live.py's runs write `generated/lifted/live/live_cov.txt`) writes the
run's coverage bitmaps in the trial runner's bit order, and
`live_verify.py live-gaps` holds them against the bitmaps of the ledgers'
winning trials (replayed: `driver.py run --list ... --replay`,
`live_verify.py extra --replay --list ...`, `live_verify.py hot`) by module and
cause, into `generated/lifted/live_gaps.{tsv,json}`.

The battle run of 2026-12-01 (`--stop-after 1018583f+10`) executed 1,500,698
distinct instructions in 28,269 functions. Against the ledgers of that day,
142,794 of them (9.5%, in 1,787 functions) were reached by no matching trial,
725 ran in a live-only form. With the trials of the longer search (see
"Directed search"), the VEX and x87-environment instructions in the ledger's
form (above) and the hot functions checked again on the new trials (68,866 of their 85,224 instructions reached, 65,927 before):
124,708 (8.3%, in 1,559 functions), no function more than before, and 711
live-only. Of what is left, 43.9% lies behind a fault on a null or small
pointer (30.1% such a pointer from a stack local), 23.4% behind a conditional
branch and 18.7% behind a loop.

    python scripts/lift/live_verify.py extra && python scripts/lift/live_verify.py hot
    python scripts/lift/live_verify.py ledger
    python scripts/lift/live_verify.py coverage
    python scripts/lift/live_verify.py coverage --samples generated/lifted/live_profile/samples.tsv --write-profile --note "run: ..."

#### What a live-state capture would need (not built)

A trial's memory is the image, the arena `0x20000000`-`0x60000000` (the seed's
fill and `m` overrides; the stack below `0x5ff00000`) and the TEB page; any
other address faults on both sides (`lm_valid_page`). A live run's data is
mostly elsewhere: the process heap at `0x60000000`-`0x6f000000`
(`live_main.c`, `HEAP_LO`/`HEAP_HI`), the main thread's stack below
`0x70000000`, the TEB, PEB and TLS array at `0x7fff0000`-`0x7fff4fff`, and
VirtualAlloc blocks anywhere in `0x10000`-`0xfffe0000` (the menu run of
2026-12-01 ended with 29,469 heap blocks, 31.6 MB live, and 1,143 MiB of guest
memory committed). So a trial cannot start from what the live run had at a
function's entry, and the directed search reaches only what seed values and
dword overrides can steer to. Starting trials from captured live state would
take:

- **The capture**: at an entry the gap list names (a `--log-at` probe), the
  thread's registers, flags and x87/SSE state, and the guest pages the
  function then reads. Those pages are known only after a run: a lifted-only
  pass against the frozen memory gives them (`page_in` already traces each
  page it materialises).
- **A model change**: captured pages have to be valid and materialise from the
  capture rather than the seed's fill. That is a new input kind in
  `lift_model.h`, `lift_rt.c`, `ref_child.c` and `ref_dbg.c`, all tool
  sources: a new `LM_MODEL_VERSION`, a new tool hash and a full re-run of the
  ledger. Moving the captured data into the arena instead would mean rewriting
  every pointer in it without knowing which dwords are pointers.
- **The reference side**: the 32-bit child must map the pages at the same
  addresses. The heap and stack ranges are ordinary 32-bit user addresses; the
  TEB, PEB and TLS pages at `0x7fff0000` lie in the no-access block below
  2 GiB that no 32-bit process can map (`HOLE_LO`/`HOLE_HI`), so they would
  have to come in through the model's own TEB page; blocks above 2 GiB need a
  large-address-aware child.
- **Calls**: callees stay stubs. A captured trial follows the live path only
  until the first call whose result matters; the live results of the callees
  could become `c` overrides, but what a callee writes to memory has no
  override kind.
- **Threads**: a capture is one moment of memory that other guest threads
  write too (31 worker threads ran and ended in that menu run); a trial is
  single-threaded.
- **Storage**: the pages per captured trial, beside `trials_part*.tsv`, and a
  token that names the capture, since a token is now a seed and overrides.

### The original's records (the baseline)

The rungs from VFS to the menu are compared by records of the original 32-bit
game watched from outside (`milestones.py`, `compare_rungs.py`). The original
is one build only: the 2023 build the port is made from, in
`X:\decompilation\Total War Rome II`: `Rome2.exe` (TimeDateStamp `0x6480e753`)
SHA-256 `332de1aac9303ce71dbee82fe2f8fcb9d2f82766ebd2e6943db6fe9dac30519d`
with `empire.retail.dll` (`0x6480e696`) SHA-256
`d0d9805f41b69f2e5e9a54fbe07c327f18e311e76116e219512ad328bde43528`.
The Steam install (`C:\Program Files (x86)\Steam\steamapps\common\Total War
Rome II`) is another build under the same file names and is never started or
compared.

Every watcher writes a provenance beside its records (`scripts/lift/provenance.py`):
the images it saw alive, their SHA-256, PE TimeDateStamps, the DLL beside
them, bitness, start time and compatibility layer, and the SHA-256 of each
record it vouches for. A comparison says "not compared:" for an original record
with no provenance, one whose provenance names no program, one of any other
build or under the Steam folder, an original record whose provenance says it is
of a launch other than one to the main menu (the `launch` block
`run_original.py` adds: a `battle` or `replay` launch), a lifted record whose
`live.exe` or `lifted.dll` is not the checkout's `generated/lifted/live` one,
and any record changed since its provenance was written. A provenance with no
`launch` block (a watcher run by hand, or the first `run_original.py` run,
`20261130_210657`, a run to the menu) says nothing of the launch and is
compared as before. Different compatibility layers on the two sides are said
after the result. `scripts/lift/milestones.py` writes these results, with the
SHA-256 of each record read and the builds the provenances name, to
`port/lifted_live/verify_rungs.json` (its form: `verify_rungs.schema.json`)
whenever it writes the ladder. `scripts/lift/watch_lifted.py` makes the lifted
side's records in one slot (the Direct3D, file and window watchers, the profile's
logs), next to the original's, and keeps each run's under
`generated/lifted/d3d_watch/runs/<stamp>/records`: only the records a provenance
written in that run vouches for, and it exits 1 naming each record the run did
not write; `docs/live_import_policy.md` is the ledger of live.exe's answers
that differ from the original's (`scripts/test_live_import_policy.py` holds it
to the shim table).

`scripts/lift/run_original.py menu` makes the original's records. It refuses any
build but the pinned one, takes the live-run slot, exports
`HKCU\Software\The Creative Assembly` before and after, lists the owner's
profile and the game folder before and after, arms `watch_game.py wait --out`
and `watch_rungs.py`'s window and OutputDebugString recorders, starts
`Rome2.exe -sptest` from its folder (profile folder `Rome2_autotest`, which must
not exist before the run and is moved to the run's folder after it), closes it
with WM_CLOSE 30 s after the first-frame banner (taskkill /T after that, and
for a dialog, which is never answered), and copies `mods.log.txt` and
`gfx.log.txt`. Before the launch it copies the owner's profile files of at most
1 MiB (preferences and logs, not the saves) to the run's folder. It looks at the
registry and the owner's profile again 150 s (`--settle-seconds`, no less)
after the game ended: on the first launch NVIDIA App's NvBackend, which looks
at the process list once a minute, logged the game's exit 42 s after it, and
the owner's `scripts\preferences.script.txt` was rewritten in the same second,
26 s after the launcher's first look. Each look's whole list is kept
(`runs\<stamp>\owner_profile_{before,after,settled}.json`), the latest also as
`owner_profile_last_look.json`, and the next pre-flight compares the profile
with it, so a change after a run's last look is still caught. Any registry
change to a key the Steam install shares, any change to the owner's profile
(also one the owner made, for example by playing the Steam game), a dialog or a
second `Rome2.exe` is a blocker, and no later launch starts while
`run_original.blocked` exists; a `menu` refused for a profile change adds it to
that file and takes the profile as it is then as the last look, so a person's
removal of the file is what accepts the change. The file is written when a
launch begins ("NOT COMPLETE") and again with the first look's blockers before
the list after the run becomes the last look and `Rome2_autotest` is moved
away; it is taken away only when the second look found nothing. So a launcher
ended on the way (a closed console, a shell's time limit: a run to the menu
takes about 200 s) leaves a stop, not a pass. `--check` prints the checks and
starts nothing.

The records are kept in one folder outside the repository that every checkout
reads, `X:\Sandbox\aeterna-k\records` (each run's own folder under `runs\`).
It is `run_original.py`'s default `--records`, and the stop file and the last
look are always kept and looked for there, whatever `--records` names (a stop
file in the `--records` folder also stops a launch):

    python scripts/lift/run_original.py menu --reg-backup X:\Sandbox\aeterna-k\reg_backup
    python scripts/lift/compare_rungs.py --records X:\Sandbox\aeterna-k\records
    python scripts/lift/gate.py --records X:\Sandbox\aeterna-k\records

The run conditions are part of the baseline and are not yet the same on both
sides. Neither side uses the owner's profile: every launcher of `live.exe`
(`build_live.py`, `battle_ticks.py`, `compare_orig.py`, `profile_live.py`)
passes `--profile`, the runner answers `SHGetFolderPathW` for `CSIDL_APPDATA`
(and the local, common and documents folders) with that folder and
`GetTempPathW` with it too, and it stops when the game opens a file for
writing, or creates, deletes or moves one, outside it, unless
`--allow-writes 1` is given (`live_main.c`: the `SHGetFolderPathW` shim and
`write_allowed`). So `build_live.py` runs read and write
`generated\lifted\live\profile\The Creative Assembly\Rome2`, whose contents
come from earlier lifted runs (`battle_ticks.py` runs on a copy of that
folder, to which it adds its own `scripts\user.script.txt`). What differs is
the profile folder's name and contents, and the argument: `live.exe` gives the
game the command line `"<game folder>\Rome2.exe"` with no `-sptest`
(`live_main.c`, unless `--mirror` gives one), so the lifted run uses `Rome2`
under its `--profile` folder, while the original runs with `-sptest` on an
empty `Rome2_autotest` (the game's defaults, no mod packs). `empire.retail.dll`
names `"-sptest"` in one place: `0x101016c0` pushes it at `0x10101835`
(operand `0x10101836`), looks for it in `GetCommandLineA()`, and when it is
there replaces the folder's last `\` with `_autotest\`; that branch does
nothing else, and `Rome2.exe` does not name the string. Records of the two are
like for like only once both start from the same profile contents; until then
a difference in `mods.log.txt`, `gfx.log.txt`, the windows or the log may come
from the profile.

The top level of the records folder holds the records of the last run to the
menu: the reference `compare_rungs.py`, `gate.py` and `milestones.py` compare
with `--records`. A run to the menu's records
are also copied to `runs\<stamp>\records`, and
`scripts/lift/rung_noise.py <runs\A\records> <runs\B\records>` compares two runs
of the same build as the rungs compare them, classing each difference (order
only, thread numbering or assignment, a repeated line's count, content): the
noise floor below which an original-against-lifted difference says nothing of
the lifting. It refuses two runs whose provenances name different launches
(mode, arguments, switches, replay), and two folders whose provenances name the
same process (one run's records twice). `run_original.py manifest` (and every launch) rewrites
`MANIFEST.tsv` in the records folder: each file's SHA-256, run, build and the
run's conditions.

`run_original.py replay --replay <file> --ticks N` (and `battle --ticks N`)
starts the original on a new `Rome2_autotest` holding only the switches
`battle_ticks.py run` gives a lifted run (`battle_ticks.switches`) and the
replay, ends it after the engine's `sync_logger_tick_<N-1>_replay.txt`, and
keeps the tick logs in `runs\<stamp>\ticks` with `ticks_provenance.json` (the
image and DLL, the switches, no preferences at the start). Its watchers write
their records (the Direct3D record, the file opens, the windows, the log,
`mods.log.txt`, `gfx.log.txt`, their provenances, the monitor's trace and log)
to `runs\<stamp>\records` only, so a battle or replay launch leaves the menu
reference at the top level as it was, and its provenances name the launch, so
its records are refused as that reference wherever they are put.
`battle_ticks.py run` writes the same tick provenance for the lifted side. `battle_ticks.py compare
<original ticks> <lifted ticks>` names tick 0, the engine's `replay_desync.txt`,
the conflict tick and both sides' conditions (replay SHA-256, switches, packs,
preferences at the start); a difference voids the comparison and one not
recorded leaves it not established. With `--record
port/lifted_live/verify_battle.json` it is the battle rung's check
(`milestones.battle_check`), which passes only for the pinned original against
this checkout's build. `battle_ticks.py phases <ticks>` prints the phase
timeline with the names the image's notifier `0x10222380` gives the
`MANAGER::set_battle_phase` values, and exits 0 only when the battle reached
Complete (C or D).

### Gameplay identity

`scripts/lift/battle_ticks.py` compares battles by the engine's own per-tick
fingerprint of the battle simulation (its module text has the details). A
sync logger (global `0x11f843f4`, entry `0x10c87f30`) sums a few entries every
tick: player and setup checksums at tick 0, the x/z position bits of every
squad from `SQUAD::update`, and `MANAGER::set_battle_phase`.
`DUMP_TICKLOGS <n>` writes tick k < n of it to
`logs\sync_logger_tick_<k>.txt` (`_replay.txt` when a replay plays), and
replay playback compares the recorded sum of every tick with the simulated
one, writing `logs\replay_desync.txt` at the first mismatch (`0x10306a90`; a
mismatch at tick 0 switches the check off without a report, `0x102d7dfc`).
Only squad positions and the phase feed the sum, so a difference in anything
else shows once it moves a squad.

`live.exe` gives `entry_point` an empty command line, so `battle_ticks.py run`
puts the switches in the run's fresh copy of the build's profile, as
`scripts\user.script.txt`: `constant_random_seed true` (battle seed `0x6394`
instead of `timeGetTime()`, `0x10caec30`), `DUMP_TICKLOGS N`,
`force_exit_after_battle true`, and `game_startup_mode battle <XML>` (by
default `script\py_pydna\py_battle.xml`, the Pydna historical battle) or, with
`--replay FILE`, `game_startup_mode replay det_input`; `--save-replay` adds
`ALWAYS_SAVE_BATTLE_REPLAY true`. Frames are not ticks (host clocks pace the
model), so two live runs with the same click can start the battle at
different ticks; a replay is what repeats one battle exactly.

    python scripts/lift/battle_ticks.py run <label> --ticks N [--battle XML | --replay FILE] [--click F:X,Y]
                                         [--input EVENTS] [--save-replay] [--native [0|1]] [--max-frames N] [--limit S]
    python scripts/lift/battle_ticks.py compare <dir A> <dir B> [--record PATH]
    python scripts/lift/battle_ticks.py phases <dir>

On record: nothing. No tick log is committed, `port/lifted_live/verify_battle.json`
does not exist, and the original's side has never been run:
`run_original.py replay` exists, but the original has not been launched since
its one run to the menu, because the stop note `run_original.blocked` stands.
Two lifted runs, or one side alone, never count for the battle rung
(`milestones.battle_check`).

## Mutation audit

`scripts/lift/mutation_audit.py` measures what these tests would notice by
breaking the tools on purpose. A mutant is one small semantic change to a tool
source, of the kind a wrong translation rule would be (not a crash):
`(file, exact old text, new text)`. There are 85: 38 in the lifter
(`ops/*.py` 36, `lifter.py` 1, `meta.py` 1), 42 in the runtime (`lift_rt.c`
38, `lift_rt.h` 4) and 5 in the comparison (`batch_verify.py`).
`mutation_audit.py list` prints them and checks that every old text occurs
exactly once.

`mutation_audit.py run` takes one mutant at a time: apply it, check that the
source still builds, run the layers, record, restore. The restore is in the
exit path of a context manager, a journal under `generated/lifted/mutation/`
lets the next start undo a mutant that a killed process left applied, and
after every mutant `git diff --quiet HEAD` over the tool sources must hold or
the run stops. Objects and bytecode built from a mutated source are removed on
both edges, and `driver.py clean` runs after every mutant.

| Layer | What runs |
| --- | --- |
| unit | `scripts/test_lift_driver.py` |
| gate | `scripts/test_lift_ledger.py`. It fails for every mutant, because the committed ledger names the source hashes. That detects a change, not an error, so it is recorded but never counted as a kill |
| flags, vectors, synthetic | the stages of `selftest_lift.py --no-real` |
| real | the `real` stage, only for a mutant the stages above and `selftest_e2e.py` let through (it has no expected values: two runs must agree and no trial may be a harness failure) |
| e2e | `selftest_e2e.py`: `events`, `core`, `fp`, `kinds`, `canary` |
| sample | `driver.py run --smallest 4000 --stride 3000 --workers 8`: 6,844 functions, all `verified` with the unmutated tools |
| targeted | when fewer than 40 sampled functions contain the mutated form: the same driver run over up to 400 functions of the whole inventory that contain it, and over the same list with the unmutated tools |

For every mutant the audit also determines which instructions carry the
mutated form. For a lifter mutant these are the instructions whose generated C
(with the bytes of the thunks it names) differs between the unmutated and the
mutated lifter, narrowed by a pattern where the change is wider than the
error. For a runtime mutant they are the instructions whose generated C
matches a pattern given with the mutant, usually the call of the changed
helper. With the coverage bitmaps of the unmutated run this gives, per mutant,
the functions that *contain* the form, those in which a matching trial
*executes* it, and those that *detect* the mutant (leave `verified`).

### Result

Measured on the tools of commit `1175b42`, 2026-11-25, reference CPU as in
`port/lifted/manifest.json`. "First pass" is the self-tests as they were
before the audit. Four mutants (`pushfd_if_clear`, `stub_fp_push_not_loaded`,
`simd_gpr_result_not_stored`, `x87_store_not_committed`) were re-anchored
afterwards on the text that the YMM, x87-environment and input-override
changes left around them; the change each makes is the same. On the merged
tools (the ledger of 2026-11-28) the self-test layers were run again
(`run --layers unit,lift,e2e`, 20 minutes): all 85 mutants fail at least one
self-test (`selftest_lift.py` 80, `selftest_e2e.py` 52,
`test_lift_driver.py` 2) and the gate trips for all 85. The driver layers
(`sample`, `targeted`) and the tables below were not run again.

| family | mutants | fail a self-test | with the added cases | noticed by a driver run | sample functions with the form that leave verified |
| --- | --- | --- | --- | --- | --- |
| operands | 6 | 6 | 6 | 6 | 979 / 1585 = 61.8% |
| memory | 1 | 1 | 1 | 0 | 0 / 6283 = 0.0% |
| extension | 4 | 4 | 4 | 4 | 78 / 283 = 27.6% |
| stack | 11 | 8 | 11 | 9 | 2393 / 5794 = 41.3% |
| call/stub | 8 | 7 | 8 | 8 | 7632 / 11862 = 64.3% |
| metadata | 1 | 1 | 1 | 0 | 0 / 1443 = 0.0% |
| control flow | 2 | 1 | 2 | 1 | 0 / 47 = 0.0% |
| arith/flags | 9 | 9 | 9 | 6 | 242 / 9805 = 2.5% |
| mul/div | 6 | 6 | 6 | 4 | 54 / 441 = 12.2% |
| shift/rotate | 7 | 7 | 7 | 5 | 55 / 459 = 12.0% |
| bit/exchange | 5 | 5 | 5 | 4 | 3 / 13 = 23.1% |
| condition | 6 | 4 | 6 | 5 | 153 / 669 = 22.9% |
| string | 6 | 3 | 6 | 5 | 5 / 66 = 7.6% |
| x87/SSE thunk | 8 | 6 | 8 | 6 | 123 / 934 = 13.2% |
| comparison | 5 | 2 | 5 | 0 | - |
| all | 85 | 70 | 85 | 63 | 11717 / 39684 = 29.5% |

- First pass: 70 of 85 mutants fail at least one self-test (`unit` 2,
  `flags` 24, `vectors` 40, `synthetic` 35, `e2e:events` 13, `e2e:core` 28,
  `e2e:fp` 11, `e2e:kinds` 4; a mutant can fail several). The `real` stage ran
  for the 17 mutants that passed every other stage of both self-tests and
  failed for none of them. The gate tripped for all 85.
- Of the 80 mutants that change a translation, 63 are noticed by at least one
  function of the sample or of the targeted run. The 5 comparison mutants
  cannot be: a weaker comparison shows only as fewer mismatches.
- 55 mutants are caught by self-tests and driver, 15 by self-tests alone, 8 by
  the driver alone, and 7 by nothing.
- With the cases added by the audit (below), all 85 fail at least one
  self-test.

Of the sampled functions that contain a mutated form, how many detect the
mutant? Over the 69 mutants whose form occurs in a sampled function:

| Set | function-mutant pairs that contain the form | a matching trial executes it | detect | detect, of those that execute |
| --- | --- | --- | --- | --- |
| whole sample | 39,684 | 34,880 (87.9%) | 11,717 (29.5%) | 11,713 of 34,880 (33.6%) |
| stride part (3,000 functions) | 35,168 | 30,364 (86.3%) | 11,551 (32.8%) | 11,547 of 30,364 (38.0%) |
| targeted runs (34 mutants) | 6,737 | 3,782 (56.1%) | 1,570 (23.3%) | 1,569 of 3,782 (41.5%) |

Per mutant the detecting fraction of the sample has median 21.6% and mean
30.0%, and for 18 of the 69 mutants no sampled function detects it. The
fraction depends on what the error changes: a wrong address, stack slot or
call record is seen by most functions that execute it (operands 61.8%,
call/stub 64.3%), a wrong flag almost never (arith/flags 2.5%), because most
flag results are written again before anything reads them.

| mutant | family | self-tests that fail | with the added cases | sample: left verified / contain (execute) | stride part | targeted | image functions | verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ea_scale_as_shift | operands | vectors, synthetic, e2e:core | vectors, synthetic, e2e:core | 506 / 849 (672) | 503 / 846 (669) | - | 22197 | killed: self-tests and driver |
| ea_disp8_zero_extended | operands | vectors, synthetic, e2e:core | vectors, synthetic, e2e:core | 258 / 360 (270) | 257 / 359 (269) | - | 9918 | killed: self-tests and driver |
| ea_fs_base_dropped | operands | synthetic, e2e:events, e2e:kinds | synthetic, e2e:events, e2e:kinds | 93 / 103 (93) | 93 / 103 (93) | - | 2710 | killed: self-tests and driver |
| reg16_write_zero_extends | operands | flags, vectors, synthetic, e2e:core | flags, vectors, synthetic, e2e:core | 88 / 161 (130) | 83 / 156 (125) | - | 4122 | killed: self-tests and driver |
| reg8h_read_as_low | operands | vectors | vectors | 18 / 57 (22) | 18 / 57 (22) | - | 1584 | killed: self-tests and driver |
| reg8h_write_clears_upper | operands | vectors | vectors | 16 / 55 (22) | 16 / 55 (22) | - | 1503 | killed: self-tests and driver |
| fault_addr_first_byte | memory | synthetic, e2e:core, e2e:fp | synthetic, e2e:core, e2e:fp | 0 / 6283 (6283) | 0 / 2927 (2927) | - | 79487 | killed: self-tests only |
| movsx_as_movzx | extension | vectors | vectors | 9 / 21 (14) | 8 / 20 (13) | 99 / 400 (203) | 546 | killed: self-tests and driver |
| movzx_as_movsx | extension | vectors, synthetic, e2e:core | vectors, synthetic, e2e:core | 67 / 237 (133) | 66 / 236 (132) | - | 7140 | killed: self-tests and driver |
| cdq_as_zero | extension | vectors | vectors | 1 / 11 (6) | 1 / 11 (6) | 56 / 340 (178) | 340 | killed: self-tests and driver |
| cwde_as_zero_ext | extension | vectors | vectors | 1 / 14 (5) | 1 / 14 (5) | 60 / 330 (147) | 330 | killed: self-tests and driver |
| push_moves_esp_first | stack | synthetic, e2e:core | synthetic, e2e:core | 553 / 983 (754) | 553 / 983 (754) | - | 26840 | killed: self-tests and driver |
| push_fault_esp_moved | stack | synthetic, e2e:core | synthetic, e2e:core | 1 / 2546 (2496) | 1 / 2522 (2472) | - | 67761 | killed: self-tests and driver |
| push_imm8_zero_extended | stack | synthetic, e2e:core | synthetic, e2e:core | 40 / 58 (40) | 40 / 58 (40) | - | 1354 | killed: self-tests and driver |
| push_esp_new_value | stack | none | synthetic, e2e:core | 9 / 13 (9) | 9 / 13 (9) | 163 / 363 (163) | 363 | killed: driver only; now killed by synthetic, e2e:core |
| push_mem_esp_after_decrement | stack | none | synthetic, e2e:core | 443 / 598 (446) | 443 / 598 (446) | - | 16196 | killed: driver only; now killed by synthetic, e2e:core |
| pop_mem_addr_before_pop | stack | synthetic, e2e:core | synthetic, e2e:core | 0 / 0 (0) | 0 / 0 (0) | - | 0 | killed: self-tests only |
| ret_n_ignored | stack | synthetic, e2e:core | synthetic, e2e:core | 1315 / 1533 (1314) | 1232 / 1450 (1231) | - | 39201 | killed: self-tests and driver |
| leave_pops_from_esp | stack | synthetic, e2e:core | synthetic, e2e:core | 23 / 25 (23) | 23 / 25 (23) | 363 / 398 (365) | 551 | killed: self-tests and driver |
| pushfd_if_clear | stack | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 1 / 1 (1) | 1 / 1 (1) | 4 / 4 (4) | 4 | killed: self-tests and driver |
| lahf_bit1_clear | stack | vectors | vectors | 8 / 37 (14) | 8 / 37 (14) | 121 / 400 (201) | 1116 | killed: self-tests and driver |
| popfd_id_bit_fixed | stack | none | synthetic, e2e:core | 0 / 0 (0) | 0 / 0 (0) | - | 0 | SURVIVED; now killed by synthetic, e2e:core |
| stub_pop_bytes_ignored | call/stub | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 1161 / 1438 (1164) | 1147 / 1424 (1150) | - | 38483 | killed: self-tests and driver |
| stub_ecx_edx_swapped | call/stub | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds, e2e:canary | 2132 / 2431 (2192) | 2109 / 2408 (2169) | - | 64981 | killed: self-tests and driver |
| stub_counter_stuck | call/stub | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 1593 / 2431 (2192) | 1593 / 2408 (2169) | - | 64981 | killed: self-tests and driver |
| stub_fp_push_not_loaded | call/stub | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds | 59 / 99 (59) | 59 / 99 (59) | - | 2610 | killed: self-tests and driver |
| call_stack_words_shifted | call/stub | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds | synthetic, e2e:events, e2e:core, e2e:fp, e2e:kinds, e2e:canary | 2185 / 2431 (2192) | 2162 / 2408 (2169) | - | 64981 | killed: self-tests and driver |
| call_fx_not_captured | call/stub | synthetic, e2e:events, e2e:core, e2e:fp | synthetic, e2e:events, e2e:core, e2e:fp | 223 / 2431 (2192) | 223 / 2408 (2169) | - | 64981 | killed: self-tests and driver |
| call_target_read_after_push | call/stub | none | synthetic, e2e:core | 279 / 601 (381) | 278 / 600 (380) | - | 15164 | killed: driver only; now killed by synthetic, e2e:core |
| cpuid_ecx_not_written | call/stub | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 0 / 0 (0) | 0 / 0 (0) | 3 / 4 (3) | 4 | killed: self-tests and driver |
| meta_pop_bytes_zero | metadata | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 0 / 1443 (1443) | 0 / 1429 (1429) | - | 38638 | killed: self-tests only |
| fallthrough_goto_missing | control flow | none | synthetic, e2e:core | 0 / 0 (0) | 0 / 0 (0) | 1 / 1 (1) | 1 | killed: driver only; now killed by synthetic, e2e:core |
| jmp_indirect_no_dispatch | control flow | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 0 / 47 (26) | 0 / 47 (26) | - | 1167 | killed: self-tests only |
| adc_ignores_carry | arith/flags | flags, vectors | flags, vectors | 1 / 8 (3) | 1 / 8 (3) | 38 / 193 (117) | 193 | killed: self-tests and driver |
| sbb_ignores_borrow | arith/flags | flags, vectors | flags, vectors | 53 / 82 (58) | 52 / 81 (57) | - | 2094 | killed: self-tests and driver |
| inc_sets_cf | arith/flags | flags, vectors | flags, vectors | 0 / 621 (312) | 0 / 612 (303) | - | 15779 | killed: self-tests only |
| dec_sets_cf | arith/flags | flags, vectors | flags, vectors | 0 / 156 (79) | 0 / 152 (75) | - | 3788 | killed: self-tests only |
| neg_keeps_cf | arith/flags | flags, vectors | flags, vectors | 41 / 76 (49) | 40 / 75 (48) | - | 2122 | killed: self-tests and driver |
| add_af_cleared | arith/flags | flags, vectors | flags, vectors | 1 / 2114 (1832) | 1 / 2009 (1727) | - | 53787 | killed: self-tests and driver |
| parity_low_nibble | arith/flags | flags, vectors | flags, vectors | 10 / 2818 (2802) | 10 / 2434 (2418) | - | 65310 | killed: self-tests and driver |
| sub_of_as_add | arith/flags | flags, vectors | flags, vectors | 136 / 2156 (2115) | 132 / 1930 (1889) | - | 50944 | killed: self-tests and driver |
| logic_cf_not_cleared | arith/flags | flags, vectors | flags, vectors | 0 / 1774 (1583) | 0 / 1740 (1549) | - | 46892 | killed: self-tests only |
| imul3_uses_dst | mul/div | vectors | vectors | 46 / 73 (46) | 43 / 70 (43) | - | 2109 | killed: self-tests and driver |
| imul_flags_never_overflow | mul/div | flags, vectors | flags, vectors | 0 / 124 (75) | 0 / 121 (72) | - | 3504 | killed: self-tests only |
| mul32_edx_not_written | mul/div | flags, vectors | flags, vectors | 6 / 15 (6) | 6 / 15 (6) | 213 / 400 (222) | 536 | killed: self-tests and driver |
| div32_ignores_edx | mul/div | flags, vectors | flags, vectors | 1 / 113 (49) | 1 / 113 (49) | - | 2781 | killed: self-tests and driver |
| div32_zero_check_missing | mul/div | flags, vectors, synthetic, e2e:events, e2e:core | flags, vectors, synthetic, e2e:events, e2e:core | 1 / 113 (49), 1 of them uncomparable | 1 / 113 (49), 1 of them uncomparable | - | 2781 | killed: self-tests and driver |
| idiv32_negative_overflow_unchecked | mul/div | flags, vectors | flags, vectors | 0 / 3 (2) | 0 / 3 (2) | 0 / 89 (42) | 89 | killed: self-tests only |
| sar_as_shr | shift/rotate | flags, vectors | flags, vectors | 51 / 160 (63) | 51 / 160 (63) | - | 5017 | killed: self-tests and driver |
| shl_count_mask_63 | shift/rotate | flags, vectors | flags, vectors | 3 / 11 (8) | 3 / 11 (8) | 88 / 400 (231) | 523 | killed: self-tests and driver |
| shr_cf_off_by_one | shift/rotate | flags, vectors | flags, vectors | 1 / 283 (133) | 1 / 281 (131) | - | 7712 | killed: self-tests and driver |
| shr_zero_count_sets_flags | shift/rotate | flags, vectors | flags, vectors | 0 / 4 (2) | 0 / 4 (2) | 0 / 138 (95) | 138 | killed: self-tests only |
| rol_as_ror | shift/rotate | vectors | vectors | 0 / 0 (0) | 0 / 0 (0) | 12 / 27 (15) | 27 | killed: self-tests and driver |
| rol_cf_from_msb | shift/rotate | flags, vectors | flags, vectors | 0 / 0 (0) | 0 / 0 (0) | 0 / 27 (15) | 27 | killed: self-tests only |
| shld_fills_from_low_bits | shift/rotate | flags, vectors | flags, vectors | 0 / 1 (1) | 0 / 1 (1) | 11 / 25 (15) | 25 | killed: self-tests and driver |
| bt_mem_index_wraps | bit/exchange | synthetic, e2e:core | synthetic, e2e:core | 0 / 0 (0) | 0 / 0 (0) | 2 / 2 (2) | 2 | killed: self-tests and driver |
| bsr_zero_clears_dst | bit/exchange | flags, vectors | flags, vectors | 0 / 0 (0) | 0 / 0 (0) | 0 / 23 (14) | 23 | killed: self-tests only |
| xchg_one_sided | bit/exchange | vectors, synthetic, e2e:core | vectors, synthetic, e2e:core | 0 / 3 (0) | 0 / 3 (0) | 36 / 62 (39) | 62 | killed: self-tests and driver |
| xadd_src_gets_sum | bit/exchange | vectors, synthetic, e2e:core | vectors, synthetic, e2e:core | 3 / 10 (6) | 3 / 10 (6) | 74 / 191 (94) | 191 | killed: self-tests and driver |
| cmpxchg_no_acc_load | bit/exchange | vectors | vectors | 0 / 0 (0) | 0 / 0 (0) | 1 / 5 (3) | 5 | killed: self-tests and driver |
| jcc_ja_as_jae | condition | vectors | vectors | 12 / 131 (75) | 12 / 131 (75) | - | 3910 | killed: self-tests and driver |
| setcc_a_as_ae | condition | vectors | vectors | 5 / 17 (9) | 4 / 16 (8) | 43 / 400 (148) | 507 | killed: self-tests and driver |
| cmov_l_as_le | condition | none | vectors | 0 / 7 (3) | 0 / 7 (3) | 7 / 228 (112) | 228 | killed: driver only; now killed by vectors |
| cc_l_ignores_of | condition | flags, vectors | flags, vectors | 4 / 75 (39) | 4 / 74 (38) | - | 2150 | killed: self-tests and driver |
| cc_be_ignores_zf | condition | flags, vectors | flags, vectors | 132 / 421 (273) | 132 / 419 (271) | - | 10642 | killed: self-tests and driver |
| cmov_reads_when_taken | condition | none | synthetic, e2e:core | 0 / 18 (8) | 0 / 18 (8) | 0 / 400 (207) | 784 | SURVIVED; now killed by synthetic, e2e:core |
| movs_ignores_df | string | none | synthetic, e2e:core | 0 / 15 (12) | 0 / 15 (12) | 0 / 400 (236) | 428 | SURVIVED; now killed by synthetic, e2e:core |
| rep_movs_zero_count_runs | string | synthetic, e2e:core | synthetic, e2e:core | 0 / 15 (12) | 0 / 15 (12) | 4 / 400 (236) | 411 | killed: self-tests and driver |
| movs_fault_esi_advanced | string | none | synthetic, e2e:core | 3 / 15 (12) | 3 / 15 (12) | 74 / 400 (236) | 428 | killed: driver only; now killed by synthetic, e2e:core |
| string_opsize16_ignored | string | synthetic, e2e:core | synthetic, e2e:core | 2 / 3 (2) | 2 / 3 (2) | 48 / 71 (54) | 71 | killed: self-tests and driver |
| rep_iteration_not_a_step | string | synthetic, e2e:events, e2e:core | synthetic, e2e:events, e2e:core | 0 / 18 (13) | 0 / 18 (13) | 2 / 397 (221) | 529 | killed: self-tests and driver |
| cld_noop | string | none | synthetic, e2e:core | 0 / 0 (0) | 0 / 0 (0) | 1 / 7 (5) | 7 | killed: driver only; now killed by synthetic, e2e:core |
| comiss_flags_not_written | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 66 / 211 (80) | 66 / 211 (80) | - | 5500 | killed: self-tests and driver |
| fcompi_flags_not_written | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 1 / 3 (2) | 1 / 3 (2) | 33 / 63 (37) | 64 | killed: self-tests and driver |
| simd_gpr_result_not_stored | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 19 / 169 (64) | 18 / 168 (63) | - | 4507 | killed: self-tests and driver |
| sse_align_after_page_check | x87/SSE thunk | none | synthetic, e2e:fp | 1 / 76 (29) | 1 / 76 (29) | - | 1984 | killed: driver only; now killed by synthetic, e2e:fp |
| comisd_mem_size_16 | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 0 / 0 (0) | 0 / 0 (0) | 13 / 21 (15) | 21 | killed: self-tests and driver |
| fld_qword_probe_4 | x87/SSE thunk | none | synthetic, e2e:fp | 0 / 5 (5) | 0 / 4 (4) | 0 / 128 (106) | 129 | SURVIVED; now killed by synthetic, e2e:fp |
| x87_store_not_committed | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 0 / 416 (345) | 0 / 273 (202) | - | 7134 | killed: self-tests only |
| xmm7_not_written_back | x87/SSE thunk | synthetic, e2e:fp | synthetic, e2e:fp | 36 / 54 (36) | 36 / 54 (36) | - | 1332 | killed: self-tests and driver |
| compare_ignores_digest | comparison | unit | unit, e2e:canary | 0 / 6844 (6844) | 0 / 3000 (3000) | - | 81280 | killed: self-tests only |
| classify_excluded_as_matched | comparison | unit | unit, e2e:canary | 0 / 6844 (6844) | 0 / 3000 (3000) | - | 81280 | killed: self-tests only |
| step_compare_ref_with_ref | comparison | none | e2e:canary | 0 / 6844 (6844) | 0 / 3000 (3000) | - | 81280 | SURVIVED; now killed by e2e:canary |
| fast_compare_ref_with_ref | comparison | none | e2e:canary | 0 / 6844 (6844) | 0 / 3000 (3000) | - | 81280 | SURVIVED; now killed by e2e:canary |
| step_budget_end_not_recognised | comparison | none | e2e:canary | 0 / 6844 (6844) | 0 / 3000 (3000) | - | 81280 | SURVIVED; now killed by e2e:canary |

Columns: the stages that fail in the first pass and with the added cases;
`detect / contain (execute)` for the sample, its stride part and the targeted
run; the functions of the whole image that carry the form.

### What no self-test noticed, and what was added

Fifteen mutants passed every self-test in the first pass. Each is a missing
case, and each now has one; the new cases pass on the unmutated tools and
against the reference (`selftest_lift.py` 46,436 checks, `selftest_e2e.py`
2,274 checks, 0 failures).

- `push_esp_new_value`: no self-test pushed ESP; added core/push_esp_forms
- `push_mem_esp_after_decrement`: no self-test pushed an ESP-relative operand; added core/push_esp_forms
- `popfd_id_bit_fixed`: no self-test changed the ID flag; added core/flags_id_bit
- `call_target_read_after_push`: no self-test called through a memory operand that is ESP-relative or unreadable; added core/call_esp_slot
- `fallthrough_goto_missing`: every self-test function had one body range; added core/split_body and core/split_body_taken
- `cmov_l_as_le`: the random vectors met cmovl only in states where L and LE agree; added every condition code under every combination of the flags it reads (1536 vectors)
- `cmov_reads_when_taken`: needs a false condition and an unreadable source at once, which no trial of the driver produced; added core/fault_cmov_not_taken
- `movs_ignores_df`: no self-test ran movs with DF set, and DF is clear at every entry (three functions of the image set it); added core/rep_movs_down and core/strings_down
- `movs_fault_esi_advanced`: no self-test made the store of a movs fault; added core/rep_movs_store_fault
- `cld_noop`: no self-test ran cld with DF set; added core/strings_down
- `sse_align_after_page_check`: no self-test had an operand both misaligned and unmapped; added fp/sse_misaligned_unmapped
- `fld_qword_probe_4`: no self-test loaded an x87 operand that starts on a valid page and ends on an invalid one, and no trial of the driver did; added fp/x87_load_fault
- `step_compare_ref_with_ref`: nothing ran verify_batch on a wrong translation, and a weaker comparison shows in a driver run only as fewer mismatches; added the canary stage of selftest_e2e.py
- `fast_compare_ref_with_ref`: as step_compare_ref_with_ref; added the canary stage of selftest_e2e.py
- `step_budget_end_not_recognised`: as step_compare_ref_with_ref; added canary/long

Eight of the fifteen were noticed by the driver (in 1 to 443 functions).
Seven were noticed by nothing:

- `cmov_reads_when_taken`, `fld_qword_probe_4`, `movs_ignores_df`: the error
  needs a machine state that the trials' inputs did not produce in any of the
  400 targeted functions (a false condition with an unreadable source; an
  operand that starts on a valid page and ends on an invalid one; a `movs`
  with DF set, where DF is clear at every entry and three functions of the
  image set it).
- `popfd_id_bit_fixed`: the image has no `popfd`, so the helper is reachable
  only from a self-test.
- `step_compare_ref_with_ref`, `fast_compare_ref_with_ref`,
  `step_budget_end_not_recognised`: `verify_batch` had unit tests for
  `compare` and `classify` but nothing ran it on a wrong translation.

### What the differential test does not see

The mutants that only self-tests catch show where a `verified` status says
less than it seems to. None of this is changed here; the first three items
are recommendations.

1. **Trials the lifted side gives up.** A trial the reference finished and
   the lifted side ended with `LM_S_UNSUPPORTED`, `LM_S_HARNESS`,
   `LM_S_BUDGET` or `LM_S_FOREIGN` is excluded, and the function keeps its
   status on the other trials. A wrong translation that ends in a give-up is
   therefore invisible as long as 8 trials avoid it.
   `jmp_indirect_no_dispatch` makes the lifted code unable to follow any jump
   table: of the 47 sampled functions with a jump-table jump (26 execute it)
   all 47 stay `verified`, while 98 trials turn into `lift_unsupported`.
   `div32_zero_check_missing` lets the runner crash on a zero divisor: 121
   trials turn into `lift_harness`, and of the 113 sampled functions with a
   `div r/m32` (49 execute it) 112 stay `verified` and one becomes
   `uncomparable`; none is a mismatch. The unmutated run of the sample has no
   `lift_unsupported` and no `lift_harness` trial, 157 `lift_foreign` trials
   in 78 functions and 2 `lift_budget` trials in 2 functions. A later run
   that leaves the translation alone (`step_budget_end_not_recognised`)
   differs from it by 2 given-up trials, one of them `lift_unsupported`; the
   reference timed out on 51 fewer trials in that run.
   Recommended: a lifted-side `LM_S_HARNESS` on a trial the reference
   finished counts as a mismatch. A lifted-side `LM_S_UNSUPPORTED` in a
   function whose instructions were all translated counts as a mismatch
   unless the trial changed the body or a step-mode re-run of the reference
   shows the next instruction address is not an instruction start. Trials
   given up for `LM_S_FOREIGN` or `LM_S_BUDGET` are confirmed by a step-mode
   run of both sides up to the last step the lifted side completed, and the
   ledger counts them per function. At the measured rates (no `lift_harness`
   trial and at most one `lift_unsupported` trial among 109,568 fast trials)
   the first two rules cost next to nothing on the unmutated tools.
2. **Status flags at a function boundary** (model). The digest holds DF only,
   and `EFLAGS` starts as `LM_EFLAGS_INIT` in every trial.
   `mutation_audit.py boundary-flags` finds 23 functions that read a status
   flag before writing it (ZF 23, CF 4, AF, PF and SF 1 each), entered by 74
   direct calls and jumps in 50 functions, and 13 callees after whose return
   a status flag is read, at 45 of 549,932 direct call sites. A wrong flag
   left at such a call or return is in no record (`canary/unseen_flags`), and
   the 23 functions only ever run with every status flag clear. This can
   hide an error in up to 86 functions. Recommended: hash the six status
   flags in call events whose target is one of the 23, and in the terminal
   record of the 13, named in the job description; start those 23 with status
   flags taken from the seed.
3. **Memory at a call event** (model). Memory enters the digest once, when
   the trial ends. A value stored before a call and replaced after it could
   be read by the callee only (`canary/unseen_store`).
   `mutation_audit.py overwritten-stores` counts such stores in address
   order, with the operand's registers unwritten and the operand unread in
   between: 4,276 stores in 2,829 functions (3.5% of the inventory); 2,423 of
   those functions have one outside the stack frame (3,310 stores through a
   register, 265 to an absolute address). Recommended: add the changed-memory
   record, or a hash of it, to every call event; if a scan of the dirty pages
   per call is too slow in the reference, hash the bytes the argument words
   and ECX point to.
4. **The job description is common to both sides.** `meta_pop_bytes_zero`
   changes the call lines of 38,638 functions; 1,443 sampled functions have
   such a line and none detects the change, because the reference and the
   runner read callee stack bytes and float returns from the same job file.
   Errors of `meta.py` are caught by the self-tests' hand-written
   expectations only.
5. **States the trials do not reach.** A fault address that differs only for
   an access straddling the end of a valid page (`fault_addr_first_byte`: 0 of
   6,283 functions), an x87 store that straddles a page
   (`x87_store_not_committed`: 0 of 416), `bsr` of zero (0 of 23), a shift by
   a zero count in CL (0 of 138), a negative `idiv` overflow (0 of 89). And
   flags that nothing reads before they are written again: `inc_sets_cf` (0
   of 621), `dec_sets_cf` (0 of 156), `logic_cf_not_cleared` (0 of 1,774),
   `imul_flags_never_overflow` (0 of 124); in those functions the mutant is
   equivalent to the correct rule. For both groups the `flags`, `vectors` and
   `synthetic` stages are the only layer that tells the difference.
6. **Instructions no matching trial executes.** In 12.1% of the sampled
   function-mutant pairs, and in 43.9% of the targeted ones, the form is never
   executed by a matching trial. The ledger's `insn_covered` says so per
   function.

Reproduce:

```
python scripts/lift/mutation_audit.py baseline
python scripts/lift/mutation_audit.py run                                           # every layer: about 2 hours
python scripts/lift/mutation_audit.py run --layers unit,lift,e2e --results after.json   # self-tests only: 11 minutes
python scripts/lift/mutation_audit.py report --after after.json
```

Results are kept in `generated/lifted/mutation/` (`results.json`,
`matrix.md`, `summary.json`). When a translation rule or a runtime helper
changes, run the self-test layers of the audit and add a mutant for the new
rule: a mutant that no self-test kills is a missing case.
