/*
 * orig32.c - 32-bit observer of the original DLL's start-up: the reference
 * side of scripts/lift/compare_orig.py.
 *
 * Loads the game's own empire.retail.dll in a 32-bit process and writes
 *   <prefix>.trace  every call the DLL makes through its import table while
 *                   its entry runs DLL_PROCESS_ATTACH, as pairs of dwords:
 *                   RVA of the import-table slot, return address (rebased to
 *                   the preferred image base)
 *   <prefix>.mem    its writable sections when the entry returns and, for every
 *                   aligned dword in them, what kind of address its value is
 *                   (bits 0-1 of a class byte) and what kind of address it is
 *                   once decoded as the DLL's C runtime decodes a pointer
 *                   (bits 2-3, see decoded())
 *   <prefix>.valloc its VirtualAlloc calls with their results
 *   <prefix>.results the results of the main thread's calls of the imports
 *                   RESULTS names, as pairs of dwords: index of the call in
 *                   <prefix>.trace, result
 *   <prefix>.env    this process's executable path, command line, stack base
 *                   and ESP at the DLL entry, which the lifted run is given
 *                   so both see the same strings and stack addresses
 *
 * The DLL's code is unmodified; its import table points at stubs that record
 * the call and jump to the real function. The process ends without running
 * DLL_PROCESS_DETACH.
 *
 *   orig32 <game directory> <output prefix> <stop address> <profile folder>
 *
 * goes on past the DLL entry (compare_orig.py --entry): it calls the DLL's
 * entry_point export as Rome2.exe's WinMain (0x402250) does, recording as
 * before, and writes the .mem and .heap records when the main thread gets to
 * the stop address (a function entry, preferred-base address), with the dword
 * on top of the stack there (its caller's return address, rebased) in place of
 * the entry result; 0xffffffff when entry_point returns first. From the start
 * the process answers as Rome2.exe started from the game folder with no
 * arguments: GetModuleFileNameA/W of the executable give
 * "<game directory>\Rome2.exe", GetCommandLineA/W give that path in quotes,
 * and SHGetFolderPathW gives the profile folder for the four folders live.exe's
 * --profile stands for (CSIDL_APPDATA, CSIDL_LOCAL_APPDATA, CSIDL_PERSONAL,
 * CSIDL_COMMON_APPDATA), so the original writes where the lifted run does. The
 * .env file has the launcher's blocks and entry_point's ESP as a fourth line.
 *
 * In every form the original is confined as live.exe confines the lifted code:
 * an import call that would write a file or folder outside the profile folder
 * (none without one), write the registry, open a window or message box, start
 * a thread (but in the threads form) or process, or use the network ends the run
 * before the call is made (exit status 4, records written as for a stop address
 * not reached). The entry forms answer two of those as live.exe's shims do
 * instead (as_spi, as_create_key_w and the functions after it):
 * SystemParametersInfoW passes the actions that read through and changes no
 * setting, and the registry's write side opens keys for reading and writes
 * nothing. They answer GetProcessHeaps, Steam's initialisation, name lookups
 * (getaddrinfo, gethostbyname), the audio classes of CoCreateInstance, the
 * audio mixers and waveIn as live.exe does too (as_process_heaps,
 * as_steam_fails, as_getaddrinfo, as_co_create, as_mixer*).
 *
 *   orig32 <game directory> <output prefix> <stop address> <profile folder> threads
 *
 * is the threads form: the entry form, but the DLL may start threads
 * (as_create_thread: CreateThread passes, with an ordinal for each thread in
 * the order the calls succeed), and their import calls go to <prefix>.threads
 * by ordinal (the main thread's to <prefix>.trace as before, those of threads
 * the DLL did not start to <prefix>.others). It writes no .mem or .heap: the
 * threads go on changing memory while it would be read. Imports the DLL
 * resolves at run time (GetProcAddress) are neither recorded nor guarded, in
 * any form.
 *
 * The process declares itself DPI-aware before anything else, as live.exe does
 * (live_main.c, display_start), so the two sides see the same desktop metrics.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <intrin.h>
#include <mmsystem.h>
#include <shlobj.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>

#pragma comment(lib, "user32.lib") /* SetProcessDPIAware */
#pragma comment(lib, "advapi32.lib") /* RegOpenKeyExW (as_create_key_w) */

#define PREFERRED 0x10000000u
#define MAX_SLOTS 4096u
#define MAX_CALLS (16u << 20)
#define STUB 10u

typedef struct call_rec {
    uint32_t slot, ret;
} call_rec;

static uint8_t *g_base, *g_entry, *g_stubs, g_saved[5];
static uint32_t g_image_size, g_tid, g_nslots, g_skipped, g_ncalls, g_result = 0xffffffffu;
static volatile long g_other_thread; /* calls from other threads (<prefix>.others) */
static void *g_orig[MAX_SLOTS];
static uint32_t g_slot_rva[MAX_SLOTS];
static call_rec *g_calls;
static int g_logging;

static IMAGE_NT_HEADERS32 *nt_headers(void) { return (IMAGE_NT_HEADERS32 *)(g_base + ((IMAGE_DOS_HEADER *)g_base)->e_lfanew); }

/* VirtualAlloc is also recorded with its arguments and result (<prefix>.valloc: address, size, type, protection,
 * result per call), so the lifted run can be given the same address layout. The imports RESULTS names have their
 * result recorded (<prefix>.results: the call's index in <prefix>.trace, the result), as live.exe's --record does:
 * what the process chose (a kernel handle, a TLS index, a clock reading), which the code may store. Only imports that
 * always return to their caller and call no code of the DLL. */
#define MAX_VA 8192u
#define MAX_RESULTS 65536u
enum { CAPTURE_NONE, CAPTURE_VALLOC, CAPTURE_RESULT };
static const char *const RESULTS[] = {"CreateSemaphoreA", "TlsAlloc", "timeGetTime"}; /* = live_main.c's RESULTS */
static uint8_t g_capture[MAX_SLOTS], g_shadow_kind[16];
static uint32_t g_va[MAX_VA][5], g_nva, g_shadow[16], g_shadow_at[16], g_depth, g_res[MAX_RESULTS][2], g_nres;
/* <prefix>.others: the first calls from threads other than the main thread (and, in the threads form, other than the
 * threads the DLL started), as (thread id, slot RVA, return address). */
#define MAX_OTHER 4096u
static struct {
    uint32_t tid, slot, ret;
} g_others[MAX_OTHER];
/* The threads form (a sixth argument "threads"): the DLL may start threads (as_create_thread). Each thread it starts
 * has an ordinal, 1 for the first CreateThread call that succeeds, and <prefix>.threads holds their calls as
 * (ordinal, slot RVA, return address), each thread's in its order. */
#define MAX_THREADS 1024u
#define MAX_THREAD_CALLS (2u << 20)
static int g_threads_form;
static volatile long g_nthreads, g_ntcalls;
static volatile uint32_t g_thread_tid[MAX_THREADS]; /* by ordinal - 1 */
static struct thread_call {
    uint32_t ordinal, slot, ret;
} *g_tcalls;

/* The ordinal of the thread with this id, 0 when the DLL did not start it. No API call (log_call). */
static uint32_t thread_ordinal(uint32_t tid) {
    uint32_t i, n = (uint32_t)g_nthreads < MAX_THREADS ? (uint32_t)g_nthreads : MAX_THREADS;
    for (i = 0u; i < n; ++i) {
        if (g_thread_tid[i] == tid) {
            return i + 1u;
        }
    }
    return 0u;
}

