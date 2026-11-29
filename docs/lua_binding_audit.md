# Lua binding audit: can upstream x64 Lua replace the lifted Lua at its API entries?

Read-only audit of `empire.retail.dll` (x86 PE32, base `0x10000000`) at commit `1fc6895`. It feeds milestone M5 of
the native migration plan ("Lua 5.1.4: upstream x64 build bound at its public API entries, after an audit of whether
engine code reaches into its internals"). No runner, build or `port/recovered_types/` file was changed.

**Verdict: yes.** Engine code reaches Lua only through 70 entry points, all public `lua_*`/`luaL_*` API plus one
Creative Assembly (CA) setter: 9,701 direct call sites in 1,420 engine functions. It makes no calls into Lua
internals and never reaches into Lua structures. Lua code calls nothing in the engine except through function
pointers. The binding still needs real adapter work:

* The image is **not stock 5.1.4**. It is a float-`lua_Number` build of an earlier 5.1 release with CA patches.
* Guest pointers must stay below 4 GiB.
* Guest `lua_CFunction`s must be dispatched from native Lua.
* `longjmp` crosses lifted frames.

These are covered in sections 5, 7 and 8. Statements about upstream Lua are marked *(upstream, not checked against
source)*: no Lua source exists on disk under `X:\decompilation`, `X:\Sandbox`, `C:\Games\CHIM` or `C:\LoreRim`, and
nothing was downloaded.

## 1. Inputs and tools

| Input | Use |
|---|---|
| `X:\decompilation\Total War Rome II\empire.retail.dll` | all code and data evidence (capstone 32-bit decode, pefile) |
| `src_canonical_out/empire.retail.dll/canonical_function_index.tsv`, `port/lifted_live/extra_functions.tsv` | function bodies (93,107 functions) |
| `work/binary_contracts/function_contracts_part{1,2}.tsv` | prior labels (identical to the `work/funcid_*.tsv` labels for all 513 Lua-block rows) |
| `port/recovered_types/lua_*_ops.c` (`/* 0xADDR */` comments) | prior hand-matched names, 153 functions (read only) |
| `port/recovered_types/guest32_layouts.h` | 32-bit Lua layouts, cross-checked against code below |
| `Total War Rome II/data/*.pack` (7 of 36 scanned) | precompiled-chunk check (section 5) |

Outputs:

* `docs/lua_binding_audit.md`: this document.
* `docs/lua_binding_audit_functions.tsv`: 532 rows giving address, size, module, name, confidence and sources.
* `scripts/lift/lua_api_sites.py`: **reusable.** It regenerates the table in section 3, adds per-entry marshalling tags,
  and gates that no engine call targets a non-API Lua function (exit 1). It also lists engine immediates into Lua code
  and Lua references to writable data. It takes 3 s. In a worktree, which has no game binary, pass `--image <path to empire.retail.dll>`.

The one-off analysis scripts (call-graph scan, argument recovery, shape classifier, header-read scan, thread check)
stay in the session scratch folder. They are not part of the repository.

## 2. The Lua code in the image

There are two contiguous blocks, 532 functions and 92,283 bytes in total:

* **core + lauxlib**, `[0x10f43be0, 0x10f54ac0)`: 335 functions (332 canonical + 3 extra), 64,109 bytes.
* **libraries**, `[0x116cfa80, 0x116d703c)`: 197 functions (181 + 16 extra), 28,174 bytes.

How the bounds were fixed:

* At each edge, the neighbouring code has engine callers and engine callees; for example, 0x10cabe80 calls the
  function that starts at 0x10f54ac0.
* Inside the blocks, the only direct callees outside Lua are CRT functions.
* The only writable data any Lua instruction references is `0x11fb5b30`, the CA print hook (section 5).
* No engine instruction holds an immediate or displacement into Lua code (`lua_api_sites.py`: 0).

| Module (approximate run) | Funcs | Bytes | | Module | Funcs | Bytes |
|---|---:|---:|---|---|---:|---:|
| lapi `0x10f43be0` | 65 | 4,457 | | lmem `0x10f4dfc0` | 3 | 284 |
| lauxlib `0x10f44f80` | 34 | 4,182 | | llex `0x10f4e0f0` | 16 | 4,521 |
| CA setter `0x10f460d0` | 1 | 10 | | lparser `0x10f4f540` | 33 | 9,764 |
| lobject `0x10f460e0` | 8 | 1,399 | | lundump `0x10f52000` | 7 | 2,594 |
| lzio `0x10f46720` | 6 | 371 | | lcode `0x10f52a70` | 43 | 7,584 |
| lstate `0x10f468c0` | 8 | 1,084 | | linit `0x116cfa80` | 1 | 59 |
| ldebug `0x10f46d50` | 23 | 3,714 | | lbaselib `0x116cfac0` | 40 | 4,265 |
| ldo `0x10f47d10` | 18 | 3,289 | | ltablib `0x116d0cb0` | 12 | 2,187 |
| lfunc `0x10f48a80` | 10 | 933 | | liolib `0x116d1580` | 31 | 4,462 |
| lgc `0x10f48e60` | 21 | 5,425 | | loslib `0x116d27f0` | 13 | 1,799 |
| lstring `0x10f4a500` | 3 | 894 | | lstrlib `0x116d2f40` | 28 | 6,462 |
| ltable `0x10f4a8a0` | 17 | 3,046 | | lmathlib `0x116d4b10` | 29 | 2,189 |
| ldump `0x10f4b510` | 4 | 1,189 | | ldblib `0x116d54a0` | 18 | 3,242 |
| lvm `0x10f4b9d0` | 12 | 9,170 | | loadlib `0x116d61d0` | 16 | 2,956 |
| ltm `0x10f4dee0` | 3 | 199 | | bit (not stock) `0x116d6de0` | 9 | 553 |

`0x116d1f30` (in liolib's run) is an inlined copy of UCRT `fscanf`, not Lua. Its contract label "fprintf" is wrong.

**Name confidence** in `lua_binding_audit_functions.tsv`:

| Confidence | Count | Basis |
|---|---:|---|
| high | 178 | verified by disassembly in this audit, or named by a `luaL_Reg` string next to the pointer in the image |
| medium | 154 | hand-matched in `port/recovered_types/lua_*_ops.c`, or names from strings and callers here without a body check |
| low | 186 | only the `function_contracts` / `funcid` label, normalised |
| none | 14 | placeholder label or no label (mostly the 19 lifted-only extra functions) |

### Library tables

The `lualibs[]` table at `0x11921f10` lists the openers:

| Library | Opener |
|---|---|
| `""` | `0x116d0ba0` |
| package | `0x116d6af0` |
| table | `0x116d14f0` |
| io | `0x116d24c0` |
| os | `0x116d2e90` |
| string | `0x116d3ea0` |
| math | `0x116d5440` |
| debug | `0x116d6160` |
| **bit** | `0x116d7000` |

The openers register these `luaL_Reg` tables:

| Library | Table address | Entries |
|---|---|---|
| base | `0x119220d0` | 24 (for example print `0x116cfac0`, pcall `0x116d03d0`) |
| coroutine | `0x11922198` | 6 |
| table | `0x11922498` | 9 |
| io functions | `0x11922570` | 11 |
| io FILE* methods | `0x119225d0` | 9 |
| os | `0x11922820` | 11 |
| debug | `0x11922dd0` | 14 |
| package | `0x11922f8c` | loadlib, seeall |
| package globals | `0x11922fa4` | module, require |
| bit | `0x11923210` | cast `0x116d6de0`, bnot, band, bor, bxor, lshift, rshift, arshift |

The bit library also sets `bit.bits` to 32 (float `0x42000000` at `0x116d7018`). Its function names match Reuben
Thomas's bitlib *(upstream, not checked against source)*. It is third-party code, not CA code.

### Version

The image is **5.1 or 5.1.1, not 5.1.4**:

* `lua_ident` at `0x11846a78` reads `$Lua: Lua 5.1 Copyright (C) 1994-2006 Lua.org, PUC-Rio $`. 5.1.4 says 1994-2008
  *(upstream, not checked against source)*.
* `_VERSION` is `"Lua 5.1"` (`0x119223dc`).

The code agrees with a pre-5.1.4 release *(comparisons upstream, not checked against source)*:

* `lua_State` is 0x64 bytes with no `baseCcalls`: `preinit_state` writes dword `0x01000000` at `+0x34`, which sets
  nCcalls/hookmask/allowhook at 0x34/0x36/0x37 (`0x10f46c67`), and `guest32_layouts.h` has the same layout.
* `lua_newstate` allocates `0x148` (= 0x64 + 0xe4) at `0x10f46aeb`.
* `lua_checkstack` (`0x10f43d10`) has no `size > LUAI_MAXCSTACK` guard.
* `lua_resume` (`0x10f488a0`) uses the "cannot resume dead coroutine" / non-suspended two-message form.

The earlier layers call this "Lua 5.1.4". That label is wrong.

## 3. Engine calls into Lua (task 2)

All 70 targets are entries; there are no calls into internals (`lua_api_sites.py` exits 0). No engine call targets
`lua_load`, `lua_yield`, `lua_sethook`, `lua_atpanic`, `lua_gc`, `lua_dump` or any `luaL_Buffer` function.

Pseudo-indices pushed by engine code:

| Index | Value | Sites |
|---|---|---:|
| `LUA_REGISTRYINDEX` | -10000 | 218 |
| `LUA_GLOBALSINDEX` | -10002 | 160 |
| `lua_upvalueindex(1)` | -10003 | 112 |

The marshalling tags are defined in the header of `lua_api_sites.py`:

* `ptr-ret`: returns a pointer the guest dereferences.
* `static`: may return a pointer to a native static string.
* `size_t` / `integer`: width change.
* `float-arg` / `x87-ret`: `lua_Number` passing.
* `varargs`: C varargs read from the guest stack.
* `cfunc`: takes or returns a guest function address.
* `reg-table`: reads a guest `luaL_Reg` array.
* `debug`: reads or writes a guest `lua_Debug`.
* `state`: takes or returns a `lua_State*` the guest keeps.
* `alloc`: takes the guest allocator.
* `raises`: always raises a Lua error.

| Entry | Name | Sites | Functions | Marshalling | Example call sites |
|---|---|---:|---:|---|---|
| `10f44b80` | lua_settable | 1038 | 280 | - | `101c61cf` `101d3bec` |
| `10f44690` | lua_pushstring | 939 | 217 | - | `101d3bd9` `101d3c01` |
| `10f440c0` | lua_gettop | 888 | 767 | - | `100de1c0` `101b9e99` |
| `10f44160` | lua_insert | 677 | 61 | - | `101d3be1` `101d3c09` |
| `10f44500` | lua_pushcclosure | 654 | 197 | cfunc | `101cecc0` `101d3c3e` |
| `10f44bb0` | lua_settop | 576 | 345 | - | `100de1d9` `100de204` |
| `10f45fb0` | luaL_typerror | 455 | 87 | raises | `101bb572` `101bd256` |
| `10f44720` | lua_pushvalue | 447 | 157 | - | `101c61c6` `101d3bce` |
| `10f44ef0` | lua_type | 424 | 247 | - | `100de1ea` `100de21b` |
| `10f45680` | luaL_error | 354 | 354 | raises varargs | `101d8594` `101d85e4` |
| `10f44ec0` | lua_touserdata | 346 | 173 | ptr-ret | `100de1c8` `101bd210` |
| `10f451b0` | luaL_argerror | 333 | 248 | raises | `101b9eae` `101b9f6b` |
| `10f43fe0` | lua_getfield | 296 | 200 | - | `10163e8b` `1016752c` |
| `10f445f0` | lua_pushlightuserdata | 236 | 145 | - | `101c6170` `101c61bd` |
| `10f44900` | lua_remove | 206 | 141 | - | `101c61da` `101ced40` |
| `10f44040` | lua_getmetatable | 145 | 86 | - | `101bd231` `101bd6c8` |
| `10f44780` | lua_rawequal | 143 | 84 | - | `101bd242` `101bd6d9` |
| `10f43df0` | lua_createtable | 136 | 70 | - | `101d3bac` `101d3d58` |
| `10f44ad0` | lua_setmetatable | 135 | 134 | - | `101d3dac` `101d400c` |
| `10f43d10` | lua_checkstack | 123 | 76 | - | `10202460` `102029dc` |
| `10f444e0` | lua_pushboolean | 120 | 108 | - | `101f2574` `101f25f0` |
| `10f44090` | lua_gettable | 106 | 103 | - | `101c6179` `101f78b4` |
| `10f44d70` | lua_tolstring | 95 | 90 | ptr-ret size_t | `101b9ed0` `101b9f82` |
| `10f44350` | lua_newuserdata | 89 | 87 | ptr-ret size_t | `101c619b` `10202468` |
| `10f44cd0` | lua_toboolean | 79 | 67 | - | `101b9f39` `101ba359` |
| `10f44df0` | lua_tonumber | 79 | 43 | x87-ret | `101ba2bb` `101ba3f9` |
| `10f44940` | lua_replace | 73 | 73 | - | `102024a5` `10202a21` |
| `10f445a0` | lua_pushfstring | 71 | 71 | ptr-ret varargs | `100de23c` `1021d8a2` |
| `10f44650` | lua_pushnil | 71 | 71 | - | `101c61ec` `10202958` |
| `10f45bc0` | luaL_newmetatable | 57 | 57 | - | `101d3bbf` `101d3e1f` |
| `10f44a70` | lua_setfield | 46 | 22 | - | `102d78b6` `102d7917` |
| `10f44f10` | lua_typename | 32 | 17 | static | `100de223` `100de22e` |
| `10f44d30` | lua_tointeger | 31 | 21 | integer | `101ba95d` `101baa0a` |
| `10f447f0` | lua_rawgeti | 26 | 6 | - | `107d88e7` `107d8922` |
| `10f44250` | lua_isuserdata | 17 | 17 | - | `100de1b1` `107d8690` |
| `10f43e70` | lua_error | 16 | 16 | raises | `100de243` `107d870b` |
| `10f441b0` | lua_iscfunction | 16 | 8 | - | `101d12b2` `101d12f4` |
| `10f44d00` | lua_tocfunction | 16 | 8 | cfunc | `101d12c0` `101d1302` |
| `10f44460` | lua_pcall | 15 | 11 | - | `101ecf86` `101ecfec` |
| `10f45800` | luaL_getmetafield | 12 | 12 | - | `101f789d` `101f78fd` |
| `10f45ed0` | luaL_register | 11 | 9 | reg-table | `107e79df` `10ca0968` |
| `10f45380` | luaL_checkinteger | 8 | 8 | integer | `101bda7c` `101bdb4c` |
| `10f44670` | lua_pushnumber | 7 | 6 | float-arg | `1090b9da` `112ac07c` |
| `10f441e0` | lua_isnumber | 5 | 3 | - | `101bee70` `10911da3` |
| `10f44890` | lua_rawseti | 5 | 4 | - | `1090bac1` `10c93cf5` |
| `10f453f0` | luaL_checklstring | 5 | 5 | ptr-ret size_t | `101b9f78` `101c1757` |
| `10f45990` | luaL_loadbuffer | 5 | 5 | size_t | `101d7774` `107e8286` |
| `10f43cd0` | lua_call | 4 | 3 | - | `107e7909` `107e7932` |
| `10f443f0` | lua_objlen | 3 | 3 | size_t | `10ca3348` `112adc8d` |
| `10f440d0` | lua_getupvalue | 2 | 1 | static | `112c6dc1` `112c6ef2` |
| `10f443b0` | lua_next | 2 | 1 | - | `1090b75b` `1090b92f` |
| `10f447c0` | lua_rawget | 2 | 2 | - | `11006e7f` `11006fef` |
| `10f459c0` | luaL_loadfile | 2 | 2 | - | `112ae0b9` `112ae183` |
| `10f45ca0` | luaL_optlstring | 2 | 2 | ptr-ret size_t | `112ae082` `112ae0f2` |
| `10f460d0` | print-hook setter (CA addition) | 2 | 2 | cfunc | `10c98756` `10c987a5` |
| `10f46a80` | lua_close | 2 | 1 | state | `112ad35c` `112ad38e` |
| `10f47720` | lua_getlocal | 2 | 1 | debug static | `112be5e2` `112be63d` |
| `10f47770` | lua_getstack | 2 | 1 | debug | `112be5af` `112be949` |
| `10f44220` | lua_isstring | 1 | 1 | - | `112abe62` |
| `10f44310` | lua_newthread | 1 | 1 | state | `112ade53` |
| `10f445d0` | lua_pushinteger | 1 | 1 | integer | `1090b9b8` |
| `10f44610` | lua_pushlstring | 1 | 1 | size_t | `10218e7a` |
| `10f449f0` | lua_setfenv | 1 | 1 | - | `112ade95` |
| `10f45860` | luaL_gsub | 1 | 1 | ptr-ret | `112ae6a0` |
| `10f45e20` | luaL_ref | 1 | 1 | - | `112adee0` |
| `10f45ff0` | luaL_unref | 1 | 1 | - | `112ad31c` |
| `10f46ae0` | lua_newstate | 1 | 1 | state alloc | `112ada49` |
| `10f475e0` | lua_getinfo | 1 | 1 | debug static | `112be659` |
| `10f488a0` | lua_resume | 1 | 1 | - | `112dc18f` |
| `116cfa80` | luaL_openlibs | 1 | 1 | - | `112ada51` |

Names that the earlier labels lacked or got wrong were checked here by disassembly:

* `luaL_typerror` 0x10f45fb0
* `luaL_loadbuffer` 0x10f45990, which builds a `getS` reader (0x10f450a0) for `lua_load` (0x10f442d0)
* `luaL_optlstring` 0x10f45ca0
* `lua_tocfunction` 0x10f44d00
* `lua_iscfunction` 0x10f441b0
* `lua_pushnumber` 0x10f44670
* `lua_pushinteger` 0x10f445d0
* `lua_checkstack` 0x10f43d10
* `lua_rawequal` 0x10f44780
* `lua_isnumber` 0x10f441e0
* `lua_isstring` 0x10f44220
* `lua_touserdata` 0x10f44ec0 (payload at Udata + 0x18)
* `lua_next` 0x10f443b0
* `luaL_unref` 0x10f45ff0
* `lua_replace` 0x10f44940
* `lua_close` 0x10f46a80
* `lua_resume` 0x10f488a0

**Format strings.** All 354 `luaL_error` sites and 70 of the 71 `lua_pushfstring` sites pass a literal format that uses
only `%s`. The one dynamic format is at `0x112dbcdb` in `0x112dbc80`. The engine formats `%p` itself with `sprintf`
(0x10126cd0, for example in `0x1021d870`).

The binding layer uses only the public API:

* `0x112ada40` creates the state: `lua_newstate(0x10102c60, NULL)` at `0x112ada49`, then `luaL_openlibs` at
  `0x112ada51`.
* `0x112addc0` creates threads: it stores the `lua_newthread` result as a 32-bit value at `[edi]` (`0x112ade61`), keeps
  the main state in global `0x12031f0c`, and anchors the thread with `luaL_ref(REGISTRY)`.
* `0x112ad700` is a `lua_pcall` wrapper with message handler `0x112be4c0`.
* `0x112be4c0` builds a traceback from `lua_getstack`, `lua_getlocal` and `lua_getinfo("Slnfu")`.
* `0x1090b980` converts doubles to float before `lua_pushnumber`.

## 4. Direct access to Lua internals from engine code (task 3)

**None found.** The checks:

| Check | Result |
|---|---|
| Engine `call`/`jmp` into a Lua function that is not a public entry | 0 (`lua_api_sites.py`) |
| Engine immediate or displacement pointing into Lua code (address taken) | 0 |
| Engine reference to Lua data: `luaO_nilobject_` `0x11846c28`, `dummynode` `0x11846ee0`, `lua_ident` `0x11846a78`, type-name table | 0 |
| Inlined `lua_gettop` byte pattern (`mov r,[L+8]; sub r,[L+0xc]; sar r,3`) outside Lua | 0. The same pattern finds 3 hits inside Lua (`0x10f43d19`, `0x10f43d93`, `0x10f440c4`), so the probe works |
| Heuristic reads or writes at `lua_State`/`global_State` field offsets on a value that came from an API argument or result | 14 candidates, all false positives on review: vtable or container accesses such as `0x1090b980`, `0x106ba2e0`, `0x1119db30` |
| Reads at a negative displacement (TString, Udata or Table header) from pointers returned by `lua_touserdata`, `lua_newuserdata`, `lua_tolstring`, `luaL_checklstring`, `luaL_optlstring`, `lua_pushfstring`, `lua_newthread` or `lua_typename` | 0 in 347 functions |

The only shared state is the CA print-hook pointer `0x11fb5b30`, which the engine reads directly:

* in `0x112ae750` at `0x112ae755`, which calls the hook unconditionally;
* in `0x112be4c0` at `0x112be58a`, `0x112be792`, `0x112be843` and `0x112be8fa`.

The engine reads the public `lua_Debug` fields at `ar+0x4`, `ar+0xc` and `ar+0x1c`, with `ar` at `[esp+0xe0]`
(`0x112be686`..`0x112be6a4`). It also treats `lua_State*` as an opaque key: `0x112ae010` looks up a table keyed by
`lightuserdata(L)`.

Limit: indirect calls are not followed. An engine function pointer to a Lua internal would show up as an address-taken
immediate or as a data relocation into a Lua block, and none was found.

## 5. Changes from stock Lua (task 4)

| Item | Image | Evidence | Stock (upstream, not checked against source) |
|---|---|---|---|
| `lua_Number` | **float** | `lua_tonumber` `fld dword` at `0x10f44e20`; `lua_tointeger` `cvttss2si` at `0x10f44d5e`; `lua_pushnumber` takes 4 bytes (`0x10f44674`); `lua_pushinteger` `cvtdq2ps` (`0x10f445da`); `luaO_str2d` `fstp dword` (`0x10f4668d`); VM `addss/subss/mulss/divss` from `0x10f4c66b` | double |
| `LUAI_UACNUMBER` | double | `%f` in pushvfstring reads 8 bytes, then `cvtpd2ps` at `0x10f46449` | double |
| arithmetic | `OP_MOD` floors in double (`0x10f4c946`..); `OP_POW` calls `0x1169b981` with float `xmm0/xmm1` (also used by `math.pow` at `0x116d4fbc`) | | `floor`, `pow` on double |
| math library | float libm: `math.sin` calls `0x1169b6ce` (libm_sse2 sinf); `math.sqrt` uses `sqrtss` (`0x116d4f69`); `math.modf` uses double `modf` then `cvtpd2ps` (`0x116d4f08`..) | | double libm |
| `LUA_NUMBER_FMT` | `"%.14g"` (`0x11846f30`, used by `luaV_tostring` via `sprintf` `0x10126cd0` at `0x10f4de98`) | | same |
| `LUA_NUMBER_SCAN` | left at `"%lf"` (`0x1189b080`), passed to fscanf `0x116d1f30` at `0x116d2183` in `g_read` `0x116d2040` | see the latent bug below | `"%lf"` for double |
| `LUAI_MAXCSTACK` | **0x800** (`lua_checkstack`, `cmp eax,0x800` at `0x10f43d26`) | | 8000 in 5.1.4; the value in the earlier release is unknown (TODO) |
| `MINSTRTABSIZE` | **0x800**: `luaS_resize(L, 0x800)` in `f_luaopen` (`0x10f46982`) | | 32 |
| `LUA_IDSIZE` | **255** (`push 0xff` to `luaO_chunkid` at `0x10f46e3e`, `0x10f47479`; `lua_Debug` is 0x128 bytes) | | 60 |
| Other limits | `LUAI_MAXCALLS` 20000 (`0x10f47df8`), `LUAI_MAXCCALLS` 200 / 225 (`0x10f47e45`), `LUAI_MAXVARS` 200, `LUAI_MAXUPVALUES` 60, `LUAI_GCPAUSE` / `LUAI_GCMUL` 200 (`0x10f46ba8`), `LUAI_EXTRASPACE` 0 (`luaE_newthread` pushes 0x64) | | same |
| String hash | stock loop (`0x10f4a509`..`0x10f4a539`) | | same |
| `lua_lock` / `luai_userstate*` | no-ops | | same |
| Errors | `setjmp`/`longjmp`: `luaD_rawrunprotected` calls `_setjmp3` (`0x116bf480`) with `jmp_buf` at `-0x44` (`0x10f48643`); `luaD_throw` calls `longjmp` (`0x116bf467`), else `exit(1)` (`0x1168d37f`) | | longjmp in C builds |
| Panic | the engine never calls `lua_atpanic`, so an unprotected error exits | | same |
| `print` | **patched**: `0x116cfac0` calls the hook `[0x11fb5b30]` with each piece (`"\t"` `0x117e3634`, the value, `"\n"` `0x1173f1f4`; at `0x116cfb21`, `0x116cfb4b`, `0x116cfb81`), else `fputs` to stdout | | `fputs` only |
| Hook setter | **CA addition** `0x10f460d0`: `mov [0x11fb5b30], arg`. Its real name is unknown; the contracts guess `lua_set_print_output_callback`. The engine installs `0x100d6560`, a bare `ret`, at `0x10c98756` and `0x10c987a5` | | none |
| `luaL_register` | 3 arguments with `luaI_openlib` inlined, `nup` 0 (`0x10f45ed0`) | | same |
| Libraries | `bit` added to `lualibs[]` (`0x11921f10`). `LUA_PATH` and `LUA_CPATH` defaults are the stock Windows ones (`.\?.lua;!\lua\?.lua;...`) | | no bit |
| Bytecode header | `luaU_header` (`0x10f52950`) writes `1b 4c 75 61 51 00 01 04 04 04 04 00`: size_t is 4 bytes, lua_Number is 4 bytes and not integral | | the x64 build writes size_t 8 |

**Latent bug.** In `g_read`, `"%lf"` writes 8 bytes at `[esp+0x14]` (`0x116d217e`), which is entry ESP − 4. Only 4 bytes
are reserved there (`sub esp,8` plus 4 pushes), so the upper half overwrites the return address. The read-back is
`movss` (`0x116d2196`). In the image, `io.read("*n")` / `file:read("*n")` corrupt the stack.

**Precompiled chunks.** `data_rome2.pack` holds `ui\coreutils.luac` (13,683 bytes, at offset 481,421,231). Its header
is `1b 4c 75 61 51 00 01 04 04 04 04 00`, the same as `luaU_header`'s. Two things are not established:

* whether the engine loads it: no `coreutils` or `.luac` literal appears in the image;
* whether other packs hold chunks: only 7 of the 36 packs were scanned (boot, data, data_rome2, local_en, invasion,
  divided, blood_rome2), and no other chunk was found in them.

**Memory allocator.** `lua_newstate(0x10102c60, NULL)` is called at `0x112ada49`:

* `0x10102c60` pools the size classes ≤0x10, 0x18, 0x20 and 0x50. The freelists are at `0x11af4050`/`40`/`38`/`48`
  and the chunk heads at `0x11af4054`/`44`/`3c`/`4c`.
* The pool chunks are 0x32004 or 0x31ffc bytes, taken from CRT thunk `0x1168d0c3`.
* Larger blocks go to `0x100fcc80` and are freed through `0x100fcc50`.
* Realloc goes through `0x10125780` and writes a page-tag byte at `0x119f3f68 + (ptr >> 12)` (`0x10102db3`), so it
  assumes 32-bit pointers.
* There is no locking.

## 6. Engine C functions registered in Lua (task 5)

| Mechanism | Sites | Functions |
|---|---:|---|
| `lua_pushcclosure` with an immediate function | 525 of 654 | **473 distinct**. Per site, nupvalues is 0 at 467 sites, 1 at 56 and unresolved at 2 |
| `lua_pushcclosure` with `[esi+0xc]` from a registration vector | 129 | unresolved. Example: `0x106bdbd0` walks a magic-static vector at `0x11e1e794`..`0x11e1e7a0` filled through `0x106bcc50` |
| `luaL_register`, static tables | 7 sites | `0x117a3768` (3 rows), `0x118370f0` (9), `0x1186de18` (7), `0x1186deb0` (3), `0x1187ae70` (20), `0x11896760` (7 debug names, all mapped to stub `0x100dbc00`): 49 rows, 42 distinct functions, 41 not already counted above |
| `luaL_register`, built at run time | 4 sites | tables built in `0x10ca08e0` (2 sites), `0x10cb0e80` (on the stack at `[esp+0x10]`), `0x110563c0` and `0x111971c0` (`[eax+8]`): unresolved |
| `lua_pcall` message handler and `lua_tocfunction` comparisons | - | `0x112be4c0`, compared against at `0x101d12c8` and `0x101d130a` |
| Print hook (a plain C callback, not a `lua_CFunction`) | 2 | `0x100d6560` |

There are at least 514 distinct registered functions (473 + 41). The estimate is **about 954**: those 514 plus 440
engine functions that take the state as their first argument, pass it on to Lua as the first argument, and have their
address taken (an immediate or a data relocation), presumably those registered through vectors. 4 of the candidates are
also called directly by engine code. TODO: resolve the 129 vector sites and the 4 run-time tables by enumerating the
vector fills.

## 7. Pointer width and the call boundary (task 6)

| Issue | Evidence | What the binding needs |
|---|---|---|
| `lua_State*` held by the guest | stored as 32 bits at `0x112ade61`, global `0x12031f0c`, `lightuserdata(L)` keys (`0x112ae010`) | every state and thread below 4 GiB, so all native Lua allocations go to low memory |
| Userdata and string pointers | `lua_touserdata` 346 sites, `lua_newuserdata` 89, `lua_tolstring` 95, `lua_pushfstring` 71, `luaL_gsub` 1 | a low-memory allocator (below). The pointers point into GC objects, so they are low if the heap is |
| Native static strings returned to the guest | `lua_typename` (32 sites); `lua_getupvalue` returns `""` for C functions; `lua_getlocal` returns `"(*temporary)"`; `lua_getinfo` sets `what`/`namewhat` | the adapter returns low copies (one interned copy per static string) |
| Light userdata | `lua_pushlightuserdata` 236 sites | zero-extend; `lua_touserdata` gives the same 32-bit value back. The hash order of pointer keys changes |
| `size_t` | `lua_tolstring` `len*`: NULL at 90 sites, a pointer at 5; `luaL_checklstring` / `luaL_optlstring`: always NULL; `lua_objlen` result; `lua_newuserdata`, `lua_pushlstring` and `luaL_loadbuffer` sizes | the adapter writes 32 bits through guest `len*`, truncates results and zero-extends arguments |
| `lua_Integer` | `lua_tointeger` 31, `luaL_checkinteger` 8, `lua_pushinteger` 1; truncation by `cvttss2si` | define `LUA_INTEGER int` in the native `luaconf.h` so out-of-range conversions behave the same |
| `lua_Number` passing | `lua_pushnumber` takes a 4-byte float on the guest stack (`0x10f44674`); `lua_tonumber` returns in x87 ST(0) (contract return type float10) | the adapter reads the float bits and pushes the result onto the lifted runtime's x87 stack (`meta.py` already classifies fp-return callees) |
| Varargs | `luaL_error` 354 and `lua_pushfstring` 71 sites; all literal formats use only `%s`; one dynamic format at `0x112dbcdb` | the adapter walks the format and reads 4-byte guest arguments (`%s` `%d` `%c` `%p`; `%f` reads 8) |
| `luaL_Reg` | 8-byte guest rows `{u32 name, u32 func}` in `.rdata` | translate to a native array, or push and set each row |
| `lua_Debug` | guest structure of 0x128 bytes on the stack of `0x112be4c0`, with `short_src` at 0x24, `i_ci` at 0x124 and `LUA_IDSIZE` 255 | copy in and out on `lua_getstack`, `lua_getinfo` and `lua_getlocal`, keeping `i_ci` as an opaque native handle |
| Guest `lua_CFunction`s | about 954 functions; `lua_tocfunction` results compared with `0x112be4c0` (`0x101d12c8`) | native Lua stores the guest address in `CClosure.f`, and `luaD_precall` dispatches through `guest_call` when the address belongs to the guest. This needs native Lua code above 4 GiB, or a tag bit. `lua_tocfunction` returns the stored guest address. The same path covers `__gc`/`__index` metamethods run by the native GC, so dispatch must be re-entrant: the runner's `guest_call` already is, per guest thread (`docs/libcurl_binding_audit.md` section 7), but it is `static` in `live_main.c`, so the native tier needs an entry to it |
| Errors crossing lifted frames | `luaL_error`/`typerror`/`argerror`/`lua_error`: 1,158 engine sites; a native `longjmp` from them skips lifted frames | `luaD_rawrunprotected` (or the dispatch trampoline) saves and restores guest ESP, registers and runner nesting. See the SEH note below |
| SEH between `setjmp` and `longjmp` | only 128 image functions touch `fs:[0]`; none of the 1,420 engine Lua callers do; of those 128, only `entry_point` `0x100edd70` reaches Lua by direct calls | skipping guest frames is faithful: there is nothing to unwind. Whether MSVC x64 `longjmp` runs `__finally`/destructors in native frames is upstream CRT behaviour, not checked (TODO test) |
| Allocator | guest `0x10102c60` assumes pointers below 4 GiB (page tag at `0x10102db3`) | **A:** native Lua calls the guest allocator through `guest_call`. It stays low, but there is one guest call per allocation and the 64-bit object sizes change the pool use. **B:** a native arena below 4 GiB. Either way the engine heap no longer matches the original in `compare_orig.py` (it needs a new axis, not a relabelled one) |
| Print hook | the engine reads and calls `[0x11fb5b30]` itself (`0x112ae755`) | native `print` reads the guest global and calls the hook through `guest_call` with low strings (it can reuse the guest's own `0x117e3634` and `0x1173f1f4`). The setter `0x10f460d0` can stay lifted |
| Libraries using the host CRT | native `io`/`os` call the host CRT | these calls bypass the guest import records that `compare_orig.py` sees |
| Threads | only 4 start routines are visible as immediates near `CreateThread` / `_beginthreadex` (`0x11637800`, `0x11649160`, `0x1167c9e0`, `0x1169b4e1`), and none reaches Lua by direct calls; the other spawners (`0x100fcb80`, `0x10f24970`, `0x11678220`) pass their routine indirectly | TODO: establish whether Lua is used off the main thread. There is no `lua_lock` |

## 8. Verdict, adapters, blockers, order of work (task 7)

**Verdict.** Upstream x64 Lua 5.1 can replace the lifted core and standard libraries at the 70 entries:

* There are no calls into internals, no structure reach-ins, no address-taken internals and no SEH frames in between
  (sections 3, 4 and 7).
* `lua_State`, `global_State`, `TValue` and `Udata` never need the guest layout. Only `lua_Debug` and `luaL_Reg` cross
  the boundary.

**Required native configuration** (each item tied to section 5):

1. Lua release: the 5.1 / 5.1.1 sources that match `lua_ident`, or 5.1.4 with the differences listed. 5.1.4 gives a
   different `lua_State` and different checks; behaviour may differ from the image (TODO, below).
2. `luaconf.h`:
   * `LUA_NUMBER float`, `LUAI_UACNUMBER double`, `LUA_NUMBER_FMT "%.14g"`;
   * `LUA_INTEGER int`;
   * `LUA_IDSIZE 255`, `LUAI_MAXCSTACK 0x800`, `MINSTRTABSIZE 0x800`;
   * a decision on `LUA_NUMBER_SCAN`: `"%f"` is correct; `"%lf"` would reproduce the stack overwrite, which cannot be
     matched meaningfully on x64.
3. Float numerics: `luai_numpow` as float pow; `math.*` libm calls with the same float/double split as the image.
   The M4 gate requires bit-exact float results, and x64 UCRT `sinf`/`powf` may differ from the x86 libm_sse2 versions
   (TODO).
4. Patches: `print` calls the hook; the `bit` library (upstream bitlib built native, or the lifted copy left in place,
   never hand-rewritten); bytecode loading of 4-byte `size_t` headers if `.luac` chunks are loaded.

**Adapters** (generated per entry from the tags in `lua_api_sites.py`). The function contracts cannot drive
`build_native.py` alone: 492 of the 513 Lua contracts have an unknown calling convention. All engine-used entries are
cdecl (the callers clean up with `add esp`). The adapters cover:

* argument widening and size_t;
* float in and x87 out;
* low copies of static strings;
* varargs;
* `luaL_Reg` and `lua_Debug` translation;
* guest `lua_CFunction` dispatch and `lua_tocfunction`;
* the `longjmp` boundary;
* the allocator.

**Blockers.**

1. Low-memory allocation for every object the guest can see (option A or B).
2. An entry to the runner's `guest_call` from the native tier: GC metamethods and nested `pcall` run guest C
   functions inside native Lua. `guest_call` is already re-entrant and per guest thread
   (`docs/libcurl_binding_audit.md` section 7); it is `static` in `live_main.c`.
3. The error boundary: guest state restored when a native `longjmp` (or C++ throw) skips lifted frames.
4. The exact upstream release and float numerics, without which the M4 gate fails.
5. Unresolved registrations (129 sites, 4 tables) only matter for coverage tests, not for correctness: the dispatch is
   generic.

**Order of work.**

1. Fix the release: build candidate upstream sources for x86 with float `luaconf` and byte-compare against the two
   blocks. This also settles C vs C++ compilation (the float overloads of `sin`/`pow` point that way) and the
   `LUAI_MAXCSTACK` value.
2. Native x64 Lua with the configuration above, plus the `luaD_precall` guest dispatch and `lua_tocfunction`.
3. The generated adapters for the 70 entries, with a trial per tag class under `verify_native.py`.
4. Error-boundary tests: a guest C function calling `luaL_error` under `lua_pcall`, and a coroutine `lua_resume` at
   `0x112dc18f`.
5. The allocator choice, and the new `compare_orig.py` axis for the Lua heap.
6. A full start-up run to the prologue battle, comparing the order of calls into script C functions against the
   lifted Lua.

## 9. Open items

* **TODO:** the exact upstream release (5.1 or 5.1.1); the stock `LUAI_MAXCSTACK` and `MINSTRTABSIZE` of that release.
* **TODO:** C or C++ compilation of the Lua sources; float libm bit-exactness on x64.
* **TODO:** whether `ui\coreutils.luac` is loaded, and a scan of the other 29 packs for `\x1bLuaQ` chunks.
* **TODO:** the 129 `lua_pushcclosure` vector sites and the 4 run-time `luaL_register` tables.
* **TODO:** threads that may call Lua; the MSVC x64 `longjmp` unwinding semantics across native frames.
* **TODO:** pairs order. Iteration over pointer-keyed tables (light userdata, tables) will differ from the original
  because addresses differ, and GC timing differs, so script-visible order can diverge from the original traces.
* The 14 functions without a name in `lua_binding_audit_functions.tsv`. They do not affect the binding.
