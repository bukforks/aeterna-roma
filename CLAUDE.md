# Claude Code Project Guardrails (`X:\decompilation`)

These rules are mandatory for every session unless the user explicitly overrides them in the current prompt.

## 1. Hard Freeze on `port/recovered_types/` Layers
- **DO NOT** create new layers, partitions, or handwritten C17 bump-arena models in `port/recovered_types/`.
- **DO NOT** extend `port/recovered_types/contracts.json`, `verification.json`, or add new `*_ops.{c,h}` / `test_*_ops.c` files unless the user explicitly asks for a specific function address or file.

## 2. Never Hand-Decompile Third-Party or Standard Libraries
- **FORBIDDEN targets for manual reconstruction:**
  - MSVC CRT (`stdio`, `strtod`, `sprintf`, `malloc`, `setjmp`, etc.)
  - Win32 APIs / OpenSSL thunks
  - **libcurl**
  - **Lua 5.1** core (VM, GC, parser, auxlib, stdlib; the image's build of Lua 5.1, not stock 5.1.4: `docs/lua_binding_audit.md`)
  - **FaceFX SDK** boilerplate (`FxName`, `FxAllocate`, `FxLog`, `FxClass`, `FxAnim*` accessors)
- On x64, link native/upstream libraries or use minimal explicit stubs. Only hand-reconstruct **Creative Assembly's own engine code** and thin integration glue.

## 3. No Metric-Chasing
- **DO NOT** select work to inflate dashboard numbers (`contracts.json` counts, CTest counts, "sealed partitions", or DLL export counts — 519 of 522 exports are FaceFX and libcurl, not core engine startup or gameplay).
- Every task must measurably advance a **real, linkable, runnable x64 binary**.

## 4. Required Engineering Direction
- Prioritize wiring the **automated lifted tier** (`scripts/lift/`, `port/lifted_runtime/`) into an executable x64 runtime.
- Focus on shimming external/middleware imports to native x64 implementations and driving real execution from `entry_point` (`0x100EDD70`) toward an actual engine loop.

## 5. Pre-Flight Git Check
- Before designing or writing any code, run `git status` and check `origin/main` (`git fetch` / `git log HEAD..origin/main`) so you never duplicate work that has already been merged upstream.

## 6. Zero Fabrication
- **NEVER** invent struct layouts, field names, globals, string literals, or synthetic test expectations that are not directly backed by `empire.retail.dll` bytes/disassembly.
- If a detail is unknown or out of scope, leave an explicit stub/TODO and report it instead of guessing.