/* What the original must not do (see the top of the file): the import's guard, by slot. */
enum { G_NONE, G_CREATE_A, G_CREATE_W, G_PATH0, G_PATH01, G_SHDIR, G_TEMPNAME, G_NEVER };
static uint8_t g_guard[MAX_SLOTS];
static const char *g_slot_name[MAX_SLOTS];
static wchar_t g_profile[MAX_PATH]; /* entry form: the profile folder, a full path; writes below it are allowed */
static uint32_t g_stop_va;          /* entry form: the stop address (preferred base); 0 in the DLL-init form */
static void finish(uint32_t result, unsigned code);

static int inside_profile(const wchar_t *path) {
    wchar_t full[MAX_PATH];
    size_t n = wcslen(g_profile);
    return path != NULL && n != 0u && GetFullPathNameW(path, MAX_PATH, full, NULL) - 1u < MAX_PATH - 1u
           && _wcsnicmp(full, g_profile, n) == 0 && (full[n] == L'\\' || full[n] == L'\0');
}
static int inside_profile_a(const char *path) {
    wchar_t wide[MAX_PATH];
    return path != NULL && MultiByteToWideChar(CP_ACP, 0, path, -1, wide, MAX_PATH) != 0 && inside_profile(wide);
}

/* Whether the call may go on; for one that may not, the run ends here. The rules are those of live.exe's file shims
 * (write_allowed, is_write, SHCreateDirectoryExW); registry writes, windows, threads and processes are never let
 * through. The last error is kept for a call that goes on. */
static void __cdecl guard_call(uint32_t slot, uint32_t ret, const uint32_t *args) {
    DWORD error = GetLastError(), attrs;
    int ok = 0;
    const uint32_t write = GENERIC_WRITE | GENERIC_ALL | FILE_WRITE_DATA | FILE_APPEND_DATA | DELETE;
    switch (g_guard[slot]) {
    case G_CREATE_A:
        ok = ((args[1] & write) == 0u && args[4] == OPEN_EXISTING) || inside_profile_a((const char *)(uintptr_t)args[0]);
        break;
    case G_CREATE_W:
        ok = ((args[1] & write) == 0u && args[4] == OPEN_EXISTING) || inside_profile((const wchar_t *)(uintptr_t)args[0]);
        break;
    case G_PATH0:
        ok = inside_profile((const wchar_t *)(uintptr_t)args[0]);
        break;
    case G_PATH01:
        ok = inside_profile((const wchar_t *)(uintptr_t)args[0]) && inside_profile((const wchar_t *)(uintptr_t)args[1]);
        break;
    case G_SHDIR: /* an existing folder is not written */
        attrs = GetFileAttributesW((const wchar_t *)(uintptr_t)args[1]);
        ok = (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u)
             || inside_profile((const wchar_t *)(uintptr_t)args[1]);
        break;
    case G_TEMPNAME: /* uUnique 0 creates the file */
        ok = args[2] != 0u || inside_profile((const wchar_t *)(uintptr_t)args[0]);
        break;
    default:
        break;
    }
    if (ok) {
        SetLastError(error);
        return;
    }
    g_logging = 0;
    printf("orig32: STOP: the original calls %s (from %08x), which this run does not let it do\n", g_slot_name[slot],
           ret - (uint32_t)(uintptr_t)g_base + PREFERRED);
    finish(0xffffffffu, 4u);
}

/* Integer code only (/arch:IA32) and no API calls, but for a guarded import: the caller's floating-point state and
 * last error stay as they are. Returns nonzero when the call's result is to be recorded too. A guarded call is
 * recorded before its guard ends the run, as live.exe records a call before its shim stops the run. */
static int __cdecl log_call(uint32_t slot, uint32_t ret, const uint32_t *args) {
    if (g_logging && __readfsdword(0x24) == g_tid) {
        if (g_ncalls < MAX_CALLS) {
            g_calls[g_ncalls].slot = g_slot_rva[slot];
            g_calls[g_ncalls].ret = ret - (uint32_t)(uintptr_t)g_base + PREFERRED;
        }
        ++g_ncalls;
    } else if (g_logging) {
        uint32_t tid = __readfsdword(0x24), ordinal = g_threads_form ? thread_ordinal(tid) : 0u, k;
        if (ordinal != 0u) {
            if ((k = (uint32_t)_InterlockedIncrement(&g_ntcalls) - 1u) < MAX_THREAD_CALLS) {
                g_tcalls[k].ordinal = ordinal;
                g_tcalls[k].slot = g_slot_rva[slot];
                g_tcalls[k].ret = ret - (uint32_t)(uintptr_t)g_base + PREFERRED;
            }
        } else if ((k = (uint32_t)_InterlockedIncrement(&g_other_thread) - 1u) < MAX_OTHER) {
            g_others[k].tid = tid;
            g_others[k].slot = g_slot_rva[slot];
            g_others[k].ret = ret - (uint32_t)(uintptr_t)g_base + PREFERRED;
        }
    }
    if (g_guard[slot] != G_NONE) {
        guard_call(slot, ret, args);
    }
    if (!g_logging || __readfsdword(0x24) != g_tid || g_capture[slot] == CAPTURE_NONE || g_depth == 16u
        || (g_capture[slot] == CAPTURE_VALLOC ? g_nva == MAX_VA : g_nres == MAX_RESULTS)) {
        return 0;
    }
    if (g_capture[slot] == CAPTURE_VALLOC) {
        g_va[g_nva][0] = args[0];
        g_va[g_nva][1] = args[1];
        g_va[g_nva][2] = args[2];
        g_va[g_nva][3] = args[3];
    }
    g_shadow_kind[g_depth] = g_capture[slot];
    g_shadow_at[g_depth] = g_ncalls - 1u;
    g_shadow[g_depth++] = ret;
    return 1;
}
static uint32_t __cdecl pop_return(uint32_t result) {
    --g_depth;
    if (g_shadow_kind[g_depth] == CAPTURE_VALLOC) {
        g_va[g_nva++][4] = result;
    } else {
        g_res[g_nres][0] = g_shadow_at[g_depth];
        g_res[g_nres++][1] = result;
    }
    return g_shadow[g_depth];
}

/* Where a recorded call returns to: notes the result, then goes on to the caller. */
static __declspec(naked) void after_return(void) {
    __asm {
        sub esp, 4
        pushad
        pushfd
        push eax
        call pop_return
        add esp, 4
        mov [esp + 36], eax
        popfd
        popad
        ret
    }
}

/* Entered from a stub with the slot number pushed above the caller's return address. */
static __declspec(naked) void common(void) {
    __asm {
        pushad
        pushfd
        lea ecx, [esp + 44]
        mov eax, [esp + 36]
        mov edx, [esp + 40]
        push ecx
        push edx
        push eax
        call log_call
        add esp, 12
        test eax, eax
        jz pass
        mov dword ptr [esp + 40], offset after_return
    pass:
        popfd
        popad
        xchg eax, [esp]
        mov eax, g_orig[eax * 4]
        xchg eax, [esp]
        ret
    }
}

/* The entry form's answers as Rome2.exe's: strings on the process heap, where Windows keeps a process's own. */
static char *g_exe_a, *g_cmd_a;
static wchar_t *g_exe_w, *g_cmd_w;
static HRESULT(WINAPI *g_real_folder)(HWND, int, HANDLE, DWORD, LPWSTR);

