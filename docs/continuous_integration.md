# Continuous integration

The [Tests workflow](https://github.com/ctclostio/aeterna-roma/actions/workflows/ci.yml)
runs on pushes to `main`, pull requests (including forks), and manual dispatch.
It uses GitHub-hosted Windows Server 2025 / Visual Studio 2026 runners.

## Public checkout tests

- Python 3.14 and 3.15 run `python scripts/run_public_tests.py`.
  This discovers source, fixture, generator, and containment tests, plus the
  tests under `tests/`. Missing-corpus tests already marked with unittest skips
  report those skips explicitly. Original-byte `*_provenance` modules, the
  original-image return-domain module, and evidence-gate-v2 tests that read
  local canonical decompilations are identified as local-only by the runner.
  The workflow installs no Python package, so the tests that need `capstone`
  (the lifted tier's, see the README toolchain table) are skipped and say so:
  89 in each Python job of run 46294443387.
- The standalone `tests/native` CMake project compiles the ported runtime and
  recovered types, then runs their CTest suites and the terminal scenario
  driver. Both optimized profiles use `/W4 /WX`; assertions remain enabled.
  The `analyze` profile also runs the recovered-types `/analyze` checks.
  The second profile instruments the native code with AddressSanitizer.
  These jobs and the SonarQube build take the compiler environment from
  `scripts/ci_msvc_env.ps1`: the newest Visual Studio install with the x64
  C++ tools (`vswhere`), whose `vcvars64.bat` variables are handed to the
  later steps through `GITHUB_ENV`. It replaced `ilammy/msvc-dev-cmd`,
  which is built for Node.js 20 only.
- The live-tier job runs `python scripts/lift/gate.py --quick`. It needs no
  game files and no Python package, and it never builds `lifted.dll` or
  `live.exe`, so it proves nothing about the lifted game's own run. Its steps (`scripts/lift/gate.py`
  lists them, and `scripts/test_gate.py` requires each name here):
  - `ledger`: the lifted-tier ledgers and the milestone ladder agree with the
    README rows and with the files they test, and `build_live.py` refuses an
    inventory the ledger did not verify.
  - `bridge`: `scripts/lift/gen_d3d11_bridge.py --test` proves the Direct3D 11
    bridge's 32-bit layouts against the runner's Windows SDK and drives it end
    to end on WARP. The runner has no `d3dx11_42.dll`, so the step passes with
    "NOT CHECKED: the four D3DX11 functions".
  - `input`: `port/lifted_live/test_live_input.c`, the runner's scripted
    keyboard and mouse, built and run.
  - `fast-rt`: `scripts/lift/check_fast_rt.py` holds
    `port/lifted_live/fast_inc/lift_rt.h`, the header the live build inlines
    into its hottest lifted functions, to `port/lifted_runtime/lift_rt.c`: each
    runtime function the header replaces is run from both on the same inputs
    and must leave the same result, flags, registers, memory and fault. The
    step is skipped, visibly, while the checkout has no such header.
  - `live-rt`: `scripts/lift/check_live_rt.py --quick` holds
    `port/lifted_live/live_rt.c`, the live runtime's own code that neither
    ledger runs, to what it stands in for: the `live_lock_*` helpers against
    the host's LOCK instructions, `lift_leave`, `lift_stub_insn` and the
    access-fault rules; mutants of `live_rt.c` must each be caught. Under
    `--quick` it leaves out the `live_ops.INLINE_LEAFS` check, which lifts
    their callees from the game image.
  - `native`: under `--quick` only the `sse-compare` check of
    `scripts/lift/check_native.py` (the compare helpers of `live_sse.h`
    against the instructions); its checks of the native stand-ins against the
    original bytes (needs the game image) and against the lifted functions
    (needs the built tier) print `SKIPPED`.
  - `native-admit`: `scripts/lift/verify_native.py check --quick`:
    `port/native/admitted.json`, the record of the stand-ins' admission, must
    name every stand-in `live_ops.NATIVE` lists, the SHA-256 of their sources
    and harnesses as the checkout has them (LF line ends), their lifted
    functions' ledger rows as the ledgers have them (verified), and counts
    that admit them (no mismatch on randomised or recorded calls, the Pydna
    replay's 388 ticks identical with the stand-ins off and on). Changing a
    stand-in's source fails the step until it is admitted again
    (`verify_native.py replay`, then `admit`).
  - `sync`: `scripts/lift/check_sync.py` builds
    `port/lifted_live/test_live_sync.c`, which runs the runner's
    synchronisation shims (`port/lifted_live/live_sync.c`) next to the Windows
    functions they stand for, many threads at once: each scenario's results,
    last errors and stress totals must agree, and each has a time limit, so a
    deadlock fails the step. A lost wake-up does not hang the shims (their
    waits look again every 50 ms), so the stress and queued-waiter scenarios
    also fail when more than a few acquisitions, sleeps or hand-over rounds
    take that long: a wake-up lost on every leave, release or wake fails the
    step, one lost rarely does not.
  - `atomic`: `scripts/lift/check_atomic.py` builds
    `port/lifted_live/test_live_atomic.c` with `live_rt.c`: each `live_lock_*`
    helper at 8, 16 and 32 bits against the same locked instruction (memory,
    result register, flags), then eight threads on shared cells (totals, no
    lost update).
  - `heap`: `scripts/lift/check_heap.py` builds
    `port/lifted_live/test_live_heap.c`, the runner's process heap
    (`port/lifted_live/live_heap.c`) on its own: where blocks go, whole-page
    runs joined and reused, the two ends meeting, random requests on one
    thread and on eight.
  - `audio`: `scripts/lift/check_audio_bridge.py`, the DirectSound bridge
    against the x86 SDK layout. The runner has no audio output device, so the
    step passes with "NOT CHECKED: no audio output device" after the checks
    that need none.
  - `display`: the desktop's display mode when the gate began and at its end
    must be the same.

  On GitHub Actions each distinct `NOT CHECKED` line is also printed as a
  warning annotation titled `gate bridge` or `gate audio`, so a green job shows
  what it did not check; the verdict is unchanged.

  Skipped under `--quick`, and run only locally in a checkout with the game
  image (all but `openssl` also need the built tier): `openssl`
  (`port/lifted_live/openssl_shims.c` against the installed OpenSSL DLLs),
  `build` (`build_live.py`, before any step that runs live.exe and outside the
  live-run slot), `start-up` and `entry` (the DLL entry and entry_point
  compared with the original DLL, `compare_orig.py` and
  `compare_orig.py --entry`), `first-thread` (the same comparison on to the
  main thread's first `_beginthreadex` call, 0x1169b63d,
  `compare_orig.py --entry 1169b63d`; no rung counts it), `eh` and `re-entry` (the runner's exception and
  re-entry self-tests, `--selftest-eh CreateMutexW` and `--selftest-reenter 1`
  to an instruction budget), and `run` (the game from entry_point with the
  scripted Start Prologue click, and clicks on the loading screen's "Press any
  key to continue" bar, that the milestone ladder is recorded from,
  `milestones.LADDER_RUN_ARGS`, until 10 s after the battle probe 0x1018583f;
  it fails when a rung of the committed ladder is lost or the run changed the
  display mode).
- Tests that compare paths resolve their temporary folders first: the
  runners give `TEMP` as an 8.3 short path (`C:\Users\RUNNER~1\...`), while
  git and `Path.resolve()` give the long one (Tests run 46607506359 failed six
  tests on this).
- Native test results and failure logs are retained for 14 days. Game files,
  executables, canonical exports, and build-wrapper environment dumps are
  never uploaded by these workflows.

Run the same native checks from an x64 Visual Studio developer shell:

```bat
cmake -S tests/native -B out/public-native -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build out/public-native --parallel 4
ctest --test-dir out/public-native --output-on-failure --no-tests=error

cmake -S tests/native -B out/public-native-asan -G Ninja -DCMAKE_BUILD_TYPE=Release -DROME2_TYPES_ASAN=ON
cmake --build out/public-native-asan --parallel 4
ctest --test-dir out/public-native-asan --output-on-failure --no-tests=error
```

The root `CMakeLists.txt` and original-byte provenance suite retain their local
canonical-export, game-image and pinned-toolchain requirements. Public test
success does not establish whole-game equivalence or admit draft compositions
to the production bootstrap. To run all local Python checks with those inputs:

```bat
python -m unittest discover -s scripts -p "test_*.py" -t scripts
```

Source and metadata files use LF in clean checkouts so byte-level source pins
are reproducible; Windows batch files use CRLF. The public setup refreshes two
documentation pins and the normalized JSON manifest pins to their current
checked-in text, without changing original-byte function contracts.

## SonarQube Cloud

[SonarQube Cloud workflow](https://github.com/ctclostio/aeterna-roma/actions/workflows/sonarcloud.yml)
uses the existing organization `ctclostio` and project key
`ctclostio_aeterna-roma`. It analyzes maintained C code and scripts with a real
MSVC/Ninja compilation database from the standalone native build. Generated
decompilation output, game data, and scratch reports are outside the scope.
The scanner waits for the quality gate result; a rejected gate fails analysis.

Account setup (once):

1. In [SonarQube Cloud](https://sonarcloud.io/projects/create), import the GitHub
   repository `ctclostio/aeterna-roma` into organization `ctclostio` as a public
   project. Keep project key `ctclostio_aeterna-roma` and main branch `main`.
2. Select **With GitHub Actions** as the analysis method. Disable automatic
   analysis for this project to avoid conflicting analysis methods.
3. Generate a token under [My Account / Security](https://sonarcloud.io/account/security)
   with permission to analyze this project. Store it as the repository Actions
   secret `SONAR_TOKEN`; do not commit it or paste it into issues or logs.
4. Run the SonarQube Cloud workflow manually or push to `main` and verify the
   analysis at [the project dashboard](https://sonarcloud.io/dashboard?id=ctclostio_aeterna-roma).

Until the token is configured, the workflow emits an explicit setup-pending
warning and does not report that analysis has run. Fork and Dependabot pull
requests run the public tests without access to the Sonar credential.

The actions are pinned to reviewed release commit IDs. Workflow tokens have
read-only repository access, and checkout does not persist Git credentials.
