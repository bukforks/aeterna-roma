# live.exe's answers that differ from the original's: the asymmetry ledger

Where live.exe (port/lifted_live) answers the guest otherwise than Windows and the game's own DLLs answered Rome2.exe,
and what each answer does to the rungs that compare the two (scripts/lift/compare_rungs.py, milestones.d3d_check).
Every caller address is an instruction of empire.retail.dll (the pinned build, sha256 d0d9805f...); an "original"
fact is from the records of its run `Rome2.exe -sptest` on 2026-11-30 (X:\Sandbox\aeterna-k\records:
original.txt, original_files.txt, original_windows.txt, original_log.txt, runs\20261130_210657\launch.txt), the
reference the rungs compare by default, unless it names one of lane p-orig's two menu runs of 2026-12-01, started
windowed ("Windowed", below). The lifted side is three watched menu runs of 2026-12-01 made by
scripts/lift/watch_lifted.py on lane m-rungs and three (D, E, F) on lane p-rungs in the original's conditions, each on
an empty profile (E and F on the windowed runs' preferences), kept under generated/lifted/d3d_watch/runs/<stamp>/
(records/ and last_run.txt) of that lane's checkout, and one older record without provenance, used for the present
rung only:

| Run | Started | Command | live.exe | First frame | Kept as |
|---|---|---|---|---|---|
| A | 01:48 | `watch_lifted.py --menu --dpi-aware 0 --fresh-profile` | 2fe63e79... | 135 s | 20261201_014647 |
| B | 02:20 | `watch_lifted.py --menu --dpi-aware 0 --front 0 --fresh-profile` | 1c3ce384... | 134 s | 20261201_020155 |
| C | 02:24 | the same as B | 1c3ce384... | 135 s | 20261201_022424 |
| D | 18:52 | `watch_lifted.py --menu --original-conditions` (`--dpi-aware 0 --behind --game-mirror --fresh-profile`) | 9ad22de5... | 116 s | 20261201_184349 |
| E | 21:22 | `watch_lifted.py --menu --original-conditions --preferences-from X:\Sandbox\aeterna-k\records\conditions_20261201_195137.json` | 9ad22de5... | 125 s | 20261201_212240 |
| F | 22:04 (waited for the machine from 21:25) | the same as E | 9ad22de5... | 123 s | 20261201_212535 |
| 2026-11-28 | 00:09 | not recorded (a lifted run in X:\decompilation, a menu run by its dated copy's name, before the bridge's display policy) | not recorded | not recorded | X:\decompilation\generated\lifted\d3d_watch\lifted.txt and its dated copy lifted_20261128_000500_menu.txt, both SHA-256 2c0e24ab6aaef083... |

A, B and C: lifted.dll ea4d5b08... in all three; client area 2560x1440, the display mode unchanged, 0 frames occluded.
E and F: D's binaries byte for byte (live.exe 9ad22de5..., lifted.dll 70307010...), relinked with `build_live.py
--exe-only` after this lane merged lane/p-slots f2326b0 (affe27e), and run with watch_lifted.py's `--preferences-from`
before it was committed; each held every live-run slot (status.json live_slot "exclusive"); D's conditions, client
area 2560x1440, the display mode unchanged, 74 environment variables handed on (the original's two windowed launches:
75), and the windowed runs' preferences (section "Windowed").
D: lifted.dll 70307010..., built from e3bfb9c (lane p-rungs; one uncommitted change, a docstring of compare_rungs.py);
client area 2560x1440, the display mode unchanged; alone on the machine (no other live.exe, orig32.exe or Rome2.exe
from 18:52:10 to 18:54:21, sampled every 2 s; %LOCALAPPDATA%\aeterna\live_lock\slots.json absent, so every run held
the one slot); its conditions in runs/20261201_184349/conditions.json:
- the game folder is the checkout's mirror (scripts/lift/game_mirror.py: 254 real folders, 7,130 hard links to the
  files of X:\decompilation\Total War Rome II, no reparse point), passed to live.exe as `--game-dir`;
- X:\decompilation\Total War Rome II's listing, digest 3f55246b... before and after the run (the digest of the
  original's launch.json "game_folder_before");
- no right to take the foreground passed on: the launcher could not set the foreground itself
  (AllowSetForegroundWindow: Windows error 5, as in the original's launch.txt); live.exe `--front 0` printed "window:
  the foreground stays with another window" and "frames in the background: 479 of them made while the game's window
  was not the foreground one", all 479 frames.
A run's import counts are its run log's "imports called" line, which names an import without its DLL (an ordinal such
as `#2` is ambiguous when two DLLs' rows have it). A policy row is not a defect: changing one is an owner decision.

What is listed, and how it is held to the code:

- **Policy**: every row of live.exe's shim table (g_shims in port/lifted_live/live_main.c, with the shim modules'
  rows) whose answer is not what Windows and the game's DLLs give a 32-bit process, for a reason of this port.
- **The runner's own model**: constant answers that follow from the runner's memory and module model.
- **Equal answers**: constant answers that are what Windows answers the 32-bit process.
- **Calls that end the run**: shims that stop the run where the original would go on.

scripts/test_live_import_policy.py holds the ledger to the code: every g_shims row whose shim is a constant answer
(its body, apart from (void) casts, constant stores to the last error or to an out-argument, and a return of a
constant: sh_ret0, sh_ret1, sh_ret_mmsys_baddev, sh_wsa_enotsock, ... and any written later) and every row of
openssl_shims.c's OPENSSL_ROWS must be named in a row here, with its DLL and its shim's file:line. The file:line
references are those of commit 37a35f2; the test does not hold them to later edits. The merges of 2026-12-01 moved
the lines of 52 of the 59 "file:line" references (all of them live_main.c's), so they are to be read at 37a35f2
until they are written again.

Callers were found in the mapped image by a byte scan with capstone: `call [IAT]`, `jmp [IAT]` thunks and the direct
calls and jumps to them, and `mov reg, [IAT]` followed by `call reg` in the same function ("through a register"); for
a name the game resolves with GetProcAddress, the push of that name. "in F" names the function of the inventory
(work/binary_contracts) that holds the site. libcurl's sites are counted, not listed (curl_api_sites.CURL_BLOCK,
0x10f10310-0x10f42d20). Calls through COM interface slots are not traced, except where named.

## Policy: answers that differ