static int is_exe(HMODULE m) { return m == NULL || m == GetModuleHandleA(NULL); }
/* As live.exe's shims of the same names answer for the executable. */
static DWORD WINAPI as_module_file_a(HMODULE m, LPSTR out, DWORD n) {
    if (!is_exe(m)) {
        return GetModuleFileNameA(m, out, n);
    }
    if (n == 0u) {
        return 0u;
    }
    snprintf(out, n, "%s", g_exe_a);
    return (DWORD)strlen(out);
}
static DWORD WINAPI as_module_file_w(HMODULE m, LPWSTR out, DWORD n) {
    int k;
    if (!is_exe(m)) {
        return GetModuleFileNameW(m, out, n);
    }
    k = MultiByteToWideChar(CP_ACP, 0, g_exe_a, -1, out, (int)n);
    return k > 0 ? (DWORD)k - 1u : 0u;
}
static LPSTR WINAPI as_command_line_a(void) { return g_cmd_a; }
static LPWSTR WINAPI as_command_line_w(void) { return g_cmd_w; }
static HRESULT WINAPI as_folder_path(HWND w, int folder, HANDLE token, DWORD flags, LPWSTR out) {
    int f = folder & 0xff;
    if (f == CSIDL_APPDATA || f == CSIDL_LOCAL_APPDATA || f == CSIDL_PERSONAL || f == CSIDL_COMMON_APPDATA) {
        wcscpy(out, g_profile);
        return S_OK;
    }
    return g_real_folder(w, folder, token, flags, out);
}

/* SystemParametersInfoW as live.exe's shim answers it: the actions it reads pass through (with fWinIni 0, as there),
 * SPI_SETMOUSETRAILS succeeds without a call (the user's mouse-trail setting stays as it is), and any other action
 * ends the run as the shim's stop() ends live.exe's. */
static BOOL(WINAPI *g_real_spi)(UINT, UINT, PVOID, UINT);
static BOOL WINAPI as_spi(UINT action, UINT param, PVOID pv, UINT ini) {
    (void)ini;
    switch (action) {
    case SPI_GETMOUSETRAILS:
    case SPI_GETWORKAREA:
    case SPI_GETBEEP:
    case SPI_GETMOUSE:
    case SPI_GETBORDER:
    case SPI_GETKEYBOARDSPEED:
    case SPI_GETSCREENSAVETIMEOUT:
    case SPI_GETSCREENSAVEACTIVE:
    case SPI_GETKEYBOARDDELAY:
    case SPI_GETWHEELSCROLLLINES:
        return g_real_spi(action, param, pv, 0u);
    case SPI_SETMOUSETRAILS:
        return TRUE;
    default:
        g_logging = 0;
        printf("orig32: STOP: the original calls SystemParametersInfoW(action=0x%x), which live.exe's shim does not answer\n",
               action);
        finish(0xffffffffu, 4u);
        return FALSE;
    }
}

/* The registry's write side as live.exe's shims answer it: RegCreateKeyExW opens the key for reading only, and where
 * that fails hands out live.exe's FAKE_REG_KEY as a new key; a value set or deleted is not written and the call
 * succeeds; on that key a read finds nothing and a close succeeds. */
#define FAKE_REG_KEY 0x70f00001u
static LSTATUS(WINAPI *g_real_query_w)(HKEY, LPCWSTR, LPDWORD, LPDWORD, LPBYTE, LPDWORD);
static LSTATUS(WINAPI *g_real_query_a)(HKEY, LPCSTR, LPDWORD, LPDWORD, LPBYTE, LPDWORD);
static LSTATUS(WINAPI *g_real_close)(HKEY);
static LSTATUS WINAPI as_create_key_w(HKEY parent, LPCWSTR sub, DWORD reserved, LPWSTR cls, DWORD options, REGSAM sam,
                                      const LPSECURITY_ATTRIBUTES sa, PHKEY out, LPDWORD disposition) {
    HKEY key = NULL;
    (void)reserved, (void)cls, (void)options, (void)sam, (void)sa;
    if (RegOpenKeyExW(parent, sub, 0u, KEY_READ, &key) == ERROR_SUCCESS) {
        if (out != NULL) *out = key;
        if (disposition != NULL) *disposition = REG_OPENED_EXISTING_KEY;
        return ERROR_SUCCESS;
    }
    if (out != NULL) *out = (HKEY)(uintptr_t)FAKE_REG_KEY;
    if (disposition != NULL) *disposition = REG_CREATED_NEW_KEY;
    return ERROR_SUCCESS;
}
static LSTATUS WINAPI as_query_w(HKEY key, LPCWSTR name, LPDWORD reserved, LPDWORD type, LPBYTE data, LPDWORD size) {
    (void)reserved;
    return (uint32_t)(uintptr_t)key == FAKE_REG_KEY ? ERROR_FILE_NOT_FOUND : g_real_query_w(key, name, NULL, type, data, size);
}
static LSTATUS WINAPI as_query_a(HKEY key, LPCSTR name, LPDWORD reserved, LPDWORD type, LPBYTE data, LPDWORD size) {
    (void)reserved;
    return (uint32_t)(uintptr_t)key == FAKE_REG_KEY ? ERROR_FILE_NOT_FOUND : g_real_query_a(key, name, NULL, type, data, size);
}
static LSTATUS WINAPI as_set_value(HKEY key, LPCVOID name, DWORD reserved, DWORD type, const BYTE *data, DWORD size) {
    (void)key, (void)name, (void)reserved, (void)type, (void)data, (void)size;
    return ERROR_SUCCESS;
}
static LSTATUS WINAPI as_delete_value(HKEY key, LPCSTR name) {
    (void)key, (void)name;
    return ERROR_SUCCESS;
}
static LSTATUS WINAPI as_close_key(HKEY key) {
    return (uint32_t)(uintptr_t)key == FAKE_REG_KEY ? ERROR_SUCCESS : g_real_close(key);
}

/* GetProcessHeaps as live.exe's shim answers it: one heap, the process heap. This process has more (the system
 * DLLs' own; the DLL makes no HeapCreate call before it asks), and the code only validates each (0x10115d40, the
 * results not read), so a count of its own would add HeapValidate calls that say nothing about the code. */
static DWORD WINAPI as_process_heaps(DWORD n, PHANDLE heaps) {
    if (n >= 1u && heaps != NULL) {
        heaps[0] = GetProcessHeap();
    }
    return 1u;
}

/* The threads form's CreateThread: the thread is made suspended, given the next ordinal and then resumed unless the
 * caller asked for it suspended, so its first call (the DLL's thread attach) already has its ordinal. */
static HANDLE(WINAPI *g_real_create_thread)(LPSECURITY_ATTRIBUTES, SIZE_T, LPTHREAD_START_ROUTINE, LPVOID, DWORD, LPDWORD);
static HANDLE WINAPI as_create_thread(LPSECURITY_ATTRIBUTES sa, SIZE_T stack, LPTHREAD_START_ROUTINE start, LPVOID param,
                                      DWORD flags, LPDWORD id) {
    DWORD tid = 0u, error;
    HANDLE h = g_real_create_thread(sa, stack, start, param, flags | CREATE_SUSPENDED, &tid);
    if (h != NULL) {
        long n = _InterlockedIncrement(&g_nthreads);
        if ((uint32_t)n <= MAX_THREADS) {
            g_thread_tid[n - 1] = tid;
        }
        if (id != NULL) {
            *id = tid;
        }
        if ((flags & CREATE_SUSPENDED) == 0u) {
            error = GetLastError();
            ResumeThread(h);
            SetLastError(error);
        }
    }
    return h;
}

