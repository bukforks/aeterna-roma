# Gameplay identity: the engine's sync logger, battle and campaign

How the game fingerprints its own simulation tick by tick, which of those fingerprints reach a file, and what that
means for comparing a campaign in the lifted x64 build with the original 32-bit game. Every address below is in
`empire.retail.dll` (image base 0x10000000, the build the lifted tier is made from). Facts marked *re-derived* were
read again from the image's bytes for this note (capstone over `scripts/lift/image.py`'s mapped image, and the
inventory's function ranges); `scripts/test_sync_logger_sites.py` checks the call sites, the file writers' owners and
the switches' readers. Facts marked *research* come from the 2026-11-28 session notes (salvage `research.md`,
`X:\Sandbox\aeterna-k\salvage\MANIFEST.tsv`) and were not re-derived here. *Unknown* means not established.

The battle side is what `scripts/lift/battle_ticks.py` already uses (DUMP_TICKLOGS, replay playback). This note adds
the campaign side.

## The logger

*Re-derived.* One global logger object G = `0x11f843f4`.

- Entry `0x10c87f30` (thiscall on G, 6 stack arguments: label, a, b, c, line, mode). It records only when
  `GetCurrentThreadId()` (IAT `0x1172f224`) equals `[G+8]`, `[G+4]` is non-null and `[[G+4]]` is 0, and `[G]` (the
  current tick record) is non-null (`0x10c87f35`-`0x10c87f82`); otherwise the call is dropped. Mode 2 with a comparator
  at `[G+0xc]` calls `0x10c939e0` first (`0x10c87f88`-`0x10c87fac`); mode 1 skips the hash (`0x10c8800c sete`). It then
  calls the record writer `0x10c87db0(record=[G], label, a, b, c, line, mode==1)` at `0x10c88029`.
- Record writer `0x10c87db0`: nothing when byte `[rec+0x38014]` is set (`0x10c87db3`). Otherwise, unless the hash is
  skipped, `sum = mix(mix(mix(mix(sum, a), b), c), line)` with
  `mix(h, v): s = ((h ^ v) + 0xd) & 0x1f; h = ((h << (s ^ 0x1f)) | (h >> s)) ^ v` (logical shifts, so not a rotate),
  stored at `[rec+0x38004]` (`0x10c87dda`-`0x10c87e52`). The label pointer is stored, not hashed. The entry goes to index
  `count & 0x1fff`, 28 bytes each: label, a, b, c, line, the count before it, the sum after it
  (`0x10c87e60`-`0x10c87e9b`); the count at `[rec+0x38000]` is incremented. When `[rec+0x3800c]` (a MULTIMODEL object)
  is set and its byte `+0x1f41d0` is set, the entry is compared with the copy's (`0x10c87eab`-, below).
- Sum getter `0x10c80300`: `mov eax, [ecx+0x38004]; ret`.
- Ring advance `0x10c89410(tick, flag)` (thiscall on a ring: `[ring]` base, `[ring+4]` slots, `[ring+8]` index): takes
  the record at the current index (stride `0x38018`), moves the index on modulo the slot count, and, unless byte
  `[rec+0x38017]` is set, zeroes the count, the sum, byte `+0x38014` and dword `+0x38010`; then writes the tick at
  `+0x38008`, the flag byte at `+0x38015` and 0 at `+0x38016` (`0x10c89410`-`0x10c89476`). So a tick's sum covers that
  tick's entries only.

Record layout (`0x38018` bytes): `0x2000` entries of 7 dwords; `+0x38000` count; `+0x38004` sum; `+0x38008` tick;
`+0x3800c` MULTIMODEL object; `+0x38010` a dword zeroed per tick (*research*: a count of failed logs; not re-derived);
`+0x38014` a byte that stops logging (*research*: set when a record is locked for a multiplayer exchange); `+0x38015`
the ring advance's flag, 1 from the battle tick (`push 1` at `0x10307616`) and 0 from the campaign tick (`push 0` at
`0x106c39f9`); `+0x38016` zeroed; `+0x38017` a byte that keeps the record from being zeroed.

