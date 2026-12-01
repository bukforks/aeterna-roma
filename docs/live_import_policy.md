# live.exe's answers that differ from the original's: the asymmetry ledger

Where live.exe (port/lifted_live) deliberately answers the guest otherwise than Windows and the game's own DLLs answered
Rome2.exe, and what each answer does to the rungs that compare the two (scripts/lift/compare_rungs.py,
milestones.d3d_check). Every caller address is an instruction of empire.retail.dll (the pinned build, sha256
d0d9805f...); every "original" fact is from the records of its one run, `Rome2.exe -sptest` on 2026-11-30
(X:\Sandbox\aeterna-k\records: original.txt, original_files.txt, original_windows.txt, original_log.txt,
runs\20261130_210657\launch.txt). The lifted side is three watched menu runs of 2026-12-01 made by
scripts/lift/watch_lifted.py on lane m-rungs, each on an empty profile, kept under
generated/lifted/d3d_watch/runs/<stamp>/ (records/ and last_run.txt):

| Run | Started | Command | live.exe | First frame | Kept as |
|---|---|---|---|---|---|
| A | 01:48 | `watch_lifted.py --menu --dpi-aware 0 --fresh-profile` | 2fe63e79... | 135 s | 20261201_014647 |
| B | 02:20 | `watch_lifted.py --menu --dpi-aware 0 --front 0 --fresh-profile` | 1c3ce384... | 134 s | 20261201_020155 |
| C | 02:24 | the same as B | 1c3ce384... | 135 s | 20261201_022424 |

lifted.dll ea4d5b08... in all three; client area 2560x1440, the display mode unchanged, 0 frames occluded. A run's
import counts are its run log's "imports called" line. A row is a policy, not a defect: changing one is an owner
decision.