/* Steam, audio mixers and waveIn as live.exe's shims answer them: no Steam client (SteamAPI_Init and
 * SteamInternal_GameServer_Init fail, so nothing reaches the user's Steam), no mixer device (MMSYSERR_BADDEVICEID, so
 * no mixer setting is read or changed), no wave input device. */
static BOOL __cdecl as_steam_fails(void) { return FALSE; }

/* Name lookups as live.exe's offline Winsock shims answer them: no host is found (WSAHOST_NOT_FOUND, 11001), so no
 * name goes to a resolver. */
static int WINAPI as_getaddrinfo(const char *node, const char *service, const void *hints, void **res) {
    (void)node, (void)service, (void)hints;
    if (res != NULL) *res = NULL;
    SetLastError(11001u);
    return 11001;
}
static void *WINAPI as_gethostbyname(const char *name) {
    (void)name;
    SetLastError(11001u);
    return NULL;
}


/* CoCreateInstance as live.exe's shim answers it: the audio classes it refuses (XAudio2 2.7 and its debug build,
 * DirectSound, the MMDevice enumerator; the CLSIDs are live_main.c's) are not registered, so no audio engine starts;
 * any other class is created. */
static HRESULT(WINAPI *g_real_co_create)(REFCLSID, LPUNKNOWN, DWORD, REFIID, LPVOID *);
static HRESULT WINAPI as_co_create(REFCLSID clsid, LPUNKNOWN outer, DWORD ctx, REFIID iid, LPVOID *out) {
    static const GUID refused[] = {
        {0x5a508685, 0xa254, 0x4fba, {0x9b, 0x82, 0x9a, 0x24, 0xb0, 0x03, 0x06, 0xaf}},
        {0xdb05ea35, 0x0329, 0x4d4b, {0xa5, 0x3a, 0x6d, 0xea, 0xd0, 0x3d, 0x38, 0x52}},
        {0x47d4d946, 0x62e8, 0x11cf, {0x93, 0xbc, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00}},
        {0xbcde0395, 0xe52f, 0x467c, {0x8e, 0x3d, 0xc4, 0x57, 0x92, 0x91, 0x69, 0x2e}},
    };
    uint32_t i;
    for (i = 0u; i < sizeof refused / sizeof refused[0]; ++i) {
        if (memcmp(clsid, &refused[i], sizeof refused[i]) == 0) {
            if (out != NULL) *out = NULL;
            return REGDB_E_CLASSNOTREG;
        }
    }
    return g_real_co_create(clsid, outer, ctx, iid, out);
}
static UINT WINAPI as_wave_in_devs(void) { return 0u; }
static MMRESULT WINAPI as_mixer1(UINT_PTR a) {
    (void)a;
    return MMSYSERR_BADDEVICEID;
}
static MMRESULT WINAPI as_mixer3(UINT_PTR a, void *b, DWORD c) {
    (void)a, (void)b, (void)c;
    return MMSYSERR_BADDEVICEID;
}
static MMRESULT WINAPI as_mixer5(void *a, UINT b, DWORD_PTR c, DWORD_PTR d, DWORD e) {
    (void)a, (void)b, (void)c, (void)d, (void)e;
    return MMSYSERR_BADDEVICEID;
}

static const struct {
    const char *name;
    uint8_t guard;
} GUARDED[] = {
    {"CreateFileA", G_CREATE_A}, {"CreateFileW", G_CREATE_W}, {"CreateDirectoryW", G_PATH0}, {"DeleteFileW", G_PATH0},
    {"SetFileAttributesW", G_PATH0}, {"MoveFileExW", G_PATH01}, {"GetTempFileNameW", G_TEMPNAME},
    {"SHCreateDirectoryExW", G_SHDIR}, {"RegCreateKeyExW", G_NEVER}, {"RegSetValueExA", G_NEVER}, {"RegSetValueExW", G_NEVER},
    {"RegDeleteValueA", G_NEVER}, {"CreateWindowExW", G_NEVER}, {"CreateDialogIndirectParamW", G_NEVER},
    {"DialogBoxIndirectParamW", G_NEVER}, {"MessageBoxA", G_NEVER}, {"MessageBoxW", G_NEVER}, {"ShowWindow", G_NEVER},
    {"ChangeDisplaySettingsW", G_NEVER}, {"SystemParametersInfoW", G_NEVER}, {"SetCursorPos", G_NEVER},
    {"EmptyClipboard", G_NEVER}, {"SetClipboardData", G_NEVER}, {"CreateThread", G_NEVER}, {"CreateProcessW", G_NEVER},
    {"ShellExecuteA", G_NEVER}, {"ShellExecuteExA", G_NEVER}, {"GetOpenFileNameW", G_NEVER}, {"GetSaveFileNameW", G_NEVER},
    /* The network, which live.exe's Winsock shims keep offline: a socket, a name looked up. */
    {"WS2_32.dll#23", G_NEVER}, {"WS2_32.dll#52", G_NEVER}, {"getaddrinfo", G_NEVER},
};
/* Libraries none of whose imports the original may call: LDAP and Twitch reach the network. */
static const char *const GUARDED_DLLS[] = {"WLDAP32.dll", "twitchsdk_32_release.dll"};

/* A slot's guard, and in the entry form the answer that stands in for the import. name: the import's name, or for one
 * by ordinal "<dll>#<ordinal>". */