Dump formats (`0x10c838d0`): `"\r\nLOG FOR TICK %d (sum %X, %d items logged, stored last %d) Destroyed: %s Log fails:
%d\r\n"` (`0x117d98b8`, referenced at `0x10c8391e`) and `"%d: %s\t\t%X\t%X\t%X\t\tLINE %d\t\tentry %u (%u)     checksum
%X\r\n"` (`0x117d9914`, at `0x10c839cb`).

## The twelve call sites

*Re-derived.* An E8 scan of the image finds exactly 12 calls of `0x10c87f30`. Each loads `ecx = 0x11f843f4`, pushes 0
as the mode and pushes the label below last.

| Call | In | Label (address) | Line pushed | Side |
| --- | --- | --- | --- | --- |
| `0x101acd30` | `0x101acce0` | `MANAGER::set_battle_phase` (`0x1174f8d0`) | `0x1e03` | battle |
| `0x102d7808` | `0x102d6f50` | `BATTLE_ENV::BATTLE_ENV (battle setup checksum)` (`0x11765c94`) | `0x2fe` | battle |
| `0x102d7aa2` | `0x102d6f50` | `BATTLE_ENV::BATTLE_ENV (battle map definition)` (`0x11765cc4`) | `0x349` | battle |
| `0x1063d9ba` | `0x1063d620` | `SQUAD::update` (`0x1178bea8`) | `0x346` | battle |
| `0x106ba291` | `0x106b9630` | `CAMPAIGN_ENV::CAMPAIGN_ENV` (`0x11792d84`) | `0x3ed` | campaign |
| `0x106bc269` | `0x106ba2e0` | `CAMPAIGN_ENV::CAMPAIGN_ENV` (`0x11792d84`) | `0x718` | campaign |
| `0x1075ffd7` | `0x1075da00` | `CAMPAIGN_MODEL::CAMPAIGN_MODEL` (`0x1179e000`) | `0x841` | campaign |
| `0x107614d6` | `0x10760050` | `CAMPAIGN_MODEL::CAMPAIGN_MODEL` (`0x1179e000`) | `0x579` | campaign |
| `0x10774150` | `0x107740f0` | `CAMPAIGN_MODEL::advance_turn_after_all_end_turn_phases_handled` (`0x1179e118`) | `0xc56` | campaign |
| `0x1078b21a` | `0x1078b110` | `CAMPAIGN_MODEL::report_pre_battle()` (`0x1179e1bc`) | `0x1515` | campaign |
| `0x107cff8b` | `0x107cf120` | `WORLD::WORLD` (`0x117a1420`) | `0x3cf` | campaign |
| `0x107d0b1b` | `0x107cffd0` | `WORLD::WORLD` (`0x117a1420`) | `0x18b` | campaign |

"In" is the inventory function whose range holds the call. The battle functions are, by their labels, the phase
setter, the BATTLE_ENV constructor and the squad update; the campaign ones the two CAMPAIGN_ENV constructors
(`0x106ba2e0` is called from `0x106c5880`, `0x106c5980`, `0x106c5a30`, `0x106c5b10` and `0x107efa50`; `0x106b9630` from
`0x106c12c0`), the functions they call that log `CAMPAIGN_MODEL::CAMPAIGN_MODEL` (`0x1075da00` from `0x106ba2e0`,
`0x10760050` from `0x106b9630`) and `WORLD::WORLD` (`0x107cf120` from `0x1075da00`, `0x107cffd0` from `0x10760050`),
the turn advance `0x107740f0` (called at `0x10777ab2` in `0x10777980` and at `0x1078e92a` in `0x1078d920`, which the
campaign tick calls) and the pre-battle report `0x1078b110` (called from `0x10744a20`, `0x107890d0` and `0x10789650`). *Unknown*: which of the campaign
sites run inside a tick's logging window (`[G+8]` set) rather than at construction, when `[G]` may hold no record.
Besides `0x10c87f30`, the record writer `0x10c87db0` is called directly from `0x10c90e80` and `0x10c91020`
(*research*; MULTIMODEL paths).