| Import | Callers | live.exe answers | The original, in its records | Why | Shows in |
|---|---|---|---|---|---|
| SetProcessDPIAware (user32) | none: no byte of Rome2.exe or empire.retail.dll names it or dpiAware, and Rome2.exe has no manifest | live_main.c display_start: called first thing in main, unless `--dpi-aware 0` | its window has DPI awareness 0 and is 3840x2160 in screen pixels; its swap chain is 2560x1440 (the 150% desktop as an unaware program sees it) | the runner's choice, so that the game sees the desktop's real pixels; comparison runs pass `--dpi-aware 0` | window (dpiawareness, client), present (sizes) |
| BringWindowToTop (user32) | 0x1011508f in 0x10115080, right after ShowWindow (0x100e9f7c) | passed on; on the first call for the game's window the runner also calls SetForegroundWindow (live_input.c inp_bring_to_front), unless `--front 0` | its launcher could not pass it the foreground right (launch.txt: "AllowSetForegroundWindow: Windows error 5"); no DIEmWin window in original_windows.txt; CreateSwapChain answered 087a0001 (DXGI_STATUS_OCCLUDED) and SetFullscreenState 887a0022 (DXGI_ERROR_NOT_CURRENTLY_AVAILABLE) | scripted input and timing need the window in front | window: the lifted runs' window records have DirectInput's "DIEmWin" (and its thread's IME window), which DirectInput 8 makes on a device's first Acquire that succeeds; the game's devices ask DISCL_FOREGROUND (live_input.c), and Acquire of such a device of a window that is not the foreground one is refused (80070005) and makes none (measured with a 64-bit probe: a hidden window's keyboard at 0x16 and 0x6 refused, no DIEmWin; at DISCL_BACKGROUND acquired, DIEmWin made; the 32-bit DirectInput the original used was not probed). `--front 0` does not keep the window behind: in runs B and C Windows gave it the foreground on the game's own BringWindowToTop, and DIEmWin was there again |
| SteamAPI_Init (steam_api.dll) | 0x10fdf0b1 | 0, and no text (live_main.c SteamAPI_Init) | it failed there too, and steam_api.dll wrote "[S_API FAIL] SteamAPI_Init() failed; no appID found.\nEither launch the game from Steam, or put the file steam_appid.txt ..." (original_log.txt line 5); that text is in steam_api.dll (file offsets 0x1cc91-0x1ce15) and in neither Rome2.exe nor empire.retail.dll | Steam is a third-party client this port does not run | menu: those are 2 of the original's 1,405 lines |
| Bink (binkw32.dll), every import | _BinkOpen@8 at 0x1158f3ff | 0 (no movie) for each; _BinkGetError@0 the text "Bink video disabled" | nothing of Bink: no .bik or .bk2 open and no Bink line | the binkw32.dll beside the game is a 32-bit third-party DLL, which a 64-bit process cannot load | none of rungs 3-8 (run A: _BinkOpen@8 3 calls) |
| CoCreateInstance (ole32): XAudio2 2.7 and its debug class, CLSID_DirectSound, MMDeviceEnumerator | XAudio2 0x1166c503, MMDeviceEnumerator 0x116367c4 (its failure is skipped, 0x116367cc) | REGDB_E_CLASSNOTREG; the game goes on to its DirectSound sink, CLSID_DirectSound8 at 0x1166bd78, which is created on the host and bridged (audio_bridge.c) | XAudio2: C:\WINDOWS\SysWOW64\XAudio2_7.dll, MMDevApi.dll and AUDIOSES.DLL opened (original_files.txt lines 3240, 3243, 3251), no dsound.dll | audio_bridge.c, "Why DirectSound": XAudio2 calls guest code back on its own thread, and its 64-bit DLL exists only with the legacy DirectX runtime | none of rungs 3-8 (run A opened dsound.dll, MMDevApi.dll, AUDIOSES.DLL, lines 3111-3124 of its lifted_files.txt) |
| LoadLibraryA/W/ExW of nvapi.dll, nvapi64.dll, atiadlxx.dll, atiadlxy.dll, aticfx32.dll, aticfx64.dll, amdxc32.dll, CALibsWinExt.zintelunityrelease.dll | nvapi.dll: named at 0x10002355, loaded through 0x10004b30; atiadlxx/atiadlxy: 0x11464df1/0x11464e02 and 0x11472cb9/0x11472cd2; aticfx32: 0x1145ee8e; CALibsWinExt: 0x101029cb (LoadLibraryA 0x101029d0) | NULL and ERROR_MOD_NOT_FOUND, without a search (live_main.c is_optional_absent_dll) | C:\WINDOWS\SysWOW64\nvapi.dll opened (line 2919: this machine has NVIDIA's driver); atiadlxx.dll and atiadlxy.dll looked for along the PATH (2,112 lines from line 585), aticfx32.dll (96 lines), CALibsWinExt (48 lines from line 3108) | live.exe has no shim for these DLLs' exports; not found is what a machine without that vendor's driver answers | none of rungs 3-8 |
| RegSetValueExW, RegSetValueExA, RegDeleteValueA (advapi32) | RegSetValueExW 0x1011e5d0, 0x1011e634, 0x1011f40f, 0x1011f4af; RegSetValueExA 0x11303d99, 0x11303e56, 0x11304967; RegDeleteValueA 0x1130485d | ERROR_SUCCESS, nothing written | not recorded (no watcher records the registry) | no run may edit the registry | none seen (run A: RegDeleteValueA 1 call, no RegSetValueEx) |
| RegCreateKeyExW (advapi32) | 0x100f1220, 0x100f129f | the key opened for reading when it exists, else a stand-in key whose values read as ERROR_FILE_NOT_FOUND | not recorded | as above | none seen (run A: 3 calls) |
| ChangeDisplaySettingsW (user32) | 0x100f6936 in 0x100f6930 (lpDevMode NULL: the registry's mode) | DISP_CHANGE_SUCCESSFUL, not passed to Windows, one "[display]" line | not recorded | no run may change the desktop's display mode | not called in run A |
| SetCursorPos (user32) | 0x10cb6068 in 0x10cb6060 | 1, the pointer not moved | not recorded | the host's pointer is the user's | not called in run A |
| SystemParametersInfoW SPI_SETMOUSETRAILS (user32) | 0x100df341 (0, after SPI_GETMOUSETRAILS at 0x100df337 kept the setting at 0x119f3854); 0x100e0777 and 0x100e1a35 (put back the kept value) | 1, the desktop's setting unchanged (SPI_GETMOUSETRAILS goes through) | not recorded | the setting is the desktop's | not compared (run A: 2 calls) |
| IDXGIFactory::CreateSwapChain (d3d11_bridge.c) | 0x11474056 in 0x11473fa0: Windowed = byte [edi+0x1bbc] != 0, Flags 2 (DXGI_SWAP_CHAIN_FLAG_ALLOW_MODE_SWITCH) | a full-screen description is created windowed on the game's window; the game gets DXGI's answer to that | Windowed=0, answered 087a0001 | no run may change the display mode (d3d11_bridge.c, "the desktop's display mode") | present: see below |
| IDXGISwapChain::SetFullscreenState(TRUE) (d3d11_bridge.c) | 0x11479d5c | 887a0022 (DXGI_ERROR_NOT_CURRENTLY_AVAILABLE) without calling DXGI | the same answer, from DXGI, followed by an IDXGIAdapter::GetDesc line and two 16-byte staging Buffer lines | as above | present: those four lines are not in the lifted record; the guest got the same answer on both sides, and the record holds DXGI's own GetDesc calls (run C's game made no IDXGIAdapter::GetDesc call and one IDXGIAdapter1::GetDesc1, its import counts IDXGIAdapter1#10=1 and no IDXGIAdapter#8, yet its record has four IDXGIAdapter::GetDesc lines before the swap chain), so the three are taken as DXGI's own work for the call |
| IDXGIFactory::MakeWindowAssociation (d3d11_bridge.c) | (window, 6) at 0x11469ad8 | passed with DXGI_MWA_NO_ALT_ENTER added (6 has it already); and the bridge makes one more, (window, 2), right after every CreateSwapChain (b11_no_alt_enter) | (window, 6) only | DXGI's own Alt+Enter must not make the swap chain full-screen either | present: one more "MakeWindowAssociation(hWnd=h Flags=2)" line |

The present rung's other differences follow from the windowed swap chain: the lines DXGI writes for its own work
differ. The original's full-screen swap chain was turned into a flip-model one with a proxy (its "create SwapChain"
line: ActualSwapEffect=4, WinFlipProxyBufferCount=2, ProxyWidth=2560, ProxyHeight=1440, WinSwapEffectUpgradeReason=1,
GameConfigStoreApp=true), with DXGI's own Adapter, Output, Buffer, Texture3D and four Texture2D lines before it;
the lifted one is a windowed one (ActualSwapEffect=0, BackbufferCount=1, WinSwapEffectUpgradeReason=2,
GameConfigStoreApp=false), with one Texture2D (2560x1440, BindFlags 32) before it and an Adapter, an Output and a
shared Texture2D (2560x1440, format 87, BindFlags 40, MiscFlags 2) before its first Present. The bridge creates no
resource of its own (its only CreateBuffer and CreateTexture2D calls forward the guest's), and the guest's calls
around them are the same on both sides. GameConfigStoreApp is Windows' own entry for Rome2.exe as a game, a condition
of the original's program that live.exe does not have. Which DXGI path made each of those lines is not established.

## Rungs 3-8 against the original's record

Run C's records (generated/lifted/d3d_watch, with the original's copied in byte for byte) and its run log, as
scripts/lift/milestones.py takes them; port/lifted_live/verify_rungs.json holds the result with the SHA-256 of every
record read. Runs A and B give the same results.

Run-to-run noise, lifted: B against C (`rung_noise.py runs/20261201_020155/records runs/20261201_022424/records
--role lifted`), every part the rungs compare is the same: Direct3D before the device (73 lines), through the device
(74), through the first Present (260), the first opens of the 36 packs, mods.log.txt (108 lines), gfx.log.txt (13),
the windows as first seen (2), the log through the first-frame banner (1,403). The whole Direct3D records differ
after the first Present (3,110 lines against 3,117, first at call 288). A against B: the same parts the same. So none
of the differences below is lifted run-to-run noise. The original's own noise is not measured: it has one record, and
X:\Sandbox\aeterna-k\records\run_original.blocked forbids another run.

| Rung | Compared | Differences, by class | What it takes |
|---|---|---|---|
| vfs | no | condition (the game folder reached through a junction): 1. mods.log.txt is the same (108 lines). The lifted record's first data\boot.pack line is one line of the junction's path with no line of its target after it, the pattern an attribute query through a junction makes (a probe of this machine, 2026-12-01, three times each: GetFileAttributesA through the worktree's junction, one line; on X:\decompilation\Total War Rome II itself, none; CreateFileA, two lines and one). The image's GetFileAttributesA("data\boot.pack") is 0x100ff880 called at 0x1011ff3c. Without that one line the 36 first opens are in the original's order. | a lifted record of a run whose game folder is not a junction (lanes run from a junction to the canonical install, and none may run in X:\decompilation), or an owner decision that a record through a junction is read as one of the folder itself; the rule as it stands cannot pass for a lane |
| adapters | yes | none (73 lines; gfx.log.txt 13 lines the same) | |
| device | yes | none (74 lines) | |
| window | no | condition (the foreground): 1, DirectInput's DIEmWin window (its thread's default IME window is left out by the rule). The game's window "ROME 2" is the same in every compared field with `--dpi-aware 0` (style 0x94000000, 3840x2160, DPI awareness 0) | records of the two in the same foreground condition: a lifted run whose window stays behind (`--front 0` is not enough, see BringWindowToTop above) or a record of the original whose window was in front (a new run of the original, which run_original.blocked forbids) |
| present | no | 3 hunks, 14 original lines against 7 lifted. Declared asymmetry, the guest's calls (the full-screen rows above): 4 lines, CreateSwapChain (Windowed=0 answered 087a0001, against Windowed=1 answered 0), SetFullscreenState (not passed to DXGI), MakeWindowAssociation(Flags=2) (the bridge's own). DXGI's description of the swap chain it built: 1 pair of "create SwapChain" lines (the windowed swap chain; GameConfigStoreApp true against false is a condition, Windows' entry for Rome2.exe). DXGI's own creates and calls: 11 original lines (Adapter, Output, Buffer, Texture3D and four Texture2D before the swap chain; GetDesc and two staging Buffers after SetFullscreenState) and 4 lifted (a Texture2D before the swap chain; Adapter, Output and a shared Texture2D before the first Present), which follow from the windowed swap chain | an owner decision on how this rung compares a bridge that never asks DXGI for full-screen (for instance the guest's own calls only); with the policy as it is the rule cannot pass |
| menu | no | declared asymmetry (SteamAPI_Init): 1 message of 2 lines, steam_api.dll's "[S_API FAIL] SteamAPI_Init() failed; no appID found." and its second line; the other 1,403 lines are the same | an owner decision to leave steam_api.dll's own messages out of the original's log (they are not the game's: the text is in steam_api.dll only) |