static void set_slot(uint32_t slot, const char *dll, const char *name) {
    uint32_t i;
    g_slot_name[slot] = name;
    for (i = 0u; i < sizeof GUARDED / sizeof GUARDED[0]; ++i) {
        if (strcmp(name, GUARDED[i].name) == 0) {
            g_guard[slot] = GUARDED[i].guard;
        }
    }
    for (i = 0u; i < sizeof GUARDED_DLLS / sizeof GUARDED_DLLS[0]; ++i) {
        if (_stricmp(dll, GUARDED_DLLS[i]) == 0) {
            g_guard[slot] = G_NEVER;
        }
    }
    if (g_stop_va == 0u) {
        return;
    }
    if (g_threads_form && strcmp(name, "CreateThread") == 0) {
        g_real_create_thread = (HANDLE(WINAPI *)(LPSECURITY_ATTRIBUTES, SIZE_T, LPTHREAD_START_ROUTINE, LPVOID, DWORD, LPDWORD))g_orig[slot];
        g_orig[slot] = (void *)as_create_thread;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "SteamAPI_Init") == 0 || strcmp(name, "SteamInternal_GameServer_Init") == 0) {
        g_orig[slot] = (void *)as_steam_fails;
    } else if (strcmp(name, "getaddrinfo") == 0) {
        g_orig[slot] = (void *)as_getaddrinfo;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "WS2_32.dll#52") == 0) { /* gethostbyname */
        g_orig[slot] = (void *)as_gethostbyname;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "CoCreateInstance") == 0) {
        g_real_co_create = (HRESULT(WINAPI *)(REFCLSID, LPUNKNOWN, DWORD, REFIID, LPVOID *))g_orig[slot];
        g_orig[slot] = (void *)as_co_create;
    } else if (strcmp(name, "waveInGetNumDevs") == 0) {
        g_orig[slot] = (void *)as_wave_in_devs;
    } else if (strcmp(name, "mixerClose") == 0) {
        g_orig[slot] = (void *)as_mixer1;
    } else if (strcmp(name, "mixerOpen") == 0) {
        g_orig[slot] = (void *)as_mixer5;
    } else if (strncmp(name, "mixer", 5) == 0) { /* mixerGetDevCapsW, mixerGetLineInfoW, ..., mixerSetControlDetails */
        g_orig[slot] = (void *)as_mixer3;
    }
    if (strcmp(name, "GetModuleFileNameA") == 0) {
        g_orig[slot] = (void *)as_module_file_a;
    } else if (strcmp(name, "GetModuleFileNameW") == 0) {
        g_orig[slot] = (void *)as_module_file_w;
    } else if (strcmp(name, "GetCommandLineA") == 0) {
        g_orig[slot] = (void *)as_command_line_a;
    } else if (strcmp(name, "GetCommandLineW") == 0) {
        g_orig[slot] = (void *)as_command_line_w;
    } else if (strcmp(name, "SHGetFolderPathW") == 0) {
        g_real_folder = (HRESULT(WINAPI *)(HWND, int, HANDLE, DWORD, LPWSTR))g_orig[slot];
        g_orig[slot] = (void *)as_folder_path;
    } else if (strcmp(name, "SystemParametersInfoW") == 0) {
        g_real_spi = (BOOL(WINAPI *)(UINT, UINT, PVOID, UINT))g_orig[slot];
        g_orig[slot] = (void *)as_spi;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "RegCreateKeyExW") == 0) {
        g_orig[slot] = (void *)as_create_key_w;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "RegSetValueExA") == 0 || strcmp(name, "RegSetValueExW") == 0) {
        g_orig[slot] = (void *)as_set_value;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "RegDeleteValueA") == 0) {
        g_orig[slot] = (void *)as_delete_value;
        g_guard[slot] = G_NONE;
    } else if (strcmp(name, "RegQueryValueExW") == 0) {
        g_real_query_w = (LSTATUS(WINAPI *)(HKEY, LPCWSTR, LPDWORD, LPDWORD, LPBYTE, LPDWORD))g_orig[slot];
        g_orig[slot] = (void *)as_query_w;
    } else if (strcmp(name, "RegQueryValueExA") == 0) {
        g_real_query_a = (LSTATUS(WINAPI *)(HKEY, LPCSTR, LPDWORD, LPDWORD, LPBYTE, LPDWORD))g_orig[slot];
        g_orig[slot] = (void *)as_query_a;
    } else if (strcmp(name, "RegCloseKey") == 0) {
        g_real_close = (LSTATUS(WINAPI *)(HKEY))g_orig[slot];
        g_orig[slot] = (void *)as_close_key;
    } else if (strcmp(name, "GetProcessHeaps") == 0) {
        g_orig[slot] = (void *)as_process_heaps;
    }
}