## Ticks: battle and campaign

*Re-derived.* Battle: the tick start `0x103074a0` advances the ring at BATTLE_ENV `+0x642f0` with the tick at
`+0x643b0` and flag 1 (`0x1030761e`) and installs the record in G through `0x10c76260(G, record, 0, [env+0x60]+0x68, 0)`
(`0x10307638`); the tick end `0x10306a90` (called from `0x1030f9e0` and, for a MULTIMODEL copy, `0x1030fba0`) holds
the file writers below.

Campaign: the tick function `0x106c38f0` (thiscall on the campaign environment, called from `0x1070fc30` and, for a
MULTIMODEL copy, `0x107efc50`):

1. increments the tick at `+0x104` (`0x106c3907`);
2. advances the ring at `[env+0xa8]` with that tick and flag 0 (`0x106c3a01`) and installs the record (kept in `ebx`)
   through `0x10c76260(G, record, 0, [env+0x60]+0x68, 1)` (`0x106c3a1d`); what the last argument (1 here, 0 in battle)
   selects is *unknown*;
3. calls `0x1078d920` on `[env+0x58]` (`0x106c3a2a`), the function that holds the turn-advance site `0x1078e92a`
   above;
4. while byte `+0x11d` is set: FirstTickAfterNewCampaignStarted (vtable `0x11792c1c`, passed to `0x10cb8880` at
   `0x106c3a5e`) when the tick is 1, then FirstTickAfterWorldCreated (vtable `0x11792a9c`, at `0x106c3a92`); then
   clears `+0x11d`;
5. when a recorder is at `+0xa4`: appends `(tick, sum)` to it, the sum read from the record by `0x10c80300`
   (`0x106c3ab6`-`0x106c3ac4`, the same `0x10c8f750` the battle's replay recorder uses);
6. when byte `+0x10d` is set and a replay is at `+0xc8` and the tick is below its count `[replay+0x30]`: compares
   `[replay+0x34][tick]` with the record's sum and, on a mismatch, only clears `+0x10d` (`0x106c3ac9`-`0x106c3af8`): no
   message, no file;
7. resets G (`0x10c83d40`, `0x106c3b03`), then keeps the record (`0x10c87da0`) when `[env+0xc0]` is set, else resets
   it (`0x10c80490`) (`0x106c3b08`-`0x106c3b1a`);
8. when a MULTIMODEL object is at `+0xac`: hands the tick to it, `0x10c910c0` (`0x106c3bd4`).

The campaign environment's constructor `0x106ba2e0` takes two structures among its stack arguments (`[esp+0x1010]`
and `[esp+0x1014]` at `0x106ba49a`-`0x106ba4a1`). It zeroes `+0xa4`, `+0xa8` and `+0xac`, stores the second
structure's first dword at `+0xc0`, and creates the replay object at `+0xc8` (`0x106c3ff0`, `0x64` bytes) only when
that structure's `+8` is set (`0x106ba4b6`-`0x106ba536`). When byte 0 of the first structure is set it creates the
campaign MULTIMODEL object (`0x1f41e4` bytes, constructor `0x107efa50`, which builds the copy through `0x106ba2e0`
again at `0x107efb0d`) and stores it at `+0xac` (`0x106bbf6e`-`0x106bbfb8`). Where `+0xa4` (the recorder) and `+0x10d`
become non-zero is *unknown*: no store of a non-zero value to them was found in `0x106ba2e0` or `0x106b9630`.

## Switches and modes

*Re-derived.*

- DUMP_TICKLOGS: registered at `0x10012840` (object `0x11bceb68`, source `EmpireBattleEnv.cpp`); its value
  `0x11bcebb0` is read only at `0x102d7cad` (BATTLE_ENV constructor, tick 0) and `0x10306b23` (battle tick end).