| Import | Shim | Callers in empire.retail.dll | live.exe answers | The original, in its records | Why | Shows in |
|---|---|---|---|---|---|---|
| `SetProcessDPIAware` (user32) | live_main.c:184 (display_start) | none: no byte of Rome2.exe or empire.retail.dll names it or dpiAware, and Rome2.exe has no manifest | called first thing in main, unless `--dpi-aware 0` | its window has DPI awareness 0 and is 3840x2160 in screen pixels; its swap chain is 2560x1440 (the 150% desktop as an unaware program sees it) | the runner's choice, so that the game sees the desktop's real pixels; comparison runs pass `--dpi-aware 0` | window (dpiawareness, client), present (sizes) |
| `BringWindowToTop` (user32) | live_main.c:3461 | 0x1011508f in 0x10115080, right after ShowWindow (0x100e9f7c) | passed on; on the first call for the game's window the runner also calls SetForegroundWindow (live_input.c inp_bring_to_front), unless `--front 0` | its launcher could not pass it the foreground right (launch.txt: "AllowSetForegroundWindow: Windows error 5"); no DIEmWin window in original_windows.txt; CreateSwapChain answered 087a0001 (DXGI_STATUS_OCCLUDED) and SetFullscreenState 887a0022 (DXGI_ERROR_NOT_CURRENTLY_AVAILABLE) | scripted input and timing need the window in front | window: the lifted runs' window records have DirectInput's "DIEmWin" (and its thread's IME window), which DirectInput 8 makes on a device's first Acquire that succeeds; the game's devices ask DISCL_FOREGROUND (live_input.c), and Acquire of such a device of a window that is not the foreground one is refused (80070005) and makes none (measured with a 64-bit probe: a hidden window's keyboard at 0x16 and 0x6 refused, no DIEmWin; at DISCL_BACKGROUND acquired, DIEmWin made; the 32-bit DirectInput the original used was not probed). `--front 0` does not keep the window behind: in runs B and C Windows gave it the foreground on the game's own BringWindowToTop, and DIEmWin was there again (their launcher passed the right on). Run D's launcher (`build_live.py --run --behind`, scripts/lift/run_log.behind) passed no right on and could not take the foreground itself: the window stayed behind for all 479 frames and the window record has no DIEmWin, the original's three windows |
| `GetCommandLineA`, `GetCommandLineW` (kernel32) | live_main.c:1169-1170; the text built at live_main.c:5782-5787 | GetCommandLineA 0x10101701 and 0x1010182f in 0x101016c0, 0x116b4ead; GetCommandLineW 0x11302c49 in 0x11302c40, 0x11303eb6 in 0x11303e70, 0x116b4eb8 in 0x116b4ead | `"<game folder>\Rome2.exe"` and no argument (another only with `--mirror`, orig32's command line) | `"X:\decompilation\Total War Rome II\Rome2.exe" -sptest` (launch.txt) | build_live.py --run passes no game arguments | condition (command line): the image reads "-sptest" in one place, the push of 0x11742050 at 0x10101835 in 0x101016c0, and run_original.py says its strstr at 0x1010183b names the profile folder "Rome2_autotest" instead of "Rome2"; the lifted runs' logs are in <profile>\The Creative Assembly\Rome2\logs. Seen in no compared part of rungs 3-8 (mods.log.txt and gfx.log.txt the same) |
| `SHGetFolderPathW` (shell32) | live_main.c:2868 | 0x101018c0 in 0x101016c0 | with `--profile` (build_live.py gives generated/lifted/live/profile), CSIDL_APPDATA, CSIDL_LOCAL_APPDATA, CSIDL_PERSONAL and CSIDL_COMMON_APPDATA name that folder; other folders are passed | its own %APPDATA%; run_original.py moved Rome2_autotest away first (launch.txt: "the run starts on an empty profile") | the owner's profile is not the runner's to read or write | none: watch_lifted.py --fresh-profile starts each lifted run on an empty profile too |
| `GetEnvironmentStringsW` (kernel32) | live_main.c:1173-1207 | 0x116b4f06 in 0x116b4efd, 0x116b4f85 in 0x116b4f81 (run C: 1 call) | live.exe's own environment block, with PROCESSOR_ARCHITECTURE=x86, PROCESSOR_ARCHITEW6432 and the program-files variables as WOW64 gives a 32-bit process | run_original.py's environment, unchanged (its docstring, step 5); not recorded | the guest is to see a 32-bit process's environment | none of rungs 3-8 |
| `CreateMutexA/W`, `CreateEventA/W`, `CreateSemaphoreA/W` (kernel32), when named | live_sync.c:270-326 (private_name_w, private_name_a and the six shims) | CreateMutexW 0x100df2d7 in 0x100df270, the single-instance check ("%s instance verification mutex", 0x1173f460; on ERROR_ALREADY_EXISTS, 0x100df2e8, it shows "Mutex error: Another instance of Total War: ROME 2 is running." and ends, unless byte +0x2c of the launcher's packet is nonzero, 0x100df2ef); other named creates not traced | the object is created as "<name> (live.exe <pid>)": private to the process, the same object for every create of the name within it | one process of the game at a time: its check finds no other instance | live-run slots (live_lock.py) let up to 3 live.exe run at once; with the plain name the second one's check stopped it at start-up (run cb5_route of lane p-cbattle, 2026-12-01 20:56: "STOP: guest called MessageBoxW(Mutex error: Another instance ..."). A lone run gets the original's answer either way | no compared part: the answer (no error) is the original's |
| `SteamAPI_Init` (steam_api.dll) | live_main.c:2921 | 0x10fdf0b1 in 0x10fdf0b0 (run C: 1 call) | 0, and no text | it failed there too, and steam_api.dll wrote "[S_API FAIL] SteamAPI_Init() failed; no appID found.\nEither launch the game from Steam, or put the file steam_appid.txt ..." (original_log.txt line 5); that text is in steam_api.dll (file offsets 0x1cc91-0x1ce15) and in neither Rome2.exe nor empire.retail.dll | Steam is a third-party client this port does not run | menu: those are 2 of the original's 1,405 lines; by the owner's decision of 2026-12-01 the menu rung leaves that one consecutive pair out of the original's log, and only it (compare_rungs.py STEAM_API_RULE), and says how many lines it left out |
| The other Steam imports (steam_api.dll): `SteamAPI_RunCallbacks`, `SteamAPI_GetHSteamPipe`, `SteamAPI_GetHSteamUser`, `SteamInternal_CreateInterface`, `SteamAPI_RegisterCallResult`, `SteamAPI_UnregisterCallResult`, `SteamGameServer_Shutdown`, `SteamGameServer_RunCallbacks`, `SteamGameServer_GetHSteamPipe`, `SteamGameServer_GetHSteamUser`, `SteamInternal_GameServer_Init`; and `SteamAPI_RegisterCallback`, `SteamAPI_UnregisterCallback`, `SteamAPI_Shutdown`, `SteamInternal_ContextInit` | rows live_main.c:4079-4086; shims live_main.c:2927, 2928, 2929, 2930, 2945, 2946, 2947, 2948, 2949, 2950, 2951; 2897, 2910, 2922, 2931 | RunCallbacks: thunk 0x10fdf0a0 from 0x10fddb00 in 0x10fdd950; GetHSteamPipe 0x10fddf7d in 0x10fddf70, 0x10fde237 in 0x10fde1a0; GetHSteamUser 0x10fddf75 in 0x10fddf70; CreateInterface 0x10fddf92 in 0x10fddf70, 0x10fdfdde in 0x10fdfd70; RegisterCallResult 7 sites 0x10fe10cf-0x10fe43e1; UnregisterCallResult 77 sites 0x10fde54e-0x10fe474a; GameServer_Shutdown 0x10fe0146 in 0x10fe0130; GameServer_RunCallbacks thunk 0x10fe0120 from 0x10fddb05 in 0x10fdd950; GameServer_GetHSteamPipe 0x10fdfdba and 0x10fdfdcd in 0x10fdfd70 (through a register); GameServer_GetHSteamUser 0x10fdfdc5 in 0x10fdfd70; GameServer_Init 0x10fe00ec in 0x10fe00b0; RegisterCallback 47 sites 0x100a4d6f-0x100a5eb2, one in each of 47 functions from 0x100a4d40; UnregisterCallback 47 sites 0x11719148-0x117199e8; Shutdown thunk 0x10fdf0e0 from 0x10fddee0; ContextInit 129 sites 0x10fde275-0x10fe4987 (run C: GetHSteamPipe 1, RegisterCallback 47, ContextInit 2,470, the others none) | the first eleven 0 (NULL), nothing recorded or dispatched; RegisterCallback records the object and marks it as steam_api.dll does (flags byte +4 bit 0, the id at +8: seen in the original's memory by compare_orig.py), UnregisterCallback undoes that, Shutdown counts, ContextInit calls the guest's initialiser once per count and returns the context | not recorded (after its failed SteamAPI_Init the original's calls went to steam_api.dll with no client) | as above | none of rungs 3-8 |
| Bink (binkw32.dll): `_BinkOpen@8`, `_BinkGetFrameBuffersInfo@8`, `_BinkRegisterFrameBuffers@8`, `_BinkDoFrame@4`, `_BinkNextFrame@4`, `_BinkWait@4`, `_BinkClose@4`, `_BinkGoto@12`, `_BinkStartAsyncThread@8`, `_BinkWaitStopAsyncThread@4`, `_BinkGetError@0` | rows live_main.c:4198-4208; sh_ret0 live_main.c:2955; BinkGetError live_main.c:4004 | _BinkOpen@8 0x1158f3ff, _BinkGetFrameBuffersInfo@8 0x1158f4ff, _BinkRegisterFrameBuffers@8 0x1158f56d, _BinkGetError@0 0x1158f505 and 0x1158f577, _BinkStartAsyncThread@8 0x1158f489 and 0x1158f48f (through a register), all in 0x1158f050; _BinkDoFrame@4 0x1159e5f6 in 0x1159e590 and 0x115c3019 in 0x115c2e60 (through a register); _BinkNextFrame@4 0x115c3021 in 0x115c2e60 (through a register); _BinkWait@4 0x115c2ff3 in 0x115c2e60; _BinkGoto@12 0x1159e5e0 in 0x1159e590; _BinkClose@4 0x1156bc47 in 0x1156bc30, 0x115be127 in 0x115be0e0; _BinkWaitStopAsyncThread@4 0x115be138 and 0x115be140 in 0x115be0e0, 0x1156bc5e and 0x1156bc62 in 0x1156bc30 (through a register) (run C: _BinkOpen@8 3, _BinkGetError@0 3) | 0 (no movie) for each; _BinkGetError@0 the text "Bink video disabled" | nothing of Bink: no .bik or .bk2 open and no Bink line | the binkw32.dll beside the game is a 32-bit third-party DLL, which a 64-bit process cannot load | none of rungs 3-8 |
| `CoCreateInstance` (ole32): XAudio2 2.7 and its debug class, CLSID_DirectSound, MMDeviceEnumerator | live_main.c:2513 (the refusal at 2522-2525) | XAudio2 0x1166c503 in 0x1166c4d0, MMDeviceEnumerator 0x116367c4 in 0x116366f0 (its failure is skipped, 0x116367cc); also 0x100ede22 in entry_point 0x100edd70 (CLSID_GameExplorer, passed on) and 0x1166bd78 in 0x1166bd50 (CLSID_DirectSound8, created on the host and bridged, audio_bridge.c) | REGDB_E_CLASSNOTREG for the four; the game goes on to its DirectSound sink | XAudio2: C:\WINDOWS\SysWOW64\XAudio2_7.dll, MMDevApi.dll and AUDIOSES.DLL opened (original_files.txt lines 3240, 3243, 3251), no dsound.dll | audio_bridge.c, "Why DirectSound": XAudio2 calls guest code back on its own thread, and its 64-bit DLL exists only with the legacy DirectX runtime | none of rungs 3-8 (run A opened dsound.dll, MMDevApi.dll, AUDIOSES.DLL, lines 3111-3124 of its lifted_files.txt) |
| `RegisterDeviceNotificationW` (user32) | live_main.c:3814 | 0x116368b1 in 0x116366f0, the function of the MMDeviceEnumerator call above (run C: 1 call) | 0 with ERROR_SERVICE_NOT_ACTIVE: no notification is registered | not recorded | not recorded (the shim came with 1fc6895, 2026-11-28, without a stated reason) | none of rungs 3-8 |
| LoadLibraryA/W/ExA/ExW of nvapi.dll, nvapi64.dll, atiadlxx.dll, atiadlxy.dll, aticfx32.dll, aticfx64.dll, amdxc32.dll, CALibsWinExt.zintelunityrelease.dll | live_main.c:1305 (is_optional_absent_dll), used at 1323 and 1337 | nvapi.dll: named at 0x10002355, loaded through 0x10004b30; atiadlxx/atiadlxy: 0x11464df1/0x11464e02 and 0x11472cb9/0x11472cd2; aticfx32: 0x1145ee8e; CALibsWinExt: 0x101029cb (LoadLibraryA 0x101029d0) | NULL and ERROR_MOD_NOT_FOUND, without a search | C:\WINDOWS\SysWOW64\nvapi.dll opened (line 2919: this machine has NVIDIA's driver); atiadlxx.dll and atiadlxy.dll looked for along the PATH (2,112 lines from line 585), aticfx32.dll (96 lines), CALibsWinExt (48 lines from line 3108) | live.exe has no shim for these DLLs' exports; not found is what a machine without that vendor's driver answers | present, by its path (section "Windowed", hunk 3): the 3 original lines after the game's SetFullscreenState(FALSE), IDXGIAdapter::GetDesc and two 16-byte staging Buffers, which no lifted record has. Runs E and F execute 0x1146f690, which calls 0x10002ab0 (through 0x100023d0 and 0x10002320, whose L"nvapi.dll" goes to 0x10004b30), but never 0x100021e0 (run after a load), 0x100025f0 or 0x100026c0 (their live_cov.txt); the original's windowed runs open SysWOW64\nvapi.dll and the driver store's nvapi_impl.dll. Which code made each of the 3 lines is not established |
| setupapi.dll: `SetupDiGetClassDevsW`, `SetupDiEnumDeviceInterfaces`, `SetupDiGetDeviceInterfaceDetailW`, `SetupDiDestroyDeviceInfoList`, `SetupDiGetDeviceRegistryPropertyW` | rows live_main.c:4148-4152; SetupDiGetClassDevsW live_main.c:3940; sh_ret0 and sh_ret1 live_main.c:2955-2956 | not imported: taken with GetProcAddress by name from a module 0x100033e0 loads with LoadLibraryExW (0x10003457): SetupDiGetClassDevsW 0x10003483, SetupDiEnumDeviceInterfaces 0x100034a5, SetupDiGetDeviceInterfaceDetailW 0x100034c7, SetupDiDestroyDeviceInfoList 0x100034e9 (all in 0x100033e0; 0x100033e0 then compares with L"VEN_10DE" at 0x100035ef), DestroyDeviceInfoList also 0x100038c5 in 0x10003820, 0x100041ee in 0x10004110, 0x10004642 in 0x10004570; GetDeviceRegistryPropertyW 0x100038a3 in 0x10003820, 0x10004620 in 0x10004570 (run C: SetupDiGetClassDevsW 1) | GetClassDevs INVALID_HANDLE_VALUE with ERROR_NO_MORE_ITEMS; EnumDeviceInterfaces, GetDeviceInterfaceDetailW and GetDeviceRegistryPropertyW 0 (FALSE); DestroyDeviceInfoList 1 | C:\WINDOWS\SysWOW64\Setupapi.dll opened (original_files.txt line 2824); its answers not recorded | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8 |
| gdi32.dll: `D3DKMTOpenAdapterFromHdc`, `D3DKMTEscape` | rows live_main.c:4153-4154; sh_ret_nt_unsuccessful live_main.c:3949 | not imported: 0x11461670 loads L"gdi32.dll" (0x114616df) and takes D3DKMTEscape (0x1146170c) and D3DKMTOpenAdapterFromHdc (0x11461714) with GetProcAddress; it calls the latter at 0x114617b5 and, when the answer is negative (js at 0x114617bc), prints "ERROR: Could Not Get Primary Adapter Handle\n" (0x118c1c50, pushed at 0x114618e1, 0x10126ca0 called at 0x114618e6) and never calls D3DKMTEscape (run C: D3DKMTOpenAdapterFromHdc 1) | STATUS_UNSUCCESSFUL (0xc0000001) for both | not recorded (the Direct3D trace has no D3DKMT calls; the original's standard output is not recorded) | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8; run C's run log has the line (last_run.txt line 21), which is not a guest OutputDebugString message, so the menu rung does not read it |
| `waveInGetNumDevs`, `mixerGetDevCapsW`, `mixerOpen`, `mixerClose`, `mixerGetLineInfoW`, `mixerGetLineControlsW`, `mixerGetControlDetailsW`, `mixerSetControlDetails` (winmm) | rows live_main.c:4155-4162; sh_ret0 live_main.c:2955; sh_ret_mmsys_baddev live_main.c:3945 | 0x10f665a0: waveInGetNumDevs 0x10f665bc, mixerOpen 0x10f665f9, mixerGetDevCapsW 0x10f66622, mixerGetLineInfoW 0x10f6668c (through a register), mixerGetLineControlsW 0x10f66702, mixerClose 0x10f6672f; 0x10f85fc0: mixerOpen 0x10f85fe6, mixerGetControlDetailsW 0x10f8602a, mixerClose 0x10f86038; 0x10fb7330: mixerOpen 0x10fb7378, mixerSetControlDetails 0x10fb73d1, mixerClose 0x10fb73db (run C: none called) | waveInGetNumDevs 0 (no recording device); the mixer calls MMSYSERR_BADDEVICEID (2) | not recorded | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8 |
| d3d9.dll: `D3DPERF_BeginEvent`, `D3DPERF_EndEvent`, `D3DPERF_SetMarker`, `D3DPERF_GetStatus` | rows live_main.c:4196-4197; sh_ret0 live_main.c:2955 | BeginEvent thunk 0x1168353b from 0x11475b20 in 0x11475af0; EndEvent thunk 0x11683541 from 0x11475b30; GetStatus thunk 0x1168354d from 0x11475b40; SetMarker thunk 0x11683547 from 0x11475b80 in 0x11475b50 (run C: none called) | 0 | not recorded; original_files.txt has no d3d9.dll line | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8 |
| d3d9.dll: `Direct3DCreate9Ex`; com: `IDirect3D9#3` (RegisterSoftwareDevice) | rows live_main.c:4163 and 4166; shims live_main.c:2609 and 2623 | Direct3DCreate9Ex: not imported, its name pushed for GetProcAddress at 0x11462559 in 0x11462540, which loads L"d3d9.dll" (0x11462541) and calls Direct3DCreate9 through thunk 0x11683535 at 0x11462585; IDirect3D9#3 a COM slot, not traced (run C: neither called) | Direct3DCreate9Ex: E_NOINTERFACE and NULL, so that the game takes Direct3DCreate9 (the shim's comment); RegisterSoftwareDevice: E_NOTIMPL | not recorded; original_files.txt has no d3d9.dll line | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8 |
| com: `IDirectInput8W#4` (EnumDevices) | row live_main.c:4183; shim live_main.c:2739 | a COM slot, not traced (run C: not called) | DI_OK without calling the guest's callback: no device is enumerated | not recorded | not recorded (1fc6895, 2026-11-28) | none of rungs 3-8 |
| com: `IDirectInputDevice8W#13` (SetCooperativeLevel) | row live_main.c:4194; shim live_main.c:2836 (the flags at 2838) | COM slot calls of 0x100f3ba0, which sets the keyboard to DISCL_NONEXCLUSIVE, DISCL_FOREGROUND and DISCL_NOWINKEY and the mouse to DISCL_NONEXCLUSIVE and DISCL_FOREGROUND, and of 0x10115170, which switches the mouse to DISCL_EXCLUSIVE and back (live_input.c, its header) (run C: 2 calls) | passed with DISCL_EXCLUSIVE replaced by DISCL_NONEXCLUSIVE | not recorded | not stated in the shim; live_input.c says the runner keeps the mouse non-exclusive | none of rungs 3-8 |
| WS2_32.dll, offline: `#23` (socket), `#1` (accept), `#2` (bind), `#3` (closesocket), `#4` (connect), `#5` (getpeername), `#6` (getsockname), `#7` (getsockopt), `#10` (ioctlsocket), `#13` (listen), `#16` (recv), `#17` (recvfrom), `#18` (select), `#19` (send), `#20` (sendto), `#21` (setsockopt), `#22` (shutdown), `#151` (__WSAFDIsSet), `#52` (gethostbyname), `getaddrinfo`, `freeaddrinfo`, `#116` (WSACleanup); and `#115` (WSAStartup), `#57` (gethostname) | rows live_main.c:4087-4102; shims socket live_main.c:3025, wsa_enotsock 3030, ret0 2955, gethostbyname 2976, getaddrinfo 2969, freeaddrinfo 2975, WSACleanup 2966, WSAStartup 2957, gethostname 2981 | outside libcurl: socket 0x10f4300a in 0x10f43000, 0x10fd6e2c in 0x10fd6d80, 0x10fd7fd0 in 0x10fd7fb0, 0x10fd8886 in 0x10fd8800, 0x10fd9829 in 0x10fd9810; accept 0x100f3b57 in 0x100f3b40, 0x10f43976 in 0x10f438d0; bind 0x100f61db in 0x100f61d0, 0x10f43031 in 0x10f43000; closesocket 36 sites from 0x10c937bc in 0x10c937b0 to 0x11716554; connect 0x100f74f8 in 0x100f74f0; ioctlsocket 0x10114f7b in 0x10114f60, 0x10f43050 in 0x10f43000; listen 0x10102909 in 0x10102900, 0x10f4305f in 0x10f43000; recv 10 sites from 0x10113536 in 0x10113510 to 0x10fd99b1; recvfrom 0x101135b5 in 0x10113590; select 0x10f431bd, 0x10f4338c, 0x10f43426 in 0x10f43130, 0x10f43954 in 0x10f438d0; send 0x10114751 in 0x10114740, 0x10f4346f and 0x10f434c1 in 0x10f43130, 0x10f43754 and 0x10f4380c in 0x10f43700, 0x10f43b18 in 0x10f438d0; sendto 0x101147a8 in 0x10114780; setsockopt 0x10114fcc in 0x10114fb0, 0x10f439b4 in 0x10f438d0; shutdown 0x10f42fd5 in 0x10f42fc0; getsockopt 0x10f433b4 in 0x10f43130; gethostbyname 0x10101567 in 0x10101560, 0x10f42dd3 in 0x10f42d40; WSACleanup 0x10c937da in 0x10c937b0, 0x10c939aa in 0x10c93980, 0x10f42f7f in 0x10f42f00; WSAStartup 0x10f42db0 in 0x10f42d40; gethostname 0x10f42dc3 in 0x10f42d40, 0x10fd7c55 in 0x10fd7c40, 0x10fd7d02 in 0x10fd7ca0; in libcurl: socket 2, accept 1, bind 5, closesocket 2, connect 1, getpeername 1, getsockname 6, getsockopt 3, ioctlsocket 1, listen 1, recv 3, recvfrom 1, select 2, send 7, sendto 9, setsockopt 6, __WSAFDIsSet 9, getaddrinfo 1, freeaddrinfo 1, WSACleanup 3, WSAStartup 2, gethostname 1 (run C: socket 21, ioctlsocket 21, recv 47,340, WSAStartup 1, getaddrinfo 1; the count line's `#2` and `#6` are ambiguous with oleaut32's) | socket INVALID_SOCKET with WSAENETDOWN; the other socket calls SOCKET_ERROR with WSAENOTSOCK; __WSAFDIsSet 0; gethostbyname NULL and getaddrinfo WSAHOST_NOT_FOUND (11001); freeaddrinfo and WSACleanup 0; WSAStartup 0 with a WSADATA of version 2.2 and no Winsock started; gethostname "localhost" | not recorded (no watcher records network calls) | the runner has no network (openssl_shims.c, its header) | none of rungs 3-8 |
| LIBEAY32.dll and SSLEAY32.dll (OpenSSL): SSLEAY32 `#74` SSL_load_error_strings, `#183` SSL_library_init, `#12` SSL_CTX_new, `#75` SSL_new, `#8` SSL_CTX_free, `#48` SSL_free, `#31` SSL_SESSION_free; LIBEAY32 `#3212` OPENSSL_add_all_algorithms_noconf, `#298` EVP_cleanup, `#2604` CRYPTO_cleanup_all_ex_data, `#224` ERR_free_strings, `#254` ERR_remove_state, `#222` ERR_clear_error, `#227` ERR_get_error, `#248` ERR_peek_error | rows openssl_shims.c:58-72; ossl_none, ossl_zero, ossl_one openssl_shims.c:75-77 | as openssl_shims.c's header gives them: start-up 0x10f2d380, 0x10f2d385, 0x10f2d38f in curl_ossl_init 0x10f2d380; exit 0x10f2d290, 0x10f2d295, 0x10f2d29a, 0x10f2d2a1; SSL_CTX_new 0x10f2ee30; SSL_new 0x10f2dbf2, 0x10f2f11b; SSL_CTX_free 0x10f2d2f1, 0x10f2ee27; SSL_free 0x10f2d2da, 0x10f2d5f5, 0x10f2dc41, 0x10f2f110; SSL_SESSION_free 0x10f2d4f0, 0x10f2ebb0; ERR_clear_error 0x10f2d590, 0x10f2ea9a, 0x10f2f335; ERR_get_error 0x10f2d60e, 0x10f2ec62, 0x10f2f1bf, 0x10f2f208, 0x10f2f3bf; ERR_peek_error 0x10f2ee40 (run C: `#74`, `#183` and `#3212` 1 each) | SSL_library_init 1; SSL_CTX_new, SSL_new, ERR_get_error and ERR_peek_error 0 (NULL, no error); the rest nothing | not recorded | a libcurl that never connects (the runner has no network) sets up no OpenSSL; the game's 32-bit OpenSSL DLLs cannot be loaded into the 64-bit process | none of rungs 3-8 |
| `RegOpenKeyExW`, `RegOpenKeyExA`, `RegOpenKeyA` (advapi32), and `RegCreateKeyExW` below: the registry view | live_main.c:3958, 3964, 3970 (3976) | RegOpenKeyA 13 sites, all HKCU (0x80000001): "Software\The Creative Assembly\Launcher\214950" (0x117e2e7c) at 0x10cc3720 in 0x10cc3590, 0x10cd5b78 in 0x10cd5b60, 0x11303b7b in 0x11303a90, 0x113048cb in 0x113048b0, 0x11302ce2 in 0x11302cc0, 0x11303d58 in 0x11303a90, 0x11303dd2 in 0x11303db0, 0x1130422d in 0x11303e70; that or "Software\The Creative Assembly\Rome2" (0x117e2eac) at 0x113048fb, 0x11302d0e, 0x11303d80, 0x11303dfe; a key built with "\mods" (0x1189bf84, pushed at 0x11304296) at 0x113042bd in 0x11303e70; RegOpenKeyExW 0x100fcd6b in 0x100fcc80: HKCU "Software\The Creative Assembly" (0x11741fb0), and by name with GetProcAddress (0x10003a9e in 0x10003a30, 0x10003c38 in 0x10003bd0) under HKLM for "SOFTWARE\Khronos\Vulkan\Drivers" and "SOFTWARE\Khronos\OpenCL\Vendors" (0x100048c9 and 0x100048d1 in 0x10004720), KEY_READ (0x20019 at 0x10003caa); RegOpenKeyExA 0x100020b0 in 0x10002092: HKLM, the key at [0x119ebd70], "SOFTWARE\Classes\CLSID\{FE750200-B72E-11d9-829B-0050DA1A72D3}\ServerBinary" (0x1190ba30), KEY_READ; and 0x100d4fd7 in 0x100d4f90, root and key from its 8 callers (0x100d5507 to 0x100d58bc), not traced (run C: RegOpenKeyExA 9, RegOpenKeyA 4, RegOpenKeyExW 1 and 1, the count line lists it twice) | opened with KEY_READ whatever the guest asks, in a 64-bit process: without KEY_WOW64_32KEY a key under HKLM\SOFTWARE is read in the 64-bit view, where the 32-bit original was given the WOW6432Node view | not recorded. On this machine (reg query /reg:32 and /reg:64, 2026-12-01) the two views read the same for every key named above: HKCU\Software\The Creative Assembly the same text in both (/s, 9,719 characters); the three HKLM keys absent in both | the shims read the host's registry; the view was not chosen | none of rungs 3-8 (the same keys in both views) |
| `RegSetValueExW`, `RegSetValueExA`, `RegDeleteValueA` (advapi32) | live_main.c:3996-3998 | RegSetValueExW 0x1011e5d0 in 0x1011e5a0, 0x1011e634 in 0x1011e620, 0x1011f40f, 0x1011f4af in 0x1011f490; RegSetValueExA 0x11303d99 in 0x11303a90, 0x11303e56 in 0x11303db0, 0x11304967 in 0x113048b0; RegDeleteValueA 0x1130485d in 0x11303e70 | ERROR_SUCCESS, nothing written | its exports of HKCU\Software\The Creative Assembly before and after the run are the same (launch.txt: "registry: no difference between the exports before and after"); writes elsewhere not recorded | no run may edit the registry | none seen (run A: RegDeleteValueA 1 call, no RegSetValueEx) |
| `RegCreateKeyExW` (advapi32) | live_main.c:3976 | 0x100f1220 in 0x100f11f0, 0x100f129f in 0x100f1280 | the key opened for reading when it exists, else a stand-in key whose values read as ERROR_FILE_NOT_FOUND | as above | as above | none seen (run A: 3 calls) |
| `ChangeDisplaySettingsW` (user32) | live_main.c:3789 | 0x100f6936 in 0x100f6930 (lpDevMode NULL: the registry's mode) | DISP_CHANGE_SUCCESSFUL, not passed to Windows, one "[display]" line | not recorded | no run may change the desktop's display mode | not called in run A |
| `SetCursorPos` (user32) | live_main.c:3864 | 0x10cb6068 in 0x10cb6060 | 1, the pointer not moved | not recorded | the host's pointer is the user's | not called in run A |
| SystemParametersInfoW SPI_SETMOUSETRAILS (user32) | live_main.c:1720 in 1704 | 0x100df341 (0, after SPI_GETMOUSETRAILS at 0x100df337 kept the setting at 0x119f3854); 0x100e0777 and 0x100e1a35 (put back the kept value) | 1, the desktop's setting unchanged (SPI_GETMOUSETRAILS goes through) | not recorded | the setting is the desktop's | not compared (run A: 2 calls) |
| IDXGIFactory::CreateSwapChain (d3d11_bridge.c) | d3d11_bridge.c:2178 | 0x11474056 in 0x11473fa0: Windowed = byte [edi+0x1bbc] != 0, Flags 2 (DXGI_SWAP_CHAIN_FLAG_ALLOW_MODE_SWITCH) | a full-screen description is created windowed on the game's window; the game gets DXGI's answer to that | Windowed=0, answered 087a0001 (2026-11-30); in the windowed runs the game asks Windowed=1 itself | no run may change the display mode (d3d11_bridge.c, "the desktop's display mode") | present, against the 2026-11-30 record: the CreateSwapChain call line, Windowed=0 answered 087a0001 against Windowed=1 answered 0. Against the windowed runs none: runs E and F ask what the original asked, the bridge changes nothing ("display mode requests: 0") and the call lines are the same. DXGI's description of the swap chain it built ("create SwapChain") is not changed by the policy: the 2026-11-28 record, whose full-screen request reached DXGI, has run C's line |
| IDXGISwapChain::SetFullscreenState(TRUE) (d3d11_bridge.c) | d3d11_bridge.c:2338 | 0x11479d5c | 887a0022 (DXGI_ERROR_NOT_CURRENTLY_AVAILABLE) without calling DXGI | the same answer, from DXGI | as above | present: the original's SetFullscreenState line is not in the lifted record (DXGI did not get the call); the guest got the same answer on both sides. The IDXGIAdapter::GetDesc and two 16-byte staging Buffer lines after it in the original's record are not DXGI's work for this call: in the 2026-11-28 record DXGI got the call, answered 887a0022, and wrote none of them (below); in the windowed runs, where the game makes no SetFullscreenState(TRUE) and both sides make the same SetFullscreenState(FALSE), they follow it in the original's records only (section "Windowed", hunk 3) |
| IDXGISwapChain::ResizeTarget (d3d11_bridge.c) | d3d11_bridge.c:2386 | a COM slot, not traced (run C: not called) | passed to DXGI only for a swap chain DXGI reports windowed; else refused with a "[display]" line | not recorded | as above | none |
| IDXGIFactory::MakeWindowAssociation (d3d11_bridge.c) | d3d11_bridge.c:2162; b11_no_alt_enter d3d11_bridge.c:2041 | (window, 6) at 0x11469ad8 | passed with DXGI_MWA_NO_ALT_ENTER added (6 has it already); and the bridge makes one more, (window, 2), right after every CreateSwapChain | (window, 6) only | DXGI's own Alt+Enter must not make the swap chain full-screen either | present: one more "MakeWindowAssociation(hWnd=h Flags=2)" line |

## The runner's own model: constant answers

| Import | Shim | Callers in empire.retail.dll | live.exe answers | What Windows answers | Why |
|---|---|---|---|---|---|
| `GetProcessHeap`, `HeapDestroy`, `HeapSetInformation`, `HeapValidate`, `GlobalUnlock` (kernel32) | live_main.c:1030, 1038, 1039, 1040, 1499 | GetProcessHeap 0x100fcda7 and 0x100fcdcf in 0x100fcc80 (through a register), 0x116b5734 (in no inventory function); HeapSetInformation 0x100fcddb in 0x100fcc80; HeapValidate: its import read at 0x10115d8e (in no inventory function); HeapDestroy: not imported and not named in the image; GlobalUnlock 0x100fc6f9 in 0x100fc680, 0x100fe1fb, 0x10105b3f in 0x10105a20, 0x11302dcc in 0x11302d70 (run C: GetProcessHeap 3, HeapSetInformation 1, HeapValidate 1) | GetProcessHeap 0x00010000; HeapDestroy, HeapSetInformation and HeapValidate 1 with nothing done; GlobalUnlock 0 | the process heap's handle; the operation's result on that heap | the guest's heap is the runner's own allocator (galloc and gfree in the guest's low 4 GiB), with one handle |
| `FreeLibrary` (kernel32) | live_main.c:1345 | 25 sites: 22 outside libcurl from 0x1000207a in 0x10002070 to 0x116de10a, among them 0x114616bf in 0x11461670; 3 in libcurl (run C: 2 calls) | 1, the module stays loaded | TRUE, and the module is unloaded at its last reference | the runner's module model keeps every module it loaded for the guest |

## Equal answers: constants that are Windows' own

| Import | Shim | Callers in empire.retail.dll | live.exe answers | Why it is what the original got |
|---|---|---|---|---|
| `GetCurrentProcess` (kernel32) | live_main.c:656 | 195 sites from 0x1000478e in 0x10004720 to 0x116d7a32 (run C: 4 calls) | 0xffffffff | the pseudo-handle Windows' GetCurrentProcess returns |
| `GetCurrentThread` (kernel32) | live_main.c:657 | 0x10126d1a in 0x10126d00, 0x11369383 in 0x11369040, 0x11381413 in 0x113812d0 (run C: 56 calls) | 0xfffffffe | the pseudo-handle Windows' GetCurrentThread returns |
| `IsDebuggerPresent` (kernel32) | live_main.c:665 | 0x100f638c in 0x100f6220, 0x100fe5ee, 0x101145d0, 0x1168495a in 0x11684883, 0x11687935 in 0x1168783d (run C: not called) | 0 | what Windows answers a process no debugger is attached to; no record says one was attached to the original (launch.txt: run_original.py started it, pid 22508) |
| `IsWow64Process` (kernel32) | live_main.c:1389 | not imported: its name pushed for GetProcAddress at 0x10104d1c in 0x10104cf0, 0x10115768 in 0x10115730, 0x10004770 in 0x10004720 (run C: 3 calls) | TRUE, and TRUE in *Wow64Process | what Windows answers a 32-bit process on 64-bit Windows |

## Calls that end the run

Where the original goes on, live.exe stops the run with a line naming the call. None was reached in runs A, B or C.

| Import | Shim | Callers in empire.retail.dll | When |
|---|---|---|---|
| MessageBoxW, MessageBoxA (user32) | live_main.c:1728, 1741 | MessageBoxW 0x100df31b in 0x100df270, 0x100f74d1 in 0x100f74c0, 0x1144647b in 0x11446170, 0x114466cc in 0x114464d0, 0x101033d1 and 0x101033e9 in 0x101032a0 (through a register); MessageBoxA 0x10123eec and 0x10123fcf in 0x10123e40, 0x10125763 in 0x101254a0 | every call: the text is printed and the run ends (the guest is answered IDCANCEL) |
| IGameExplorer#3, #4, #5 (AddGame, RemoveGame, UpdateGame) | rows live_main.c:4110-4111; shim live_main.c:2597 | COM slots of the object entry_point 0x100edd70 creates (CoCreateInstance 0x100ede22, CLSID at 0x1173f838 pushed at 0x100ede1d, IID at 0x1173f848 pushed at 0x100ede14); not traced (run C: IGameExplorer#6 VerifyAccess 1 and #2 Release 1, passed to the host's object) | every call: the runner does not change the game's Windows registration |
| SystemParametersInfoW, actions other than the SPI_GET ones it passes and SPI_SETMOUSETRAILS | live_main.c:1722-1724 | as above | an action the shim does not know |
| CreateFileA/W and the other write paths through write_allowed | live_main.c:2217-2229 | CreateFileA 0x1010493f in 0x101048f0, 0x10104bb9 in 0x10104b60, 0x10104ce4 in 0x10104cc0, 0x11302fed; CreateFileW 7 sites from 0x10104a1c in 0x101049d0 to 0x116bd4e6 | a write outside `--profile`, unless `--allow-writes 1` |
| ReadFile, WriteFile with an OVERLAPPED | live_main.c:2255, 2269 | not traced | not implemented |
| CoCreateInstance and QueryInterface of an interface without a COM bridge | live_main.c:2539, 2559 | as above | the host created the object, but the guest could not use it |
| IDirectInputDevice8W#11 (SetDataFormat) | live_main.c:2831 | as above | a data format other than the keyboard's (256 bytes) and the mouse's (16 or 20) |
| any import without a row | live_main.c:4903 | | "import without a shim: DLL!name (called from ...)" |

## The present rung's other lines

Run C's present part differs from the original's by 14 original lines against 7 lifted (3 hunks of thread 1 through
the first Present: replace original[75:85] / lifted[75:79], delete original[90:94], insert lifted[256:259], indices of
the part). Four come from the full-screen rows above, two on each side: the original's CreateSwapChain call line
(Windowed=0, answered 087a0001) and its SetFullscreenState line, against run C's CreateSwapChain call line (Windowed=1,
answered 0) and the bridge's MakeWindowAssociation(Flags=2).

The other 12 original and 5 lifted lines are not made by the policy. The 2026-11-28 record is a lifted run whose
full-screen request reached DXGI: CreateSwapChain Windowed=0 answered 87a0001 and SetFullscreenState answered 887a0022
by DXGI, the original's two lines exactly. It has no provenance: the builds of live.exe and lifted.dll that made it,
its command line and its window's foreground are not recorded (its 087a0001, DXGI_STATUS_OCCLUDED, says its window was
occluded at CreateSwapChain, as the original's was). Through the first Present (260 lines, one thread) it differs:

- from run C in 2 hunks, the three policy lines only: its CreateSwapChain call line against run C's and run C's
  MakeWindowAssociation(Flags=2), and its SetFullscreenState line, which run C's record has not. Its "create
  SwapChain" line is run C's.
- from the original in 3 hunks, 12 original lines against 5: replace original[75:84] / lifted[75:77], delete
  original[91:94], insert lifted[256:259], the lines below.

Those lines, class condition (a difference of the two programs on this Windows), cause not established:

- before the CreateSwapChain call, 9 original lines: create Adapter, create Output (\\.\DISPLAY1), create Buffer
  (Width=512, BindFlags=4), create Texture3D (32x32x32, Format=10, BindFlags=40), four create Texture2D (2560x1440,
  BindFlags=40: two Format=28, two Format=10) and its create SwapChain; against 2 lifted lines: create Texture2D
  (2560x1440, Format=28, BindFlags=32, MiscFlags=8) and its create SwapChain.
- after SetFullscreenState, 3 original lines: IDXGIAdapter::GetDesc and two create Buffer (Usage=3, Width=16,
  CPUAccessFlags=65536).
- before the first Present, 3 lifted lines: create Adapter, create Output, create Texture2D (2560x1440, Format=87,
  BindFlags=40, MiscFlags=2).
- The two "create SwapChain" lines both say Windowed=true, SwapEffect=0, Flags=2, 2560x1440; they differ in
  BackbufferCount 2/1, ActualSwapEffect 4/0, WinFlipProxyBufferCount 2/0, ProxyWidth and ProxyHeight 2560x1440/0x0,
  WinSwapEffectUpgradeReason 1/2, GameConfigStoreApp true/false and InternalDisplay 0/2 (original/lifted; the two
  lifted records alike).

Towards a cause: DXGI gave the original's swap chain a flip-model proxy and says GameConfigStoreApp=true for it.
HKCU\System\GameConfigStore\Children has an entry whose MatchedExeFullPath is the Steam install's Rome2.exe
(C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe) and none naming live.exe (read
2026-12-01). Whether Windows matched the original's X:\decompilation\Total War Rome II\Rome2.exe to that entry, and
whether that is what made these lines, is not established. The bridge creates no resource of its own (its only
CreateBuffer and CreateTexture2D calls forward the guest's) and the guest's calls around these lines are the same on
both sides, so the lines are taken as DXGI's own; which DXGI path made each is not established. Run C's record has
four IDXGIAdapter::GetDesc lines before the swap chain while its game made no IDXGIAdapter::GetDesc call (its counts:
IDXGIAdapter1#10=1, no IDXGIAdapter#8), so the record holds DXGI's own calls as well as the game's.

Each line with the call it was made in. scripts/lift/d3d_attribute.py reads the trace a record was made of (its
lines checked to be the record's) and gives each create line the DXGI calls open on its thread, and each call line
the DXGI calls made inside it; it reads the trace only, outside observation, so it holds for the original as for
live.exe. `d3d_attribute.py present` on the original's trace (original_20261130_210657.etl, pid 22508) and on run C's
(pid 16380) and run D's (lifted_20261201_185204.etl, pid 13060) gives the same three hunks for C and D:

- original[75:84], all 9 made in the game's IDXGIFactory::CreateSwapChain, the Output inside its own
  IDXGIAdapter::EnumOutputs; that call made IDXGIAdapter::GetDesc, IDXGIAdapter::EnumOutputs, IDXGIOutput::GetDesc,
  IDXGIFactory::GetWindowAssociation, IDXGISwapChain::SetFullscreenState and IDXGISwapChain::GetFullscreenState
  inside it. Lifted[75:77] (Texture2D MiscFlags=8, SwapChain) are made in its CreateSwapChain, which made
  IDXGIAdapter::GetDesc and IDXGIFactory::GetWindowAssociation inside it.
- original[91:94]: IDXGIAdapter::GetDesc, a call the game made itself, and the two 16-byte Buffers, made in no DXGI
  call (a Direct3D 11 call, which the providers do not report as one, or other work on that thread).
- lifted[256:259], all 3 made in the first IDXGISwapChain::Present, the Output inside its own EnumOutputs.

DXGI's own events in the traces (the informational events record() leaves out), in the original's CreateSwapChain
in this order: GetMultiplaneOverlayCaps of \\.\DISPLAY1's output, the Buffer and the Texture3D, SetColorSpace1
(ColorSpace=1), CreateEffect (EffectType=1, EffectId {86a913e9-e4be-4c38-b2d2-f76b10dff3c8}, HResult 0), the four
Texture2D, two IDXGIResource_CreateSharedHandle, BindBackBuffersToDwm (BackbufferCount=2), DWMRedirection
(NewRedirected=true), then the SwapChain with EffectsEnabledMask 0x2 and ProxyFormat=10, all within the call's 12 ms.
In run C's and run D's CreateSwapChain: right after
GetDesc, DXGI's JournalEntry "Failed to find an output for the swapchain" (0x80004005), no EnumOutputs, the Texture2D,
the SwapChain with EffectsEnabledMask 0x0, and the same JournalEntry again; the first Present then enumerates the
output. So the 9 original and 3 lifted lines were made while a call of the game's into DXGI was open, among DXGI's
own events; that the game's code made none of them (through its window procedure, say) is not shown by the traces,
which hold no window messages, though the lifted run of the same code makes no Texture3D in its whole record
(3,117 lines in run C) and the original makes this one only. What made DXGI take the one path for Rome2.exe and the
other for live.exe is not established; what the records hold of it:

- the "create SwapChain" fields DXGI reports for its decision: GameConfigStoreApp true/false,
  WinSwapEffectUpgradeReason 1/2, InternalDisplay 0/2 (original/lifted).
- a stand-in program of another name, port/lifted_live/test_d3d_probe.c built 32-bit and 64-bit and watched on
  2026-11-30 (X:\Sandbox\aeterna-k-orig\generated\lifted\d3d_watch_selftest, the 32-bit run's record
  test_d3d_probe_20261130_215533.txt, pid 2176): GameConfigStoreApp=false, WinSwapEffectUpgradeReason=2,
  InternalDisplay=2 and EffectsEnabledMask 0x0 in both builds, and the same "Failed to find an output" JournalEntry
  in the 32-bit one (its window is never shown and its SwapEffect is 1, so its conditions are not the game's). So a
  32-bit dxgi.dll does not by itself give the original's path.
- DLLs opened by the original and not by run C, run D or the 32-bit stand-in (original_files.txt):
  NvPresent32.dll (NVIDIA's driver store), dcomp.dll and Microsoft.Internal.WarpPal.dll (SysWOW64).
- read-only, 2026-12-01: HKCU\Software\Microsoft\DirectX\UserGpuPreferences has "X:\decompilation\Total War Rome
  II\Rome2.exe" = "AutoHDREnable=2097;" and the global DirectXUserGlobalSettings = "SwapEffectUpgradeEnable=1;
  AutoHDREnable=1;", and no value naming this lane's live.exe.
- the window's foreground is not it: run D, whose window stayed behind like the original's, has run C's lines.

Records of the two under the same per-program condition would need the original started without its per-program
treatment, or live.exe given it. The first is lane p-orig's (only it launches Rome2.exe; for instance from a game
mirror, whose path is not the one the UserGpuPreferences value names); the second would need a registry edit, which no
run may make, or live.exe run under the name Rome2.exe, which NVIDIA App watches (it rewrote the owner's Rome II
settings at the original's launch) and the owner's game-launch monitor watches. Neither was done.

## Windowed: the original's runs of 2026-12-01 against runs E and F

Lane p-orig launched the original to the menu twice on 2026-12-01 (run_original.py; runs 20261201_195137 and
20261201_203345, records in X:\Sandbox\aeterna-k\records\runs\<stamp>\records, conditions in
X:\Sandbox\aeterna-k\records\conditions_<stamp>.json), each on an empty -sptest profile holding only
scripts\preferences.script.txt, the 23 bytes "gfx_fullscreen false;" CR LF (SHA-256 ff9e95d4...). In both the game
asked CreateSwapChain for Windowed=1 BufferCount=1, DXGI made it windowed, SetFullscreenState was called only with
FALSE, the window "ROME 2" was style 0x94000000, 3840x2160, DPI awareness 0 and never the foreground, and the display
mode did not change. The original's own noise, `rung_noise.py <195137 records> <203345 records> --role original`
(X:\Sandbox\aeterna-k\records\rung_noise_original_20261201_195137_20261201_203345.json): every record as the rungs
reduce it the same (Direct3D before the device 73 lines, through it 74, through the first Present 265, the 36 packs,
mods.log.txt 108, gfx.log.txt 13, the windows 1, the log through the banner 1,405); only the whole Direct3D record
differs, by a repeat count (1,688 lines against 1,685).

Runs E and F (the runs table) put the same 23 bytes into their empty profile, at
<profile>\The Creative Assembly\Rome2\scripts\preferences.script.txt (watch_lifted.py `--preferences-from`, made from
the conditions file's lines and checked against its SHA-256, read back as written; conditions.json
preferences_at_start). The lifted game then asked for the same swap chain itself: its CreateSwapChain call line is the
original's, character for character, and the bridge changed no request ("display mode requests: 0 answered without a
change").

Each pair compared by compare_rungs.py's checks and milestones.d3d_check (folders generated/lifted/rung_compare/<pair>
of this lane's checkout, each holding one original run's records and one lifted run's):

| Rung | E and F, each against 195137 and against 203345 (four pairs) |
|---|---|
| vfs | same in all four: mods.log.txt 108 lines, the first opens of 36 packs |
| adapters | same in all four: 73 lines; gfx.log.txt 13 lines the same |
| device | same in all four: 74 lines |
| window | same in all four: 1 window |
| present | not the same in any: 259 lines against 265, the same 4 hunks in each (below) |
| menu | same in all four: 1,403 lines, 2 left out of the original's by STEAM_API_RULE |

Against the 2026-11-30 record E and F give the same, but for present: 259 lines against 267 (that record's
full-screen request; the section above). The lifted noise, `rung_noise.py <E records> <F records> --role lifted`
(generated/lifted/rung_compare/rung_noise_lifted_E_F.json): every part the same, and the whole records too (Direct3D
1,197 lines each, the log 1,404 lines each). So no difference below is the noise of either side: both original runs
and both lifted runs have it.

The present rung's hunks, attributed with `d3d_attribute.py present` on 195137's trace (original_20261201_203001.etl,
pid 31708) against E's (lifted_20261201_212247.etl, pid 12308), and on 203345's (original_20261201_204843.etl, pid
23824) against E's and against F's (lifted_20261201_220408.etl, pid 23476): the same hunks, line for line, in all three
(generated/lifted/rung_compare/present_*.txt). 12 original lines against 6 lifted, each decided:

1. replace original[75:84] / lifted[75:77]. Original: 9 lines made inside the game's IDXGIFactory::CreateSwapChain
   (create Adapter; create Output, inside its own EnumOutputs; create Buffer 512 bytes BindFlags=4; create Texture3D
   32x32x32; four create Texture2D 2560x1440 BindFlags=40, two Format=28, two Format=10; its create SwapChain).
   Lifted: create Texture2D (Format=28, BindFlags=32, MiscFlags=8) and its create SwapChain, made in its
   CreateSwapChain. The game's call is the same on both sides; the fields of "create SwapChain" that differ are
   DXGI's own: BackbufferCount and ActualBufferCount 2/1, ActualSwapEffect 4/0, WinFlipProxyBufferCount 2/0,
   ProxyWidth x ProxyHeight 2560x1440/0x0, ProxyFormat 10/0, BackbufferHandles and FenceHandle given/0,
   WinSwapEffectUpgradeReason 1/2, GameConfigStoreApp true/false, InternalDisplay 0/2 (original/lifted).
   Class: condition, Windows' per-program treatment of the process (the section above: the GameConfigStore entry, the
   UserGpuPreferences value, a stand-in program of another name getting live.exe's fields). Not equalised: from a lane it
   needs a registry edit, which no run may make, or a run of one program under the other's name or path.
2. insert lifted[78]: IDXGIFactory::MakeWindowAssociation(hWnd=h Flags=2), the bridge's own call right after every
   CreateSwapChain (b11_no_alt_enter). Class: declared asymmetry, the MakeWindowAssociation row. The game's own call
   that follows it, MakeWindowAssociation(window, 6) at 0x11469ad8 (original[85], lifted[79]), already has
   DXGI_MWA_NO_ALT_ENTER; leaving the bridge's call out would leave Alt+Enter to DXGI between the two calls, so it is
   the owner's decision on the row, not a lane's.
3. delete original[89:92]: IDXGIAdapter::GetDesc, a call at the top level of the game's thread, and two create Buffer
   (Usage=3, Width=16, CPUAccessFlags=65536) made in no DXGI call, right after the game's SetFullscreenState(FALSE),
   which both sides make. Class: declared asymmetry, the nvapi.dll row, by the path the records show, with the maker of
   each line not established:
   - the game's call at 0x11469d6e, in 0x11469850 after its MakeWindowAssociation(window, 6) at 0x11469ad8 and its
     IDXGISwapChain::GetBuffer at 0x11469afc (the original's lines 85 and 86; that call passes buffer 0 and the IID at
     0x1190b9ec, the record's {6f15aaf2-d208-4e89-9ab4-489535d34f9c}), goes to 0x1146f770, which calls 0x1146f690;
     0x1146f690 calls 0x10002ab0, which loads L"nvapi.dll" (0x100023d0, 0x10002320, 0x10004b30), and on success
     0x100025f0 and 0x100026c0, which ask nvapi.dll's "nvapi_QueryInterface" (taken by 0x100021e0 with
     GetProcAddress after the load) for 0xf951a4d1 and 0x4b708b54 and call what it gives; 0x100026c0 passes on
     0x1146f690's first argument. work/funcid_w2_agents.tsv (0x1146f690) names the two
     GetDisplayDriverVersion and D3D_GetCurrentSLIState.
   - the coverage of runs E and F (generated/lifted/live/live_cov.txt of each, kept as generated/lifted/rung_compare/
     live_cov_L1.txt and live_cov_L2.txt, the same counts in both): 0x1146f770, 0x1146f690, 0x10002ab0, 0x100023d0,
     0x10002320 and 0x10004b30 executed; 0x100021e0 (run only after a load), 0x100025f0 and 0x100026c0 never.
     live.exe answers that LoadLibrary NULL.
   - the original's windowed runs opened C:\WINDOWS\SysWOW64\nvapi.dll and the driver store's nvapi_impl.dll
     (original_files.txt of 195137, lines 3366-3372; of 203345, lines 3333-3337).
   - the other call of 0x1146f770 on this Windows, 0x11461670, goes to gdi32's D3DKMT functions (the gdi32 row), of
     which the trace holds no event.
   The file-open record has no times and the trace no call stacks, so that these 3 lines are NVAPI's work on the
   game's device is not shown. live.exe cannot load the 32-bit nvapi.dll; giving the guest NVAPI (for instance through
   the host's nvapi64.dll) would be new work and a change of the row.
4. insert lifted[255:258]: create Adapter, create Output (inside its own EnumOutputs) and create Texture2D (2560x1440,
   Format=87, BindFlags=40, MiscFlags=2), all made inside the first IDXGISwapChain::Present. Class: condition, as 1:
   the original's DXGI made its Adapter and Output inside CreateSwapChain (hunk 1); live.exe's logged "Failed to find
   an output for the swapchain" there and enumerated the output at the first Present (the section above).

So the present rung is not compared, and nothing a lane may do makes it pass: hunks 1 and 4 need the per-program
condition equalised (above) or an owner decision on lines DXGI makes inside the game's calls; hunk 2 an owner decision
on the bridge's MakeWindowAssociation; hunk 3 one on the nvapi.dll row. No comparison rule was changed.

## Rungs 3-8 against the original's record

Run C's records (generated/lifted/d3d_watch, with the original's copied in byte for byte) and its run log, as
scripts/lift/milestones.py takes them; port/lifted_live/verify_rungs.json holds the result with the SHA-256 of every
record read. Runs A and B give the same results. Run D, made in the original's conditions (above), was read the same
way on lane p-rungs (`milestones.build` on its checkout and records, nothing written; verify_rungs.json is not its):
vfs, window and menu are compared there, present is not; adapters, device and gfx as for C. Runs E and F, on the
windowed runs' preferences, against both windowed runs of the original and against the 2026-11-30 record (section
"Windowed"; `milestones.build` and compare_rungs' checks, nothing written): the same, vfs, adapters, device, window and
menu compared, present not.

Run-to-run noise, lifted: B against C (`rung_noise.py runs/20261201_020155/records runs/20261201_022424/records
--role lifted`), every part the rungs compare is the same: Direct3D before the device (73 lines), through the device
(74), through the first Present (260), the first opens of the 36 packs, mods.log.txt (108 lines), gfx.log.txt (13),
the windows as first seen (2), the log through the first-frame banner (1,403). The whole Direct3D records differ
after the first Present (3,110 lines against 3,117, first at call 288). A against B: the same parts the same. E
against F: every part and both whole records the same. So none of the differences below is lifted run-to-run noise.
The original's noise, measured on its two windowed runs of 2026-12-01 (section "Windowed"): every compared part the
same, the whole Direct3D record differing only by a repeat count. So none is the original's noise either.

A condition of every rung: the command line (`GetCommandLineA` row above). The original ran with -sptest, the lifted
runs without it; the image's one use of it names the profile folder (Rome2_autotest against Rome2). It is seen in no
compared part.

| Rung | Compared | Differences, by class | What it takes |
|---|---|---|---|
| vfs | yes in runs D, E and F; no in A, B and C | run D (game folder: the checkout's mirror, real folders and hard links, no reparse point): none, mods.log.txt 108 lines and the first opens of the 36 packs the same. Runs E and F, against both windowed runs of the original and the 2026-11-30 record: none. Runs A, B and C: condition (the game folder reached through a junction): 1. mods.log.txt is the same (108 lines). The lifted record's first data\boot.pack line is one line of the junction's path with no line of its target after it, the pattern an attribute query through a junction makes (a probe of this machine, 2026-12-01, three times each: GetFileAttributesA through the worktree's junction, one line; on X:\decompilation\Total War Rome II itself, none; CreateFileA, two lines and one). The image's GetFileAttributesA("data\boot.pack") is 0x100ff880 called at 0x1011ff3c. Without that one line the 36 first opens are in the original's order. | for the ladder: a watched run in the original's conditions in the checkout that records it (`game_mirror.py build`, then `watch_lifted.py --menu --original-conditions`); a record made through the junction still differs by its one line |
| adapters | yes | none (73 lines; gfx.log.txt 13 lines the same) | |
| device | yes | none (74 lines) | |
| window | yes in runs D, E and F; no in A, B and C | run D (the window behind, as the original's: the BringWindowToTop row): none, the game's window "ROME 2" and its two IME windows as the original's, no DIEmWin. Runs E and F, against both windowed runs (whose window is the 2026-11-30 record's: style 0x94000000, 3840x2160, DPI awareness 0) and that record: none. Runs A, B and C: condition (the foreground): 1, DirectInput's DIEmWin window (its thread's default IME window is left out by the rule). The game's window "ROME 2" is the same in every compared field with `--dpi-aware 0` (style 0x94000000, 3840x2160, DPI awareness 0) | for the ladder: a watched run with `--behind` (in `--original-conditions`) from a launcher that cannot set the foreground itself; where it can, run_log.behind holds LockSetForegroundWindow, which no run has tested yet |
| present | no | 3 hunks, 14 original lines against 7 lifted. Declared asymmetry (the CreateSwapChain, SetFullscreenState and MakeWindowAssociation rows): 4 lines, 2 original (CreateSwapChain Windowed=0 answered 087a0001; SetFullscreenState answered 887a0022 by DXGI) and 2 lifted (CreateSwapChain Windowed=1 answered 0; the bridge's MakeWindowAssociation Flags=2). Condition, cause not established: 12 original and 5 lifted lines, which the 2026-11-28 lifted record, made with the full-screen request passed to DXGI, has too (the section above). Run D, in the original's conditions as far as a lane can make them, has run C's 3 hunks line for line: 9 original lines made inside the game's CreateSwapChain beside DXGI's own CreateEffect, SetColorSpace1 and DWM redirection events, 3 lifted lines inside the first Present (the section above). Against the 2026-11-30 record runs E and F differ the same way (259 lines against 267). Against both windowed runs of the original (runs E and F, section "Windowed"), where the game asks the same swap chain on both sides: 4 hunks, 12 original lines against 6 lifted, the full-screen lines gone. Condition (per-program DXGI treatment): 9 original and 2 lifted lines in the game's CreateSwapChain, 3 lifted lines in the first Present. Declared asymmetry: 1 lifted line, the bridge's MakeWindowAssociation(Flags=2). Declared asymmetry by its path (the nvapi.dll row), the maker of each line not established: 3 original lines after SetFullscreenState(FALSE) | records of the two programs under the same per-program condition, which a lane cannot make (a registry edit is not allowed; a run of one program under the other's name or path), or an owner decision on the lines DXGI makes inside the game's calls; and owner decisions on the MakeWindowAssociation and nvapi.dll rows. No one of these alone makes the rule pass |
| menu | yes (runs A to F against the 2026-11-30 record; E and F against both windowed runs too) | declared asymmetry (SteamAPI_Init): 1 message of 2 lines, steam_api.dll's "[S_API FAIL] SteamAPI_Init() failed; no appID found." and its second line, left out of the original's log by the owner's decision of 2026-12-01 (compare_rungs.py STEAM_API_RULE, whose comparison text counts the lines it left out and says where they were); the other 1,403 lines are the same | |

## Not done

- A run-log line per `_BinkOpen@8` with its path (the survey item's step). The call at 0x1158f3ff pushes the flags
  0x800400 and the dword at [eax], eax being what the virtual call at 0x1158f3f5 (`call [eax+0x2c]`) returned;
  whether that dword is a path is not established from the image, so a shim that printed it as one could print
  anything. Run C made 3 _BinkOpen@8 calls.
- The callers of COM slots marked "not traced" above.
- The method rows of d3d11_bridge.c and audio_bridge.c are not held by the test (they are generated wrappers that
  forward); the bridge's deviating rows are the four above.