static void hook_imports(void) {
    IMAGE_DATA_DIRECTORY dir = nt_headers()->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    IMAGE_IMPORT_DESCRIPTOR *d = (IMAGE_IMPORT_DESCRIPTOR *)(g_base + dir.VirtualAddress);
    g_stubs = VirtualAlloc(NULL, MAX_SLOTS * STUB, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    for (; g_stubs != NULL && d->Name != 0u; ++d) {
        uint32_t *iat = (uint32_t *)(g_base + d->FirstThunk);
        const uint32_t *name = d->OriginalFirstThunk != 0u ? (const uint32_t *)(g_base + d->OriginalFirstThunk) : NULL;
        for (; *iat != 0u; ++iat, name += name != NULL) {
            MEMORY_BASIC_INFORMATION mbi;
            uint8_t *s = g_stubs + STUB * g_nslots;
            uint32_t rel = (uint32_t)((uint8_t *)common - (s + STUB));
            DWORD old;
            /* A slot that does not hold the address of code (a data import) is left alone. */
            if (g_nslots == MAX_SLOTS || VirtualQuery((void *)(uintptr_t)*iat, &mbi, sizeof mbi) == 0u || (mbi.Protect & 0xf0u) == 0u) {
                ++g_skipped;
                continue;
            }
            g_orig[g_nslots] = (void *)(uintptr_t)*iat;
            g_slot_rva[g_nslots] = (uint32_t)((uint8_t *)iat - g_base);
            if (name != NULL && (*name & 0x80000000u) == 0u) {
                const char *n = (const char *)(g_base + *name + 2u);
                uint32_t r;
                g_capture[g_nslots] = strcmp(n, "VirtualAlloc") == 0 ? CAPTURE_VALLOC : CAPTURE_NONE;
                for (r = 0u; r < sizeof RESULTS / sizeof RESULTS[0]; ++r) {
                    if (strcmp(n, RESULTS[r]) == 0) {
                        g_capture[g_nslots] = CAPTURE_RESULT;
                    }
                }
                set_slot(g_nslots, (const char *)(g_base + d->Name), n);
            } else {
                static char ordinal_names[MAX_SLOTS][48];
                if (name != NULL) {
                    snprintf(ordinal_names[g_nslots], sizeof ordinal_names[0], "%s#%u", (const char *)(g_base + d->Name), *name & 0xffffu);
                } else {
                    snprintf(ordinal_names[g_nslots], sizeof ordinal_names[0], "%s, an import of no name", (const char *)(g_base + d->Name));
                }
                set_slot(g_nslots, (const char *)(g_base + d->Name), ordinal_names[g_nslots]);
            }
            s[0] = 0x68u; /* push imm32 */
            memcpy(s + 1, &g_nslots, 4u);
            s[5] = 0xe9u; /* jmp rel32 */
            memcpy(s + 6, &rel, 4u);
            VirtualProtect(iat, 4u, PAGE_READWRITE, &old);
            *iat = (uint32_t)(uintptr_t)s;
            VirtualProtect(iat, 4u, old, &old);
            ++g_nslots;
        }
    }
}

typedef BOOL(WINAPI *dll_entry)(HINSTANCE, DWORD, LPVOID);
static char g_mem_path[MAX_PATH + 8];
static int g_mem_written;
static uint32_t g_entry_esp;
static int write_mem(const char *path);

static void poke_entry(const uint8_t *bytes) {
    DWORD old;
    VirtualProtect(g_entry, 5u, PAGE_EXECUTE_READWRITE, &old);
    memcpy(g_entry, bytes, 5u);
    VirtualProtect(g_entry, 5u, old, &old);
    FlushInstructionCache(GetCurrentProcess(), g_entry, 5u);
}

/* Runs in place of the DLL's entry the first time the loader calls it. */
static BOOL WINAPI hook_entry(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    BOOL r;
    poke_entry(g_saved);
    if (reason != DLL_PROCESS_ATTACH) {
        return ((dll_entry)g_entry)(inst, reason, reserved);
    }
    hook_imports();
    g_entry_esp = (uint32_t)(uintptr_t)&inst - 4u; /* where the loader's return address is */
    g_tid = GetCurrentThreadId();
    g_logging = 1;
    r = ((dll_entry)g_entry)(inst, reason, reserved);
    g_result = (uint32_t)r;
    if (g_stop_va == 0u) {
        g_logging = 0;
        /* Here, under the loader lock: a thread that starts later runs the DLL's thread-attach code and changes the data. */
        g_mem_written = write_mem(g_mem_path);
    }
    return r;
}

/* ntdll's loader notification: called once a DLL is mapped, before its imports are bound and its entry runs. */
typedef struct ustr {
    USHORT Length, MaximumLength;
    PWSTR Buffer;
} ustr;
typedef struct ldr_note {
    ULONG Flags;
    const ustr *FullDllName, *BaseDllName;
    PVOID DllBase;
    ULONG SizeOfImage;
} ldr_note;
typedef VOID(CALLBACK *ldr_fn)(ULONG reason, const ldr_note *data, PVOID context);
typedef LONG(NTAPI *ldr_register)(ULONG flags, ldr_fn fn, PVOID context, PVOID *cookie);

static void CALLBACK on_dll(ULONG reason, const ldr_note *d, PVOID context) {
    static const wchar_t name[] = L"empire.retail.dll";
    uint8_t jmp[5] = {0xe9u};
    uint32_t rel;
    (void)context;
    if (reason != 1u || g_base != NULL || d->BaseDllName->Length != sizeof name - sizeof name[0]
        || _wcsnicmp(d->BaseDllName->Buffer, name, sizeof name / sizeof name[0] - 1u) != 0) {
        return;
    }
    g_base = d->DllBase;
    g_image_size = d->SizeOfImage;
    g_entry = g_base + nt_headers()->OptionalHeader.AddressOfEntryPoint;
    memcpy(g_saved, g_entry, 5u);
    rel = (uint32_t)((uint8_t *)hook_entry - (g_entry + 5));
    memcpy(jmp + 1, &rel, 4u);
    poke_entry(jmp);
}

/* 0 not an address, 1 this image, 2 other committed memory (heap, stack, thread block), 3 another module. */
static uint8_t addr_class(uint32_t v) {
    static uint32_t lo, hi;
    static uint8_t cls;
    MEMORY_BASIC_INFORMATION mbi;
    if (v < 0x10000u) {
        return 0u;
    }
    if (v - (uint32_t)(uintptr_t)g_base < g_image_size) {
        return 1u;
    }
    if (v - (uint32_t)(uintptr_t)g_stubs < MAX_SLOTS * STUB) {
        return 3u; /* an import's address as this process's import table holds it */
    }
    if (v >= lo && v < hi) {
        return cls;
    }
    if (VirtualQuery((void *)(uintptr_t)v, &mbi, sizeof mbi) == 0u) {
        return 0u;
    }
    lo = (uint32_t)(uintptr_t)mbi.BaseAddress;
    hi = lo + (uint32_t)mbi.RegionSize;
    cls = mbi.State != MEM_COMMIT || (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) != 0u ? 0u : mbi.Type == MEM_IMAGE ? 3u : 2u;
    return cls;
}

static void put32(FILE *f, uint32_t v) { fwrite(&v, 4u, 1u, f); }

/* The value as the DLL's C runtime decodes an encoded pointer (try_get_function, 0x116a84e6..0x116a84f6):
 * rotated right by the low five bits of __security_cookie after an XOR with it. The cookie's address is the load
 * configuration's SecurityCookie; 0 when there is none, and then the value is returned as it is. */
static uint32_t g_cookie_at;
static uint32_t decoded(uint32_t v) {
    uint32_t cookie = g_cookie_at != 0u ? *(const uint32_t *)(uintptr_t)g_cookie_at : 0u;
    return _rotr(v ^ cookie, (int)(cookie & 31u));
}

/* A memory record: header, n (key, size) pairs, then each region's bytes followed by one class byte per dword:
 * addr_class of the value | addr_class of decoded(value) << 2. */
static int write_regions(const char *path, uint32_t n, const uint32_t *key, uint8_t *const *at, const uint32_t *size) {
    FILE *f = fopen(path, "wb");
    uint32_t i, a;
    IMAGE_DATA_DIRECTORY cfg = nt_headers()->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_LOAD_CONFIG];
    if (f == NULL) {
        return 0;
    }
    g_cookie_at = 0u;
    if (cfg.VirtualAddress != 0u && cfg.Size >= 64u) {
        /* SecurityCookie is a VA, relocated with the image; rebased here in case it is not. */
        uint32_t va = ((IMAGE_LOAD_CONFIG_DIRECTORY32 *)(g_base + cfg.VirtualAddress))->SecurityCookie;
        g_cookie_at = va - (uint32_t)(uintptr_t)g_base < g_image_size ? va : va - PREFERRED + (uint32_t)(uintptr_t)g_base;
    }
    fwrite("LMEM", 4u, 1u, f);
    put32(f, (uint32_t)(uintptr_t)g_base);
    put32(f, g_result);
    put32(f, GetCurrentProcessId());
    put32(f, g_tid);
    put32(f, n);
    for (i = 0u; i < n; ++i) {
        put32(f, key[i]);
        put32(f, size[i]);
    }
    for (i = 0u; i < n; ++i) {
        fwrite(at[i], 1u, size[i], f);
        for (a = 0u; a < size[i]; a += 4u) {
            uint32_t v;
            memcpy(&v, at[i] + a, 4u);
            fputc(addr_class(v) | addr_class(decoded(v)) << 2, f);
        }
    }
    return fclose(f) == 0;
}

/* Whether every page of [a, a + size) is still committed: an allocation the code has freed since is left out of the
 * .heap record, as live.exe leaves it out. */
static int committed(uint32_t a, uint32_t size) {
    MEMORY_BASIC_INFORMATION mbi;
    uint32_t end = a + size;
    while (a < end) {
        if (VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) == 0u || mbi.State != MEM_COMMIT
            || (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) != 0u) {
            return 0;
        }
        a = (uint32_t)(uintptr_t)mbi.BaseAddress + (uint32_t)mbi.RegionSize;
    }
    return 1;
}

/* <prefix>.mem: the writable sections, keyed by RVA. <prefix>.heap: what VirtualAlloc returned, keyed by address. */
static int write_mem(const char *path) {
    static uint32_t key[MAX_VA], size[MAX_VA];
    static uint8_t *at[MAX_VA];
    IMAGE_NT_HEADERS32 *nt = nt_headers();
    IMAGE_SECTION_HEADER *s = IMAGE_FIRST_SECTION(nt);
    char heap[MAX_PATH + 8];
    uint32_t i, n = 0u;
    for (i = 0u; i < nt->FileHeader.NumberOfSections; ++i) {
        if ((s[i].Characteristics & IMAGE_SCN_MEM_WRITE) != 0u) {
            key[n] = s[i].VirtualAddress;
            at[n] = g_base + s[i].VirtualAddress;
            size[n++] = s[i].Misc.VirtualSize & ~3u;
        }
    }
    if (!write_regions(path, n, key, at, size)) {
        return 0;
    }
    for (i = n = 0u; i < g_nva; ++i) {
        if (g_va[i][0] == 0u && g_va[i][4] != 0u && (g_va[i][2] & MEM_COMMIT) != 0u && committed(g_va[i][4], g_va[i][1])) {
            key[n] = g_va[i][4];
            at[n] = (uint8_t *)(uintptr_t)g_va[i][4];
            size[n++] = (g_va[i][1] + 0xfffu) & ~0xfffu;
        }
    }
    snprintf(heap, sizeof heap, "%.*s.heap", (int)strlen(path) - 4, path);
    return write_regions(heap, n, key, at, size);
}

static char g_prefix[MAX_PATH];
static const char *g_env_exe, *g_env_cmd;
static uint32_t g_stack_base, g_blocks[2], g_block_size, g_ep_esp, g_ep_at;

/* Writes what is not written yet and ends the process with the exit code; result goes in the memory record's header
 * if that is written here. No DLL_PROCESS_DETACH: the game's shutdown code is not what is observed. */
