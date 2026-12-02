# Parallel lanes

How several engineer agents change, build, run and merge the lifted tier at the same time without
breaking the run-slot rule, the game install, the desktop, the owner's own game, or each other's
builds and evidence. Paste the steps into an engineer's prompt; they bind it. A lane is a git
worktree of this repository at `X:\Sandbox\aeterna-<name>` on the branch `lane/<name>`; the
integrator merges the lanes and is the only one who pushes.

Every tool named here is in `scripts/lift/`; each one's docstring has the details.

## Steps for every lane

0. `CLAUDE.md` binds you. Pre-flight in your worktree: `git fetch origin`, then
   `git log HEAD..origin/main`. Never edit, build or run in `X:\decompilation` itself: another
   agent may be live there.

1. **Worktree.** The orchestrator creates lanes, one at a time (several `git worktree add` or
   `git fetch` at once can collide on ref locks):

       python scripts/lift/lane.py create <run>-<lane> --seed-from <base checkout>

   This makes `X:\Sandbox\aeterna-<run>-<lane>` on `lane/<run>-<lane>` from `origin/main`
   (`--base` for another start), refused when that path exists (even empty) or that branch does;
   junctions `Total War Rome II` to the main checkout's game folder (`--public-inputs` also
   `src_canonical_out`, `out` and `work\indirect_call_cache`, only for
   `scripts/run_public_tests.py`); copies the base checkout's built tier (step 3); prints the
   compatibility layer of the lane's `live.exe` path; and runs `build_live.py` there, printing its
   timing line. `python scripts/lift/lane.py list` shows every lane: branch, commits ahead of and
   behind `origin/main`, changes, last run, a live-run slot held from it, compatibility layer.
   Absolute paths only. Never write through a junction (no `cmake -B out\...`), never junction
   `generated\`, open game files read-only.

2. **Records of the original.** No copy is needed: `gate.py` and `milestones.py` compare the
   run's rungs by the watched records in the checkout's `generated\lifted\d3d_watch` when it holds
   a record of the original game, else in the canonical folder `X:\Sandbox\aeterna-k\records`
   (`milestones.default_records`); the gate's run step names the folder it used. `--records DIR`
   names another.

3. **Build from the base.** `lane.py create --seed-from` does this copy:

       robocopy <base>\generated\lifted <lane>\generated\lifted /E /COPY:DAT /DCOPY:T /MT:16 /XD profile live_private live_profile /XF last_run.txt *.bmp *.mem *.heap *.trace

   (exit codes below 8 are success), then `python scripts/lift/build_live.py`. Reported by the
   seed experiment of 2026-11-30 (a scratch worktree of 6af1a57 seeded from
   `X:\Sandbox\aeterna-k-found`; not re-run since): the copy, 3.756 GB, in 1.6 s; the first build
   22.6 s with `compile 0.0s` and no relift; `--exe-only` then 0.7 s; 1.4 GB on disk. A full build
   without a seed compiles every shard (about 320 s on all 32 CPUs). When the integrator announces
   a new base, merge `origin/main` and copy again instead of recompiling.

4. **Build guards; no relift bookkeeping by hand.** `build_live.py` reuses the lifted sources only
   while `core/.lift_stamp` says the tools that wrote them are this checkout's (the lifter's
   sources, the capstone version, the image and the inventory rows read); otherwise it lifts again
   and recompiles only the shards whose text changed. Before linking, `core/functions.tsv` must give
   every inventory function the `lift_sha256` of the verified ledger, and no function may have
   untranslated instructions; `build_live.py --check-core` shows that comparison without building.
   A core object recompiles when its source, its flags or a header it includes changes
   (`live_deps.py`). `--relift` forces a relift; it is not needed after a change to the lifter.

5. **Build modes.** Changes only in `live_main.c`, `live_input.c`, `live_sync.c` or a shim module
   (`d3d11_bridge.c`, `audio_bridge.c`, `openssl_shims.c`): `build_live.py --exe-only` (0.7 s
   measured). Changes to `live.h`, `live_rt.c`, `live_sse.h`, `fast_inc/`, `port/native/`,
   `hot_functions.tsv`, `extra_functions.tsv`, `probes.tsv`, or use of `--log-at`: plain
   `build_live.py` (relinks `lifted.dll`; a runtime header change recompiles every shard that
   includes it). Do not edit ledger-keyed files (`toolchain.py`, `image.py`, `lifter.py`,
   `meta.py`, `flow.py`, `search.py`, `build_batch.py`, `build_ref.py`, `batch_verify.py`,
   `ops/*.py`, `port/lifted_runtime/*`, `tests/lift_ref/*`) unless your task is the lifter and you
   re-verify the ledger.

6. **Run slots.** Up to N ordinary functional runs of `live.exe` share the machine, from any
   worktree or session; speed measurements, records compared with the original, full gate runs and
   launches of the original have it to themselves (the owner's decision of 2026-12-01; before it,
   one run at a time). N is the `slots` of `%LOCALAPPDATA%\aeterna\live_lock\slots.json`
   (`{"slots": N, "decided": "..."}`, N 1 to 3; absent or unreadable: 1); only the orchestrator
   writes it. Exclusive (every slot) is the mode of `gate.py`, `compare_orig.py`,
   `profile_live.py`, `run_original.py` and `watch_lifted.py`; `build_live.py --run`,
   `battle_ticks.py run`, `session.py run` and `python scripts/lift/live_lock.py run -- <command>`
   take one shared slot unless given `--exclusive` (`build_live.py --record` is exclusive too).
   Measure only in an exclusive run: `fps_report.py` and `battle_ticks.py bench` call a shared
   run's rates NOT VALID FOR TIMING. `python scripts/lift/live_lock.py` shows N, the slots, each
   holder's mode, who waits, and which `live.exe` / `orig32.exe` run. Start runs only through these
   launchers. What a slot holder starts ends with it (a kill-on-close job), and a new holder waits
   for a `live.exe` or `orig32.exe` no holder started. A checkout without this `live_lock.py`
   knows slot 0 only and can share the machine with shared runs: merge it before measuring. Never
   start `live.exe` by hand. Do not start a run while `Rome2.exe` (the owner's game) runs: the game
   allows one instance.

7. **The checkout lock.** One checkout's builds and runs share `generated\lifted\live`, so
   `build_live.py`, `gate.py`, `compare_orig.py` and `battle_ticks.py run` hold that checkout's
   lock for all they do (`profile_live.py` while it copies and links), taken before the live-run
   slot. A second build or run in the same checkout waits; `--lock-wait S` gives up after S seconds
   with exit code 3. A compile check while your run waits goes through `live_private.py`, which
   does not take the lock.

8. **No environment variables.** Set none in a shell that starts a run (no `AETERNA_*`, nothing
   new): the launcher's environment is handed to the guest, and one more variable changes its
   start-up allocations. Each launcher prints how many variables it hands on.

9. **No run changes the desktop's display mode.** The game asks for an exclusive full-screen swap
   chain and calls `SetFullscreenState(TRUE)`; on 2026-11-30 a lifted run passed these to DXGI and
   the desktop went to 2560x1440 for two minutes. The d3d11 bridge now creates such a swap chain
   windowed, refuses `SetFullscreenState(TRUE)` with `DXGI_ERROR_NOT_CURRENTLY_AVAILABLE`, passes
   `ResizeTarget` only while windowed, and `ChangeDisplaySettingsW` never reaches Windows; each
   refusal prints a `[display]` line. `live.exe` reads the mode of every display at its start and
   in its report (`display mode: ... at the start and at the end`, or `CHANGED during the run`);
   `build_live.py --run` reads it before and after the run, records it in `status.json`
   (`display_mode_before`, `display_mode_after`, `display_mode_changed`), and exits 1 with a
   `FAILED:` line when it changed; the gate's run step then fails and records nothing, and its last
   step `display` fails when the mode at its end is not the one at its start. A report with
   `CHANGED`, or a `FAILED:` display line: stop running and report it.

10. **Compatibility layer and client size.** Windows gives a `live.exe` path a layer when a value
    names that path under `HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers`
    (every launcher prints it; read it, never edit the registry). `live.exe` and `orig32.exe` call
    `SetProcessDPIAware` at their start, so the client area no longer depends on the layer: a run
    to the menu from a path with no layer value had 3840x2160 (2026-12-01), as the layered paths
    had. The layer still adds `__COMPAT_LAYER` to the guest's environment: one `HeapAlloc` from
    `0x116ab77b` more at start-up, so `compare_orig.py` runs the lifted side from hard links in
    `generated\lifted\live\unlayered\` when `live.exe`'s path has one. `build_live.py --run
    --run-only --exe <folder>\live.exe` runs a byte-identical copy of the build at another path.

11. **Cap every run, start it as a background task.** Slot waits have no limit and foreground tool
    calls end at 10 min. Never rebuild in a worktree while its run is queued or running. After any
    abort: `taskkill /F /T /PID <launcher pid>`, then `live_lock.py` must print
    `no live.exe or orig32.exe runs`.
    - Menu: `build_live.py --run --run-only --max-rounds 1 -- --max-insns 0 --max-seconds 480
      --stop-after "log:TIME TO FIRST FRAME+15"` (2026-12-01: the menu line at 134.9 s, the run
      153.5 s, exit 0).
    - `--stop-after SPEC[+S]` ends a run cleanly S seconds after a probe address built into
      `lifted.dll` is first executed, or after the game first logs a line holding `log:TEXT`.
    - Battle: the gate's recipe, `milestones.LADDER_RUN_ARGS`: `--max-insns 0 --max-seconds 900
      --stop-after 1018583f+10 --input "on:TIME TO FIRST FRAME;250:click:1920,2118@3840x2160;
      300:click:...;...;1500:click:1920,2118@3840x2160"` (a click every 50 frames from frame 300, on
      the loading screen's bar). The click is given for a 3840x2160 client and scaled to the real
      one. The gate's `run` step makes this run. The run the ladder is recorded from is named in
      `port\lifted_live\milestones.json`: its `run` block gives the commit, client area,
      compatibility layer and arguments, the `battle` rung's evidence the time the conflict-phase
      probe `0x1018583f` was first reached.
    - `--stall S` ends a run that prints nothing for S seconds and dumps its guest threads to
      `generated\lifted\live\stall_dump.txt`.

12. **The original game.** Only `run_original.py` launches the original 2023 `Rome2.exe`, and only
    when no stop note exists: a `run_original.blocked` in `X:\Sandbox\aeterna-k\records` (or in the
    `--records` folder) stops every launch from every checkout until the owner removes it. Never
    remove, edit or work around the note, and never launch the original unless your task says so.
    `run_original.py --check` launches nothing.

13. **Run outputs and the archive.** A run changes no tracked file unless asked: `build_live.py
    --run` writes `generated\lifted\live\status.json`, `compare_orig.py` writes
    `generated\lifted\live\verify_init.json` / `verify_entry.json`. Only `--record` (on
    `build_live.py`, `compare_orig.py`, `gate.py`) writes `port\lifted_live\status.json`,
    `milestones.json`, `verify_init.json`, `verify_entry.json` and the README row, and keeps the
    run's log in `%LOCALAPPDATA%\aeterna\runs\<YYYYMMDD-HHMMSS>-<commit>\` (`run_archive.py`: the
    gzipped log, the command, the binaries' sha256). `milestones.py` refuses a ladder that would
    lose a recorded rung. Record only when your task is to record.

14. **Shared files.** Keep hunks small and local in `live_main.c`, `gate.py`, `build_live.py`,
    `live_lock.py` and `milestones.py` (no reformatting, reordering or renaming). New import shims
    go into a module registered in `port\lifted_live\shim_modules.h`. Never edit `README.md` or
    `progress.md`: report facts for the integrator.

15. **Text files.** Write with `newline='\n'` (LF hash gates). Regex or backslash content goes
    through the Write/Edit tools, not Bash heredocs. Check the exit codes of `cl` and `link`.

16. **Tests before committing.**

        python -m unittest scripts/test_live_launch.py scripts/test_live_milestones.py scripts/test_lift_ledger.py scripts/test_lift_live_ledger.py scripts/test_live_probes.py scripts/test_gate.py scripts/test_lane.py
        python scripts/lift/gate.py --quick

    The full `gate.py` builds, compares start-up and entry_point with the original, runs the
    self-tests and the battle recipe of step 11 with the machine to itself, and fails when a recorded rung is
    lost or the display mode changed. The 2026-11-28 protocol gave a baseline for
    `python scripts/run_public_tests.py` with the game image linked (1206 tests, 9 failures and 2
    errors, all in `test_gen_startup_audit`); it was not re-run in this run: report any change.

17. **Commit** on your lane branch in the repo style (`area: what changed` plus a body). `git
    status` clean except ignored files. Do not push, merge, or delete branches or worktrees.
    Report: commit SHAs, tests with results, every live run (command, wall time, `last_run.txt`
    path, rungs reached, STOP line, client size, the display-mode line).

## Integrator only

18. Worktree `X:\Sandbox\aeterna-<run>-integ` on `integ/<run>` from `origin/main`, seeded like a
    lane. Merge each lane with `git merge --no-ff lane/<run>-<x> -m 'Merge lane/<x>: <summary>'`,
    runner and infra lanes first, docs last; expect conflicts in `live_main.c`, `gate.py`,
    `build_live.py`, `milestones.py`, `README.md` and `progress.md`. Then `build_live.py`, the step
    16 tests, and `gate.py --record` under the slot. Then one `README, progress: ...` commit.

19. `git fetch origin`; if `git log HEAD..origin/main` is not empty, merge `origin/main` and repeat
    the tests. Then `git push origin integ/<run>:main`, fast-forward only, never force, and only as
    the owner has authorised. In `X:\decompilation` run only `git merge --ff-only origin/main`, and
    skip it if that checkout has uncommitted edits in files the push touched.

20. After each push: bring the base checkout to the new main and build it, and tell the lanes to
    re-seed (step 3).

21. Cleanup after the owner's word: `python scripts/lift/lane.py remove <run>-<lane>`. It refuses a
    worktree with changes (also with `--force`), a lane whose run holds a slot, and a branch with
    commits `origin/main` lacks (unless `--force`); it deletes each junction on its own first
    (`os.rmdir` of the link) and checks that its target is still there, then runs `git worktree
    remove` and `git branch -D`. Never `rm -rf` or `Remove-Item -Recurse` a lane: both follow the
    junction into the game install.
