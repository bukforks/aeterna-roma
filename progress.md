# Progress ledger

Detailed record of admitted work, oldest first within each section. The
[live status page](https://ctclostio.github.io/aeterna-roma/) summarizes it,
and open work is listed in the [README](README.md#open-work). Completed entries
describe bounded evidence and executable behavior; they do not imply
whole-engine or gameplay equivalence.

Rules for new entries:

- Keep original image identities separate from native pointers. Prefix extents
  are not proofs of complete class sizes.
- Preserve step 1's files and active export. Do not relax provenance locks to
  hide metadata changes from concurrent recovery work.
- Link files with repository-relative paths, not `file:///` URLs.

## Analysis milestones

- [x] Ghidra headless pipeline validated on Rome2.exe
- [x] PE metadata extracted (exports/imports)
- [x] Lossless 522-export ABI lock → `docs/x64_export_contract.md`
- [x] empire.retail.dll auto-analysis and code-gap recovery — all 81,280
  canonical functions exported; see `docs/code_recovery_wave.md`
- [x] funcid solo pass #1 (2024-08): 250/250 `work/solo_claim_addrs.txt` classified →
  `work/funcid_solo.tsv` (raw, all parallel runs) + `work/funcid_solo_merged.tsv`
  (1,066 unique addrs deduped last-wins; subsystem mix: core 421, battle 207,
  render 103, anim 73, facefx 54, ui 50). Known anchors: MSVC LCG rand
  (0x343fd+0x269ec3), rad→16-bit angle ×10430.378, anim-id remap switch
  (8→0x5d9 … default 0x7f3), soldier class letters @obj+0x1dd, unit state
  byte @obj+0x1dc / idle short 0x11 @+0x1e2, slot array session+0x68→+0xc0.
- Historical FuncID snapshot (superseded by the next item): intermediate
  classifications in `work/funcid_solo.tsv` (+ main/todo2). Method + anchor
  table: `work/SOLO_SESSION_SUMMARY.md`; the contemporaneous remaining queue is
  `work/remaining_after_solo1.txt`.
- [~] FuncID pass: **9,036 unique addresses named (11.1% of 81,280; 14.3% of the earlier
  63,326-function corpus)**. Corpus integrity
  note: `funcid_batch1.tsv`, `v2/v3/v4` and `funcid_solo_batch1.tsv` are
  successive versions of the same 5,398 rows, so naive row sums over-report;
  `funcid_batch1_final.tsv` also mixes `0x`-prefixed and bare-hex addresses
  (13 rows), so count the union of both forms.
  Track 3 registrar wave: 23 vtables → 49 handlers, 4,105 functions reached to
  depth 6, 3,572 still unnamed; callee-cluster propagation is structurally
  starved (only 11.5% of call edges reach a named address, +74 subsystems);
  ~1,993 `.text` addresses then had no decompilation (since closed by
  the code-recovery wave, `docs/code_recovery_wave.md`)
  → `docs/funcid_track3_report.md`, `work/registrar_roots.tsv`,
  `work/registrar_reach.tsv`, `work/registrar_proposed.tsv`
  Output `work/funcid_batch1_final.tsv` (5,452; restored byte-identically from
  `2891a19` after a 549-row duplicate overwrote it)
- [x] FuncID Wave 2 complete (2026-11-23): **81,280 / 81,280 (100.0%)** unique
  canonical functions named across `work/funcid_*.tsv` (Wave 1 baseline plus
  Wave 2 `work/funcid_w2_library.tsv` `1,837` library/import symbols,
  `work/funcid_w2_agents.tsv` `67,303` tiered classifications [`[H]` `24,607`,
  `[M]` `28,240`, `[L]` `14,456`], and `work/funcid_w2_thunks.tsv` `253`
  internal thunks; shards complete: hubs `49/49`, `t0` `382/382`, `t1` `173/173`,
  `t2` `80/80`, `t3` `42/42`, `t4` `64/64`; `pro` audits across `8` sampled `t1`
  shards: `81/96` ok [`84.4%`], `2` wrong auto-fixed; `0` dangling canonical
  addresses).
- [x] Indirect-call resolution Pass 3 complete (2026-11-23): **59,079 / 59,079
  (100.0%)** indirect call sites classified with `0` unresolved across all
  `81,280` canonical functions (`33,987` [`57.53%`] statically narrowed:
  `7,700` `high`, `26,287` `medium`; `25,092` [`42.47%`] `low` sound
  multi-slot + stack-purge CHA closure; `45,252` `polymorphic_virtual`,
  `8,907` `monomorphic_internal` [`2,702` distinct `.text` targets across
  `17,395` callers], `4,147` `external_import`, `476` `callback_dispatch`,
  `229` `null_optional_hook`, `37` `external_interface`, `31`
  `non_call_trap`; `9,639` vtables / `123,569` slots / `3,698` families /
  `2,213` inheritance edges / `48,167` MI sub-object mappings / `2,892` MI
  thunks / `201` ICF stubs; `3,961` deduplicated target sets) →
  `work/indirect_call_resolutions_after.tsv`,
  `work/indirect_call_target_sets_after.tsv`,
  `work/indirect_call_vtables_after.tsv`,
  `work/indirect_call_hierarchy_after.tsv`,
  `work/indirect_call_summary_after.md`.
- [x] Decompiler-warning triage complete (2026-11-23): **9,856 / 9,856 (100.0%)**
  decompiler warning rows across all `6,765` affected canonical functions
  classified at `high` confidence with `0` untriaged (`9,724` benign:
  `4,348` `global_overlap`, `1,959` `unreachable_block`, `1,698` virtual + `450`
  IAT + `10` register + `4` `.data` callback tail calls, `584` `noreturn_call`,
  `331` `type_propagation`, `276` `injection`, `41` `restart_deadcode`, `8`
  `inlined`, `6` `readonly_write` PE-verified read-only SSE `.rdata` loads, `4`
  `heritage_dead_removal`, `2` `switch_case_unlabeled`, `2` `switch_degraded`,
  `1` `infinite_loop_block`; `73` `spacebase` stack-frame + `2` clean-exported
  `restart_limit` flagged for port verification; `57` switch-table warnings
  resolved via all **47** PE `.reloc`-verified code jump tables recovered
  across all **16** switch functions [`21` addressed + `26` selector-norm])
  → `work/decomp_defects_triaged_after.tsv`,
  `work/switch_tables_recovered_after.tsv`,
  `work/decomp_defects_triage_summary_after.md`.
- [x] Whole-binary ABI & type contracts complete (2026-11-23): **81,280 / 81,280
  (100.0%)** canonical functions (`+31` curated non-index vtable slots)
  SHA-256 and exit-opcode pinned against `empire.retail.dll` (`74,884` `ret`,
  `7` `bnd_ret`, `5,746` `tail_jmp_rel32`, `375` `tail_jmp_indirect`, `208`
  `tail_jmp_iat`, `33` `noreturn_call_rel32`, `12` `tail_jmp_rel8`, `9`
  `fallthrough_stub`, `3` `noreturn_call_iat`, `3` `trap_int3`; `405` unique
  exported code targets pinned), plus all **9,639 / 9,639 (100.0%)** PE-hashed
  vtables (`6,281` with recovered member/ctor fields totaling `95,747`
  `(vtable, offset)` entries and `278` constructor `alloc` size hints), **181**
  MSVC RTTI `TypeDescriptor`s (**15** `.rdata` `CompleteObjectLocator`s), and
  **10,829** PE-verified static globals (`739` curated, `495` additional IAT
  slots, `29` data exports, `181` RTTI TDs, `9,385` `.data` reloc pointers),
  reconciled `100%` against separate curated C17 Layer 62
  `port/recovered_types/contracts.json` (`1,315` functions, `739` globals, `76`
  vtables) → `work/binary_contracts/manifest.json`,
  `work/binary_contracts/function_contracts_part1.tsv`,
  `work/binary_contracts/function_contracts_part2.tsv`,
  `work/binary_contracts/non_proc_curated_slots.tsv`,
  `work/binary_contracts/vtable_class_contracts.tsv`,
  `work/binary_contracts/class_field_layouts.tsv`,
  `work/binary_contracts/rtti_contracts.tsv`,
  `work/binary_contracts/global_contracts.tsv`,
  `work/binary_contracts/summary.md`.

## x64 port milestones

All x64 work below is `BUILD_TESTING`-only unless stated otherwise.

- [x] 64-bit build scaffolding (CMake/MSVC x64) → `docs/x64_bootstrap.md`
- [x] Strict canonical compile island (16/16 x64 syntax gate) → `docs/compile_island.md`
- [x] Evidence-only x86 startup initializer inventory (9,874 slots, exact PE
  validation, rollback-safe publication) → `docs/startup_audit_spec.md`
- [x] First isolated pointer-width behavior slice (`0x1093c450` →
  `0x100e81a0`) with a checked guest32 address API and pinned original-byte
  provenance → `docs/guest32_slice.md`
- [x] Static x64 entry-policy selector for original `0x100edd70`, including
  bounded UTF-16LE guest reads, original-byte provenance, adversarial tests,
  and bootstrap-link containment → `docs/x64_entry_policy_selector_spec.md`
- [x] Test-only x64 DLL-boundary probe for that selector (guest addresses stay
  32-bit; no recovered startup execution) →
  `docs/x64_entry_policy_probe.md`
- [x] First bounded post-policy startup leaf (`0x100f1c10`), isolated as a
  `BUILD_TESTING`-only guest32 writer with pinned bytes, static/mutant gates,
  boundary tests, and unchanged bootstrap artifacts →
  `docs/x64_startup_100f1c10_spec.md`
- [x] First native x64 lifecycle composition (`rome2_headless64.exe`), still
  `BUILD_TESTING`-only: entry-policy selection, bounded UTF-16 measurement,
  empty-startup construction, nonowning cleanup, and the bounded initializer
  branches listed below, with gameplay explicitly unlinked
- [x] Deterministic middle slice of platform-heavy `0x100df270`: exact
  post-platform field projection for empty descriptors, with Win32 effects,
  global publication, initializers, and virtual dispatch explicitly excluded
  → `docs/x64_startup_100df270_headless.md`
- [x] Short nonallocating branch of descriptor copy `0x100f2750`: exact
  2-to-30-byte forward copies, external 15-unit ceiling, guest32 alias/range
  containment, and allocation/release/overlap routes explicitly excluded
  → `docs/x64_startup_100f2750_nonalloc.md`
- [x] Bounded no-crash fast path of crash-record `0x100e8240`: read-only
  branch returning the `0x119f3a38` identity, crash-handler/crash-file window
  excluded. The adjacent `0x100ea4d0` body remains separately pinned as the
  original evidence authority; its later executable boundary uses only
  injected allocation and the bounded router
  → `docs/x64_startup_100e8240_fastpath.md`,
  `docs/x64_startup_100ea4d0_evidence.md`
- [x] First state-mutating step past that boundary: allocation-free append
  prefix of `0x100e2460`, with exact two-cell commit ordering, full
  allocator/dispatch/`PeekMessageW` exclusion evidence, and a runnable
  headless guest32 composition. This historical prefix milestone is now
  composed by the completed preallocated branch below
  → `docs/x64_startup_100e2460_append_prefix.md`
- [x] One genuine return path through `0x100e2460`: the complete allocation-free
  unsigned `count < capacity` branch, using total injected dispatch and
  `PeekMessageW`-shaped effects with a finite drain bound. Native USER32 and
  other platform calls and the then-unported allocation routes remain excluded
  from this historical branch milestone
  → `docs/x64_startup_100e2460_preallocated_branch.md`
- [x] Second genuine return path through `0x100e2460`: the complete intended
  `capacity == count == backing == 0` branch. It preserves capacity-before-
  allocation ordering with a total injected `(4, 0)` guest allocator,
  validates the returned guest32 cell, and reuses the bounded dispatch/Peek
  tail. This historical branch is now joined by the growth route below
  → `docs/x64_startup_100e2460_capacity_zero_branch.md`
- [x] Normal full-vector growth path through `0x100e2460`: checked capacity
  doubling, injected guest allocation, ascending copy and append, injected
  release of the old backing, and the bounded dispatch/Peek tail.
  Wrapped/signed resize states and the native stack-slot self-alias subroute
  remain excluded
  → `docs/x64_startup_100e2460_growth_branch.md`
- [x] Unified bounded router over all three admitted `0x100e2460` storage
  paths. A persistent six-insertion composition now follows the original
  zero/growth/growth/preallocated/growth/preallocated route sequence, requests
  pre-provisioned 4/8/16/32-byte guest spans, releases all three superseded
  backings, and retains the six handler identities in order. Native allocation,
  release, and platform effects remain excluded
  → `docs/x64_startup_100e2460_router.md`
- [x] First registered slot-4 handler `0x100e8d00`: authenticated six-call
  sequence represented as a typed injected transcript, with exact argument
  identities/order and AL publication only after the sixth effect
  → `docs/x64_startup_100e8d00_handler_transcript.md`
- [x] Second registered handler `0x100e85d0`: effect-free adapter for the
  authenticated no-op-helper call and `AL=1`, preserving both ignored guest
  identities and excluding native linkage
  → `docs/x64_startup_100e85d0_normal_adapter.md`
- [x] Third registered handler `0x100e8580`: nine-step injected transcript with
  an explicit snapshotted `0x100e8240` result, checked guest32 `+0x68`, and
  exactly-seven-step prefix semantics on null/overflow
  → `docs/x64_startup_100e8580_handler_transcript.md`
- [x] Bounded injected outer composition of `0x100ea4d0`: six total `(4, 0)`
  handler allocations, authenticated vtable stores, unified-router calls,
  accumulated handler-graph audits, and explicit fail-closed statuses in place
  of native allocation and the original null-write trap; finalized checkpoint
  verification is extended through the complete six-handler composition
  → `docs/x64_startup_100ea4d0_injected.md`
- [x] Fourth registered handler `0x100e9340`: four-step injected transcript
  covering two virtual lookup results, receiver-low-byte replacement, and the
  native-singleton/helper suffix without exposing a host pointer
  → `docs/x64_startup_100e9340_handler_transcript.md`
- [x] Fifth registered handler `0x100e92c0`: exact 3/4/6-step predicate routes,
  dependent two-word getter results, and final four-word startup call with all
  Steam and global behavior injected
  → `docs/x64_startup_100e92c0_handler_transcript.md`
- [x] Sixth registered handler `0x100e87a0`: injected listener allocation,
  checked guest32 vtable store, publication, and FaceFX startup with explicit
  prefix-commit failures and a typed memory policy
  → `docs/x64_startup_100e87a0_handler_transcript.md`
- [x] Complete deterministic suffix of `0x100df270`: authenticated receiver
  publication, adjacent direct-call identities, two selector-2 queries,
  mismatch-only four-call route, final marker store, and receiver return as a
  bounded injected transcript
  → `docs/x64_startup_100df270_suffix_transcript.md`
- [x] Complete platform-bound prefix interval of `0x100df270` as a typed
  injected call-shape transcript: exact 7/10-step normal and duplicate routes,
  three ordered guest writes, resource/callee provenance, and fail-closed
  guest32 containment. Native resource, mutex, UI, system-setting, global, and
  termination effects remain deliberately unexecuted
  → `docs/x64_startup_100df270_platform_prefix_transcript.md`
- [x] Empty-input straight-line prefix of launcher-facing parent `0x100ed3c0`:
  exact `0x90c` frame construction, the contiguous bounded `0x100df270`
  prefix/middle/suffix composition, nonowning cleanup, and a hard stop before
  the first parent loop instruction. The completion token is
  `startup-100ed3c0-empty-preloop=injected-composition-complete`
  → `docs/x64_startup_100ed3c0_empty_preloop.md`
- [x] Ordinary-domain lifecycle tail `[0x100ed471,0x100ed550)`: prevalidated
  finite `0* -> 2` poll transcript, checked first slot-`0x54` dispatch,
  injected timestamp and teardown, four ordered nonowning cleanups, exact
  result-last commit, and hard exclusion of the ordinary-unreachable
  result-one list/second indirect route. The completion token is
  `startup-100ed471-ordinary-lifecycle=injected-bounded-complete`
  → `docs/x64_startup_100ed471_ordinary_lifecycle.md`
- [x] Bounded nonempty UTF-16 descriptor lifecycle through
  `0x100f1bb0 -> 0x100ef330` and owning cleanup `0x100f1cc0`: exact
  `2*N+10` allocation grant, all four raw-address alignment residues, hidden
  raw-base metadata, opaque UTF-16 copy, literal-zero terminator, and
  one-shot LIVE/CONSUMED ownership with compensating release for unusable
  grants. This leaf remains a standalone `BUILD_TESTING` target
  → `docs/x64_startup_100f1bb0_owned_utf16.md`
- [x] First-use sentinel-to-owned persistent crash descriptor route in
  `0x100f2750` plus registered one-shot teardown: authenticated temporary
  source ownership, injected allocation/release authority, exact commit order,
  compensating release, and SENTINEL/LIVE/CONSUMED lifecycle. This leaf remains
  a standalone `BUILD_TESTING` target
  → `docs/x64_startup_100f2750_sentinel_owned.md`
- [x] Typed mid-suffix substitution seam at the observed `0x100f2750` call in
  `0x100df270`: snapshotted status-returning delegate, exact
  emit/execute/resume order, three-step committed failure prefix, unchanged
  observation-only API, and expanded 76-case oracle
  → `docs/x64_startup_100df270_suffix_transcript.md`,
  `docs/x64_startup_100ed3c0_nonempty_preloop_spec.md`
- [x] Compose the distinct temporary `0x100f1bb0` owner and persistent
  `0x100f2750` owner into a bounded nonempty `0x100ed3c0` preloop adapter:
  exact parent/child/cleanup order, independent 48-case total-order oracle,
  reciprocal admission gate, and strict `BUILD_TESTING` containment
  → `docs/x64_startup_100ed3c0_nonempty_preloop.md`,
  `docs/x64_startup_100ed3c0_nonempty_preloop_spec.md`
- [x] Whole nonempty ordinary-domain parent `[0x100ed3c0,0x100ed550)`:
  standalone composition of the admitted nonempty preloop and finite ordinary
  lifecycle, private successor preview before external effects, 36-case
  total-order oracle, reciprocal/provenance admission gates, and unchanged
  production binaries under strict `BUILD_TESTING` containment
  → `docs/x64_startup_100ed3c0_nonempty_lifecycle.md`
- [x] Bind that whole parent to the two exact `entry_point` call/continuation
  windows `[0x100edf20,0x100edf41)` and `[0x100edf73,0x100edf94)`, preserving
  all four caller positions, calling the whole parent exactly once, and
  modeling the two post-parent keeper stores plus grouped cleanup as injected
  success-only effects with hard stops before both epilogues. The 54-case
  oracle, reciprocal mutation gate, strict analyzer/ASan runs, two independent
  186/186 graphs, and testing-disabled containment are admitted
  → `docs/x64_startup_100edd70_caller_closure.md`
- [x] Compose the exact selector `[0x100edecc,0x100edf05)`, conditional
  registration-data interval `[0x100edf05,0x100edf20)`, and both admitted
  caller routes into one structural entry decision. The 44-case outer oracle
  re-runs the unchanged 54-case child oracle, pins four inert registration
  records on the install route, embeds the child result, commits result-last,
  and stops before the installed tail, exception gap, and common epilogue.
  Strict analyzer/ASan runs, primary and fresh 192/192 graphs,
  testing-disabled token containment, and unchanged reproducible production
  hashes are admitted
  → `docs/x64_startup_100edd70_entry_decision.md`
- [x] Corrected test-only battle entity field projection (`0x10cbe350`):
  independent origin/vector inputs, authenticated nineteen-word argument map,
  widened vector storage, atomic construction failure, and paired host cleanup
  → `docs/x64_battle_entity_10cbe350.md`. Strings remain borrowed; this does not
  integrate gameplay or reproduce native string ownership.

## Lifted tier

A generated tier beside the handwritten one, reported separately from it. Every
canonical function is translated instruction by instruction into C and compared
with the original machine code, which runs natively in a debugged 32-bit child
process that can execute nothing else. Design, trial protocol and exclusions:
`docs/lifted_tier.md`. Results: `port/lifted/ledger_part*.tsv` and
`port/lifted/manifest.json`. The generated C is not committed.

- [x] Foundation (2026-11-25): shared trial model
  (`port/lifted_runtime/lift_model.h`), lifter (`scripts/lift/`), lifted
  runtime and runner (`port/lifted_runtime/`), reference debugger
  (`tests/lift_ref/`), batch driver and ledger. First whole-inventory run:
  81,271 of 81,280 functions verified
  (1,279,150 comparable trials, every one matching),
  0 mismatching, 9 not translated (5 use AVX, 4
  save or restore the x87 environment). Matching trials reach
  2,960,156 of 6,570,415 instructions
  (45.1%);
  43,467 functions are reached in full.
  A verified function is pinned on the paths its trials take, with callees
  replaced by deterministic stubs; it carries no named types.
- [x] Ledger independent of handwritten layers (2026-11-25): every handwritten
  layer rewrites two bookkeeping columns of the contract tables, which made
  the ledger look stale. The tier now pins the tables over the five columns it
  reads (`batch_verify.TOOL_INPUT_COLUMNS`). The inventory was run again with
  the merged tools and gave the same result: 81,271 verified, 0 mismatching,
  9 not translated. `scripts/lift/readme_row.py` writes the README row from
  the manifest and `scripts/test_lift_ledger.py` requires them to agree.
- [x] Separate axes on the status page (2026-11-25): "Types pinned with tests"
  counts only functions typed by hand in `contracts.json`, as before. The
  lifted tier has its own bar, "Lifted C matching the original", and its own
  README row measured in instructions reached. The two are never added: a
  lifted function does not count toward typed recovery.

## Live runner

The lifted tier linked into one x64 process, `port/lifted_live/live.exe`, with
imports shimmed to real Win32 (see README "Live execution"). Rungs and their
evidence: `port/lifted_live/milestones.json`.

- [x] Five parallel lanes (2026-11-28):
  - DLL-init comparison: the 19 differing dwords of the writable sections are
    traced to FLS slots, process-heap and semaphore handles, clock readings,
    the TLS index and cookie-encoded pointers, and counted in two new,
    separate, address-listed categories (`environment_answer` 10,
    `encoded_pointer_pair` 9). Unexplained: 0. No shim or lifter defect.
  - The `E_INVALIDARG` lines after the first frame ("d3d call failed
    (0x80070057) : E_INVALIDARG": three in each recorded run to the menu, the
    16:37 run of `0cd124b` and the 19:33 run of `6f31941`, one from each of
    three call chains, returns `0x1140009a`, `0x11407837` and `0x1140596e`;
    six in some runs with scripted clicks (`--input`): in run2 of
    `generated/lifted/live_private` the same three chains fail again after
    its click at frames 204-212, and run4 logs three more after its frame-360
    screenshot, while run1 and run3, also with clicks, log three; what sets
    off the second group is not established) are the game's own
    request (`CreateTexture2D` from `0x115c8b7a` for a texture built at
    `0x11400086` with flags `0x20001a0`), refused by Direct3D 11 for x86 and
    x64 alike; `test_d3d11_bridge.c` holds that behaviour.
  - Sound: `audio_bridge.c` bridges DirectSound 8 for the lifted Wwise sink
    (`0x1166bd50`); a capped run to the menu wrote 690,534 non-zero samples.
  - Rung comparisons from outside the game: `watch_rungs.py` and
    `compare_rungs.py` for the menu (game log via OutputDebugString), VFS
    (`mods.log.txt` and pack-open order) and window rungs. They wait on a
    record of the original game.
  - `docs/lua_binding_audit.md`: the image's Lua (5.1, `float` numbers) is
    used through 70 API entries at 9,701 call sites with no direct access to
    its internals, so upstream x64 Lua can replace it at those entries, given
    adapters and Lua memory kept below 4 GiB.
- [x] Twelve lanes (2026-11-28/29), merged on `c/integ`; `gate.py --record`
  passed on the merged build (full `build_live.py --relift` first):
  - The ladder is at 2 of 9 rungs: `entry_point` is compared from inside
    (`compare_orig.py --entry`, both runs to the call of `0x100ed3c0`: 61,263
    import calls identical, 0 dwords unexplained). The battle rung's rule is
    the conflict-phase probe at `0x1018583f` (`build_live.py --log-at`,
    `port/lifted_live/probes.tsv`); no recorded run has reached it.
  - The run reached the menu (TIME TO FIRST FRAME 149 s), 379 of 615 static
    imports have a shim (the four OpenSSL exit ordinals of
    `openssl_shims.c`), and the window has its title ("Total War: ROME 2").
  - Runner: one live run at a time on the machine (`live_lock.py`), run logs
    that survive a kill, header-aware core rebuilds, the sync shims in
    `live_sync.c` (tested against Windows), scripted input in `live_input.c`,
    guest SEH dispatched as Windows does with page protections, and a d3d11
    bridge that copies back only the pages a map wrote.
  - Lifted tier model version 2: 81,280 of 81,280 functions verified,
    5,576,151 of 6,570,415 instructions reached by matching trials; the code
    the live build runs beyond the ledger has differential ledgers of its own
    (`live_verify.py`). Also: the module map (`work/module_map/`) and the
    libcurl binding audit (`docs/libcurl_binding_audit.md`).
- [x] Battle rung reached (2026-11-29, `c/integ`): one scripted run of
  `build_live.py --run` reached the prologue battle's conflict phase; the
  ladder is recorded from it (still 2 of 9 compared; battle reached, not
  compared).
  - Input: `on:TIME TO FIRST FRAME`, then a click on Start Prologue at
    `1920,2118` of the 3840x2160 client (frame 282). A click at `1920,2096`,
    the scaled `1280,1397` of earlier runs, left the front end in place.
  - The deployment probe `0x101857d0` was hit at 358.5 s and the conflict
    probe `0x1018583f` at 359.8 s, on the same worker thread, with no input
    after the Start Prologue click.
  - The run ended at `--max-seconds 2580` (new: a clean wall-clock limit
    that keeps the report). It presented 5,960 frames and executed
    779,479,730,303 instructions; TIME TO FIRST FRAME was 147 s.
  - Runner: the `[input]` lines name the guest call that took each message
    and say when a message was dropped by a drain loop. Before the first
    scripted message, the window is sent WM_ACTIVATEAPP and WM_ACTIVATE
    when another window holds the foreground.
- [x] Foreground hand-off and phase profiling (2026-11-29, `fe69d27`): the
  launcher's `AllowSetForegroundWindow` reaches `live.exe`, which brings the
  game's window to the front once at its first `BringWindowToTop` and logs the
  window that kept the foreground when Windows refuses; the report counts
  Presents answered `DXGI_STATUS_OCCLUDED`; `run_log.py` stamps every output
  line with its time (`line_times.tsv`); `profile_live.py --phase TEXT`
  profiles from a log line on, by source file and by module
  (`work/module_map/`).
- [x] Run control, the battle replayed by the gate, and the original's records
  (2026-11-30/12-01, `6af1a57` to `ebbe18b`, with lane `k/orig` merged as
  `9b3e621`):
  - Build guards (`6af1a57`): `core/.lift_stamp` (the lifter's sources, the
    capstone version, the image and the inventory rows read) makes
    `build_live.py` lift again when other tools wrote the lifted sources, and
    only shards whose text changed are compiled again (the first build after
    the change: 15.4 s of lifting, "217 sources came out the same", compile
    0.0 s, total 37.7 s). Before linking, `core/functions.tsv` must give every
    function the verified ledger's `lift_sha256`, and no function may have
    untranslated instructions (`--check-core` shows both without building).
  - Recording is explicit (`49238cd`, `e0d2d4c`): `build_live.py --run`
    writes only `generated/lifted/live/status.json`; `--record` (also on
    `compare_orig.py` and `gate.py`) writes the committed files;
    `milestones.py` refuses a ladder that loses a recorded rung; and
    `run_archive.py` keeps each recorded run's log, command and binaries'
    sha256 outside the checkout. A run adds rows to `extra_functions.tsv` only
    with `--discover`.
  - Run control: a lock per checkout (`33760f2`); what a live-run slot holder
    starts ends with it, runs no holder started are waited for, waiters are
    listed, `--lock-wait` (`20af611`, `fff5eae`); `--stop-after SPEC[+S]`
    ends a run cleanly S seconds after a probe or a game log line
    (`ea7c98c`); `--stall S` dumps the guest threads of a silent run and ends
    it (`26f64ca`); `compare_orig.py --entry` runs both sides in one slot
    (`8f30a6f`); every launcher prints the compatibility layer of its
    `live.exe` path, and a run records its client area and the layer at its
    start and end (`2c6222f`, `356bc2f`); `[quit]` and `[wm]` lines name what
    ends the game's window (`75e1fc9`, not yet seen in a run).
  - Frame rates (`d6a2586`, `6844b91`): an `[fps]` line every 50 Presents,
    frame times and instructions by thread in the report, and
    `fps_report.py`, which calls a run not valid for timing when a Present was
    occluded or made while the game's window was not the foreground one. The
    report's instruction total now includes workers still running at the end
    (main 149,851,853,913 and 30 running workers 116,174,214,299 of the
    ladder's 266,026,233,731 below); totals recorded before `d6a2586`, such
    as the 779,479,730,303 of 2026-11-29, left those out. Measured: 163.23
    frames a second over menu frames 50-2450 (the run C of `6844b91`, valid
    for timing); in the ladder's run below, at 3840x2160, 155.22 to 162.78 for
    menu frames 50-250 and 3.35 for frames 400-450, around the conflict-phase
    probe (the run's `[fps]` lines; `fps_report.py` on the archived log gives
    neither rate: "the frame of "TIME TO FIRST FRAME" is not known (no line
    gives its frame and there is no line_times.tsv)" and "fewer than two
    [fps] lines after the battle rung's probe").
  - The gate replays the battle (`5387eae`): `gate.py` builds first, outside
    the live-run slot, then compares the DLL start-up and `entry_point` with
    the original, runs the exception and re-entry self-tests, and replays the
    ladder's run (`milestones.LADDER_RUN_ARGS`: the Start Prologue click, then
    one every 50 frames on the loading screen's "Press any key to continue"
    bar, until 10 s after `0x1018583f`); it fails when a recorded rung is
    lost. `gate.py --record` passed in 443 s at `5387eae` (`44e392b`) and in
    454 s at `54f73b1` (`994cff1`).
  - No run changes the desktop's display mode (`79349e7`): on 2026-11-30 a
    lifted run passed the game's exclusive full-screen swap chain and its
    `SetFullscreenState(TRUE)` (from `0x11479d5f`) to DXGI, and the desktop
    went to 2560x1440 for two minutes. The d3d11 bridge now creates such a
    swap chain windowed, refuses `SetFullscreenState(TRUE)` with
    `DXGI_ERROR_NOT_CURRENTLY_AVAILABLE` and passes `ResizeTarget` only while
    windowed; `ChangeDisplaySettingsW` never reaches Windows. `live.exe` and
    `orig32.exe` call `SetProcessDPIAware` first, so the client area no longer
    depends on a compatibility layer (3840x2160 from a path with none).
    `live.exe`, `build_live.py --run` and the gate's last step, `display`,
    read the desktop's modes before and after, and a change fails the run.
  - The original's records (`c4a7681`, `16f620d`, `f0ad9fc`, `64a89d2`,
    `52b6ecb`, `69d1a14`): `run_original.py` launches only the pinned 2023
    `Rome2.exe` and `empire.retail.dll` (SHA-256 pins), unattended to the menu
    under the live-run slot and watched from outside, and writes the stop note
    `run_original.blocked` on any change to the owner's profile or to a
    registry key the Steam install shares; `provenance.py` makes every record
    name the build and launch it came from, and comparisons refuse records of
    another build or of a battle or replay launch. One run to the menu was
    made, `20261130_210657`; its records in the canonical folder
    `X:\Sandbox\aeterna-k\records` are what `milestones.py` and `gate.py`
    compare with when a checkout has none. The stop note has stood since that
    run (the owner's `preferences.script.txt` changed during and after it,
    and the pre-flight of `20261130_222304` was refused for a later change),
    so the original has not been launched again. `battle_ticks.py` gained
    `compare --record` and `phases`, and `milestones.py` the battle check
    (`port/lifted_live/verify_battle.json`), which needs one replay played by
    the pinned original and by this build.
  - Lanes (`c344561`, `54f73b1`, `ebbe18b`): `scripts/lift/lane.py` creates,
    lists and removes lane worktrees, deleting junctions on their own before a
    removal; `docs/parallel_lanes.md` is the protocol several agents follow.
  - The ladder, recorded by `gate.py --record` at `54f73b1` (`994cff1`): 9 of
    9 rungs reached, 2 compared. Start-up: 10,916 import calls identical;
    `entry_point`: 61,257 identical; 0 dwords unexplained in either. TIME TO
    FIRST FRAME 132 s; the deployment probe `0x101857d0` at 306.540 s and the
    conflict-phase probe `0x1018583f` at 319.983 s (frame 437); 468 frames;
    client area 3840x2160; the display mode the same at the start and the
    end.
  - Not done: rungs 3-9 are reached and not compared. The menu rung's game log
    differs from its fourth line on, where the original logs `[S_API FAIL]
    SteamAPI_Init() failed; no appID found.`; the VFS, adapter, device,
    window and first-Present rungs lack only watched records of the lifted
    run. No battle tick logs of the original exist, so the battle rung has
    nothing to be compared with, and launches of the original stay stopped by
    the note until the owner removes it.
- [x] Eight lanes (2026-12-01), merged on `lane/m-integ` in the order m-mem,
  m-inside, m-cov, m-perf, m-session, m-campaign, m-rungs, m-docs:
  - m-mem: guest memory at the menu and at each probe, the runner heap by
    class, the Direct3D shadows and the file views in every run's
    `status.json` (`0398988`, `eda375e`); the runner heap gives blocks over
    64 KiB whole pages from the top of its range (`f9c5eb0`); gate steps
    `atomic` (`check_atomic.py`) and `heap` (`check_heap.py`). File views are
    copies: `MapViewOfFile(Ex)` copies the file's bytes into new guest memory
    under `g_lock`, so a view is a private snapshot, writes through it do not
    reach the file, and two views of one pagefile-backed section do not share
    memory; the battle run copies about 2.8 GiB in 41,000 views, 1.8 s under
    the lock.
  - m-inside: `compare_orig.py --entry 1169b63d`, the main thread's first
    `_beginthreadex`, is identical for 61,463 import calls with 0 unexplained
    dwords in the writable sections (2,098,567) and VirtualAlloc regions
    (966,656) (`port/lifted_live/verify_first_thread.json`, gate step
    `first-thread`). Kernel handles, TLS indexes and clock readings are
    explained only at the addresses the image stores them at, each by the
    call whose result is stored there (`7beb082`).
  - m-cov: `live.exe --cov-out` and `live_verify.py live-gaps` (`c7f21ff`);
    `check_live_rt.py`, the gate's `live-rt` step (`e99317d`: 601,524 cases,
    0 mismatches, 8 of 8 mutants caught); the VEX-encoded and
    x87-environment instructions run in the ledger's form, the live-only
    `live_v*`/`live_x87_*` forms are gone, and `lift_leave` keeps the guest's
    x87 status word across transfers (`3d8de7d`); a longer directed search
    over the functions a battle run executed untested (`4dc4ef2`,
    `merge_trials.py`) took the instructions no matching trial reached from
    142,794 (9.5%, 1,787 functions) to 124,708 (8.3%, 1,559) and the lifted
    tier to 5,605,036 of 6,570,415 instructions (85.3%), with 0 mismatching
    trials. The menu run still reaches 180 frames and `compare_orig.py`
    still reports identical import calls and 0 differing dwords.
  - m-perf: the Pydna replay's 388 tick logs are identical to the
    2026-11-28 lifted `J_replay` through the conflict phase
    (`MANAGER::set_battle_phase 7` at tick 276); records in
    `X:\Sandbox\aeterna-k\records\lifted` (`MANIFEST.tsv`).
    `port/lifted_live/battle_profile.tsv` is where the conflict phase's
    processor time goes (6,559 look rounds about 5 ms apart): after the first
    frame the main thread is busy 86% of the time, `/Od` lifted functions
    with their helpers take 62% of wall time, `/O2` code 2% and the Direct3D
    bridge 7.5%. Two rounds of profile-chosen `/O2` functions (144 in
    `598362e`, 213 in `f72276e`) took ticks 280-387 from 3.02 to 5.30 ticks a
    second and frames 200-350 from 6.24 to 10.62 a second, every run's 388
    ticks identical. The bridge's `Unmap` time is 90% `GetWriteWatch`, not
    copies (`da61157`). `battle_ticks.py bench` and `profile_live.py
    --replay` time and profile tick windows; `--stop-file` ends a run cleanly.
  - m-session: `battle_ticks.py run` drives a whole session (start-up modes,
    `user.script.txt` switches, a clean stop by stop file); the game's own
    end (WM_CLOSE input, the launcher's `FreeLibrary`/`ExitProcess` tail,
    `ExitProcess` as Windows ends a process); `scripts/lift/session.py`
    routes. Run `m_fe_sess` (route `frontend_pydna`, 522 s, no STOP, no new
    import shim): front end, Battles > Historical Battle > Pydna, the battle
    started, conceded and ended (phases 7, C and D) to its results screen,
    back to the front end, then its Quit: `DestroyWindow`,
    `PostQuitMessage(0)`, `entry_point` returns 0, exit code 0. Also
    `pydna_concede` (about 390 s) and `pydna_ai` (both sides computer
    players, no input, 1,931 s).
  - m-campaign: a grand campaign started through `user.script.txt` reaches
    its first tick (NewCampaignStarted `0x106bc068` at 305 s,
    FirstTickAfterNewCampaignStarted `0x106c3a5e` at 452 s) with the map
    presented; Rome's first turn is ended by scripted clicks and all 115 AI
    factions' turns run to Rome's second turn (FactionTurnEnd 116,
    FactionTurnStart 117, 271 BC on screen); the autosave goes to the run's
    private profile (6,780,888 bytes) and `campaign_load auto_save` loads it
    back to the campaign map. `--last-frame`, `--survey`, `--profile-from`,
    `save_compare.py`; `docs/gameplay_identity.md`: the sync logger writes no
    campaign sum in single player.
  - The gameplay record, `port/lifted_live/gameplay_ladder.json`
    (`gameplay_ladder.py`, apart from the start-up ladder, nothing compared):
    9 of 10 rungs reached (menu, the game's own quit, the front end's Quit,
    battle conflict and battle over from `m_fe_sess`; campaign world, turn
    end, save and load from the campaign runs). Not established:
    BattleCompleted (probe `0x10753e83`).
  - m-rungs: rungs 3-8 against the original's one record of 2026-11-30, from
    `watch_lifted.py --menu --dpi-aware 0` runs (`port/lifted_live/verify_rungs.json`):
    adapters (73 Direct3D lines) and device (74) the same, `gfx.log.txt` the
    same (13 lines). VFS, window, present and menu not compared, each
    difference classed in `docs/live_import_policy.md`, which lists every
    constant answer of the shims with file:line and callers
    (`scripts/test_live_import_policy.py` holds it to the shim table).
    Lifted run-to-run noise: none on any rung part (`rung_noise.py`, which
    refuses one run's records twice). The original's own noise is not
    measured: one record, and the stop note stood while the lane ran.
  - m-docs: README and progress on what the lifted build runs; the gate's
    NOT CHECKED lines as GitHub warnings; `docs/continuous_integration.md`
    names every gate step; the native CI jobs take `vcvars64.bat`'s
    environment from a script; capstone (and pefile for the OpenSSL check)
    named as the lifted tier's needs.
  - The integration: `work/module_map/` regenerated for m-cov's ledger
    (`c83f95a`). Every build gave `live.exe` and `lifted.dll` new SHA-256s, so
    the gate, which builds before its run, refused a watched record of the
    same commit made minutes before; both are now reproducible (`/Brepro`,
    `live.pdb` removed before the link; `3907fb5`). A watched run to the menu
    of that build (`watch_lifted.py --menu --dpi-aware 0 --front 0
    --fresh-profile`, `live.exe` `580797ad...`), then `gate.py --record` at
    `3907fb5`: all 19 steps passed in 462 s, every rung reached, 5 of 9
    compared (DLL init, `entry_point`, adapters, device, window; start-up
    10,922 import calls, `entry_point` 61,263, first thread 61,469, each
    identical with 0 dwords unexplained). TIME TO FIRST FRAME 116 s, the
    conflict probe at 281.271 s, 383 frames. The window rung is the same as
    the original's because Windows kept this run's window behind another, as
    it did the original's; for the same reason the run's frame rates (menu
    30.00 a second) are not valid for timing. The display mode was the same
    before and after.
- [x] Eight lanes (2026-12-01/02), merged on `lane/p-integ` in the order
  p-slots, p-native, p-perf, p-orig, p-rungs, p-cbattle, p-csave, p-docs:
  - p-slots: run slots (`3e47c84`). Up to N ordinary lifted runs share the
    machine; N is the `slots` of
    `%LOCALAPPDATA%\aeterna\live_lock\slots.json` (1 to 3; 1 when the file is
    absent or invalid; no environment variable sets it). Speed measurements,
    records compared with the original, gate runs and launches of the
    original take every slot: exclusive is the default and the mode of
    `gate.py`, `compare_orig.py`, `profile_live.py`, `run_original.py` and
    `watch_lifted.py`; `build_live.py --run`, `battle_ticks.py run`,
    `session.py run` and `live_lock.py run` take one shared slot unless given
    `--exclusive`, and a shared taker waits behind an earlier exclusive
    waiter. `status.json` and `summary.json` record `live_slot`, and
    `fps_report.py` and `battle_ticks.py bench` call a shared run's rates not
    valid for timing. A named event, mutex or semaphore of the guest is
    private to its `live.exe` (`0ec2ef0`): with the plain name the second of
    two shared runs stopped at the game's single-instance check (`0x100df2d7`;
    lane p-cbattle's run `cb5_route`).
  - p-native: `scripts/lift/verify_native.py`, the M4 admission gate
    (`e66b358`, gate step `native-admit`). A stand-in is admitted
    (`port/native/admitted.json`) when (a) its lifted fallback's inventory and
    hot ledger rows are verified (form exact) and the build compiles exactly
    those liftings, (b) `port/native/test_native32.c` holds the native core to
    the original bytes, (c) `test_native64.c` holds the stand-in to the lifted
    function under the live runner's protocol, (b) and (c) on 20,000
    randomised calls and on calls recorded from a replay run (`live.exe
    --native-capture`), and (d) the Pydna replay's 388 ticks are identical
    with the stand-ins off and on. `0x1156a650` and `0x1018ce70` are admitted
    and on by default (`live.exe --native 0` turns them off; this replaces
    `LIVE_NATIVE`). The pilot (`155525b`): `0x1156d710`, Creative Assembly
    render code that counts the grid cells a GPU read-back texture names
    (20.1% of the main thread's battle time in the conflict-phase profile),
    native in `port/native/tile_feedback.h`, admitted on all four parts; four
    deliberately broken versions are caught. Measured over ticks 280-387
    (means of two exclusive runs each): frames 10.59 to 13.53 a second
    (x1.278), battle ticks 8.79 to 6.37 a second (x0.725); the replay renders
    more frames per tick when frames are faster (355 against 240-260 frames
    to tick 387), and why ticks/s falls is not established. By the owner's
    decision of 2026-12-01 it is admitted but off by default (`b03b7c2`;
    `live.exe --native-on 1156d710` runs it).
  - p-perf: `live.exe --d3d11-check-unmaps 1` reads every mirrored dynamic
    buffer back after its `Unmap` and compares it with the guest's bytes
    (`2e39ed4`): 125,889 `Unmap`s (2.19 TB) of the Pydna replay, 0 differing
    bytes, so the `GetWriteWatch` account behind `WRITE_NO_OVERWRITE` copies
    is complete in a real battle. Guarded regions (`ff878db`) cut that cost
    from about 10 ms to about 1 ms a frame and raised frames 14-20%, but the
    replay's ticks fell from 8.8-9.3 to 6.1-6.4 a second (tick intervals of
    about two frames instead of one; why is not established), so they were
    reverted (`9c3eb71`). A profile of the 757-hot build
    (`battle_profile_hot2.tsv`) put 180 more battle-phase functions on the
    `/O2` list (`586ee54`, 937 in all, each verified by `live_verify.py hot`),
    and a lifted function now leaves by return instead of `lift_leave`
    (`9ebf21a`, `port/lifted_live/live_only.h`, the live build only). Pydna
    replay, ticks 280-387, machine exclusive, medians: `07a3288`'s build
    9.103 ticks/s and 10.37 fps (3 runs), 937 hot 9.759 and 10.75 (7), 937
    hot with leave by return 9.914 and 10.89 (7): +8.9% ticks/s and +5.0% fps;
    leave by return alone is about +1%, within the spread. All 19 timed runs
    matched `J_replay` on 388 of 388 ticks.
  - p-orig: every launch of the original starts windowed: the `-sptest`
    profile gets `gfx_fullscreen false;` (the preference the static
    initializer `0x100072d0` registers, default true, read at `0x100e96a5`),
    the launcher reads the display mode every 0.25 s and ends the game at
    once on a change (`e7935cd`, `5d75d25`). Changes NVIDIA App makes to the
    owner's own `preferences.script.txt` are logged, not refused (the owner's
    decision), and so are the values the battle loading screen's quote
    picker `0x10ca7c90` writes under `...\"Rome2"\Preferences\LoadingScreenQuotes`
    (`fc3bead`, the owner's answer of 2026-12-01); every other registry
    difference is refused. Two windowed menu runs (`20261201_195137`,
    `20261201_203345`) reached the menu in about 41 s with the display mode
    unchanged. The battle rung compared (`f001e9d`,
    `port/lifted_live/verify_battle.json`): the Pydna replay's ticks 0-387 of
    the original (run `20261201_212129`, windowed) and of the lifted build
    (`battle_ticks.py run --windowed --exclusive`) are identical, 388 of 388
    ticks and 5,738 entries, the conflict phase at tick 276 on both, no
    desync. The original played ticks 0-387 in about 14 s of file time
    (conflict ticks at 10.2 a second); the lifted conflict phase ran 6.05 a
    second in that run.
  - p-rungs: lifted comparison runs in the original's conditions
    (`watch_lifted.py --menu --original-conditions`: a game mirror of real
    folders and hard links, `game_mirror.py`; the window behind,
    `build_live.py --run --behind`; no DPI declaration; an empty profile;
    `--preferences-from` the preferences an original launch started on).
    `compare_rungs.py` leaves `steam_api.dll`'s own 2-line message out of the
    original's log, by the owner's decision of 2026-12-01 (`STEAM_API_RULE`).
    Run D compared VFS (`mods.log.txt` 108 lines and the first opens of the
    36 packs), window and menu (1,403 lines against 1,403) with the record of
    2026-11-30; runs E and F, on p-orig's preferences, compared those and
    adapters (73), device (74) and `gfx.log.txt` (13) with p-orig's two
    windowed runs, and original A against B and lifted E against F are the
    same in every compared part. Present is not
    compared: 4 hunks in every pair (12 original lines against 6 lifted), each
    needing an owner decision (`docs/live_import_policy.md`, "Windowed"):
    lines DXGI makes inside the game's `CreateSwapChain` and first `Present`
    (a per-program flip-model upgrade, `GameConfigStoreApp`), the bridge's
    `MakeWindowAssociation(NO_ALT_ENTER)`, and three original lines
    attributed to the `nvapi.dll` row. `scripts/lift/d3d_attribute.py` gives
    each Direct3D line the DXGI call it was made in.
  - p-cbattle: a battle of the campaign (`session.py --route
    campaign_battle`, run `cb7_route`, build `08e6743`): from the
    `t2_end_turn` autosave the army attacks Velathri, the pre-battle panel's
    Attack is taken (probe `0x110e9f04`), the battle reaches its conflict
    phase at 508.9 s and is conceded and ended from the defeat panel; the
    campaign is loaded again, its results panel dismissed, and the campaign
    tick passes BattleCompleted on at 889.0 s; whole in 980 s with no STOP.
    The campaign runs' three `E_INVALIDARG` lines are the 1x1 dynamic
    `CreateTexture2D` with a full mip chain that the original's menu shows
    too.
  - p-csave: a manual save through the Game Menu (route `campaign_save`;
    the panel's OK, probe `0x111ce72d`, at 562.0 s; SavingGame at 571.6 s;
    `save_games/csave.save`, 6,780,888 bytes, in the run's private profile)
    and its load through the front end (route `frontend_load`, from a copy of
    that profile: Campaigns > Load Campaign, the row, Load, probe
    `0x1125f65e` at 136.6 s; LoadingGame at 155.5 s; the loaded world's first
    tick at 306.0 s; no NewCampaignStarted). Two autosaves of the same input
    differ in a CHARACTER_DETAILS field that `0x107c9f30` alternates between
    `0xf6c806dd` and `0xf6c806de`, its phase drawn once per process from a
    `timeGetTime`-seeded generator: the game's own behaviour
    (`docs/gameplay_identity.md`).
  - p-docs: the README row "Live gameplay record" is written from its record
    (`gameplay_ladder.py --readme`, `--check`); the playable and handwritten
    rows reworded to the facts, numbers unchanged; "Roadmap after this phase"
    in Open work; `test_profile_live` skipped without capstone, so the CI
    Python jobs load the public suite (`e3b52c7`).
  - The gameplay record (`port/lifted_live/gameplay_ladder.json`): 14 of 14
    rungs reached; new are BattleCompleted, campaign battle and back on the
    campaign map (`cb7_route`), manual save and manual load.
  - The integration (lane p-integ, after `f6aa7dd` from `origin/main`):
    conflicts in `docs/lifted_tier.md` (the native stand-ins row: three,
    `1156d710` admitted and off by default), `docs/live_import_policy.md`,
    `scripts/lift/session.py`, `scripts/test_session.py` and
    `gameplay_ladder.py`'s rungs, each resolved by keeping both lanes'
    rows, routes and rungs. `live_hot_ledger.tsv` and `live_manifest.json`
    were made again by `live_verify.py hot` and `ledger`, and
    `gameplay_ladder.json` by its tool (14 of 14). `gameplay_ladder.py`
    reads another checkout's run log where it lies (`run_checkout`,
    `fbafed1`). The gate's `native-admit` step failed from the p-perf merge
    (`test_native64.c` changed) to `eafad6a`. Admission then failed on 1
    mismatch of `0x1156d710`, which 1 of 16 runs of the unchanged
    `test_native32.exe` repeats. A kind-4 case put grid 0's one cell over
    grid 0's own width, whose hits grew it onto its high half, so counts
    fell outside the case block, into whatever the process had mapped
    there (with the heap made to lie 0x40000 above the block: 4 of 4 runs
    differ). Kind 4 now aliases grids 1-7 only, with the same draws
    (`285918b`; 32 of 32 runs with 0 mismatches). The three stand-ins were
    admitted again (`eafad6a`: the replay's 388 ticks identical off and
    on), and the Pydna replay was compared with the original again, on
    this build (`f3feff5`). `gate.py --record` at `eafad6a`: every step
    passed, 433 s; 8 of 9 rungs compared (from 5: VFS, menu and battle
    new; first Present reached, not compared); TIME TO FIRST FRAME 106 s;
    the battle probe at 222.151 s; the display mode the same before and
    after (`a7c0ee0`). Ticks 280-387 of the integrated build: 9.940 a
    second (exclusive) and 10.074 (windowed, exclusive); both runs' frame
    rates are not valid for timing (8 and 9 Presents with the window
    behind).
- Native migration plan (approved by the owner on 2026-11-25; the plan text is
  kept outside the repository), where each milestone stands:
  - M1, the identity-mapped 4 GiB guest space: done (`1fc6895`). Guest
    address a is host address a in `[0x10000, 0xfffe0000)`
    (`reserve_guest_space` in `live_main.c`), and `GlobalMemoryStatusEx`
    reports the large-address-aware limits; the start-up comparison stays at
    0 dwords unexplained.
  - M2, the game's own threads: steps 1 to 6 done (`1fc6895`): a re-entrant
    `guest_call` (the gate's `re-entry` self-test, `5387eae`), a context per
    thread, LOCK-prefixed instructions as atomic forms in the live build
    only (`live_ops.py`), sync shims on the guest's own fields with
    `WaitOnAddress` (`live_sync.c`, `7c09dbe`; held against Windows by
    `test_live_sync.c`, the gate's `sync` step: 31 scenarios, 394 values),
    `g_lock`, `g_heap_lock` and `g_loader_lock` around the runner's tables,
    and `CreateThread` as host threads (34 worker threads in the ladder's
    run: 4 ended, 30 still running at its end).
    Step 7, calls compared per thread, is open: `compare_orig.py --entry`
    stops before the game's first `CreateThread`; its furthest stop is the
    main thread's first `_beginthreadex` (`0x1169b63d`, the gate's
    `first-thread` step). The original with its threads running is
    repeatable to the VFS line (`compare_orig.py --repeat`,
    `port/lifted_live/repeat_100e8e69.json`): the 25 threads the DLL starts
    make identical calls from run to run, and the main thread's 1,406,481
    calls differ only where the engine allocator calls `VirtualAlloc`
    (returning to `0x10123fbb`). `TryAcquireSRWLockExclusive` and
    `SleepConditionVariableSRW` (exclusive mode) are shimmed and tested
    against Windows (`0398988`); `check_atomic.py` (the gate's `atomic` step)
    holds the `live_lock_*` helpers to the locked instructions, also with
    eight threads on shared cells.
  - M3, exceptions and page protections: done (`070f13f`, merged as
    `95f91be`): `RaiseException` and `RtlUnwind` walk the guest `fs:[0]`
    chain, `VirtualProtect` applies to the host pages, and a host fault at a
    guest page becomes a guest exception. A C++ throw of the image
    (`net_socket_send`'s `CA::String`) reaches its catch block in the gate's
    `eh` self-test (`5387eae`; 35 checks passed at `54f73b1`). Gaps: no write
    to a read-only guest page is tested (no SEH vehicle for one was found in
    the image; a TODO in `live_main.c`); a handler that continues a
    noncontinuable exception stops the run where Windows raises
    `STATUS_NONCONTINUABLE_EXCEPTION`; registers the generated code had not
    stored when its access faulted are not recovered.
  - M4, the native tier and its pilot: the admission gate and a measured
    pilot exist. `scripts/lift/verify_native.py` (`e66b358`, gate step
    `native-admit`) admits a stand-in on its lifted fallback's verified
    ledger rows, both harnesses (against the original bytes and against the
    lifted function) on randomised and recorded calls, and the Pydna replay's
    388 ticks identical off and on (`port/native/admitted.json`). Three
    stand-ins are admitted: `0x1156a650` and `0x1018ce70` (`2538c25`; on by
    default since `e66b358`, `live.exe --native 0` turns them off; the hang
    behind the earlier `LIVE_NATIVE=1` default was the `PeekMessageW` shim's
    null message pointer, fixed in `6f0559d`), and the pilot `0x1156d710`
    (`155525b`), admitted but off by default by the owner's decision
    (`b03b7c2`, `--native-on 1156d710`): with it the replay's frames rose from
    10.59 to 13.53 a second and its ticks fell from 8.79 to 6.37 a second.
    Not started: structure headers, the adapter generator and a status axis
    for native functions.
  - M5, scale-out: not started. For the third-party code it would bind,
    `docs/lua_binding_audit.md` and `docs/libcurl_binding_audit.md` find
    upstream x64 Lua and libcurl replaceable at their API entries, given
    adapters.
  - M6, engine data above 4 GiB: not started; lifted code keeps 32-bit
    pointers, so it needs native code. What the engine asks of the address
    space, from the canonical decompilations of `0x10103220` and
    `0x10102350`: the second sets the flag `0x11af4229` when `ullTotalVirtual`
    of the `GlobalMemoryStatusEx` result the first caches at `0x11af4098` is
    above `0x80000000`; the runner's shim answers `g_vm_hi`, `0xfffe0000`
    unless `--mirror` is given, so the flag is set. Guest memory in the
    gate's battle run (`f9c5eb0`, 2026-12-01): at most 1,524 MiB reserved and
    1,320 MiB committed of the 4,095.8 MiB guest range; at the conflict probe
    `0x1018583f` 1,307.8 MiB reserved, 2,788.0 MiB free, the largest free run
    1,532.6 MiB. The runner heap carves blocks over 64 KiB in whole pages from
    the top: 94.0 MiB carved at most of 240 MiB (155.5 MiB before), 92.9 MiB
    held, 87.5 MiB of it Direct3D mirror shadows. Every run's `status.json`
    has these under `memory`.

## Type-recovery layers

Step 2 of the project: types, layouts, and ownership. The code-recovery agent
owns step 1, the shared `workspace/TW2` Ghidra database, and canonical export
publication. Each heading reads `Layer N — scope (date closed)`.

### Layer 1 — Guest layouts, incomplete types and owned strings (2026-11-03)

- Replaced 158 fabricated 64-byte types with incomplete declarations and
  preserved exact 3/5/6/7-byte and ten-byte x87 storage.
- Added fixed-width guest layouts, checked descriptor bridging, typed initial
  global snapshots, and original-byte contracts for 15 functions, 11 globals,
  nine vtable first slots, and ten instruction windows.
- Implemented native owned narrow/UTF-16 strings, deep-owned string vectors,
  an owning entity adapter, and typed linked-slot pool constructors.
- Added a warning-clean compile profile with real object generation. The
  historical 16 raw canonical roots still produce 228 syntax-profile warnings
  and are rejected by the strict profile with 232 front-end warnings.
- Verification: 74 focused Python tests passed; six native suites passed in
  both `/analyze` and AddressSanitizer builds.
- Details: [type recovery](docs/type_recovery.md),
  [verification record](port/recovered_types/verification.json).

### Layer 2 — Unit-card tag/helper boundary and nested containers (2026-11-03)

Target: the provisional unit-card tag/helper boundary and nested container
ownership.

- [x] Authenticate the helper call receivers, argument offsets, and cleanup
  boundaries against original bytes and retained analysis.
- [x] Recover the tag vector and nested element layouts without guessing
  unknown field meanings or widening guest address cells.
- [x] Implement deep-owned native copies and matching cleanup for the admitted
  tag/container domain, including failure rollback.
- [x] Correct or replace the provisional unit-card helper boundary where the
  evidence supports a concrete native implementation.
- [x] Extend provenance checks, compile with warnings as errors, and run
  analyzer/ASan and regression checks.
- [x] Record final results, supported domains, and remaining gaps here.

Implemented: exact 12/16/76/136-byte guest tag/vector records and
16/24/80/152-byte native projections; an opaque native tag owner that deep-copies
both string widths and both array levels. Verification passed 76 focused Python
tests and all seven native suites in both `/W4 /WX /analyze` and ASan profiles.
The new suite covers eleven allocation failure
positions at every raw alignment 0–7, captured allocators, independent copies,
embedded zeros, UTF-16 surrogate units, rejection before effects, and private
release authority despite corrupted published descriptor copies. Metadata uses
native extents; string payloads retain the verified allocation formulas.

Original-byte windows and a private REA/Ghidra analysis confirm `arg01+4` as the tag
source, `block+4` as the guest destination receiver, and the allocated attachment
block in ECX for `FUN_101350c0`. The corrected native callback uses typed vector
members at native offset 8, accepts the allocated attachment receiver, and
requests 24/288-byte native projection blocks rather than 16/232-byte guest
blocks. Missing callbacks suppress allocation. The original requests remain
separately recorded.

The registry now checks 18 original function bodies/stack returns, 11 initial
globals, nine vtable first slots, and twelve instruction windows. The UTF-16
copy helper's complete 15-instruction REA view confirms the outer string width.
The private session was saved and closed; the shared Ghidra project and step 1
exports were not modified by this layer. No callable virtual methods or
original destructor ordering are inferred from a vtable identity. Native
cleanup is explicit allocation pairing with full rollback.

Details: [tag copy map, evidence, and limits](docs/unitcard_tag_type_recovery.md),
[native owning API](port/recovered_types/owned_tag.h),
[verification record](port/recovered_types/verification.json).

### Layer 3 — Native ownership (2026-11-03)

- [x] Implement the attachment copy, including the observed `+0x50` word and
  accurate capacity/count order.
- [x] Recover and implement the word/pair append effects, shared index,
  normalization, fauna record layout, nested cleanup and capacity retention.
- [x] Authenticate the setup receiver and XML dependency; provide an explicit
  decoded-configuration boundary with a required configuration input.
- [x] Add the typed UTF-16 writer and compose recovered subobjects into a
  native owner with complete rollback and cleanup for this admitted domain.
- [x] Complete integration tests, independent review, original-byte checks,
  strict analyzer builds and ASan verification.

Implementation:

- Corrected the entity vector to capacity at guest `+0xb4`, count at `+0xb8`,
  and items at `+0xbc`. Added the observed `+0x50` scalar without increasing
  the 288-byte native projection; its previous alignment gap absorbed it.
- Added `rome2_owned_battle_entity_copy`, deep-copying the attachment's seven
  source strings, two reconstructed literal names, and nested string vector.
  Its suite covers all fifteen allocation failure positions at all alignments.
- Added word/pair vectors with observed doubling growth, captured allocation
  authority, alias-safe append, and the verified finite-domain SSE arithmetic
  order for pair normalization. The scalar suite covers sixteen allocation
  failure positions at all alignments.
- Added stable owners for 44-byte guest / 48-byte native fauna records,
  deep nested string copies, alias-safe append, and clear with retained
  capacity. Its suite covers twenty-two allocation failure positions at all
  alignments, source revocation, and private release authority.
- Added a distinct 472-byte native unit-card prefix with correctly typed
  vectors and UTF-16 text, plus an owning composition API. The integrated
  suite performs 1,228,292 checks, including factory failure injection at
  36 full-fixture positions, ten empty-parts positions and seven minimal
  positions; config replacement covers twelve positions and alias replacement
  eight, each across raw alignments 0–7. All 23 deliberately broken copies
  failed that suite; the unmodified control passed.

Verification: **82 focused Python tests passed; all twelve native suites passed
both `/W4 /WX /analyze` and ASan.** The original-byte registry now verifies
26 bodies/stack returns, twelve original data values, nine vtable first slots
and twenty instruction windows. Whole-repository regression status below is
historical and is not replaced by these focused results.

Independent review found two issues that were corrected and regression-tested:
publish new/empty unit-card views before release callbacks, and keep entity
liveness/release checks independent of published items/counts. A follow-up
review confirmed both fixes for supported inputs. The observer suite directly
reads cached views during text replacement, config replacement and fauna clear;
destruction invalidates cached views when it consumes the handle.

The eight additional helper bodies have been checked through REA/Ghidra. The
private session was saved and closed. The setup callback's receiver is a
pointer to a holder containing the unit-card pointer; it is not the unit-card
itself. XML resource parsing remains an explicit boundary: the new native
factory requires decoded configuration and rejects an omitted configuration.

The native factory accepts explicit decoded configuration, including an
explicit empty view. It returns `CONFIG_REQUIRED` without allocations when
configuration is omitted. It does not fabricate successful XML/resource I/O.
The legacy projection remains bounded and is separate from the new native owner.

Details: [ownership and evidence](docs/unitcard_ownership_recovery.md),
[native owning unit-card API](port/recovered_types/owned_unit_card.h),
[verification record](port/recovered_types/verification.json).

Claude Code workers used exact `claude-opus-5-5` with `xhigh` effort. After the
earlier quota reset, layer 3 used a test worker and a read-only reviewer, followed
by a review of the fixes. Root supplied binary interpretations, integrated the
work and independently ran the final builds. No alternate model was substituted.

### Layer 4 — Resource-backed setup for the admitted domain (2026-11-07)

- [x] Verify the existing PFH4 resource reader, owned XML frontend and
  `FUN_10141630` fauna decoder against retained original-image evidence.
- [x] Connect the default `Script/fauna_config.xml` path to the native owning
  unit-card factory using explicitly ordered archives.
- [x] Add setup with the observed clear-before-load state order from
  `FUN_101a97f0`; preserve the existing transactional reload API.
- [x] Test missing resources/root, malformed XML, retained capacity, captured
  allocators and every allocation-failure position at raw alignments 0–7.
- [x] Compare both factory and setup output against both installed fauna
  resources, including both explicit archive-priority orders.
- [x] Pass original-byte checks, optimized native tests and ASan; record the
  admitted scope and unresolved original-loader behavior.

The previous XML/resource item was partly implemented but not recorded here.
This pass verified that code and added the missing setup operation: the original
clears fauna count at `0x101a9860` before its default resource call at
`0x101a989b`. Native setup now clears before loading, leaves fauna empty on
ordinary load/allocation failure, retains outer capacity, and preserves other
card fields. The earlier reload continues to preserve old configuration on
failure. Resource failures remain explicit; full original quiet-failure and
exception behavior is not claimed.

Verification: all **60 local native tests** pass in both optimized and ASan
profiles; all **22 original-image contract tests** pass. The resource suite runs
**3,065,966 checks**, covering 52 factory / 46 reload / 46 setup allocation
failure positions at eight alignments. The independent asset oracle checks
every semantic word and climate byte of both shipped 13-record configurations
for factory and setup. The static registry verifies 46 function bodies, 57
globals, nine first vtable slots and 33 instruction windows.

The retained REA dossiers were hash-checked. This pass used local review;
the attempted DeepSeek review did not execute because authentication failed.
Shared Ghidra state and canonical exports were unchanged. Details and limits:
[resource-backed setup](docs/unitcard_resource_recovery.md),
[verification record](port/recovered_types/verification.json), and
[installed-asset identities](port/recovered_types/fauna_assets.json).

### Layer 5 — Explicit XML-node setup for the native domain (2026-11-07)

- [x] Verify the nonzero XML-node branch of `0x101a97f0` against retained REA
  evidence and an additional original-byte instruction window.
- [x] Decode every direct child of a selected native XML node without a
  filename or `fauna_config` parent-name lookup.
- [x] Validate document membership before mutation, deep-own decoded records,
  capture transient/card allocator policies independently, and retain the exact
  old backing on empty setup or later allocation failure.
- [x] Exercise every decoder/loading/card allocation-failure position at raw
  alignments 0–7, source-document destruction, fabricated/foreign nodes and
  callbacks that mutate the caller's allocator policy.
- [x] Strengthen resource setup tests for missing-entry fallback, stop-on-error
  archives, malformed/missing-root shadowing and allocation-free empty commit.

Both optimized and ASan profiles pass **61 local native tests**. The new XML-node
suite runs **311,049 checks**, with nine decoder/loading and eight card-owner
allocation-failure positions at eight alignments. The resource suite runs
**3,153,797 checks**, with the existing 52 factory / 46 reload / 46 setup failure
positions and nested strings in the old setup seed. All **23 original-image
contract tests** pass; the registry now verifies 34 instruction windows while
retaining the same 46 function bodies, 57 globals and nine first vtable slots.
Both installed-resource factory/setup comparisons continue to pass.
The clean public worktree passes **851 Python tests** on both 3.14 and 3.15,
with 252 expected private-evidence skips in each run.

Google Argon provided a read-only second review and identified useful test
gaps addressed here. The installed CLI rejected Max effort for Argon; its
highest available variant, `gemini-4-argon-high` with High effort, was used.
Review findings were checked against the source and retained binary evidence.
The focused filename-loader callback query returned no procedure at
`0x112b5110`; original loader failure behavior remains unresolved. Shared
Ghidra state and canonical exports were unchanged. The XML-node API accepts
native document views; it does not claim the original XML object ABI or exact
nonempty backing-allocation behavior. Details:
[setup recovery](docs/unitcard_resource_recovery.md) and
[verification record](port/recovered_types/verification.json).

### Layer 6 — XML loader policy and failure distinctions (2026-11-07)

- [x] Follow the 20-byte callback adapter into the original filename loader
  and recover nine focused function dossiers in one private REA session.
- [x] Distinguish normalized drive-rooted routing from file-existence or
  archive precedence; retain complete normalization/VFS policy as open work.
- [x] Establish direct-file open-failure return, continued buffer processing
  after failed/short reads, and import despite a false parser result.
- [x] Recover the legacy BOM byte filter without treating it as Unicode
  conversion; add a bounded in-place native helper.
- [x] Record the fixed-width XML state prefix and add a checked root-state
  reader with an explicit work budget and preserved output on failure.
- [x] Verify native path routing, byte preparation and linked readiness with
  original-byte contracts, optimized/ASan tests and independent Argon review.

The new policy suite runs **200,779 checks**, including every two-byte prefix
for the legacy filter, every raw readiness byte, a non-monotone unaligned chain,
all mapped-view truncations, cycles, work limits and address-space boundaries.
Both native profiles pass **62 local suites**, including installed-resource
comparisons. The clean public suite passes **856 tests** on Python 3.14 and
3.15, with 257 expected private-evidence skips. All **28 original-image tests**
pass; the registry verifies **55 function bodies, 57 globals, nine first vtable
slots and 45 instruction windows**.

The complete filename-loader assembly shows why blanket quiet-empty fallback
would be wrong: failed/short reads still reach byte preparation, and parser
failure does not suppress import of temporary nodes. Existing native resource
APIs retain explicit diagnostics. Direct-file open failure is a narrower
statically established quiet-empty case for a fresh destination. Missing VFS
entry behavior and exact partial-tree/exception outcomes remain open.

Argon reviewed the new helpers read-only using the highest installed Argon
High/High variant. Review suggestions were checked against assembly; an early
existence-based routing hypothesis was rejected. The private REA session was
closed, its 55-record bundle validated, and 12 new retained records hash-pinned.
Shared Ghidra state, canonical exports and frozen admission locks were unchanged.
See [XML loader recovery](docs/xml_loader_recovery.md) and the
[verification record](port/recovered_types/verification.json).

### Layer 7 — VFS dispatch, filename hash and table probing (2026-11-07)

- [x] Resolve the XML loader's secondary-interface slot to active/static
  targets and trace original hit branches omitted by pseudocode.
- [x] Establish ordinary active-miss empty-wrapper representation while
  preserving allocator, release and unwind limits.
- [x] Add a bounded dispatch observer that keeps guest code identities separate
  from native pointers and performs no original-code execution.
- [x] Port the alternating signed-byte/16-bit filename hash and circular
  name-table probing with checked views and an explicit probe budget.
- [x] Preserve match-before-empty semantics, full 32-bit key equality and the
  distinction between a matched NULL value and a missing key.
- [x] Extend function provenance to database-reported disjoint body ranges;
  retain actual code bytes and reject returns in gaps.

Both native profiles pass **64 local suites**, including installed-resource
comparisons. New dispatch/name suites run **2,459 / 134,705 checks**. All **37
focused contract tests** pass, and the clean public suite passes **865 tests**
on both Python versions with 264 expected private-evidence skips. The registry
verifies **72 function bodies, 63 globals, 12 first vtable slots and 62
instruction windows**. Two noncontiguous bodies exclude nine/three gap bytes.

Seventeen new function dossiers and a validated 28-record bundle support this
pass. The oversized constant-zero dossier was consumed through retained views
and complete export. A fresh private session was used after prior snapshot
reuse ended unexpectedly; prior records stayed intact. The session was closed.
Argon's read-only native review found no confirmed defect; hypotheses were
checked against assembly, including the always-successful memory-reader setup
and the real active hit branches. The release entry still lacks a decoded
procedure, so its raw bytes do not admit a release ABI or lifetime equivalence.

Native resource APIs retain explicit diagnostics. The new helpers observe
dispatch/name-table state; they do not construct managers, populate mounts,
open files, intern names or reproduce original locking/unwinding. Full mount
priority and normalization remain separate obligations. See
[VFS recovery](docs/vfs_recovery.md) and the
[verification record](port/recovered_types/verification.json).

### Layer 8 — VFS name-table assignment, duplicate suppression and archive-candidate comparison (2026-11-12)

- [x] Recover generic hash-table assignment `0x112ddee0` and adapt its
  fixed-capacity probing/write loop as `rome2_vfs_assign_name32`.
- [x] Preserve equal-key priority over the empty marker, write preflight before
  mutation, `TABLE_FULL` vs. `PROBE_LIMIT` distinction, and sentinel-query
  `matched_key` semantics.
- [x] Distinguish generic overwrite (`0x112ddee0`), loose-file cache
  old-entry slot-0 teardown and `NULL`-fallback assignment (`0x112b8830`), and
  archive-local first-equal-key duplicate suppression (`0x112a9560`).
- [x] Separate the global archive-name tree (`0x112c01f0` -> `0x12032a34`,
  `0x112c0250`) and archive-candidate resolver (`0x112ce0c0`) from the
  loose-file hash table (`0x112bbd10` -> `0x120329b4`).
- [x] Recover archive registration comparator installation (`0x112cfc10` ->
  `0x112e1500`) and directional relationship predicate checks (`0x112d59f0`)
  without overclaiming full dependency-graph or mount-order semantics.
- [x] Verify with an exhaustive small-table circular-distance oracle, strict
  `/W4 /WX /analyze` and ASan native builds, original-byte contracts, and
  independent Argon High code/assembly reviews.

Both native profiles pass **65 local suites**, including installed-resource
comparisons. The new assignment suite runs **346,378 checks**, covering all
three-key states of 1-to-5-slot tables across all start indices, probe budgets,
sentinel/zero queries and zero/nonzero values, plus alignment residues 0–7,
truncations, key-only collisions, minimally mapped selected slots, full-table
replacement and 32-bit endpoints. All **41 focused contract tests** pass, and
the clean public suite passes **869 tests** on Python 3.14 and 3.15 with 269
expected private-evidence skips each. The registry verifies **81 function
bodies, 68 globals, 14 first vtable slots and 90 instruction windows**.

Fourteen new REA records (nine function dossiers and five data reads) were
added in a resumed private session on top of the 28-record Layer 7 snapshot,
producing a validated 42-record bundle and closed session snapshot. Argon High's
read-only native code review and original-assembly review both found no
confirmed defect or overclaim. Shared Ghidra state, canonical exports and
frozen admission locks were unchanged. See [VFS recovery](docs/vfs_recovery.md)
and the [verification record](port/recovered_types/verification.json).

### Layer 9 — Archive-name tree search, string-key ordering, winning-archive resolution and dependency-graph walk (2026-11-12)

Target: trace the two-level archive lookup in `0x112ce0c0` (`0x112c0250` ->
`0x112ce0f2` -> `0x112c1130`), the name-entry less-than comparator chain
(`0x101206f0` -> `0x100f2fe0` -> `0x100f7040`), tree/candidate-set sentinel
initialization (`0x112a7550`, `0x112a7690`), and the dependency-graph lookup
and reachability routines (`0x112d4fa0`, `0x112a77b0`, `0x112afff0`,
`0x112b5090`).

Completed deliverables:
- [x] Opened a private REA session from the Layer 8 snapshot (`out/vfs-layer9-20261112/`)
  and recovered 12 new records (9 function dossiers for `0x101206f0`,
  `0x100f2fe0`, `0x100f7040`, `0x112a7550`, `0x112a7690`, `0x112d4fa0`,
  `0x112a77b0`, `0x112afff0` and `0x112b5090`, plus 3 global reads for
  `0x12032950`, `0x12032a40` and `0x12032a58`), producing a validated 54-record
  evidence bundle and closed session snapshot.
- [x] Added fixed-width guest layouts in `port/recovered_types/guest32_layouts.h`
  for `rome2_vfs_tree_header_layout32` (`8` bytes), `rome2_vfs_tree_node_prefix32`
  (`24` bytes), `rome2_vfs_candidate_set_layout32` (`12` bytes), and
  `rome2_vfs_candidate_node_prefix32` (`20` bytes).
- [x] Implemented bounded native helpers `rome2_vfs_compare_name_less32` and
  `rome2_vfs_search_archive_tree32` in `port/recovered_types/vfs_archive_tree.h`
  and `vfs_archive_tree.c`, preserving `lhs == 0` asymmetry (`(0, 0) -> true`),
  signed-byte lexicographic order, lower-bound traversal with explicit step/byte
  budgets, and optional winning-archive table descriptor resolution
  (`[winner + 0x10] + 4`).
- [x] Verified **66 native test suites** across both `/W4 /WX /analyze` and ASan
  profiles, with `rome2_vfs_archive_tree_tests` executing **134,286 checks**.
- [x] Extended `port/recovered_types/contracts.json` to **90 functions, 71
  globals, 14 vtables and 110 instruction witnesses**, verified by **44 focused
  contract tests** in `scripts/test_type_recovery_contracts.py` and **872 clean
  public tests** (with 272 expected private-evidence skips) on Python 3.14 and
  Python 3.15.

### Layer 10 — Archive dependency-graph reachability, candidate priority comparator, and tree/registration callees (2026-11-12)

Target: close the exact semantics and native helper coverage of the archive
dependency graph and candidate priority comparator (`0x112e1500` -> `0x112d59f0`
-> `0x112b5090` -> `0x112afff0`), including narrow-string data resolution
(`0x10101a40`) and RB-tree iterator traversal (`0x112ac2d0`), while recovering
the archive-registration tree/candidate insertion and pack-resolution callees
from `0x112cfc10` (`0x112a4c00`, `0x112bb620`, `0x112a4320`, `0x112a30b0`,
`0x112d4cc0`, `0x112d4de0`, `0x112c13f0`, `0x112dd6b0`).

Completed and verified:
- [x] Opened a private REA session reusing the closed Layer 9 snapshot
  (`out/vfs-layer10-20261112/session.rea.json`) and recovered all 10 target
  function dossiers (`0x10101a40` via `inspect_analysis_view` and validated
  bundle record after `resource_constraint`) and 3 global reads (`0x12032944`,
  `0x12032960`, `0x1173dfac`), validating the 70-record evidence bundle
  (`54` reused Layer 9 + `13` new primary + `3` extra views).
- [x] Verified and locked fixed-width 32-bit layouts in `port/recovered_types/guest32_layouts.h`:
  `rome2_vfs_dep_bucket_pair32` (8 bytes), `rome2_vfs_dep_hashmap_layout32`
  (32 bytes), `rome2_vfs_dep_graph_node_prefix32` (36 bytes),
  `rome2_vfs_dep_edge_node_prefix32` (28 bytes), and
  `rome2_vfs_archive_candidate_prefix32` (32 bytes).
- [x] Implemented bounded C17 helpers `rome2_vfs_string8_equals32` (`0x100f28a0`),
  `rome2_vfs_dep_hashmap_find32` (`0x112afff0`), `rome2_vfs_dep_edge_next32`
  (`0x112ac2d0`), `rome2_vfs_dep_reachable32` (`0x112d59f0` -> `0x112b5090`), and
  `rome2_vfs_compare_archive_candidates32` (`0x112e1500`) in
  `port/recovered_types/vfs_dependency_graph.h/.c` with explicit hash-chain,
  RB-tree step, DFS depth (`<= 64`), total visit, and string-byte budgets
  (failing closed with `ROME2_VFS_DEP_STEP_LIMIT` on cycles).
- [x] Verified `test_vfs_dependency_graph.c` (`127 checks passed` covering signed/high-byte
  `string8` equality, hash collision chains stopping after `last`, unbalanced 7-node
  RB-tree in-order traversal and bounded step limits, DAGs/diamonds/cycles, lazy
  `pack_props` `0x1c & 0xf` tie-breaking, alignment residues 0–7, and truncations),
  passing **67/67** native suites under `/W4 /WX /analyze` and ASan (`ROME2_TYPES_ASAN=ON`).
- [x] Extended `port/recovered_types/contracts.json` (`100` functions, `74` globals,
  `14` vtables, `127` instruction witnesses, verified under original binary) and
  `scripts/test_type_recovery_contracts.py` (`45` tests OK), ran clean public-checkout
  suites on Python 3.14 & Python 3.15 (`873` tests run, `273` skipped, `OK`), and
  updated `docs/vfs_recovery.md`, `progress.md`, `README.md`, and `verification.json`.

### Layer 11 — Archive registration (`0x112cfc10`) orchestration, precondition gates, and candidate-set insertion policy (2026-11-12)

Target: recover the remaining callees of `0x112cfc10` and `0x112bb620`/`0x112a4320`
(`0x112a37b0`, `0x112a3c90`, `0x112a4230`, `0x112a27c0`, `0x112c0b20`,
`0x112a20b0`, `0x112a4470`, `0x112a5840`, `0x112c0bb0`, `0x101028f0`,
`0x10121690`, `0x112c9ad0` containing `0x112ca9d0`), lock the exact `0x112cfc10`
registration precondition and error-code semantics (`0` eligible/registered, `1`
already mounted in `0x12032a1c`, `2` blacklisted in `0x12032a40+0x10`, `3`
absent from open-pack hash table `0x120329e0`, `8` new-key insert rejected when
`param_2 != 0`), and build a bounded native C17 adaptation of the registration
precondition and candidate-set insertion/winner selection policy.

Completed and verified:
- [x] Opened a private REA session reusing the closed Layer 10 snapshot
  (`out/vfs-layer11-20261112/session.rea.json`) and recovered all 12 target
  procedures (`0x101028f0` and internal anchor `0x112ca9d0` -> `0x112c9ad0`
  via `inspect_analysis_view` and validated bundle records after direct MCP
  `resource_constraint`) plus 3 global reads (`0x120329e0`, `0x12032a1c`,
  `0x12032a8c`), validating the **91-record** evidence bundle (`70` reused Layer 10
  + `15` new primary + `6` extra views).
- [x] Inspected exact assembly and call sites confirming RB-tree allocation,
  hint-insert, unique-insert, and post-order deletion (`0x112a37b0`, `0x112a3c90`,
  `0x112a4230`, `0x112a4470`, `0x112a27c0`), open-pack & name-table slice
  iterators (`0x112c0b20`, `0x112c0bb0`), `FxName` accessors (`0x101028f0`,
  `0x10121690`), archive-name tree constructor (`0x112a20b0`), keyed lookup
  dispatcher (`0x112a5840`), `FUN_112c9ad0` (`0x112ca9d0`), and `0x112cfc10`'s
  `1 -> 2 -> 3 -> 0` precondition gates + `cStack_48`/`param_2` (`8`) + leftmost
  winner displacement checks.
- [x] Locked `rome2_vfs_open_pack_slot_layout32` (`0x14` bytes) and
  `rome2_vfs_open_pack_table_layout32` (`0x14` bytes) in
  `port/recovered_types/guest32_layouts.h` and implemented bounded C17 helpers
  `rome2_vfs_open_pack_find32` (`0x112c13f0`), `rome2_vfs_blacklist_contains32`
  (`0x112a4c00`), `rome2_vfs_check_registration_preconditions32` (`1/2/3/0`), and
  `rome2_vfs_probe_candidate_insert32` (`0x112cfc10` + `0x112a30b0` + `0x112e1500`
  + code `8` + `head->left` winner displacement) in
  `port/recovered_types/vfs_archive_register.h/.c`.
- [x] Verified `test_vfs_archive_register.c` (`119 checks` passed covering
  single-wrap open-pack collision probing, `STEP_LIMIT`, `INVALID_STATE` /
  `RANGE_ERROR` output preservation, strict `1 -> 2 -> 3 -> 0` precondition
  precedence, alignment residues 0–7, empty/winner-displacing/middle/tied
  candidate probing, and `only_update_existing` code `8`), passing **68/68**
  native suites under `/W4 /WX /analyze` and ASan (`ROME2_TYPES_ASAN=ON`).
- [x] Extended `port/recovered_types/contracts.json` (`112` functions, `77` globals,
  `14` vtables, `143` instruction witnesses, verified under original binary) and
  `scripts/test_type_recovery_contracts.py` (`46` tests OK), ran clean
  public-checkout suites on Python 3.14 & Python 3.15, and updated
  `docs/vfs_recovery.md`, `progress.md`, `README.md`, and `verification.json`.

### Layer 12 — `0x112cfc10` archive carrier (`0x112a9560`), path normalization & remaining RB-tree callees (2026-11-12)

Target: recover the next batch of `0x112cfc10` callees (`0x112a9560`,
`0x101206e0`, `0x1011fdd0`, `0x1011fe40`, `0x101141f0`, `0x10113c10`,
`0x100f2610`, `0x10cb8f10`, `0x112a24f0`, `0x112a2e80`, `0x112a3570`,
`0x112a3a50`) and globals (`0x12032a34`, `0x12032a7c`, `0x117df544`), lock
`0x112cfc10`'s `0x20`-byte archive-carrier layout, name-table iteration, path
normalization (`"\\"`), and recursive dependency-closure `0/1` gate, and
validate bounded C17 helpers.

- [x] **REA Evidence Extraction (`out/vfs-layer12-20261112/`)**: Reused closed
  Layer 11 snapshot (`out/vfs-layer11-20261112/session.rea.json`) and closed
  `out/vfs-layer12-20261112/session.rea.json` with **105** validated evidence
  records (`91` reused + `14` new across all 12 procedures and 4 data reads
  including UTF-16LE `L"vfs_log_level"` at `0x117df544`).
- [x] **Layouts & Native C17 Helpers**: Refined
  `rome2_vfs_archive_candidate_prefix32` (`+0x00 pack_props`, `+0x04 name_table`,
  `+0x14 archive_name`) and added `rome2_vfs_pending_entry_vec_layout32` (`12`
  bytes at `0x12032a7c..0x12032a84`) in `port/recovered_types/guest32_layouts.h`,
  and implemented `rome2_vfs_archive_leaf_name`, `rome2_vfs_entry_dir_prefix`,
  `rome2_vfs_carrier_pack_props_gate32`, `rome2_vfs_carrier_next_nonempty_slot32`,
  `rome2_vfs_collect_pending_deps32`, and `rome2_vfs_dep_status_acceptable` in
  `port/recovered_types/vfs_archive_mount_step.h/.c`.
- [x] Verified `test_vfs_archive_mount_step.c` (`63 checks` passed with
  output-preservation invariants on overflow/limit errors), passing **69/69**
  native suites on `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] Extended `port/recovered_types/contracts.json` (**122** functions, **78**
  globals, **14** vtables, **157** instruction witnesses) and
  `scripts/test_type_recovery_contracts.py` (**47** contract tests OK),
  clean-public Python 3.14 & Python 3.15 suites, and updated
  `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 13 — Pack Entry Vtable `0x118976c0`, Winner Notification `+0x34` & `0x112a9560` Stream/Pool Callees (2026-11-12)

- [x] **REA Evidence Extraction (`out/vfs-layer13-20261112/`)**: Inspected
  `0x118976c0` (64B pack-entry vtable including non-procedure slots `+0x04`
  `0x112d3270` and `+0x34` `0x112d2900` confirmed via `resolve_containing_procedure`
  + `read_bytes`) and `0x1189a434` (32B archive-name entry vtable), and recovered
  `0x100d12b0`, `0x100f16b0`, `0x100f1bb0`, `0x101155a0`, `0x10115530`,
  `0x101146c0`, `0x101157c0`, `0x101048f0`, `0x10106120`, `0x103282b0`, and
  `0x112e1560` (**131** validated records in closed `out/vfs-layer13-20261112/session.rea.json`).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_pack_props_prefix32`
  (`0x44` bytes) and `rome2_vfs_pack_entry_layout32` (`0x28` bytes) in
  `port/recovered_types/guest32_layouts.h`, implemented `rome2_vfs_decode_pack_index_record`,
  `rome2_vfs_pack_props_read_prefix32`, `rome2_vfs_entry_read32`, and
  `rome2_vfs_entry_notify_winner32` in `port/recovered_types/vfs_pack_entry.h/.c`,
  and verified `test_vfs_pack_entry.c` (**61 checks** passed) across **70/70**
  native suites under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**133** functions, **79** globals, **15** vtables, **168** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**48** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 14 — Remaining `0x112a9560` Non-CRT Callees & Full `0x118976c0` Pack-Entry Vtable Slots (2026-11-12)

- [x] **REA Evidence Extraction (`out/vfs-layer14-20261112/`)**: Recovered the remaining
  non-CRT `0x112a9560` callees (`0x100f3880` IAT `GetLastError` thunk, `0x10102f50`
  aligned heap buffer wrapper) and all remaining 13 virtual dispatch slots of `0x118976c0`
  (`+0x00`, `+0x08..+0x0c`, `+0x14..+0x30`, `+0x38..+0x3c`) on top of
  `out/vfs-layer13-20261112/session.rea.json` (**152** validated records in closed
  `out/vfs-layer14-20261112/session.rea.json`; high-fanout CRT heap/SEH thunks
  `0x100fcc50`/`0x100fcc80`/`0x11683*` deferred from cumulative bundle export).
- [x] **Layouts & Native C17 Helpers**: Promoted `+0x20` (`stream_state`) in
  `rome2_vfs_pack_entry_layout32` (`guest32_layouts.h` & `vfs_pack_entry.h/.c`),
  implemented `rome2_vfs_plan_aligned_alloc`, `rome2_vfs_entry_clamp_slice32`,
  `rome2_vfs_entry_has_per_entry_meta32`, and `rome2_vfs_entry_read_stream_info32` in
  `port/recovered_types/vfs_pack_stream.h/.c`, and verified `test_vfs_pack_stream.c`
  (**155 checks** passed; `test_vfs_pack_entry.c` **61 checks** passed) across **71/71**
  native suites under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**141** functions, **79** globals, **15** vtables, **180** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**49** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 15 — Archive-Name Disposer Vtable `0x1189a434`, Base Vtable `0x11849278`, VFS Mutex/Global Map `0x112bff80`/`0x112e32b0`, & Pool Slabs (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer15-20261113/`)**: Read base pack-entry
  vtable `0x11849278` (60B/15 slots + 12 xrefs) alongside `0x118976c0` (`0x112a9963`),
  recovered the `0x1189a434`/`0x1189a444` handlers (`0x112afd00`, `0x112afbf0`,
  `0x112acd70`, `0x10128c50`, `0x112afcd0`, `0x1090bb10`, `0x112acd30`, `0x112afd30`),
  VFS mutex singleton (`0x112bff80` -> `0x12032b10`), global UTF-16LE registry table
  (`0x112c02e0` / `0x112e32b0` -> `0x12032bf4`), virtual-base setting resolver
  (`0x11346530`), freelist pool singletons (`0x10106000` / `0x10106060` / `0x101060c0`),
  and `0x1c`-stride slab initializer `0x10328250` on top of
  `out/vfs-layer14-20261112/session.rea.json` (**174** validated records in closed
  `out/vfs-layer15-20261113/session.rea.json`: `152` reused Layer 14 + `22` new).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_freelist_pool_header32`,
  `rome2_vfs_slab_descriptor32`, `rome2_vfs_archive_name_disposer32`,
  `rome2_vfs_mutex_box32`, and `rome2_vfs_global_map32` in `guest32_layouts.h`,
  implemented bounded C17 helpers in `port/recovered_types/vfs_pool_slab.h/.c`, and
  verified `test_vfs_pool_slab.c` (**45 checks** passed) across **72/72** native suites
  under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**154** functions, **87** globals, **16** vtables, **187** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**50** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 16 — Pack-Entry Site `0x112a9963`, Base Concrete Slots `0x11849278`, Quota Tracker, RB Sentinel/Recycler & Global Map Probe (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer16-20261113/`)**: Resolved
  `0x112a9963` inside `0x112a9560`, recovered base vtable `0x11849278` concrete
  slot `+0x30` (`0x10f9f6e0`) + non-procedure slots (`0x10fa1340`, `0x10f9faa0`,
  `0x10f9fae0`) and vtable `0x1189a454` slot `+0x00` (`0x112afca0`), iostream
  wchar_t helpers (`0x113492c0`, `0x11347360`), per-thread VFS quota tracker
  (`0x112a45c0`), stream slice/open wrappers (`0x112aa5d0`, `0x112ba6c0`),
  `pack_props` 28B header reader (`0x112a9bc0`), root scan/mount initializer
  (`0x112b5730`), RB sentinel singleton (`0x112e3eb0`), recursive RB recycler
  (`0x10cf4d20`), and fresh `0x100d79c0` probe on top of
  `out/vfs-layer15-20261113/session.rea.json` (**195** validated records in closed
  `out/vfs-layer16-20261113/session.rea.json`: `174` reused Layer 15 + `21` new).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_pack_header_wire32`,
  `rome2_vfs_rb_sentinel_node32`, `rome2_vfs_quota_frame32`, and
  `rome2_vfs_stream_slice_view32` in `guest32_layouts.h`, implemented checked
  C17 helpers in `port/recovered_types/vfs_quota_map.h/.c`, and verified
  `test_vfs_quota_map.c` (**25 checks** passed) across **73/73** native suites
  under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**164** functions, **93** globals, **17** vtables, **197** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**51** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 17 — Unpinned Direct VFS Callees of Root Scan, Per-Thread Quota, Stream Openers & `pack_props` (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer17-20261113/`)**: Recovered all 11
  remaining unpinned direct VFS callees of Layers 12–16 (`0x112d4160`, `0x112d4c50`,
  `0x112baf90`, `0x112b5450`, `0x112a4e10`, `0x112e3db0`, `0x101f4f90`, `0x112cbe10`,
  `0x112a7ae0`, `0x112a94d0`, `0x112bb790`) plus static descriptors `0x1173f1f0` and
  `0x1173dad0` on top of `out/vfs-layer16-20261113/session.rea.json` (**208**
  validated records in closed `out/vfs-layer17-20261113/session.rea.json`: `195`
  reused Layer 16 + `13` new).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_ref_pack_block_header32`,
  `rome2_vfs_open_bucket_map32`, `rome2_vfs_open_bucket_slot32`,
  `rome2_vfs_thread_node32`, `rome2_vfs_post_scan_table32`,
  `rome2_vfs_stream_wrap_a32`, and `rome2_vfs_stream_wrap_b32` in
  `guest32_layouts.h`, implemented checked C17 helpers in
  `port/recovered_types/vfs_scan_mount.h/.c`, and verified `test_vfs_scan_mount.c`
  (**32 checks** passed) across **74/74** native suites under `/W4 /WX /sdl /GS
  /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**175** functions, **101** globals, **20** vtables, **204** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**52** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 18 — `0x1189a424` / Stream Wrapper Vtable Slots, Bucket Rehash `0x112d9e20` & `0x112bb790` Dependency Sub-Callees (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer18-20261113/`)**: Recovered
  `0x1189a424` slots (`0x112afce0` tail-jump, `0x112acd50` `0x50`B scalar dtor),
  `0x118977ec`/`0x11897790` leading slots (`0x112acde0`, `0x112d8d30`,
  `0x112ad0f0`, `0x112d8e20`), bucket-map rehash helper (`0x112d9e20`), and all
  10 remaining Layer 17 non-CRT callees (`0x112a2760`, `0x112a4090`, `0x112a4b60`,
  `0x112a59c0`, `0x112a7700`, `0x112af270`, `0x112be300`, `0x112d57f0`,
  `0x112ddb30`, `0x112e3ae0`) plus vtable reads (`0x1189a424`, `0x118977ec`,
  `0x11897790`) on top of `out/vfs-layer17-20261113/session.rea.json` (**231**
  validated records in closed `out/vfs-layer18-20261113/session.rea.json`: `208`
  reused Layer 17 + `23` new).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_dep_rb_node32` (`40`B),
  `rome2_vfs_cycle_rb_sentinel32` (`28`B), `rome2_vfs_ref_block_vtable32` (`16`B),
  and `rome2_vfs_stream_wrap_vtable_prefix32` (`32`B) in `guest32_layouts.h`,
  implemented checked C17 helpers in `port/recovered_types/vfs_dep_rehash.h/.c`,
  and verified `test_vfs_dep_rehash.c` (**23 checks** passed) across **75/75**
  native suites under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**188** functions, **106** globals, **20** vtables, **216** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**53** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 19 — Deep VFS Leaf/Mutation Sub-Callees of Layer 18 (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer19-20261113/`)**: Recovered all 15
  remaining unpinned `0x112...` sub-callees of Layer 18 (`0x112a21f0`, `0x112a25b0`,
  `0x112a2810`, `0x112a3320`, `0x112a5ce0`, `0x112ab310`, `0x112ab420`,
  `0x112ac430`, `0x112afc10`, `0x112afd50`, `0x112b0070`, `0x112b41a0`,
  `0x112cd780`, `0x112d8550`, `0x112dbe10`) plus globals `0x11745c98`, `0x1177ddbc`,
  `0x1172f1f0`, `0x1172f1f4` on top of `out/vfs-layer18-20261113/session.rea.json`
  (**246** validated records in closed `out/vfs-layer19-20261113/session.rea.json`:
  `231` reused Layer 18 + `15` new).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_stream_handle_box32` (`20`B)
  and `rome2_vfs_bucket_vec_header32` (`12`B) in `guest32_layouts.h`, implemented
  checked C17 helpers in `port/recovered_types/vfs_rb_bucket_ops.h/.c`, and verified
  `test_vfs_rb_bucket_ops.c` (**21 checks** passed) across **76/76** native suites
  under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**203** functions, **110** globals, **20** vtables, **224** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**54** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 20 — Stream-Wrapper Vtable Slots `+0x08..+0x1c` & RB Rotate/Iterator Leaves (2026-11-13)

- [x] **REA Evidence Extraction (`out/vfs-layer20-20261113/`)**: Recovered all 10
  remaining slots `+0x08..+0x1c` of stream-wrapper vtables `0x118977ec` &
  `0x11897790` (`0x10190580`, `0x100e22c0`, `0x112da9f0`, `0x112c8b80`,
  `0x112d9860`, `0x112badf0`, `0x112dab00`, `0x112c8bc0`, `0x10369160`,
  `0x112baef0`) plus the 5 RB rotate/iterator leaf helpers from Layer 19
  (`0x112a2470`, `0x112b0710`, `0x112b0760`, `0x112b0780`, `0x112b07a0`) on top of
  `out/vfs-layer19-20261113/session.rea.json` (**267** validated records in closed
  `out/vfs-layer20-20261113/session.rea.json`: `246` reused Layer 19 + `21` new =
  `9` `analyze_function` + `6` paired `resolve_containing_procedure`/`read_bytes`).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_stream_view_box32` (`8`B),
  `rome2_vfs_stream_state_prefix32` (`16`B), and `rome2_vfs_rb_tree_head32` (`8`B)
  in `guest32_layouts.h`, implemented checked C17 helpers in
  `port/recovered_types/vfs_stream_wrap_ops.h/.c`, and verified
  `test_vfs_stream_wrap_ops.c` (**18 checks** passed) across **77/77** native
  suites under `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Extended `port/recovered_types/contracts.json`
  (**218** functions, **110** globals, **20** vtables, **233** instruction witnesses),
  `scripts/test_type_recovery_contracts.py` (**55** contract tests OK on Python 3.14 & 3.15),
  clean-public Python suites, `docs/vfs_recovery.md`, `progress.md`, and `verification.json`.

### Layer 21 — Deferred VFS Sub-Callees, Stream-Wrapper Open Slots & Ref-Block Destructors (2026-11-14)

- [x] **REA Evidence Extraction (`out/vfs-layer21-20261114/`)**: Recovered all 13 Layer 21 VFS procedures and virtual slots (`0x112a2660`, `0x112a2910`, `0x112a3ee0`, `0x112ac1a0`, `0x112accd0`, `0x112acd50`, `0x112acd70`, `0x112be350`, `0x112c0c60`, `0x112cd4c0`, `0x112d8c50`, `0x112d8d30`, `0x112d8e20`) on top of `out/vfs-layer20-20261113/session.rea.json`, closing `out/vfs-layer21-20261114/session.rea.json` (`281` validated evidence records = `267` Layer 20 + `14` net new unique evidence IDs across `18` retained envelopes: `8` `analyze_function` + `5` `resolve_containing_procedure` + `5` `read_bytes` length=320). Verified `0x112a2910` has a `1`B `0x90` NOP gap at `0x112a2a1f`.
- [x] **Layouts & Native C17 Helpers**: Locked 4 fixed-width guest32 structs (`rome2_vfs_adj_hash_node32` 36B, `rome2_vfs_recursive_mutex_prefix32` 8B, `rome2_vfs_u32_ptr_vec32` 12B, `rome2_vfs_flag_chain_node32` 8B) in `port/recovered_types/guest32_layouts.h`, implemented 7 checked helpers (`rome2_vfs_adj_hash_can_allocate32`, `rome2_vfs_decode_adj_hash_node32`, `rome2_vfs_u32_vec_plan_push32`, `rome2_vfs_state_wait_plan32`, `rome2_vfs_stream_wrap_check_open_reentry32`, `rome2_vfs_clear_flag_chain_bounded`, `rome2_vfs_ref_block_delete_size32`) in `port/recovered_types/vfs_adj_open_ops.h/.c`, and verified **20 checks** in `test_vfs_adj_open_ops.c` plus **78/78** native suites on `/W4 /WX /sdl /GS /guard:cf /analyze` (`5.84s`) and ASan (`5.61s`) with zero warnings.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **231 functions, 113 globals, 20 vtables, and 241 instruction witnesses** in `port/recovered_types/contracts.json`, added `test_adj_hash_stream_open_and_ref_dtor_contracts` and `"112a2910": [1]` gap verification to `scripts/test_type_recovery_contracts.py` (**56** contract tests passing on Python 3.14 & 3.15), verified **884** public tests (`284` skipped) in clean checkout on Python 3.14 & 3.15, updated `docs/vfs_recovery.md` and `port/recovered_types/verification.json` (`layer21`, `82` source identities), and committed cleanly.

### Layer 22 — Stream Handle-Box & View-Map Callees, Pack-Entry Vtable `0x118976c0` Completion & Ref-Block Destructors (2026-11-14)

- [x] **REA Evidence Extraction (`out/vfs-layer22-20261114/`)**: Recovered all 16 Layer 22 targets (`0x112afb90`, `0x101d9910`, `0x116835d7`, `0x112a7860`, `0x10102f90`, `0x112e1830`, `0x10e13a60`, `0x10115900`, `0x112ad1b0`, `0x112d3270`, `0x112e0d80`, `0x112c9540`, `0x112afd00`, `0x112accf0`, `0x112acd10`, `0x112acd30`) over `out/vfs-layer21-20261114/session.rea.json` (`302` closed/validated records = `281` reused Layer 21 + `18` primary new IDs [`7` direct `analyze_function`, `1` `fn-116835d7-bundle-record.json`, `8` `read_bytes(768)`, `2` new `resolve_containing_procedure`] + `3` `inspect_analysis_view` extras for `0x116835d7`, with `6` resolve IDs reused from Layer 18).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_state_ref_block32` (`44`B), `rome2_vfs_pack_telemetry_mgr32` (`108`B), and `rome2_vfs_pack_vtable_76c0_prefix32` (`40`B) with `_Static_assert` checks in [guest32_layouts.h](port/recovered_types/guest32_layouts.h); implemented bounded helpers in [vfs_view_map_ops.h](port/recovered_types/vfs_view_map_ops.h) / [vfs_view_map_ops.c](port/recovered_types/vfs_view_map_ops.c) with **21 checks** passing in [test_vfs_view_map_ops.c](port/recovered_types/test_vfs_view_map_ops.c) and **79/79** CTest suites passing on `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **247 functions, 119 globals, 24 vtables, and 253 instruction witnesses** in [contracts.json](port/recovered_types/contracts.json) (`rea_layer22_evidence`), verified **57** contract tests on Python 3.14 and 3.15, updated [vfs_recovery.md](docs/vfs_recovery.md), verified **885** clean-public Python tests (`285` skipped) on Python 3.14 and 3.15, and locked **85** normalized source hashes in [verification.json](port/recovered_types/verification.json).

### Layer 23 — Stream-State Inner Vtables `0x118977bc`–`0x118977e0`, Async View-Map / Page-Prefetch / Heap-Free Callees & Pack Telemetry Vtable `0x118976a4` Completion (2026-11-14)

- [x] **REA Evidence Extraction (`out/vfs-layer23-20261114/`)**: Recovered all 21 VFS procedures and virtual slots (`0x112acd90`, `0x112ad140`, `0x112acfe0`, `0x112bade0`, `0x112baf00`, `0x112d9640`, `0x112d97f0`, `0x112c0300`, `0x112d91c0`, `0x10115730`, `0x10115940`, `0x100fcc50`, `0x112d36f0`, `0x100e80b0`, `0x112badd0`, `0x10299640`, `0x10497c50`, `0x112e1780`, `0x112e17e0`, `0x112e1960`, `0x112e19b0`) on top of `out/vfs-layer22-20261114/session.rea.json`, closing `out/vfs-layer23-20261114/session.rea.json` (`336` validated records: `302` reused from Layer 22 + `31` new primary + `3` view records).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_state_ref_block28_32`, `rome2_vfs_state_inner_listener28_32`, `rome2_vfs_sys_info32`, and `rome2_vfs_pack_vtable_76a4_32` in `guest32_layouts.h`, implemented 9 checked C17 helpers in `port/recovered_types/vfs_state_telemetry_ops.h/.c`, and verified **21 checks** (`test_vfs_state_telemetry_ops.c`) plus **80/80** suites on `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **268 functions, 131 globals, 28 vtables, and 270 instruction witnesses** in `contracts.json`, expanded `scripts/test_type_recovery_contracts.py` to **58** passing contract tests on Python 3.14 and 3.15, updated `docs/vfs_recovery.md` and `verification.json` (`88` source identities), and verified **886** public Python tests (`286` skipped) on clean checkouts of Python 3.14 and 3.15.

### Layer 24 — Stream Cipher/Cache/Worker/Tagged-Alloc/CRT-64 Callees & Pack/Stream/Ref-Block Vtable Tail Completion (2026-11-14)

- [x] **REA Evidence Extraction (`out/vfs-layer24-20261114/`)**: Recovered all 22 VFS procedures and virtual slots (`0x100fa6d0`, `0x100fcfd0`, `0x100f19f0`, `0x100ff8c0`, `0x112b3270`, `0x112b2f40`, `0x100fcc80`, `0x11684200`, `0x11684270`, `0x112d9890`, `0x112d2900`, `0x112d0bd0`, `0x112dd2f0`, `0x112c0090`, `0x112c0c40`, `0x1018ad20`, `0x108b2600`, `0x112b3190`, `0x101a0430`, `0x105cd140`, `0x112b30b0`, `0x1090b600`) on top of `out/vfs-layer23-20261114/session.rea.json`, closing `out/vfs-layer24-20261114/session.rea.json` (`367` validated records: `336` reused from Layer 23 + `31` new IDs across `28` primary + `3` view records; `3` reused resolve IDs from Layers 13/14).
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_open_cache_entry16_32`, `rome2_vfs_async_worker_ref_block56_32`, `rome2_vfs_stream_vtable_11slot32`, and `rome2_vfs_pack_vtable_76c0_full32` in `guest32_layouts.h`, implemented 13 checked C17 helpers in `port/recovered_types/vfs_stream_completion_ops.h/.c`, and verified **21 checks** (`test_vfs_stream_completion_ops.c`) plus **81/81** suites on `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **290 functions, 145 globals, 29 vtables, and 286 instruction witnesses** in `contracts.json`, expanded `scripts/test_type_recovery_contracts.py` to **59** passing contract tests on Python 3.14 and 3.15, updated `docs/vfs_recovery.md` and `verification.json` (`91` source identities), and verified **887** public Python tests (`287` skipped) on clean checkouts of Python 3.14 and 3.15.

### Layer 25 — Win32 Handle/Semaphore Lifecycle, `std::bad_alloc`, Intrusive Queue Teardown & Pack Sub-Vtables `0x11897be0` / `0x11897c24` / `0x11897c44` (2026-11-14)

- [x] **REA Evidence Extraction (`out/vfs-layer25-20261114/`)**: Opened a clean **48-record** REA partition snapshot (`session.rea.json`, `13` primitive entries; `validated-evidence-bundle.json` `49,807,427` bytes) to avoid V8's `536,870,888`-byte JS string ceiling hit past Layer 24 (`532,429,932` bytes), while retaining `cumulative-validated-evidence-bundle.json` (`415` records). Recovered all **24 functions** (`13` direct `analyze_function`, `3` `resource_constraint` bundle records + `9` `inspect_analysis_view` calls, `8` `invalid_request` -> `8` `resolve_containing_procedure` + `8` `read_bytes`), **7** extra `read_bytes` records (`39` unique evidence items in `contracts.json["rea_layer25_evidence"]`), **10 globals**, **2 vtables** (`0x11741d78`, `0x11897c44`), and **16 instruction witnesses**.
- [x] **Layouts & Native C17 Helpers**: Locked `rome2_vfs_win32_handle_box8_32` (`8`B), `rome2_vfs_open_file_mapping16_32` (`16`B), `rome2_vfs_bad_alloc_exc8_32` (`8`B), `rome2_vfs_pack_vtable_7be0_17slot32` (`68`B), and `rome2_vfs_pack_vtable_7c44_8slot32` (`32`B) in `port/recovered_types/guest32_layouts.h`, implemented **15** checked C17 helpers plus the mockable `rome2_vfs_win32_handle_ops` interface in `port/recovered_types/vfs_handle_lifecycle_ops.h/.c`, and verified **21 checks** in `test_vfs_handle_lifecycle_ops.c` across **82/82** native CTest suites on `/W4 /WX /sdl /GS /guard:cf /analyze` and ASan.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **314 functions, 155 globals, 31 vtables, and 302 instruction witnesses** in `contracts.json`, expanded `scripts/test_type_recovery_contracts.py` to **60** passing contract tests on Python 3.14 and 3.15, updated `docs/vfs_recovery.md` and `verification.json` (`94` source identities), and verified **888** public Python tests (`288` skipped) on clean checkouts of Python 3.14 and 3.15.

### Layer 26 — VFS Loose-Entry (`0x11897710`), Pack Wrapper (`0x11897760`), Buffered Substream (`0x11897c24`), and `std::exception` (`0x11741d58` / `0x11741d78`) Completion (2026-11-14)

- [x] **REA Evidence Extraction & Cumulative Validation**: Extended the clean 48-record Layer 25 REA snapshot (`out/vfs-layer25-20261114/session.rea.json`) to close `out/vfs-layer26-20261114/session.rea.json` (`95` evidence records = `48` reused + `47` new: `20` direct `analyze_function`, `10` `invalid_request` targets paired with `10` `resolve_containing_procedure` + `10` `read_bytes(length=320)`, and `7` extra `read_bytes` calls) and merged canonically via `import_evidence_bundle` + `rea evidence-export` into `out/vfs-layer26-20261114/cumulative-validated-evidence-bundle.json` (`462` validated records) outside Git, recovering **30 functions**, **8 globals**, **3 vtables** (`0x11897760` -> `0x112ace20`, `0x11897c24` -> `0x112ad6a0`, `0x11741d58` -> `0x100f3820`), and **16 instruction witnesses**.
- [x] **Bounded Guest32 Layouts & C17 Implementation**: Added 6 `_Static_assert`-checked guest32 structs (`rome2_vfs_loose_file_entry32` `32`B, `rome2_vfs_buffered_substream40_32` `40`B, `rome2_vfs_file_stat20_32` `20`B, `rome2_vfs_loose_vtable_7710_20slot32` `80`B, `rome2_vfs_pack_wrap_vtable_7760_12slot32` `48`B, and `rome2_vfs_substream_vtable_7c24_8slot32` `32`B) to `port/recovered_types/guest32_layouts.h` and implemented **15** checked C17 helpers (`rome2_vfs_close_handle_bool_6fd0`, `rome2_vfs_create_file_flags_4cc0`, `rome2_vfs_file_stat20_zero_fda0`, `rome2_vfs_aligned16_or_memcpy_43d0`, `rome2_vfs_std_exception_what_5df0`, `rome2_vfs_loose_entry_clamp_window_0d20`, `rome2_vfs_loose_entry_teardown_handles_aa40`, `rome2_vfs_loose_vtable_7710_matches`, `rome2_vfs_pack_wrap_vtable_7760_matches`, `rome2_vfs_pack_wrap_flag_bit6_9520`, `rome2_vfs_substream_vtable_7c24_matches`, `rome2_vfs_substream_can_read_8c40`, `rome2_vfs_substream_refresh_eof_57d0`, `rome2_vfs_substream_advance_0cf0`, and `rome2_vfs_substream_rewind_c1a0`) in `port/recovered_types/vfs_substream_loose_ops.h` and `port/recovered_types/vfs_substream_loose_ops.c`.
- [x] **Native CTest Gate (`/analyze` & ASan)**: Added `port/recovered_types/test_vfs_substream_loose_ops.c` (`22 checks passed (0 failures)`) to `port/recovered_types/CMakeLists.txt` and passed **83/83** CTest suites on both `/W4 /WX /analyze` and AddressSanitizer builds.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **344 functions, 163 globals, 34 vtables, and 318 instruction witnesses** in `contracts.json`, expanded `scripts/test_type_recovery_contracts.py` to **61** passing contract tests on Python 3.14 and 3.15, updated `docs/vfs_recovery.md` and `verification.json` (`97` source identities), and verified **889** public Python tests (`289` skipped) on clean checkouts of Python 3.14 and 3.15.

### Layer 27 — VFS Dual-Slot View (`0x11897818`), Cipher-Memory View (`0x11897844`), Delegating Stream Adapter (`0x11897c90`), and Loose-File Stat/Path/String Helpers (2026-11-15)

- [x] **REA Evidence Extraction & Cumulative Validation**: Extended the Layer 26 95-record REA snapshot (`out/vfs-layer26-20261114/session.rea.json`) to close `out/vfs-layer27-20261115/session.rea.json` (`156` evidence records = `95` reused + `61` new: `18` direct `analyze_function`, `2` `resource_constraint` bundle records `0x100f1720` / `0x100f3090` + `6` `inspect_analysis_view` view records, `10` `invalid_request` targets paired with `10` `resolve_containing_procedure` + `10` `read_bytes(length=320)`, and `15` extra `read_bytes` calls) and merged canonically via `import_evidence_bundle` + `rea evidence-export` into `out/vfs-layer27-20261115/cumulative-validated-evidence-bundle.json` (`523` validated records) outside Git, recovering **30 functions**, **6 globals**, **3 vtables** (`0x11897818` -> `0x112ad210`, `0x11897844` -> `0x112ace20`, `0x11897c90` -> `0x112ad1e0`), and **20 instruction witnesses**.
- [x] **Bounded Guest32 Layouts & C17 Implementation**: Added 5 `_Static_assert`-checked guest32 structs (`rome2_vfs_dual_slot_entry32` `16`B, `rome2_vfs_dual_slot_view32` `84`B, `rome2_vfs_cipher_mem_view32` `32`B, `rome2_vfs_stream_delegate_adapter32` `20`B, and `rome2_vfs_file_stat32` `16`B) to `port/recovered_types/guest32_layouts.h` and implemented **24** bounded C17 helpers (`rome2_vfs_dual_slot_entry_zero_init`, `rome2_vfs_dual_slot_view_init`, `_destroy`, `_has_active_task`, `_is_active_task_ready`, `_active_remaining_bytes`, `_has_active_refs`, `_release_ref`, `_is_window_cache_miss`, `_map_and_prefetch`, `rome2_vfs_cipher_mem_view_init`, `_inc_ref`, `_dec_ref`, `_is_valid`, `_is_ready`, `_install_buffer`, `_get_buffer`, `rome2_vfs_stream_delegate_adapter_init_base`, `_init`, `_destroy`, `_query_interface`, `_resolve_thunk_target`, `rome2_vfs_file_stat32_from_mode_and_meta`, and `rome2_vfs_widen_ascii_to_utf16`) in `port/recovered_types/vfs_stream_mux_async_ops.h` and `port/recovered_types/vfs_stream_mux_async_ops.c`.
- [x] **Native CTest Gate (`/analyze` & ASan)**: Added `port/recovered_types/test_vfs_stream_mux_async_ops.c` (`vfs_stream_mux_async_ops_tests: 3 suites passed (0 failures)`, `129` `CHECK` evaluations) to `port/recovered_types/CMakeLists.txt` and passed **84/84** CTest suites on both `/W4 /WX /analyze` and AddressSanitizer builds.
- [x] **Contracts, Docs & Public-Clean Parity**: Pinned **374 functions, 169 globals, 37 vtables, and 338 instruction witnesses** in `contracts.json`, expanded `scripts/test_type_recovery_contracts.py` to **62** passing contract tests on Python 3.14 and 3.15, updated `docs/vfs_recovery.md` and `verification.json` (`100` source identities), and verified **890** public Python tests (`290` skipped) on clean checkouts of Python 3.14 and 3.15.


### Layer 28 — Base VFS FileSystem, `_Ref_count_base` & Active Secondary Interface (`0x1189791c`, `0x11897994`, `0x1189a520`, `0x118978e8`) (2026-11-15)
- Extended the closed Layer 27 REA session (`156` reused records) to `216`
  validated records (`60` net new across `15` direct `analyze_function`
  calls, `1` `resource_constraint` procedure `0x1018bd90` + `3`
  `inspect_analysis_view` records, `14` `invalid_request` fallback pairs,
  and `13` `read_bytes(length=128)` global/helper anchors) and merged via
  `import_evidence_bundle` + `rea evidence-export` into the `583`-record
  canonical cumulative bundle outside Git (`out/vfs-layer28-20261115/`).
- Recorded **30** Layer 28 procedures, **17** globals, **2** vtables
  (`0x1189791c` -> `0x100f3d00`, `0x1189a520` -> `0x112afc90`), and **22**
  instruction witnesses in `port/recovered_types/contracts.json`, bringing
  totals to **404 functions, 186 globals, 39 vtables, and 360 instruction
  witnesses** (`rea_layer28_evidence`).
- Locked 10 `_Static_assert`-verified guest32 layouts (`8B`–`120B`) in
  `port/recovered_types/guest32_layouts.h` and implemented 15 checked C17
  models in `port/recovered_types/vfs_fs_secondary_ops.h/.c` (including
  `< pack_count` vs `0x80000001..[0x119e1000]` handle classification,
  `_Ref_count_base` strong/weak release, encrypted whole-file XOR decipher,
  quota telemetry accounting, platform gate, and `0x112e3480` doubly-linked
  node unlink) tested by 78 `CHECK`s across 3 suites in
  `port/recovered_types/test_vfs_fs_secondary_ops.c`.
- Verified **85/85** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **63** contract tests on Python 3.14 and 3.15, and **891** clean-public Python
  tests (**291** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; active primary FileSystem interface
  `0x11897870` (`28` slots) and live runtime threading remain open.

### Layer 29 — Active VFS FileSystem primary interface and TLS vector helpers (2026-11-15)

Target: active VFS FileSystem primary interface (`0x11897870`, all `30/30` slots)
and directly coupled TLS singleton / vector helpers.

- Extended the closed Layer 28 REA session (`216` reused records) to `279`
  validated session records (`63` new: `12` direct `analyze_function`
  procedures, `20` `invalid_request` targets backed by `20`
  `resolve_containing_procedure` + `20` `read_bytes(length=320)`, and `11`
  extra `read_bytes` records) and merged canonically via `import_evidence_bundle`
  and `rea evidence-export` into the **646-record** cumulative validated bundle
  retained outside Git.
- Pinned **32** functions, **17** globals, **1** vtable (`0x11897870` ->
  `0x112beac0`), and **23** instruction witnesses in
  [contracts.json](port/recovered_types/contracts.json) under
  `rea_layer29_evidence`, raising totals to **436** functions, **203** globals,
  **40** vtables, and **383** instruction witnesses; closed all `30/30` slots
  of `0x11897870` (`26` new RET-bearing slots, `2` prior contracts
  `0x100f3d00`/`0x112c9550`, and `2` tail-jump thunks `0x112beac0`/`0x112b0870`)
  plus `6` TLS singleton / vector helpers (`0x112beb10`, `0x100eb330`,
  `0x112d30c0`, `0x112bcf00`, `0x112bbca0`, `0x112e3c60`).
- Locked `5` fixed-width `guest32` structs in
  [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_active_fs_obj32` `40`B, `rome2_vfs_mount_vec_header12_32` `12`B,
  `rome2_vfs_root_archive_header20_32` `20`B, `rome2_vfs_loose_table12_32` `12`B,
  `rome2_vfs_large_hash16_32` `16`B) and added checked C17 helpers and `65`
  checks in [vfs_fs_primary_ops.h](port/recovered_types/vfs_fs_primary_ops.h),
  [vfs_fs_primary_ops.c](port/recovered_types/vfs_fs_primary_ops.c), and
  [test_vfs_fs_primary_ops.c](port/recovered_types/test_vfs_fs_primary_ops.c).
- Verified **86/86** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **64** contract tests on Python 3.14 and 3.15, and **892** clean-public Python
  tests (**292** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining sweep/cleanup helpers
  (`0x112d5cc0`, `0x112e1a00`, `0x112d4de0`, `0x112cfc10`, `0x112da500`) and
  live runtime threading remain open.

### Layer 30 — VFS mount rebuild, teardown, hash-container and probe callees (2026-11-15)

Target: active VFS FileSystem mount-rebuild, flush, teardown (`WaitForSingleObject`),
open-address hash container, vector push/copy, and command-line/capability probe
callees.

- Extended the closed Layer 29 REA session (`279` reused records) to `324`
  validated session records (`45` new: `29` direct `analyze_function`
  procedures, `1` `invalid_request` target `0x112e3f20` paired with
  `resolve_containing_procedure` + `read_bytes(length=320)`, and `14` extra
  `read_bytes(length=64)` records) and merged canonically via
  `import_evidence_bundle` and `rea evidence-export` into the **691-record**
  cumulative validated bundle retained outside Git.
- Pinned **30** functions, **22** globals, and **24** instruction witnesses in
  [contracts.json](port/recovered_types/contracts.json) under
  `rea_layer30_evidence`, raising totals to **466** functions, **225** globals,
  **40** vtables, and **407** instruction witnesses.
- Locked `6` fixed-width `guest32` structs in
  [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_hash_entry8_32` `8`B, `rome2_vfs_open_hash16_32` `16`B,
  `rome2_vfs_hash_iter20_32` `20`B, `rome2_vfs_unordered_map32_32` `32`B,
  `rome2_vfs_rbtree_header12_32` `12`B, `rome2_vfs_mount_entry48_32` `48`B) and
  added checked C17 helpers and `79` checks in
  [vfs_fs_mount_ops.h](port/recovered_types/vfs_fs_mount_ops.h),
  [vfs_fs_mount_ops.c](port/recovered_types/vfs_fs_mount_ops.c), and
  [test_vfs_fs_mount_ops.c](port/recovered_types/test_vfs_fs_mount_ops.c).
- Verified **87/87** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **65** contract tests on Python 3.14 and 3.15, and **893** clean-public Python
  tests (**293** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; VFS pack-index singleton (`0x10122cb0`),
  `0x100fec00` directory traversal, atexit destructors, and live runtime
  threading remain open.

### Layer 31 — VFS pack-entry index, Win32 traversal, container/rehash ops, diagnostics & 10 atexit destructors (2026-11-15)
- Closed **31 additional VFS functions, 15 globals, and 27 instruction
  witnesses** (`rea_layer31_evidence` -> **497 functions, 240 globals,
  40 vtables, 434 instruction witnesses**; **376** closed Layer 31 session
  records / **743** canonical cumulative validated bundle records) covering:
  - Pack-entry index singletons & prefix resolution (`0x10122cb0`, `0x10122640`,
    `0x101217e0`, `0x10121c40`, `0x10122260`, `0x10122380`, `0x10122d70`,
    `0x10121d80` wildcard matcher, `0x10121250`).
  - Win32 recursive `FindFirstFileA`/`FindNextFileA`/`FindClose` traversal
    (`0x100fec00`) with exact `FILETIME` `+0x49ef7d10` (`3600`s offset) conversion
    and writable/dir/hidden attribute decoding.
  - Container destructors, `unordered_map::_Rehash` (`0x112b03b0`, `0x3fffffff`
    ceiling), self-aliased vector `push_back` (`0x112d7b40`, `0x100eaf40`),
    interface/bitmask diagnostics (`0x112c2370`, `0x112a5530`, `0x112a56d0`,
    `0x112f0b90`), and all 10 RET-bearing VFS singleton atexit destructors
    (`0x11724a10`..`0x11724e50`).
- Locked **5** fixed-width `guest32` structs in
  [guest32_layouts.h](port/recovered_types/guest32_layouts.h) and added checked
  C17 helpers and **50** tests in
  [vfs_fs_index_atexit_ops.h](port/recovered_types/vfs_fs_index_atexit_ops.h),
  [vfs_fs_index_atexit_ops.c](port/recovered_types/vfs_fs_index_atexit_ops.c),
  and [test_vfs_fs_index_atexit_ops.c](port/recovered_types/test_vfs_fs_index_atexit_ops.c).
- Verified **88/88** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **66** contract tests on Python 3.14 and 3.15, and **894** clean-public Python
  tests (**294** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; Layer 32 (`0x1011fef0` pack-index ctor,
  `0x10120b30`/`0x10120c10` locked entry builders, remaining `0x112a..0x1130`
  VFS callees) and live runtime threading remain open.

### Layer 32 — VFS bootstrap initialization, path interning, XML save dispatch & string/handle primitives (2026-11-15)
- Closed **32 additional VFS functions, 22 globals, and 24 instruction
  witnesses** (`rea_layer32_evidence` -> **529 functions, 262 globals,
  40 vtables, 458 instruction witnesses**; **423** closed Layer 32 session
  records / **790** canonical cumulative validated bundle records) covering:
  - Pack-entry bootstrap (`0x1011fef0`) choosing retail `\data\` (`data\boot.pack`)
    or 6 working-data paths, plus `CRITICAL_SECTION`-locked (`0x10122dc0`, spin
    `0x2710`) 32B path-interning (`0x10121930`, `0x101225a0` `<empty_file_name>`,
    `0x10120b30`, `0x10120c10`).
  - All 14 remaining RET-bearing `0x112a..0x1130` VFS callees (`0x112a4690`
    thread budget, `0x112a85e0`..`0x112aa710` observers, `0x112acec0`,
    `0x112b0880`, `0x112c2190`/`c21f0`, `0x112c5460` 5491B XML save switch,
    `0x112cc200`, `0x112ce950`, `0x112d3640`, `0x11300140` mod banner).
  - Win32 file/handle and `CA_ASCIIString` primitives (`0x100ff880`,
    `0x100ff8e0`, `0x100ff8f0`, `0x100f1a50`, `0x100f2530`, `0x100f2ad0`,
    `0x100f2c40`, `0x100f2de0`, `0x100f6ea0`, `0x100f6ee0`, `0x100f70f0`,
    `0x1017fc90`).
- Locked **5** fixed-width `guest32` structs in
  [guest32_layouts.h](port/recovered_types/guest32_layouts.h) and added checked
  C17 helpers and **46** tests in
  [vfs_fs_init_xml_pack_ops.h](port/recovered_types/vfs_fs_init_xml_pack_ops.h),
  [vfs_fs_init_xml_pack_ops.c](port/recovered_types/vfs_fs_init_xml_pack_ops.c),
  and [test_vfs_fs_init_xml_pack_ops.c](port/recovered_types/test_vfs_fs_init_xml_pack_ops.c).
- Verified **89/89** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **67** contract tests on Python 3.14 and 3.15, and **895** clean-public Python
  tests (**295** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; Layer 33 (`0x10126e50..0x10127c00` 60B
  folder-entry tree & `0x112aa800..0x112e4050` VFS helpers) and live runtime
  execution remain open.

### Layer 33 — VFS folder-tree, path-normalization & unit-switch reconstruction (2026-11-16)
- Added 4 fixed-width guest32 folder-tree/path/slab layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_folder_tree_ops.h](port/recovered_types/vfs_fs_folder_tree_ops.h),
  [port/recovered_types/vfs_fs_folder_tree_ops.c](port/recovered_types/vfs_fs_folder_tree_ops.c),
  and [port/recovered_types/test_vfs_fs_folder_tree_ops.c](port/recovered_types/test_vfs_fs_folder_tree_ops.c)
  (**33** checks) closing 6 remaining `0x112a..0x112e` VFS helpers (`0x112aa800`,
  `0x112cbff0`, `0x112d6a10`, `0x112da2d0`, `0x112dc5e0`, `0x112e4050` unit tag
  switch `1..0xd` via `0x112e4188`), `0x10126e50..0x10127c00` recursive 60B
  folder tree & tab/newline KV parser, `0x10120e10`/`0x10122760`/`0x10122830`
  path normalizers, `0x1011f7c0`/`0x1011fd40`/`0x1011fea0`/`0x1011f6e0` slab &
  unordered_map limit helpers, `0x10103ec0`/`0x100f26b0`/`0x100f2750` UTF-8/UTF-16
  codecs, `0x100fce00` (`GetCurrentDirectoryA`), and `0x100f0a80` (split_path48).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **557 functions**, **281 globals**, **40 vtables**, and **482 instruction
  witnesses**, backed by **32** retained Layer 33 REA operation records (**455**
  closed Layer 33 records, **822** cumulative validated bundle records, zero
  non-proc or resource-constrained slots).
- Verified **90/90** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **68** contract tests on Python 3.14 and 3.15, and **896** clean-public Python
  tests (**296** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; the remaining **20** RET-bearing
  `0x100f..0x1012` leaves and live runtime execution remain open.

### Layer 34 — Final `0x100f..0x1012` leaves, error switches & `dlmalloc` reconstruction (2026-11-16)
- Added 3 fixed-width guest32 handle/dlmalloc layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_leaf_codec_ops.h](port/recovered_types/vfs_fs_leaf_codec_ops.h),
  [port/recovered_types/vfs_fs_leaf_codec_ops.c](port/recovered_types/vfs_fs_leaf_codec_ops.c),
  and [port/recovered_types/test_vfs_fs_leaf_codec_ops.c](port/recovered_types/test_vfs_fs_leaf_codec_ops.c)
  (**31** checks) closing 100% of the remaining **20** RET-bearing
  `0x100f..0x1012` leaves (`0x10124e50` `dlfree` & `0x101254a0` `dlmalloc` on
  `0x11afa700`, `0x101021b0` & `0x101030d0` Win32 error LUT switches,
  `0x101145e0` slash/case canonicalizer, `0x10115050` `SetFilePointerEx`,
  `0x101153c0` `GetFileSize`, `0x100f11b0`/`0x100f21c0` stream handle36
  lifecycle, `0x10114420` wait/event guard, `0x10102310` 64-bit budget check,
  `0x10103450` UTF-8 bridge, and UTF-16/ASCII string helpers).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **577 functions**, **295 globals**, **40 vtables**, and **504 instruction
  witnesses**, backed by **26** retained Layer 34 REA operation records (**481**
  closed Layer 34 records, **848** cumulative validated bundle records, zero
  non-proc or resource-constrained slots).
- Verified **91/91** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **69** contract tests on Python 3.14 and 3.15, and **897** clean-public Python
  tests (**297** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining unrecovered `0x100d..0x1018` /
  `0x112a..0x112e` internal callees (Layer 35) and live runtime execution
  remain open.

### Layer 35 — UTF-16/ASCII formatters, math `vector`/`euler` codecs, telemetry & tuple/hash vector ops (2026-11-16)
- Added 3 fixed-width guest32 memory/vector layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_codec_vec_ops.h](port/recovered_types/vfs_fs_codec_vec_ops.h),
  [port/recovered_types/vfs_fs_codec_vec_ops.c](port/recovered_types/vfs_fs_codec_vec_ops.c),
  and [port/recovered_types/test_vfs_fs_codec_vec_ops.c](port/recovered_types/test_vfs_fs_codec_vec_ops.c)
  (**30** checks) closing **24** remaining RET-bearing `0x100ef..0x1017ff`
  internal callees plus **12** clean `0x112a..0x112e` math/vector/hash/tuple
  helpers (`0x112bed30..0x112e49b0` `euler`/`vector` formatters, `0x112d8ae0`
  36B 3-string tuple vector & `0x1017ff40` 44B descriptor cleanup, `0x100fcb80`
  worker thread launcher/LUT `0x1174108c`, `0x10103220`/`0x101015c0`/`0x101034b0`
  `GlobalMemoryStatusEx`/`GetModuleFileNameW`/`OutputDebugStringW` telemetry,
  `0x10100620`/`0x101007b0` u32 & `_ecvt_s` decimal formatters, `0x101207a0`/
  `0x112da050` hash rehash, `0x10122b50` two-pass dot normalizer, and UTF-16/ASCII
  format scanner/fill helpers).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **613 functions**, **311 globals**, **40 vtables**, and **540 instruction
  witnesses**, backed by **46** retained Layer 35 REA operation records (**527**
  closed Layer 35 records, **894** cumulative validated bundle records, zero
  non-proc or resource-constrained slots).
- Verified **92/92** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **70** contract tests on Python 3.14 and 3.15, and **898** clean-public Python
  tests (**298** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining unrecovered `0x100d..0x1013` /
  `0x112b..0x1136` internal callees (Layer 36+) and live runtime execution
  remain open.

### Layer 36 — `dlmalloc` internals, `12B` bucket vectors, `wstringstream`/`num_get`, and stream/hash leaves (2026-11-16)
- Added 3 fixed-width guest32 allocator/bucket/iterator layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_dlmalloc_stream_ops.h](port/recovered_types/vfs_fs_dlmalloc_stream_ops.h),
  [port/recovered_types/vfs_fs_dlmalloc_stream_ops.c](port/recovered_types/vfs_fs_dlmalloc_stream_ops.c),
  and [port/recovered_types/test_vfs_fs_dlmalloc_stream_ops.c](port/recovered_types/test_vfs_fs_dlmalloc_stream_ops.c)
  (**36** checks) closing all **24** remaining clean `0x100d..0x1012` &
  `dlmalloc` internal helpers plus **10** `0x112b..0x1136` hash-bucket/wostream/
  `num_get`/handle-table helpers (`0x10123640..0x101246f0` `mparams28`,
  `sys_trim`, `tmalloc_large`/`tmalloc_small`, `release_unused_segments`, and
  `SleepEx` spin backoff; `0x100d2740`/`0x100d3790`/`0x11346070..0x11349f00`
  `wstringstream`/`wostream` & wchar `_Getifld` parser; `0x100e3950..0x100ec450`
  & `0x112d87a0..0x112dbf20` `12B` bucket vector ops; `0x100db960`/`0x100e10c0`/
  `0x113682d0` hashes; `0x100f6f30` `VFileStream::close`; and `0x100d1790`/
  `0x100f3150`/`0x100ffbb0`/`0x10105fa0`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **647 functions**, **324 globals**, **40 vtables**, and **574 instruction
  witnesses**, backed by **39** retained Layer 36 REA operation records + **3**
  view facets for `0x100e10c0` (**569** closed Layer 36 records, **936**
  cumulative validated bundle records, `non_proc_slots=[]`,
  `resource_constrained_slots=["100e10c0"]`).
- Verified **93/93** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **71** contract tests on Python 3.14 and 3.15, and **899** clean-public Python
  tests (**299** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining **22** clean `0x1023..0x1103`
  engine callees (Layer 37) and live runtime execution remain open.

### Layer 37 — Engine container, allocator, UTF-16 stream & channel bit-stream ops (2026-11-16)
- Added 3 fixed-width guest32 refcount/bit-cursor/channel layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_channel_ops.h](port/recovered_types/vfs_fs_engine_channel_ops.h),
  [port/recovered_types/vfs_fs_engine_channel_ops.c](port/recovered_types/vfs_fs_engine_channel_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_channel_ops.c](port/recovered_types/test_vfs_fs_engine_channel_ops.c)
  (**31** checks) closing all **22** remaining clean single-part RET-bearing
  direct callees across `0x1023..0x1103` (`0x10238c90` UTF-16 `%l` scanner,
  `0x1036a710`/`0x10ca9010`/`0x10d82640` hash-table `emplace`, `0x1039db80`
  `_Ref_count_base::_Decref`, `0x10524c30` STL `>=0x1000` aligned unalign,
  `0x1075c5a0` `24B` slab links, `0x107c9080` RB-tree inorder successor,
  `0x107e0650` string range find, `0x108bfc70`/`0x108c0510`/`0x1103d530`
  `12B` bucket vector ops, `0x10cb03c0` `u16`-prefixed UTF-16LE reader, and
  `0x10f78370..0x10fd9660` 20-slot channel & bit-stream encoder).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **669 functions**, **325 globals**, **40 vtables**, and **596 instruction
  witnesses**, backed by **23** retained Layer 37 REA operation records (**592**
  closed Layer 37 records, **959** cumulative validated bundle records, zero
  non-proc or resource-constrained slots).
- Verified **94/94** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **72** contract tests on Python 3.14 and 3.15, and **900** clean-public Python
  tests (**300** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **25** newly uncovered Layer 38 clean
  callees plus non-clean/multi-part callees and live runtime execution remain
  open.

### Layer 38 — `std::basic_stringbuf<wchar_t>`, `%l`/`float32` formatters, socket/Steam helpers, `dlmalloc` top/segments & SWAR bit-range codec (2026-11-16)
- Added 3 fixed-width guest32 wstringbuf/queue/endpoint layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_codec_ops.h](port/recovered_types/vfs_fs_engine_codec_ops.h),
  [port/recovered_types/vfs_fs_engine_codec_ops.c](port/recovered_types/vfs_fs_engine_codec_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_codec_ops.c](port/recovered_types/test_vfs_fs_engine_codec_ops.c)
  (**55** checks) closing all **25** newly uncovered clean single-part RET-bearing
  direct callees across the 669-function graph (`0x100d26e0`/`0x113490a0`/
  `0x11349180`/`0x1134a060` `basic_stringbuf<wchar_t>`, `0x100de0d0` sentinel VA,
  `0x100f2af0`/`0x100f2b00` UTF-16 indexers, `0x100de340`/`0x101056d0`/
  `0x10105850`/`0x100f5860` `%l` & `float32` formatting, `0x10114f00`/
  `0x10114f60`/`0x10fd7df0`/`0x10fe4780` endpoint/`FIONBIO`/`MSG_PEEK`/Steam P2P
  close, `0x1011fcf0`/`0x101236f0`/`0x10123dd0`/`0x101e3c50`/`0x10f5f5c0`/
  `0x10fd6850` freelist4/`dlmalloc` `init_top`/`segment_holding`/list/queue/
  adapter, `0x1055bff0` SSE stream reader, `0x10f71eb0` SWAR ranged bit encoder,
  and `0x10f78290`/`0x10f80f40` channel slot reset/search).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  to **694 functions**, **335 globals**, **40 vtables**, and **621 instruction
  witnesses**, backed by **32** retained Layer 38 REA operation records (**624**
  closed Layer 38 records, **991** cumulative validated bundle records, zero
  non-proc or resource-constrained slots).
- Verified **95/95** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **73** contract tests on Python 3.14 and 3.15, and **901** clean-public Python
  tests (**301** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **24** Layer 39 engine/channel/allocator/
  format callees (`16` single-part + `8` multi-part), CRT runtime helpers, and
  live runtime execution remain open.

### Layer 39 — TLS singletons, thread-name SEH, formatters, Winsock messages, `dlmalloc` `sys_alloc`, MSB bitcopy, ack ring & channel transport (2026-11-16)
- Added 3 fixed-width guest32 thread-name, ack-ring, and channel slot layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_net_sys_ops.h](port/recovered_types/vfs_fs_engine_net_sys_ops.h),
  [port/recovered_types/vfs_fs_engine_net_sys_ops.c](port/recovered_types/vfs_fs_engine_net_sys_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_net_sys_ops.c](port/recovered_types/test_vfs_fs_engine_net_sys_ops.c)
  (**46** checks) closing all **24** Layer 39 engine/channel/allocator/format
  callees (`16` single-part + `8` multi-part/switch across `0x100e..0x10fd`:
  `0x100e7ff0`/`0x10fddba0` TLS singletons, `0x100f38b0` `MS_VC_EXCEPTION`
  thread-naming SEH helper, `0x100efa10`/`0x100f2f60`/`0x100f3f70`/`0x100f4240`/
  `0x10104e10`/`0x10115640`/`0x10c93ed0` UTF-16 format/pad/slice & int32/card32
  switch dispatchers, `0x100feef0` Winsock `WSAGetLastError` strings,
  `0x10123e40` `dlmalloc` `sys_alloc`, `0x10f74830`/`0x10f79f60` MSB bit-width
  & transfer, `0x10fa5d10` sequence ack ring pop, `0x10fdf080`/`0x10fe45f0`/
  `0x10fe47b0` SteamID/Networking probes, and `0x10fb2fb0`/`0x10fd6d80`/
  `0x10fd6ed0`/`0x10fd7410`/`0x10fd7500`/`0x10fd9500` TCP/Steam channel setup,
  slot metadata move, and length-prefixed transport).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**718** functions, **353** globals, **40** vtables, **645** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **655** closed session REA evidence records (**31** new operations,
  **624** reused Layer 38 records; **1022** cumulative validated bundle records;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`).
- Verified **96/96** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **74** contract tests on Python 3.14 and 3.15, and **902** clean-public Python
  tests (**302** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **26** Layer 40 callees (`11` clean
  engine + `15` CRT helpers) and live runtime execution remain open.

### Layer 40 — UTF-16 scanners, `WS2_32!send`, `dlmalloc` `add_segment`/`prepend_alloc`, `564B` channel manager, SteamID/P2P & 15 CRT runtime helpers (2026-11-16)
- Added 3 fixed-width guest32 CRT/SEH/channel layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_filex56_32`, `rome2_vfs_cxx_throw_template32_32`,
  `rome2_vfs_channel_mgr564_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_ops.h](port/recovered_types/vfs_fs_engine_crt_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_ops.c](port/recovered_types/vfs_fs_engine_crt_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_ops.c](port/recovered_types/test_vfs_fs_engine_crt_ops.c)
  (**49** checks) closing all **26** Layer 40 targets (`11` clean engine
  helpers `0x100ee990`..`0x10fe4980` plus `15` CRT helpers `0x116838ea`,
  `0x11683a32`, `0x11683b10`, `0x11687aa6`, `0x1168c02e`, `0x1168e713`,
  `0x1169764e`, `0x11699f33`, `0x1169b63d`, `0x1169b820`, `0x116b856e`,
  `0x116be510`, `0x116be975`, `0x116bebf1`, `0x116bec60`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**744** functions, **372** globals, **40** vtables, **671** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **695** closed session REA evidence records (**40** new records across
  **34** retained operation envelopes + **6** view envelopes, **655** reused
  Layer 39 records; **1062** cumulative validated bundle records;
  `non_proc_slots=[]`, `resource_constrained_slots=["116838ea", "11683a32"]`).
- Verified **97/97** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **75** contract tests on Python 3.14 and 3.15, and **903** clean-public Python
  tests (**303** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **26** Layer 41 clean non-overlapping
  callees (`7` engine + `13` CRT + `6` multi-part) plus remaining IAT/noret
  thunks and live runtime execution remain open.

### Layer 41 — ASCII/UTF-8 formatters, sliding timestamp trim, `EP2PSend` switch, `$I10_OUTPUT`, `_stat32i64`, `memcpy` & `memmove` (2026-11-16)
- Added 3 fixed-width guest32 queue/thread-param layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_ts_node16_32`, `rome2_vfs_ts_queue24_32`,
  `rome2_vfs_crt_thread_param20_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_fmt_ops.h](port/recovered_types/vfs_fs_engine_crt_fmt_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_fmt_ops.c](port/recovered_types/vfs_fs_engine_crt_fmt_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_fmt_ops.c](port/recovered_types/test_vfs_fs_engine_crt_fmt_ops.c)
  (**39** checks) closing all **26** Layer 41 targets (`7` clean engine
  format/queue helpers `0x100ee800`..`0x10fba190`, `13` single-part CRT
  helpers `0x116838bd`..`0x116b85db`, plus `6` multi-part `0x10fdec30`,
  `0x116839e8`, `0x11699af7`, `0x11699b02`, `0x116bd8d0`, `0x116bde50`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**770** functions, **402** globals, **40** vtables, **697** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **743** Partition 2 validated REA records (**48** new records across
  **42** retained operation envelopes + **6** view envelopes, **695** reused
  Layer 40 records; combined with Partition 1's **367** records for **1110**
  disjoint validated records total after monolithic merge reached V8's `536.8M`
  string ceiling; `non_proc_slots=[]`,
  `resource_constrained_slots=["116839e8", "116bd8d0"]`).
- Verified **98/98** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **76** contract tests on Python 3.14 and 3.15, and **904** clean-public Python
  tests (**304** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **25** Layer 42 clean single-part callees
  (`1` remaining engine callee `0x100f17a0` + `24` CRT helpers, opened as clean
  Partition 3 because Layer 41's closed snapshot reached `517.8 MB`) plus
  remaining Layer 43+ CRT/thunk callees and live runtime execution remain open.

### Layer 42 — Partition 3 opening (`0x100f17a0` engine repeat-fill & 24 CRT SEH/`_LocaleUpdate`/`_stat64`/PTD/error helpers) (2026-11-16)
- Added 4 fixed-width guest32 CRT/locale/stat/PTD layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_locale_update16_32`, `rome2_vfs_crt_errentry8_32`,
  `rome2_vfs_crt_stat56_32`, `rome2_vfs_crt_tiddata868_32`) and bounded C17
  helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_io_ops.h](port/recovered_types/vfs_fs_engine_crt_io_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_io_ops.c](port/recovered_types/vfs_fs_engine_crt_io_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_io_ops.c](port/recovered_types/test_vfs_fs_engine_crt_io_ops.c)
  (**46** checks) closing all **25** Layer 42 targets (`0x100f17a0` final clean
  uncovered engine callee + `24` single-part CRT helpers `0x11684800`..`0x116a5967`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**795** functions, **417** globals, **40** vtables, **722** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **36** clean Partition 3 validated REA records (`fresh_partition_p3`,
  **0** reused Layer 41 records, combined with Partition 1's **367** and
  Partition 2's **743** records for **1146** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`).
- Verified **99/99** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **77** contract tests on Python 3.14 and 3.15, and **905** clean-public Python
  tests (**305** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; **44** clean single-part CRT callees
  (queued across Layers 43–44) plus remaining multi-part/thunk callees and live
  runtime execution remain open.

### Layer 43 — CRT security cookies, `__alloca_probe`, stdio input/output adapters, `stat64`, matherr/FP dispatch & `construct_ptd` (2026-11-18)
- Added 4 fixed-width guest32 exception/parser/matherr layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_win32_exception_pointers8_32`,
  `rome2_vfs_win32_exception_record80_32`, `rome2_vfs_crt_fmt_parser76_32`,
  `rome2_vfs_crt_math_exception32_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_sec_ops.h](port/recovered_types/vfs_fs_engine_crt_sec_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_sec_ops.c](port/recovered_types/vfs_fs_engine_crt_sec_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_sec_ops.c](port/recovered_types/test_vfs_fs_engine_crt_sec_ops.c)
  (**36** checks) closing **25** single-part CRT runtime helpers
  (`0x11683dd0`..`0x116a4434`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**820** functions, **435** globals, **40** vtables, **747** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **71** Partition 3 validated REA records (**35** new records across
  `25` `analyze_function` + `10` `read_bytes`, **36** reused Layer 42 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1181** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **100/100** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **78** contract tests on Python 3.14 and 3.15, and **906** clean-public Python
  tests (**306** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 44+ CRT/multi-part/thunk
  callees and live runtime execution remain open.

### Layer 44 — CRT `win32_buffer`, stdio tmpbuf, `___acrt_getptd`, Win32/FLS APIs & IEEE-754/`fenv` helpers (2026-11-18)
- Added 3 fixed-width guest32 buffer/float/fenv layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_win32_buffer24_32`, `rome2_vfs_crt_strflt12_32`,
  `rome2_vfs_crt_fp_env8_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_flt_ops.h](port/recovered_types/vfs_fs_engine_crt_flt_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_flt_ops.c](port/recovered_types/vfs_fs_engine_crt_flt_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_flt_ops.c](port/recovered_types/test_vfs_fs_engine_crt_flt_ops.c)
  (**57** checks) closing **26** single-part CRT runtime helpers
  (`0x1168499d`..`0x116bcc58`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**846** functions, **449** globals, **40** vtables, **773** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **102** Partition 3 validated REA records (**31** new records across
  `26` `analyze_function` + `5` `read_bytes`, **71** reused Layer 43 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1212** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **101/101** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **79** contract tests on Python 3.14 and 3.15, and **907** clean-public Python
  tests (**307** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 45+ CRT/multi-part/thunk
  callees and live runtime execution remain open.

### Layer 45 — CRT stdio flush, parser scans, UNC/drive pathing, locks/onexit & `try_get_function` (2026-11-18)
- Added 2 fixed-width guest32 onexit/lock layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_onexit_table12_32`, `rome2_vfs_win32_critsec24_32`, plus
  `ptmbcinfo_48` on `rome2_vfs_crt_tiddata868_32`) and bounded C17 helpers/tests
  in [port/recovered_types/vfs_fs_engine_crt_env_ops.h](port/recovered_types/vfs_fs_engine_crt_env_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_env_ops.c](port/recovered_types/vfs_fs_engine_crt_env_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_env_ops.c](port/recovered_types/test_vfs_fs_engine_crt_env_ops.c)
  (**40** checks) closing **25** single-part CRT runtime helpers
  (`0x11687d0f`..`0x116adc01`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**871** functions, **460** globals, **40** vtables, **798** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **134** Partition 3 validated REA records (**32** new records across
  `25` `analyze_function` + `7` `read_bytes`, **102** reused Layer 44 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1244** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **102/102** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **80** contract tests on Python 3.14 and 3.15, and **908** clean-public Python
  tests (**308** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 46+ CRT/multi-part/thunk
  callees and live runtime execution remain open.

### Layer 46 — CRT locale/module cache, recalloc/isatty, log10 & fenv helpers (2026-11-18)
- Added 2 fixed-width guest32 ioinfo/x87-env layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_ioinfo56_32`, `rome2_vfs_x87_env28_32`, plus `ptlocinfo_4c` on
  `rome2_vfs_crt_tiddata868_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_fenv_ops.h](port/recovered_types/vfs_fs_engine_crt_fenv_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_fenv_ops.c](port/recovered_types/vfs_fs_engine_crt_fenv_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_fenv_ops.c](port/recovered_types/test_vfs_fs_engine_crt_fenv_ops.c)
  (**39** checks) closing all **28** remaining clean single-part CRT runtime
  callees across the 871-function graph (`0x1168781e`..`0x116be8d3`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**899** functions, **473** globals, **40** vtables, **826** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **169** Partition 3 validated REA records (**35** new records across
  `28` `analyze_function` + `7` `read_bytes`, **134** reused Layer 45 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1279** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **103/103** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **81** contract tests on Python 3.14 and 3.15, and **909** clean-public Python
  tests (**309** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 47+ CRT leaf/multi-part/thunk
  callees and live runtime execution remain open.

### Layer 47 — CRT strtox/bigint division, parser FSM, locale refcounts & fenv mappers (2026-11-18)
- Added 3 fixed-width guest32 strtox/locale layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_cstr_source8_32`, `rome2_vfs_crt_locale_cat16_32`,
  `rome2_vfs_crt_threadlocinfo184_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_strtox_ops.h](port/recovered_types/vfs_fs_engine_crt_strtox_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_strtox_ops.c](port/recovered_types/vfs_fs_engine_crt_strtox_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_strtox_ops.c](port/recovered_types/test_vfs_fs_engine_crt_strtox_ops.c)
  (**51** checks) closing **27** clean non-overlapping CRT runtime helpers
  (**17** single-part + **10** multi-part/switch/tail-jump across
  `0x11683e00`..`0x116b88e6`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**926** functions, **484** globals, **40** vtables, **853** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **206** Partition 3 validated REA records (**37** new records across
  `27` `analyze_function` + `10` `read_bytes`, **169** reused Layer 46 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1316** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **104/104** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **82** contract tests on Python 3.14 and 3.15, and **910** clean-public Python
  tests (**310** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 48+ leaf CRT/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 48 — CRT printf/scanf FSM, leap/calendar, fullpath resize & timezone helpers (2026-11-18)
- Added 2 fixed-width guest32 wprintf/scanf state layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_wprintf_state64_32`, `rome2_vfs_crt_scanf_input116_32`) and
  bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_printf_ops.h](port/recovered_types/vfs_fs_engine_crt_printf_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_printf_ops.c](port/recovered_types/vfs_fs_engine_crt_printf_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_printf_ops.c](port/recovered_types/test_vfs_fs_engine_crt_printf_ops.c)
  (**44** checks) closing **26** clean single-part CRT runtime helpers
  (`0x116842e0`..`0x116afbb0`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**952** functions, **489** globals, **40** vtables, **879** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **234** Partition 3 validated REA records (**28** new records across
  `26` `analyze_function` + `2` `read_bytes`, **206** reused Layer 47 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1344** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **105/105** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **83** contract tests on Python 3.14 and 3.15, and **911** clean-public Python
  tests (**311** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 49+ CRT leaf/multi-part/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 49 — CRT lconv/lc_time lifecycle, _write_nolock, wprintf type & __87except helpers (2026-11-18)
- Added 2 new fixed-width guest32 lconv/lc_time layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_lconv80_32`, `rome2_vfs_crt_lc_time_data180_32`, alongside
  reused `rome2_vfs_crt_math_exception32_32`) and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_lconv_ops.h](port/recovered_types/vfs_fs_engine_crt_lconv_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_lconv_ops.c](port/recovered_types/vfs_fs_engine_crt_lconv_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_lconv_ops.c](port/recovered_types/test_vfs_fs_engine_crt_lconv_ops.c)
  (**52** checks) closing **22** clean single-part CRT runtime helpers
  (`0x1168949f`..`0x116bcfc0`).
- Advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**974** functions, **513** globals, **40** vtables, **901** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **264** Partition 3 validated REA records (**30** new records across
  `22` `analyze_function` + `8` `read_bytes`, **234** reused Layer 48 records;
  combined with Partition 1's **367** and Partition 2's **743** records for
  **1374** disjoint validated records total; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`).
- Verified **106/106** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **84** contract tests on Python 3.14 and 3.15, and **912** clean-public Python
  tests (**312** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 50+ CRT leaf/multi-part/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 50 — CRT wprintf type handlers, lowio text/console writers, DST/TZ & locale helpers (2026-11-18)
- Added 3 fixed-width guest32 lowio/timezone/string layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_lowio_write_result12_32`,
  `rome2_vfs_crt_tz_transition_date12_32`, `rome2_vfs_crt_unicode_string8_32`)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_wio_ops.h](port/recovered_types/vfs_fs_engine_crt_wio_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_wio_ops.c](port/recovered_types/vfs_fs_engine_crt_wio_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_wio_ops.c](port/recovered_types/test_vfs_fs_engine_crt_wio_ops.c)
  (**50** checks) closing all **30** remaining clean single-part CRT runtime
  callees across the 974-function graph (`0x1168750e`..`0x116bc636`) to pass **1,004**
  recovered functions.
- Sealed Partition 3 (**264** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1004** functions, **524** globals, **40** vtables, **931** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  with **38** clean Partition 4 validated REA records (`fresh_partition_p4`,
  `30` `analyze_function` + `8` `read_bytes`; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1412** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **11,304,983B** snapshot).
- Verified **107/107** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **85** contract tests on Python 3.14 and 3.15, and **913** clean-public Python
  tests (**313** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 51+ CRT leaf/multi-part/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 51 — CRT formatting_buffer, FP formatters, UTF-8/MBCS, lseek64, TZ/DST & drive/locale helpers (2026-11-18)
- Added 3 fixed-width guest32 buffer/timezone layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_formatting_buffer1032_32`,
  `rome2_vfs_crt_time_zone_info172_32`, `rome2_vfs_crt_tzname_pair8_32`)
  and bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_fpfmt_ops.h](port/recovered_types/vfs_fs_engine_crt_fpfmt_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_fpfmt_ops.c](port/recovered_types/vfs_fs_engine_crt_fpfmt_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_fpfmt_ops.c](port/recovered_types/test_vfs_fs_engine_crt_fpfmt_ops.c)
  (**67** checks) closing all **27** remaining clean single-part CRT runtime
  callees across the 1,004-function graph (`0x11688991`..`0x116bd871`) to reach
  **1,031** recovered functions.
- Extended Partition 4 (**69** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1031** functions, **537** globals, **40** vtables, **958** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer50`: `31` new records across `27` `analyze_function` + `4`
  `read_bytes`, `38` reused Layer 50 records; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1443** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **23,139,080B** snapshot).
- Verified **108/108** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **86** contract tests on Python 3.14 and 3.15, and **914** clean-public Python
  tests (**314** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 52+ CRT leaf/multi-part/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 52 — CRT UTF-8, FP formatters (`%a/%e/%f/%g`/INF/NAN), lowio `_get_osfhandle`/console & `strncpy_s` helpers (2026-11-18)
- Added 3 fixed-width guest32 mbstate/FP-table/heap-ptr layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_mbstate8_32`,
  `rome2_vfs_crt_fp_nan_inf_table64_32`, `rome2_vfs_crt_unique_heap_ptr4_32`),
  exposed `lc_codepage_08` on `rome2_vfs_crt_threadlocinfo184_32`, and added
  bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_utf8_ops.h](port/recovered_types/vfs_fs_engine_crt_utf8_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_utf8_ops.c](port/recovered_types/vfs_fs_engine_crt_utf8_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_utf8_ops.c](port/recovered_types/test_vfs_fs_engine_crt_utf8_ops.c)
  (**54** checks) closing all **28** remaining clean single-part CRT runtime
  callees across the 1,031-function graph (`0x116889a9`..`0x116bd528`) to reach
  **1,059** recovered functions.
- Extended Partition 4 (**102** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1059** functions, **544** globals, **40** vtables, **986** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer51`: `33` new records across `28` `analyze_function` + `5`
  `read_bytes`, `69` reused Layer 51 records; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1476** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **28,904,212B** snapshot).
- Verified **109/109** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **87** contract tests on Python 3.14 and 3.15, and **915** clean-public Python
  tests (**315** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 53+ CRT leaf/multi-part/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 53 — CRT `_flsbuf`/`_flswbuf`, switch tables, `parse_integer`, `__wctomb_s_l` & `__alldvrm` helpers (2026-11-18)
- Added 3 fixed-width guest32 stream/API-descriptor/SEH4 layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_stdio_stream56_32`,
  `rome2_vfs_crt_api_mod_desc8_32`, `rome2_vfs_crt_seh4_scope16_32`), and added
  bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_fls_ops.h](port/recovered_types/vfs_fs_engine_crt_fls_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_fls_ops.c](port/recovered_types/vfs_fs_engine_crt_fls_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_fls_ops.c](port/recovered_types/test_vfs_fs_engine_crt_fls_ops.c)
  (**75** checks) closing all **19** remaining clean non-overlapping CRT runtime
  callees (`13` single-part + `6` switch-table/two-part tail-jump helpers) across
  the 1,059-function graph (`0x116847e0`..`0x116d7120`) to reach **1,078**
  recovered functions.
- Extended Partition 4 (**127** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1078** functions, **550** globals, **40** vtables, **1005** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer52`: `25` new records across `19` `analyze_function` + `6`
  `read_bytes`, `102` reused Layer 52 records; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1501** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **35,667,118B** snapshot).
- Verified **110/110** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **88** contract tests on Python 3.14 and 3.15, and **916** clean-public Python
  tests (**316** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 54+ CRT leaf/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 54 — CRT scanf adapters, stdio buffer/EOF checks, `__c32rtomb_utf8` & downlevel locale lookup helpers (2026-11-18)
- Corrected `charbuf_14`/`bufsiz_18` field ordering on
  `rome2_vfs_crt_stdio_stream56_32` and added 3 fixed-width guest32 scanf/locale
  layouts in [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_input_char_source32_32`,
  `rome2_vfs_crt_lcid_name_entry8_32`, `rome2_vfs_crt_locale_index_entry8_32`),
  and added bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_scanf_ops.h](port/recovered_types/vfs_fs_engine_crt_scanf_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_scanf_ops.c](port/recovered_types/vfs_fs_engine_crt_scanf_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_scanf_ops.c](port/recovered_types/test_vfs_fs_engine_crt_scanf_ops.c)
  (**73** checks) closing **21** Wave 1+2 clean single-part CRT runtime callees
  across the 1,078-function graph (`0x1168f338`..`0x116b81e9`) to reach
  **1,099** recovered functions.
- Extended Partition 4 (**153** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1099** functions, **555** globals, **40** vtables, **1026** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer53`: `26` new records across `21` `analyze_function` + `5`
  `read_bytes`, `127` reused Layer 53 records; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1527** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **42,447,253B** snapshot).
- Verified **111/111** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **89** contract tests on Python 3.14 and 3.15, and **917** clean-public Python
  tests (**317** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining Layer 55+ CRT leaf/overlapping/thunk
  callees and live runtime execution remain open.

### Layer 55 — CRT env init, multibyte, `_strnicoll`, `common_lseek<int64>` & scanf adapter helpers (2026-11-18)
- Refined `rome2_vfs_crt_input_char_source32_32` (`+0x08` `width_lo_08`/`+0x0c`
  `width_hi_0c`, `+0x18` `succeeded_ptr_18`) and added 4 fixed-width guest32
  mbctype/mbcasemap/SEH4 layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_mbctype_table257_32`, `rome2_vfs_crt_mbcasemap_table256_32`,
  `rome2_vfs_crt_seh4_scope_entry16_32`, `rome2_vfs_crt_seh4_scope_table32_32`),
  and added bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_envinit_ops.h](port/recovered_types/vfs_fs_engine_crt_envinit_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_envinit_ops.c](port/recovered_types/vfs_fs_engine_crt_envinit_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_envinit_ops.c](port/recovered_types/test_vfs_fs_engine_crt_envinit_ops.c)
  (**77** checks; **74** checks in
  [port/recovered_types/test_vfs_fs_engine_crt_scanf_ops.c](port/recovered_types/test_vfs_fs_engine_crt_scanf_ops.c))
  closing **23** clean non-overlapping CRT runtime callees (`20` single-part +
  `1` switch-table `0x1169712a` + `2` two-part `0x1169e653`/`0x116a1729`)
  across the 1,099-function graph (`0x11692d4c`..`0x116b8400`) to reach
  **1,122** recovered functions.
- Extended Partition 4 (**181** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1122** functions, **566** globals, **40** vtables, **1049** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer54`: `28` new records across `23` `analyze_function` + `5`
  `read_bytes`, `153` reused Layer 54 records; combined with Partitions 1–3
  `367 + 743 + 264 = 1374` for **1555** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **46,501,290B** snapshot).
- Verified **112/112** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **90** contract tests on Python 3.14 and 3.15, and **918** clean-public Python
  tests (**318** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; remaining 23 Layer 56 clean CRT callees
  plus NORET/overlapping/thunk entries and live runtime execution remain open.

### Layer 56 — Final CRT Clean Closure: `setmbcp`, `CompareStringEx`, `LCMapStringA`, `getptd`, `setenv` & `strchr` (2026-11-18)
- Added 4 fixed-width guest32 multibyte/codepage/cpinfo layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_crt_multibyte_data544_32`, `rome2_vfs_crt_codepage_info48_32`,
  `rome2_vfs_crt_mbcs_locale_ptrs16_32`, `rome2_vfs_crt_cpinfo20_32`),
  and added bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_crt_mbcp_ops.h](port/recovered_types/vfs_fs_engine_crt_mbcp_ops.h),
  [port/recovered_types/vfs_fs_engine_crt_mbcp_ops.c](port/recovered_types/vfs_fs_engine_crt_mbcp_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_crt_mbcp_ops.c](port/recovered_types/test_vfs_fs_engine_crt_mbcp_ops.c)
  (**70** checks) closing the **final 23 clean non-overlapping CRT runtime callees**
  (`22` single-part + `1` two-part `0x116b56b1`) across the 1,122-function graph
  (`0x116a2c97`..`0x116bf200`) to reach **1,145** recovered functions (**100%
  transitive clean closure**: zero remaining `clean_eng`, `clean_crt`, or
  non-overlapping multi-part callees).
- Sealed Partition 4 (`181` records) and opened fresh Partition 5 (**36**
  validated records) in [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1145** functions, **580** globals, **40** vtables, **1072** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`fresh_partition_p5`: `23` `analyze_function` + `13` `read_bytes`; combined
  with Partitions 1–4 `367 + 743 + 264 + 181 = 1555` for **1591** disjoint
  validated records total; `non_proc_slots=[]`, `resource_constrained_slots=[]`,
  **8,316,221B** snapshot).
- Verified **113/113** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **91** contract tests on Python 3.14 and 3.15, and **919** clean-public Python
  tests (**319** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; NORET/IAT thunks (`19`), overlapping
  shared-tail entries (`7`), further engine/export roots, and live runtime
  execution remain open.

### Layer 57 — Engine/VFS/CRT Tail-Jump Closures & Win32/Winsock IAT Thunks (2026-11-19)
- Added fail-closed `tail_exit` (`direct_jmp` and `iat_jmp`) validation to
  [scripts/type_recovery_contracts.py](scripts/type_recovery_contracts.py),
  locked 4 fixed-width guest32 vector/peer/hash/folder layouts in
  [port/recovered_types/guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  (`rome2_vfs_elem12_vec12_32`, `rome2_vfs_peer_node12_32`,
  `rome2_vfs_folder_hashtable32_32`, `rome2_vfs_folder_node128_32`), and added
  bounded C17 helpers/tests in
  [port/recovered_types/vfs_fs_engine_tail_thunk_ops.h](port/recovered_types/vfs_fs_engine_tail_thunk_ops.h),
  [port/recovered_types/vfs_fs_engine_tail_thunk_ops.c](port/recovered_types/vfs_fs_engine_tail_thunk_ops.c),
  and [port/recovered_types/test_vfs_fs_engine_tail_thunk_ops.c](port/recovered_types/test_vfs_fs_engine_tail_thunk_ops.c)
  (**80** checks) closing all **22** remaining non-overlapping engine/VFS/CRT
  tail-jumpers and Win32/Winsock IAT thunks across the 1,145-function frontier
  (`0x100d12c0`..`0x116c8125`: 10 engine/VFS helpers, 3 CRT tail-jumpers, and
  9 Win32/`WS2_32` IAT thunks) to reach **1,167** recovered functions.
- Extended Partition 5 (**65** validated records) and advanced PE32 contracts in
  [port/recovered_types/contracts.json](port/recovered_types/contracts.json)
  (**1167** functions, **587** globals, **40** vtables, **1094** instruction
  witnesses) and [port/recovered_types/verification.json](port/recovered_types/verification.json)
  (`extending_layer56`: `29` new records across `22` `analyze_function` + `7`
  `read_bytes`, `36` reused Layer 56 records; combined with Partitions 1–4
  `367 + 743 + 264 + 181 = 1555` for **1620** disjoint validated records total;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`, **22,444,408B** snapshot).
- Verified **114/114** native CTest suites on both `/W4 /WX /analyze` and ASan,
  **94** contract tests on Python 3.14 and 3.15, and **922** clean-public Python
  tests (**322** skipped) on Python 3.14 and 3.15 without touching the shared
  Ghidra project or canonical exports; 4 Layer 58 CRT noreturn roots
  (`10120b20`, `11686192`, `116879f9`, `1169b93d`), 3 embedded sub-entries
  (`11696481`, `1169933e`, `116ae512`), further engine/export roots, and live
  runtime execution remain open.

### Layer 58 — Final CRT exception, signal, abort & exit closure (2026-11-19)
- Extended [type_recovery_contracts.py](scripts/type_recovery_contracts.py) and
  [test_type_recovery_contracts.py](scripts/test_type_recovery_contracts.py)
  with fail-closed `noreturn_call` (`0xE8` terminal call) and
  `noreturn_iat_call` (`FF 15` terminal IAT call) verification and mutation tests.
- Extended Partition 5 (`extending_layer57`) across all **30** final CRT
  exception, signal, abort, and exit functions from the 4 `NORET` frontier
  roots (`0x10120b20`, `0x11686192`, `0x116879f9`, `0x1169b93d`, plus
  `0x1168601c`, `0x1168606c`, `0x116bf74d`, `0x1168d0ce`–`0x1168d362`,
  `0x116a176f`–`0x116a23ed`, `0x116a8555`, `0x116a8c48`, and
  `0x116b03fb`–`0x116b06aa` including two-range `raise` `0x116b0517`),
  growing [contracts.json](port/recovered_types/contracts.json)
  to **1,197 functions, 618 globals, 40 vtables, and 1,124 instruction witnesses**
  over **118** Partition 5 validated REA records (**1,673** cumulative across
  Partitions 1–5; `28,032,212B` snapshot; `0` Ghidra mismatches).
- Reused `rome2_vfs_crt_onexit_table12_32`, locked 3 fixed-width
  [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_vfs_crt_std_exception12_32`, `rome2_vfs_crt_throw_info16_32`,
  `rome2_vfs_crt_xcpt_action12_32`), and added bounded C17 reconstruction and
  **109 checks** in [vfs_fs_engine_crt_exit_ops.h](port/recovered_types/vfs_fs_engine_crt_exit_ops.h),
  [vfs_fs_engine_crt_exit_ops.c](port/recovered_types/vfs_fs_engine_crt_exit_ops.c), and
  [test_vfs_fs_engine_crt_exit_ops.c](port/recovered_types/test_vfs_fs_engine_crt_exit_ops.c).
- Verified **115/115** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **97** contract tests on Python 3.14 and 3.15, and **925** clean-public
  Python tests (**325** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports, achieving **100% transitive VFS+CRT
  closure** (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0`; only 3
  already-embedded sub-entry labels `11696481`, `1169933e`, `116ae512`,
  further engine/export roots, and live runtime execution remain open).

### Layer 59 — Partition 6 mod-options exports & startup bootstrap foundation (2026-11-19)
- Sealed Partition 5 (**118** records; **1,673** cumulative across Partitions 1–5)
  and opened fresh Partition 6 (`fresh_partition_p6`) closing all **25** self-contained
  `RET`-bearing functions across both non-`entry_point` Rome II DLL exports
  (ordinals 521–522 `0x113048b0` / `0x11304980` + HKCU registry helpers
  `0x11302cc0` / `0x11303db0`), crash-reporter singleton `0x100e8240`, AppData and
  user-folder resolvers (`0x101016c0`, `0x10120d90`, `0x10122e30`, `0x100e1050`),
  recursive directory scanner & 48B RB-tree (`0x100e3360`, `0x100ea5e0`,
  `0x10102c10`, `0x100f71b0`, `0x100f3000`), `entry_point` continuation keepers
  (`0x101136d0`, `0x101150f0`), startup handler queue registrations (`0x100ea060`,
  `0x100ea4d0`) spanning all 29 vtables (`0x1173f20c..0x1173f2ec`), 228B perf config
  `0x100d24c0`, allocator selector `0x100fcc30`, section timings `0x112dc9f0`,
  formatters (`0x101c89e0`, `0x100de500`, `0x100f4920`), and CRT `strstr`
  (`0x116be670`), growing [contracts.json](port/recovered_types/contracts.json)
  to **1,222 functions, 677 globals, 69 vtables, and 1,149 instruction witnesses**
  over **99** fresh Partition 6 validated REA records (**1,772** cumulative across
  Partitions 1–6; `21,616,716B` snapshot; `0` Ghidra mismatches).
- Locked 5 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_perf_config228_32`, `rome2_startup_user_folder_entry12_32`,
  `rome2_startup_dir_rb_node48_32`, `rome2_startup_timing_slot16_32`,
  `rome2_startup_mod_options2_32`) and added bounded C17 reconstruction and
  **184 checks** in [startup_export_bootstrap_ops.h](port/recovered_types/startup_export_bootstrap_ops.h),
  [startup_export_bootstrap_ops.c](port/recovered_types/startup_export_bootstrap_ops.c), and
  [test_startup_export_bootstrap_ops.c](port/recovered_types/test_startup_export_bootstrap_ops.c).
- Verified **116/116** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **98** contract tests on Python 3.14 and 3.15, and **926** clean-public
  Python tests (**326** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,222** functions; further startup/engine roots and
  live runtime execution remain open).

### Layer 60 — Partition 6 `entry_point` & `0x100ed3c0` startup spine foundation (2026-11-19)
- Extended Partition 6 (`extending_layer59`) closing **29** single-part `RET`-bearing
  functions across `EMPIRE_APP::EMPIRE_APP` (`0x100df270`, observer/pair/terminate/temp-cleanup
  helpers `0x100f0eb0`, `0x1014d170`, `0x10102850`, `0x101046d0`, `0x100fe770`, `0x10122e40`),
  the 11-function UCRT `wchar_t` `string_output_adapter` `vswprintf` cluster
  (`0x11688718..0x1168c120` + wrapper `0x100edfe0`), `entry_point` fatal diagnostic/pointer hex
  formatter/abort prompt (`0x100de6d0`, `0x100f4a10`, `0x101032a0`), cookie-encoded
  `_set_invalid_parameter_handler` (`0x11687a4a`), and section timings completion + WinMM timer
  (`0x112dcaf0`, `0x112b2d40`, `0x106b91a0`, `0x112e2bb0`, `0x10115800`, `0x10115810`),
  growing [contracts.json](port/recovered_types/contracts.json)
  to **1,251 functions, 703 globals, 73 vtables, and 1,178 instruction witnesses**
  over **152** Partition 6 validated REA records (`53` new + `99` reused Layer 59; **1,825**
  cumulative across Partitions 1–6; `45,485,318B` snapshot; `0` Ghidra mismatches).
- Locked 4 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_observer_node12_32`, `rome2_startup_pair8_32`,
  `rome2_startup_wprintf_string_adapter16_32`, `rome2_startup_timing_vec12_32`) and added
  bounded C17 reconstruction and **79 checks** in
  [startup_app_ctor_timing_ops.h](port/recovered_types/startup_app_ctor_timing_ops.h),
  [startup_app_ctor_timing_ops.c](port/recovered_types/startup_app_ctor_timing_ops.c), and
  [test_startup_app_ctor_timing_ops.c](port/recovered_types/test_startup_app_ctor_timing_ops.c).
- Verified **117/117** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **99** contract tests on Python 3.14 and 3.15, and **927** clean-public
  Python tests (**327** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,251** functions; remaining startup/handler roots and
  live runtime execution remain open).

### Layer 61 — Partition 6 startup handlers, teardown & CRT stdio close cluster (2026-11-19)
- Extended Partition 6 (`extending_layer60`) closing **31** single-part `RET`-bearing
  functions across startup log closer `"End Logging\r\n"` (`0x100e32e0`), the complete
  17-function UCRT stdio close/fwrite stack (`0x11687a7a..0x116bc6d8`: `_feof`, `_fwrite`,
  `__fwrite_nolock`, `_fclose`, `__fclose_nolock`, `__acrt_stdio_free_stream`, `__close`,
  `__close_nolock`, `___acrt_stdio_free_buffer_nolock`, `__free_osfhnd` with `SetStdHandle`
  & SEH4 lock/unlock helpers), 3 `EMPIRE_APP` teardown callees (`0x100d3620`, `0x100e7690`,
  `0x10121170`), and 10 startup handler vtable `slot0`/`slot1` methods (`0x100d38b0`,
  `0x100e14d0`, `0x100e16a0`, `0x100e1820`, `0x100e1a70`, `0x100e85d0`, `0x100e8be0`,
  `0x100e8e50`, `0x100e9230`, `0x100ea040`, including `0x100e8e50`/`0x100e9230` logging
  to `0x112dcaf0`), growing [contracts.json](port/recovered_types/contracts.json) to
  **1,282 functions, 712 globals, 73 vtables, and 1,209 instruction witnesses** over
  **196** Partition 6 validated REA records (`44` new = `25` `analyze_function` + `6`
  `resolve_containing_procedure` + `13` `read_bytes` including 6 CFG-verified vtable-slot
  `non_proc_slots`; `152` reused Layer 60; **1,869** cumulative across Partitions 1–6;
  `55,880,972B` snapshot; `0` Ghidra mismatches).
- Locked 4 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_log_file_box8_32`, `rome2_startup_fwrite_capture16_32`,
  `rome2_startup_handler_slot4_32`, `rome2_startup_crt_ioinfo56_32`) and added bounded C17
  reconstruction and **95 checks** in
  [startup_handler_stdio_close_ops.h](port/recovered_types/startup_handler_stdio_close_ops.h),
  [startup_handler_stdio_close_ops.c](port/recovered_types/startup_handler_stdio_close_ops.c),
  and [test_startup_handler_stdio_close_ops.c](port/recovered_types/test_startup_handler_stdio_close_ops.c).
- Verified **118/118** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **100** contract tests on Python 3.14 and 3.15, and **933** clean-public
  Python tests (**328** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,282** functions; remaining startup/handler roots and
  live runtime execution remain open).

### Layer 62 — Partition 6 startup input, message pump, console registry & helper cluster (2026-11-19)
- Extended Partition 6 (`extending_layer61`) closing **33** single-part `RET`-bearing
  functions across all 8 clean `0x100ec5c0` callees (`0x101061b0` `PeekMessageW` /
  `TranslateMessage` / `DispatchMessageW` message pump, `0x1010eda0` DirectInput
  keyboard/mouse poller, `0x10101980` `GetSystemPowerStatus` mapper, `0x112ac3f0` 64-bit
  delta, `0x112bff20` flag read, `0x112e2b00` / `0x112e2c20` `/1000` ms timers with
  `__ultod3` `0x11683d60`, and `0x100f2d60` NUL-prefixed UTF-16 concat), 15 functions
  closing 8 of 12 `0x100e2980` callees (48B RB-tree iterator/min/max/rotations/destroy/erase
  `0x100e0ff0`..`0x100ec560`, UTF-16 compare/rfind/%s formatters `0x100f5f20`..`0x1011fb70`,
  AppData subpath builders `0x100ddfc0`/`0x10121350`, and `wfstream` filebuf open/close
  `0x11347290`/`0x11349100`), plus the full 9-function `0x1173f2ac` Warscape console
  registry closure (`0x100d1e30`..`0x100fd130`, including CFG-verified 97B `non_proc_slot`
  `0x100e8660`), growing [contracts.json](port/recovered_types/contracts.json) to
  **1,315 functions, 739 globals, 76 vtables, and 1,242 instruction witnesses** over
  **252** Partition 6 validated REA records (`56` new = `32` `analyze_function` + `1`
  `resolve_containing_procedure` + `23` `read_bytes`; `196` reused Layer 61; **1,925**
  cumulative across Partitions 1–6; `70,481,281B` snapshot; `0` Ghidra mismatches).
- Locked 4 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_dinput_mouse16_32`, `rome2_startup_mouse_pub16_32`,
  `rome2_startup_sys_power_status12_32`, `rome2_startup_console_node_prefix64_32`) and
  added bounded C17 reconstruction and **83 checks** in
  [startup_input_msg_console_ops.h](port/recovered_types/startup_input_msg_console_ops.h),
  [startup_input_msg_console_ops.c](port/recovered_types/startup_input_msg_console_ops.c),
  and [test_startup_input_msg_console_ops.c](port/recovered_types/test_startup_input_msg_console_ops.c).
- Verified **119/119** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **101** contract tests on Python 3.14 and 3.15, and **934** clean-public
  Python tests (**329** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,315** functions; remaining startup/handler roots and
  live runtime execution remain open).

### Layer 63 — Partition 7 narrow vsprintf/sprintf & engine system-info builder cluster (2026-11-24)
- Sealed Partition 6 (`252` records) and opened fresh Partition 7 (`fresh_partition_p7`)
  closing **32** single-part `RET`-bearing engine & CRT functions (`0x112f6190`
  `os_build_system_info_string`, `0x10126cd0` `crt_sprintf`, `0x1168c0d8`
  `___stdio_common_vsprintf`, `0x1168859a` `common_vsprintf<char>`, all 27
  `output_processor<char>` / `string_output_adapter<char>` helpers
  `0x11688abd..0x1168bcef`, and `0x1169de89` `_strtol`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,347 functions,
  750 globals, 76 vtables, and 1,274 instruction witnesses** over **40**
  Partition 7 validated REA records (`32` `analyze_function` + `8` `read_bytes`;
  `non_proc_slots=[]`, `resource_constrained_slots=[]`; **1,965** cumulative across
  Partitions 1–7; `9,880,571B` snapshot; `0` Ghidra mismatches).
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_memory_status_ex64_32`,
  `rome2_startup_narrow_printf_adapter16_32`,
  `rome2_startup_narrow_printf_processor1100_32`) and added bounded C17
  reconstruction and **62 checks** in
  [startup_sysinfo_vsprintf_ops.h](port/recovered_types/startup_sysinfo_vsprintf_ops.h),
  [startup_sysinfo_vsprintf_ops.c](port/recovered_types/startup_sysinfo_vsprintf_ops.c),
  and [test_startup_sysinfo_vsprintf_ops.c](port/recovered_types/test_startup_sysinfo_vsprintf_ops.c).
- Verified **120/120** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **102** contract tests on Python 3.14 and 3.15, and **965** clean-public
  Python tests (**332** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,347** functions; remaining `entry_point` spine
  roots across Layers 64–71 and live runtime execution remain open).

### Layer 64 — Partition 7 narrow vfprintf/fprintf & lowio _read cluster (2026-11-24)
- Extended Partition 7 (`extending_layer63_batched_p7`) closing **27** CRT narrow
  `vfprintf`/`fprintf` and lowio `_read` functions (`0x100edfb0` `crt_fprintf`,
  `0x1168bfab` `___stdio_common_vfprintf`, full `stream_output_adapter<char>` /
  `output_processor<char>` stack `0x1168809c..0x1168be6e`, two-part `0x116aaee6`
  `_read` [`0x116aaee6..0x116aafc0` + `0x116aafcf..0x116aaff9`], `0x116aaffa`
  `_read_nolock`, and CR-LF/`^Z`/UTF-8/UTF-16LE/`ReadConsoleW` translators
  `0x116aa9e2..0x116aae6b`), growing [contracts.json](port/recovered_types/contracts.json)
  to **1,374 functions, 755 globals, 76 vtables, and 1,301 instruction witnesses**
  over **72** Partition 7 validated REA records (`32` new = `27` `analyze_function` +
  `5` `read_bytes`; `40` reused Layer 63; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`; **1,997** cumulative across Partitions 1–7;
  `48,909,660B` shared Partition 7 snapshot; `0` Ghidra mismatches).
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_vfprintf_stream_adapter8_32`,
  `rome2_startup_vfprintf_lambda_ctx20_32`,
  `rome2_startup_crt_ioinfo_read56_32`) and added bounded C17 reconstruction and
  **50 checks** in [startup_vfprintf_read_ops.h](port/recovered_types/startup_vfprintf_read_ops.h),
  [startup_vfprintf_read_ops.c](port/recovered_types/startup_vfprintf_read_ops.c),
  and [test_startup_vfprintf_read_ops.c](port/recovered_types/test_startup_vfprintf_read_ops.c).
- Verified **121/121** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **103** contract tests on Python 3.14 and 3.15, and **966** clean-public
  Python tests (**333** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,374** functions; remaining `entry_point` spine
  roots across Layers 65–71 and live runtime execution remain open).

### Layer 65 — Partition 7 stdio openfile, parse_mode, _sopen & lowio handle cluster (2026-11-24)
- Extended Partition 7 (`extending_layer63_batched_p7`) closing **37** CRT stdio open,
  mode-parser, `_sopen`, lowio handle-array/allocator, `_wcsnicmp`, `_setmode`,
  and `_chsize` functions (two-part `0x1168d030` `_strncmp`, `0x116a896e`
  `InitializeCriticalSectionEx` loader, `0x116aa31d..0x116aa9ac`
  `__acrt_stdio_parse_mode<char/wchar_t>` + 8 flag helpers,
  `0x116aa7b2`/`0x116aa835` `common_openfile<char/wchar_t>`,
  `0x116ae68f..0x116ae9bf` lowio handle pages & `_alloc_osfhnd`,
  `0x116aeb77..0x116af5f4` `common_sopen_dispatch<char/wchar_t>` / `decode_options`
  / `configure_text_mode` / `truncate_ctrl_z_if_present`, `0x116b844f`/`0x116b849b`
  `__wcsnicmp`/`_l`, and `0x116bc6de..0x116bc827` `_get_fmode`/`_setmode_nolock`/
  `__crt_seek_guard`/`_chsize_nolock`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,411 functions,
  773 globals, 76 vtables, and 1,338 instruction witnesses** over **127**
  Partition 7 validated REA records (`55` new = `37` `analyze_function` +
  `18` `read_bytes`; `72` reused Layer 64; `non_proc_slots=[]`,
  `resource_constrained_slots=[]`; **2,052** cumulative across Partitions 1–7;
  `48,909,660B` shared Partition 7 snapshot; `0` Ghidra mismatches).
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_crt_stdio_mode12_32`,
  `rome2_startup_crt_file_options24_32`,
  `rome2_startup_crt_seek_guard28_32`) and added bounded C17 reconstruction and
  **64 checks** in [startup_stdio_stream_ops.h](port/recovered_types/startup_stdio_stream_ops.h),
  [startup_stdio_stream_ops.c](port/recovered_types/startup_stdio_stream_ops.c),
  and [test_startup_stdio_stream_ops.c](port/recovered_types/test_startup_stdio_stream_ops.c).
- Verified **122/122** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **104** contract tests on Python 3.14 and 3.15, and **967** clean-public
  Python tests (**334** skipped) on Python 3.14 and 3.15 without touching the
  shared Ghidra project or canonical exports (`clean_eng=0`, `clean_crt=0`,
  `noret_or_thunk=0` across **1,411** functions; remaining `entry_point` spine
  roots across Layers 66–71 and live runtime execution remain open).

### Layer 66 — Partition 7 seal: fopen/fsopen/fread_s/fseek/ftell/__alldiv & engine manifest/exit-telemetry/_Fiopen cluster (2026-11-24)
- Sealed Partition 7 (`extending_layer63`) closing **37** engine manifest,
  exit-telemetry, `_Fiopen`, `__alldiv`, CRT stdio (`_fsopen`, `fopen`, `fread_s`,
  `_fseek_nolock`, `_ftell_nolock`, stream allocators), CRT exit/abort, and lowio
  open/pipe functions (`0x100e2980..0x116ab534`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,448** functions,
  **801** globals (`28` Layer 66 non-overlapping globals including `3` `.bss`
  `zero_fill` slots `0x119f3174`/`0x12125c34`/`0x12125c38`), **78** vtables
  (`0x1173db1c`, `0x1173db4c`), and **1,375** instruction witnesses (`193`
  Partition 7 validated REA records: `66` new + `127` reused Layer 65,
  `non_proc_slots=[]`, `resource_constrained_slots=[]`; **2,118** cumulative across
  Partitions 1–7; `48,909,660B` snapshot; `0` Ghidra mismatches).
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_engine_file_box8_32`,
  `rome2_startup_crt_iobuf_full56_32`, `rome2_startup_fiopen_entry12_32`) and
  added bounded C17 reconstruction and **33 checks** in
  [startup_fopen_fread_init_ops.h](port/recovered_types/startup_fopen_fread_init_ops.h),
  [startup_fopen_fread_init_ops.c](port/recovered_types/startup_fopen_fread_init_ops.c),
  and [test_startup_fopen_fread_init_ops.c](port/recovered_types/test_startup_fopen_fread_init_ops.c).
- Verified **123/123** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **105** contract tests on Python 3.14 and 3.15 (`10,885` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **968** clean-public Python tests (**335** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,448** functions; remaining `115`
  `entry_point` spine functions across Layers 67–71 Partition 8 and live runtime
  execution remain open).

### Layer 67 — Partition 8 start: engine DB, EMPIRE_APP teardown, Warscape open_handler & CRT x87/SSE2 FP cluster (2026-11-24)
- Opened fresh Partition 8 (`fresh_partition_p8`) closing **24** engine DB,
  `EMPIRE_APP` destructor (`0x100e0650`), Warscape `open_handler` (`0x100d81c0`),
  `la_gioconda` UI, hash-map/slab-pool (`0x106d1a90`..`0x112bb3f0`, `direct_jmp`
  `0x10ca3810 -> 0x10ca3740`), and CRT x87/SSE2 FP control-word
  (`0x101150a0`, `0x11698a7c`..two-part SEH4 `0x116adaed`) functions, growing
  [contracts.json](port/recovered_types/contracts.json) to **1,472** functions,
  **818** globals (`17` Layer 67 non-overlapping globals), **79** vtables
  (`0x1173f200 -> 0x100e11e0`), and **1,399** instruction witnesses (`41`
  Partition 8 validated REA records: `24` `analyze_function` + `17`
  `read_bytes`, `reused_layer66_evidence_records=0`, `non_proc_slots=[]`,
  `resource_constrained_slots=[]`; **2,159** cumulative across Partitions 1–8;
  `123,442,666B` snapshot; `0` unpinned internal callees).
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_db_hash_bucket12_32`,
  `rome2_startup_db_hash_iter12_32`, `rome2_startup_db_desc_entry28_32`) and
  added bounded C17 reconstruction and **33 checks** in
  [startup_engine_db_fp_ops.h](port/recovered_types/startup_engine_db_fp_ops.h),
  [startup_engine_db_fp_ops.c](port/recovered_types/startup_engine_db_fp_ops.c),
  and [test_startup_engine_db_fp_ops.c](port/recovered_types/test_startup_engine_db_fp_ops.c).
- Verified **124/124** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **106** contract tests on Python 3.14 and 3.15 (`10,902` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **969** clean-public Python tests (**336** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,472** functions; remaining `91`
  `entry_point` spine functions across Layers 68–71 Partition 8 and live runtime
  execution remain open).

### Layer 68 — Partition 8 video overlay, cursor, DB reader/loader & RB-tree/FxName cluster (2026-11-24)
- Extended Partition 8 (`extending_layer67_batched_p8`) closing **30** video
  overlay & `ShowCursor` controls (`0x100dd4c0`, `0x10115370`, `0x10ca63f0`,
  `0x10c8a0b0`, `0x10ce6120`), `videos_tables` / `subtitle_timings_tables`
  database readers/loaders/parsers (`0x10c99c60`, `0x10cc18c0`..`0x10ce6120`,
  `0x10d33170`..`0x10de06e0`), and `FxName` / RB-tree join/lookup helpers
  (`0x110e2700`..`0x112d9960`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,502** functions,
  **859** globals (`41` Layer 68 non-overlapping globals including `0x1172f764`
  `USER32!ShowCursor`, `1B` cursor flags `0x11970645`/`0x11970646`, and `16`
  video enum mode strings), **85** vtables (`6` new 2-slot vtables
  `0x11768574`, `0x117e2588`, `0x117e29fc`, `0x117e2a04`, `0x117ee52c`,
  `0x117ff0d0`), and **1,429** instruction witnesses (`112` Partition 8 validated
  REA records: `71` new + `41` reused Layer 67, `non_proc_slots=[]`,
  `resource_constrained_slots=[]`; **2,230** cumulative across Partitions 1–8;
  `123,442,666B` snapshot; `0` unpinned internal callees).
- Locked 4 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_video_overlay_req20_32`,
  `rome2_startup_video_play_opts36_32`, `rome2_startup_db_record_base24_32`,
  `rome2_startup_subtitle_row68_32`) and added bounded C17 reconstruction and
  **30 checks** in
  [startup_video_device_cfg_ops.h](port/recovered_types/startup_video_device_cfg_ops.h),
  [startup_video_device_cfg_ops.c](port/recovered_types/startup_video_device_cfg_ops.c),
  and [test_startup_video_device_cfg_ops.c](port/recovered_types/test_startup_video_device_cfg_ops.c).
- Verified **125/125** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **107** contract tests on Python 3.14 and 3.15 (`10,942` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **970** clean-public Python tests (**337** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,502** functions; remaining `61`
  `entry_point` spine functions across Layers 69–71 Partition 8 and live runtime
  execution remain open).

### Layer 69 — Partition 8 remote-assert socket, WS2_32 thunk, assert dialog & wide-formatter cluster (2026-11-24)
- Extended Partition 8 (`extending_layer68_batched_p8`) closing **23** remote-assert
  socket accept/recv/poll functions (`0x100f3b40`, `0x10113510`, `0x10cba480`,
  `0x10cba4c0`, `0x10cba590` → `0x10cba7a0`, `0x10cbae00`), two WS2_32 IAT JMP
  thunks (`0x116c80b9` `accept`, `0x116c80e9` `ntohs`), the assert `DLGTEMPLATEW`
  dialog builders (`0x100f6220`, `0x10101e30`), wide format/radix helpers
  (`0x100eeb50`, `0x100f5630`, `0x10100700`), byte/UTF-16 buffer helpers
  (`0x100f1bf0`, `0x100ffa10`, `0x10106230`, `0x10115e10`), and the `FxName`
  rolling hash and open-addressed insert (`0x11370160`, `0x10cbaf70`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,525** functions,
  **873** globals (`14` Layer 69 non-overlapping globals including IAT slots
  `0x1172f6f0` `USER32!DialogBoxIndirectParamW`, `0x1172f82c` `WS2_32!ntohs` and
  `0x1172f878` `WS2_32!accept`, six UTF-16LE dialog strings and the
  `0x117e1a08` remote-assert banner), **85** vtables (none new), and **1,452**
  instruction witnesses (`158` Partition 8 validated REA records: `46` new +
  `112` reused Layer 68, `non_proc_slots=[]`, `resource_constrained_slots=[]`;
  **2,276** cumulative across Partitions 1–8; `123,442,666B` snapshot; `0`
  unpinned internal callees).
- Admitted the `direct_jmp_short` tail-exit kind in
  [type_recovery_contracts.py](scripts/type_recovery_contracts.py): `0x10cba590`
  leaves through the two-byte `EB 1E` at `0x10cba780` into the separately
  indexed continuation `0x10cba7a0`. The validator checks the opcode, the
  rel8 target and the stack-pop agreement, and a mismatched target is rejected.
- Locked 3 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_remote_socket_entry24_32`,
  `rome2_startup_assert_dlg_hdr24_32`, `rome2_startup_fx_name_bucket20_32`) and
  added bounded C17 reconstruction and **20 checks** in
  [startup_remote_socket_net_ops.h](port/recovered_types/startup_remote_socket_net_ops.h),
  [startup_remote_socket_net_ops.c](port/recovered_types/startup_remote_socket_net_ops.c),
  and [test_startup_remote_socket_net_ops.c](port/recovered_types/test_startup_remote_socket_net_ops.c).
- Verified **126/126** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **109** contract tests on Python 3.14 and 3.15 (`10,953` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **972** clean-public Python tests (**338** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,525** functions; remaining `38`
  `entry_point` spine functions across Layers 70–71 Partition 8 and live runtime
  execution remain open).

### Layer 70 — Partition 8 touch-gesture recognizer, input-handler dispatch, mouse-state & acosf cluster (2026-11-24)
- Extended Partition 8 (`extending_layer69_batched_p8`) closing **21** functions:
  the touch-gesture recognizer (`0x100d8430` raw-touch ingest, `0x100d89a0`
  state step, `0x100da620` pinch/rotate record, `0x100d9880` record replay into
  pointer events, `0x100dcfe0` per-frame tick with flick inertia), the input
  manager (`0x100dd7a0` update, `0x100dd280` primary and `0x100ddcd0` secondary
  handler dispatch), the published mouse-state helpers (`0x100f1090`,
  `0x100f1100`, `0x100f1160`, `0x10103c50`), two-touch span and signed-angle
  measures taking two by-value 48B records (`0x100d7b80`, `0x100d7f30`, both
  `ret 0x60`), four `{capacity, count, data}` push helpers for 48B/44B/64B
  elements (`0x100d9e40`, `0x100d9f80`, `0x100da2b0`, `0x100da3f0`), two
  twelve-dword copies (`0x100d2690`, `0x100d6910`) and the register-argument
  `libm_sse2_acosf` (`0x1168cad5`), growing
  [contracts.json](port/recovered_types/contracts.json) to **1,546** functions,
  **889** globals (`16` Layer 70 non-overlapping globals: `.rdata` binary32
  constants `0x1173e2b4` `0.0`, `0x1173e2c0` `0.25`, `0x1173e2c4` `0.5`,
  `0x1173e2f0`/`0x1173e2f8` `±57.288353`, the `acosf` tables `0x1190ed40`,
  `0x1190f540..0x1190f560` and `0x11914e40`, the `.data` tunables `0x119331d8`
  `-0.1`, `0x119331dc` `100.0` and `0x119331e0` `8.0`, the `0x11933c7c`
  mouse-valid byte and the `0x119344c0`/`0x119344d0` pointer state), **85**
  vtables (none new), and **1,473** instruction witnesses (`198` Partition 8
  validated REA records: `40` new + `158` reused Layer 69, `non_proc_slots=[]`,
  `resource_constrained_slots=[]`; **2,316** cumulative across Partitions 1–8;
  `123,442,666B` snapshot; `0` unpinned internal callees).
- The cluster is named from its disassembly, not from the library-match labels
  in the whole-binary index (`facefx_playback_state_machine_update` and
  `facefx_collect_results_clamp_copy` for `0x100d89a0`/`0x100dd7a0`): the code
  tracks touch points by id, classifies tap, long-press, drag, pinch/rotate and
  three-finger swipes, and forwards records and synthesized pointer events to
  two handler lists. Four data operands without a retained `read_bytes` record
  (`0x1173e2cc`, `0x1173e2f4`, `0x1173e310`, `0x119331d4`) and the
  uninitialized `.data` cells `0x119f30a0` and `0x119f3d90..0x119f3dbf` stay
  unpinned and are recorded as limitations in `rea_layer70_evidence`; the two
  `acosf` tables are pinned for the 64 bytes each record returned.
- Locked 6 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_raw_touch24_32`, `rome2_startup_touch_point48_32`,
  `rome2_startup_mouse_state40_32`, `rome2_startup_input_event44_32`,
  `rome2_startup_input_state88_32`, `rome2_startup_gesture_record64_32`) and
  added bounded C17 reconstruction and **56 checks** in
  [startup_touch_gesture_input_ops.h](port/recovered_types/startup_touch_gesture_input_ops.h),
  [startup_touch_gesture_input_ops.c](port/recovered_types/startup_touch_gesture_input_ops.c),
  and [test_startup_touch_gesture_input_ops.c](port/recovered_types/test_startup_touch_gesture_input_ops.c).
  Floating results use the host libm and are not claimed bit-identical to the
  table-driven SSE2 `acosf`; record fields the original leaves as uninitialized
  stack are zero in the port.
- [build_whole_binary_contracts.py](scripts/build_whole_binary_contracts.py) now
  writes `manifest.json` and `summary.md` with LF line endings on every host.
- Verified **127/127** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **110** contract tests on Python 3.14 and 3.15 (`10,969` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **973** clean-public Python tests (**339** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,546** functions; remaining `17`
  `entry_point` spine functions in Layer 71 Partition 8 and live runtime
  execution remain open).

### Layer 71 — Partition 8 sealed: entry_point, application run loop, frame step & per-frame screen-manager update (2026-11-24)
- Sealed Partition 8 (`extending_layer70_batched_p8`) by closing the last
  **17** functions of the `entry_point` spine: `0x100edd70` `entry_point`
  (two body ranges around its SEH funclets, GameExplorer access check,
  `-no_exception_handler` switch), `0x100ed3c0` application run loop,
  `0x100ec5c0` frame step (frame-rate cap, frames-per-second log lines,
  time-to-first-frame log), `0x100dbf80` per-frame screen-manager update
  (frame clock, 300 ms clamp, time scale, 50-entry frame-time ring, handler
  step loop with transition codes 1–6, render and present), `0x100d6cc0`
  name-prefix entry removal, `0x100d9d90` pointer-vector push, `0x10cb0440`
  advice enable, the interface tail calls `0x10c8fff0`/`0x10c914d0`, the time
  accumulators `0x10cb8420`/`0x10cb8450`/`0x10cb8480`, the 64-bit helpers
  `0x104274b0`/`0x112ac410`/`0x112e2bf0`, the `0x100f6940` FP control-word
  check and the `0x10114ee0` wait-parameter setter, growing
  [contracts.json](port/recovered_types/contracts.json) to **1,563** functions,
  **922** globals (`33` Layer 71 non-overlapping globals: seven IAT slots for
  `QueryPerformanceCounter`, `IsWindow`, `SysAllocString`, `SysFreeString`,
  `CoInitialize`, `CoCreateInstance` and `CoUninitialize`, ten `.rdata`
  strings, the GameExplorer class and interface GUIDs `0x1173f838`/`0x1173f848`,
  the `0x11923d98` SEH scope record, and thirteen `.data` cells: the
  `0x11933188..0x11933198` counter-sample vector, the `0x11933ad0`
  first-frame flag, `0x11934468`, `0x1196fc24` and `0x119ef0c8..0x119ef0cf`),
  **85** vtables (none new), and **1,495** instruction witnesses (`257`
  Partition 8 validated REA records: `59` new + `198` reused Layer 70,
  `non_proc_slots=[]`, `resource_constrained_slots=[]`; **2,375** cumulative
  across Partitions 1–8; `123,442,666B` snapshot).
- Closure is stated for what was measured. A linear sweep of all **1,563**
  recovered bodies, recorded as `closure_audit` in `rea_layer71_evidence` and
  re-decoded from the image by the contract tests, finds **0** direct CALL
  edges leaving the recovered set. Jump edges do not all close: **12** direct
  JMP/Jcc edges (**9** targets) leave the recovered bodies. One is new:
  `0x10cb0440` leaves through `JNZ` at `0x10cb045e` into the 716-byte
  `0x10cb6520`, which has no retained evidence and is not recovered; the port
  models it as a callback. Eleven predate this layer (`0x100d2c80` into the
  2,569-byte `0x100dacb0`, `0x10fd9500` into its SEH epilogue, and CRT tails
  from `0x11695ee2`, `0x116b82f0`, `0x116b8348` and `0x116b856e`).
  `entry_point` also takes two unrecovered code addresses as operands, the SEH
  frame handler `0x116be3d8` and the invalid-parameter handler `0x100ee5d0`;
  both are pinned as witnesses. "Sealed" therefore means the CALL-edge metric
  this registry has used throughout, not that every reachable instruction is
  recovered.
- `0x100ec5c0` returns only `0` or `2`, so the restart branch of `0x100ed3c0`
  (taken on `1`) is unreachable with this body. Six strings longer than their
  24-byte `read_bytes` record are pinned as prefixes, and the uninitialized
  `.data` operands listed in `rea_layer71_evidence` stay unpinned.
- Locked 7 fixed-width [guest32_layouts.h](port/recovered_types/guest32_layouts.h)
  layouts (`rome2_startup_u64_pair8_32`, `rome2_startup_ptr_vec16_32`,
  `rome2_startup_frame_time12_32`, `rome2_startup_frame_time16_32`,
  `rome2_startup_handler_step24_32`, `rome2_startup_ui_entry12_32`,
  `rome2_startup_seh_scope12_32`) and added bounded C17 reconstruction and
  **161 checks** in
  [startup_entry_frame_loop_ops.h](port/recovered_types/startup_entry_frame_loop_ops.h),
  [startup_entry_frame_loop_ops.c](port/recovered_types/startup_entry_frame_loop_ops.c),
  and [test_startup_entry_frame_loop_ops.c](port/recovered_types/test_startup_entry_frame_loop_ops.c).
  Virtual slots, Win32/COM/CRT calls and already-recovered callees are
  injected callbacks; the frames-per-second line uses host `snprintf` and is
  not claimed digit-identical to the original hand-laid `_fcvt_s` output on
  ties; a null top handler is skipped where the original would fault.
- Verified **128/128** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **111** contract tests on Python 3.14 and 3.15 (`10,995` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **974** clean-public Python tests (**340** skipped) on Python 3.14 and 3.15
  without touching the shared Ghidra project or canonical exports (`clean_eng=0`,
  `clean_crt=0`, `noret_or_thunk=0` across **1,563** functions; no `entry_point`
  spine function remains; the `0x10cb6520` tail-jump edge, live runtime
  execution and whole-engine recovery remain open).

### Layer 72 — Partition 9 start: preferences script writer, SEH4 validation/unwind & CRT tail closures (2026-11-24)

- Opened **Partition 9** in [out/startup-layer72-20261124](out/startup-layer72-20261124/) (`fresh_partition_p9`) using REA headless/MCP Ghidra analysis, closing **25** functions across `0x100d12d0..0x116d7310` and reducing open direct jump edges leaving recovered bodies from **12** (9 targets) to **3** (`0x10cb0440->0x10cb6520`, `0x11695ee2->0x11695ffa`, `0x11695ee2->0x11695e3c`) while keeping `open_direct_call_edges == 0`:
  - Preferences script writer & wide ostream helpers (`0x100dacb0`, `0x100d12d0`, `0x100d14d0`, `0x100d6570`, `0x11346aa0`, `0x11349f80`, `0x10104ac0`, `0x1168e944`),
  - SEH epilogue tail (`0x10fd964a`), CRT x87 CW restore / `__math_exit` (`0x116b326e`, `0x116b327b`), SSE2 `log10` (`0x116bd580`, `0x116bd59e`), `___ascii_strnicmp` (`0x116bd810`),
  - CRT SEH4/PE validation, `RtlUnwind`, and NLG unwind runtime (`0x116c09ae`, `0x116c09f0`, `0x116c0a56`, `0x116c0b0c`, `0x116c0b2b`, `0x116c0b30`, `0x116c0bf0` across 3 ranges, `0x116c0f9d`, `0x116d7200`, `0x116d7250` across 2 ranges, `0x116d7310`).
- Extended [contracts.json](port/recovered_types/contracts.json) to **1,588** functions,
  **935** globals (`13` Layer 72 non-overlapping globals: IAT slot `0x1172f118` `RtlUnwind`, preference delimiters `0x1173e288..0x1173e2b0`, mode strings `0x117420b4`/`0x117420bc`, 256-byte SSE2 `log10` constants `0x1191ec30`, EH guard pointer block `0x1191fd70`, SEH4 scope tables `0x11925c68`/`0x119264a0`, and NLG destination state `0x119ec740`), **85** vtables, and **1,516** instruction witnesses (`+21`), backed by **42** validated REA records (`25` `analyze_function`, `2` `resolve_containing_procedure` confirming `0x100ee5d0` & `0x116be3d8` `not_in_procedure`, `15` `read_bytes`; **2,417** cumulative across Partitions 1–9).
- Locked 5 fixed-width `guest32_layouts.h` views (`rome2_startup_envvar_pref88_32`, `rome2_startup_crt_file_box8_32`, `rome2_startup_eh3_reg16_32`, `rome2_startup_nlg_dest16_32`, `rome2_startup_pe_sec_hdr40_32`) and bounded C17 models in [startup_prefs_seh_tail_ops.h](port/recovered_types/startup_prefs_seh_tail_ops.h) and [startup_prefs_seh_tail_ops.c](port/recovered_types/startup_prefs_seh_tail_ops.c), exercised by **35 check groups** in [test_startup_prefs_seh_tail_ops.c](port/recovered_types/test_startup_prefs_seh_tail_ops.c).
- Verified **129/129** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **112** contract tests on Python 3.15 (`11,007` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **975** clean-public Python tests (**342** skipped) on Python 3.14 and 3.15
  (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0` across **1,588** functions;
  3 remaining jump targets `0x11695ffa`/`0x11695e3c`/`0x10cb6520` queued across Layers 73–79).

### Layer 73 — CRT `__crt_strtox` floating-point parser & `0x11695ffa` closure (2026-11-24)

- Extended **Partition 9** in [out/startup-layer73-20261124](out/startup-layer73-20261124/) (`extending_layer72_batched_p9`) across **35** CRT `__crt_strtox` / `__crt_stdio_input` / `fegetround` functions (`0x1168f0d4..0x116b89b1`), closing jump target `0x11695ffa` and verifying 9B tail target `0x11695e3c` as `not_in_procedure` (`non_proc_slots`), reducing open direct jump edges from **3** to **2** (`0x11695ee2->0x11695e3c` non-proc tail, `0x10cb0440->0x10cb6520`) while keeping `open_direct_call_edges == 0`:
  - `0x1168f0d4..0x1169136e`: `assemble_floating_point_snan`, `assemble_floating_point_value_t<float|double>`, decimal & hexfloat string converters, `parse_floating_point<string_input_adapter<char>>`, `parse_floating_point_from_source`, infinity / `NAN(IND|SNAN|charseq)` matchers, and `parse_floating_point_write_result`.
  - `0x1169206a..0x11696481`: `process_floating_point_specifier_t<float|double>`, `write_floating_point`, cleanup lambda `0x11692f24`, `as_double`/`as_float`, `assemble_floating_point_infinity`/`zero`/`value`/`from_big_integer`, mantissa masks, 7,487B big-integer decimal converter `0x11693706` (retained untruncated in `fn-11693706-bundle-record.json`), `0x11695445` hexfloat converter, `0x11695ffa` float/double specifier dispatcher, `0x11696481` whitespace skip, plus `0x116ab791` `fegetround` and `0x116b89b1`.
- Extended [contracts.json](port/recovered_types/contracts.json) to **1,623** functions,
  **940** globals (`5` UTF-16LE assertion strings `0x119103d0..0x1191050c`), **85** vtables, and **1,529** instruction witnesses (`+13`), backed by **84** Partition 9 validated REA records (`42` reused Layer 72 + `42` new Layer 73; **2,459** cumulative across Partitions 1–9).
- Locked 4 fixed-width `guest32_layouts.h` views (`rome2_startup_crt_fp_value8_32`, `rome2_startup_crt_fp_string780_32`, `rome2_startup_crt_big_int464_32`, `rome2_startup_crt_input_proc112_32`) and bounded C17 models in [startup_crt_strtox_fp_ops.h](port/recovered_types/startup_crt_strtox_fp_ops.h) and [startup_crt_strtox_fp_ops.c](port/recovered_types/startup_crt_strtox_fp_ops.c), exercised by **38 check groups** in [test_startup_crt_strtox_fp_ops.c](port/recovered_types/test_startup_crt_strtox_fp_ops.c).
- Verified **130/130** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **113** contract tests on Python 3.15 (`11,012` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **976** clean-public Python tests (**343** skipped) on Python 3.14 and 3.15
  (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0` across **1,623** functions;
  jump target `0x10cb6520` and Layers 74–79 remain in Partition 9).

### Layer 74 — CRT `strtod`, SSE2 `pow`/`powf`, string helpers & `_setjmp3`/`_longjmp` (2026-11-24)

- Extended **Partition 9** in [out/startup-layer74-20261124](out/startup-layer74-20261124/) (`extending_layer73_batched_p9`) across **23** CRT functions (`0x116982e7..0x116d7042`) closing all remaining C/CRT non-Lua call dependencies (`open_direct_call_edges == 0`, 2 jump edges remain):
  - `0x116982e7..0x1169896c`: `c_string_character_source<char>` floating-point parser, `inf`/`nan` matchers, and rollback lambda.
  - `0x1169b981`, `0x1169f29b`: `__libm_sse2_powf` and `__libm_sse2_pow`.
  - `0x1169deb3..0x1169f284`: `strtoul`, `strncpy`, `common_strtod_l`/`strtod`, `strcspn`, `strncat`, `__strcoll_l`/`strcoll`.
  - `0x116bf467..0x116d7042`: `longjmp` (`direct_jmp` to `0x116c1eb0`), `__setjmp3`, `___except_validate_jump_buffer`, `___longjmp_internal` (indirect `jmp [edx+0x14]`), two-range SEH4 probe `__rt_probe_read4@4`, and `KERNEL32.DLL::RtlUnwind` IAT thunk.
- Extended [contracts.json](port/recovered_types/contracts.json) to **1,646** functions,
  **945** globals (`5` non-overlapping slices in `.rdata`: `0x11910d70..0x11925da8`), **85** vtables, and **1,538** instruction witnesses (`+9`), backed by **112** Partition 9 validated REA records (`84` reused Layer 73 + `28` new Layer 74; **2,487** cumulative across Partitions 1–9).
- Locked 3 fixed-width `guest32_layouts.h` views (`rome2_startup_crt_cstr_source12_32`, `rome2_startup_crt_jump_buf64_32`, `rome2_startup_crt_exc_record24_32`) and bounded C17 models in [startup_crt_strtod_setjmp_ops.h](port/recovered_types/startup_crt_strtod_setjmp_ops.h) and [startup_crt_strtod_setjmp_ops.c](port/recovered_types/startup_crt_strtod_setjmp_ops.c), exercised by **22 check groups** in [test_startup_crt_strtod_setjmp_ops.c](port/recovered_types/test_startup_crt_strtod_setjmp_ops.c).
- Verified **131/131** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **115** contract tests on Python 3.15 (`11,017` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **978** clean-public Python tests (**345** skipped) on Python 3.14 and 3.15
  (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0` across **1,646** functions;
  Lua Layers 75–78 and advice bridge Layer 79 remain in Partition 9).

### Layer 75: `0x10f43cb0..0x10f4df10` Lua 5.1 core leaf helpers (`lua_core_leaf_ops`, Partition 9)

- Extended Partition 9 (`extending_layer74_batched_p9`) with **39** Lua 5.1 core leaf helpers closing debug/introspection, bytecode `symbexec`, GC mark/barrier/weak-table helpers, hash table lookups, and `TValue`/`TString` utilities across **1,685** functions (`0` open direct CALL edges, `2` open direct jump edges: `0x11695e3c` non-proc tail and `0x10cb6520`):
  - `0x10f43cb0..0x10f46670`: `luaA_pushobject`, `luaO_chunkid`, `luaO_fb2int`, `luaO_log2` (`0x11846c30[256]`), `luaO_rawequalObj`, `luaO_str2d`.
  - `0x10f46c40..0x10f48c90`: `preinit_state`, `auxgetinfo`, `checkArgMode`, `currentline`, `currentpc`, `findlocal`, `getobjname`, `kname`, `lua_getlocal`, `lua_getstack`, `symbexec` (`0x11847350[38]`), `luaD_rawrunprotected`, `luaF_getlocalname`.
  - `0x10f490a0..0x10f4df10`: `cleartable`, `luaC_barrierback`, `luaC_barrierf`, `luaC_link`, `luaC_linkupval`, `markmt`, `markroot`, `reallymarkobject`, `traverseclosure`, `traversetable`, `luaH_get`/`getn`/`getnum`/`getstr`/`mainposition`, `get_compTM`, `l_strcmp`, `luaV_tonumber`, `luaT_gettm`, `luaT_gettmbyobj`.
- Extended [contracts.json](port/recovered_types/contracts.json) to **1,685** functions,
  **964** globals (`19` non-overlapping `.rdata` slices including `0x11846c28` `luaO_nilobject_`+`luaO_log2` prefix and `0x11846ee0` `dummynode_`; `0x1183b666` & `0x11846d44` skipped as inside-string overlaps), **85** vtables, and **1,547** instruction witnesses (`+9`), backed by **172** Partition 9 validated REA records (`112` reused Layer 74 + `60` new Layer 75; **2,547** cumulative across Partitions 1–9).
- Locked 12 fixed-width `guest32_layouts.h` views (`rome2_lua_tvalue_32`, `rome2_lua_tstring_hdr_32`, `rome2_lua_upval_32`, `rome2_lua_locvar_32`, `rome2_lua_proto_32`, `rome2_lua_node_32`, `rome2_lua_table_32`, `rome2_lua_closure_hdr_32`, `rome2_lua_callinfo_32`, `rome2_lua_debug_32`, `rome2_lua_state_32`, `rome2_lua_global_state_32`) and bounded guest32-arena C17 models in [lua_core_leaf_ops.h](port/recovered_types/lua_core_leaf_ops.h) and [lua_core_leaf_ops.c](port/recovered_types/lua_core_leaf_ops.c), exercised by **2 test functions** (`test_luaO_and_state_basics`, `test_table_str_and_gc`) in [test_lua_core_leaf_ops.c](port/recovered_types/test_lua_core_leaf_ops.c).
- Verified **132/132** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **116** contract tests on Python 3.15 (`11,036` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **979** clean-public Python tests (**346** skipped) on Python 3.14 and 3.15
  (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0` across **1,685** functions;
  Lua Layers 76–78 and advice bridge Layer 79 remain in Partition 9).

### Layer 76: `0x10f43c00..0x112c0df0` Lua 5.1 C stack API & type-name helpers (`lua_stack_api_ops`, Partition 9)

- Extended Partition 9 (`extending_layer75_batched_p9`) with **24** Lua 5.1 stack/push/to/raw/env/metatable API routines and binding `Pointer<%s>` string helpers across **1,709** functions (`0` open direct CALL edges, `2` open direct jump edges: `0x11695e3c` non-proc tail and `0x10cb6520`):
  - `0x10f43c00..0x10f44f10`: `index2adr`, `lua_getmetatable`, `lua_gettop`, `lua_getupvalue`, `lua_insert`, `lua_isuserdata`, `lua_pushboolean`, `lua_pushlightuserdata`, `lua_pushnil`, `lua_pushvalue`, `lua_rawget`, `lua_rawgeti`, `lua_remove`, `lua_setfenv`, `lua_setmetatable`, `lua_settop`, `lua_toboolean`, `lua_tointeger`, `lua_tonumber`, `lua_touserdata`, `lua_type`, `lua_typename`.
  - `0x112a5480`, `0x112c0df0`: Lua 3-arg string format helper and unqualified `Pointer<%s>` RTTI formatter.
- Extended [contracts.json](port/recovered_types/contracts.json) to **1,709** functions,
  **970** globals (`6` non-overlapping `.rdata` slices: `0x1173fb20..0x11898714`), **85** vtables, and **1,551** instruction witnesses (`+4`), backed by **202** Partition 9 validated REA records (`172` reused Layer 75 + `30` new Layer 76; **2,577** cumulative across Partitions 1–9).
- Locked `rome2_lua_userdata_hdr_32` (`0x18` bytes) in `guest32_layouts.h` and bounded C17 models in [lua_stack_api_ops.h](port/recovered_types/lua_stack_api_ops.h) and [lua_stack_api_ops.c](port/recovered_types/lua_stack_api_ops.c), exercised by [test_lua_stack_api_ops.c](port/recovered_types/test_lua_stack_api_ops.c).
- Verified **133/133** native CTest suites on both `/W4 /WX /sdl /GS /guard:cf /analyze`
  and ASan, **117** contract tests on Python 3.15 (`11,042` PE-verified
  whole-binary globals in [manifest.json](work/binary_contracts/manifest.json)),
  and **980** clean-public Python tests (**347** skipped) on Python 3.14 and 3.15
  (`clean_eng=0`, `clean_crt=0`, `noret_or_thunk=0` across **1,709** functions;
  Lua Layers 77–78 and advice bridge Layer 79 remain in Partition 9).

### Partition 9 Layer 77: Lua 5.1 VM/GC/table core SCC (`lua_vm_gc_table_ops`, 54 functions -> 1,763 total)

- **Scope & Closure**: Added [lua_vm_gc_table_ops.h](port/recovered_types/lua_vm_gc_table_ops.h), [lua_vm_gc_table_ops.c](port/recovered_types/lua_vm_gc_table_ops.c), and [test_lua_vm_gc_table_ops.c](port/recovered_types/test_lua_vm_gc_table_ops.c) covering the **54-function** Lua 5.1 VM, incremental GC, table, closure/upvalue, protected call, debug/error, parser/undump/dump, and `luaV_execute` (`0x10f4c0f0`, 6,580 B) SCC (`0x10f462b0..0x10f4e0d0`), plus **30** non-overlapping PE globals and **9** instruction witnesses (`1,763` functions, `1,000` globals, `85` vtables, `1,560` witnesses, `11,072` whole-binary globals; `286` Partition 9 records / `2,661` cumulative REA records; `0` open direct CALL edges, `2` open direct jump edges: `0x11695ee2 -> 0x11695e3c`, `0x10cb0440 -> 0x10cb6520`).
- **Verification**: Passed **134/134** native CTest suites (`/W4 /WX /analyze` and ASan), **118** contract tests, whole-binary contract validation (**11,072** globals), and **981** clean-public Python tests (**348** skipped) on Python 3.14 & 3.15 (`Lua` Layer 78 and advice bridge Layer 79 remain in Partition 9).

### Partition 9 Layer 78: Lua 5.1 auxlib, public API, state lifecycle & stringlib (`lua_auxlib_state_ops`, 36 functions -> 1,799 total)

- **Scope & Closure**: Locked `rome2_lua_lg_32` (`0x148` bytes) in [guest32_layouts.h](port/recovered_types/guest32_layouts.h) and added [lua_auxlib_state_ops.h](port/recovered_types/lua_auxlib_state_ops.h), [lua_auxlib_state_ops.c](port/recovered_types/lua_auxlib_state_ops.c), and [test_lua_auxlib_state_ops.c](port/recovered_types/test_lua_auxlib_state_ops.c) covering **36** routines across Lua 5.1 public C API, `luaL_findtable`/`newmetatable`/`ref`/`register`/`error`, `lua_newstate`/`close_state`, `luaD_pcall`, `luaC_freeall`, `luaS_newudata`, `luaV_tostring`, and `luaL_openlibs` (`0x10f43cd0..0x116cfa80`), plus **5** `.rdata` globals and **4** instruction witnesses (`1,799` functions, `1,005` globals, `85` vtables, `1,564` witnesses, `11,077` whole-binary globals; `327` Partition 9 records / `2,702` cumulative REA records; `0` open direct CALL edges, `2` open direct jump edges: `0x11695ee2 -> 0x11695e3c`, `0x10cb0440 -> 0x10cb6520`).
- **Verification**: Passed **135/135** native CTest suites (`/W4 /WX /analyze` and ASan), **119** contract tests, whole-binary contract validation (**11,077** globals), and **982** clean-public Python tests (**349** skipped) on Python 3.14 & 3.15 (advice bridge Layer 79 remains to seal Partition 9).

### Partition 9 Layer 79 (Sealed): Empire Lua script bridge & advice dispatch (`startup_advice_script_bridge_ops`, 14 functions -> 1,813 total)

- **Scope & Closure**: Locked `rome2_lua_script_wrapper24_32` (`0x18` bytes) and `rome2_lua_wrapper_ring20_32` (`0x14` bytes) in [guest32_layouts.h](port/recovered_types/guest32_layouts.h), fixed `rome2_l77_newkey` `DUMMYNODE` rehashing on `(0, 0)` tables in [lua_vm_gc_table_ops.c](port/recovered_types/lua_vm_gc_table_ops.c), and added [startup_advice_script_bridge_ops.h](port/recovered_types/startup_advice_script_bridge_ops.h), [startup_advice_script_bridge_ops.c](port/recovered_types/startup_advice_script_bridge_ops.c), and [test_startup_advice_script_bridge_ops.c](port/recovered_types/test_startup_advice_script_bridge_ops.c) covering **14** advice/Lua bridge routines (`0x10ca32d0..0x112dbc80`, including `0x10cb6520` closing the final inter-procedural jump target), plus **63** non-overlapping PE globals and **5** instruction witnesses (`1,813` functions, `1,068` globals, `85` vtables, `1,569` witnesses, `11,140` whole-binary globals; `407` Partition 9 records / `2,782` cumulative REA records; **Partition 9 Sealed** with `0` open direct CALL edges and `1` remaining non-proc CRT tail jump edge: `0x11695ee2 -> 0x11695e3c`).
- **Verification**: Passed **136/136** native CTest suites (`/W4 /WX /analyze` and ASan), **120** contract tests, whole-binary contract validation (**11,140** globals), and **983** clean-public Python tests (**350** skipped) on Python 3.14 & 3.15. Ready for Partition 10 planning.

### Partition 9 Layer 79 Revision 1: advice/Lua bridge model corrected against the image (`startup_advice_script_bridge_ops`, no new records)

- **Why**: The Layer 79 byte pins were sound, but the C17 model and its tests asserted behaviour the 14 bodies do not have. Revision 1 rewrites [startup_advice_script_bridge_ops.h](port/recovered_types/startup_advice_script_bridge_ops.h), [startup_advice_script_bridge_ops.c](port/recovered_types/startup_advice_script_bridge_ops.c) and [test_startup_advice_script_bridge_ops.c](port/recovered_types/test_startup_advice_script_bridge_ops.c) from the retained Layer 79 pseudocode, assembly and string bytes (`out/startup-layer79-20261124`). No REA operations were added; registry counts and every byte hash are unchanged (`1,918` functions, `1,095` globals, `85` vtables, `1,577` witnesses).
- **Corrected behaviour**:
  - `0x112ada40` builds a full state: `lua_newstate` + `luaL_openlibs`, weak `lookup` (`__mode` `k`) and `udata_lookup` (`v`), the ten-flag `defined` table (`final_release` true), `dofile`/`loadfile`, `0x112ae680` inserted at `package.loaders[1]` with the existing loaders shifted up, `string.sub`/`find`/`length` overrides, `vfs.exists`, `decoda_name` and `CliExecute`. The previous model used mode `kv`, created an `events` table the original never creates, and set none of these globals.
  - `0x112addc0` lazily builds the process state at `0x12031f0c` (the only state given `RequireRegister` and `system.ClearRequiredFiles`), threads off the parent wrapper or that state with an environment whose `__index` is the parent globals, records `lookup[thread] = wrapper`, links a `0x14` node at the `0x119e1090` ring head, registers the seven-name thread-local `out` library (all entries `0x100dbc00`) and calls owner slot `+0x10`. The previous model registered a global named `shane`.
  - `0x112adf80` reads the cached wrapper at `+4`, parent wrapper at `+8` and own-state flag byte at `+0x14`, and stores NULL at `+4` when the `0x18` allocation fails.
  - `0x112ad700` is `void`: handler `0x112be4c0` goes to stack index 1, `lua_pcall(nargs, nresults, 1)` runs only when the callee is a function, otherwise the type mismatch is reported and callee plus arguments are dropped.
  - `0x112afa70` / `0x112c6d90` append `<typename>: <value>` (numbers as the truncated unsigned integer via `0x11683b10`, nothing after the name for tables, functions, userdata) and pop; `0x112be4c0` logs the owner name, script label and message, then per frame the function line, locals and upvalues, and returns no values.
  - `0x10ca32d0` walks `events[event->name()]`, boxes the event pointer through `udata_lookup`, gives it a context table (`component`, `string`) as metatable `__index`, calls each handler through `0x112ad700(1, 1)` and counts only boolean `true` results. `0x10cb8880` forwards to the top script context when event slots `+0x10` and `+0xbc` both pass.
  - `0x10cb6520` is vtable-driven: active-advice event first, then the first queue entry with the strictly lowest detail priority (`+0x4c`, below `0xff`) wins, every other entry is dismissed in queue order, the winner is activated, appended to the doubling history vector and announced through the advice-issued event.
- **Layer 78 corrections**: `0x116cfa80` is `luaL_openlibs` over the nine-entry `lualibs[]` table at `0x11921f10` (base, package, table, io, os, string, math, debug, bit); it was catalogued as `luaopen_string` and modelled with registration addresses that are not in the image. `rome2_l78_lua_newstate` now interns the 17 tag-method names (the `luaT_init` effect of the unrecovered `f_luaopen` `0x10f46950`, adapted inline), and the `0x10f470c0` findlocal model bounds temporaries by `(ci + 1)->func` as the original does.
- **Contract text**: 15 function records, 64 globals and 1 witness relabelled by content; `0x112c6d90` stack arguments corrected to 8 bytes and `0x112ae710` recorded as receiving `ECX`. Pinned by `test_layer79_revision1_binary_fidelity_labels`.
- **Bounded deviations (documented in source)**: host hooks stand in for the owner, event, advice and manager vtable calls and for the log sink; `CString` outputs are fixed-capacity buffers; NULL states/wrappers, non-table `package`/`string` globals, unchecked allocations and an empty advice queue return early where the original faults or reads on.
- **Verification**: Passed **138/138** native CTest suites (`/W4 /WX /analyze` and ASan), **123** contract tests, whole-binary contract validation (**11,167** globals), and **986** clean-public Python tests (**352** skipped) on Python 3.14 & 3.15.

### Partition 10 Layer 80: FaceFX allocator, singleton, result & logging foundation (`facefx_alloc_singleton_log_ops`, 58 functions -> 1,871 total)

- **Scope & Closure**: Locked 7 FaceFX structs (`rome2_fx_memory_allocation_policy_32`, `rome2_fx_log_stream_32`, `rome2_fx_log_entry_32`, `rome2_fx_log_32`, `rome2_fx_log_manager_32`, `rome2_fx_actor_load_result_32`, `rome2_fx_mount_result_32`) in [guest32_layouts.h](port/recovered_types/guest32_layouts.h) and added [facefx_alloc_singleton_log_ops.h](port/recovered_types/facefx_alloc_singleton_log_ops.h), [facefx_alloc_singleton_log_ops.c](port/recovered_types/facefx_alloc_singleton_log_ops.c), and [test_facefx_alloc_singleton_log_ops.c](port/recovered_types/test_facefx_alloc_singleton_log_ops.c) covering **58** FaceFX allocator, singleton, result, logging, and CRT `vsprintf_s` routines (**53** DLL exports; `0x100de0e0..0x1168c0fc`), plus **1** `.rdata` global (`0x1183a78c`) and **4** instruction witnesses (`1,871` functions, `1,069` globals, `85` vtables, `1,573` witnesses, `11,141` whole-binary globals; `59` Partition 10 records / `2,841` cumulative REA records; `0` open direct CALL edges, `1` remaining non-proc CRT tail jump edge: `0x11695ee2 -> 0x11695e3c`).
- **Verification**: Passed **137/137** native CTest suites (`/W4 /WX /analyze` and ASan), **121** contract tests, whole-binary contract validation (**11,141** globals), and **984** clean-public Python tests (**351** skipped) on Python 3.14 & 3.15 (`FxName`/`AVL` Layer 81 remains to seal Partition 10).

### Partition 10 Layer 80 Revision 1: FxAllocate pool model corrected against the image (`facefx_alloc_singleton_log_ops`, no new records)

- **Why**: An audit of the 58 Layer 80 bodies against the retained pseudocode and assembly (`out/facefx-layer80-20261125`) found the logging, singleton, result and `sprintf_s` models faithful, but the allocator was a stand-in: one host slab per bucket with invented geometry and no growth. Revision 1 rewrites the allocator part of [facefx_alloc_singleton_log_ops.c](port/recovered_types/facefx_alloc_singleton_log_ops.c) and [facefx_alloc_singleton_log_ops.h](port/recovered_types/facefx_alloc_singleton_log_ops.h) and replaces the two tests in [test_facefx_alloc_singleton_log_ops.c](port/recovered_types/test_facefx_alloc_singleton_log_ops.c) with seven. No REA operations were added; registry counts and every byte hash are unchanged (`1,972` functions, `1,096` globals, `85` vtables, `1,581` witnesses).
- **Corrected behaviour**:
  - `0x10ed3f40` (`FxAllocate`): with the pooling flag `0x11fadb54` set, the first of the 16 pool records at `0x11fada90` whose block size covers the request serves it. A pool walks its chunk list for the first chunk with a free block and pops the block at `blocks + next_free * block_size`, taking the new head from the block's first byte. When every chunk is full it allocates a `0x10` chunk record and `blocks_per_chunk * block_size` bytes through the policy allocate pointer `0x11fadb58`, links the record at the list tail, threads the free list (block `k` holds `k + 1`) and pops block 0. Larger requests, and every request with pooling off, tail-jump to the policy pointer.
  - `0x10ed4030` (`FxFree`): ignores NULL; picks the pool by size exactly as the allocation does, picks the chunk whose address range holds the pointer, stores the old list head in the block's first byte and makes the block the head. Larger sizes and pooling off call the policy free pointer `0x11fadb60` with `(ptr, bytes)`.
  - Policy `+0x04` is `bUseMemoryPools` (copied to `0x11fadb54` by memory startup), not a default-hooks flag. `0x10ed3d30`, `0x10ed3d60`, `0x10ed3d90` and `0x10ed3e20` write that one byte and leave `+0x05..+0x07` alone.
  - `0x10ed5680` and the move assignment `0x10ed5810` write the dwords at `+0x00`, `+0x04`, `+0x0c` and the byte at `+0x08`, leaving `+0x09..+0x0b`; the copy assignment `0x10ed5830` moves all 16 bytes.
  - `0x11688295` returns `-1` for a buffer with zero capacity without touching `errno` (default options).
- **Layout**: added `rome2_fx_memory_pool_32` (`0x0c`: block size, blocks-per-chunk byte `+0x04`, first chunk `+0x08`) and `rome2_fx_memory_pool_chunk_32` (`0x10`: blocks, byte size `+0x04`, next-free index byte `+0x08`, free-count byte `+0x09`, next `+0x0c`); `rome2_fx_memory_allocation_policy_32.use_default_hooks` renamed `use_memory_pools`.
- **Contract text**: 10 function records and 1 witness purpose corrected (`process` at `0x1168974d` is a single pass, not two), pinned with instruction bytes by `test_layer80_revision1_pool_allocator_fidelity`.
- **Unpinned adaptations (documented in source)**: the pool geometry comes from memory startup `0x10ed4270` and the pool constructor `0x10ed48d0`, both outside the recovered set and modelled from the canonical decompilation — block sizes `8..0x80` in steps of 8, `0x1000 / size` blocks per chunk capped at `0xff` (`255, 255, 170, 128, … 32`).
- **Bounded deviations (documented in source)**: the pool records are context fields and the policy pointers are host callbacks (an arena bump when absent); an empty chunk list, a failed chunk allocation and a pointer no chunk holds return early where the original writes through NULL.
- **Verification**: Passed **139/139** native CTest suites (`/W4 /WX /analyze` and ASan), **126** contract tests, whole-binary contract validation (**11,167** globals), and **989** clean-public Python tests (**355** skipped) on Python 3.14 & 3.15.

### Layer 81 — Partition 10 Sealed: FaceFX Name Table, AVL Tree, `FxClientEvent` & `FxClass` (`facefx_name_avl_table_ops`)
- **Scope**: Recovered **47 FaceFX routines** (**26 DLL exports**, `0x10411670..0x10f06b40`) and **26 .rdata globals**, bringing recovered coverage to **1,918 functions, 1,095 curated globals, 85 vtables, and 1,577 instruction witnesses** and **sealing Partition 10** (`59` reused + `73` new = `132` Partition 10 records, `2,914` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`).
- **Artifacts**: Locked 9 FaceFX layouts in `port/recovered_types/guest32_layouts.h` and implemented bounded C17 routines + 2 tests in `port/recovered_types/facefx_name_avl_table_ops.{h,c}` and `port/recovered_types/test_facefx_name_avl_table_ops.c`.
- **Verification**: Passed **138/138** native CTest suites (`/W4 /WX /analyze` and ASan), **122** contract tests, whole-binary contract validation (**11,167** globals), and **985** clean-public Python tests (**352** skipped) on Python 3.14 & 3.15.

### Partition 10 Layer 81 Revision 1: FxName table model corrected against the image (`facefx_name_avl_table_ops`, no new records)

- **Why**: The Layer 81 byte pins were sound, but the C17 model was a generic interned-string table and its two tests asserted behaviour the 47 bodies do not have. Revision 1 rewrites [facefx_name_avl_table_ops.h](port/recovered_types/facefx_name_avl_table_ops.h), [facefx_name_avl_table_ops.c](port/recovered_types/facefx_name_avl_table_ops.c) and [test_facefx_name_avl_table_ops.c](port/recovered_types/test_facefx_name_avl_table_ops.c) from the retained Layer 81 pseudocode and assembly (`out/facefx-layer81-20261125`). No REA operations were added; registry counts and every byte hash are unchanged (`1,972` functions, `1,096` globals, `85` vtables, `1,581` witnesses).
- **Corrected behaviour**:
  - `0x10ee0d90` allocates a `0xc` `FxNameEntry` at reference count 0 and, after the insert, points entry `+8` at the key held by its tree node (`node + 4`); the entry owns no string. An input that fills all `0x200` bytes without a terminator becomes the empty name. The previous model allocated a separate `FxString` per entry and started the count at 1.
  - `0x10ee0b20` registers the `FxNameEntry` class (creating `FxObject` and `FxRefObject` on the way) and assigns three statics through `operator=(const char*)`: `NullName = ""` (`0x11fadb7c`), `FxAnimGroup::Default = "Default"` (`0x11fadb88`) and `FxActor::NewActor = "NewActor"` (`0x11fadb94`). No `"NullName"` literal exists in the image. Messages are level 5 (`Starting up name manager...`, `Name manager startup complete.`) and level 6 (`FX_ALLOW_SPACES_IN_NAMES is 1.`, `FX_MAX_NAME_LENGTH is 512.`) with the tab level raised in between.
  - `0x10ee0890` loops while the name count is non-zero, removing the first name and deleting its entry whatever still refers to it, then clears and destroys the 4,096 buckets, frees the `0xc014` block and zeroes the table pointer and the three statics. It dumps nothing.
  - `0x10edfc40` returns `{tree, NULL}` for a key already present; `0x10edf9f0` then bumps header `+0x10` (also bumped by every successful `0x10edf5f0` find) and returns the end iterator `{table, 0x1000, -1, table + 0x14, 0}`. A successful insert counts a collision when the bucket already had a root.
  - `0x10edff50` only walks the tree and hands the node to tree virtual slot `+0x10`. That body (`0x10ee1590`) relinks nodes — successor splice, no key copying — and retraces with the same rotation rules as the insert; heights and balances come from slot `+0x14` (`0x10ee0ed0`).
  - The release sequence shared by `0x10ede090`, `0x10ede180`, `0x10ede2b0`, `0x10ee07c0` and `0x10ee1a80` unregisters the name when the count is 1, clears the `FxName` only in that case, and frees the entry at zero with the size its class descriptor reports. `~FxName` does nothing once the table is gone. Comparisons and accessors bind an empty `FxName` to `NullName` without taking a reference.
  - `0x10ede2b0` is `FxName::operator=(const char*)`, not a move assignment. `0x10edf360` logs `Name table [N names]:` and one `[i]: name (N reference[s])` line per entry at level 4 in bucket order. `0x10edf860` reports header counters, bucket occupancy and `0xc000 + Σ(key length + 0x59)`.
  - `0x10ed7d70` stores its first `FxName` argument at `+0x04` and its second at `+0x00`. `0x10ef2a10` takes five stack arguments, warns at level 2 (no class table, duplicate name), binds nameless classes to `NullName` while searching and appends to an array that doubles from 1.
- **Layout**: `rome2_fx_avl_string_node_32` now has `int32 height` at `+0x24` and `int16 balance` at `+0x34` (`+0x36` is never written); offsets are asserted for the node and for `rome2_fx_string_32`.
- **Contract text**: 17 function records corrected, pinned by `test_layer81_revision1_binary_fidelity_labels`.
- **Unpinned adaptations (documented in source)**: the tree, node and entry virtual slots the recovered bodies call (`0x10edeee0`, `0x10ee1590`, `0x10ee0ed0`, `0x10edede0`/`0x10ede030`, `0x10edf760`, `0x10edeea0`) are outside the recovered set; they are modelled from the canonical decompilation, with slot addresses read from vtables `0x1183b9c0`, `0x1183b99c` and `0x1183b970` in the pinned image.
- **Bounded deviations (documented in source)**: `FxName` and `FxClientEvent` are host structs holding guest entry addresses; failed allocations, a missing name or class table and corrupt links return early where the original faults or spins.
- **Verification**: Passed **139/139** native CTest suites (`/W4 /WX /analyze` and ASan), **125** contract tests, whole-binary contract validation (**11,167** globals), and **988** clean-public Python tests (**354** skipped) on Python 3.14 & 3.15.

### Layer 82 — Partition 11: libcurl Utilities, mprintf, Escape, Slist & Share (`curl_util_printf_slist_share_ops`)
- **Scope**: Recovered **54 libcurl & CRT helper routines** (**26 DLL exports**, `0x10f10c20..0x116d7565`) and **1 OpenSSL IAT global** (`0x1172f5e4`), bringing recovered coverage to **1,972 functions, 1,096 curated globals, 85 vtables, and 1,581 instruction witnesses** (`55` Layer 82 / `2,969` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`).
- **Artifacts**: Locked 8 libcurl layouts in `port/recovered_types/guest32_layouts.h` and implemented bounded C17 routines + 2 tests in `port/recovered_types/curl_util_printf_slist_share_ops.{h,c}` and `port/recovered_types/test_curl_util_printf_slist_share_ops.c`.
- **Verification**: Passed **139/139** native CTest suites (`/W4 /WX /analyze` and ASan), **124** contract tests, whole-binary contract validation (**11,167** globals), and **987** clean-public Python tests (**354** skipped) on Python 3.14 & 3.15 (`curl_form_*` / `curl_global_*` / `curl_easy_*` / `curl_multi_*` Layer 83 remains to seal Partition 11).

### Layer 83 — Partition 11 sealed: libcurl Global Init, Easy Handle, Multi, Splay & Formpost (`curl_form_global_easy_multi_ops`)
- **Scope**: Recovered **57 libcurl, OpenSSL-thunk & CRT time routines** (**14 DLL exports**, `0x10f10330..0x116c7fd5`) and **34 globals** (8 OpenSSL ordinal IAT slots, 3 Win32 IAT slots, 12 strings, the formpost content-type table, the allocator pointer block, 7 `.bss` state slots and 2 `.text` switch tables), bringing recovered coverage to **2,029 functions, 1,130 curated globals, 85 vtables, and 1,599 instruction witnesses** and **sealing Partition 11** (`55` reused + `65` new = `120` Partition 11 records, `3,034` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`).
- **Artifacts**: Locked 9 libcurl layouts in `port/recovered_types/guest32_layouts.h` and implemented bounded C17 routines + 13 tests in `port/recovered_types/curl_form_global_easy_multi_ops.{h,c}` and `port/recovered_types/test_curl_form_global_easy_multi_ops.c`.
- **Binary observations**: `curl_global_init` leaves its nesting count raised when SSL or Winsock bring-up fails; `0x100dbc00` (`XOR EAX, EAX; RET`) and `0x100d6560` (`RET`) are the folded resolver init/cleanup/getsock stubs; `Curl_srand` stores `time * 0x807dbcb5 + 0xa70427df`, three folded LCG steps; `curlx_tvnow` is `GetTickCount`-based; `FormAdd` routes `CURLFORM_BUFFER` and `CURLFORM_FILENAME` through one switch arm and options 9, 17 and 18 to the unknown-option arm; the eight OpenSSL imports are by ordinal only, so the image fixes DLL and ordinal but no name.
- **Model limits**: Allocation runs on the Layer 82 bump arena (the pinned allocator pointers are recorded, not called); OpenSSL, Winsock, tick/FILETIME, send, write, debug, getsock and hash callbacks are injected hooks with documented unset results; arena faults and corrupt links return early where the original faults; list and tree walks are capped.
- **Verification**: Passed **140/140** native CTest suites (`/W4 /WX /analyze` and ASan), **127** contract tests, whole-binary contract validation (**11,189** globals), and **990** clean-public Python tests (**356** skipped) on Python 3.14 & 3.15.

### Layer 84 — Partition 12: FaceFX SDK Accessors & Leaf Routines (`facefx_sdk_accessors_leaf_ops`)
- **Scope**: Recovered **64 FaceFX SDK accessor & leaf routines** of `FxAnimSet`, `FxAnim`, `FxActor`, `FxActorInstance`, `FxEventManager`, `FxResourceManager` and the `FxSDKGetVersion` / `FxSDKGetErrorString` pair (**78 DLL export names** on 64 bodies, `0x100e80c0..0x10ed9a80`), **23 globals** (the 16-row error table `0x1183a958`, 17 strings, the event-time sentinel float `0x1183b014` and 4 `.data` zero-fill pointers) and **1 vtable** (`0x1183a798`), bringing recovered coverage to **2,093 functions, 1,153 curated globals, 86 vtables, and 1,624 instruction witnesses** and opening Partition 12 (`64` Layer 84 / `3,098` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`).
- **Artifacts**: Locked 13 FaceFX layouts in `port/recovered_types/guest32_layouts.h` and implemented bounded C17 routines + 12 tests in `port/recovered_types/facefx_sdk_accessors_leaf_ops.{h,c}` and `port/recovered_types/test_facefx_sdk_accessors_leaf_ops.c`.
- **Binary observations**: 11 bodies carry more than one export name: `0x1018aba0` (`LEA EAX, [ECX+0x10]`) is both `FxAnimSet::GetAnimGroup` overloads and `FxActorInstance::GetChannelBank`, `0x1054d080` is `FxAnimSet::IsPublished` and `FxActor::ShouldClientRelink`, and `0x10be8b50` is the copy and move assignment of both `FxEventCallbackParam` and `FxMountUnmountResult`. `FxSDKGetVersion` returns `0x853`. `FxSDKGetErrorString` scans the table from a literal 0 and logs `Unknown FX_ERROR code: ` at level 1 only on reaching the `-1` row, so `-1` is reported as unknown too. `FxAnim::GetCurvesDuration` is curves start minus curves end; `GetDuration` and `GetEndTime` substitute an end of 1.0 when the real start and end both compare equal to zero. `FxActor::FindAnimGroup`, `GetAnimGroup` and `IsAnimGroupMounted` each create the mounted-set list sentinel through an inlined `FxAllocate(0xc)` and never write its item slot; `GetAnimGroup` steps `index - count - 1` links with no end-of-list test. The `FxEventManager` constructor leaves nine pad bytes unwritten; `IsPlaying` asks each slot's event for its id through vtable slot `+0x30`, active or not, and returns the first matching slot's raw flag byte; `Pause` and `Resume` pass audio actions 1 and 2 by address, and `Resume` moves each active event time at `+0x88` forward by the paused span unless it equals `-2147483648.0f`.
- **Model limits**: The functor implementation vtable slots `+0` / `+4` / `+8` (destroy, clone, invoke), the `FxEvent` id slot `+0x30` and `operator new(4)` / `operator delete` are injected hooks with documented unset results; the two static functor pointers are context fields; where the original faults on an out-of-arena access, a load yields 0 (an accessor that chains loads carries on with it), a store is dropped and the list, callback and event-slot bodies return early; mounted-list walks are capped at 65,536 links; the three `FSUB` bodies return the x87 difference rounded to single.
- **Verification**: Passed **141/141** native CTest suites (`/W4 /WX /analyze` and ASan), **128** contract tests, whole-binary contract validation (**11,208** globals), and **991** clean-public Python tests (**357** skipped) on Python 3.14 & 3.15 (**16** `curl_*` and **247** FaceFX DLL export names at 218 addresses remain).

### Partition 12 Layer 84 Revision 1: held functor pointers, FLD returns and the error-text address (`facefx_sdk_accessors_leaf_ops`, no new records)

- **Why**: An instruction-level read of the 64 Layer 84 bodies against their retained assembly (`out/facefx-layer84-20261125`) and the image found the byte pins, the 13 layouts and every count sound, and three places where the C17 model departed from the bodies, plus two scope strings that left out a condition. No REA operations were added; registry counts and every byte hash are unchanged (`2,093` functions, `1,153` globals, `86` vtables, `1,624` witnesses).
- **Corrected behaviour**:
  - `0x10ed8360` and `0x10ed8390` load the functor static into `ESI` once and release that pointer (`PUSH 4; PUSH ESI; CALL 0x116835d7`) after the implementation's destructor returns; the installed half of `0x10ed9a80` swaps through the same held pointer (`MOV ECX, [ESI]; MOV [ESI], EAX`) and never stores the static. The model read the static again after its destroy or clone hook, so a callee that rebinds the static redirected the release or the swap.
  - The `FLD m32` bodies `0x101b0ee0`, `0x101db470`, `0x10228780`, `0x103bf2c0`, `0x10a9a5c0`, `0x10ed7840` and `0x10ed7850`, and the `FLD` of the stored end in `0x10ed77f0`, hand back a signalling NaN quiet (the masked invalid-operation response); the model returned the stored bits.
  - `0x10ed65b0` returns the stopping row's text pointer (`MOV EAX, [ESI*8 + 0x1183a95c]`); `rome2_l84_fx_sdk_get_error_string` now reports that image address (`0x1183a9d8..0x1183ac70` for rows 0..14, `0x1178701c` for the `-1` row) beside the host copy of the text.
- **Contract text**: 4 function records corrected, pinned by `test_layer84_revision1_held_functor_and_fld_fidelity`: `0x10ed8fa0` and `0x10ed99c0` now state that the audio callback is skipped while the functor pointer at `0x11fadb6c` is NULL and that the `[+0x24]` count bounds both loops; `0x10ed8360` and `0x10ed9a80` state the single load of the functor pointer.
- **Tests**: The 12 cases gained checks for each correction and for behaviour that had no assertion: the argument is loaded again at each `FindAnimGroup` compare (`0x10ed6508`, `0x10ed6547`, `0x10ed656d`), so an owned or default group's own unbound name matches once the lookup binds it; with `FxName::NullName` unset an unbound argument matches the first empty name; a callback that rebinds the audio functor static during `Pause` or `Resume` is replaced from the next slot on; every error row's text address.
- **Bounded deviations (documented in source)**: An out-of-arena load yields 0 and an accessor that chains loads carries on with it, while the list, callback and event-slot bodies return at the first such access; the Layer 84 header said every multi-step body returns early. Which NaN payload survives when both `FSUB` operands are NaN is not modelled.
- **Verification**: Passed **141/141** native CTest suites (`/W4 /WX /analyze` and ASan), **129** contract tests, whole-binary contract validation (**11,208** globals), and **992** clean-public Python tests (**358** skipped) on Python 3.14 & 3.15.

### Layer 85 — Partition 12: FaceFX Class Descriptors, Group Trees, Lists & Frame Routines (`facefx_sdk_group_list_frame_ops`)
- **Scope**: Recovered **66 FaceFX class-descriptor, `FxString`, `FxAnimGroup` tree, `FxList`, `FxEventManager` and per-frame bone routines** of `FxAnim`, `FxAnimGroup`, `FxAnimSet`, `FxActor`, `FxActorInstance`, `FxNamedObject`, `FxClass` and `FxResourceManager` (**79 DLL export names** on 55 bodies plus 11 unexported helpers, `0x1033c6a0..0x10f09320`), **39 globals** (30 strings, the frame-rate bounds `24.0f` / `120.0f`, the two quaternion-length bounds `0x1183c798` / `0x1183c79c`, the `FxActorInstance` vtable slot `0x1183c784`, the log-error flag byte `0x11974fa0` and 3 `.data` zero-fill pointers) and **4 vtables** (`0x1183bf74`, `0x1183bf8c`, `0x1183c770`, `0x1183ce30`), bringing recovered coverage to **2,159 functions, 1,192 curated globals, 90 vtables, and 1,707 instruction witnesses** and extending Partition 12 (`66` Layer 85 / `130` Partition 12 / `3,164` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`).
- **Artifacts**: Locked 10 FaceFX layouts in `port/recovered_types/guest32_layouts.h`, named the fields these bodies read in seven Layer 84 prefixes (sizes unchanged), and implemented bounded C17 routines + 14 tests in `port/recovered_types/facefx_sdk_group_list_frame_ops.{h,c}` and `port/recovered_types/test_facefx_sdk_group_list_frame_ops.c`.
- **Binary observations**: 9 bodies carry more than one export name: `0x10ed78b0` is `IsA` and `IsExactKindOf` of `FxActor`, `FxActorInstance`, `FxAnim`, `FxAnimGroup` and `FxAnimSet` (10 names), `0x10ed7950` is `IsKindOf` of the same five, and `0x10ee55e0` / `0x10ee5600` serve `End` and `ReverseEnd`, `Iterator` and `ConstIterator` alike. Both class queries take the descriptor from vtable slot `+0`, answer 0 for a NULL descriptor and otherwise tail-jump: to an address compare (`0x1033c6a0`) or to the base-chain walk at `+8` (`0x10ef2e80`). The six static class bodies allocate the `0x18`-byte `FxClass` before they create the cached base descriptor (`0x11fadba8` `FxNamedObject`, `0x11fadba4` `FxObject`): `FxAnim` is version 10 and `0xf8` bytes, `FxAnimGroup` 1 / `0x20`, `FxAnimSet` 1 / `0x38`, `FxActor` 5 / `0x6118`, `FxActorInstance` 0 / `0x11c`, `FxNamedObject` 0 / 8. `FxString` assignment (`0x10eda4c0`) is copy-and-swap with capacity `length + 1` and a heap block only above `0x10` bytes. `FxAnim::SetFrameRate` stores `24.0f` through `120.0f` and refuses anything else, a NaN included, with a level-2 entry. The `FxAnimGroup` tree searches bind an empty argument name to `FxName::NullName` at each node, stop on an equal entry pointer and otherwise order by the name text, equal text going right; `RemoveAnim` / `RemoveSubGroup` call the tree's unlink slot `+0x10` even on a miss, with a NULL node; `Clear` clears each sub-group before destroying it, reloads the pointer after the nested call and leaves through `JMP [EAX+4]`. Every `FxList` body creates a missing sentinel through an inlined `FxAllocate(0xc)`, the finders included; `AddReference` / `RemoveReference` report a duplicate or missing actor at level 2, `AddInstance` / `RemoveInstance` at level 3 with a level-4 entry naming the instance, the actor and the new count on success, and `_findInstance` leaves its iterator unwritten on a miss. `FxEventManager::HasWorkThisFrame` starts each flagged event still holding the `-2147483648.0f` sentinel and latches 1 once the time is not below an event's `+0x84`. The curve-state cache release zero-fills `count` bytes of the pool or frees `count * 0x30` bytes of an own block. The bone-table `ProcessFrame` recomputes a bone only when one of its links names a node set in the instance bitset, blends in every link whose node value is not `0.0`, and rescales the rotation unless its squared length lies strictly between `0x3f7ffffe` and `0x3f800001`. `FxActorInstance::EndFrame` is reached only through slot `+0x14` of vtable `0x1183c770`. `FxName::DumpNameTableStatsToLog` tests the level before the heading and again before each of its nine entries, and prints the bins in use ahead of the bin total.
- **Model limits**: The object vtable slots `+0` (class descriptor) and `+8` (deleting destructor) and the tree vtable `0x1183bf74` slots `+4` / `+0xc` / `+0x10` (clear, insert, unlink) are injected hooks with documented unset results; the insert hook receives the value and the unlink hook the node, where the original passes the address of a stack slot holding it; the functor statics and `operator new(4)` / `operator delete` come from the Layer 84 event context; the cached `FxNamedObject` descriptor and the log-error flag byte are context fields; out-of-arena operands return early where the original faults; list and tree walks are capped at 65,536 steps and `Clear` at 64 nested groups.
- **Verification**: Passed **142/142** native CTest suites (`/W4 /WX /analyze` and ASan), **130** contract tests, whole-binary contract validation (**11,245** globals), and **993** clean-public Python tests (**359** skipped) on Python 3.14 & 3.15 (**16** `curl_*` and **168** FaceFX DLL export names at 163 addresses remain).

### Partition 12 Layer 85 Revision 1: the event's linked-object offset, the ledger header and the whole-binary global count (`facefx_sdk_group_list_frame_ops`, no new records)

- **Why**: An instruction-level read of the 66 Layer 85 bodies against their retained assembly (`out/facefx-layer85-20261125`) and the image found the byte pins, the layouts, the registry text, every Layer 85 count and the 14 native cases sound, and no body whose modelled behaviour departs from its instructions. It found one offset the model took from the wrong record, and two counts outside the layer's own entry that had fallen behind. No REA operations were added; registry counts and every byte hash are unchanged (`2,159` functions, `1,192` globals, `90` vtables, `1,707` witnesses).
- **Corrected**:
  - `FxEventManager::HasWorkThisFrame` (`0x10ed8710`) subtracts one float at `+0x24` of the object an event names at `+0x0c` (`MOV ECX, [ESI+EAX+0xc]` at `0x10ed8790`, `SUBSS XMM0, [ECX+0x24]` at `0x10ed87a1`) and reads nothing else of that object. The model computed the offset from the `FxEvent` scale field, naming a type the body does not establish; it now uses `ROME2_FX_EVENT_LINK_VALUE_OFFSET`. Behaviour is unchanged.
  - The header of `port/recovered_types/verification.json` (`current_layer`, the registry counts, the contract-test count and the hashes of its five live sources) had stood at Layer 82 (`1,972` functions, `124` contract tests) since Layer 83; it now reads Layer 85.
  - The README whole-binary row had cited `10,995` static globals since Layer 72; the manifest in `work/binary_contracts/` holds `11,245`.
- **Tests**: `test_layer85_revision1_event_link_offset` pins the instruction bytes from the load of `+0x0c` to the range rebuild; `test_original_functions_globals_and_vtables` now compares the ledger header with the registry, and the public whole-binary test compares the README row with the validated global count.
- **Verification**: Passed **142/142** native CTest suites (`/W4 /WX /analyze` and ASan), **131** contract tests, whole-binary contract validation (**11,245** globals), and **994** clean-public Python tests (**360** skipped) on Python 3.14 & 3.15.

### Layer 86 — Partition 13: libcurl Handle Duplication, Getinfo, Recv, Cookie Jar, Share Options, Multi Init & Formpost Chain (`curl_dup_getinfo_form_share_ops`)
- **Scope**: Recovered **51 libcurl, OpenSSL-thunk & CRT routines** (**6 DLL exports**: `curl_easy_duphandle`, `curl_easy_getinfo`, `curl_easy_recv`, `curl_share_setopt`, `curl_multi_init` and `curl_formget`; `0x10f10380..0x116c7fcf`) and **58 globals** (4 OpenSSL ordinal IAT slots, 41 strings, 11 `.text` jump and byte-index tables, the `-1.0` double `0x1183fa08` and the `common_fgets` SEH scope table `0x11925508`), bringing recovered coverage to **2,210 functions, 1,250 curated globals, 90 vtables, and 1,747 instruction witnesses** and opening Partition 13 (`55` Layer 86 / `3,219` cumulative REA records; `open_direct_call_edges=0`, `open_jmps=1`). The layer's evidence is a closed REA session of its own (`out/curl-layer84-20261125`, the name it was collected under), so Partition 12 ends at its `130` Layer 84-85 records.
- **Artifacts**: Locked 8 libcurl and CRT layouts in `port/recovered_types/guest32_layouts.h`, corrected three earlier ones against these bodies (`struct Cookie` `0x30` to `0x40`, `CookieInfo` `0x08` to `0x14`, the `Curl_multi` prefix `0x78` to `0x80`), and implemented bounded C17 routines + 23 tests in `port/recovered_types/curl_dup_getinfo_form_share_ops.{h,c}` and `port/recovered_types/test_curl_dup_getinfo_form_share_ops.c`.
- **Binary observations**: `curl_easy_getinfo` pushes its three stack dwords again and calls `Curl_getinfo`, which selects by the type bits `0xf00000` and dispatches long, string and double ids through three byte-index and jump-table pairs; the 64-bit counters convert through `_ltod3`, the two content lengths read `-1.0` unless progress flag `0x40` / `0x20` is set, a NULL effective URL reads as the empty string, and `Curl_ssl_engines_list` is a 5-byte `JMP` to the folded `XOR EAX, EAX; RET` stub, so the engine list is always NULL. `curl_share_setopt` sets or clears the specifier bit before it range-checks the lock type, so an unknown type still flips its bit and returns `CURLSHE_BAD_OPTION`; lock type 5 returns `CURLSHE_OK` with nothing to create or release, and the SSL session share is `8 * 0x54` bytes. `Curl_cookie_add` allocates a `0x40`-byte record with the 64-bit expiry at `+0x18`, scans header pieces with `"%1023[^;\r\n =]=%4999[^;\r\n]"`, adds `max-age` to the time in 32 bits, splits a Netscape line through a 7-entry jump table, and replaces an entry of the same name, domain and path in place unless a file cookie would replace a live one; `Curl_cookie_init` duplicates the file name (or `"none"`) without checking the result. `curl_easy_duphandle` copies the `0xca`-dword `UserDefined` block and re-duplicates its 38 strings through `Curl_dupset`, re-reads the cookie file, and on a failed step leaves a cookie jar already attached to the copy unreleased. `Curl_rand` is one `seed * 1103515245 + 12345` step returned rotated by 16 bits, and `Curl_FormBoundary` is 28 dashes followed by 12 hex digits drawn through it. `Curl_getformdata` takes the contents of every file of a field from the field's own flags and only the name, type and headers from the `more` record, reads stdin in `0x200`-byte nodes and returns `CURLE_READ_ERROR` for an unopenable file; `curl_formget` streams a file node in `0x2000`-byte `fread` chunks. `Curl_closesocket` sends an accepted secondary socket past the close callback; `Curl_rm_connc` inlines `conn_free` (18 owned strings and buffers, four pipeline lists); `Curl_ossl_close` passes the handle to SSLEAY32 ordinals 96, 86 and 48 and the context to ordinal 8, imports the image names by ordinal only. `fgets` is a frame stub over `common_fgets<char>`, whose `__finally` entry `0x1168eed1` lies between two REA ranges and is pinned by a witness.
- **Layer 82 correction**: The formatter `0x10f1ff20` prints a NULL `%s` argument as `"(nil)"` (`0x11840300`), or as nothing when a precision other than -1 is below 5; the Layer 82 model printed `"(null)"`. `Curl_infof` and `AddFormDataf` print through that arm, so the model is corrected here, the string and two witnesses are pinned, and `rea_layer82_evidence` records the revision.
- **Model limits**: Allocation runs on the Layer 82 bump arena, so a free only counts; the four OpenSSL imports, `closesocket`, `DeleteCriticalSection`, `WaitForSingleObject`, `CloseHandle`, the recv, close-socket and formget append callbacks and the CRT `fopen`, `fclose`, `fread_s`, `_stat64`, stream refill and ANSI-stream check are injected hooks with documented unset results; debug and error-stream output goes through the Layer 83 hooks; the six hash callbacks outside the recovered set are stored as addresses and never called; the cookie scan restates the CRT `sscanf` for its one format; out-of-arena operands return early where the original faults; list walks are capped at 4,096 nodes.
- **Verification**: Passed **143/143** native CTest suites (`/W4 /WX /analyze` and ASan), **132** contract tests, whole-binary contract validation (**11,299** globals), and **995** clean-public Python tests (**361** skipped) on Python 3.14 & 3.15 (**10** `curl_*` and **168** FaceFX DLL export names at 163 addresses remain).

### Partition 13 Layer 86 Revision 1: the SSL session record's field names, the connection cache type and one unevidenced field (`curl_dup_getinfo_form_share_ops`, no new records)

- **Why**: An instruction-level read of the 51 Layer 86 bodies against their retained assembly (`out/curl-layer84-20261125`) and the image found the model sound in its offsets, widths, call order, arguments, return values, conditions, loop bounds, eleven jump and index tables, constants and strings, along with the 58 globals, the 40 witnesses, the registry text and every Layer 86 count; no body's modelled behaviour departs from its instructions. It found three layout names the bytes do not support and one host guard that was not stated. No REA operations were added; registry counts and every byte hash are unchanged (`2,210` functions, `1,250` globals, `90` vtables, `1,747` witnesses).
- **Corrected**:
  - `Curl_ssl_kill_session` (`0x10f16310`) frees `+0x28`, `+0x24`, `+0x3c`, `+0x38` and `+0x34` of a session record, the order in which `Curl_free_ssl_config` (`0x10f15a00`) frees CAfile `+0x14`, CApath `+0x10`, cipher_list `+0x28`, egdsocket `+0x24` and random_file `+0x20` of the `ssl_config_data` embedded at `+0x14`. `rome2_curl_ssl_sessionid_32` named `+0x34` `cipher_list` and `+0x3c` `random_file`, the reverse of the Layer 86 `rome2_curl_ssl_config_prefix_32`, and called the dword zeroed at `+0xc` (`0x10f16330`) `idsize`. The record now reads `idsize` `+8`, `age` `+0xc`, a 16-bit `remote_port` `+0x10`, `random_file` `+0x34` and `cipher_list` `+0x3c`, each string under a layout assert; the image's session-add body `0x10f15a80`, outside the recovered set, stores its size argument, the running age and a 16-bit port at those three offsets. The model frees and clears the same bytes in the same order as before.
  - `curl_easy_duphandle` (`0x10f10380`) reads the connection cache dword at `+8` on its failure path (`CMP dword ptr [EAX+0x8], 0` at `0x10f104dc`) and releases the cache only when it is zero; `rome2_curl_conncache_32` names it `type` in place of `reserved08`.
  - `Curl_ossl_close` (`0x10f2d2b0`) touches only `+8` and `+0xc` of the `0x18`-byte `ssl_connect_data` record; the dword at `+0` is reserved in place of the name `use`, which no recovered body supports.
  - `Curl_getformdata` (`0x10f3f340`) stores the 64-bit size through its last argument with no NULL test (`0x10f3faa4`, `0x10f3faaa`); the model's skip of a NULL host pointer is now stated beside the body.
  - The registry scope of `0x10f16310` lists the gate, the cleared fields and the free order in place of a one-line summary.
- **Tests**: `test_l82_ssl_kill_session_offsets` fills a session record by raw offset and checks every dword of it after the call; `test_layer86_revision1_session_record_and_conncache_fidelity` pins the instruction bytes behind each correction.
- **Open**: The Layer 82 formatter model prints `0x0` for a NULL `%p` argument where the image loads `"(nil)"` (`0x11840308`) and does not quote an alternate-form `%#s`; no Layer 86 format reaches either arm.
- **Verification**: Passed **143/143** native CTest suites (`/W4 /WX /analyze` and ASan), **133** contract tests, whole-binary contract validation (**11,299** globals), and **996** clean-public Python tests (**362** skipped) on Python 3.14 & 3.15.

## Current verification

The counts the status page shows come from the last Tests run on `main` whose
jobs all passed: run 46294443387 on `fe69d27` (2026-11-29). They are copied
here by hand, so they are as old as the run they name: **135/135** native
CTest suites (the `analyze` and `asan` jobs alike), **1,201** clean-public
Python tests (**453** skipped) on Python 3.14 and 3.15, and **3,219**
cumulative REA records (Layer 86, the last handwritten layer; not a CI count).

The next run, 46607506359 on `ebbe18b` (2026-12-01), passed both native jobs
with 135 of 135 suites and failed both Python jobs and the live-tier job's
ledger step: 1,370 Python tests ran, 484 skipped, 6 failed, five in
`test_lane.py` and one in `test_live_milestones.py`, which compared the long
form of a path with the runners' 8.3 short `TEMP` path. The fix (each test
resolves its temporary folder) has not yet run in CI.
