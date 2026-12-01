# libcurl binding audit: can upstream x64 libcurl replace the lifted libcurl at its API entries?

This is a read-only audit of `empire.retail.dll` (x86 PE32, base `0x10000000`, TimeDateStamp `0x6480e696`) at commit
`6f31941`. It is the libcurl counterpart of `docs/lua_binding_audit.md`, for the README's native-migration item
"upstream x64 libcurl and Lua bound at their API entries". No runner, lifter, build or `port/recovered_types/` file
was changed.

The tool is `scripts/lift/curl_api_sites.py`, tested by `scripts/test_curl_api_sites.py`. Its inventory of the
libcurl block is `docs/libcurl_binding_audit_functions.tsv`.

**Verdict: yes, with adapters.** The image's libcurl is 7.27.0, linked statically as one block of 638 functions.
Engine code reaches it only through 17 of its 56 exported `curl_*` entries: 55 direct call sites in 10 engine
functions.

What the engine does not do:

* call libcurl internals;
* hold the address of any libcurl function or of libcurl's writable data (it does share pooled read-only string
  literals with libcurl, which stay valid in the guest image; section 4);
* dereference a `CURL*`, `CURLM*`, `curl_slist*` or `curl_httppost*` in the 10 functions that call libcurl. The check
  follows each returned value through registers and stack slots of the calling function, not through object fields
  or into other functions (section 4).

The only libcurl structure the engine reads is the public `CURLMsg`, at `+4`, in three places. libcurl calls into the
engine through one function pointer, the `CURLOPT_WRITEFUNCTION` callback `0x10f7bee0`.

The adapter work:

* 32-bit guest slots hold handles, slists and form posts. They need an opaque 32-bit handle table, or native
  allocation below 4 GiB (section 7).
* `curl_easy_setopt` varargs are marshalled by option class. The engine uses 17 options: 16 `long` or
  `objectpoint`, and one function.
* One write-callback trampoline into `guest_call`. It runs inside `curl_multi_perform`, on the engine's curl worker
  thread.
* A 12-byte guest copy of `CURLMsg`.
* The `curl_formadd` varargs and its two out-pointers.
* The image's lazy global init and its single `curl_global_cleanup`.
* A network policy. The lifted runner is offline today; native libcurl would post telemetry to
  `https://garry.sgaas.net/event` (section 7).

Statements about upstream libcurl are marked *(upstream, not checked against source)*. No libcurl source or build
exists under `X:\decompilation` or this worktree: a search for `curl.h`, `ssluse.c`, `libcurl*.dll` and `libcurl*.lib`
found none. Nothing was downloaded.

## 1. Inputs and tools

| Input | Use |
|---|---|
| `X:\decompilation\Total War Rome II\empire.retail.dll` | all code and data evidence (capstone 32-bit decode; PE headers, exports, imports and relocations parsed in Python) |
| `work/binary_contracts/function_contracts_part{1,2}.tsv`, `port/lifted_live/extra_functions.tsv` | function bodies, callee pop bytes, prior labels (labels are names only, never evidence) |
| `port/recovered_types/curl_*_ops.c` (`/* 0xADDR */` comments) | prior hand-matched names (read only) |
| `Total War Rome II/libeay32.dll`, `ssleay32.dll` (read only) | names of the OpenSSL ordinals the image imports; their version string |
| `C:\Windows\SysWOW64\ws2_32.dll`, `wldap32.dll` (read only) | names of the WS2_32 and WLDAP32 ordinals |
| main checkout `generated/lifted/live/last_run.txt` (2026-11-28 12:10, read only) | import counts of a recorded lifted start-up run (section 7) |

`python scripts/lift/curl_api_sites.py` prints the report the sections below quote. It takes about 10 s and needs
capstone. Options:

* `--tsv F` writes the per-entry table;
* `--functions-tsv F` writes the block inventory;
* `--image PATH` reads the binary from elsewhere.

It exits 1 in any of these cases:

* an engine call targets a block function that is not an export;
* engine code or engine data holds an address of libcurl code or libcurl writable data, outside the handler records;
* the engine passes an option the image's `Curl_setopt` does not handle, or whose case cannot be traced;
* a path from a libcurl result ends at an indirect jump, or runs out of the state limit, with the value still held.

How it works:

* It finds engine call sites by decoding every engine function's direct `call`/`jmp` targets.
* It recovers pushed arguments with a backward walk over each path into the call. The walk skips over `add esp`
  cleanups, callee pop bytes and `pop` instructions, and resolves registers along each path.
* It follows each `curl_easy_setopt` option through `Curl_setopt`'s compare chains, byte index tables and jump tables
  to its case. It then reads that case's argument dwords and callees.
* It follows the value each pointer-returning entry gives back (`held_uses`) forward along every path of the calling
  function: through register copies, and through esp-relative stack slots, with esp tracked through pushes, pops,
  `add`/`sub esp` and the callee pop bytes of direct calls. Stack slots are dropped after a call whose pop bytes are
  not known. A `CURLMsg*` read at `+4` yields the easy handle, which is followed too.

The test runs the decoder on byte excerpts copied from the image (the `Curl_setopt` dispatch, five case bodies, a
telemetry call sequence and the whole curl worker loop `0x10fb8dc0`). Where the image is present, it also checks the gates and the committed inventory. Indirect
engine calls are not followed. They cannot reach libcurl, because no engine code or data holds a libcurl code address
(section 4).

## 2. The libcurl code in the image

