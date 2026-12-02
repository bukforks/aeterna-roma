# Total War: ROME II — 32→64-bit Decompilation Project

[![Tests](https://github.com/ctclostio/aeterna-roma/actions/workflows/ci.yml/badge.svg)](https://github.com/ctclostio/aeterna-roma/actions/workflows/ci.yml)
[![Status page](https://github.com/ctclostio/aeterna-roma/actions/workflows/status-page.yml/badge.svg)](https://ctclostio.github.io/aeterna-roma/)
[![License: Unlicense](https://img.shields.io/badge/license-Unlicense-blue.svg)](LICENSE)

Long-horizon effort to decompile Total War: Rome II (2013) so the game can be
recompiled as a native 64-bit executable. This remains a work in progress:
every recorded session of the x64 build is driven by scripted input, and none
played by hand is recorded. The whole engine is decompiled and exported.
Every function is also lifted mechanically, instruction by instruction, into
C that keeps the original's 32-bit pointers and data layout: 32-bit logic
recompiled for x64, not native-width source. That lifted code runs as one x64
process (`port/lifted_live/live.exe`). With scripted input it boots to the
front end, starts the Pydna historical battle from the menus, ends it (by
conceding) at the results screen, returns to the front end and quits by the
game's own Quit button; a campaign started through `user.script.txt` ends a
turn, autosaves and loads that save, fights a battle from the campaign map
and returns to it, and is saved through the Game Menu and loaded through the
front end (the "Live gameplay record" row below). Its start-up is compared
with the original game as far as the "Live x64 run milestones" row says, and
it runs far slower than the original (Open work). Native-width code is three
hand-written stand-ins admitted by `scripts/lift/verify_native.py`, two of
them on by default, and the hand-reconstructed C17 of `port/recovered_types/`
is a set of small, test-only slices, now frozen.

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
the latest verification counts in [progress.md](progress.md) (its "Current
verification" section names the CI run they come from and is updated by hand),
the pinned counts
in `port/recovered_types/contracts.json` and its Git history, the lifted-tier
ledger in `port/lifted/`, the gameplay record in
`port/lifted_live/gameplay_ladder.json`, and the next milestone in
`docs/x64_next_milestone_candidates.md`. Update those sources and
the page follows. Generated rows change only through their tools:
`scripts/lift/readme_row.py` (lifted C), `scripts/lift/milestones.py` (live
x64 run milestones) and `scripts/lift/gameplay_ladder.py --readme` (live
gameplay record); each has a test or `--check` that fails when the row and its
file disagree.

These are separate completion axes and must not be blended into one percentage:

| Axis | Current state | What it means |
| --- | ---: | --- |
| Canonical decompiler export | 81,280 / 81,280 (100%) | Every indexed function has canonical output, and the former non-indexed gaps are closed: all 1,973 named `.text` addresses and all 20 startup registrar handlers now have functions and decompilations. The corpus grew from 63,326 to 81,280 functions (+17,954). See `docs/code_recovery_wave.md`. |
| Function identification | 81,280 / 81,280 (100.0%) | Unique canonical functions named across Wave 1 (`work/funcid_*.tsv`) and Wave 2 (`work/funcid_w2_*.tsv`: hubs `49/49`, `t0` `382/382`, `t1` `173/173`, `t2` `80/80`, `t3` `42/42`, `t4` `64/64`). |
| Indirect-call resolution | 59,079 / 59,079 (100.0%) | All sites classified via whole-program cross-function type propagation and sound multi-slot/arity CHA closure (33,987 [57.53%] statically narrowed: 7,700 high, 26,287 medium; 25,092 low sound CHA closure; 0 unresolved); 9,639 vtables / 123,569 slots / 3,698 families inventoried and 3,961 target sets deduplicated. See `work/indirect_call_summary_after.md`. |
| Decompiler-warning triage | 9,856 / 9,856 (100.0%) | All warnings across 6,765 functions classified (`0` untriaged): 9,724 benign/dispatch/symbol/dead-code/artifact (`1,698` virtual + `450` IAT + `10` reg + `4` callback tail calls, `6` `readonly_write` SSE `.rdata` aliases), `73` stack-frame `spacebase` + `2` clean-exported `restart_limit` for port verification, and `57` switch-table warnings resolved via `47` PE `.reloc`-verified jump tables across all `16` switch functions (`21` addressed + `26` selector-normalization). See `work/decomp_defects_triage_summary_after.md` and `work/switch_tables_recovered_after.tsv`. |
| Whole-binary ABI & type contracts | 81,280 / 81,280 (100.0%) | PE-verified static contract pinning across all 81,280 canonical functions (+31 curated non-index slots), 9,639 vtables, 181 MSVC RTTI descriptors (`15` COLs), `95,747` member/ctor field entries across `6,281` vtables, and `11,299` static globals (`port/recovered_types/contracts.json` stays separate for handwritten C17 native semantics; see the next row). See `work/binary_contracts/summary.md`. |
| Handwritten type recovery | Layer 86 · Partition 13 · frozen | Frozen by `CLAUDE.md`: no new layers, partitions or `*_ops` models in `port/recovered_types/` unless a request names the function or file, and no hand reconstruction of the CRT, Win32, OpenSSL, libcurl, Lua or FaceFX. What exists: bounded C17 reconstruction in `port/recovered_types/` pins 2,210 functions, 1,250 globals, 90 vtables and 1,747 instruction witnesses against the original image, across eleven sealed partitions, Layers 84-85 of Partition 12 and Layer 86 of Partition 13, which stays open (`3,219` cumulative REA records), with 143 native CTest suites. The last layer, 86, added 51 libcurl handle-duplication, getinfo, recv, cookie-jar, share-option, multi-init, formpost-chain and connection-cache routines with the OpenSSL close thunks and the CRT `fgets`, `fread`, `_strtoi64` and `_ltod3` helpers behind them (6 DLL exports; `0x10f10380..0x116c7fcf`), keeping 0 open direct CALL edges and 1 remaining non-proc CRT tail jump edge (`0x11695e3c`): code `CLAUDE.md` now keeps from hand reconstruction. All of it is test-only with injected effects; the live x64 build does not link it. See [progress.md](progress.md) and `docs/vfs_recovery.md`. |
| Lifted C differential tests | 5,605,036 / 6,570,415 instructions (85.3%) | Generated tier, counted apart from the handwritten one: 81,280 of 81,280 functions are translated instruction by instruction into C (`scripts/lift/`) and match the original machine code, run natively in a debugged child process, on every comparable deterministic trial (1,279,715 trials, at least 8 per function). The axis counts the instructions those matching trials reach; 67,215 functions are reached in full and the rest are pinned only on the paths taken. Callees are stubbed, so each function is checked in isolation, at raw offsets with no named types. See `docs/lifted_tier.md` and `port/lifted/manifest.json`. |
| Live x64 run milestones | 8 / 9 rungs (88.9%) | The lifted tier run as a real x64 process (`port/lifted_live/`), on a ladder of its own: DLL init → entry_point → VFS → adapter enumeration → device → window → first Present → menu → battle. A rung counts when the run reaches it and a comparison with the original 32-bit game passes there. Compared: DLL init, entry_point, VFS, adapter enumeration, device, window, menu, battle. Reached by the last run without a comparison yet: first Present. See `port/lifted_live/milestones.json` and `scripts/lift/milestones.py`. |
| Live gameplay record | 15 / 15 rungs | What scripted sessions of the lifted x64 build have done in the game, rung by rung: a record of its own beside the start-up ladder above, compared with nothing. A rung counts when a run log kept in the run archive satisfies its rule and the run record beside the log names the build and its source commit. Reached, by the start-up mode of the run that shows it: `front_end`: menu, the game's own quit, the front end's Quit, battle conflict, battle over, manual load, battle results; `campaign_load`: BattleCompleted, load, campaign battle, back on the campaign map; `campaign`: campaign world, campaign turn end, save, manual save (9 run logs). Not established: none. See `port/lifted_live/gameplay_ladder.json` and `scripts/lift/gameplay_ladder.py`. |
| Latest admitted x64 milestone | 150 / 150 decision-and-caller bytes (100%) | The `entry_point` entry decision: the frozen selector, conditional registration-data interval, and two caller/continuation windows compose the admitted 400-byte nonempty ordinary-domain parent in a standalone test-only route. |
| Playable/game-equivalent reconstruction | <1% (planning estimate) | The figure is a planning estimate, not a measurement: no file computes it and no measure of game equivalence is defined. What runs is the lifted build (`port/lifted_live/live.exe`): every function of `empire.retail.dll` translated mechanically into C that keeps the original's 32-bit pointers and data layout, recompiled for x64, with x64 shims standing in for its Windows, Direct3D 11 and DirectSound 8 imports; it is lifted 32-bit-width logic, not native-width source. Its main loop, renderer, UI, audio, battles, campaign and saves run as that lifted code. Driven by scripted input, it boots to the front end, starts the Pydna historical battle from the menus, ends it (by conceding) at the results screen, returns to the front end and quits by the game's own Quit; a campaign started through `user.script.txt` ends a turn, autosaves and loads that save, fights a battle from the campaign map and is saved and loaded through the game's menus (the "Live gameplay record" row); its start-up is compared with the original as far as the "Live x64 run milestones" row says. Not done: play by a person; the original's speed; Bink videos, Steam and networking (their imports answer that nothing is there); comparisons with the original past the menu, apart from the Pydna replay's ticks 0-387; native-width code beyond three admitted stand-ins, two of them on by default (Open work). |

Completed work is recorded in [progress.md](progress.md): analysis milestones,
x64 port milestones, the lifted tier, the live runner, and the type-recovery
layers.

## Open work

- **Live execution:** the lifted tier runs as one real x64 process
  (`port/lifted_live/live.exe`): 93,107 lifted functions (11,827 of them listed
  in `extra_functions.tsv` beyond the canonical index), still 32-bit code with
  32-bit pointers: the guest has the low 4 GiB at its own addresses, guest
  threads run as host threads, guest SEH (`RaiseException`, `RtlUnwind`) is
  dispatched as Windows does, and each file view is a private copy of the
  file's bytes made when it is mapped (read-only when the game maps it for
  reading; writes through a view do not reach the file, two views of one
  pagefile-backed section do not share memory, and the gate's battle run
  copies about 2.8 GiB in 41,000 views, 1.8 s of it under the runner's lock).
  Direct3D 11 goes through `d3d11_bridge.c` and DirectSound 8
  through `audio_bridge.c` (the lifted Wwise plays sound; XAudio2 stays refused
  because it calls the guest back on its own threads); 379 of 615 static
  imports have a shim. It renders the main menu: the game's own "TIME TO FIRST
  FRAME" line came after 132 to 186 s in the runs recorded from 2026-11-28,
  with the 400 hottest functions of `hot_functions.tsv` compiled `/O2`, and
  after 114 to 118 s in the integration's runs of 2026-12-01, and after 106
  and 107 s in the gate's and the watched run of 2026-12-02 (`eafad6a`). The menu
  presented 155 to 163 frames a second at 3840x2160 with its window in front
  (the `[fps]` lines of the ladder's run of `54f73b1`); the ladder's run of
  2026-12-01, whose window Windows kept behind another, presented 30.00, which
  `fps_report.py` calls not valid for timing. With scripted clicks
  (`--input`; the gate's recipe, `milestones.LADDER_RUN_ARGS`) it starts the
  prologue, loads "The Siege of Capua", plays the battle's opening cutscene
  and starts its conflict phase: the battle rung, the probe at `0x1018583f` of
  `port/lifted_live/probes.tsv`, first hit 319.983 s into the run of `54f73b1`
  at frame 437, where its 50 frames from 400 to 450 came at 3.35 a second, and
  281.271 s into the ladder's run of 2026-12-01 (`3907fb5`). Since then
  357 functions of the battle's conflict phase, chosen from profiles of the
  Pydna replay (`port/lifted_live/battle_profile.tsv`), are compiled `/O2` as
  well (757 hot forms, each verified): over ticks 280-387 of that replay the
  battle went from 3.02 to 5.30 ticks a second and frames 200-350 from 6.24 to
  10.62 a second, with all 388 tick logs identical to the reference replay
  (lane m-perf, 2026-12-01). Lane p-perf put 180 more on the list (937 hot
  forms) and made a lifted function leave by return in the live build:
  9.914 ticks and 10.89 frames a second (medians of 7 exclusive runs). The
  integrated build (`eafad6a`'s `live.exe` and `lifted.dll`) ran ticks
  280-387 at 9.940 a second (`battle_ticks.py bench`, run `integ_bench`,
  exclusive) and 10.074 (run `integ_windowed`, windowed, exclusive);
  `fps_report.py` calls both runs' frame rates not valid for timing (8 and
  9 Presents were made with the window behind another). The full
  `scripts/lift/gate.py` builds, compares start-up and `entry_point`, runs the
  self-tests and replays that run (443 s and 454 s in its two recordings at
  `54f73b1`, 462 s at `3907fb5`, 433 s at `eafad6a`). No
  run changes the desktop's display mode: the bridge creates the game's
  exclusive full-screen swap chain windowed and refuses
  `SetFullscreenState(TRUE)`, and `live.exe` and `orig32.exe` call
  `SetProcessDPIAware`. Compared with the original 32-bit game: the DLL
  start-up (`compare_orig.py`: 10,922 import calls identical, 0 dwords
  unexplained) and `entry_point` from inside (`compare_orig.py --entry`: both
  runs to the call of `0x100ed3c0`, 61,263 import calls identical, 0 dwords
  unexplained; `port/lifted_live/verify_entry.json`), and on to the main
  thread's first `_beginthreadex` (`compare_orig.py --entry 1169b63d`, the
  gate's `first-thread` step, no rung: 61,469 import calls identical, 0 dwords
  unexplained; `verify_first_thread.json`). The original with its threads
  running repeats its calls from run to run to the VFS line `0x100e8e69`,
  except where the engine allocator calls `VirtualAlloc`
  (`compare_orig.py --repeat`, `repeat_100e8e69.json`). The original's
  watched records are one run to the menu of the pinned 2023 build
  (`scripts/lift/run_original.py`, 2026-11-30). Against it, from the watched
  run to the menu of the integrated build in the original's conditions
  (`scripts/lift/watch_lifted.py --menu --original-conditions`: a game
  mirror of real folders and hard links, `game_mirror.py`; the window
  behind; no DPI declaration; an empty profile; records `20261202_043344`,
  `port/lifted_live/verify_rungs.json`), these are the same: VFS
  (`mods.log.txt`, 108 lines, and the first opens of the 36 packs),
  adapters (73 Direct3D lines), device (74), window (1 window as first
  seen), menu (the game's log through "TIME TO FIRST FRAME", 1,403 lines
  against 1,403, with `steam_api.dll`'s own 2-line message left out of the
  original's by the owner's decision of 2026-12-01) and `gfx.log.txt` (13
  lines). First Present is not compared: 260 lifted lines against the
  original's 267, each difference classed in `docs/live_import_policy.md`
  ("Windowed": every constant answer of the shims, with file:line and
  callers) and awaiting an owner decision. In every rung the lifted guest
  has no `-sptest`. The window rung is the same when the lifted window,
  like the original's, does not get the foreground. Lifted run-to-run noise
  (`rung_noise.py`, two runs): none on any rung part; lane p-rungs found two
  original windowed runs the same as each other in every compared part. The
  battle rung (`battle_ticks.py`; `docs/lifted_tier.md`, "Gameplay
  identity"): the original's windowed run of the Pydna replay
  (`20261201_212129`, lane p-orig) against this build's windowed run of it
  (`--windowed --exclusive`), 388 of 388 ticks identical (5,738 entries),
  the conflict phase at tick 276 on both
  (`port/lifted_live/verify_battle.json`). Explained,
  not defects: the DLL-init comparison's 19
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
  and guest SEH with page protections are in the runner (progress.md, "Live
  runner", gives each step's evidence and gaps). The native tier has three
  hand-written stand-ins in `port/native/` (`live_ops.NATIVE`), checked by
  `scripts/lift/check_native.py` and admitted by `scripts/lift/verify_native.py`,
  the M4 admission gate (gate step `native-admit`;
  `port/native/admitted.json`): the lifted fallback's ledger rows verified and
  compiled as verified, the native core against the original bytes and the
  stand-in against the lifted function, each on 20,000 randomised calls and on
  calls recorded from a replay run, and the Pydna replay's 388 ticks identical
  with the stand-ins off and on. `0x1156a650` and `0x1018ce70` are on by
  default (`live.exe --native 0` turns them off). The pilot, `0x1156d710`
  (Creative Assembly render code, 20.1% of the main thread's battle time in
  the conflict-phase profile), is admitted but off by default by the owner's
  decision (`live.exe --native-on 1156d710` runs it): with it the Pydna
  replay's frames over ticks 280-387 rose from 10.59 to 13.53 a second and
  its ticks fell from 8.79 to 6.37 a second (lane p-native, means of two
  exclusive runs each); why faster frames give fewer ticks a second is not
  established. Not
  started: structure headers at original layout, adapters between native and
  lifted code, upstream x64 libcurl and Lua bound at their API
  entries (the image's Lua is 5.1 with `float` numbers, not stock 5.1.4;
  `docs/lua_binding_audit.md` finds it replaceable at its 70 entries), and
  engine data above 4 GiB, which lifted code with 32-bit pointers cannot
  address. What the guest uses now (the gate's battle run, `f9c5eb0`): at most
  1,524 MiB reserved and 1,320 MiB committed of its 4,095.8 MiB range; at the
  conflict probe `0x1018583f` 1,307.8 MiB reserved and 2,788.0 MiB free, the
  largest free run 1,532.6 MiB. The runner's heap gives blocks over 64 KiB
  whole pages from the top of its range (94.0 MiB at most of its 240 MiB, 87.5
  MiB of it Direct3D mirror shadows). Every run's `status.json` has these
  under `memory`.
- **Live coverage:** a battle run of the gate's recipe with
  `live.exe --cov-out` executed 28,269 functions and 1,500,698 distinct
  instructions. `live_verify.py live-gaps` holds them against the ledger's
  replayed trials: 124,708 (8.3%, in 1,559 functions) are reached by no
  matching trial, down from 142,794 (9.5%, 1,787 functions) after a longer
  directed search over those functions (`scripts/lift/merge_trials.py`, 0
  mismatching trials). The rest is mostly trial shaping (of the first count:
  null or small-integer faults 39.5%, conditional branches 25.6%, loop entries
  19.9%); 3,271 instructions are behind reference give-ups, and 725 in 251
  functions run a live-only atomic form. The live build runs VEX-encoded and
  x87-environment instructions in the form the ledger verified, and
  `scripts/lift/check_live_rt.py` (gate step `live-rt`) holds the runtime's
  own code, `live_rt.c`, to what it stands in for (at `e99317d`: 601,524 cases, 0
  mismatches, 8 of 8 mutants caught).
- **Next x64 milestone:** on the lifted tier. The owner's goal for the phase
  begun 2026-12-01 is a playable lifted build: one session through the game's
  own UI (boot, menu, a battle, its results, back to the menu, a battle
  inside a campaign, a save and a load from the menus, a clean quit), every
  start-up rung the original's records allow compared, the battle faster, and
  M4's admission gate with a measured pilot. Where it stands: each part of
  that session is reached by a scripted run of its own (the gameplay record,
  14 of 14 rungs), not yet by one session; M4's gate (`verify_native.py`) and
  its pilot (`0x1156d710`) are done, the pilot off by default; the first
  Present rung waits on owner decisions about its remaining lines
  (`docs/live_import_policy.md`, "Windowed"). The next native candidates by
  the profile (main thread, ticks 280-387, stand-ins off) are `0x11357e10`
  (6.6%), `0x112ee440` (2.1%) and `0x11448aa0` (1.9%). The handwritten route of
  `docs/x64_next_milestone_candidates.md` has no successor frozen: its
  `entry_point` (`0x100edd70`) entry decision is admitted up to the hard stops
  `0x100edf41` and `0x100edf94`, while the lifted build runs `entry_point` to
  its return (the gameplay record's quit rungs).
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
- **Game integration:** the main loop, the Direct3D 11 renderer and the
  audio run as lifted code. Scripted sessions of the lifted build
  (`scripts/lift/battle_ticks.py run`, `scripts/lift/session.py`) are recorded
  apart from the start-up ladder in `port/lifted_live/gameplay_ladder.json`
  (`scripts/lift/gameplay_ladder.py`; each rung names its run log in the run
  archive and the source commit of its build). 14 of its 14 rungs are
  reached, none compared with the original. One whole session (`m_fe_sess`, 522 s, no
  new shim) boots to the front end, goes to Battles > Historical Battle >
  Pydna, starts, concedes and ends the battle (phases 7, C and D), shows its
  results screen, returns to the front end and ends by the front end's Quit
  and its tick: `DestroyWindow`, `PostQuitMessage(0)`, `entry_point` returns
  0, process exit code 0. The game also ends by its own quit on a window
  close. A grand campaign started through `user.script.txt`
  (`game_startup_mode campaign main_rome`) reaches its first tick and the
  campaign map, ends Rome's first turn by scripted clicks, runs all 115 AI
  factions' turns to Rome's second turn, writes its autosave to the run's
  private profile and loads it back to the campaign map
  (`game_startup_mode campaign_load auto_save`); two runs of the same input
  wrote saves whose unpacked models differ only in wall-clock values and one
  swap of two values in three records (`scripts/lift/save_compare.py`); the
  swap is a CHARACTER_DETAILS field that `0x107c9f30` alternates between
  `0xf6c806dd` and `0xf6c806de`, its phase drawn once per process from a
  `timeGetTime`-seeded generator: the game's own behaviour. From that
  autosave a battle of the campaign is fought (route `campaign_battle`, run
  `cb7_route`, 980 s, no STOP): the army attacks Velathri, the pre-battle
  panel's Attack is taken, not auto-resolve, the battle reaches its conflict
  phase and is conceded, and back on the campaign map the campaign tick passes
  BattleCompleted on (probe `0x10753e83`). A campaign is saved through the
  Game Menu under a typed name (route `campaign_save`: `csave.save`) and that
  save is loaded through the front end's Load Campaign screen (route
  `frontend_load`, from a copy of that run's profile) to the loaded world's
  first tick. The engine's
  sync logger writes no campaign sum in single player
  (`docs/gameplay_identity.md`), and its own target tick rate is not
  established. Still to reach: call-by-call comparisons with the original past
  `entry_point` and its threads, the campaign past Rome's second turn,
  networking; then hot paths moved to native pointer width.
- **Roadmap after this phase:** in this order.
  1. **Playable by a person.** Speed: the lifted build's "TIME TO FIRST
     FRAME" line came after 114 to 118 s in the integration's four runs to
     the menu of 2026-12-01 (and after 106 and 107 s in two of
     2026-12-02), as "Live execution" says above: 117 and 116 s
     in the runs of `b93b39a` and `3907fb5` with the ladder's recipe
     (`milestones.LADDER_RUN_ARGS`), which the run archive
     (`scripts/lift/run_archive.py`) keeps, and 118 and 114 s in the watched
     runs of the same two builds.
     The archive's five earlier runs to the front end took 132 to 201 s:
     `5387eae` 133 and `54f73b1` 132 (the ladder's recipe), `72d6e1d` 135,
     `11c8c69` 201 and `716c6b1` 139 (lanes' scripted front-end sessions).
     The original's came after 9 s in its watched run of 2026-11-30. The
     Pydna replay's ticks 280-387 run at 9.914 a second and its frames at
     10.89 (lane p-perf, medians of 7 exclusive runs; 9.940 ticks a second
     in the integrated build's exclusive run). The original's conflict ticks
     came at about 10.2 a second by its tick logs' file times (lane p-orig),
     which is not a timed measurement.
     Hands-on play: every recorded session is scripted input. What the shims
     leave out (`docs/live_import_policy.md`): Bink videos (each Bink import
     answers 0, no movie), XAudio2 (refused; the game goes on to its
     DirectSound sink), Steam (`SteamAPI_Init` answers 0), NVAPI (`nvapi.dll`
     is not found) and networking (the runner has no network: `socket`
     answers `WSAENETDOWN`; untested). Then long sessions.
  2. **Verification debt.** Of what the gate's battle run executes, 124,708
     instructions (8.3%, in 1,559 functions) are reached by no matching
     differential trial; 142,794 were before the longer directed search
     ("Live coverage" above).
  3. **Third-party binding.** Upstream x64 libcurl at the 17 entries the
     engine calls (`docs/libcurl_binding_audit.md`) and Lua at its 70
     (`docs/lua_binding_audit.md`; the image's Lua is 5.1 with `float`
     numbers, not stock 5.1.4), through adapters.
  4. **M5, native scale-out.** The engine at native width: 77,253 of the
     81,280 canonical functions lie outside the modules `CLAUDE.md` keeps from
     hand reconstruction (MSVC CRT/UCRT 1,718, FaceFX SDK 1,136, Lua 499,
     libcurl 467, import thunks 207), 63,532 of them in the engine group
     (`work/module_map/modules.tsv`, whose module labels are inferred). The
     method, by hand or by a tool that raises lifted C to typed C, is the
     owner's decision.
  5. **M6, memory above 4 GiB.** Lifted code keeps 32-bit pointers, so engine
     data above 4 GiB needs native code ("Native-width migration" above).
  6. **Rust rewrite.** After decompilation and validation, the engine is to be
     rewritten in Rust for memory safety, modern tooling and long-term
     maintainability (`docs/rust_rewrite_decision.md`, approved 2026-11-19).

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
| capstone (Python package) | the version `port/lifted/manifest.json` records: **5.0.7**, as `capstone.__version__` reports it | pip `capstone` 5.0.9, whose module reports 5.0.7 | The x86 decoder of the lifted tier (`scripts/lift/`) and of `scripts/build_whole_binary_contracts.py`. `build_live.py` keeps the version in `core/.lift_stamp` and lifts again when it changes. CI does not install it. |
| pefile (Python package) | not pinned | 2024.8.26 | Only `scripts/lift/check_openssl_shims.py`, the gate's `openssl` step. CI does not install it. |
| MSVC | **Visual Studio Build Tools 2026** | 18.10.12224.181 | x64-only. MSVC toolset 14.51.36231. `/Brepro` + `/WX` builds are hash-locked, so the exact toolset version affects committed hashes. |
| Windows SDK | **10.0.26100.0** | 10.0.26100.0 | Provides the Win32 headers the port targets use. |
| CMake | **4.3.1** | 4.3.1-msvc1 (VS-bundled) | The build scripts resolve CMake from the VS install, *not* from `PATH`. |
| Ninja | **1.13.2** | 1.13.2 | Also resolved from the VS install. |
| Git | **2.50+** | 2.55.0 | Version control and evidence provenance. |
| REA CLI | **6.4.0** | 6.4.0 | `rea` is globally installed via npm and drives the Ghidra provider. |

Project dir: `X:/decompilation`; Ghidra project: `workspace/TW2`.

The Python tools use the standard library and sibling scripts, except the
lifted tier, which needs the two packages in the table. The lifter
(`scripts/lift/lifter.py`, `driver.py`, `ops/`) and the tools built on it
(`build_live.py`, `compare_orig.py`, `live_verify.py`, `profile_live.py` and
others in `scripts/lift/`) import `capstone` when they load, and
`curl_api_sites.py` and `scripts/build_whole_binary_contracts.py` when they
run, so `build_live.py` and the full `gate.py` below fail without it;
`check_openssl_shims.py` also imports `pefile`. There is no
`requirements.txt`. The public tests (`run_public_tests.py`) and
`gate.py --quick` run without either package, as CI runs them: the tests that
need capstone are skipped and say so (89 in each Python job of Tests run
46294443387). PE parsing in `scripts/pe_info.py` is hand-rolled on `struct` on
purpose: the export contract depends on exact byte offsets. Node 24 is
installed only to host the global `rea` npm shim; there is no `package.json`.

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

:: live tier (needs the game folder Total War Rome II\): lifted.dll and live.exe,
:: then a run to the main menu that ends 15 s after the game's first-frame line
py -3.15 scripts/lift/build_live.py
py -3.15 scripts/lift/build_live.py --run --run-only --max-rounds 1 -- --max-insns 0 --max-seconds 480 --stop-after "log:TIME TO FIRST FRAME+15"

:: the live tier's checks: --quick needs no game (what CI runs); the full gate
:: builds, compares start-up and entry_point with the original, and replays the battle run
py -3.15 scripts/lift/gate.py --quick
py -3.15 scripts/lift/gate.py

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

Every launcher of `live.exe` or `orig32.exe` (`build_live.py --run`,
`gate.py`, `compare_orig.py`, `profile_live.py`, `battle_ticks.py run`,
`session.py run`, `watch_lifted.py`, `run_original.py`) takes live-run
slots: up to N ordinary runs share the machine (N from
`%LOCALAPPDATA%\aeterna\live_lock\slots.json`, 1 to 3, 1 without it), while
speed measurements, records compared with the original, gate runs and
launches of the original take every slot, and
`python scripts/lift/live_lock.py` shows who holds them and who waits.
`build_live.py` lifts again by itself when `core/.lift_stamp` says the lifted
sources were written by other tools (`--relift` forces it), and refuses to
link functions the verified ledger does not hold. Runs leave tracked files
alone unless given `--record`. Several checkouts at once:
[docs/parallel_lanes.md](docs/parallel_lanes.md).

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
   `port/recovered_types/`: 2,210 functions through Layer 86 (Partition 13),
   frozen by `CLAUDE.md` since; see the type-recovery layers in
   [progress.md](progress.md).
5. Symbolic renaming: exports, `steam_api` thunks, D3D vtables, string-xref
   names. FuncID pass complete: all 81,280 canonical functions named with
   tiered `[H]`/`[M]`/`[L]` confidence; `[L]` names remain open to refinement.
6. 64-bit port. The lifted tier (`scripts/lift/`, `port/lifted_runtime/`,
   ledgers in `port/lifted/`) translates every function into C verified
   against the original bytes; the live runner (`port/lifted_live/`) links
   it into one x64 process with its imports shimmed to x64 Win32, Direct3D 11
   and DirectSound 8. That code keeps 32-bit guest pointers. Native width
   (pointer-width fixes, calling-convention normalization from `__thiscall`
   to x64 `RCX`, and relinking against 64-bit dependencies such as
   `steam_api64` and OpenSSL x64) has three admitted stand-ins in
   `port/native/`; the handwritten test-only startup slices are in
   `port/x64_*`.

## Repository layout

```
X:/decompilation/
├── scripts/        # automation: Ghidra postScripts, batch files, Python tools and gates
│   └── lift/              # lifter, ledger driver, live build, gate, run and comparison tools
├── port/
│   ├── lifted/            # lifted-tier ledgers and manifest (the generated C is not committed)
│   ├── lifted_runtime/    # runtime and runner the lifted C is verified with
│   ├── lifted_live/       # live runner: live.exe, import shims, bridges, milestone ladder
│   ├── native/            # native stand-ins for lifted functions (verify_native.py admits them)
│   ├── recovered_types/   # guest32 layouts, contracts.json, C17 reconstructions + tests
│   ├── x64_*/             # x64 bootstrap, exports, probe, headless, ported slices, runtime
│   └── startup_audit*/    # startup initializer audit outputs and locks
├── src/            # generated compile-island headers and decompiled-source manifest
├── tests/          # public native CTest and terminal runtime tests
│   └── lift_ref/          # reference debugger: the original bytes' side of the lifted trials
├── docs/           # design notes, specs, and recovery records (see below)
├── site/           # status page template
├── work/           # FuncID tables, analysis reports, worklists
│   └── module_map/        # every canonical function's module (generated by build_module_map.py)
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
- **Lifted tier and live runner:** `docs/lifted_tier.md` (the lifter, the
  ledger, the live build, the original's records and gameplay identity),
  `docs/lua_binding_audit.md` and `docs/libcurl_binding_audit.md` (where
  upstream x64 libraries can replace the image's own).
- **Process:** `docs/continuous_integration.md`, `docs/parallel_lanes.md`
  (several checkouts building and running at once),
  `docs/pi_swarm_evaluation.md`.

## License

Project-authored software is released under the [Unlicense](LICENSE): anyone
may use, modify, redistribute, or sell it for any purpose, without an
attribution requirement. Contributions are accepted under the same terms.
This dedication applies to rights held by the contributors; it grants no
rights to Creative Assembly/SEGA's original game, assets, trademarks, or
third-party components. Game-based analysis still requires your own copy.