- output_sync_logs: registered at `0x100152c0` with handler `0x10305ac0`, which sets byte `0x11bceaef` for "true" and
  clears it for "false" or nothing; the byte is read only at `0x10306daa` (battle tick end, and only when not
  replaying: `[env+0x6431c]` is 0). The BATTLE_ENV constructor's tick-0 `SYNC LOG FOR TICK` is gated instead by byte
  `0x11bd14b0` (`0x102d7e14`), which no instruction references otherwise.
- game_startup_mode (handler `0x100e7c20`): the mode word goes to launch options `+0x4c`, the next word to `+0x60`.
  The start-up function `0x100e6f50` compares the mode word exactly (`0x100f2960`). `campaign` and `campaign_edit` go
  to `0x100e6310` (`0x100e7659`), which formats `data/campaigns/%S/startpos.esf` (`0x1179211c`, in `0x106b11a0` at
  `0x106b12c8`) from the `+0x60` word, or from `L"main"` (`0x1173fcc0`) when that is empty. `campaign_replay` and
  `campaign_cinematic_editor` go to `0x100e7553`: `0x106c4120` reads the replay named by `+0x60` and, when it is read,
  `0x106c5710` and `0x106c5b10(1)` start the campaign from it (`0x106c5b10` calls the constructor `0x106ba2e0` at
  `0x106c5bb4`). The `replay` branch switches the mode word to `campaign_replay` when the file holds
  `CAMPAIGN_REPLAY` (`0x1173fe1c`, `0x100e7144`-`0x100e717d`).