**Bounds.** libcurl is one contiguous run, `[0x10f10310, 0x10f42d20)`: 638 functions, 214,860 bytes. Of these, 515
have `function_contracts` rows and 123 come from `extra_functions.tsv`. The neighbours on each side:

* FaceFX code sits below the run: `0x10f10230`, called from FaceFX `0x10f0afb0`.
* At its top, engine code starts: `0x10f42d20`, called by engine `0x100a3460`.

Every direct callee outside the run is one of these (69 callees, listed by the report):

* CRT (the CRT range, plus `crt_sprintf` `0x10126cd0` and `sscanf` `0x10cbb440`);
* zlib (`0x115ca990`..`0x115cc2a0`);
* an import thunk;
* a linker-folded trivial body: `0x100d6560` `c3`, `0x100dbc00` `33c0c3`, `0x100e8140` `b804000000c3`,
  `0x1098e240` `8b442404c3`, `0x1169e64d` `b8dc349111c3`.

None of them is engine logic.

**Exports.** The export table has 522 names. 56 are `curl_*`, all inside the block:

* easy: `cleanup duphandle escape getinfo init pause perform recv reset send setopt strerror unescape`;
* `escape unescape free getdate getenv strequal strnequal`;
* forms: `formadd formfree formget`;
* global: `global_init global_init_mem global_cleanup`;
* printf: `maprintf mfprintf mprintf msnprintf msprintf mvaprintf mvfprintf mvprintf mvsnprintf mvsprintf`;
* multi: `add_handle assign cleanup fdset info_read init perform remove_handle setopt socket socket_action
  socket_all strerror timeout`;
* share: `cleanup init setopt strerror`;
* slist: `append free_all`.

`curl_version` and `curl_version_info` are not exported.

**Version: 7.27.0.** The only version string is DICT's client banner, `CLIENT libcurl 7.27.0\r\n`, in three
places:

| VA | File offset | String |
|---|---|---|
| `0x11844a34` | `0x1843434` | `CLIENT libcurl 7.27.0\r\nMATCH %s %s %s\r\nQUIT\r\n` |
| `0x11844a9c` | `0x184349c` | `CLIENT libcurl 7.27.0\r\nDEFINE %s %s\r\nQUIT\r\n` |
| `0x11844ac8` | `0x18434c8` | `CLIENT libcurl 7.27.0\r\n%s\r\nQUIT\r\n` |

The source path `s:\branches\rome2\curator\third_party\curl\lib\ssluse.c` at `0x11842a20` (pushed at `0x10f2fdc0`)
shows that the library was built from a copy under CA's `third_party` tree.

