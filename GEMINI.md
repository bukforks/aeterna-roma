# Antigravity Project Instructions: Total War Rome II Decompilation

## Project Overview
This repository (`X:\decompilation`) is a long-horizon project to decompile and reconstruct Total War: Rome II (specifically `empire.retail.dll` - 28 MB x86 PE32) into a native, modern 64-bit C/C++ codebase.

## Project Guardrails
The same six rules as `CLAUDE.md`. They are mandatory for every session unless the user explicitly overrides them in the current prompt, and they take precedence over the guidelines below.

1. **Hard freeze on `port/recovered_types/` layers.**
   - **DO NOT** create new layers, partitions, or handwritten C17 bump-arena models in `port/recovered_types/`.
   - **DO NOT** extend `port/recovered_types/contracts.json`, `verification.json`, or add new `*_ops.{c,h}` / `test_*_ops.c` files unless the user explicitly asks for a specific function address or file.
2. **Never hand-decompile third-party or standard libraries.**
   - Forbidden targets for manual reconstruction: MSVC CRT (`stdio`, `strtod`, `sprintf`, `malloc`, `setjmp`, etc.); Win32 APIs / OpenSSL thunks; **libcurl**; the **Lua 5.1** core (VM, GC, parser, auxlib, stdlib; the image's build of Lua 5.1, not stock 5.1.4: `docs/lua_binding_audit.md`); **FaceFX SDK** boilerplate (`FxName`, `FxAllocate`, `FxLog`, `FxClass`, `FxAnim*` accessors).
   - On x64, link native/upstream libraries or use minimal explicit stubs. Only hand-reconstruct **Creative Assembly's own engine code** and thin integration glue.
3. **No metric-chasing.**
   - **DO NOT** select work to inflate dashboard numbers (`contracts.json` counts, CTest counts, "sealed partitions", or DLL export counts: 519 of 522 exports are FaceFX and libcurl, not core engine startup or gameplay).
   - Every task must measurably advance a **real, linkable, runnable x64 binary**.
4. **Required engineering direction.**
   - Prioritize wiring the **automated lifted tier** (`scripts/lift/`, `port/lifted_runtime/`) into an executable x64 runtime.
   - Focus on shimming external/middleware imports to native x64 implementations and driving real execution from `entry_point` (`0x100EDD70`) toward an actual engine loop.
5. **Pre-flight git check.**
   - Before designing or writing any code, run `git status` and check `origin/main` (`git fetch` / `git log HEAD..origin/main`) so you never duplicate work that has already been merged upstream.
6. **Zero fabrication** (beyond Evidence-First Reconstruction below).
   - **NEVER** invent struct layouts, field names, globals, string literals, or synthetic test expectations that are not directly backed by `empire.retail.dll` bytes/disassembly.
   - If a detail is unknown or out of scope, leave an explicit stub/TODO and report it instead of guessing.

## Approved Tools & Command Execution Allowlist
The agent is authorized and encouraged to execute the following toolchains without interactive interruptions:

### 1. Reverse Engineering & Decompilation (REA & Ghidra)
- `rea <command>`: REA CLI (v6.4.0) configured with the `ghidra` provider.
- `npx -y rea-agents@latest <command>`: Fallback REA invocation.
- `java`: Eclipse Adoptium OpenJDK 25 (`C:\Program Files\Eclipse Adoptium\jdk-25.0.4.101-hotspot`).
- `analyzeHeadless.bat`: Ghidra 12.1.3 headless batch runner in `ghidra_12.1.3_PUBLIC\support`.
- Python scripts in `scripts/` and `work/` for metadata parsing and function classification.

### 2. Compilation, Build & Test
- `cmake` and `ninja`: x64 build configuration and test harnesses.
- `cl.exe`, `link.exe`, `dumpbin.exe`: MSVC Hostx64/x64 compiler toolset.
- `ctest`: Automated unit and ABI regression testing.

### 3. File System & Automation
- PowerShell (`pwsh` / `powershell`): File search, string extraction, data pipelines.
- `git`: Version control and patch tracking.

## Reverse Engineering Guidelines with REA
1. **Evidence-First Reconstruction**:
   - Always verify assumptions using REA evidence (`rea decompile`, `rea function`, `rea xrefs`, `rea inspect-native-api`, `rea trace-native-values`).
   - Every semantic claim about binary behavior must link back to recovered addresses, string anchors, or call xrefs.
2. **x86 to x64 Porting Rules**:
   - Normalize x86 `__thiscall` (ECX as this) to standard x64 calling convention (`RCX`).
   - Abstract 32-bit pointer arithmetic and serialized struct layouts cleanly.
   - Validate against the 522-export contract in `docs/x64_export_contract.md`.
3. **Strict Syntax & Compile Gate**:
   - All ported routines must compile cleanly under the strict x64 syntax gate before integration into core modules.