- MULTIMODEL. Battle: byte `+0x16` of the launch options (`0x119f39a6`) (*research*). Campaign: `0x100e6310` builds a
  structure on its stack (`[esp+0x44]`: byte 0 = 0, the dword at `+4` = 1, `0x100e6a93`-`0x100e6aa7`), sets them to 1
  and 5 when byte
  `+0x15` of the launch options (`0x119f3990 + 0x15 = 0x119f39a5`, getter `0x100e31c0`) is set
  (`0x100e6aac`-`0x100e6abc`), as the battle's start-up does for its MULTIMODEL byte and ring size (*research*), and
  passes it to `0x106c55d0` (`0x100e6b79`). That it is the structure whose byte 0 the constructor tests (above) is by
  that analogy: the path through `0x106c55d0` and `0x106c5880` was not traced here. No instruction holds the absolute address `0x119f39a5` or
  `0x119f39a6`; whether a write through the getter reaches either byte is *unknown* here (*research* found none for
  `+0x14`-`+0x16` in the getter's callers).

## Every writer of a tick's record to a file

*Re-derived:* each name string, the instruction that references it (the only one in the image) and the inventory
function that holds it.

| File | String | Referenced at | In | Reached by a campaign tick |
| --- | --- | --- | --- | --- |
| `sync_logger_tick_0.txt` / `sync_logger_tick_0_replay.txt` | `0x11765d90` / `0x11765d2c` | `0x102d7d3c` / `0x102d7cd5` | `0x102d6f50` BATTLE_ENV constructor | no: battle only |
| `sync_logger_tick_%d.txt` / `sync_logger_tick_%d_replay.txt` | `0x11766044` / `0x11765fec` | `0x10306c2b` / `0x10306b7e` | `0x10306a90` battle tick end | no: battle only |
| `sync_log%d.txt` (`SYNC LOG FOR TICK %d`, `0x11765dd8`) | `0x11765e04` | `0x102d7e8f`, `0x10306e27` | `0x102d6f50`, `0x10306a90` | no: battle only |
| `replay_desync.txt` | `0x117660a8` | `0x10306d59` | `0x10306a90` | no: the campaign's replay check (step 6) writes nothing |
| `logs/mm_battle_desync_original.txt` / `_copy.txt` | `0x11766290` / `0x117662b4` | `0x102fba51` / `0x102fb9a1` | `0x102fba50` / `0x102fb9a0` (battle MULTIMODEL vtable slots) | no |
| `logs/mm_campaign_desync_original.txt` / `_copy.txt` | `0x117a4230` / `0x117a4258` | `0x107efc11` / `0x107efbd1` | `0x107efc10` / `0x107efbd0`: slots `+0x18` / `+0x1c` of the campaign MULTIMODEL vtable `0x117a420c` (its `+0x14`, `0x107efc50`, runs the copy's tick `0x106c38f0`) | only with the campaign MULTIMODEL on (launch options `+0x15`), through `0x10c89d00`'s report (`MULTIMODEL DESYNC DETECTED AT TICK %d`, `0x117d95e8`/`0x117d9630`; `0x10c89d00` is called from `0x10c87db0`, `0x10c910c0` and `0x10c91300`) |
| `desync_report.txt` (`%s DESYNC DETECTED at game tick %u`, `0x118492b4`, in `0x10fc2b50`) | `0x118493ac` | `0x10fbd3d7` | `0x10fbce40`, called from `0x10f785d0` only | in a multiplayer session (*research*: `0x10f6dd00` exchanges `(tick, sum)` of kept records of the battle ring or the campaign ring; the report's `%s` is Battle or Campaign from `+0x38015`); not in single player |

## Conclusion: (b)

No switch or mode of the retail build writes a campaign tick's sync record or sum to a file in a single-player
session. DUMP_TICKLOGS and output_sync_logs are read only by battle code; the campaign tick keeps its sum in memory
(the ring at `[env+0xa8]`, a recorder at `+0xa4` when there is one) and its replay check fails silently. The only
file writers a campaign tick can reach are the campaign MULTIMODEL report, which needs a launch-options byte nothing is
known to set and checks the build against itself, and the multiplayer desync report, which needs a networked session.

What a comparison of campaign ticks would need:

- **Lifted side (a design, not built).** A probe-like hook at `0x106c3aff` in `0x106c38f0`: every path of the tick
  passes it after the record is final (step 6) and before G and the record are reset (step 7). There `ebx` is the
  tick's record and `edi` the campaign environment, so the runner can log `tick = [edi+0x104]` and
  `sum = [ebx+0x38004]` (and, for detail, the record's `[ebx+0x38000] & 0x1fff` entries). Today's probes
  (`port/lifted_live/probes.tsv`, `scripts/lift/live_probes.py`) report only a first hit and a count: such a hook
  needs a probe kind that reads guest registers and memory on every hit. Aligned by tick, not by time or frame.
- **Original side: a decision for the owner.** The pinned 2023 build writes nothing for a campaign tick, so its sums
  can be had only by reading the running original's memory (the ring at the campaign environment's `+0xa8`, or G's
  current record) from outside, or by running the original under a harness that does what the lifted hook does. Both go
  beyond the passive watching the project has used so far, and the original may not be launched while
  `X:\Sandbox\aeterna-k\records\run_original.blocked` exists.
- **Determinism first.** As in battle, the campaign setup is fixed only with `constant_random_seed` ("Fix random seed
  for battle and campaign setup", *research*), and the same packs and preferences on both sides; two runs of the
  original would have to agree before a lifted difference means anything.

## Saves: two lifted runs of the same input

The save is the one campaign state the game writes to a file. `scripts/lift/save_compare.py` unpacks a save's model
(the raw LZMA stream of its `COMPRESSED_DATA` record, with the size and properties of `COMPRESSED_DATA_INFO`; the
module's text gives the form, read from these saves) and lists where two differ. `t2_end_turn` and `t4_next_turn`
(2026-12-01: the same build of 2b35d78, the same switches with `constant_random_seed true`, the same clicks up to
the save) each wrote `save_games\auto_save.save` as Rome's first turn ended. The files differ (SHA-256 `d2d1862e...`
and `604ae99f...`, 6780888 bytes each, zero-padded). Unpacked, the models (19989041 and 19989042 bytes) are byte for
byte the same except for:

- the times in the file's and the model's headers: the wall clock as each run saved;
- 7 bytes at 0x1b8c54 in a run of eight 16-bit values, each after a 0x03 byte: 1, 2, 13, 0, 5, 12, 38, 2026 in t2 and
  1, 2, 13, 0, 39, 12, 59, 2026 in t4. *Reading* (not from the image): the date 2026-12-01 and the UTC times 13:05:38
  and 13:39:59, about 110 s into each run (summary.json's time less the run's length);
- string 203 of the model's table: the same GUID `c49a42b0-4c4f-461d-9078-7165bcd5d21d` in both, followed by
  `20261213549` in t2 and `202612134010` in t4 (*reading*: 2026-12-1 13:5:49 and 13:40:10, 11 s after the values
  above). Its extra digit is the models' one-byte difference in size;
- three 4-byte values, each after a 0x08 byte, at 0x1ca038, 0x1ca224 and 0x1ca410 (492 bytes apart): 0xf6c806dd,
  0xf6c806de, 0xf6c806dd in t2 and 0xf6c806de, 0xf6c806dd, 0xf6c806de in t4. Both values also occur elsewhere in both
  models, unchanged (0xf6c806dd at 0x230706 and 0x299030, 0xf6c806de at 0x27f589 and 0x2c3ea0). They are one field
  of three characters of Rome's recruitment pool (the model's records FACTION_ARRAY[0] / FACTION /
  CHARACTER_RECRUITMENT_POOL_MANAGER / CHARACTER_RECRUITMENT_POOL_BLOCK[2] / CHARACTER_RECRUITMENT_POOL / its three
  CHARACTER_POOL_ENTRY records / CHARACTER_DETAILS), and the image says why they differ: the game's own clock, not
  an answer of the lifted build. CHARACTER_DETAILS' writer 0x10719660 writes the character's u32 at +0x338 right
  after its CAMPAIGN_EFFECT_BUNDLES record (0x10719c55, then 0x10719c5a-0x10719c70); the character set-up code takes
  that value from 0x107c9f30 (0x107133da-0x107133e6, 0x107155a0-0x107155c6, and in the reader 0x10713740 at
  0x10714a36-0x10714a42). 0x107c9f30 calls `timeGetTime` (0x107ca0cd, the import 0x1172f7c0) and keeps the result
  as the seed of the generator 0x104c9970 (`x * 0x343fd + 0x269ec3`); seven function-local statics (MSVC thread-safe
  statics: guards 0x11eebc80-0x11eebcb0, tested at 0x107ca0ec-0x107ca193, 0x11683a32 and 0x116839e8) are each set
  once a process, at the function's first call, to one of two values by a draw below 50 of 101 from that generator:
  [0x11eebca4] to 0xf6c806dd or 0xf6c806de (0x107ca561-0x107ca57c). Each call for a character of that kind then
  returns the value [0x11eebca4] does not hold and keeps it
  (0x107ca375-0x107ca38b: 0xf6c806de when [0x11eebca4] is 0xf6c806dd, else 0xf6c806dd). So consecutive characters
  alternate, and which of the two a process starts with follows the millisecond clock: t2's three entries
  (dd, de, dd) and t4's (de, dd, de) are the two phases of one alternation. `constant_random_seed` does not reach
  this generator, and the lifted build's `timeGetTime` passes the system's clock through
  (`port/lifted_live/live_main.c`, `SHIM(timeGetTime)`), as the 32-bit game gets it from Windows: two runs of the
  original can differ here the same way. This is not a difference the lifted build adds, and nothing in it is
  fixed here; a save comparison has to allow this field to differ (the other six statics of 0x107c9f30, stored at
  0x11eebc7c-0x11eebcac, alternate between pairs of their own values the same way, each set first from the same
  clock-seeded draw). Read from the image and these two saves (2026-12-01, lane p-csave); what the field means to
  the game is not established.

All 477 record names, all 193 wide strings and the other 7736 strings are the same. So the lifted build's campaign,
from the same start and input, reached the same state at the first turn's end in two runs, apart from wall-clock
values and that one swap. `t3_load`'s copy of t2's save is t2's byte for byte: the load wrote no save.