**Protocols.** The protocol table is at `0x1183f4a0` (`url.c`'s `protocols[]` *(upstream)*). It holds
NULL-terminated pointers to 17-dword handler records, each with a scheme, 13 function pointers, a default port, a
protocol and flags:

> HTTP 80, HTTPS 443, FTP 21, FTPS 990, TELNET 23, DICT 2628, LDAP 389, FILE 0, TFTP 69, IMAP 143, IMAPS 993,
> POP3 110, POP3S 995, SMTP 25, SMTPS 465, RTSP 554, GOPHER 70.

Eight more handler records carry protocol `0x1`: POP3, POP3S, SMTP, SMTPS, IMAP, IMAPS, FTP and FTPS, at
`0x11841598`..`0x118437d8`. These are the HTTP-proxy variants *(upstream)*. There is no SCP or SFTP record (no
libssh2) and no LDAPS record.

**Build features**, from strings in libcurl's `.rdata` (file offsets `0x183c000`..`0x1846000`) and from imports:

| Feature | Evidence |
|---|---|
| TLS | OpenSSL, imported by ordinal. libcurl code calls 66 of the image's 71 `LIBEAY32.dll` ordinals (the other 5 are BIO ordinals only engine function `0x10f95930` calls, section 4) and all 41 of its `SSLEAY32.dll` ordinals; `ssluse.c` path above; `OpenSSL was built without SSLv2 support` (file `0x1841680`) |
| OpenSSL version | the DLLs next to the image: `OpenSSL 0.9.8k 25 Mar 2009` (`libeay32.dll` file `0xa1738`, `ssleay32.dll` file `0x24992`) |
| zlib | 1.2.3, static and **shared with the engine**: `inflate 1.2.3 Copyright 1995-2005 Mark Adler` (file `0x18ec521`), `deflate 1.2.3 ...` (file `0x18e8f21`). `Curl_unencode_deflate_write` `0x10f2b5e0` calls `inflateInit_(z, "1.2.3", 0x38)` (`0x10f2b615`); `Curl_unencode_gzip_write` `0x10f2b690` compares `zlibVersion()` with `"1.2.0.4"` (`0x10f2b6cf`). The engine itself calls zlib (`0x100f73c0` from `0x10f95930`) |
| Resolver | threaded: `init_resolve_thread` `0x10f12cc0` starts `getaddrinfo_thread` `0x10f12c40` through `Curl_thread_create` `0x10f24970` (`_beginthreadex` at `0x10f24980`); `Curl_getaddrinfo_ex` `0x10f21530` is the only user of the `getaddrinfo`/`freeaddrinfo` imports (`0x10f21550`, `0x10f2163d`); no c-ares string |
| LDAP | Win32 LDAP: all 16 of the image's `WLDAP32.dll` ordinals (`ldap_init`, `ldap_search_s`, ...). 14 are called through `call [slot]`; `0x10f3a250` loads `#211 ldap_set_option` (`0x10f3a362`) and `#60 ldap_simple_bind_s` (`0x10f3a3f0`) into a register and calls that |
| Auth | Basic, Digest and NTLM strings; NTLM through LIBEAY32 `MD4_*` and `DES_*`. No `Negotiate` string in libcurl's `.rdata`, and no SSPI DLL name |
| Other | cookies (`# Netscape HTTP Cookie File` at file `0x183d5d8`); SOCKS4/5 (`socks5h`, `socks4a` at file `0x183e24c`..); `Invalid IPv6 address format` (file `0x183e1dc`); no IDN (`idn` absent) |

The rest of libcurl's imports:

* KERNEL32 (21 of the image's 180): critical sections, waits, `Sleep`/`SleepEx`, pipe and console probes, and
  `LoadLibraryA`/`GetProcAddress`/`FreeLibrary`. The TELNET handler's third entry `0x10f36de0` (record `0x11844af0`)
  loads `WS2_32.DLL` (`0x10f36ef7`) and looks up `WSACreateEvent`, `WSACloseEvent`, `WSAEventSelect` and
  `WSAEnumNetworkEvents` (`0x10f36f35`..`0x10f36f9c`);
* WS2_32 (26 of the image's 31).

The counts include imports loaded into a register and called through it (`mov reg, [slot]`).

The report lists every name.

**Allocator hooks.** The five hooks at `0x119750cc` `Curl_cmalloc`, `0x119750d0` `Curl_cfree`, `0x119750d4`
`Curl_crealloc`, `0x119750d8` `Curl_cstrdup` and `0x119750dc` `Curl_ccalloc` hold CRT routines in the file:
`0x1168d0c3`, `0x1168d0a8`, `0x1169d9a2`, `0x116b204d` (`strdup`) and `0x1169d9ad`. `curl_global_init` stores the same
values again (`0x10f10a08`..`0x10f10a30`). Only `curl_global_init_mem` replaces them (`0x10f10b01`..`0x10f10b19`),
and the engine never calls it. Engine-visible libcurl objects therefore come from the guest CRT heap today.

**Name confidence** (`docs/libcurl_binding_audit_functions.tsv`, columns address, bytes, name, confidence,
engine_sites, sources):

| Confidence | Source of the name | Functions | Bytes |
|---|---|---|---|
| high | export table, or verified here by disassembly (14 internals: `Curl_setopt`, `Curl_setstropt`, `Curl_getinfo`, `Curl_open`, `Curl_init_userdefined`, `Curl_client_write`, `multi_runsingle`, the thread, resolver and form builders, the two zlib writers) | 70 | 25,163 |
| medium | `port/recovered_types/curl_*_ops.c` model names | 64 | 11,045 |
| low | a `curl_`/`curlx_` `function_contracts` label | 334 | 74,931 |
| none | no name | 170 | 103,721 |

The names matter only for reading. The binding touches nothing below the 17 entries.

## 3. Engine calls into libcurl

There are 55 direct call sites in 10 engine functions. All of them target exports, and all 17 entries are cdecl:
the caller cleans up, for example `add esp, 8` at `0x10fb8e17` and `0x10f6fab5`.

| Entry | Name | Sites | Functions | Tag | Example sites |
|---|---|---|---|---|---|
| `0x10f10960` | `curl_easy_setopt` | 25 | 7 | setopt | `100d5dd9 100d61d7 100d6b9d` |
| `0x10f10360` | `curl_easy_cleanup` | 4 | 3 | | `100d5de5 100d61e3 10f67582` |
| `0x10f10c90` | `curl_slist_free_all` | 4 | 3 | slist | `10f67598 10f67671 10fa7839` |
| `0x10f10c20` | `curl_slist_append` | 3 | 3 | slist | `100d5dcd 100d61cb 10f6f968` |
| `0x10f105a0` | `curl_easy_init` | 2 | 2 | handle lazy-init | `100d6b8a 10f6f7e9` |
| `0x10f10710` | `curl_easy_perform` | 2 | 2 | blocking calls-out | `100d5ddf 100d61dd` |
| `0x10f10820` | `curl_easy_reset` | 2 | 2 | | `10fa781e 10fb1be5` |
| `0x10f22a40` | `curl_multi_info_read` | 2 | 1 | msg int-out | `10fb8e52 10fb9030` |
| `0x10f22b60` | `curl_multi_perform` | 2 | 1 | int-out calls-out | `10fb8e12 10fb8e28` |
| `0x10f22cc0` | `curl_multi_remove_handle` | 2 | 2 | | `10f6756e 10fb9020` |
| `0x10f10580` | `curl_easy_getinfo` | 1 | 1 | info-out | `10fb8e85` |
| `0x10f10990` | `curl_global_cleanup` | 1 | 1 | global | `100d61eb` |
| `0x10f22560` | `curl_multi_add_handle` | 1 | 1 | | `10f6faab` |
| `0x10f227a0` | `curl_multi_cleanup` | 1 | 1 | | `10f67713` |
| `0x10f22aa0` | `curl_multi_init` | 1 | 1 | handle | `10f5e9af` |
| `0x10f403f0` | `curl_formadd` | 1 | 1 | form | `10f6f9d9` |
| `0x10f40410` | `curl_formfree` | 1 | 1 | | `10fa76b0` |

The tags (`TAGS` in the script) mean:

* **handle**: returns a handle the guest keeps in a 32-bit slot;
* **lazy-init**: runs `curl_global_init(3)` when the init count is 0;
* **global**: process-wide state;
* **setopt** and **form**: typed varargs;
* **info-out** and **int-out**: write through a guest pointer;
* **msg**: returns a `CURLMsg*`;
* **calls-out**: libcurl calls guest code from inside the call;
* **blocking**: a whole transfer in one call.

The ten engine functions, with labels from `function_contracts`:

| Function | Label | Role, from its calls |
|---|---|---|
| `0x100d6ac0` | `telemetry_curl_handle_create` | `curl_easy_init` (`0x100d6b8a`); then URL `[0x11933184]` → `0x1173d278` `https://garry.sgaas.net/event`, POSTFIELDS, SSL_VERIFYPEER 1, SSL_VERIFYHOST 2, CAINFO. No write callback |
| `0x100d5150` | `telemetry_session_open_upload` | called by start-up handler `0x100e92c0` (`0x100e9322`): handle from `0x100d6ac0`; `curl_slist_append(NULL, [0x119331a0] → "Content-Type: application/json")`; HTTPHEADER; `curl_easy_perform`; cleanup (`0x100d5dcd`..`0x100d5de5`) |
| `0x100d5f80` | `net_telemetry_session_close_post` | called by `0x100e18c0`: the same sequence (`0x100d61cb`..`0x100d61e3`), then the engine's only `curl_global_cleanup` (`0x100d61eb`) |
| `0x10f5e7f0` | `net_curl_multi_worker_ctor_10f5e7f0` | calls `win32_event_ctor` and `win32_semaphore_ctor` (labels), `curl_multi_init` (`0x10f5e9af`), then passes `0x10f7bed0` to `0x10114420` (`os_thread_spawn_and_wait_init`), whose body calls `0x10fb8dc0` |
| `0x10fb8dc0` | `net_curl_multi_worker_thread_10fb8dc0` | worker loop under `EnterCriticalSection(obj+0x58)` (`0x10fb8df9`): `curl_multi_perform` (repeated while it returns -1), `curl_multi_info_read`, `curl_easy_getinfo(msg->easy, 0x200002, &code)`, `curl_multi_remove_handle` |
| `0x10f6f790` | `facefx_curl_easy_setopt` (vtable slot `0x11849d9c`) | builds a request: `curl_easy_init` (`0x10f6f7e9`), POST, HTTPHEADER (slist of `0x1173d298` `Content-Type: application/json`), CUSTOMREQUEST `0x11741410` `DELETE` or `0x11841d34` `PUT`, HTTPGET, `curl_formadd` (CURLFORM_COPYNAME `0x1183f754` `file`, CURLFORM_FILE), HTTPPOST, USERNAME, PASSWORD; calls `0x10f8ee00` and `0x10fb1be0`. Then `curl_multi_add_handle` under the same critical section (`0x10f6fa48`..`0x10f6fabf`), and `ReleaseSemaphore` (`0x10f6facb`) |
| `0x10f8ee00` | `net_curl_setup_ssl_cacert_and_request_op` | CAINFO from the module path (`win32_get_module_path_wide`, `ca_string_rfind`, `ca_string_substr`) + `0x1173e154` `\cacert.pem`; SSL_VERIFYPEER 1, SSL_VERIFYHOST 2, ERRORBUFFER `[edi+0x10]`, URL, WRITEFUNCTION `0x10f7bee0`, WRITEDATA, POSTFIELDSIZE, COPYPOSTFIELDS |
| `0x10fb1be0` | `net_http_client_reset_request_10fb1be0` | `curl_easy_reset` (`0x10fb1be5`), HTTPGET 1, `curl_slist_free_all` (`0x10fb1c00`) |
| `0x10fa75b0` | `facefx_curl_formfree` (vtable slot `0x11849da8`) | `curl_formfree` (`0x10fa76b0`), `curl_easy_reset`, HTTPGET 1, `curl_slist_free_all` |
| `0x10f674c0` | `obj_ctor_11849d98` (from scalar deleting dtor `0x10f6bca0`) | teardown: `curl_multi_remove_handle`, `curl_easy_cleanup` ×2, `curl_slist_free_all` ×2, `curl_multi_cleanup` (`0x10f6756e`..`0x10f67713`) |

The `facefx_` labels are misnomers in the prior labelling. The code is HTTP client code.

The script prints the recovered arguments per call path. A few of them:

* every `curl_slist_append` passes NULL as the list, so each list has one node;
* the `curl_formadd` call at `0x10f6f9d9` is
  `(&post [esp+0x28], &last [esp+0x4c], 1, "file", 10, <string>, 0x11)`;
* string arguments often come from `0x10101a40` (`8b4108c3`, `mov eax, [ecx+8]; ret`) or `0x101028f0` (`8b01c3`), folded
  one-instruction accessors.

## 4. Direct access to libcurl internals from engine code

Every count below comes from the report. The first five are gates (on the stray pointers in the fourth); the last
one gates only on paths it could not follow to their end (none):

| Check | Result |
|---|---|
| engine direct calls into the block that are not exports | 0 |
| engine immediates or displacements into libcurl code | 0 |
| engine references to libcurl's writable data (hooks, init count `0x11fb5948`, flags `0x11fb594c`, ...) | 0 |
| relocated pointers into libcurl code | 126, all inside the 17 `protocols[]` records and the 8 proxy records; 0 elsewhere |
| relocated pointers to libcurl's writable data outside libcurl code | 0 |
| engine memory operands through a register or stack slot that holds a libcurl result (followed from the 8 calls that return one) | 3, all `CURLMsg` `+4` in `0x10fb8dc0`: `push [ebx+4]` (`0x10fb8e82`), `mov ebx, [ebx+4]` (`0x10fb8e8a`), and `push [eax+4]` (`0x10fb901a`) with `eax` reloaded at `0x10fb9016` from the copy stored at `[esp+0x18]` (`0x10fb8e5c`) |

The last check follows each value only inside the function that called libcurl, through registers and stack slots
(`held_uses`, section 1). It does not follow a value stored into an object field (for example the easy handle stored
at `[ebx]`, `0x10f6f7f3`, or the multi handle at `[ebx+0x4c]`, `0x10f5e9c1`) and read back elsewhere, nor other
methods of the owning
objects. A dereference there would not be seen.

The writable-data check covers libcurl's writable data only. Engine code does push pooled read-only string literals
that lie in libcurl's `.rdata` range (section 2): `0x1183f754` `file` (pushed at `0x10f6f9c8` for the `curl_formadd`
call `0x10f6f9d9`) and `0x11841d34` `PUT` (pushed at `0x10f6f987` for the CUSTOMREQUEST setopt `0x10f6f99f`). This
does no harm to a binding, because the guest image stays mapped and the literals stay valid.

The engine uses handle values only as opaque 32-bit values, in three ways:

* it pushes them back to libcurl;
* it keys a `u32` hash map with the easy handle (`0x10f6fa59`..`0x10f6fa64`);
* it compares `msg->easy_handle` with a stored handle (`cmp ebx, [esi+8]`, `0x10fb8eb0`).

OpenSSL and LDAP: outside libcurl, only engine function `0x10f95930` (`net_steam_metrics_auth_url_build`) calls the
TLS DLLs. It calls 8 LIBEAY32 BIO ordinals for base64 over zlib-compressed data: `#57 BIO_f_base64`, `#78 BIO_new`,
`#95 BIO_s_mem`, `#87 BIO_push`, `#109 BIO_write`, `#52 BIO_ctrl`, `#3823 BIO_set_flags` and `#67 BIO_free_all`. No
engine code calls SSLEAY32 or WLDAP32.

## 5. Build configuration and differences from stock

Whether CA patched libcurl is **not established**. No 7.27.0 source or build is on disk to compare with. What the
image does show:

* the release, 7.27.0 (the banner);
* the protocol set, the TLS backend, the threaded resolver, Win32 LDAP, zlib, and no SSPI, IDN or libssh2
  (section 2);
* CURLOPT numbering and argument classes consistent with upstream. Every case the engine reaches reads one argument
  dword, and the `CURLOPTTYPE_OFF_T` case 30120 reads two (`0x10f1a095`). The default case `0x10f1a12f` returns `0x30`
  (CURLE_UNKNOWN_OPTION *(upstream)*).

None of this binds the native build to 7.27.0. The engine-visible behaviour is the 17 entries and 17 options below.
All of them exist in current libcurl *(upstream; `curl_formadd`/`CURLOPT_HTTPPOST` are deprecated in favour of the
mime API but still built)*. A byte comparison against a 7.27.0 x86 build is the way to settle patches (TODO). It
matters only if the native tier is meant to reproduce the original's network traffic byte for byte.

## 6. Options and callbacks

These are all 17 `curl_easy_setopt` options the engine passes, traced through `Curl_setopt` `0x10f18330`. Names are
upstream `curl.h` names *(upstream)*; numbers, classes and case behaviour come from the image.

| Option | Class | Name | Sites | Case | Keeps | Values at the sites |
|---|---|---|---|---|---|---|
| 47 | long | CURLOPT_POST | 2 | `0x10f18844` | the value | `[esp+0x3c]`; 1 |
| 60 | long | CURLOPT_POSTFIELDSIZE | 1 | `0x10f18880` | the value | result of `0x101028f0` |
| 64 | long | CURLOPT_SSL_VERIFYPEER | 2 | `0x10f18cfc` | the value | 1 |
| 80 | long | CURLOPT_HTTPGET | 3 | `0x10f188fe` | the value | 1 |
| 81 | long | CURLOPT_SSL_VERIFYHOST | 2 | `0x10f18d16` | the value | 2 |
| 10001 | objectpoint | CURLOPT_WRITEDATA | 1 | `0x10f1913a` | the value | engine object (`mov edi, ecx`) |
| 10002 | objectpoint | CURLOPT_URL | 2 | `0x10f196c2` | a copy (`Curl_setstropt`) | `[0x11933184]` = `https://garry.sgaas.net/event`; result of `0x10101a40` |
| 10010 | objectpoint | CURLOPT_ERRORBUFFER | 1 | `0x10f1965c` | the value | `[edi+0x10]` |
| 10015 | objectpoint | CURLOPT_POSTFIELDS | 1 | `0x10f19318` | the value | `[esp+0x50]` |
| 10023 | objectpoint | CURLOPT_HTTPHEADER | 3 | `0x10f193f7` | the value | result of `curl_slist_append` |
| 10024 | objectpoint | CURLOPT_HTTPPOST | 1 | `0x10f19356` | the value | `[esp+0x38]` (the `curl_formadd` post) |
| 10036 | objectpoint | CURLOPT_CUSTOMREQUEST | 2 | `0x10f195fe` | a copy | `DELETE`, `PUT` |
| 10065 | objectpoint | CURLOPT_CAINFO | 2 | `0x10f19a70` | a copy | `cmovae eax, [esp+0x40]` (`0x100d6bce`); result of `0x10101a40` (the `\cacert.pem` path in `0x10f8ee00`) |
| 10165 | objectpoint | CURLOPT_COPYPOSTFIELDS | 1 | `0x10f1923b` | a copy (`Curl_cmalloc`) | result of `0x10101a40` |
| 10173 | objectpoint | CURLOPT_USERNAME | 1 | `0x10f19741` | a copy | result of `0x10101a40` |
| 10174 | objectpoint | CURLOPT_PASSWORD | 1 | `0x10f19763` | a copy | result of `0x10101a40` |
| 20011 | function | CURLOPT_WRITEFUNCTION | 1 | `0x10f19df4` | the value (`+0x180`) | `0x10f7bee0` |

**The one callback.** At `0x10f8eee5`, option 20011 installs `0x10f7bee0` (`net_curl_write_callback_append_to_buffer`,
cdecl, pops 0).

* It reads `nmemb` as the byte count (`[esp+0x10]` after one push) and `userdata` (`[esp+0x1c]` after three pushes),
  and appends to an engine buffer object at `userdata` (`+8` begin, `+0xc` end, `+0x14` capacity).
* `Curl_client_write` `0x10f1d030` calls it through `data+0x180` with `size` = 1 (`push 1` at `0x10f1d0e1` and
  `0x10f1d144`, calls at `0x10f1d0e4` and `0x10f1d147`).

**Defaults the engine relies on.**

* `Curl_open` `0x10f17b10` stores `fwrite` at `+0x180` (`0x10f17be2`).
* Option 20011 with NULL restores `fwrite` (`0x10f19e0a`).
* `Curl_init_userdefined` `0x10f178c0` sets out/in/err to `__acrt_iob_func(1/0/2)` and installs the `fwrite`/`fread`
  defaults (`0x10f178e5`, `0x10f178ee`).

The two telemetry transfers (`0x100d6ac0` handles) set no write function or write data, so the image writes their
response bodies to the guest CRT's `stdout`.

No other function option, no header, read, progress or debug callback, and no `curl_multi_setopt`/socket callback is
set. There is no `CURLOPT_SHARE`, and no `CURLINFO` other than `0x200002` (CURLINFO_RESPONSE_CODE, class `long` under
`Curl_getinfo`'s `0xf00000` mask at `0x10f1cae8`).

## 7. Pointer width, call boundary and threading

**Pointer width and the call boundary.** The entries are cdecl with 4-byte guest stack slots. The adapter reads
`args[]` dwords and calls native libcurl with typed arguments.

| Issue | Evidence | What the binding needs |
|---|---|---|
| `CURL*`, `CURLM*` in guest slots | kept in `[ebx]`, `[edi]`, `[esi]`, `[ebx+0x4c]`/`[ebp+0x4c]`/`[edi+0x4c]`; pushed back; hash key `0x10f6fa64`; compared `0x10fb8eb0` (section 4) | **B (recommended):** a handle table that maps 32-bit IDs to native pointers. IDs must be unique, non-NULL and stable while the object lives; the guest never dereferences them. **A:** native libcurl allocating below 4 GiB through `curl_global_init_mem` and zero-extended pointers (see global init below) |
| `curl_slist*` | `curl_slist_append(NULL, s)` at all 3 sites; passed to HTTPHEADER; freed by `curl_slist_free_all` | the same table; `s` is a guest string read directly |
| `curl_httppost*` | `curl_formadd` writes `post` and `last` into 4-byte guest slots `[esp+0x28]`, `[esp+0x4c]`; HTTPPOST; `curl_formfree` | the adapter keeps the native `post`/`last` pair per ID and writes IDs (8-byte native writes would overrun) |
| setopt varargs | each reached case reads one dword (section 6); no `off_t` option is used | `long` options pass the dword as `long` (4 bytes on Win64 *(upstream LLP64)*). `objectpoint` options zero-extend the guest pointer, except HTTPHEADER/HTTPPOST (ID → native) and WRITEDATA (a trampoline context). The function option gets a trampoline. Unknown options return `0x30`, as the image does |
| objectpoint kept by reference | WRITEDATA, ERRORBUFFER, POSTFIELDS, HTTPHEADER, HTTPPOST keep the value | guest memory is identity-mapped, so native libcurl reads POSTFIELDS and writes ERRORBUFFER in place. Buffer lifetimes are the guest's, as in the image |
| copied strings | URL, CUSTOMREQUEST, CAINFO, USERNAME, PASSWORD (`Curl_setstropt`), COPYPOSTFIELDS (`Curl_cmalloc`) | none beyond zero extension |
| `CURLMsg*` | the image's record is 12 bytes `{1, easy, result}` (`multi_runsingle` `0x10f233e0`, `0x10f241aa`..`0x10f241b7`); the engine reads `+4` | the native record is 24 bytes *(upstream: enum, pad, pointer, union)*. The adapter returns a guest-memory copy `{msg, easy ID, result}`, valid until the next `info_read`/`remove_handle` |
| `long*`, `int*` out | `curl_easy_getinfo` RESPONSE_CODE into `[esp+0x10]`; `curl_multi_perform` `running` `[esp+0xc]`; `curl_multi_info_read` `msgs` `[esp+0x14]` | 4 bytes on both sides: pass the guest pointer |
| write callback | `0x10f7bee0` (section 6) | a native trampoline registered as WRITEFUNCTION, with WRITEDATA set to a per-handle context `{guest fn, guest userdata}`. It calls `guest_call(0x10f7bee0, 4, {ptr32, size, nmemb, userdata32})` and zero-extends the return. Under B, `ptr` is bounced into a low guest buffer; under A, it is low only if upstream allocates the receive buffer through the hooks *(upstream)* |
| default `stdout` write | telemetry handles (section 6) | native libcurl's default writes to the host's `stdout` *(upstream)*. Whether to keep that, discard, or route to the guest CRT `fwrite` is a decision (TODO) |
| `curl_easy_reset` | `0x10fa781e`, `0x10fb1be5` | it clears WRITEFUNCTION/WRITEDATA natively *(upstream)*, so the adapter drops the trampoline context with it |

**Global init and cleanup.**

* The engine never calls `curl_global_init` or `curl_global_init_mem`.
* `curl_easy_init` `0x10f105a0` runs `curl_global_init(3)` when the count `0x11fb5948` is 0 (`0x10f105a1`..`0x10f105ac`).
  Upstream does the same with `CURL_GLOBAL_DEFAULT` *(upstream)*.
* `curl_multi_init` `0x10f22aa0` does not; its first call is `Curl_ccalloc` (`0x10f22aa8`).

`curl_global_init` `0x10f109e0` increments the count and returns 0 unless it was 0. On the first init it does, in
order:

1. stores the CRT hooks;
2. calls `Curl_ssl_init` `0x10f162a0` → `Curl_ossl_init` `0x10f2d380` (SSLEAY32 `#74 SSL_load_error_strings`,
   `#183 SSL_library_init`, LIBEAY32 `#3212 OPENSSL_add_all_algorithms_noconf`) when `flags & 1`;
3. calls `WSAStartup(0x202)` (`0x10f10a57`) when `flags & 2`;
4. calls a folded `xor eax, eax; ret` (`0x10f10a83`);
5. stores `flags` at `0x11fb594c`;
6. calls `curl_srand`.

`curl_global_init_mem` `0x10f10ab0` returns 0 without touching the hooks when the count is nonzero (`0x10f10adb`).

`curl_global_cleanup` `0x10f10990` decrements the count. At 0 it does, in order:

1. frees the host cache;
2. calls `Curl_ssl_cleanup` `0x10f15cb0` → `0x10f2d290` (LIBEAY32 `#298 EVP_cleanup`,
   `#2604 CRYPTO_cleanup_all_ex_data`, `#224 ERR_free_strings`, `#254 ERR_remove_state`) when `flags & 1`;
3. calls `WSACleanup` when `flags & 2`.

Lazy init only raises the count to 1. The engine's one `curl_global_cleanup` (`0x100d61eb`, after the closing
telemetry POST) therefore tears down SSL and Winsock state for every libcurl user, including the multi worker. That is
the image's behaviour. Whether the worker still has handles at that point is a run-time question (TODO).

The adapter forwards with the same counting. Under option A it must install the low allocator again after every
0 → 1 init, because a lazy re-init installs the system allocator *(upstream)*. Option B has no such dependence.

**Threading.**

* **The engine's curl worker.** `0x10f5e7f0` starts a thread whose loop `0x10fb8dc0` runs `curl_multi_perform`,
  `info_read`, `getinfo` and `remove_handle` under the critical section at `obj+0x58`. `0x10f6f790` adds handles
  under the same critical section from the requesting thread. So the multi handle is used from two threads, always
  under the engine's lock, and the write callback `0x10f7bee0` runs on the worker thread, inside
  `curl_multi_perform`. The trampoline therefore calls `guest_call` from a native frame, nested in an adapter call
  that guest code made on the same guest thread. The runner already supports that case
  (`port/lifted_live/live_main.c` at `6f31941`):
  * each guest thread has its own CPU state. `g_c` is thread-local (line 90), and `worker_thread_proc` runs each
    guest thread's start routine through `guest_call` on its own context (line 1962), so the worker has its own;
  * `guest_call` (line 4437) is re-entrant from a shim (its comment, lines 4434..4436). Nested dispatch loops chain
    through `run_level` (line 4244), and `--selftest-reenter` (line 4915) exercises the path. The window-procedure and
    timer trampolines already call guest code from inside a Windows call (lines 3047 and 3494): the same shape as
    libcurl calling the write function inside `curl_multi_perform`.

  What is left for the callback:
  * `guest_call` is `static` in `live_main.c`. The native tier that hosts the adapters needs an entry to it;
  * the adapter must hold no host lock across a native `curl_multi_perform` or `curl_easy_perform`, because the
    guest may leave a `guest_call` without returning (the same comment). The engine's own critical section at
    `obj+0x58` is outside this rule: guest code enters and leaves it itself;
  * a guest exception or `longjmp` that left `0x10f7bee0` would unwind across native libcurl frames. Its direct
    callees are `0x100d12b0` (an allocation: `0x10f6f790` gets a 0x28-byte object from it at `0x10f6f7a7`),
    `0x116be510`, `0x116bd8d0` and `0x100d12c0` (labels `memset`, `crt_memmove_generic`, `thunk_core_heap_free`).
    Whether any of them can raise is not established (TODO). Guest exceptions across host frames are plan M3.
* **Telemetry.** `0x100d5150` and `0x100d5f80` use the easy interface. `curl_easy_perform` blocks the calling
  start-up handler's thread for a whole transfer. Which thread that is: TODO.
* **libcurl's own threads.** The image's resolver thread is created with `_beginthreadex` and runs only
  `getaddrinfo`. In native libcurl it becomes a native thread that never reaches guest code *(upstream)*: no callback
  can run on it.

**The lifted runner today.** `port/lifted_live/live_main.c` (line 2806, the shim table at 3833..3854) shims OpenSSL
and Winsock **offline**:

* `getaddrinfo` returns `WSAHOST_NOT_FOUND` (11001);
* socket calls return `WSAENOTSOCK`;
* `SSL_library_init` returns 1;
* only 11 OpenSSL ordinals are shimmed: SSLEAY32 `#74 #183 #12 #75 #8 #48 #31` and LIBEAY32 `#3212 #222 #227 #248`.

The recorded run in the main checkout (`generated/lifted/live/last_run.txt`, which reports "TIME TO FIRST FRAME:
186seconds") counts SSLEAY32 `#74` = 1, `#183` = 1, LIBEAY32 `#3212` = 1 and `getaddrinfo` = 1.

* These are exactly `Curl_ossl_init`'s three calls, and `getaddrinfo` has no caller outside libcurl. So the lifted
  start-up runs libcurl's global init once and makes one name resolution, which fails offline.
* The log does not record which engine function did it.
* The `Curl_ossl_cleanup` ordinals (`#298 #2604 #224 #254`) and the engine's BIO ordinals have no shim. None of them
  appears in that run.

**Network policy (a decision, not a technical blocker).** Native libcurl with a real resolver would send real
requests. These include the telemetry POSTs to `https://garry.sgaas.net/event`, and whatever URLs the `0x10f6f790`
clients build at run time. To match today's offline behaviour, the binding needs an offline mode, for example an
adapter that fails resolution as the shim does. Real network effects should be opt-in.

## 8. Verdict, adapters, blockers, order of work

**Verdict: yes, with adapters.** The engine is a clean API client of libcurl: 17 public entries, 17 options, 1
callback, and one public structure read. libcurl reaches the engine only through that callback. A native x64 libcurl
can replace the 638-function block once the adapters below exist. The block then needs no lifting or verification.

**Required native configuration.**

1. Protocols: HTTP and HTTPS are the ones the engine's URLs need. The telemetry URL is `https:`; the other clients'
   URLs are built at run time (TODO: their schemes). The image's other 15 handlers can be left out unless an engine
   URL uses them.
2. TLS: any x64 backend that honours `CURLOPT_CAINFO` with a PEM bundle, SSL_VERIFYPEER 1 and SSL_VERIFYHOST 2. The
   game folder's `cacert.pem` is 232,597 bytes. OpenSSL is the closest match *(upstream: Schannel `CAINFO` support
   depends on the libcurl release)*. The engine never sees the TLS library through libcurl.
3. LIBEAY32 stays needed independently of libcurl, for the engine's base64 in `0x10f95930`. It can be bound or shimmed
   on its own.
4. zlib for Content-Encoding decoding *(upstream)*. The engine sets no ACCEPT_ENCODING.
5. The threaded resolver (the image's model), and an offline switch (section 7).

**Adapters** are generated per entry from the tags in `curl_api_sites.py`, all cdecl:

* the handle table (CURL, CURLM, slist, httppost);
* setopt by option class, with the 17-option table above, rejecting others with `0x30`;
* `curl_formadd` varargs, `(option, value)` pairs up to `0x11`;
* the `CURLMsg` copy;
* the write-callback trampoline and its per-handle context, cleared on reset and cleanup;
* global init/cleanup counting;
* the default-`stdout` decision.

**Blockers.**

1. The native tier that hosts the adapters (`port/native/` in the plan; it holds two hand-written stand-ins, off by
   default, and none of the plan's infrastructure: no structure headers, adapter generator or admission gate), with an entry to
   the runner's `guest_call`. The re-entrant, per-thread `guest_call` that the write callback needs on the worker
   thread is already in the runner (section 7).
2. The network-policy decision and an offline mode.

One risk is not settled: a guest exception leaving the write callback across native libcurl frames (section 7,
plan M3).

**Order of work.**

1. Decide the network policy and the default-`stdout` behaviour.
2. Build native x64 libcurl with the configuration above, from a pinned upstream release.
3. Generate the 17 adapters with the handle table. Test them per tag class against a local loopback server, never
   the real endpoint:
   * an easy POST with an slist (telemetry shape);
   * a multi transfer with a write callback on a second thread (worker shape);
   * a form post;
   * reset and cleanup.
4. Bind, in the native tier, in place of the block's 17 entries. Then run a live start-up comparing the order of
   libcurl entry calls and their results against the lifted libcurl (this needs a game run, which is out of this
   phase).

## 9. Open items

* **TODO:** whether CA patched libcurl 7.27.0. This needs a byte comparison with an x86 7.27.0 build.
* **TODO:** which thread runs the telemetry handlers `0x100e92c0` and `0x100e18c0`. Also whether
  `curl_global_cleanup` (`0x100d61eb`) runs while the multi worker has handles, and whether any libcurl call follows
  it.
* **TODO:** the URL schemes the `0x10f6f790` clients use, which are built at run time.
* **TODO:** the size of the guest ERRORBUFFER at `[edi+0x10]` against native `CURL_ERROR_SIZE` *(upstream: 256)*.
* **TODO:** whether the write callback `0x10f7bee0` or its callees (`0x100d12b0`, `0x116be510`, `0x116bd8d0`,
  `0x100d12c0`) can leave by a guest exception, which would cross native libcurl frames (plan M3).
* **TODO:** whether engine code outside the 10 calling functions dereferences a libcurl handle it reads back from an
  object field (section 4 follows registers and stack slots only).
* **TODO:** the default-`stdout` behaviour for the telemetry responses, under the lifted runner and natively (GUI
  process `stdout`).
* **TODO (live):** which engine function made the one recorded `getaddrinfo`.
* The 170 unnamed functions in `libcurl_binding_audit_functions.tsv`. They do not affect the binding.
