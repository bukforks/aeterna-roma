# Total War: ROME II — 32→64-bit Decompilation Project

[![Tests](https://github.com/ctclostio/aeterna-roma/actions/workflows/ci.yml/badge.svg)](https://github.com/ctclostio/aeterna-roma/actions/workflows/ci.yml)
[![Status page](https://github.com/ctclostio/aeterna-roma/actions/workflows/status-page.yml/badge.svg)](https://ctclostio.github.io/aeterna-roma/)
[![License: Unlicense](https://img.shields.io/badge/license-Unlicense-blue.svg)](LICENSE)

Long-horizon effort to decompile Total War: Rome II (2013) so the game can be
recompiled as a native 64-bit executable. This remains a work in progress: the
whole engine is decompiled and exported, but only small, test-only slices are
reconstructed and nothing is playable yet.

<a href="https://ctclostio.github.io/aeterna-roma/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://ctclostio.github.io/aeterna-roma/status-dark.svg">
    <img alt="Decompilation status: completion axes, pinned functions and test gates" src="https://ctclostio.github.io/aeterna-roma/status-light.svg">
  </picture>
</a>

## Status

The [status page](https://ctclostio.github.io/aeterna-roma/) and the card above
are rebuilt from this repository on every push to `main`
(`scripts/gen_status_site.py`). They read the table and open-work list below,
the latest verification counts in [progress.md](progress.md), the pinned counts
in `port/recovered_types/contracts.json` and its Git history, the lifted-tier
ledger in `port/lifted/`, and the next milestone in
`docs/x64_next_milestone_candidates.md`. Update those sources and
the page follows.

These are separate completion axes and must not be blended into one percentage:

| Axis | Current state | What it means |
| --- | ---: | --- |
| Canonical decompiler export | 81,280 / 81,280 (100%) | Every indexed function has canonical output, and the former non-indexed gaps are closed: all 1,973 named `.text` addresses and all 20 startup registrar handlers now have functions and decompilations. The corpus grew from 63,326 to 81,280 functions (+17,954). See `docs/code_recovery_wave.md`. |
| Function identification | 81,280 / 81,280 (100.0%) | Unique canonical functions named across Wave 1 (`work/funcid_*.tsv`) and Wave 2 (`work/funcid_w2_*.tsv`: hubs `49/49`, `t0` `382/382`, `t1` `173/173`, `t2` `80/80`, `t3` `42/42`, `t4` `64/64`). |
| Indirect-call resolution | 59,079 / 59,079 (100.0%) | All sites classified via whole-program cross-function type propagation and sound multi-slot/arity CHA closure (33,987 [57.53%] statically narrowed: 7,700 high, 26,287 medium; 25,092 low sound CHA closure; 0 unresolved); 9,639 vtables / 123,569 slots / 3,698 families inventoried and 3,961 target sets deduplicated. See `work/indirect_call_summary_after.md`. |
| Decompiler-warning triage | 9,856 / 9,856 (100.0%) | All warnings across 6,765 functions classified (`0` untriaged): 9,724 benign/dispatch/symbol/dead-code/artifact (`1,698` virtual + `450` IAT + `10` reg + `4` callback tail calls, `6` `readonly_write` SSE `.rdata` aliases), `73` stack-frame `spacebase` + `2` clean-exported `restart_limit` for port verification, and `57` switch-table warnings resolved via `47` PE `.reloc`-verified jump tables across all `16` switch functions (`21` addressed + `26` selector-normalization). See `work/decomp_defects_triage_summary_after.md` and `work/switch_tables_recovered_after.tsv`. |
| Whole-binary ABI & type contracts | 81,280 / 81,280 (100.0%) | PE-verified static contract pinning across all 81,280 canonical functions (+31 curated non-index slots), 9,639 vtables, 181 MSVC RTTI descriptors (`15` COLs), `95,747` member/ctor field entries across `6,281` vtables, and `11,299` static globals (`port/recovered_types/contracts.json` stays separate for handwritten C17 native semantics; see the next row). See `work/binary_contracts/summary.md`. |
| Handwritten type recovery | Layer 86 · Partition 13 in progress | Bounded C17 reconstruction in `port/recovered_types/` pins 2,210 functions, 1,250 globals, 90 vtables and 1,747 instruction witnesses against the original image, across eleven sealed partitions, Layers 84-85 of Partition 12 and Layer 86 of Partition 13 (`3,219` cumulative REA records) and 143 native CTest suites. Layer 86 adds 51 libcurl handle-duplication, getinfo, recv, cookie-jar, share-option, multi-init, formpost-chain and connection-cache routines with the OpenSSL close thunks and the CRT `fgets`, `fread`, `_strtoi64` and `_ltod3` helpers behind them (6 DLL exports; `0x10f10380..0x116c7fcf`), keeping 0 open direct CALL edges and 1 remaining non-proc CRT tail jump edge (`0x11695e3c`). All of it is test-only with injected effects. See [progress.md](progress.md) and `docs/vfs_recovery.md`. |
| Lifted C differential tests | 5,576,151 / 6,570,415 instructions (84.9%) | Generated tier, counted apart from the handwritten one: 81,280 of 81,280 functions are translated instruction by instruction into C (`scripts/lift/`) and match the original machine code, run natively in a debugged child process, on every comparable deterministic trial (1,278,904 trials, at least 8 per function). The axis counts the instructions those matching trials reach; 67,121 functions are reached in full and the rest are pinned only on the paths taken. Callees are stubbed, so each function is checked in isolation, at raw offsets with no named types. See `docs/lifted_tier.md` and `port/lifted/manifest.json`. |
| Live x64 run milestones | 2 / 9 rungs (22.2%) | The lifted tier run as a real x64 process (`port/lifted_live/`), on a ladder of its own: DLL init → entry_point → VFS → adapter enumeration → device → window → first Present → menu → battle. A rung counts when the run reaches it and a comparison with the original 32-bit game passes there. Compared: DLL init, entry_point. Reached by the last run without a comparison yet: VFS, adapter enumeration, device, window, first Present, menu. Next rung: battle. See `port/lifted_live/milestones.json` and `scripts/lift/milestones.py`. |
| Latest admitted x64 milestone | 150 / 150 decision-and-caller bytes (100%) | The `entry_point` entry decision: the frozen selector, conditional registration-data interval, and two caller/continuation windows compose the admitted 400-byte nonempty ordinary-domain parent in a standalone test-only route. |
| Playable/game-equivalent reconstruction | <1% (planning estimate) | No recovered launcher-facing startup, main loop, renderer, campaign, battle, UI, audio, networking, or save system is integrated. |

Completed work is recorded in [progress.md](progress.md): analysis milestones,
x64 port milestones, and the type-recovery layers.

## Open work

- **Live execution:** the lifted tier runs as one real x64 process
  (`port/lifted_live/live.exe`): 93,107 lifted functions (11,827 of them listed
  in `extra_functions.tsv` beyond the canonical index), the guest in the low
  4 GiB at its own addresses, guest threads as host threads, guest SEH
  (`RaiseException`, `RtlUnwind`), real file mapping, Direct3D 11 through
  `d3d11_bridge.c` and DirectSound 8 through `audio_bridge.c` (the lifted
  Wwise plays sound; XAudio2 stays refused because it calls the guest back on
  its own threads); 379 of 615 static imports have a shim. It renders the main
  menu (the game's own "TIME TO FIRST FRAME" line, about 135-190 s, with the
  400 hottest functions of `hot_functions.tsv` compiled `/O2`), and with scripted clicks (`--input`)
  it starts the prologue, loads "The Siege of Capua" and plays the battle's
  opening cutscene. `entry_point` is compared from inside
  (`compare_orig.py --entry`: both runs to the call of `0x100ed3c0`, 61,263
  import calls identical, 0 dwords unexplained; `port/lifted_live/verify_entry.json`),
  and the game's window has its title ("Total War: ROME 2" in a
  `watch_rungs.py --windows` record of the run). Open: the battle rung, which
  counts when the conflict phase starts (the probe at `0x1018583f` of
  `port/lifted_live/probes.tsv`; the deployment probe `0x101857d0` is only
  informative) and which no recorded run has reached (`milestones.py` reads
  only `last_run.txt`, so a battle started by `battle_ticks.py` does not move
  it); comparisons with the original game for rungs 3-8 (the three Direct3D
  rungs and the VFS rung wait on records of the original from
  `scripts/lift/watch_game.py`, the VFS, window and menu rungs on records from
  `scripts/lift/watch_rungs.py`; `scripts/lift/compare_rungs.py` says what each
  compares). Explained, not defects: the DLL-init comparison's 19
  former differences (FLS slots, heap and handle values, clocks, the TLS index
  and encoded pointers, counted as `environment_answer` and
  `encoded_pointer_pair`; 0 unexplained), and the game's `E_INVALIDARG` lines
  after the first frame (three in each recorded run to the menu, one from each
  of three call chains, returns `0x1140009a`, `0x11407837` and `0x1140596e`;
  six in some runs with scripted clicks, where the same three chains fail
  again after a click), a 1x1 dynamic texture with a full mip chain that the
  game itself asks for at `0x11400086` and that Direct3D 11 refuses on x86 as
  on x64.
- **Native-width migration:** the identity-mapped guest space, guest threads
  and guest SEH are in the runner. Not started: the native tier (`port/native/`,
  structure headers at original layout, adapters between native and lifted
  code, and an admission gate bit-exact against the lifted function), its
  pilot (CA string and VFS name-table functions, the hottest at start-up),
  upstream x64 libcurl and Lua bound at their API entries (the image's Lua is
  5.1 with `float` numbers, not stock 5.1.4; `docs/lua_binding_audit.md` finds
  it replaceable at its 70 entries), and engine
  data above 4 GiB, which needs gameplay reached first.
- **Next x64 milestone:** not yet frozen. The `entry_point` (`0x100edd70`)
  entry decision is admitted up to the hard stops `0x100edf41` and
  `0x100edf94`. Past them lie the installed tail, exception gap, common
  epilogue, `CoUninitialize`, and SEH restoration. See
  `docs/x64_next_milestone_candidates.md`.
- **Handwritten type recovery:** frozen by `CLAUDE.md`: no new layers,
  partitions or `*_ops` models in `port/recovered_types/` unless a request
  names the function or file. The last layer is Layer 86 of Partition 13
  (libcurl, which `CLAUDE.md` also excludes from hand reconstruction). Startup
  type recovery, resource loading (the rest of the XML object ABI) and unit
  cards (`0x10145c70`, `docs/x64_battle_unitcard_10145c70.md`) are paused with
  it.
- **Engine classes:** RTTI class recovery into headers, engine and FaceFX
  layouts, complete vtable bounds and callable method signatures, and general
  allocator and threading behaviour.
- **Identification:** identify engine modules (render, AI, battle, campaign,
  UI), refine recovered symbol names, and propagate symbols from exports and
  import thunks.
- **Startup audit re-admission:** `scripts/gen_startup_audit.py` still pins the
  63,326-function canonical index. Against the current 81,280-function local
  export its local-only tests fail (`initterm_e_int` finds 7 exact joins where
  1 is pinned). Re-pinning needs a reviewed admission, not a hash update.
- **Game integration:** the main loop and Direct3D 11 renderer run as lifted
  code (see Live execution). Still to reach and compare: battle play past the
  prologue cutscene, campaign, UI beyond the front end, audio, networking and
  the save system; then hot paths moved to native pointer width.
- **Post-validation rewrite:** After decompilation and validation are complete, the
  engine will be rewritten in Rust for memory safety, modern tooling, and long-term
  maintainability. See `docs/rust_rewrite_decision.md`.

## Target binary

| File (in `Total War Rome II/`) | Role | Arch | Size |
|---|---|---|---|
| `empire.retail.dll` | **The entire game engine** (loaded by the exe) | x86 PE32, base 0x10000000 | 28 MB |
| `Rome2.exe` | Thin launcher: WOW64 check, registry, spawns game process | x86 PE32 | 0.8 MB |
| `data/*.pack` | Game assets (proprietary pack format, not code) | — | many GB |

Everything that matters is in `empire.retail.dll`:

- Built with MSVC. The `.msvcjmc` section marks a debug-ish retail build with
  JMC metadata; RTTI is on, so class names are recoverable from vftables.
- Sections: `.text` (24 MB), `.rdata`, `.data`, `.msvcjmc`, `_RDATA`, `.rsrc`, `.reloc`.
- **522 named exports** = 463 FaceFX (`OC3Ent::*`), 56 libcurl, `entry_point`,
  and two mod-option exports. See the lossless contract in
  `docs/x64_export_contract.md`; the older PE text dump drops alias names.
- Imports (`pe_meta/empire.retail_imports.json`): D3D9 + D3D11 + OpenGL,
  Steam API, Bink video, OpenSSL (LIBEAY32/SSLEAY32), Twitch SDK, WinMM/DInput8.
- PE/DLL initialization entry RVA 0x16841D0; the launcher-facing `entry_point`
  is ordinal 520 at original VA 0x100EDD70 (RVA 0x0EDD70).

## Getting started

### Toolchain

These are the **minimum supported versions**. Anything older is not
reproducible against the pinned artifacts in `port/` and `generated/canonical/`.

| Component | Required | Verified in use | Notes |
|---|---|---|---|
| Ghidra | **12.1.3** | 12.1.3 | Vendored in-tree at `ghidra_12.1.3_PUBLIC/`. Do not mix with a system Ghidra; the export scripts depend on this layout. |
| JDK | **Eclipse Adoptium OpenJDK 25 LTS** | 25.0.4.1+101 | `C:\Program Files\Eclipse Adoptium\jdk-25.0.4.101-hotspot`. Ghidra 12.1.3 requires a JDK ≥ 21. |
| Python | **3.15** | 3.15.0 (`C:\Python315`) | Automation, static gates, provenance tests. CI also runs 3.14. |
| MSVC | **Visual Studio Build Tools 2026** | 18.10.12224.181 | x64-only. MSVC toolset 14.51.36231. `/Brepro` + `/WX` builds are hash-locked, so the exact toolset version affects committed hashes. |
| Windows SDK | **10.0.26100.0** | 10.0.26100.0 | Provides the Win32 headers the port targets use. |
| CMake | **4.3.1** | 4.3.1-msvc1 (VS-bundled) | The build scripts resolve CMake from the VS install, *not* from `PATH`. |
| Ninja | **1.13.2** | 1.13.2 | Also resolved from the VS install. |
| Git | **2.50+** | 2.55.0 | Version control and evidence provenance. |
| REA CLI | **6.4.0** | 6.4.0 | `rea` is globally installed via npm and drives the Ghidra provider. |

Project dir: `X:/decompilation`; Ghidra project: `workspace/TW2`.

There are **no third-party Python or Node dependencies**, so there is no
`requirements.txt` or `package.json`. Every module under `scripts/` uses only
the standard library plus sibling scripts. PE parsing in `scripts/pe_info.py`
is hand-rolled on `struct` on purpose: the export contract depends on exact
byte offsets. If a third-party import is ever added, pin its exact version,
because several static gates assert on generated output byte-for-byte. Node
24 is installed only to host the global `rea` npm shim.

`scripts/build_compile_island.bat` and `scripts/test_compile.bat` call bare
`python`. If `where python` lists `C:\Python314\` first, the shell inherited a
stale `PATH` from a long-lived process such as `explorer.exe`. Restart it (or
sign out and back in) and open a new terminal; do not edit `PATH`.

### Build and test

```bat
:: x64 bootstrap build + CTest (resolves CMake/Ninja from the VS install)
scripts\build_x64_bootstrap.bat

:: public source/fixture suite, as run in CI
py -3.15 scripts/run_public_tests.py

:: full Python gate suite, including local-only original-byte provenance
py -3.15 -m unittest discover -s scripts -p "test_*.py" -t scripts

:: status page, written to out/status-site
py -3.15 scripts/gen_status_site.py

:: Ghidra headless analysis
scripts\analyze_dll.bat
scripts\run_headless.bat workspace TW2 -process empire.retail.dll ^
  -postScript ExportAllDecompiled.java X:\decompilation\src_out 0 1000
```

The full original-byte suite needs the local game image, canonical exports, and
frozen analysis reports, and its corpus identity pins must be reviewed after a
new export. Public CI does not claim those local proofs. See
[continuous integration](docs/continuous_integration.md) for the public
workflows and SonarQube Cloud setup.

## Pipeline

1. `scripts/validate_rome2.bat`: import, analyze and export `Rome2.exe`
   (584 functions → `src_out/Rome2.exe/decomp/*.c`). Done.
2. `scripts/analyze_dll.bat`: full auto-analysis of `empire.retail.dll`. Done;
   the older batch-export audit still lists 35 missing decompilations in
   `work/missing_decomp.txt`, but the canonical export is complete.
3. Batch decompile export with `run_headless.bat … ExportAllDecompiled.java`
   (1,000 functions per batch, resumable, index at
   `src_out/empire.retail.dll/function_index.txt`). Done: 81,280 canonical
   functions.
4. Type recovery: guest32 layouts, contracts and bounded C17 reconstructions in
   `port/recovered_types/`. In progress: 1,588 functions through Layer 72
   (Partition 9 in progress), closing the `entry_point` startup spine and
   6 of the 9 remaining direct jump targets; see the type-recovery layers in
   [progress.md](progress.md).
5. Symbolic renaming: exports, `steam_api` thunks, D3D vtables, string-xref
   names. FuncID pass complete: all 81,280 canonical functions named with
   tiered `[H]`/`[M]`/`[L]` confidence; `[L]` names remain open to refinement.
6. 64-bit port: pointer-width fixes, calling-convention normalization
   (`__thiscall` → x64 `RCX`), and relinking against 64-bit dependencies
   (`steam_api64`, D3D9/D3D11, OpenSSL x64). Started with test-only startup
   slices in `port/x64_*`.

## Repository layout

```
X:/decompilation/
├── scripts/        # automation: Ghidra postScripts, batch files, Python tools and gates
├── port/
│   ├── recovered_types/   # guest32 layouts, contracts.json, C17 reconstructions + tests
│   ├── x64_*/             # x64 bootstrap, exports, probe, headless, ported slices, runtime
│   └── startup_audit*/    # startup initializer audit outputs and locks
├── src/            # generated compile-island headers and decompiled-source manifest
├── tests/          # public native CTest and terminal runtime tests
├── docs/           # design notes, specs, and recovery records (see below)
├── site/           # status page template
├── work/           # FuncID tables, analysis reports, worklists
├── pe_meta/        # PE exports/imports/strings dumps
├── src_out/        # raw decompiled C per binary (generated, gitignored)
├── generated/      # canonical export (generated, gitignored)
└── workspace/      # Ghidra project (gitignored, large)
```

## Documentation

- **Progress:** [progress.md](progress.md) (milestones and type-recovery
  layers), [status page](https://ctclostio.github.io/aeterna-roma/).
- **Analysis:** `docs/canonical_export.md`, `docs/code_recovery_wave.md`,
  `docs/engine_architecture.md`, `docs/funcid_report.md`,
  `docs/funcid_track3_report.md`, `docs/process_audit.md`.
- **Type recovery:** `docs/type_recovery.md`, `docs/vfs_recovery.md`,
  `docs/xml_loader_recovery.md`, `docs/unitcard_*_recovery.md`.
- **x64 port:** `docs/x64_bootstrap.md`, `docs/compile_island.md`,
  `docs/guest32_slice.md`, `docs/x64_export_contract.md`,
  `docs/x64_reproducible_build_v2.md`, `docs/startup_audit_spec.md`, the
  `docs/x64_startup_*.md` and `docs/x64_battle_*.md` milestone records, and
  `docs/x64_next_milestone_candidates.md`.
- **Process:** `docs/continuous_integration.md`, `docs/pi_swarm_evaluation.md`.

## License

Project-authored software is released under the [Unlicense](LICENSE): anyone
may use, modify, redistribute, or sell it for any purpose, without an
attribution requirement. Contributions are accepted under the same terms.
This dedication applies to rights held by the contributors; it grants no
rights to Creative Assembly/SEGA's original game, assets, trademarks, or
third-party components. Game-based analysis still requires your own copy.