static void finish(uint32_t result, unsigned code) {
    static volatile long finishing;
    char path[MAX_PATH + 8];
    uint32_t n;
    FILE *f;
    g_logging = 0;
    if (_InterlockedExchange(&finishing, 1) != 0) {
        Sleep(INFINITE); /* another thread writes the records and ends the process */
    }
    snprintf(path, sizeof path, "%s.env", g_prefix);
    if ((f = fopen(path, "wb")) != NULL) {
        fprintf(f, "%s\n%s\n%x %x\n", g_env_exe, g_env_cmd, g_stack_base, g_entry_esp);
        if (g_stop_va != 0u) {
            fprintf(f, "%x %x %x %x\n", g_blocks[0], g_blocks[1], g_block_size, g_ep_esp);
        }
        fclose(f);
    }
    if (!g_mem_written && g_base != NULL && !g_threads_form) { /* the threads form's threads go on changing memory */
        g_result = result;
        g_mem_written = write_mem(g_mem_path);
    }
    printf("original: %u import slots observed, %u left alone, %u calls recorded, %u from other threads\n", g_nslots, g_skipped,
           g_ncalls, (uint32_t)g_other_thread);
    if (g_threads_form) {
        printf("original: threads form: %u threads started by the DLL, %u calls of theirs recorded\n", (uint32_t)g_nthreads,
               (uint32_t)g_ntcalls);
        snprintf(path, sizeof path, "%s.threads", g_prefix);
        n = (uint32_t)g_ntcalls < MAX_THREAD_CALLS ? (uint32_t)g_ntcalls : MAX_THREAD_CALLS;
        if ((f = fopen(path, "wb")) == NULL || fwrite(g_tcalls, sizeof *g_tcalls, n, f) != n || fclose(f) != 0) {
            fprintf(stderr, "orig32: cannot write %s\n", path);
        }
        if ((uint32_t)g_ntcalls > MAX_THREAD_CALLS || (uint32_t)g_nthreads > MAX_THREADS) {
            fprintf(stderr, "orig32: the threads' call log overflowed\n");
            code = 3u;
        }
    }
    if (g_ncalls > MAX_CALLS) {
        fprintf(stderr, "orig32: the call log overflowed\n");
        code = 3u;
    }
    snprintf(path, sizeof path, "%s.trace", g_prefix);
    if ((f = fopen(path, "wb")) == NULL || fwrite(g_calls, sizeof *g_calls, g_ncalls, f) != g_ncalls || fclose(f) != 0) {
        fprintf(stderr, "orig32: cannot write %s\n", path);
    }
    snprintf(path, sizeof path, "%s.valloc", g_prefix);
    if ((f = fopen(path, "wb")) == NULL || fwrite(g_va, sizeof g_va[0], g_nva, f) != g_nva || fclose(f) != 0) {
        fprintf(stderr, "orig32: cannot write %s\n", path);
    }
    snprintf(path, sizeof path, "%s.results", g_prefix);
    if ((f = fopen(path, "wb")) == NULL || fwrite(g_res, sizeof g_res[0], g_nres, f) != g_nres || fclose(f) != 0) {
        fprintf(stderr, "orig32: cannot write %s\n", path);
    }
    snprintf(path, sizeof path, "%s.others", g_prefix);
    n = (uint32_t)g_other_thread < MAX_OTHER ? (uint32_t)g_other_thread : MAX_OTHER;
    if ((f = fopen(path, "wb")) == NULL || fwrite(g_others, sizeof g_others[0], n, f) != n || fclose(f) != 0) {
        fprintf(stderr, "orig32: cannot write %s\n", path);
    }
    if (!g_mem_written && !g_threads_form) {
        fprintf(stderr, "orig32: cannot write %s\n", g_mem_path);
    }
    fflush(NULL);
    TerminateProcess(GetCurrentProcess(), code);
}

/* ---- the entry form --------------------------------------------------------------------------------------------- */

/* The stop address's first five bytes become a jump here. top: the dword on top of the stack, for a function entry
 * the caller's return address. */
static void __cdecl stop_reached(uint32_t top) {
    if (GetCurrentThreadId() != g_tid) {
        printf("orig32: the stop address was reached by thread %lu, not the main thread\n", GetCurrentThreadId());
        finish(0xffffffffu, 5u);
    }
    printf("original: stopped at %08x, called from %08x\n", g_stop_va,
           top - (uint32_t)(uintptr_t)g_base < g_image_size ? top - (uint32_t)(uintptr_t)g_base + PREFERRED : top);
    finish(top - (uint32_t)(uintptr_t)g_base < g_image_size ? top - (uint32_t)(uintptr_t)g_base + PREFERRED : top, 0u);
}
static __declspec(naked) void stop_hook(void) {
    __asm {
        push dword ptr [esp]
        call stop_reached
    }
}
/* entry_point is called through here, so its ESP is known: it goes to the .env file. */
static __declspec(naked) void ep_thunk(void) {
    __asm {
        mov g_ep_esp, esp
        jmp dword ptr [g_ep_at]
    }
}

/* Address ranges live.exe keeps for itself in the guest space (live_main.c: FAKE_EXE and the megabyte from it, the
 * image at LM_IMAGE_BASE, its heap HEAP_LO..HEAP_HI) are reserved where they are free, so nothing the original
 * allocates from here on lands where the lifted run cannot place it. */
static void keep_out(uint32_t lo, uint32_t hi) {
    MEMORY_BASIC_INFORMATION mbi;
    uint32_t a = lo;
    while (a < hi && VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) != 0u) {
        uint32_t end = (uint32_t)(uintptr_t)mbi.BaseAddress + (uint32_t)mbi.RegionSize, from = (a + 0xffffu) & ~0xffffu;
        if (end > hi || end < a) {
            end = hi;
        }
        if (mbi.State == MEM_FREE && from < end) {
            VirtualAlloc((void *)(uintptr_t)from, end - from, MEM_RESERVE, PAGE_NOACCESS);
        }
        a = end;
    }
}

/* What Rome2.exe's WinMain (0x402250) does around its call of entry_point, as live_main.c's launch() does it:
 * reserve 0x14a00000 bytes, then the largest free region below 0x7d000000 less 1 MiB (at most 1 GiB and at most the
 * total virtual size less the first block), both PAGE_READONLY, and call
 *   entry_point(hInstance, 0, lpCmdLine, blocks + 1, &block[0], size of block[1] (low, high), 0, &relaunch)  cdecl
 * Runs entry_point until the stop address, and does not return. */
typedef uint8_t(__cdecl *entry_fn)(HINSTANCE, HINSTANCE, wchar_t *, uint32_t, uint32_t *, uint32_t, uint32_t, uint32_t,
                                   uint32_t *);
static void run_entry(void) {
    IMAGE_EXPORT_DIRECTORY *ex = (IMAGE_EXPORT_DIRECTORY *)(g_base + nt_headers()->OptionalHeader.DataDirectory[0].VirtualAddress);
    const uint32_t *names = (const uint32_t *)(g_base + ex->AddressOfNames);
    const uint16_t *ordinals = (const uint16_t *)(g_base + ex->AddressOfNameOrdinals);
    HANDLE heap = GetProcessHeap();
    MEMORYSTATUSEX ms = {sizeof ms};
    MEMORY_BASIC_INFORMATION mbi;
    uint64_t total, size, a;
    uint32_t i, largest = 0u, mode = 1u, *blocks = HeapAlloc(heap, HEAP_ZERO_MEMORY, 16u), *relaunch = HeapAlloc(heap, HEAP_ZERO_MEMORY, 4u);
    wchar_t *line = HeapAlloc(heap, HEAP_ZERO_MEMORY, 2u);
    uint8_t jmp[5] = {0xe9u}, *at = g_base + (g_stop_va - PREFERRED);
    uint32_t rel = (uint32_t)((uint8_t *)stop_hook - (at + 5));
    DWORD old;
    for (i = 0u; i < ex->NumberOfNames && strcmp((const char *)(g_base + names[i]), "entry_point") != 0; ++i) {
    }
    if (i == ex->NumberOfNames || blocks == NULL || relaunch == NULL || line == NULL || g_stop_va - PREFERRED >= g_image_size) {
        printf("orig32: no entry_point export, no memory, or the stop address is outside the image\n");
        finish(0xffffffffu, 3u);
    }
    g_ep_at = (uint32_t)(uintptr_t)(g_base + ((const uint32_t *)(g_base + ex->AddressOfFunctions))[ordinals[i]]);
    keep_out(0x00400000u, 0x00500000u);
    keep_out(PREFERRED, PREFERRED + g_image_size);
    keep_out(0x60000000u, 0x6f000000u);

    GlobalMemoryStatusEx(&ms);
    total = ms.ullTotalVirtual;
    size = total - 0x14a00000u;
    if (size > 0x40000000u) {
        size = 0x40000000u;
    }
    blocks[0] = (uint32_t)(uintptr_t)VirtualAlloc(NULL, 0x14a00000u, MEM_RESERVE, PAGE_READONLY);
    for (a = 0u; a < total; a += mbi.RegionSize != 0u ? mbi.RegionSize : 0x1000u) {
        if (VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) == 0u) {
            break;
        }
        if (mbi.AllocationProtect == 0u && mbi.State == MEM_FREE && mbi.BaseAddress != NULL && mbi.RegionSize > largest
            && (uint32_t)(uintptr_t)mbi.BaseAddress < 0x7d000000u) {
            largest = (uint32_t)mbi.RegionSize;
        }
    }
    if (largest > 0x500000u) {
        if (size > largest - 0x100000u) {
            size = largest - 0x100000u;
        }
        blocks[1] = (uint32_t)(uintptr_t)VirtualAlloc(NULL, (SIZE_T)size, MEM_RESERVE, PAGE_READONLY);
        mode = 2u;
    } else {
        size = 0u;
    }
    g_blocks[0] = blocks[0];
    g_blocks[1] = blocks[1];
    g_block_size = (uint32_t)size;
    printf("original: launcher blocks %08x (0x14a00000 bytes), %08x (0x%x bytes)\n", blocks[0], blocks[1], g_block_size);

    memcpy(jmp + 1, &rel, 4u);
    VirtualProtect(at, 5u, PAGE_EXECUTE_READWRITE, &old);
    memcpy(at, jmp, 5u);
    VirtualProtect(at, 5u, old, &old);
    FlushInstructionCache(GetCurrentProcess(), at, 5u);
    ((entry_fn)ep_thunk)(GetModuleHandleA(NULL), NULL, line, mode + 1u, blocks, g_block_size, 0u, 0u, relaunch);
    printf("orig32: entry_point returned before the stop address\n");
    finish(0xffffffffu, 0u);
}

int main(int argc, char **argv) {
    char exe[MAX_PATH], game[MAX_PATH];
    wchar_t profile[MAX_PATH];
    ldr_register reg = (ldr_register)GetProcAddress(GetModuleHandleA("ntdll.dll"), "LdrRegisterDllNotification");
    PVOID cookie = NULL;
    HMODULE dll;
    DWORD error;
    const BOOL aware_before = IsProcessDPIAware(), declared = SetProcessDPIAware(); /* as live.exe's display_start */
    g_threads_form = argc == 6 && strcmp(argv[5], "threads") == 0;
    if ((argc != 3 && argc != 5 && !g_threads_form) || GetFullPathNameA(argv[2], sizeof g_prefix, g_prefix, NULL) == 0u
        || GetFullPathNameA(argv[1], sizeof game, game, NULL) == 0u
        || (argc >= 5 && ((g_stop_va = strtoul(argv[3], NULL, 16)) == 0u
                          || MultiByteToWideChar(CP_ACP, 0, argv[4], -1, profile, MAX_PATH) == 0
                          || GetFullPathNameW(profile, MAX_PATH, g_profile, NULL) - 1u >= MAX_PATH - 1u))
        || !SetCurrentDirectoryA(argv[1])) {
        fprintf(stderr, "usage: orig32 <game directory> <output prefix> [<stop address> <profile folder> [threads]]\n");
        return 2;
    }
    g_calls = VirtualAlloc(NULL, MAX_CALLS * sizeof *g_calls, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    g_tcalls = g_threads_form ? VirtualAlloc(NULL, MAX_THREAD_CALLS * sizeof *g_tcalls, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE) : NULL;
    if (reg == NULL || g_calls == NULL || (g_threads_form && g_tcalls == NULL) || reg(0u, on_dll, NULL, &cookie) != 0) {
        fprintf(stderr, "orig32: cannot set up\n");
        return 2;
    }
    GetModuleFileNameA(NULL, exe, sizeof exe);
    g_stack_base = __readfsdword(4);
    g_env_exe = exe;
    g_env_cmd = GetCommandLineA();
    if (g_stop_va != 0u) {
        HANDLE heap = GetProcessHeap();
        size_t n = strlen(game) + 16u;
        g_exe_a = HeapAlloc(heap, 0u, n);
        g_cmd_a = HeapAlloc(heap, 0u, n);
        g_exe_w = HeapAlloc(heap, 0u, 2u * n);
        g_cmd_w = HeapAlloc(heap, 0u, 2u * n);
        if (g_exe_a == NULL || g_cmd_a == NULL || g_exe_w == NULL || g_cmd_w == NULL) {
            fprintf(stderr, "orig32: cannot set up\n");
            return 2;
        }
        snprintf(g_exe_a, n, "%s\\Rome2.exe", game);
        snprintf(g_cmd_a, n, "\"%s\"", g_exe_a);
        MultiByteToWideChar(CP_ACP, 0, g_exe_a, -1, g_exe_w, (int)n);
        MultiByteToWideChar(CP_ACP, 0, g_cmd_a, -1, g_cmd_w, (int)n);
        g_env_exe = g_exe_a;
        g_env_cmd = g_cmd_a;
    }
    snprintf(g_mem_path, sizeof g_mem_path, "%s.mem", g_prefix);

    dll = LoadLibraryA("empire.retail.dll");
    error = GetLastError();
    printf("original: module %p (error %lu), image base %p, entry returned %u\n", (void *)dll, dll != NULL ? 0ul : error,
           (void *)g_base, g_result);
    printf("original: DPI-aware: SetProcessDPIAware %s, the process %s DPI-aware before it\n",
           declared ? "succeeded" : "failed", aware_before ? "was already" : "was not");
    if (g_base == NULL || g_result == 0xffffffffu) {
        fprintf(stderr, "orig32: the DLL entry was not observed\n");
        fflush(NULL);
        TerminateProcess(GetCurrentProcess(), 3u);
    }
    if (g_stop_va != 0u && dll != NULL && g_result == 1u) {
        run_entry();
    }
    finish(g_stop_va != 0u ? 0xffffffffu : g_result, 0u);
    return 0;
}
