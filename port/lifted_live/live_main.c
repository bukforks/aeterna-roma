/*
 * live_main.c - live runner for the lifted engine code.
 *
 *   live.exe --image <image.bin> [--game-dir <dir>] [--max-insns <n>] [--max-frames <n>] [--max-seconds <s>]
 *            [--stop-after SPEC[+S]] [--stop-file <path>] [--trace <n>] [--input <events>]
 *            (scripted keyboard and mouse: live_input.c)
 *
 * --max-frames and --max-seconds end the run cleanly at that many presented frames, or seconds after the DLL entry
 * call: every guest thread leaves at its next import call, the report (counts, imports called, probe hits) is printed
 * and the exit code is 0. --stop-after does the same S seconds after a probe address is first executed or the game
 * first logs a line holding a text (INP_STOP_USAGE); --stop-file within a second of a file of that path appearing
 * (a driver's clean stop from outside, stop_file_thread). The instruction budget (--max-insns, 0 for none) ends it
 * with a STOP line and exit code 1. --import-times F times every import call from the F-th Present on and adds that
 * window's frames, instructions by thread, import times and Direct3D copies to the report (window_start).
 * --d3d11-check-unmaps 1 reads every dynamic buffer the d3d11 bridge mirrors back from the GPU after each of its
 * Unmaps and compares it with the guest's bytes (d3d11_bridge.h); the report counts what differed.
 *
 * The game's own end (launcher_end, process_exit): when entry_point returns, the runner does what Rome2.exe does
 * after it, and a guest ExitProcess ends the process as Windows does, with the DLL's DLL_PROCESS_DETACH; the exit
 * code is then Rome2.exe's 0 or the guest's.
 *
 * Loads the mapped game image into a flat 4 GiB guest address space, binds
 * every import slot to a host implementation (shim) where one exists, and
 * runs the DLL's initialisation entry on the lifted functions in lifted.dll.
 * Calls between lifted functions, guest memory and the shimmed Win32 calls
 * are real. The run stops at the first thing that is missing (an import
 * without a shim, an address with no lifted code, a guest fault) and prints
 * what it was and how far execution got.
 *
 * Guest pointers stay 32 bits wide and the guest space is identity mapped:
 * guest address a is host address a. Guest threads run as host threads.
 */
#include "live.h"
#include "audio_bridge.h"

#include <immintrin.h>
#include <intrin.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define CINTERFACE
#include <windows.h>
#include <d3d9.h>
#define DIRECTINPUT_VERSION 0x0800
#include <dinput.h>
#include <mmsystem.h>
#include <objbase.h>
#include <oleauto.h>
#include <psapi.h>
#include <gameux.h>
#include <rpc.h>
#include <shlobj.h>
#include <shlwapi.h>

#pragma warning(disable : 4996) /* GetVersion, GetVersionEx: the guest asks for them */
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "d3d9.lib")
#pragma comment(lib, "dinput8.lib")
#pragma comment(lib, "dxguid.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "oleaut32.lib")
#pragma comment(lib, "rpcrt4.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "shlwapi.lib")
#pragma comment(lib, "synchronization.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "version.lib")
#pragma comment(lib, "winmm.lib")

/* Guest address space, identity mapped: the low 4 GiB of this process is the guest's (reserve_guest_space).
 * [VM_LO, g_vm_hi) is the user range of a large-address-aware 32-bit process: the image, the heap, the stack and
 * everything VirtualAlloc hands out. [HOLE_LO, HOLE_HI) is the shared-data block and the 64 KiB no-access block
 * below 2 GiB, which no 32-bit process can allocate; the main thread's block, the PEB and the TLS array live in
 * its upper half, so they cannot be where the original process had anything. Import addresses, module handles
 * and the return sentinel are tokens above the user range and are never mapped. */
#define VM_LO 0x00010000u
#define VM_HI_LAA 0xfffe0000u
#define VM_HI_2G 0x7ffe0000u /* --mirror: orig32.exe is not large-address-aware */
#define HOLE_LO 0x7ffe0000u
#define HOLE_HI 0x80000000u
#define HEAP_LO 0x60000000u /* process-heap blocks (HeapAlloc) */
#define HEAP_HI 0x6f000000u
#define STACK_SIZE 0x00100000u /* Rome2.exe's stack reserve */
#define FAKE_EXE 0x00400000u
#define MAIN_TEB 0x7fff0000u
#define FS_BASE (g_c->env.fs_base) /* the calling guest thread's block */
#define PEB_ADDR 0x7fff1000u
#define TLS_ARRAY 0x7fff2000u /* TLS_SLOTS dwords */
#define PROC_PARAMS_ADDR 0x7fff4000u /* 32-bit RTL_USER_PROCESS_PARAMETERS */
#define IMPORT_BASE 0xfffe0000u
#define IMPORT_STEP 8u
#define MAX_IMPORTS 8192u
#define FAKE_MODULE 0xffff0000u /* + MODULE_STEP per registered module name */
#define MODULE_STEP 0x100u
#define RET_SENTINEL 0xfffffff0u
#define SELF_DLL "empire.retail.dll"
#define TEB_LAST_ERROR 0x34u
#define TLS_SLOTS 1088u
#define RING 32u

static uint32_t g_vm_hi = VM_HI_LAA;
static LARGE_INTEGER g_started; /* first guest instruction */
static __declspec(thread) lift_ctx *g_c; /* the calling guest thread's CPU state */
static lift_ctx *g_main_ctx;
static uint8_t **g_pt; /* host page of each guest page; every context shares it */
static const live_core *g_core;
static char g_stop[512];
static char g_game_dir[MAX_PATH] = "Total War Rome II";
static uint64_t g_trace;
/* --record: what scripts/lift/compare_orig.py compares with the original DLL (see orig32.c for the formats).
 * <record>.results: the results of the main thread's calls of the imports RESULTS names (= orig32.c's RESULTS), as
 * (index of the call in <record>.trace, result). */
static FILE *g_rec, *g_rec_res;
static uint32_t g_rec_n; /* the calls in <record>.trace so far */
static const char *const RESULTS[] = {"CreateSemaphoreA", "TlsAlloc", "timeGetTime"};
/* --record-stop: the recording goes on through entry_point and ends when the main thread gets to this address. */
static uint32_t g_record_stop;
static char g_record_path[MAX_PATH];
static uint32_t g_launch_blocks[4]; /* --mirror: orig32's launcher blocks, the second's size, entry_point's ESP */
static int g_launch_mirror;
static uint32_t g_image_size;
static uint32_t g_dll_entry;
static uint64_t g_max_insns = 200000000000ull;
static uint64_t g_max_frames = 0ull;
static uint64_t g_screenshot_frame = 0ull;
static char g_screenshot_path[MAX_PATH] = "";
static int g_log_d3d_fail = 0;
static int g_d3d11_check = 0; /* --d3d11-check-unmaps: the d3d11 bridge's checked Unmaps (d3d11_bridge.h) */
static uint32_t g_profile_top = 0u;
static volatile LONG64 g_present_count = 0;
static volatile LONG64 g_present_occluded = 0; /* of them, answered DXGI_STATUS_OCCLUDED: the window's content not visible */
static volatile LONG64 g_present_background = 0; /* of them, made while the game's window was not the foreground one */
static volatile LONG g_frame_limit_hit = 0;
static uint64_t g_max_seconds = 0ull;    /* --max-seconds: wall-clock limit from the DLL entry call, 0 none */
static volatile LONG g_time_limit_hit = 0;
static char g_stop_file[MAX_PATH] = "";  /* --stop-file: the run ends cleanly once a file of this path exists */
static volatile LONG g_stop_file_hit = 0;
static uint64_t g_stop_file_ms;          /* when it was seen, from the DLL entry call */
/* --last-frame PATH: when --stop-after, --stop-file or --max-seconds is about to end the run, the next frame presented
 * is saved to PATH first (last_frame_first); 1 while that frame is due, 2 once it is taken. */
static char g_last_frame_path[MAX_PATH] = "";
static volatile LONG g_last_frame_due = 0;
static HANDLE g_last_frame_done;
static volatile LONG g_d3d_fail_logged = 0;

static HWND g_main_hwnd = NULL;
#include "live_input.c"
static inp_state g_inp; /* --input; read and changed under g_win_lock */
/* --stop-after (live_input.c, inp_parse_stop_after): armed once, by the first hit of its probe or the first game log
 * line holding its text; a host thread then ends the run its seconds later, as --max-seconds does. */
static inp_stop_after g_stop_after;
static int g_stop_after_on;
static volatile LONG g_stop_after_armed, g_event_stop_hit;
static char g_stop_after_what[192];
/* Each Present's QueryPerformanceCounter, by frame (the first FRAME_STAMPS frames): [fps] lines and report(). */
#define FRAME_STAMPS (1u << 18)
static LONG64 g_frame_qpc[FRAME_STAMPS];
static RECT g_client_first; /* the game window's client area at the first Present */

/* ---- the desktop's display mode ----
 * No run may change it. The guest's calls that could are answered without Windows: a full-screen swap chain, DXGI's
 * SetFullscreenState(TRUE) and ResizeTarget of one that is not windowed (d3d11_bridge.c, above b11_swap_desc_in), and
 * ChangeDisplaySettingsW (its shim). live.exe also declares itself DPI-aware before anything else, unless given
 * --dpi-aware 0 (SetProcessDPIAware, the declaration the HIGHDPIAWARE compatibility layer makes for a process), so the game sees
 * the desktop at its real size on every path: on the 3840x2160 desktop at 150% a path without that layer had a
 * 2560x1440 client area, a path with it 3840x2160. The modes of the displays attached to the desktop are read at the
 * start (display_start) and in the report, which says whether they changed; a change makes the exit status 1. */
static char g_display_at_start[512];
static int g_dpi_aware_before, g_dpi_declared, g_display_changed;
static volatile LONG g_display_ignored; /* ChangeDisplaySettingsW calls */

/* "<device> <w>x<h> <f> Hz <b> bpp" for each display attached to the desktop, "; " between them. */
static void display_modes(char *out, size_t cap) {
    DISPLAY_DEVICEA dd;
    DEVMODEA dm;
    DWORD i;
    size_t n = 0u;
    out[0] = '\0';
    for (i = 0u; memset(&dd, 0, sizeof dd), dd.cb = sizeof dd, EnumDisplayDevicesA(NULL, i, &dd, 0u) && n < cap; ++i) {
        if (!(dd.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP)) {
            continue;
        }
        memset(&dm, 0, sizeof dm);
        dm.dmSize = sizeof dm;
        if (EnumDisplaySettingsA(dd.DeviceName, ENUM_CURRENT_SETTINGS, &dm)) {
            n += (size_t)snprintf(out + n, cap - n, "%s%s %lux%lu %lu Hz %lu bpp", n != 0u ? "; " : "", dd.DeviceName,
                                  dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, dm.dmBitsPerPel);
        } else {
            n += (size_t)snprintf(out + n, cap - n, "%s%s mode not readable", n != 0u ? "; " : "", dd.DeviceName);
        }
    }
    if (out[0] == '\0') {
        snprintf(out, cap, "no display attached to the desktop");
    }
}

/* First thing in main, before any window, metric or DXGI call. "--dpi-aware 0" (read here, before main reads its other
 * options) leaves the declaration out: the original's condition. Rome2.exe declares nothing (it has no manifest, and no
 * byte of it or of empire.retail.dll names SetProcessDPIAware or dpiAware), and the window of its run_original.py run of
 * 2026-11-30 has DPI awareness 0 (X:\Sandbox\aeterna-k\records\original_windows.txt), its swap chain 2560x1440
 * (original.txt) on the 3840x2160 desktop. g_dpi_declared is then -1. */
static void display_start(void) {
    int i, aware = 1;
    for (i = 1; i + 1 < __argc; i += 2) {
        if (strcmp(__argv[i], "--dpi-aware") == 0) {
            aware = atoi(__argv[i + 1]);
        }
    }
    g_dpi_aware_before = IsProcessDPIAware();
    g_dpi_declared = aware ? SetProcessDPIAware() : -1;
    display_modes(g_display_at_start, sizeof g_display_at_start);
}

/* --screenshots "F:PATH;onK+F:PATH;...": the frame presented as F, or F frames after the line of --input's K-th on:
 * entry came (the frame its events count from, g_inp.start[K]); the frame numbers of a run's loading screens vary
 * from run to run, those after a line of the game do not as much. */
typedef struct shot_req {
    uint64_t frame;
    uint32_t group; /* 0: frame counts from the start; K: from the K-th on: entry */
    char path[MAX_PATH];
    int taken;
} shot_req;
#define SHOTS_MAX 48u
static shot_req g_shots[SHOTS_MAX];
static uint32_t g_shot_n = 0u;
static char g_exe_path[MAX_PATH]; /* --mirror: the executable path the guest sees */
static uint32_t g_stack_top = 0x70000000u, g_entry_esp; /* --mirror: the original's stack, and ESP at its DLL entry */
static uint32_t (*g_place)[5], g_place_n, g_place_i; /* --place: the original's VirtualAlloc calls */

#define GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))
#define PTR(a) ((a) != 0u ? (void *)GP(a) : NULL)
#define H(x) ((HANDLE)(intptr_t)(int32_t)(x))

static uint32_t rd32(uint32_t a) {
    uint32_t v;
    memcpy(&v, GP(a), 4u);
    return v;
}
static void wr32(uint32_t a, uint32_t v) {
    memcpy(GP(a), &v, 4u);
}

/* Guest threads are host threads. g_lock guards the runner's tables and the guest virtual-memory map and is held
 * around every shim without SH_FREE; g_heap_lock guards the process heap; g_loader_lock serialises the DLL entry
 * (process and thread attach and detach), as the Windows loader lock does; g_stop_lock guards stop metadata. */
static CRITICAL_SECTION g_lock, g_heap_lock, g_loader_lock, g_stop_lock, g_win_lock;
static HANDLE g_stop_event;
static volatile long g_stopping, g_stop_thread; /* the first stop wins; its thread's snapshot is reported */
static uint32_t g_stop_eip, g_stop_r[LM_GPR_COUNT];
static uint32_t g_stop_ring[RING];
static uint64_t g_stop_transfers;
static __declspec(thread) uint32_t g_ring[RING];
static __declspec(thread) uint64_t g_thread_transfers;
static __declspec(thread) int g_thread_exiting;
static __declspec(thread) uint32_t g_thread_exit_code;
static volatile LONG64 g_other_steps, g_other_transfers;

static void stop(const char *fmt, ...) {
    va_list ap;
    uint32_t i;
    va_start(ap, fmt);
    EnterCriticalSection(&g_stop_lock);
    if (g_stopping == 0) {
        g_stop_thread = (long)GetCurrentThreadId();
        vsnprintf(g_stop, sizeof g_stop, fmt, ap);
        if (g_c != NULL) {
            g_stop_eip = g_c->eip;
            memcpy(g_stop_r, g_c->r, sizeof g_stop_r);
        }
        g_stop_transfers = g_thread_transfers;
        for (i = 0u; i < RING; ++i) {
            g_stop_ring[i] = g_ring[i];
        }
        _InterlockedExchange(&g_stopping, 1);
        if (g_stop_event != NULL) {
            SetEvent(g_stop_event);
        }
    }
    LeaveCriticalSection(&g_stop_lock);
    va_end(ap);
}
static void die(const char *what) {
    fprintf(stderr, "live: %s\n", what);
    exit(2);
}

/* ---- the process's end (process_exit) ----
 * g_exit_tid is the thread that ends the process (a guest ExitProcess, or the launcher's end once entry_point has
 * returned). ExitProcess ends every other thread before the DLLs get DLL_PROCESS_DETACH; here every other guest
 * thread stops at its next transfer of control and never runs guest code again (a thread waiting inside a shim stays
 * there). It holds no runner lock there: the DLL entry calls of a worker (thread attach and detach) check first.
 * g_self_refs counts the references to the game DLL as the Windows loader would: Rome2.exe's LoadLibrary, and one
 * more for each GetModuleHandleEx or LoadLibrary of it that takes one (the CRT's _beginthreadex: 0x1169b624), one less
 * for each FreeLibrary and FreeLibraryAndExitThread of it (the CRT's thread end: 0x1169b5df). */
static volatile LONG g_exit_tid, g_exit_parked;
static volatile LONG g_self_refs = 1, g_self_pinned;

static void exit_park_if_other(void) {
    if (g_exit_tid != 0 && (DWORD)g_exit_tid != GetCurrentThreadId()) {
        _InterlockedIncrement(&g_exit_parked);
        for (;;) {
            Sleep(INFINITE);
        }
    }
}

/* ---- guest virtual memory ---------------------------------------------------------
 * Page states as VirtualAlloc, VirtualFree and VirtualQuery see them. Only
 * committed pages are backed by host memory and mapped for lifted code, so
 * touching a reserved or free page is a guest access violation. */

enum { PG_FREE = 0, PG_RESERVED = 1, PG_COMMITTED = 2 };
#define KEEP_BASE 0xffffffffu
static uint8_t *g_pstate;  /* per page */
static uint32_t *g_pbase;  /* per page: first page number of its allocation */
static uint16_t *g_pprot;  /* per committed page: the guest's protection (PAGE_*), see vm_protect */
static int g_page_prot = 1; /* --page-protections: image sections and read-only views are protected as on Windows */
static int g_guest_faults;  /* --guest-faults: see guest_fault */
static uint64_t g_vm_reserved, g_vm_committed; /* pages */
static uint64_t g_vm_reserved_peak, g_vm_committed_peak; /* pages: the most at any time (mem_line, report) */
static void vm_protect(uint32_t lo, uint32_t hi, uint32_t p);

static void vm_set(uint32_t lo, uint32_t hi, int state, uint32_t base) {
    uint32_t pn;
    if (lo >= hi) {
        return;
    }
    if (state == PG_COMMITTED) {
        vm_protect(lo, hi, PAGE_READWRITE); /* pages committed already: committing again makes them read-write */
        if (VirtualAlloc(GP(lo), (SIZE_T)hi - lo, MEM_COMMIT, PAGE_READWRITE) == NULL) {
            fprintf(stderr, "live: host cannot commit guest memory %08x-%08x (error %lu)\n", lo, hi, GetLastError());
            exit(2);
        }
    } else {
        VirtualFree(GP(lo), (SIZE_T)hi - lo, MEM_DECOMMIT);
    }
    for (pn = lo >> 12; pn < hi >> 12; ++pn) {
        if (pn < g_vm_hi >> 12) { /* the runner's own pages above the user range are not the guest's */
            g_vm_reserved += (uint64_t)(state != PG_FREE) - (g_pstate[pn] != PG_FREE);
            g_vm_committed += (uint64_t)(state == PG_COMMITTED) - (g_pstate[pn] == PG_COMMITTED);
        }
        g_pstate[pn] = (uint8_t)state;
        g_pprot[pn] = state == PG_COMMITTED ? PAGE_READWRITE : 0u;
        g_pt[pn] = state == PG_COMMITTED ? GP(pn << 12) : NULL;
        if (base != KEEP_BASE) {
            g_pbase[pn] = base;
        }
    }
    g_vm_reserved_peak = g_vm_reserved > g_vm_reserved_peak ? g_vm_reserved : g_vm_reserved_peak;
    g_vm_committed_peak = g_vm_committed > g_vm_committed_peak ? g_vm_committed : g_vm_committed_peak;
}

/* Pages from pn on that share its state and allocation, up to limit. */
static uint32_t vm_run(uint32_t pn, uint32_t limit) {
    uint32_t n = 1u;
    while (pn + n < limit && g_pstate[pn + n] == g_pstate[pn] && (g_pstate[pn] == PG_FREE || g_pbase[pn + n] == g_pbase[pn])
           && g_pprot[pn + n] == g_pprot[pn]) {
        ++n;
    }
    return n;
}

/* Page protections are the guest's: a committed page has the protection the guest gave it (VirtualAlloc,
 * VirtualProtect), a file view mapped for reading is read-only and the image's pages have their section's
 * protection, as the loader leaves them (protect_image). VirtualQuery reports it, and the host page gets the host
 * protection that allows the same accesses, so a lifted access the guest's protection forbids faults on the host
 * and becomes a guest fault (guest_page_fault). Execute rights are not enforced: lifted code does not run from
 * guest pages. */
static int prot_valid(uint32_t p) {
    uint32_t base = p & 0xffu;
    return base != 0u && (base & (base - 1u)) == 0u && (p & ~0x7ffu) == 0u && !(base == PAGE_NOACCESS && (p & PAGE_GUARD) != 0u);
}
static int prot_writable(uint32_t p) {
    return (p & PAGE_GUARD) == 0u && (p & (PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)) != 0u;
}
static DWORD host_prot(uint32_t p) {
    DWORD guard = p & PAGE_GUARD;
    if ((p & PAGE_NOACCESS) != 0u) {
        return PAGE_NOACCESS;
    }
    return ((p & (PAGE_READONLY | PAGE_EXECUTE | PAGE_EXECUTE_READ)) != 0u ? PAGE_READONLY : PAGE_READWRITE) | guard;
}
/* Committed pages of [lo, hi) get protection p. Called under g_lock, or before guest threads run. */
static void vm_protect(uint32_t lo, uint32_t hi, uint32_t p) {
    uint32_t pn = lo >> 12, end = (uint32_t)(((uint64_t)hi + 0xfffu) >> 12), first;
    DWORD old;
    while (pn < end) {
        if (g_pstate[pn] != PG_COMMITTED || g_pprot[pn] == p) {
            ++pn;
            continue;
        }
        for (first = pn; pn < end && g_pstate[pn] == PG_COMMITTED && g_pprot[pn] != p; ++pn) {
            g_pprot[pn] = (uint16_t)p;
        }
        if (!VirtualProtect(GP(first << 12), (SIZE_T)(pn - first) << 12, host_prot(p), &old)) {
            fprintf(stderr, "live: host cannot protect guest memory %08x-%08x (error %lu)\n", first << 12, pn << 12,
                    GetLastError());
            exit(2);
        }
    }
}
/* Whether the runner may write [lo, hi) of guest memory for the guest (exception frames). */
static int guest_writable(uint32_t lo, uint32_t hi) {
    uint32_t pn;
    for (pn = lo >> 12; lo < hi && pn <= (hi - 1u) >> 12; ++pn) {
        if (g_pstate[pn] != PG_COMMITTED || !prot_writable(g_pprot[pn])) {
            return 0;
        }
    }
    return 1;
}

static uint32_t vm_alloc_locked(uint32_t addr, uint32_t size, uint32_t type) {
    uint32_t lo, hi, pn;
    if (size == 0u || size > g_vm_hi - VM_LO) {
        return 0u;
    }
    if (addr == 0u || ((type & MEM_RESERVE) != 0u && g_pstate[addr >> 12] == PG_FREE)) {
        /* New allocation, 64 KiB aligned: at addr, or first fit from the bottom (from the top for MEM_TOP_DOWN). */
        uint32_t pages = (uint32_t)(((uint64_t)size + (addr & 0xffffu) + 0xffffu) >> 16) << 4, run = 0u;
        if (addr != 0u) {
            lo = addr & ~0xffffu;
            if (lo < VM_LO || lo >= g_vm_hi || (lo >> 12) + pages > g_vm_hi >> 12 || g_pstate[lo >> 12] != PG_FREE
                || vm_run(lo >> 12, g_vm_hi >> 12) < pages) {
                return 0u;
            }
        } else if ((type & MEM_TOP_DOWN) != 0u) {
            for (pn = g_vm_hi >> 12; pn > VM_LO >> 12 && run < pages; pn -= 16u) {
                run = g_pstate[pn - 16u] == PG_FREE && vm_run(pn - 16u, pn) == 16u ? run + 16u : 0u;
            }
            if (run < pages) {
                return 0u;
            }
            lo = pn << 12;
        } else {
            for (pn = VM_LO >> 12; pn < g_vm_hi >> 12 && run < pages; pn += 16u) {
                run = g_pstate[pn] == PG_FREE && vm_run(pn, pn + 16u) == 16u ? run + 16u : 0u;
            }
            if (run < pages) {
                return 0u;
            }
            lo = (pn - pages) << 12;
        }
        vm_set(lo, lo + (pages << 12), PG_RESERVED, lo >> 12);
        if ((type & MEM_COMMIT) != 0u) {
            hi = addr != 0u ? (uint32_t)(((uint64_t)addr + size + 0xfffu) & ~0xfffull) : lo + ((size + 0xfffu) & ~0xfffu);
            vm_set(addr != 0u ? addr & ~0xfffu : lo, hi, PG_COMMITTED, KEEP_BASE);
        }
        return lo;
    }
    /* Commit inside an existing allocation. */
    lo = addr & ~0xfffu;
    hi = (uint32_t)(((uint64_t)addr + size + 0xfffu) & ~0xfffull);
    if ((type & MEM_COMMIT) == 0u || hi <= lo || hi > g_vm_hi) {
        return 0u;
    }
    for (pn = lo >> 12; pn < hi >> 12; ++pn) {
        if (g_pstate[pn] == PG_FREE || g_pbase[pn] != g_pbase[lo >> 12]) {
            return 0u;
        }
    }
    for (pn = lo >> 12; pn < hi >> 12; ++pn) {
        if (g_pstate[pn] == PG_RESERVED) { /* committed pages keep their contents */
            vm_set(pn << 12, (pn + 1u) << 12, PG_COMMITTED, KEEP_BASE);
        }
    }
    return lo;
}

static uint32_t vm_alloc(uint32_t addr, uint32_t size, uint32_t type) {
    uint32_t p;
    EnterCriticalSection(&g_lock);
    p = vm_alloc_locked(addr, size, type);
    LeaveCriticalSection(&g_lock);
    return p;
}

static int vm_free_locked(uint32_t addr, uint32_t size, uint32_t type) {
    uint32_t pn = addr >> 12, n;
    if (addr < VM_LO || addr >= g_vm_hi || g_pstate[pn] == PG_FREE) {
        return 0;
    }
    if ((type & MEM_RELEASE) != 0u) {
        if (size != 0u || g_pbase[pn] != pn) {
            return 0;
        }
        for (n = 1u; pn + n < g_vm_hi >> 12 && g_pstate[pn + n] != PG_FREE && g_pbase[pn + n] == pn; ++n) {
        }
        vm_set(addr, addr + (n << 12), PG_FREE, 0u);
        return 1;
    }
    if ((type & MEM_DECOMMIT) != 0u) {
        uint32_t hi = size != 0u ? (uint32_t)(((uint64_t)addr + size + 0xfffu) & ~0xfffull) : 0u;
        if (size == 0u) {
            for (n = 0u; pn + n < g_vm_hi >> 12 && g_pstate[pn + n] != PG_FREE && g_pbase[pn + n] == g_pbase[pn]; ++n) {
            }
            hi = (pn + n) << 12;
        }
        vm_set(addr & ~0xfffu, hi, PG_RESERVED, KEEP_BASE);
        return 1;
    }
    return 0;
}

static int vm_free(uint32_t addr, uint32_t size, uint32_t type) {
    int ok;
    EnterCriticalSection(&g_lock);
    ok = vm_free_locked(addr, size, type);
    LeaveCriticalSection(&g_lock);
    return ok;
}

/* MEMORY_BASIC_INFORMATION, 32-bit layout (28 bytes). Called under g_lock. */
static void vm_query(uint32_t addr, uint32_t mbi) {
    uint32_t pn = addr >> 12, n = vm_run(pn, g_vm_hi >> 12), state = g_pstate[pn];
    uint32_t image = state != PG_FREE && g_pbase[pn] == LM_IMAGE_BASE >> 12;
    uint32_t out[7];
    out[0] = pn << 12;
    out[1] = state != PG_FREE ? g_pbase[pn] << 12 : 0u;
    out[2] = state != PG_FREE ? (image ? PAGE_EXECUTE_WRITECOPY : PAGE_READWRITE) : 0u;
    out[3] = n << 12;
    out[4] = state == PG_COMMITTED ? MEM_COMMIT : state == PG_RESERVED ? MEM_RESERVE : MEM_FREE;
    out[5] = state == PG_COMMITTED ? g_pprot[pn] : state == PG_FREE ? PAGE_NOACCESS : 0u;
    out[6] = state == PG_FREE ? 0u : image ? MEM_IMAGE : MEM_PRIVATE;
    memcpy(GP(mbi), out, sizeof out);
}

/* ---- guest heap: the process heap's blocks (live_heap.c; test_live_heap.c runs it) ---- */
#include "live_heap.c"

static uint32_t gdup(const void *src, uint32_t n) {
    uint32_t p = galloc(n, 0);
    if (p == 0u) {
        die("guest heap exhausted");
    }
    memcpy(GP(p), src, n);
    return p;
}

/* ---- modules and imports ----------------------------------------------------------- */

#define SH_FREE 1u /* shim is thread-safe / blocking and runs without holding g_lock */

typedef uint32_t (*shim_fn)(lift_ctx *c, const uint32_t *a);
typedef struct shim {
    const char *dll; /* NULL matches any DLL; non-NULL scopes ordinals and COM methods */
    const char *name;
    uint32_t nargs; /* stack dwords the callee removes (stdcall) */
    shim_fn fn;
    uint32_t flags;
} shim;
typedef struct import {
    char dll[64], name[96];
    const shim *sh;
    volatile LONG64 calls;
    uint32_t iat; /* RVA of the import-table slot; 0 for an address handed out by GetProcAddress or a COM bridge */
    uint8_t is_d3d;
    uint8_t is_present;
    uint8_t looked_up; /* GetProcAddress handed it out without a shim (lookup_without_shim) */
    uint8_t rec_result; /* an import-table slot of an import RESULTS names */
} import;

static import g_imp[MAX_IMPORTS];
static uint32_t g_nimp, g_static_imports;
static char g_mod[128][64];
static uint32_t g_nmod;
static const shim *find_shim(const char *dll, const char *name);
static uint32_t export_addr(const char *name);

/* Import-table slots and addresses obtained at run time are separate records, so calls through each can be told apart. */
static uint32_t import_addr(const char *dll, const char *name, uint32_t iat) {
    uint32_t i, j;
    for (i = 0u; i < g_nimp; ++i) {
        if ((g_imp[i].iat != 0u) == (iat != 0u) && strcmp(g_imp[i].name, name) == 0 && _stricmp(g_imp[i].dll, dll) == 0) {
            return IMPORT_BASE + i * IMPORT_STEP;
        }
    }
    if (g_nimp == MAX_IMPORTS) {
        die("import table full");
    }
    snprintf(g_imp[i].dll, sizeof g_imp[i].dll, "%s", dll);
    snprintf(g_imp[i].name, sizeof g_imp[i].name, "%s", name);
    g_imp[i].sh = find_shim(dll, name);
    g_imp[i].iat = iat;
    g_imp[i].is_d3d = (uint8_t)(_stricmp(dll, "d3d11.dll") == 0 || _stricmp(dll, "dxgi.dll") == 0
                                || _stricmp(dll, "D3DCompiler_42.dll") == 0
                                || (_stricmp(dll, "com") == 0
                                    && (strncmp(name, "ID3D11", 6) == 0 || strncmp(name, "IDXGI", 5) == 0
                                        || strncmp(name, "ID3D10", 6) == 0 || strncmp(name, "IUnknown", 8) == 0)));
    g_imp[i].is_present = (uint8_t)(_stricmp(dll, "com") == 0 && strcmp(name, "IDXGISwapChain#8") == 0);
    for (j = 0u; iat != 0u && j < sizeof RESULTS / sizeof RESULTS[0]; ++j) {
        g_imp[i].rec_result |= (uint8_t)(strcmp(name, RESULTS[j]) == 0);
    }
    ++g_nimp;
    return IMPORT_BASE + i * IMPORT_STEP;
}

/* A module's file name as the runner keeps it: lower case, without the path, ".dll" added when there is no dot. */
static void module_key(const char *path, char *name, size_t cap) {
    const char *base = path, *p;
    for (p = path; *p != '\0'; ++p) {
        if (*p == '\\' || *p == '/') {
            base = p + 1;
        }
    }
    snprintf(name, cap, strchr(base, '.') != NULL ? "%s" : "%s.dll", base);
    _strlwr(name);
}

/* Module handle for a file name; the path and a missing ".dll" do not matter. */
static uint32_t module_handle(const char *path) {
    char name[64];
    uint32_t i;
    module_key(path, name, sizeof name);
    if (strcmp(name, SELF_DLL) == 0) {
        return LM_IMAGE_BASE;
    }
    for (i = 0u; i < g_nmod; ++i) {
        if (strcmp(g_mod[i], name) == 0) {
            return FAKE_MODULE + i * MODULE_STEP;
        }
    }
    if (g_nmod == 128u) {
        die("module table full");
    }
    strcpy(g_mod[g_nmod], name);
    return FAKE_MODULE + g_nmod++ * MODULE_STEP;
}
static const char *module_name(uint32_t h) {
    uint32_t i = (h - FAKE_MODULE) / MODULE_STEP;
    return h == LM_IMAGE_BASE ? SELF_DLL : (h >= FAKE_MODULE && i < g_nmod) ? g_mod[i] : NULL;
}
static void narrow(uint32_t wide, char *out, int cap) {
    out[0] = '\0';
    WideCharToMultiByte(CP_ACP, 0, (const wchar_t *)GP(wide), -1, out, cap, NULL, NULL);
    out[cap - 1] = '\0';
}

/* ---- shims: KERNEL32 ------------------------------------------------------------------ */

#define SHIM(n) static uint32_t sh_##n(lift_ctx *c, const uint32_t *a)
#define LAST_ERROR() wr32(FS_BASE + TEB_LAST_ERROR, GetLastError())

static __declspec(thread) uint32_t g_tls[TLS_SLOTS]; /* this thread's TlsAlloc and FlsAlloc slots */
static uint32_t g_tls_next = 1u;
static uint32_t g_cmdline_a, g_cmdline_w, g_unhandled_filter;

SHIM(GetLastError) { return rd32(FS_BASE + TEB_LAST_ERROR); }
SHIM(SetLastError) { wr32(FS_BASE + TEB_LAST_ERROR, a[0]); return 0u; }
SHIM(GetSystemTimeAsFileTime) { GetSystemTimeAsFileTime((FILETIME *)GP(a[0])); return 0u; }
SHIM(GetCurrentProcessId) { return GetCurrentProcessId(); }
SHIM(GetCurrentThreadId) { return GetCurrentThreadId(); }
SHIM(GetCurrentProcess) { return 0xffffffffu; }
SHIM(GetCurrentThread) { return 0xfffffffeu; }
SHIM(GetTickCount) { return GetTickCount(); }
SHIM(QueryPerformanceCounter) { return (uint32_t)QueryPerformanceCounter((LARGE_INTEGER *)GP(a[0])); }
SHIM(QueryPerformanceFrequency) { return (uint32_t)QueryPerformanceFrequency((LARGE_INTEGER *)GP(a[0])); }
SHIM(GetVersion) { return GetVersion(); }
SHIM(GetVersionExA) { return (uint32_t)GetVersionExA((OSVERSIONINFOA *)GP(a[0])); }
SHIM(GetVersionExW) { return (uint32_t)GetVersionExW((OSVERSIONINFOW *)GP(a[0])); }
SHIM(IsProcessorFeaturePresent) { return (uint32_t)IsProcessorFeaturePresent(a[0]); }
SHIM(IsDebuggerPresent) { return 0u; }
SHIM(Sleep) {
    if (g_stop_event != NULL && a[0] != 0u) {
        WaitForSingleObject(g_stop_event, a[0]);
    } else {
        Sleep(a[0]);
    }
    return 0u;
}
SHIM(SleepEx) {
    if (g_stop_event != NULL && a[0] != 0u) {
        DWORD r = WaitForSingleObjectEx(g_stop_event, a[0], (BOOL)a[1]);
        return r == WAIT_IO_COMPLETION ? WAIT_IO_COMPLETION : 0u;
    }
    return SleepEx(a[0], (BOOL)a[1]);
}
SHIM(SwitchToThread) { return (uint32_t)SwitchToThread(); }
SHIM(EncodePointer) { return a[0]; }
SHIM(DecodePointer) { return a[0]; }
SHIM(SetUnhandledExceptionFilter) { uint32_t old = g_unhandled_filter; g_unhandled_filter = a[0]; return old; }
/* --last-frame: called on a host thread that is about to end the run. The next Present saves its frame to the path
 * (import dispatch, is_present) and signals; the run ends then, or after 10 s with no frame presented, or at once
 * when something else ends it meanwhile. */
static void last_frame_first(void) {
    HANDLE both[2];
    if (g_last_frame_path[0] == '\0' || g_last_frame_done == NULL || _InterlockedCompareExchange(&g_last_frame_due, 1, 0) != 0) {
        return;
    }
    both[0] = g_last_frame_done;
    both[1] = g_stop_event;
    if (WaitForMultipleObjects(2u, both, FALSE, 10000u) == WAIT_TIMEOUT) {
        printf("[last-frame] no frame presented in the 10 s before the end: %s not written\n", g_last_frame_path);
    }
}

/* --stop-after: a host thread (no guest context) that ends the run once its seconds have passed since it was armed,
 * the way time_limit_thread does for --max-seconds. */
static DWORD WINAPI stop_after_thread(LPVOID unused) {
    (void)unused;
    if (WaitForSingleObject(g_stop_event, g_stop_after.seconds * 1000u) == WAIT_TIMEOUT) {
        last_frame_first();
        _InterlockedExchange(&g_event_stop_hit, 1);
        _InterlockedExchange(&g_stopping, 1);
        SetEvent(g_stop_event);
    }
    return 0u;
}

/* Arms --stop-after once: what came ("guest address ..." or the log line) is kept for report(). Called on guest
 * threads, so integer arithmetic only (the guest's MXCSR is live). */
static void stop_after_arm(const char *kind, const char *what) {
    LARGE_INTEGER now, freq;
    uint64_t ms;
    size_t n;
    HANDLE t;
    if (_InterlockedExchange(&g_stop_after_armed, 1) != 0) {
        return;
    }
    while (*what == '\r' || *what == '\n' || *what == ' ') {
        ++what;
    }
    n = strcspn(what, "\r\n");
    snprintf(g_stop_after_what, sizeof g_stop_after_what, "%s%.*s%s", kind, (int)(n < 150u ? n : 150u), what,
             kind[0] != '\0' && kind[strlen(kind) - 1u] == '"' ? "\"" : "");
    QueryPerformanceCounter(&now);
    QueryPerformanceFrequency(&freq);
    ms = (uint64_t)(now.QuadPart - g_started.QuadPart) * 1000u / (uint64_t)freq.QuadPart;
    printf("[stop-after] %s came at %llu.%03llu s, frame %llu: the run ends %u s later\n", g_stop_after_what,
           (unsigned long long)(ms / 1000u), (unsigned long long)(ms % 1000u), (unsigned long long)g_present_count,
           g_stop_after.seconds);
    t = CreateThread(NULL, 0u, stop_after_thread, NULL, 0u, NULL);
    if (t == NULL) {
        stop("--stop-after: cannot start its thread (error %lu)", GetLastError());
        return;
    }
    CloseHandle(t);
}

/* A line of the game's log: the next --input on: entry waits for it, and --stop-after log:TEXT. */
static void mem_line(const char *where);
static volatile LONG g_menu_memory; /* the [memory] line at the game's first TIME TO FIRST FRAME line is printed */
static void input_log(const char *text) {
    const char *hit;
    if (g_menu_memory == 0 && strstr(text, "TIME TO FIRST FRAME") != NULL && _InterlockedExchange(&g_menu_memory, 1) == 0) {
        mem_line("menu (the game's TIME TO FIRST FRAME line)");
    }
    if (g_stop_after_on && g_stop_after.is_log && g_stop_after_armed == 0
        && (hit = strstr(text, g_stop_after.text)) != NULL) {
        char line[160];
        inp_line_of(text, hit, line, sizeof line); /* the text can hold several lines */
        stop_after_arm("the log line \"", line);
    }
    if ((uint32_t)g_inp.fired < g_inp.ntrig) {
        uint64_t cur = (uint64_t)g_present_count;
        int fired;
        EnterCriticalSection(&g_win_lock);
        fired = inp_log(&g_inp, text, cur);
        LeaveCriticalSection(&g_win_lock);
        if (fired) {
            printf("[input] on:%s came at frame %llu\n", g_inp.trigger[g_inp.fired - 1], (unsigned long long)cur);
        }
    }
}
SHIM(OutputDebugStringA) {
    fprintf(stderr, "guest: %s", (const char *)GP(a[0]));
    if (a[0] != 0u) {
        input_log((const char *)GP(a[0]));
    }
    return 0u;
}
SHIM(OutputDebugStringW) {
    char buf[1024] = "";
    if (a[0] != 0u) {
        narrow(a[0], buf, sizeof buf);
    }
    fprintf(stderr, "guest: %s", buf);
    input_log(buf);
    return 0u;
}
static int process_exit(const char *why);
static void report(int stopped);
/* The process ends as ExitProcess(code) ends it on Windows: the other guest threads stop, the DLL gets
 * DLL_PROCESS_DETACH (lpReserved 1) on this thread, then the report, and live.exe's exit code is the guest's (1 when
 * the display mode changed, as for every run). The DLL CRT's exit() comes here from 0x1168d2a7. A second
 * ExitProcess while the first one's detach runs ends the process at once, as on Windows. */
SHIM(ExitProcess) {
    int stopped = 0;
    (void)c;
    printf("REACHED: guest ExitProcess(%u), called from %08x on thread %lu at frame %llu\n", a[0], a[-1],
           GetCurrentThreadId(), (unsigned long long)g_present_count);
    if (g_exit_tid == 0) {
        stopped = process_exit("the guest's ExitProcess");
    }
    report(stopped && g_stop[0] != '\0');
    fflush(NULL);
    TerminateProcess(GetCurrentProcess(), g_display_changed || (stopped && g_stop[0] != '\0') ? 1u : a[0]);
    return 0u;
}
/* TerminateProcess stays a STOP that names its caller: the image refers to its import slot at 188 places, the CRT's
 * exit path (0x1168d295) only when its process-end policy (0x116a8c48) does not say ExitProcess. */
SHIM(TerminateProcess) { stop("guest called TerminateProcess(%08x, %u) from %08x", a[0], a[1], a[-1]); return 0u; }

/* ---- shims: guest x86 SEH (RaiseException, RtlUnwind) ------------------------------------------ */

static int guest_call(uint32_t entry, uint32_t nargs, const uint32_t *args);

static void ctx_save(uint32_t dst, const lift_ctx *c, uint32_t eip, uint32_t esp) {
    uint32_t eflags = 0x202u | c->cf | ((uint32_t)c->pf << 2) | ((uint32_t)c->af << 4) | ((uint32_t)c->zf << 6)
                      | ((uint32_t)c->sf << 7) | ((uint32_t)c->df << 10) | ((uint32_t)c->of << 11);
    memset(GP(dst), 0, 0x2ccu);
    wr32(dst + 0x00u, 0x00010007u); /* CONTEXT_FULL */
    wr32(dst + 0x90u, 0x53u);       /* SegFs */
    wr32(dst + 0x94u, 0x2bu);       /* SegEs */
    wr32(dst + 0x98u, 0x2bu);       /* SegDs */
    wr32(dst + 0x9cu, c->r[LM_EDI]);
    wr32(dst + 0xa0u, c->r[LM_ESI]);
    wr32(dst + 0xa4u, c->r[LM_EBX]);
    wr32(dst + 0xa8u, c->r[LM_EDX]);
    wr32(dst + 0xacu, c->r[LM_ECX]);
    wr32(dst + 0xb0u, c->r[LM_EAX]);
    wr32(dst + 0xb4u, c->r[LM_EBP]);
    wr32(dst + 0xb8u, eip);
    wr32(dst + 0xbcu, 0x23u); /* SegCs */
    wr32(dst + 0xc0u, eflags);
    wr32(dst + 0xc4u, esp);
    wr32(dst + 0xc8u, 0x2bu); /* SegSs */
}

static void ctx_restore(lift_ctx *c, uint32_t src) {
    uint32_t eflags = rd32(src + 0xc0u);
    c->r[LM_EDI] = rd32(src + 0x9cu);
    c->r[LM_ESI] = rd32(src + 0xa0u);
    c->r[LM_EBX] = rd32(src + 0xa4u);
    c->r[LM_EDX] = rd32(src + 0xa8u);
    c->r[LM_ECX] = rd32(src + 0xacu);
    c->r[LM_EAX] = rd32(src + 0xb0u);
    c->r[LM_EBP] = rd32(src + 0xb4u);
    c->eip = rd32(src + 0xb8u);
    c->r[LM_ESP] = rd32(src + 0xc4u);
    c->cf = (uint8_t)(eflags & 1u);
    c->pf = (uint8_t)((eflags >> 2) & 1u);
    c->af = (uint8_t)((eflags >> 4) & 1u);
    c->zf = (uint8_t)((eflags >> 6) & 1u);
    c->sf = (uint8_t)((eflags >> 7) & 1u);
    c->df = (uint8_t)((eflags >> 10) & 1u);
    c->of = (uint8_t)((eflags >> 11) & 1u);
}

/* EXCEPTION_RECORD.ExceptionFlags */
#define EXC_NONCONTINUABLE 0x01u
#define EXC_NESTED_CALL 0x10u

/* The dispatcher's own registrations. Windows calls every exception and unwind handler through a helper that links
 * a registration of three dwords (next, handler, the frame the handler is called for) at fs:[0] for the length of
 * the call, and the C runtime depends on it: _UnwindNestedFrames (0x116bf033) saves the registration it finds at
 * fs:[0], calls RtlUnwind and links the saved one back in on top, and _JumpToContinuation (0x116bf003) takes the top
 * registration off before it jumps behind a catch block. Without the dispatcher's registration, a catch in the
 * function whose registration is on top (a try block around a call that throws, as in 0x10c93c00) links that
 * registration to itself, and the next walk of the chain does not end. The handlers of these registrations are
 * tokens that are never mapped, and the walks act for them: one met by an exception walk means the exception was
 * raised while a handler ran (ExceptionNestedException; the walk goes on with EXCEPTION_NESTED_CALL set until it has
 * passed the frame that handler was called for), one met by an unwind walk means the unwind reached an unwind in
 * progress (ExceptionCollidedUnwind; it goes on from the registration that unwind had reached). */
#define SEH_END 0xffffffffu
#define SEH_NESTED 0xffffffe0u   /* around exception handlers */
#define SEH_COLLIDED 0xffffffe8u /* around unwind handlers */
static int g_log_exceptions;     /* --log-exceptions: a line per guest exception, fault and unwind */
static __declspec(thread) uint32_t g_seh_offers; /* exception handlers called on this thread */

/* Whether reg can be a registration of the calling thread: aligned and on its stack, which Windows checks too. */
static int seh_on_stack(uint32_t reg) {
    return (reg & 3u) == 0u && reg >= rd32(FS_BASE + 8u) && reg + 8u <= rd32(FS_BASE + 4u);
}

/* Calls handler(hargs) with the dispatcher's registration (token) linked at rec, which is ESP for the call.
 * Returns 1 when the run stopped, else 0 with the handler's disposition in *disp. */
static int seh_call(lift_ctx *c, uint32_t rec, uint32_t token, uint32_t handler, const uint32_t *hargs, uint32_t *disp) {
    wr32(rec, rd32(FS_BASE));
    wr32(rec + 4u, token);
    wr32(rec + 8u, hargs[1]);
    wr32(FS_BASE, rec);
    c->r[LM_ESP] = rec;
    if (guest_call(handler, 4u, hargs)) {
        return 1;
    }
    wr32(FS_BASE, rd32(rec));
    *disp = c->r[LM_EAX];
    return 0;
}

/* RtlDispatchException for the calling thread: the exception record at exc, its context at ctx and the dispatcher
 * context (a dword) at dc are offered to the handlers on the fs:[0] chain. rec is the lowest dword of the frame
 * they are in; the dispatcher's registration goes there and the handlers run below it. 0: a handler returned
 * ExceptionContinueExecution (it may have changed the context); 1: the run stopped; 2: no handler took it. A
 * handler that resumes somewhere else (behind a catch block, in an __except block) leaves through run's non-local
 * exit, and then this does not return. */
static int seh_dispatch(lift_ctx *c, uint32_t exc, uint32_t ctx, uint32_t dc, uint32_t rec) {
    uint32_t reg = rd32(FS_BASE), nested = 0u;
    while (reg != SEH_END) {
        uint32_t next, handler, disp = 1u; /* ExceptionContinueSearch */
        if (!seh_on_stack(reg)) {
            if (g_log_exceptions) {
                printf("exception %08x: registration %08x is not on the thread's stack\n", rd32(exc), reg);
            }
            return 2;
        }
        handler = rd32(reg + 4u);
        if (handler == SEH_NESTED) {
            wr32(dc, rd32(reg + 8u));
            disp = 2u;
        } else if (handler != SEH_COLLIDED) {
            uint32_t hargs[4] = {exc, reg, ctx, dc};
            ++g_seh_offers;
            if (seh_call(c, rec, SEH_NESTED, handler, hargs, &disp)) {
                return 1;
            }
        }
        if (reg == nested) {
            wr32(exc + 4u, rd32(exc + 4u) & ~EXC_NESTED_CALL);
            nested = 0u;
        }
        if (disp == 0u) {
            if ((rd32(exc + 4u) & EXC_NONCONTINUABLE) != 0u) {
                /* Windows raises STATUS_NONCONTINUABLE_EXCEPTION here; not modelled. */
                stop("SEH handler %08x continued the noncontinuable exception %08x", handler, rd32(exc));
                return 1;
            }
            return 0;
        }
        if (disp == 2u) {
            wr32(exc + 4u, rd32(exc + 4u) | EXC_NESTED_CALL);
            if (rd32(dc) > nested) {
                nested = rd32(dc);
            }
        } else if (disp != 1u) {
            stop("SEH handler %08x returned disposition %u for exception %08x", handler, disp, rd32(exc));
            return 1;
        }
        next = rd32(reg); /* after the handler, as Windows reads it */
        if (next != SEH_END && next <= reg) {
            stop("guest SEH chain does not ascend: registration %08x links to %08x", reg, next);
            return 1;
        }
        reg = next;
    }
    return 2;
}

SHIM(RaiseException) {
    uint32_t orig_esp = c->r[LM_ESP], ret_ip = rd32(orig_esp), caller_esp = orig_esp + 20u;
    uint32_t frame = (orig_esp - 0x380u) & ~15u;
    uint32_t exc_rec = frame, ctx_addr = frame + 0x60u, disp_ctx = frame + 0x340u;
    uint32_t n = a[2] > 15u ? 15u : a[2], i, code = a[0];
    if (!guest_writable(frame - 12u, orig_esp)) {
        stop("no writable guest stack below %08x for exception %08x", orig_esp, code);
        return 0u;
    }
    memset(GP(exc_rec), 0, 80u);
    wr32(exc_rec + 0x00u, a[0]);
    wr32(exc_rec + 0x04u, a[1]);
    wr32(exc_rec + 0x0cu, ret_ip);
    wr32(exc_rec + 0x10u, n);
    if (n != 0u && a[3] != 0u) {
        for (i = 0u; i < n; ++i) {
            wr32(exc_rec + 0x14u + 4u * i, rd32(a[3] + 4u * i));
        }
    }
    ctx_save(ctx_addr, c, ret_ip, caller_esp);
    memset(GP(disp_ctx), 0, 16u);
    if (g_log_exceptions) {
        printf("exception %08x raised at %08x, registration %08x on top (thread %lu)\n", code, ret_ip, rd32(FS_BASE),
               GetCurrentThreadId());
    }
    switch (seh_dispatch(c, exc_rec, ctx_addr, disp_ctx, frame - 12u)) {
    case 0:
        ctx_restore(c, ctx_addr);
        lift_leave(c);
        return 0u;
    case 1:
        return 0u;
    default:
        break;
    }
    stop("unhandled guest exception %08x at %08x", code, ret_ip);
    return 0u;
}

SHIM(RtlUnwind) {
    uint32_t target_frame = a[0], target_ip = a[1], exc_rec = a[2], ret_val = a[3];
    uint32_t orig_esp = c->r[LM_ESP], caller_ret = rd32(orig_esp);
    uint32_t ebx = c->r[LM_EBX], esi = c->r[LM_ESI], edi = c->r[LM_EDI], ebp = c->r[LM_EBP];
    uint32_t frame = (orig_esp - 0x380u) & ~15u;
    uint32_t ctx_addr = frame + 0x60u, disp_ctx = frame + 0x340u, reg;
    if (!guest_writable(frame - 12u, orig_esp)) {
        stop("no writable guest stack below %08x for an unwind", orig_esp);
        return 0u;
    }
    if (exc_rec == 0u) {
        exc_rec = frame;
        memset(GP(exc_rec), 0, 80u);
        wr32(exc_rec + 0x00u, 0xc0000027u); /* STATUS_UNWIND */
        wr32(exc_rec + 0x0cu, caller_ret);
    }
    wr32(exc_rec + 0x04u, rd32(exc_rec + 0x04u) | (target_frame == 0u ? 6u : 2u));
    ctx_save(ctx_addr, c, target_ip != 0u ? target_ip : caller_ret, orig_esp + 20u);
    wr32(ctx_addr + 0xb0u, ret_val);
    memset(GP(disp_ctx), 0, 16u);
    if (g_log_exceptions) {
        printf("unwind to registration %08x (handler %08x) for exception %08x, called from %08x (thread %lu)\n",
               target_frame, target_frame != 0u ? rd32(target_frame + 4u) : 0u, rd32(exc_rec), caller_ret,
               GetCurrentThreadId());
    }
    reg = rd32(FS_BASE + 0x00u);
    while (reg != SEH_END && reg != target_frame) {
        uint32_t handler, disp = 1u; /* ExceptionContinueSearch */
        if (target_frame != 0u && target_frame < reg) {
            stop("RtlUnwind: target registration %08x is below registration %08x", target_frame, reg);
            return 0u;
        }
        if (!seh_on_stack(reg)) {
            stop("RtlUnwind: registration %08x is not on the thread's stack", reg);
            return 0u;
        }
        handler = rd32(reg + 4u);
        if (handler == SEH_COLLIDED) {
            wr32(disp_ctx, rd32(reg + 8u));
            disp = 3u;
        } else if (handler != SEH_NESTED) {
            uint32_t hargs[4] = {exc_rec, reg, ctx_addr, disp_ctx};
            if (seh_call(c, frame - 12u, SEH_COLLIDED, handler, hargs, &disp)) {
                return 0u;
            }
        }
        if (disp == 3u) { /* ExceptionCollidedUnwind: on from where the outer unwind was */
            reg = rd32(disp_ctx);
        } else if (disp != 1u) {
            stop("unwind handler %08x returned disposition %u", handler, disp);
            return 0u;
        }
        if (rd32(reg) != SEH_END && rd32(reg) <= reg) {
            stop("guest SEH chain does not ascend: registration %08x links to %08x", reg, rd32(reg));
            return 0u;
        }
        wr32(FS_BASE + 0x00u, rd32(reg));
        reg = rd32(reg);
    }
    if (reg != target_frame && target_frame != 0u) {
        stop("RtlUnwind: target registration %08x is not on the chain", target_frame);
        return 0u;
    }
    c->r[LM_EBX] = ebx;
    c->r[LM_ESI] = esi;
    c->r[LM_EDI] = edi;
    c->r[LM_EBP] = ebp;
    if (target_ip != 0u && target_ip != caller_ret) {
        c->r[LM_EAX] = ret_val;
        c->r[LM_ESP] = orig_esp + 20u;
        c->eip = target_ip;
        lift_leave(c);
        return 0u;
    }
    c->r[LM_ESP] = orig_esp;
    return ret_val;
}

/* Heap: one guest heap serves every heap handle. */
SHIM(GetProcessHeap) { return 0x00010000u; }
SHIM(GetProcessHeaps) {
    if (a[0] >= 1u && a[1] != 0u) {
        wr32(a[1], 0x00010000u);
    }
    return 1u;
}
SHIM(HeapCreate) { static volatile long n; return 0x00020000u + ((uint32_t)_InterlockedIncrement(&n) << 4); }
SHIM(HeapDestroy) { return 1u; }
SHIM(HeapSetInformation) { return 1u; }
SHIM(HeapValidate) { return 1u; }
SHIM(HeapAlloc) {
    uint32_t p = galloc(a[2], (a[1] & HEAP_ZERO_MEMORY) != 0u);
    if (p == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
    }
    return p;
}
SHIM(HeapFree) { gfree(a[2]); return 1u; }
SHIM(HeapSize) { return blk_class(a[2], "HeapSize") != 0u ? rd32(a[2] - 8u) : 0xffffffffu; }
SHIM(HeapReAlloc) {
    uint32_t p = a[2], size = a[3], cls = blk_class(p, "HeapReAlloc"), old, q;
    if (cls == 0u) {
        return 0u;
    }
    EnterCriticalSection(&g_heap_lock);
    old = rd32(p - 8u);
    if (size <= blk_room(p, cls) && size <= 0x20000000u) {
        wr32(p - 8u, size);
        g_heap_live += (uint64_t)size - old;
        g_heap_live_peak = g_heap_live > g_heap_live_peak ? g_heap_live : g_heap_live_peak;
        LeaveCriticalSection(&g_heap_lock);
        q = p;
    } else {
        LeaveCriticalSection(&g_heap_lock);
        if ((a[1] & HEAP_REALLOC_IN_PLACE_ONLY) != 0u || (q = galloc(size, 0)) == 0u) {
            wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
            return 0u;
        }
        memcpy(GP(q), GP(p), old < size ? old : size);
        gfree(p);
    }
    if ((a[1] & HEAP_ZERO_MEMORY) != 0u && size > old) {
        memset(GP(q + old), 0, size - old);
    }
    return q;
}
/* Virtual memory. Committed pages get the protection asked for (see vm_protect). */
static uint32_t virtual_alloc(const uint32_t *a);
SHIM(VirtualAlloc) {
    uint32_t p;
    if (!prot_valid(a[3])) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return 0u;
    }
    p = virtual_alloc(a);
    if (p != 0u && (a[2] & MEM_COMMIT) != 0u && a[3] != PAGE_READWRITE) {
        EnterCriticalSection(&g_lock);
        vm_protect(p, (a[0] != 0u ? a[0] : p) + a[1], a[3]);
        LeaveCriticalSection(&g_lock);
    }
    return p;
}
static uint32_t virtual_alloc(const uint32_t *a) {
    uint32_t p;
    if (g_place_i < g_place_n) {
        /* --place: the original's calls in order (address, size, type, protection, result). The same request gets
         * the same address, so both runs have one memory layout; a different request is a divergence. */
        const uint32_t *r = g_place[g_place_i++];
        if (r[0] != a[0] && (r[0] == 0u || a[0] == 0u || r[1] != a[1] || r[2] != a[2])) {
            stop("VirtualAlloc call %u asks for (%08x, %x, %x); the original asked for (%08x, %x, %x)", g_place_i - 1u, a[0], a[1],
                 a[2], r[0], r[1], r[2]);
            return 0u;
        }
        if (r[1] != a[1] || r[2] != a[2]) {
            stop("VirtualAlloc call %u asks for size %x type %x; the original asked for size %x type %x", g_place_i - 1u, a[1],
                 a[2], r[1], r[2]);
            return 0u;
        }
        p = r[4] != 0u ? vm_alloc(a[0] != 0u ? a[0] : r[4], a[1], a[2]) : 0u;
        if (p != r[4]) {
            stop("VirtualAlloc call %u: the original's address %08x cannot be used here (got %08x)", g_place_i - 1u, r[4], p);
        }
        return p;
    }
    p = vm_alloc(a[0], a[1], a[2]);
    if (p == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, a[0] != 0u ? ERROR_INVALID_ADDRESS : ERROR_NOT_ENOUGH_MEMORY);
    }
    return p;
}
SHIM(VirtualFree) {
    uint32_t ok = (uint32_t)vm_free(a[0], a[1], a[2]);
    if (!ok) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_ADDRESS);
    }
    return ok;
}
SHIM(VirtualQuery) {
    if (a[2] < 28u) {
        return 0u;
    }
    vm_query(a[0], a[1]);
    return 28u;
}
/* The pages must be committed and of one allocation. Not modelled: a size of 0 (taken as an error here), and that
 * Windows keeps an image page copy-on-write when it is made read-write. */
SHIM(VirtualProtect) {
    uint32_t lo = a[0] & ~0xfffu, hi = (uint32_t)(((uint64_t)a[0] + a[1] + 0xfffu) & ~0xfffull), pn, err = 0u, old = 0u;
    if (a[3] == 0u || !guest_writable(a[3], a[3] + 4u)) {
        err = ERROR_NOACCESS;
    } else if (!prot_valid(a[2]) || a[1] == 0u || hi <= lo) {
        err = ERROR_INVALID_PARAMETER;
    } else {
        EnterCriticalSection(&g_lock);
        for (pn = lo >> 12; pn < hi >> 12; ++pn) {
            if (g_pstate[pn] != PG_COMMITTED || g_pbase[pn] != g_pbase[lo >> 12]) {
                err = ERROR_INVALID_ADDRESS;
                break;
            }
        }
        if (err == 0u) {
            old = g_pprot[lo >> 12];
            vm_protect(lo, hi, a[2]);
        }
        LeaveCriticalSection(&g_lock);
    }
    if (err != 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, err);
        return 0u;
    }
    wr32(a[3], old);
    return 1u;
}

/* Process start-up data. */
SHIM(GetStartupInfoA) { memset(GP(a[0]), 0, 68u); wr32(a[0], 68u); return 0u; }
SHIM(GetStdHandle) { return (uint32_t)(uintptr_t)GetStdHandle(a[0]); }
SHIM(GetFileType) { return GetFileType(H(a[0])); }
SHIM(SetHandleCount) { return a[0]; }
SHIM(GetCommandLineA) { return g_cmdline_a; }
SHIM(GetCommandLineW) { return g_cmdline_w; }
/* The environment Windows gives a 32-bit process on a 64-bit machine: PROCESSOR_ARCHITECTURE is x86 with the
 * machine's own in PROCESSOR_ARCHITEW6432, and the program-files variables name the 32-bit folders. */
SHIM(GetEnvironmentStringsW) {
    wchar_t *env = GetEnvironmentStringsW(), *out, *q;
    const wchar_t *p, *files = NULL, *common = NULL;
    size_t total = 2u;
    uint32_t g;
    for (p = env; *p != L'\0'; p += wcslen(p) + 1u) {
        total += wcslen(p) + 1u;
        if (_wcsnicmp(p, L"ProgramFiles(x86)=", 18u) == 0) {
            files = p + 18;
        } else if (_wcsnicmp(p, L"CommonProgramFiles(x86)=", 24u) == 0) {
            common = p + 24;
        }
    }
    out = q = malloc((total + 2u * MAX_PATH + 128u) * sizeof *out);
    if (out == NULL) {
        die("out of memory");
    }
    for (p = env; *p != L'\0'; p += wcslen(p) + 1u) {
        if (_wcsnicmp(p, L"PROCESSOR_ARCHITECTURE=", 23u) == 0) {
            q += swprintf(q, 64u, L"PROCESSOR_ARCHITECTURE=x86") + 1;
            q += swprintf(q, 64u, L"PROCESSOR_ARCHITEW6432=%.32ls", p + 23) + 1;
        } else if (files != NULL && _wcsnicmp(p, L"ProgramFiles=", 13u) == 0) {
            q += swprintf(q, MAX_PATH + 32u, L"ProgramFiles=%.260ls", files) + 1;
        } else if (common != NULL && _wcsnicmp(p, L"CommonProgramFiles=", 19u) == 0) {
            q += swprintf(q, MAX_PATH + 32u, L"CommonProgramFiles=%.260ls", common) + 1;
        } else {
            wcscpy(q, p);
            q += wcslen(p) + 1u;
        }
    }
    *q++ = L'\0';
    g = gdup(out, (uint32_t)((q - out) * sizeof *q));
    free(out);
    FreeEnvironmentStringsW(env);
    return g;
}
SHIM(FreeEnvironmentStringsW) { gfree(a[0]); return 1u; }

/* Code pages and locale: the buffers have the same layout at both widths. */
SHIM(GetACP) { return GetACP(); }
SHIM(GetOEMCP) { return GetOEMCP(); }
SHIM(IsValidCodePage) { return (uint32_t)IsValidCodePage(a[0]); }
SHIM(GetCPInfo) { return (uint32_t)GetCPInfo(a[0], (CPINFO *)GP(a[1])); }
SHIM(GetUserDefaultLCID) { return GetUserDefaultLCID(); }
SHIM(IsValidLocale) { return (uint32_t)IsValidLocale(a[0], a[1]); }
SHIM(WideCharToMultiByte) {
    uint32_t r = (uint32_t)WideCharToMultiByte(a[0], a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5], PTR(a[6]), PTR(a[7]));
    LAST_ERROR();
    return r;
}
SHIM(MultiByteToWideChar) {
    uint32_t r = (uint32_t)MultiByteToWideChar(a[0], a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5]);
    LAST_ERROR();
    return r;
}
SHIM(GetStringTypeW) { return (uint32_t)GetStringTypeW(a[0], PTR(a[1]), (int)a[2], PTR(a[3])); }
SHIM(LCMapStringW) {
    uint32_t r = (uint32_t)LCMapStringW(a[0], a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5]);
    LAST_ERROR();
    return r;
}
SHIM(GetLocaleInfoW) { return (uint32_t)GetLocaleInfoW(a[0], a[1], PTR(a[2]), (int)a[3]); }
SHIM(LCMapStringEx) {
    uint32_t r = (uint32_t)LCMapStringEx(PTR(a[0]), a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5], PTR(a[6]), NULL, 0);
    LAST_ERROR();
    return r;
}
SHIM(CompareStringEx) {
    uint32_t r = (uint32_t)CompareStringEx(PTR(a[0]), a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5], PTR(a[6]), NULL, 0);
    LAST_ERROR();
    return r;
}
SHIM(CompareStringW) { return (uint32_t)CompareStringW(a[0], a[1], PTR(a[2]), (int)a[3], PTR(a[4]), (int)a[5]); }
SHIM(GetLocaleInfoA) { return (uint32_t)GetLocaleInfoA(a[0], a[1], PTR(a[2]), (int)a[3]); }
SHIM(GetLocaleInfoEx) { return (uint32_t)GetLocaleInfoEx(PTR(a[0]), a[1], PTR(a[2]), (int)a[3]); }
SHIM(GetUserDefaultLocaleName) { return (uint32_t)GetUserDefaultLocaleName(PTR(a[0]), (int)a[1]); }
SHIM(IsValidLocaleName) { return (uint32_t)IsValidLocaleName(PTR(a[0])); }
SHIM(LCIDToLocaleName) { return (uint32_t)LCIDToLocaleName(a[0], PTR(a[1]), (int)a[2], a[3]); }
SHIM(LocaleNameToLCID) { return LocaleNameToLCID(PTR(a[0]), a[1]); }
SHIM(AreFileApisANSI) { return (uint32_t)AreFileApisANSI(); }
SHIM(GetSystemTimePreciseAsFileTime) { GetSystemTimePreciseAsFileTime((FILETIME *)GP(a[0])); return 0u; }
SHIM(GetTickCount64) {
    uint64_t t = GetTickCount64();
    c->r[LM_EDX] = (uint32_t)(t >> 32);
    return (uint32_t)t;
}

/* Modules. Handles other than the game DLL stand for a name; GetProcAddress
 * hands out an import slot, so an unimplemented function stops the run only
 * when it is called.
 *
 * GetModuleHandle answers only for a module the original process has: the executable, the game DLL, the DLLs of
 * the image's import table, ntdll.dll, kernel32.dll and kernelbase.dll (in every process), the API set names
 * (api-ms-win-*, which resolve to them), and a name a LoadLibrary shim has answered with a handle. Any other name is
 * a module never loaded: NULL and ERROR_MOD_NOT_FOUND, and one [module] line per name. The image's GetModuleHandle
 * sites name kernel32 (0x10004755, 0x10104d0d, 0x1011573b), ntdll.dll (0x11303a9e), d3d9.dll (0x11462541, an import),
 * api-ms-win-core-synch-l1-2-0.dll and kernel32.dll (0x11683938, 0x11683949, 0x11686de8), XAudio2_7.dll
 * (0x1166c539, once XAudio2 is made) and mscoree.dll (0x1168d2ff, the DLL CRT's exit path, which calls
 * CorExitProcess only when that module is there). */
static uint32_t data_dir(uint32_t n);
static char g_loaded[64][64], g_absent[32][64];
static uint32_t g_nloaded, g_nabsent;

static int module_present(const char *path) {
    char name[64];
    uint32_t d, i;
    module_key(path, name, sizeof name);
    if (strcmp(name, SELF_DLL) == 0 || strcmp(name, "ntdll.dll") == 0 || strcmp(name, "kernel32.dll") == 0
        || strcmp(name, "kernelbase.dll") == 0 || strncmp(name, "api-ms-win-", 11u) == 0) {
        return 1;
    }
    for (d = data_dir(1u); d != 0u && rd32(d + 12u) != 0u; d += 20u) {
        if (_stricmp((const char *)GP(LM_IMAGE_BASE + rd32(d + 12u)), name) == 0) {
            return 1;
        }
    }
    for (i = 0u; i < g_nloaded; ++i) {
        if (strcmp(g_loaded[i], name) == 0) {
            return 1;
        }
    }
    return 0;
}
/* A LoadLibrary shim answered path with a handle: the module is in the process from now on. */
static void module_now_loaded(const char *path) {
    char name[64];
    module_key(path, name, sizeof name);
    if (!module_present(name) && g_nloaded < sizeof g_loaded / sizeof g_loaded[0]) {
        strcpy(g_loaded[g_nloaded++], name);
    }
    if (strcmp(name, SELF_DLL) == 0) {
        _InterlockedIncrement(&g_self_refs);
    }
}
/* GetModuleHandle of a name: its handle, or 0 with ERROR_MOD_NOT_FOUND for a module never loaded. */
static uint32_t module_lookup(const char *path, const char *api, uint32_t caller) {
    char name[64];
    uint32_t i;
    if (module_present(path)) {
        return module_handle(path);
    }
    module_key(path, name, sizeof name);
    for (i = 0u; i < g_nabsent && strcmp(g_absent[i], name) != 0; ++i) {
    }
    if (i == g_nabsent && g_nabsent < sizeof g_absent / sizeof g_absent[0]) {
        strcpy(g_absent[g_nabsent++], name);
        printf("[module] %s(\"%s\") from %08x: not loaded, NULL\n", api, path, caller);
    }
    wr32(FS_BASE + TEB_LAST_ERROR, ERROR_MOD_NOT_FOUND);
    return 0u;
}
/* A reference to the game DLL taken (GetModuleHandleEx without GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT). */
static void self_reference(uint32_t flags) {
    if ((flags & GET_MODULE_HANDLE_EX_FLAG_PIN) != 0u) {
        _InterlockedExchange(&g_self_pinned, 1);
    } else {
        _InterlockedIncrement(&g_self_refs);
    }
}
SHIM(GetModuleHandleA) { return a[0] == 0u ? FAKE_EXE : module_lookup((const char *)GP(a[0]), "GetModuleHandleA", a[-1]); }
SHIM(GetModuleHandleW) {
    char name[MAX_PATH];
    if (a[0] == 0u) {
        return FAKE_EXE;
    }
    narrow(a[0], name, sizeof name);
    return module_lookup(name, "GetModuleHandleW", a[-1]);
}
static uint32_t module_handle_ex(uint32_t flags, uint32_t name_or_addr, int is_wide, uint32_t out_ptr, uint32_t caller) {
    uint32_t h = 0u;
    if (out_ptr == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return 0u;
    }
    if ((flags & GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS) != 0u) {
        if (name_or_addr >= LM_IMAGE_BASE && name_or_addr < LM_IMAGE_BASE + g_image_size) {
            h = LM_IMAGE_BASE;
        } else if (name_or_addr >= FAKE_EXE && name_or_addr < FAKE_EXE + 0x100000u) {
            h = FAKE_EXE;
        } else {
            wr32(out_ptr, 0u);
            wr32(FS_BASE + TEB_LAST_ERROR, ERROR_MOD_NOT_FOUND);
            return 0u;
        }
        if (h == LM_IMAGE_BASE && (flags & GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT) == 0u) {
            self_reference(flags);
        }
        wr32(out_ptr, h);
        return 1u;
    }
    if (name_or_addr == 0u) {
        h = FAKE_EXE;
    } else if (is_wide) {
        char name[MAX_PATH];
        narrow(name_or_addr, name, sizeof name);
        h = module_lookup(name, "GetModuleHandleExW", caller);
    } else {
        h = module_lookup((const char *)GP(name_or_addr), "GetModuleHandleExA", caller);
    }
    if (h == LM_IMAGE_BASE && (flags & GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT) == 0u) {
        self_reference(flags);
    }
    wr32(out_ptr, h);
    return h != 0u ? 1u : 0u;
}
SHIM(GetModuleHandleExA) { return module_handle_ex(a[0], a[1], 0, a[2], a[-1]); }
SHIM(GetModuleHandleExW) { return module_handle_ex(a[0], a[1], 1, a[2], a[-1]); }
static int is_optional_absent_dll(const char *path) {
    static const char *const absent[] = {
        "atiadlxx.dll", "atiadlxy.dll", "aticfx32.dll", "aticfx64.dll",
        "nvapi.dll", "nvapi64.dll", "amdxc32.dll", "calibswinext.zintelunityrelease.dll"
    };
    const char *base = path, *p;
    size_t i;
    for (p = path; *p != '\0'; ++p) {
        if (*p == '\\' || *p == '/') base = p + 1;
    }
    for (i = 0u; i < sizeof absent / sizeof absent[0]; ++i) {
        if (_stricmp(base, absent[i]) == 0) return 1;
    }
    return 0;
}
SHIM(LoadLibraryA) {
    const char *p = a[0] != 0u ? (const char *)GP(a[0]) : "";
    (void)c;
    if (p[0] == '\0' || is_optional_absent_dll(p)) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_MOD_NOT_FOUND);
        return 0u;
    }
    module_now_loaded(p);
    return module_handle(p);
}
SHIM(LoadLibraryW) {
    char name[MAX_PATH];
    (void)c;
    if (a[0] == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_MOD_NOT_FOUND);
        return 0u;
    }
    narrow(a[0], name, sizeof name);
    if (is_optional_absent_dll(name)) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_MOD_NOT_FOUND);
        return 0u;
    }
    module_now_loaded(name);
    return module_handle(name);
}
SHIM(LoadLibraryExA) { return sh_LoadLibraryA(c, a); }
SHIM(LoadLibraryExW) { return sh_LoadLibraryW(c, a); }
SHIM(FreeLibrary) {
    if (a[0] == LM_IMAGE_BASE) {
        _InterlockedDecrement(&g_self_refs);
    }
    return 1u;
}
/* Every name GetProcAddress finds gets an address, shim or not: a null answer would send the caller (the CRT's table
 * of newer Windows functions, for one) down another path than the original's, and a call of a name without a shim
 * stops the run. Each name handed out without a shim is one "[getprocaddress]" line, the first time, and a row of the
 * report: the names a shim may be needed for. Under g_lock (GetProcAddress is not SH_FREE). */
static uint32_t lookup_without_shim(uint32_t addr, uint32_t caller) {
    import *im = &g_imp[(addr - IMPORT_BASE) / IMPORT_STEP];
    if (im->sh == NULL && !im->looked_up) {
        im->looked_up = 1u;
        printf("[getprocaddress] %s!%s has no shim: looked up from %08x (a call would stop the run)\n", im->dll, im->name,
               caller);
    }
    return addr;
}
SHIM(GetProcAddress) {
    const char *dll = module_name(a[0]);
    char ordinal[16];
    if (a[0] == LM_IMAGE_BASE && a[1] >= 0x10000u) {
        return export_addr((const char *)GP(a[1]));
    }
    if (dll == NULL || a[0] == LM_IMAGE_BASE) {
        stop("GetProcAddress on module %08x is not implemented", a[0]);
        return 0u;
    }
    if (a[1] < 0x10000u) {
        snprintf(ordinal, sizeof ordinal, "#%u", a[1]);
        return lookup_without_shim(import_addr(dll, ordinal, 0u), a[-1]);
    }
    return lookup_without_shim(import_addr(dll, (const char *)GP(a[1]), 0u), a[-1]);
}
static void module_path(uint32_t h, char *out, size_t cap) {
    const char *name = h == 0u || h == FAKE_EXE ? "Rome2.exe" : module_name(h);
    if ((h == 0u || h == FAKE_EXE) && g_exe_path[0] != '\0') {
        snprintf(out, cap, "%s", g_exe_path);
        return;
    }
    snprintf(out, cap, "%s\\%s", g_game_dir, name != NULL ? name : "unknown.dll");
}
SHIM(GetModuleFileNameA) {
    char path[MAX_PATH];
    module_path(a[0], path, sizeof path);
    if (a[2] == 0u) {
        return 0u;
    }
    snprintf((char *)GP(a[1]), a[2], "%s", path);
    return (uint32_t)strlen((const char *)GP(a[1]));
}
SHIM(GetModuleFileNameW) {
    char path[MAX_PATH];
    int n;
    module_path(a[0], path, sizeof path);
    n = MultiByteToWideChar(CP_ACP, 0, path, -1, (wchar_t *)GP(a[1]), (int)a[2]);
    return n > 0 ? (uint32_t)n - 1u : 0u;
}

/* System description. The guest sees a 32-bit x86 process: 4 KiB pages, the user range of a large-address-aware
 * process (0xfffeffff; 0x7ffeffff when mirroring orig32). */
SHIM(IsWow64Process) {
    (void)c;
    if (a[1] != 0u) wr32(a[1], 1u);
    return 1u;
}
SHIM(GetSystemInfo) {
    SYSTEM_INFO si;
    GetNativeSystemInfo(&si);
    memset(GP(a[0]), 0, 36u);
    wr32(a[0] + 4u, 4096u);
    wr32(a[0] + 8u, 0x00010000u);
    wr32(a[0] + 12u, g_vm_hi + 0xffffu);
    wr32(a[0] + 16u, (uint32_t)si.dwActiveProcessorMask);
    wr32(a[0] + 20u, si.dwNumberOfProcessors > 32u ? 32u : si.dwNumberOfProcessors);
    wr32(a[0] + 24u, 586u);
    wr32(a[0] + 28u, 0x00010000u);
    wr32(a[0] + 32u, (uint32_t)si.wProcessorLevel | ((uint32_t)si.wProcessorRevision << 16));
    return 0u;
}
SHIM(GlobalMemoryStatusEx) {
    MEMORYSTATUSEX *ms = (MEMORYSTATUSEX *)GP(a[0]);
    BOOL ok = GlobalMemoryStatusEx(ms); /* physical and page-file figures are the host's */
    ms->ullTotalVirtual = g_vm_hi;
    ms->ullAvailVirtual = g_vm_hi - VM_LO - (g_vm_reserved << 12);
    ms->ullAvailExtendedVirtual = 0u;
    return (uint32_t)ok;
}
SHIM(GetProcessAffinityMask) {
    DWORD_PTR process = 0u, system = 0u;
    BOOL ok = GetProcessAffinityMask(GetCurrentProcess(), &process, &system);
    wr32(a[1], (uint32_t)process);
    wr32(a[2], (uint32_t)system);
    return (uint32_t)ok;
}
SHIM(GetLocalTime) { GetLocalTime((SYSTEMTIME *)GP(a[0])); return 0u; }
SHIM(GetSystemTime) { GetSystemTime((SYSTEMTIME *)GP(a[0])); return 0u; }
SHIM(timeGetTime) { return timeGetTime(); }
SHIM(GetEnvironmentVariableA) { uint32_t r = GetEnvironmentVariableA(PTR(a[0]), PTR(a[1]), a[2]); LAST_ERROR(); return r; }
SHIM(GetEnvironmentVariableW) { uint32_t r = GetEnvironmentVariableW(PTR(a[0]), PTR(a[1]), a[2]); LAST_ERROR(); return r; }
SHIM(GetCurrentDirectoryA) { return GetCurrentDirectoryA(a[0], PTR(a[1])); }
SHIM(GetCurrentDirectoryW) { return GetCurrentDirectoryW(a[0], PTR(a[1])); }
SHIM(SetCurrentDirectoryA) { uint32_t r = (uint32_t)SetCurrentDirectoryA(PTR(a[0])); LAST_ERROR(); return r; }
SHIM(SetCurrentDirectoryW) { uint32_t r = (uint32_t)SetCurrentDirectoryW(PTR(a[0])); LAST_ERROR(); return r; }
SHIM(SetEnvironmentVariableW) { uint32_t r = (uint32_t)SetEnvironmentVariableW(PTR(a[0]), PTR(a[1])); LAST_ERROR(); return r; }
SHIM(ExpandEnvironmentStringsA) { uint32_t r = ExpandEnvironmentStringsA(PTR(a[0]), PTR(a[1]), a[2]); LAST_ERROR(); return r; }
SHIM(ExpandEnvironmentStringsW) { uint32_t r = ExpandEnvironmentStringsW(PTR(a[0]), PTR(a[1]), a[2]); LAST_ERROR(); return r; }
SHIM(GetSystemDirectoryW) { uint32_t r = GetSystemDirectoryW(PTR(a[0]), a[1]); LAST_ERROR(); return r; }
SHIM(GetSystemWindowsDirectoryW) { uint32_t r = GetSystemWindowsDirectoryW(PTR(a[0]), a[1]); LAST_ERROR(); return r; }
SHIM(GetDriveTypeW) { return GetDriveTypeW(PTR(a[0])); }
SHIM(GetTimeZoneInformation) { return GetTimeZoneInformation((TIME_ZONE_INFORMATION *)GP(a[0])); }
SHIM(SystemTimeToTzSpecificLocalTime) {
    uint32_t r = (uint32_t)SystemTimeToTzSpecificLocalTime(PTR(a[0]), PTR(a[1]), PTR(a[2]));
    LAST_ERROR();
    return r;
}
SHIM(GetComputerNameA) { uint32_t r = (uint32_t)GetComputerNameA(PTR(a[0]), PTR(a[1])); LAST_ERROR(); return r; }
SHIM(GetSystemPowerStatus) { uint32_t r = (uint32_t)GetSystemPowerStatus(PTR(a[0])); LAST_ERROR(); return r; }
SHIM(lstrcmpW) { return (uint32_t)lstrcmpW(PTR(a[0]), PTR(a[1])); }
SHIM(lstrlenA) { return (uint32_t)lstrlenA(PTR(a[0])); }
SHIM(VerifyVersionInfoW) {
    ULONGLONG mask = ((uint64_t)a[3] << 32) | a[2];
    uint32_t r = (uint32_t)VerifyVersionInfoW((LPOSVERSIONINFOEXW)GP(a[0]), a[1], mask);
    LAST_ERROR();
    return r;
}
SHIM(VerSetConditionMask) {
    ULONGLONG mask = ((uint64_t)a[1] << 32) | a[0];
    ULONGLONG r = VerSetConditionMask(mask, a[2], (BYTE)a[3]);
    c->r[LM_EDX] = (uint32_t)(r >> 32);
    return (uint32_t)r;
}
SHIM(FormatMessageA) {
    DWORD flags = a[0];
    if (a[6] == 0u) {
        flags |= FORMAT_MESSAGE_IGNORE_INSERTS;
    }
    if ((flags & FORMAT_MESSAGE_ALLOCATE_BUFFER) != 0u) {
        LPSTR host_buf = NULL;
        DWORD n = FormatMessageA(flags, PTR(a[1]), a[2], a[3], (LPSTR)&host_buf, a[5], NULL);
        LAST_ERROR();
        if (n != 0u && host_buf != NULL) {
            wr32(a[4], gdup(host_buf, n + 1u));
            LocalFree(host_buf);
        } else if (a[4] != 0u) {
            wr32(a[4], 0u);
        }
        return n;
    }
    {
        DWORD n = FormatMessageA(flags, PTR(a[1]), a[2], a[3], PTR(a[4]), a[5], NULL);
        LAST_ERROR();
        return n;
    }
}
SHIM(LocalAlloc) {
    uint32_t p = galloc(a[1], (a[0] & LMEM_ZEROINIT) != 0u);
    if (p == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
    }
    return p;
}
SHIM(LocalFree) { gfree(a[0]); return 0u; }
SHIM(GlobalAlloc) {
    uint32_t p = galloc(a[1], (a[0] & GMEM_ZEROINIT) != 0u);
    if (p == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
    }
    return p;
}
SHIM(GlobalLock) { return a[0]; }
SHIM(GlobalUnlock) { return 0u; }
SHIM(timeBeginPeriod) { return timeBeginPeriod(a[0]); }
SHIM(timeEndPeriod) { return timeEndPeriod(a[0]); }
SHIM(GetFileVersionInfoSizeW) { uint32_t r = GetFileVersionInfoSizeW(PTR(a[0]), PTR(a[1])); LAST_ERROR(); return r; }
SHIM(GetFileVersionInfoW) { uint32_t r = (uint32_t)GetFileVersionInfoW(PTR(a[0]), a[1], a[2], PTR(a[3])); LAST_ERROR(); return r; }
SHIM(VerQueryValueW) {
    LPVOID val = NULL;
    UINT len = 0u;
    BOOL ok = VerQueryValueW(PTR(a[0]), PTR(a[1]), &val, &len);
    if (ok) {
        if (a[2] != 0u) {
            wr32(a[2], val != NULL ? (uint32_t)(uintptr_t)val : 0u);
        }
        if (a[3] != 0u) {
            wr32(a[3], len);
        }
    }
    return (uint32_t)ok;
}
SHIM(UuidToStringA) {
    RPC_CSTR s = NULL;
    RPC_STATUS st = UuidToStringA((const UUID *)PTR(a[0]), &s);
    if (st == RPC_S_OK && s != NULL) {
        wr32(a[1], gdup(s, (uint32_t)strlen((const char *)s) + 1u));
        RpcStringFreeA(&s);
    }
    return (uint32_t)st;
}
SHIM(UuidFromStringA) { return (uint32_t)UuidFromStringA((RPC_CSTR)PTR(a[0]), (UUID *)PTR(a[1])); }
SHIM(RpcStringFreeA) {
    uint32_t p = a[0] != 0u ? rd32(a[0]) : 0u;
    if (p != 0u) {
        gfree(p);
        wr32(a[0], 0u);
    }
    return RPC_S_OK;
}

static uint32_t app_policy_query(const char *name, uint32_t token, uint32_t out_ptr, uint32_t desktop_default) {
    typedef LONG(WINAPI *app_policy_fn)(HANDLE, DWORD *);
    HMODULE kb = GetModuleHandleA("kernelbase.dll");
    app_policy_fn fn = kb != NULL ? (app_policy_fn)GetProcAddress(kb, name) : NULL;
    DWORD val = desktop_default;
    LONG r = fn != NULL ? fn((HANDLE)(intptr_t)(int32_t)token, &val) : ERROR_SUCCESS;
    if (out_ptr != 0u) {
        wr32(out_ptr, val);
    }
    return (uint32_t)r;
}
SHIM(AppPolicyGetThreadInitializationType) {
    return app_policy_query("AppPolicyGetThreadInitializationType", a[0], a[1], 0u);
}
SHIM(AppPolicyGetProcessTerminationMethod) {
    return app_policy_query("AppPolicyGetProcessTerminationMethod", a[0], a[1], 0u);
}
SHIM(AppPolicyGetWindowingModel) {
    return app_policy_query("AppPolicyGetWindowingModel", a[0], a[1], 2u);
}
SHIM(AppPolicyGetShowDeveloperDiagnostic) {
    return app_policy_query("AppPolicyGetShowDeveloperDiagnostic", a[0], a[1], 0u);
}

/* ---- shims: USER32 (resources, system parameters, message boxes) ------------------------------- */

static HMODULE res_module(uint32_t h) {
    static HMODULE exe_mod, dll_mod;
    char path[MAX_PATH];
    if (h == 0u || h == FAKE_EXE) {
        if (exe_mod == NULL) {
            module_path(FAKE_EXE, path, sizeof path);
            exe_mod = LoadLibraryExA(path, NULL, LOAD_LIBRARY_AS_DATAFILE);
        }
        return exe_mod;
    }
    if (h == LM_IMAGE_BASE) {
        if (dll_mod == NULL) {
            module_path(LM_IMAGE_BASE, path, sizeof path);
            dll_mod = LoadLibraryExA(path, NULL, LOAD_LIBRARY_AS_DATAFILE);
        }
        return dll_mod;
    }
    return NULL;
}

#define RES_HANDLE_BASE 0x80020000u
#define MAX_GUEST_RES 256u
static struct {
    HMODULE hm;
    HRSRC hr;
    HGLOBAL hg;
    uint32_t size;
    uint32_t guest_ptr;
} g_res[MAX_GUEST_RES];
static uint32_t g_nres;

static int res_index(uint32_t h) {
    if (h < RES_HANDLE_BASE || h >= RES_HANDLE_BASE + g_nres) {
        return -1;
    }
    return (int)(h - RES_HANDLE_BASE);
}

SHIM(FindResourceW) {
    HMODULE hm = res_module(a[0]);
    LPCWSTR name = a[1] < 0x10000u ? (LPCWSTR)(uintptr_t)a[1] : (LPCWSTR)GP(a[1]);
    LPCWSTR type = a[2] < 0x10000u ? (LPCWSTR)(uintptr_t)a[2] : (LPCWSTR)GP(a[2]);
    HRSRC hr;
    uint32_t i;
    if (hm == NULL) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    hr = FindResourceW(hm, name, type);
    LAST_ERROR();
    if (hr == NULL) {
        return 0u;
    }
    for (i = 0u; i < g_nres; ++i) {
        if (g_res[i].hm == hm && g_res[i].hr == hr) {
            return RES_HANDLE_BASE + i;
        }
    }
    if (g_nres == MAX_GUEST_RES) {
        die("guest resource table full");
    }
    i = g_nres++;
    g_res[i].hm = hm;
    g_res[i].hr = hr;
    g_res[i].hg = NULL;
    g_res[i].size = (uint32_t)SizeofResource(hm, hr);
    g_res[i].guest_ptr = 0u;
    return RES_HANDLE_BASE + i;
}
SHIM(SizeofResource) {
    int i = res_index(a[1]);
    if (i < 0) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    return g_res[i].size;
}
SHIM(LoadResource) {
    int i = res_index(a[1]);
    HMODULE hm;
    if (i < 0) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    hm = a[0] != 0u ? res_module(a[0]) : g_res[i].hm;
    if (hm == NULL) hm = g_res[i].hm;
    if (g_res[i].hg == NULL) {
        g_res[i].hg = LoadResource(hm, g_res[i].hr);
        LAST_ERROR();
        if (g_res[i].hg == NULL) return 0u;
    }
    return a[1];
}
SHIM(LockResource) {
    int i = res_index(a[0]);
    if (i < 0 || g_res[i].hg == NULL) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    if (g_res[i].guest_ptr == 0u && g_res[i].size > 0u) {
        const void *p = LockResource(g_res[i].hg);
        if (p == NULL) {
            LAST_ERROR();
            return 0u;
        }
        g_res[i].guest_ptr = gdup(p, g_res[i].size);
    }
    return g_res[i].guest_ptr;
}

SHIM(LoadStringW) {
    HMODULE hm = res_module(a[0]);
    if (hm == NULL) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    if (a[3] == 0u) {
        const wchar_t *src = NULL;
        int len = LoadStringW(hm, a[1], (LPWSTR)&src, 0);
        LAST_ERROR();
        if (len > 0 && a[2] != 0u) {
            wchar_t *copy = malloc(((size_t)len + 1u) * sizeof *copy);
            uint32_t g;
            if (copy == NULL) {
                die("out of memory");
            }
            memcpy(copy, src, (size_t)len * sizeof *copy);
            copy[len] = L'\0';
            g = gdup(copy, (uint32_t)(((size_t)len + 1u) * sizeof *copy));
            free(copy);
            wr32(a[2], g);
        }
        return (uint32_t)len;
    }
    {
        uint32_t r = (uint32_t)LoadStringW(hm, a[1], PTR(a[2]), (int)a[3]);
        LAST_ERROR();
        return r;
    }
}

SHIM(SystemParametersInfoW) {
    switch (a[0]) {
    case SPI_GETMOUSETRAILS:
    case SPI_GETWORKAREA:
    case SPI_GETBEEP:
    case SPI_GETMOUSE:
    case SPI_GETBORDER:
    case SPI_GETKEYBOARDSPEED:
    case SPI_GETSCREENSAVETIMEOUT:
    case SPI_GETSCREENSAVEACTIVE:
    case SPI_GETKEYBOARDDELAY:
    case SPI_GETWHEELSCROLLLINES: {
        uint32_t r = (uint32_t)SystemParametersInfoW(a[0], a[1], PTR(a[2]), 0u);
        LAST_ERROR();
        return r;
    }
    case SPI_SETMOUSETRAILS:
        return 1u; /* do not mutate the host's desktop mouse-trail setting */
    default:
        stop("SystemParametersInfoW(action=0x%x) is not implemented", a[0]);
        return 0u;
    }
}

SHIM(MessageBoxW) {
    char text[512] = "", title[256] = "";
    if (a[1] != 0u) {
        narrow(a[1], text, sizeof text);
    }
    if (a[2] != 0u) {
        narrow(a[2], title, sizeof title);
    }
    fprintf(stderr, "guest MessageBoxW [%s]: %s\n", title, text);
    stop("guest called MessageBoxW(%s: %s)", title, text);
    return IDCANCEL;
}

SHIM(MessageBoxA) {
    const char *text = a[1] != 0u ? (const char *)GP(a[1]) : "";
    const char *title = a[2] != 0u ? (const char *)GP(a[2]) : "";
    fprintf(stderr, "guest MessageBoxA [%s]: %s\n", title, text);
    stop("guest called MessageBoxA(%s: %s)", title, text);
    return IDCANCEL;
}

static void write_msg32(uint32_t dst, const MSG *m) {
    wr32(dst + 0u, (uint32_t)(uintptr_t)m->hwnd);
    wr32(dst + 4u, m->message);
    wr32(dst + 8u, (uint32_t)m->wParam);
    wr32(dst + 12u, (uint32_t)m->lParam);
    wr32(dst + 16u, m->time);
    wr32(dst + 20u, (uint32_t)m->pt.x);
    wr32(dst + 24u, (uint32_t)m->pt.y);
}

/* The game learns whether its window is active from WM_ACTIVATEAPP and WM_ACTIVATE: the window procedure's
 * message table (0x100ed635) passes wParam != 0 of each to slot +4 and slot +8 of a listener object (the one its
 * vtable +0x3c4 returns). 0x113ea240, slot +8 of the vtable 0x118b4b40, stores that flag at +0x71588 of its object
 * and, given 0 while the bytes at +0x71bf1 and [[0x120f5cb8]+0x1c] are 0, calls ShowWindow(SW_MINIMIZE) through
 * 0x101153a0 (0x113ea28b). Windows sends the two messages only when the window really gets the foreground, which
 * another program's window can hold for a whole run. While a script runs the runner already answers that the game's
 * window has the foreground (GetForegroundWindow, GetActiveWindow, GetFocus), so before the first scripted message
 * it also sends the window WM_ACTIVATEAPP and WM_ACTIVATE (active), as Windows does when a window is brought to the
 * front, unless the window really is the foreground one. A deactivation Windows sends later still reaches the game. */
static volatile LONG g_inp_activated;

static void activate_for_script(void) {
    HWND fg = GetForegroundWindow();
    char cls[64] = "";
    if (_InterlockedExchange(&g_inp_activated, 1) != 0 || fg == g_main_hwnd) {
        return;
    }
    if (fg != NULL) GetClassNameA(fg, cls, (int)sizeof cls);
    printf("[input] the foreground window is %s\"%s\", not the game's: sending it WM_ACTIVATEAPP and WM_ACTIVATE\n",
           fg != NULL ? "of class " : "none", cls);
    SendMessageW(g_main_hwnd, WM_ACTIVATEAPP, (WPARAM)TRUE, 0);
    SendMessageW(g_main_hwnd, WM_ACTIVATE, (WPARAM)WA_ACTIVE, 0);
}

/* The last scripted message this thread took off the script, and whether DispatchMessageW is handing one to a window
 * procedure now: a [wm] line says whether a scripted event sent its WM_CLOSE or WM_DESTROY. */
static __declspec(thread) MSG g_scripted_taken;
static __declspec(thread) int g_scripted_dispatch;

/* The next --input message due (live_input.c). Positions are the game window's client area; where that area is
 * on the screen now is added here. caller is the guest's return address (printed with each message taken), msgless
 * whether the guest passed no MSG (the message is then dropped, as natively). */
static int next_synthetic_msg(HWND filter_hwnd, UINT wmin, UINT wmax, UINT flags, MSG *out, uint32_t caller,
                              int msgless) {
    uint64_t cur;
    POINT origin = {0, 0};
    RECT client = {0, 0, 0, 0};
    int found;
    if (!inp_active(&g_inp) || g_main_hwnd == NULL) {
        return 0;
    }
    if (filter_hwnd != NULL && filter_hwnd != g_main_hwnd) {
        return 0;
    }
    cur = (uint64_t)g_present_count;
    ClientToScreen(g_main_hwnd, &origin);
    GetClientRect(g_main_hwnd, &client);
    EnterCriticalSection(&g_win_lock);
    found = inp_next(&g_inp, cur, wmin, wmax, (flags & PM_REMOVE) != 0u, origin,
                     (SIZE){client.right - client.left, client.bottom - client.top}, out);
    LeaveCriticalSection(&g_win_lock);
    if (found) {
        out->hwnd = g_main_hwnd;
        out->time = GetTickCount();
        activate_for_script();
        if ((flags & PM_REMOVE) != 0u) {
            g_scripted_taken = *out;
            printf("[input] frame=%llu msg=0x%x wp=0x%x lp=0x%x client=(%ld,%ld) of %ldx%ld screen=(%ld,%ld) "
                   "taken at %08x%s\n",
                   (unsigned long long)cur, out->message, (uint32_t)out->wParam, (uint32_t)out->lParam,
                   out->pt.x - origin.x, out->pt.y - origin.y, client.right, client.bottom, out->pt.x, out->pt.y,
                   caller, msgless ? " without a MSG: dropped" : "");
        }
    }
    return found;
}

/* A null lpMsg goes to Windows as null. Natively (x86 and x64 alike) PeekMessage(NULL, ..., PM_REMOVE) then
 * takes the message off the queue and returns 0 with ERROR_NOACCESS, and returns 0 at once when only a WM_PAINT
 * is pending. The game drains its queue with while (PeekMessageW(NULL, 0, 0, 0, PM_REMOVE)); at 0x112d8e90, at
 * 0x100e8da6 and in each database table loader (0x10cfc580 the first): one pass natively. Given a host MSG instead, that loop emptied the queue and, with a WM_PAINT pending (never
 * validated: nothing is dispatched), spun for ever. */
SHIM(PeekMessageW) {
    MSG m;
    HWND filter_hwnd = a[1] != 0u ? (HWND)(uintptr_t)(int32_t)a[1] : NULL;
    BOOL ok;
    if (next_synthetic_msg(filter_hwnd, a[2], a[3], a[4], &m, a[-1], a[0] == 0u)) {
        if (a[0] == 0u) {
            wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOACCESS);
            return 0u;
        }
        write_msg32(a[0], &m);
        return 1u;
    }
    ok = PeekMessageW(a[0] != 0u ? &m : NULL, filter_hwnd, a[2], a[3], a[4]);
    LAST_ERROR();
    if (ok && a[0] != 0u) {
        write_msg32(a[0], &m);
    }
    return (uint32_t)ok;
}

SHIM(PeekMessageA) {
    MSG m;
    HWND filter_hwnd = a[1] != 0u ? (HWND)(uintptr_t)(int32_t)a[1] : NULL;
    BOOL ok;
    if (next_synthetic_msg(filter_hwnd, a[2], a[3], a[4], &m, a[-1], a[0] == 0u)) {
        if (a[0] == 0u) {
            wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOACCESS);
            return 0u;
        }
        write_msg32(a[0], &m);
        return 1u;
    }
    ok = PeekMessageA(a[0] != 0u ? &m : NULL, filter_hwnd, a[2], a[3], a[4]);
    LAST_ERROR();
    if (ok && a[0] != 0u) {
        write_msg32(a[0], &m);
    }
    return (uint32_t)ok;
}

static struct {
    int in_use;
    HANDLE hmap;
    uint64_t size;
    int writable;
} g_maps[256];
static struct {
    uint32_t addr, size;
} g_views[512];
/* For the report: a view is a copy of the file's bytes in guest memory, made in the shim, under g_lock. Views mapped,
 * bytes copied, the time of the copies (the host's MapViewOfFile, memcpy and UnmapViewOfFile) and of the whole shim,
 * in performance-counter ticks, and the bytes of views mapped now and at most. */
static uint64_t g_view_n, g_view_copied, g_view_copy_ticks, g_view_shim_ticks, g_view_bytes, g_view_bytes_peak;

static uint32_t map_create(HANDLE hfile, uint32_t protect, uint32_t max_hi, uint32_t max_lo, int is_wide, uint32_t name) {
    uint64_t size = ((uint64_t)max_hi << 32) | max_lo;
    HANDLE hmap = NULL;
    uint32_t i;
    int writable = (protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE)) != 0u;
    (void)is_wide;
    (void)name;
    if (hfile != INVALID_HANDLE_VALUE && size == 0u) {
        LARGE_INTEGER fsz;
        if (!GetFileSizeEx(hfile, &fsz)) {
            LAST_ERROR();
            return 0u;
        }
        size = (uint64_t)fsz.QuadPart;
    }
    if (size == 0u || (hfile == INVALID_HANDLE_VALUE && size > (uint64_t)(g_vm_hi - VM_LO))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return 0u;
    }
    if (hfile != INVALID_HANDLE_VALUE) {
        hmap = CreateFileMappingW(hfile, NULL, protect, max_hi, max_lo, NULL);
        if (hmap == NULL) {
            LAST_ERROR();
            return 0u;
        }
    }
    for (i = 0u; i < 256u; ++i) {
        if (!g_maps[i].in_use) {
            g_maps[i].in_use = 1;
            g_maps[i].hmap = hmap;
            g_maps[i].size = size;
            g_maps[i].writable = writable;
            wr32(FS_BASE + TEB_LAST_ERROR, 0u);
            return 0x00e00000u + (i << 2);
        }
    }
    if (hmap != NULL) {
        CloseHandle(hmap);
    }
    stop("too many open file mappings");
    return 0u;
}
SHIM(CreateFileMappingA) { return map_create(H(a[0]), a[2], a[3], a[4], 0, a[5]); }
SHIM(CreateFileMappingW) { return map_create(H(a[0]), a[2], a[3], a[4], 1, a[5]); }
static uint32_t map_view(const uint32_t *a) {
    uint32_t i = (a[0] - 0x00e00000u) >> 2, size, guest;
    uint64_t off = ((uint64_t)a[2] << 32) | a[3], size64 = a[4];
    uint32_t v;
    if ((a[0] & 0xfffffc00u) != 0x00e00000u || i >= 256u || !g_maps[i].in_use) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_HANDLE);
        return 0u;
    }
    if (off >= g_maps[i].size) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return 0u;
    }
    if (size64 == 0u || off + size64 > g_maps[i].size) {
        size64 = g_maps[i].size - off;
    }
    if (size64 == 0u || size64 > (uint64_t)(g_vm_hi - VM_LO)) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
        return 0u;
    }
    size = (uint32_t)size64;
    guest = vm_alloc(a[5], size, MEM_RESERVE | MEM_COMMIT);
    if (guest == 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
        return 0u;
    }
    if (g_maps[i].hmap != NULL) {
        uint64_t base_off = off & ~0xffffull;
        uint32_t delta = (uint32_t)(off - base_off);
        LARGE_INTEGER t0, t1;
        void *view;
        QueryPerformanceCounter(&t0);
        view = MapViewOfFile(g_maps[i].hmap, FILE_MAP_READ, (DWORD)(base_off >> 32), (DWORD)base_off,
                             (SIZE_T)delta + (SIZE_T)size);
        if (view == NULL) {
            LAST_ERROR();
            vm_free(guest, 0u, MEM_RELEASE);
            return 0u;
        }
        memcpy(GP(guest), (const uint8_t *)view + delta, size);
        UnmapViewOfFile(view);
        QueryPerformanceCounter(&t1);
        g_view_copy_ticks += (uint64_t)(t1.QuadPart - t0.QuadPart);
        g_view_copied += size;
    }
    if (g_page_prot && (a[1] & (FILE_MAP_WRITE | FILE_MAP_COPY)) == 0u) {
        vm_protect(guest, guest + size, PAGE_READONLY); /* a view for reading only */
    }
    ++g_view_n;
    for (v = 0u; v < 512u; ++v) {
        if (g_views[v].addr == 0u) {
            g_views[v].addr = guest;
            g_views[v].size = size;
            g_view_bytes += size;
            g_view_bytes_peak = g_view_bytes > g_view_bytes_peak ? g_view_bytes : g_view_bytes_peak;
            break;
        }
    }
    return guest;
}
SHIM(MapViewOfFileEx) {
    LARGE_INTEGER t0, t1;
    uint32_t guest;
    (void)c;
    QueryPerformanceCounter(&t0);
    guest = map_view(a);
    QueryPerformanceCounter(&t1);
    g_view_shim_ticks += (uint64_t)(t1.QuadPart - t0.QuadPart);
    return guest;
}
SHIM(MapViewOfFile) {
    uint32_t ex_args[6] = {a[0], a[1], a[2], a[3], a[4], 0u};
    return sh_MapViewOfFileEx(c, ex_args);
}
SHIM(UnmapViewOfFile) {
    uint32_t v;
    for (v = 0u; v < 512u; ++v) {
        if (g_views[v].addr == a[0]) {
            g_view_bytes -= g_views[v].size;
            g_views[v].addr = 0u;
            g_views[v].size = 0u;
            return (uint32_t)vm_free(a[0], 0u, MEM_RELEASE);
        }
    }
    return (uint32_t)vm_free(a[0], 0u, MEM_RELEASE);
}

/* Kernel objects are the host's; a handle value fits 32 bits. */
#define HANDLE32(h) ((uint32_t)(uintptr_t)(h))
SHIM(CloseHandle) {
    if ((a[0] & 0xfffffc00u) == 0x00e00000u) {
        uint32_t i = (a[0] - 0x00e00000u) >> 2;
        if (i < 256u && g_maps[i].in_use) {
            if (g_maps[i].hmap != NULL) {
                CloseHandle(g_maps[i].hmap);
            }
            g_maps[i].in_use = 0;
            g_maps[i].hmap = NULL;
            return 1u;
        }
    }
    {
        uint32_t r = (uint32_t)CloseHandle(H(a[0]));
        LAST_ERROR();
        return r;
    }
}
SHIM(DuplicateHandle) {
    HANDLE out = NULL;
    BOOL ok = DuplicateHandle(H(a[0]), H(a[1]), H(a[2]), &out, a[4], (BOOL)a[5], a[6]);
    LAST_ERROR();
    if (ok && a[3] != 0u) {
        wr32(a[3], HANDLE32(out));
    }
    return (uint32_t)ok;
}
/* Thread-local slots, critical sections, interlocked operations, condition variables, slim locks, interlocked
 * lists, events, mutexes, semaphores and waits (test_live_sync.c holds them against Windows). */
#include "live_sync.c"

/* ---- guest threads ------------------------------------------------------------------------------ */

static uint32_t data_dir(uint32_t n);
static int guest_call(uint32_t entry, uint32_t nargs, const uint32_t *args);

typedef struct worker_start {
    uint32_t start, param;
    uint32_t stack_base, stack_top;
    uint32_t teb, tls_block;
} worker_start;

static void write_teb(uint32_t teb, uint32_t stack_top, uint32_t stack_size, uint32_t tls_array) {
    wr32(teb + 0x00u, 0xffffffffu); /* empty exception handler chain */
    wr32(teb + 0x04u, stack_top);
    wr32(teb + 0x08u, stack_top - stack_size);
    wr32(teb + 0x18u, teb);
    wr32(teb + 0x20u, GetCurrentProcessId());
    wr32(teb + 0x24u, GetCurrentThreadId());
    wr32(teb + 0x2cu, tls_array);
    wr32(teb + 0x30u, PEB_ADDR);
}

/* The contexts of the worker threads that run, so report() counts their instructions too; a worker that ends moves
 * its count to g_other_steps under the same lock. */
#define WORKERS_MAX 1024u
static SRWLOCK g_workers_lock = SRWLOCK_INIT;
static lift_ctx *g_workers[WORKERS_MAX];
static DWORD g_worker_tid[WORKERS_MAX];      /* each one's host thread id ("[thread]" lines) */
static uint32_t g_worker_start[WORKERS_MAX]; /* and the guest thread's start address */
static uint32_t g_nworkers;
static uint64_t g_workers_ended;
static void window_worker_ended(const lift_ctx *c, DWORD tid, uint32_t start);

static void worker_track(lift_ctx *c, int running) {
    uint32_t k;
    AcquireSRWLockExclusive(&g_workers_lock);
    if (running) {
        if (g_nworkers < WORKERS_MAX) {
            g_worker_tid[g_nworkers] = GetCurrentThreadId();
            g_worker_start[g_nworkers] = 0u;
            g_workers[g_nworkers++] = c;
        }
    } else {
        for (k = 0u; k < g_nworkers && g_workers[k] != c; ++k) {
        }
        if (k < g_nworkers) {
            window_worker_ended(c, g_worker_tid[k], g_worker_start[k]);
            --g_nworkers;
            g_workers[k] = g_workers[g_nworkers];
            g_worker_tid[k] = g_worker_tid[g_nworkers];
            g_worker_start[k] = g_worker_start[g_nworkers];
        }
        _InterlockedExchangeAdd64(&g_other_steps, (LONG64)c->steps);
        ++g_workers_ended;
    }
    ReleaseSRWLockExclusive(&g_workers_lock);
}

/* The running worker c runs the guest thread that starts at start: a "[thread]" line, and report_window's name. */
static void worker_named(lift_ctx *c, uint32_t start) {
    uint32_t k;
    AcquireSRWLockExclusive(&g_workers_lock);
    for (k = 0u; k < g_nworkers; ++k) {
        if (g_workers[k] == c) {
            g_worker_start[k] = start;
        }
    }
    ReleaseSRWLockExclusive(&g_workers_lock);
    printf("[thread] host thread %lu runs guest thread %08x\n", GetCurrentThreadId(), start);
}

static DWORD WINAPI worker_thread_proc(LPVOID raw) {
    worker_start *p = (worker_start *)raw;
    uint32_t i, args[3] = {LM_IMAGE_BASE, DLL_THREAD_ATTACH, 0u};
    DWORD exit_code = 0u;
    int stopped = 0;

    g_c = live_ctx_create_worker(g_pt);
    worker_track(g_c, 1);
    worker_named(g_c, p->start);
    lift_set_image(g_c, GP(LM_IMAGE_BASE), g_image_size);
    lift_set_thunks(g_c, g_core->thunks, g_core->n_thunks);
    lift_set_env(g_c, p->teb, NULL, NULL, 0u);
    g_c->limit = g_c->budget = g_max_insns != 0ull ? g_max_insns : ~0ull;
    g_c->mode = 0u;
    g_c->status = LM_S_OK;
    g_c->r[LM_ESP] = p->stack_top - 0x1000u;
    live_fp_enter(g_c);
    write_teb(p->teb, p->stack_top, p->stack_top - p->stack_base, p->teb + 0x1000u);
    if (p->tls_block != 0u) {
        wr32(p->teb + 0x1000u, p->tls_block);
    }

    exit_park_if_other(); /* not into the DLL entry while another thread ends the process */
    if (g_dll_entry != 0u && g_stopping == 0) {
        EnterCriticalSection(&g_loader_lock);
        if (g_stopping == 0) {
            stopped = guest_call(g_dll_entry, 3u, args);
        }
        LeaveCriticalSection(&g_loader_lock);
    }
    if (!stopped && g_stopping == 0) {
        guest_call(p->start, 1u, &p->param);
    }
    exit_code = g_thread_exiting ? g_thread_exit_code : g_c->r[LM_EAX];
    exit_park_if_other(); /* a thread ExitProcess ends gets no DLL_THREAD_DETACH */
    if (g_stopping == 0) {
        g_thread_exiting = 0;
        for (i = 0u; i < TLS_SLOTS && g_stopping == 0; ++i) {
            if (g_fls_callback[i] != 0u && g_tls[i] != 0u) {
                uint32_t v = g_tls[i];
                g_tls[i] = 0u;
                guest_call(g_fls_callback[i], 1u, &v);
            }
        }
        if (g_dll_entry != 0u && g_stopping == 0) {
            args[1] = DLL_THREAD_DETACH;
            EnterCriticalSection(&g_loader_lock);
            if (g_stopping == 0) {
                guest_call(g_dll_entry, 3u, args);
            }
            LeaveCriticalSection(&g_loader_lock);
        }
    }

    worker_track(g_c, 0); /* its steps go to g_other_steps */
    _InterlockedExchangeAdd64(&g_other_transfers, (LONG64)g_thread_transfers);
    if (g_stopping == 0) {
        if (p->tls_block != 0u) {
            gfree(p->tls_block);
        }
        vm_free(p->stack_base, 0u, MEM_RELEASE);
        vm_free(p->teb, 0u, MEM_RELEASE);
    }
    live_ctx_destroy_worker(g_c);
    g_c = NULL;
    free(p);
    return exit_code;
}

/* The process ends as ExitProcess ends it (Windows: the other threads end, then every DLL gets DLL_PROCESS_DETACH with
 * lpReserved nonzero, on the exiting thread, under the loader lock): the other guest threads stop at their next
 * transfer (up to 2 s is given for it; a thread that waits inside a shim stays there), then the DLL entry runs with
 * DLL_PROCESS_DETACH and lpReserved 1. The loader lock is taken when it is free within 2 s: a thread that was stopped
 * cannot hold it (exit_park_if_other runs before a worker's DLL entry calls). Returns 1 when the run stopped. */
static int process_exit(const char *why) {
    uint32_t args[3] = {LM_IMAGE_BASE, DLL_PROCESS_DETACH, 1u};
    DWORD t0 = GetTickCount();
    LONG others;
    int stopped = 0, locked = 0;
    _InterlockedExchange(&g_exit_tid, (LONG)GetCurrentThreadId());
    AcquireSRWLockShared(&g_workers_lock);
    others = (LONG)g_nworkers; /* the workers and the main thread, less this one */
    ReleaseSRWLockShared(&g_workers_lock);
    while (g_exit_parked < others && GetTickCount() - t0 < 2000u) {
        Sleep(10u);
    }
    while (!(locked = TryEnterCriticalSection(&g_loader_lock)) && GetTickCount() - t0 < 4000u) {
        Sleep(10u);
    }
    printf("[exit] %s: %ld of %ld other guest threads stopped at their next transfer, the rest wait inside a call; "
           "DLL_PROCESS_DETACH (lpReserved 1) on thread %lu%s, module references %ld%s\n", why, (long)g_exit_parked,
           (long)others, GetCurrentThreadId(), locked ? "" : " without the loader lock (not free in 4 s)",
           (long)g_self_refs, g_self_pinned ? " (pinned)" : "");
    if (g_dll_entry != 0u) {
        stopped = guest_call(g_dll_entry, 3u, args);
        if (!stopped) {
            printf("REACHED: DLL entry returned %u for DLL_PROCESS_DETACH (process exit, lpReserved 1)\n", g_c->r[LM_EAX]);
        }
    }
    if (locked) {
        LeaveCriticalSection(&g_loader_lock);
    }
    return stopped;
}

SHIM(CreateThread) {
    uint32_t stack_size = a[1] > STACK_SIZE ? ((a[1] + 0xffffu) & ~0xffffu) : STACK_SIZE;
    uint32_t tls = data_dir(9u);
    worker_start *p = calloc(1u, sizeof *p);
    HANDLE h;
    DWORD tid = 0u;
    if (p == NULL) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
        return 0u;
    }
    p->start = a[2];
    p->param = a[3];
    p->stack_base = vm_alloc(0u, stack_size, MEM_RESERVE | MEM_COMMIT);
    p->teb = vm_alloc(0u, 0x10000u, MEM_RESERVE | MEM_COMMIT);
    if (p->stack_base == 0u || p->teb == 0u) {
        if (p->stack_base != 0u) {
            vm_free(p->stack_base, 0u, MEM_RELEASE);
        }
        if (p->teb != 0u) {
            vm_free(p->teb, 0u, MEM_RELEASE);
        }
        free(p);
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NOT_ENOUGH_MEMORY);
        return 0u;
    }
    p->stack_top = p->stack_base + stack_size;
    if (tls != 0u) {
        uint32_t start = rd32(tls), end = rd32(tls + 4u);
        p->tls_block = galloc(end - start + rd32(tls + 16u), 1);
        if (p->tls_block != 0u) {
            memcpy(GP(p->tls_block), GP(start), end - start);
        }
    }
    h = CreateThread(NULL, 64u << 20, worker_thread_proc, p,
                     STACK_SIZE_PARAM_IS_A_RESERVATION | (a[4] & CREATE_SUSPENDED), &tid);
    LAST_ERROR();
    if (h == NULL) {
        if (p->tls_block != 0u) {
            gfree(p->tls_block);
        }
        vm_free(p->stack_base, 0u, MEM_RELEASE);
        vm_free(p->teb, 0u, MEM_RELEASE);
        free(p);
        return 0u;
    }
    if (a[5] != 0u) {
        wr32(a[5], tid);
    }
    return HANDLE32(h);
}
SHIM(ExitThread) { g_thread_exit_code = a[0]; g_thread_exiting = 1; return 0u; }
SHIM(FreeLibraryAndExitThread) {
    if (a[0] == LM_IMAGE_BASE) {
        _InterlockedDecrement(&g_self_refs);
    }
    g_thread_exit_code = a[1];
    g_thread_exiting = 1;
    return 0u;
}
SHIM(ResumeThread) { uint32_t r = ResumeThread(H(a[0])); LAST_ERROR(); return r; }
SHIM(SetThreadPriority) { uint32_t r = (uint32_t)SetThreadPriority(H(a[0]), (int)a[1]); LAST_ERROR(); return r; }
SHIM(SetThreadAffinityMask) {
    DWORD_PTR r = SetThreadAffinityMask(H(a[0]), (DWORD_PTR)a[1]);
    LAST_ERROR();
    return (uint32_t)r;
}
SHIM(GetExitCodeThread) {
    DWORD code = 0u;
    BOOL ok = GetExitCodeThread(H(a[0]), &code);
    LAST_ERROR();
    if (ok && a[1] != 0u) {
        wr32(a[1], code);
    }
    return (uint32_t)ok;
}

/* ---- shims: files ------------------------------------------------------------------------------
 * Files are the host's. Opening for write, creating and deleting stop the
 * run unless --allow-writes is given, so a fault in the port cannot damage
 * the installed game or its saved settings while it is being brought up. */

static int g_allow_writes;
static char g_profile[MAX_PATH]; /* stands for the user's application-data folders; writes below it are allowed */
static HANDLE g_find[256];

static int write_allowed(const char *what, const char *path_a, const wchar_t *path_w) {
    char narrow_path[MAX_PATH] = "", full[MAX_PATH] = "";
    if (path_a == NULL) {
        WideCharToMultiByte(CP_ACP, 0, path_w, -1, narrow_path, sizeof narrow_path, NULL, NULL);
        path_a = narrow_path;
    }
    GetFullPathNameA(path_a, sizeof full, full, NULL);
    if (g_allow_writes || (g_profile[0] != '\0' && _strnicmp(full, g_profile, strlen(g_profile)) == 0)) {
        return 1;
    }
    stop("%s wants to write %s (outside --profile; pass --allow-writes 1 to permit)", what, full);
    return 0;
}
static int is_write(uint32_t access, uint32_t disposition) {
    return (access & (GENERIC_WRITE | GENERIC_ALL | FILE_WRITE_DATA | FILE_APPEND_DATA | DELETE)) != 0u || disposition != OPEN_EXISTING;
}
SHIM(CreateFileA) {
    uint32_t r;
    if (is_write(a[1], a[4]) && !write_allowed("CreateFileA", PTR(a[0]), NULL)) {
        return 0xffffffffu;
    }
    r = HANDLE32(CreateFileA(PTR(a[0]), a[1], a[2], NULL, a[4], a[5], NULL));
    LAST_ERROR();
    return r;
}
SHIM(CreateFileW) {
    uint32_t r;
    if (is_write(a[1], a[4]) && !write_allowed("CreateFileW", NULL, PTR(a[0]))) {
        return 0xffffffffu;
    }
    r = HANDLE32(CreateFileW(PTR(a[0]), a[1], a[2], NULL, a[4], a[5], NULL));
    LAST_ERROR();
    return r;
}
SHIM(ReadFile) {
    DWORD n = 0u;
    BOOL ok;
    if (a[4] != 0u) {
        stop("ReadFile with OVERLAPPED is not implemented");
        return 0u;
    }
    ok = ReadFile(H(a[0]), PTR(a[1]), a[2], &n, NULL);
    LAST_ERROR();
    if (a[3] != 0u) {
        wr32(a[3], n);
    }
    return (uint32_t)ok;
}
SHIM(WriteFile) {
    DWORD n = 0u;
    BOOL ok;
    if (a[4] != 0u) {
        stop("WriteFile with OVERLAPPED is not implemented");
        return 0u;
    }
    ok = WriteFile(H(a[0]), PTR(a[1]), a[2], &n, NULL); /* the handle was opened under the write rule, or is a console */
    LAST_ERROR();
    if (a[3] != 0u) {
        wr32(a[3], n);
    }
    return (uint32_t)ok;
}
SHIM(GetFileSize) { uint32_t r = GetFileSize(H(a[0]), PTR(a[1])); LAST_ERROR(); return r; }
SHIM(GetFileSizeEx) { uint32_t r = (uint32_t)GetFileSizeEx(H(a[0]), (LARGE_INTEGER *)GP(a[1])); LAST_ERROR(); return r; }
SHIM(SetFilePointer) { uint32_t r = SetFilePointer(H(a[0]), (LONG)a[1], PTR(a[2]), a[3]); LAST_ERROR(); return r; }
SHIM(SetFilePointerEx) {
    LARGE_INTEGER to;
    uint32_t r;
    to.QuadPart = (LONGLONG)(((uint64_t)a[2] << 32) | a[1]);
    r = (uint32_t)SetFilePointerEx(H(a[0]), to, PTR(a[3]), a[4]);
    LAST_ERROR();
    return r;
}
SHIM(GetFileAttributesA) { uint32_t r = GetFileAttributesA(PTR(a[0])); LAST_ERROR(); return r; }
SHIM(GetFileAttributesW) { uint32_t r = GetFileAttributesW(PTR(a[0])); LAST_ERROR(); return r; }
SHIM(GetFileAttributesExA) { uint32_t r = (uint32_t)GetFileAttributesExA(PTR(a[0]), a[1], PTR(a[2])); LAST_ERROR(); return r; }
SHIM(GetFileAttributesExW) { uint32_t r = (uint32_t)GetFileAttributesExW(PTR(a[0]), a[1], PTR(a[2])); LAST_ERROR(); return r; }
SHIM(FileTimeToSystemTime) { return (uint32_t)FileTimeToSystemTime(PTR(a[0]), PTR(a[1])); }
SHIM(SystemTimeToFileTime) { return (uint32_t)SystemTimeToFileTime(PTR(a[0]), PTR(a[1])); }
SHIM(FileTimeToLocalFileTime) { return (uint32_t)FileTimeToLocalFileTime(PTR(a[0]), PTR(a[1])); }
SHIM(GetFullPathNameA) {
    char *part = NULL;
    uint32_t r = GetFullPathNameA(PTR(a[0]), a[1], PTR(a[2]), &part);
    LAST_ERROR();
    if (a[3] != 0u) {
        wr32(a[3], (uint32_t)(uintptr_t)part);
    }
    return r;
}
SHIM(GetFullPathNameW) {
    wchar_t *part = NULL;
    uint32_t r = GetFullPathNameW(PTR(a[0]), a[1], PTR(a[2]), &part);
    LAST_ERROR();
    if (a[3] != 0u) {
        wr32(a[3], (uint32_t)(uintptr_t)part);
    }
    return r;
}
/* A search handle is a host pointer, so the guest gets a table index. The find-data buffers have no pointers. */
static uint32_t find_open(HANDLE h) {
    uint32_t i;
    LAST_ERROR();
    if (h == INVALID_HANDLE_VALUE) {
        return 0xffffffffu;
    }
    for (i = 0u; i < 256u; ++i) {
        if (g_find[i] == NULL) {
            g_find[i] = h;
            return 0x00f00000u + (i << 2);
        }
    }
    FindClose(h);
    stop("too many open file searches");
    return 0xffffffffu;
}
static HANDLE *find_slot(uint32_t h) {
    uint32_t i = (h - 0x00f00000u) >> 2;
    return h >= 0x00f00000u && i < 256u && g_find[i] != NULL ? &g_find[i] : NULL;
}
SHIM(FindFirstFileA) { return find_open(FindFirstFileA(PTR(a[0]), PTR(a[1]))); }
SHIM(FindFirstFileW) { return find_open(FindFirstFileW(PTR(a[0]), PTR(a[1]))); }
SHIM(FindFirstFileExW) { return find_open(FindFirstFileExW(PTR(a[0]), a[1], PTR(a[2]), a[3], PTR(a[4]), a[5])); }
SHIM(FindNextFileA) { HANDLE *s = find_slot(a[0]); uint32_t r = s != NULL ? (uint32_t)FindNextFileA(*s, PTR(a[1])) : 0u; LAST_ERROR(); return r; }
SHIM(FindNextFileW) { HANDLE *s = find_slot(a[0]); uint32_t r = s != NULL ? (uint32_t)FindNextFileW(*s, PTR(a[1])) : 0u; LAST_ERROR(); return r; }
SHIM(FindClose) {
    HANDLE *s = find_slot(a[0]);
    if (s == NULL) {
        return 0u;
    }
    FindClose(*s);
    *s = NULL;
    return 1u;
}
SHIM(GetFileInformationByHandle) {
    uint32_t r = (uint32_t)GetFileInformationByHandle(H(a[0]), (BY_HANDLE_FILE_INFORMATION *)GP(a[1]));
    LAST_ERROR();
    return r;
}
SHIM(SetEndOfFile) { uint32_t r = (uint32_t)SetEndOfFile(H(a[0])); LAST_ERROR(); return r; }
SHIM(FlushFileBuffers) { uint32_t r = (uint32_t)FlushFileBuffers(H(a[0])); LAST_ERROR(); return r; }
SHIM(CreateDirectoryW) {
    DWORD attrs = GetFileAttributesW(PTR(a[0]));
    if (attrs != INVALID_FILE_ATTRIBUTES) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ALREADY_EXISTS);
        return 0u;
    }
    if (!write_allowed("CreateDirectoryW", NULL, PTR(a[0]))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ACCESS_DENIED);
        return 0u;
    }
    {
        uint32_t r = (uint32_t)CreateDirectoryW(PTR(a[0]), NULL);
        LAST_ERROR();
        return r;
    }
}
SHIM(DeleteFileW) {
    if (!write_allowed("DeleteFileW", NULL, PTR(a[0]))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ACCESS_DENIED);
        return 0u;
    }
    {
        uint32_t r = (uint32_t)DeleteFileW(PTR(a[0]));
        LAST_ERROR();
        return r;
    }
}
SHIM(MoveFileExW) {
    if (!write_allowed("MoveFileExW(src)", NULL, PTR(a[0])) || !write_allowed("MoveFileExW(dst)", NULL, PTR(a[1]))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ACCESS_DENIED);
        return 0u;
    }
    {
        uint32_t r = (uint32_t)MoveFileExW(PTR(a[0]), PTR(a[1]), a[2]);
        LAST_ERROR();
        return r;
    }
}
SHIM(SetFileAttributesW) {
    if (!write_allowed("SetFileAttributesW", NULL, PTR(a[0]))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ACCESS_DENIED);
        return 0u;
    }
    {
        uint32_t r = (uint32_t)SetFileAttributesW(PTR(a[0]), a[1]);
        LAST_ERROR();
        return r;
    }
}
SHIM(GetTempPathW) {
    if (g_profile[0] != '\0') {
        wchar_t tmp[MAX_PATH];
        int n;
        MultiByteToWideChar(CP_ACP, 0, g_profile, -1, tmp, MAX_PATH - 2);
        wcscat(tmp, L"\\");
        n = (int)wcslen(tmp);
        if (a[0] > (uint32_t)n && a[1] != 0u) {
            wcscpy(PTR(a[1]), tmp);
            return (uint32_t)n;
        }
        return (uint32_t)(n + 1);
    }
    {
        uint32_t r = GetTempPathW(a[0], PTR(a[1]));
        LAST_ERROR();
        return r;
    }
}
SHIM(GetTempFileNameW) {
    if (a[2] == 0u && !write_allowed("GetTempFileNameW", NULL, PTR(a[0]))) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_ACCESS_DENIED);
        return 0u;
    }
    {
        uint32_t r = GetTempFileNameW(PTR(a[0]), PTR(a[1]), a[2], PTR(a[3]));
        LAST_ERROR();
        return r;
    }
}

/* ---- shims: COM ----------------------------------------------------------------------------------
 * COM is initialised on the host thread for real. An interface pointer is a
 * host object with a 64-bit vtable, so the guest cannot call it directly:
 * each interface needs a bridge, and creating a class that has none stops
 * the run and names it. */

typedef struct com_iface {
    const char *name;
    GUID iid;
    uint32_t n_methods;
    uint32_t vtbl; /* guest vtable of import slots "<name>#<method>", built on first use */
} com_iface;
static com_iface g_ifaces[] = {
    {"IGameExplorer", {0xe7b2fb72u, 0xd728u, 0x49b3u, {0xa5u, 0xf2u, 0x18u, 0xebu, 0xf5u, 0xf1u, 0x34u, 0x9eu}}, 7u, 0u},
    {"IDirect3D9", {0x81bdcbaau, 0x64d4u, 0x426du, {0xaeu, 0x8du, 0xadu, 0x01u, 0x47u, 0xf4u, 0x27u, 0x5cu}}, 17u, 0u},
    {"IDirectInput8W", {0xbf798031u, 0x483au, 0x4da2u, {0xaau, 0x99u, 0x5du, 0x64u, 0xedu, 0x36u, 0x97u, 0x00u}}, 11u, 0u},
    {"IDirectInputDevice8W", {0x54d41081u, 0xdc15u, 0x4833u, {0xa4u, 0x1bu, 0x74u, 0x8fu, 0x73u, 0xa3u, 0x81u, 0x79u}}, 32u, 0u},
};
static struct {
    uint32_t guest; /* guest object: one dword, the vtable pointer */
    IUnknown *host;
    com_iface *iface;
} g_proxy[256];

/* Guest object standing for a host interface pointer; 0 when the interface has no bridge. */
static uint32_t com_wrap(IUnknown *host, const GUID *iid) {
    size_t k;
    uint32_t i, m;
    for (k = 0u; k < sizeof g_ifaces / sizeof g_ifaces[0]; ++k) {
        com_iface *f = &g_ifaces[k];
        if (memcmp(&f->iid, iid, sizeof *iid) != 0) {
            continue;
        }
        for (i = 0u; i < 256u && g_proxy[i].host != NULL; ++i) {
        }
        if (i == 256u) {
            return 0u;
        }
        if (f->vtbl == 0u) {
            f->vtbl = galloc(4u * f->n_methods, 1);
            for (m = 0u; m < f->n_methods; ++m) {
                char method[64];
                snprintf(method, sizeof method, "%s#%u", f->name, m);
                wr32(f->vtbl + 4u * m, import_addr("com", method, 0u));
            }
        }
        g_proxy[i].guest = galloc(8u, 1);
        g_proxy[i].host = host;
        g_proxy[i].iface = f;
        wr32(g_proxy[i].guest, f->vtbl);
        return g_proxy[i].guest;
    }
    return 0u;
}
static int com_index(uint32_t guest) {
    int i;
    for (i = 0; i < 256; ++i) {
        if (g_proxy[i].host != NULL && g_proxy[i].guest == guest) {
            return i;
        }
    }
    stop("%08x is not a bridged COM object", guest);
    return -1;
}

static void guid_text(uint32_t g, char out[40]) {
    const uint8_t *p = GP(g);
    snprintf(out, 40, "{%08x-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x}", rd32(g), p[4] | p[5] << 8, p[6] | p[7] << 8, p[8],
             p[9], p[10], p[11], p[12], p[13], p[14], p[15]);
}
SHIM(CoInitialize) { return (uint32_t)CoInitializeEx(NULL, COINIT_APARTMENTTHREADED); }
SHIM(CoInitializeEx) { return (uint32_t)CoInitializeEx(NULL, a[1]); }
SHIM(CoUninitialize) { CoUninitialize(); return 0u; }
SHIM(CoCreateGuid) { return (uint32_t)CoCreateGuid((GUID *)PTR(a[0])); }
SHIM(CoTaskMemAlloc) { return galloc(a[0], 0); }
SHIM(CoTaskMemFree) { gfree(a[0]); return 0u; }
SHIM(CoCreateInstance) {
    static const GUID CLSID_XAudio2_27 = {0x5a508685, 0xa254, 0x4fba, {0x9b, 0x82, 0x9a, 0x24, 0xb0, 0x03, 0x06, 0xaf}};
    static const GUID CLSID_XAudio2_27_Debug = {0xdb05ea35, 0x0329, 0x4d4b, {0xa5, 0x3a, 0x6d, 0xea, 0xd0, 0x3d, 0x38, 0x52}};
    static const GUID CLSID_DirectSound_32 = {0x47d4d946, 0x62e8, 0x11cf, {0x93, 0xbc, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00}};
    static const GUID CLSID_MMDeviceEnumerator_32 = {0xbcde0395, 0xe52f, 0x467c, {0x8e, 0x3d, 0xc4, 0x57, 0x92, 0x91, 0x69, 0x2e}};
    const GUID *rclsid = (const GUID *)GP(a[0]);
    char clsid[40], iid[40];
    IUnknown *object = NULL;
    HRESULT hr;
    wr32(a[4], 0u);
    if (IsEqualGUID(rclsid, &CLSID_XAudio2_27) || IsEqualGUID(rclsid, &CLSID_XAudio2_27_Debug) ||
        IsEqualGUID(rclsid, &CLSID_DirectSound_32) || IsEqualGUID(rclsid, &CLSID_MMDeviceEnumerator_32)) {
        return (uint32_t)REGDB_E_CLASSNOTREG; /* Wwise goes on to its DirectSound sink (audio_bridge.c) */
    }
    hr = CoCreateInstance(rclsid, NULL, a[2], (const IID *)GP(a[3]), (void **)&object);
    if (FAILED(hr)) {
        return (uint32_t)hr; /* the class is not available on this system: the guest gets the real answer */
    }
    wr32(a[4], com_wrap(object, (const GUID *)GP(a[3])));
    if (rd32(a[4]) == 0u) {
        wr32(a[4], audio_bridge_wrap(object, GP(a[3])));
    }
    if (rd32(a[4]) == 0u) {
        object->lpVtbl->Release(object);
        guid_text(a[0], clsid);
        guid_text(a[3], iid);
        stop("CoCreateInstance(class %s, interface %s) succeeded on the host: this interface needs a COM bridge", clsid, iid);
        return (uint32_t)E_NOTIMPL;
    }
    return (uint32_t)hr;
}

/* IUnknown, for every bridged interface. */
SHIM(com_QueryInterface) {
    int i = com_index(a[0]);
    IUnknown *out = NULL;
    HRESULT hr;
    char iid[40];
    if (i < 0) {
        return (uint32_t)E_FAIL;
    }
    hr = g_proxy[i].host->lpVtbl->QueryInterface(g_proxy[i].host, (const IID *)GP(a[1]), (void **)&out);
    wr32(a[2], SUCCEEDED(hr) ? com_wrap(out, (const GUID *)GP(a[1])) : 0u);
    if (SUCCEEDED(hr) && rd32(a[2]) == 0u) {
        out->lpVtbl->Release(out);
        guid_text(a[1], iid);
        stop("QueryInterface(%s) on %s succeeded on the host: this interface needs a COM bridge", iid, g_proxy[i].iface->name);
    }
    return (uint32_t)hr;
}
SHIM(com_AddRef) {
    int i = com_index(a[0]);
    return i >= 0 ? g_proxy[i].host->lpVtbl->AddRef(g_proxy[i].host) : 0u;
}
SHIM(com_Release) {
    int i = com_index(a[0]);
    uint32_t left = i >= 0 ? g_proxy[i].host->lpVtbl->Release(g_proxy[i].host) : 0u;
    if (i >= 0 && left == 0u) {
        gfree(g_proxy[i].guest);
        g_proxy[i].guest = 0u;
        g_proxy[i].host = NULL;
    }
    return left;
}

/* IGameExplorer (Windows Game Explorer). */
SHIM(IGameExplorer_VerifyAccess) {
    int i = com_index(a[0]);
    IGameExplorer *ge;
    BOOL has_access = FALSE;
    BSTR path;
    HRESULT hr;
    if (i < 0) {
        return (uint32_t)E_FAIL;
    }
    ge = (IGameExplorer *)g_proxy[i].host;
    path = SysAllocStringLen(PTR(a[1]), a[1] != 0u ? rd32(a[1] - 4u) / 2u : 0u);
    hr = ge->lpVtbl->VerifyAccess(ge, path, &has_access);
    SysFreeString(path);
    if (a[2] != 0u) {
        wr32(a[2], (uint32_t)has_access);
    }
    return (uint32_t)hr;
}
SHIM(IGameExplorer_change) {
    stop("IGameExplorer: adding, updating or removing the game's Windows registration is not done by this runner");
    return (uint32_t)E_ACCESSDENIED;
}

/* d3d9 (IDirect3D9 adapter & capability queries). */
/* x86 D3DADAPTER_IDENTIFIER9 has no 4-byte tail padding (1100 bytes); host x64 pads to 1104. */
_Static_assert(offsetof(D3DADAPTER_IDENTIFIER9, WHQLLevel) == 1096 && sizeof(D3DCAPS9) == 304
                   && sizeof(D3DDISPLAYMODE) == 16,
               "d3d9 x64 layout matches x86");
static const GUID IID_IDirect3D9_g = {0x81bdcbaau, 0x64d4u, 0x426du, {0xaeu, 0x8du, 0xadu, 0x01u, 0x47u, 0xf4u, 0x27u, 0x5cu}};

SHIM(Direct3DCreate9Ex) {
    (void)c;
    if (a[1] != 0u) wr32(a[1], 0u);
    return 0x80004002u; /* E_NOINTERFACE -> Direct3DCreate9 fallback */
}
SHIM(Direct3DCreate9) {
    IDirect3D9 *d = Direct3DCreate9(a[0]);
    (void)c;
    return d != NULL ? com_wrap((IUnknown *)d, &IID_IDirect3D9_g) : 0u;
}
static IDirect3D9 *d3d9_this(uint32_t g) {
    int i = com_index(g);
    return i >= 0 ? (IDirect3D9 *)g_proxy[i].host : NULL;
}
SHIM(IDirect3D9_RegisterSoftwareDevice) { (void)c; (void)a; return 0x80004001u; /* E_NOTIMPL */ }
SHIM(IDirect3D9_GetAdapterCount) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_GetAdapterCount(d) : 0u;
}
SHIM(IDirect3D9_GetAdapterIdentifier) {
    IDirect3D9 *d = d3d9_this(a[0]);
    D3DADAPTER_IDENTIFIER9 tmp;
    HRESULT hr;
    (void)c;
    if (d == NULL || a[3] == 0u) return (uint32_t)E_POINTER;
    hr = IDirect3D9_GetAdapterIdentifier(d, a[1], a[2], &tmp);
    if (SUCCEEDED(hr)) memcpy(GP(a[3]), &tmp, 1100u);
    return (uint32_t)hr;
}
SHIM(IDirect3D9_GetAdapterModeCount) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_GetAdapterModeCount(d, a[1], (D3DFORMAT)a[2]) : 0u;
}
SHIM(IDirect3D9_EnumAdapterModes) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_EnumAdapterModes(d, a[1], (D3DFORMAT)a[2], a[3], (D3DDISPLAYMODE *)PTR(a[4]))
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_GetAdapterDisplayMode) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_GetAdapterDisplayMode(d, a[1], (D3DDISPLAYMODE *)PTR(a[2]))
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_CheckDeviceType) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_CheckDeviceType(d, a[1], (D3DDEVTYPE)a[2], (D3DFORMAT)a[3],
                                                             (D3DFORMAT)a[4], (BOOL)a[5])
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_CheckDeviceFormat) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_CheckDeviceFormat(d, a[1], (D3DDEVTYPE)a[2], (D3DFORMAT)a[3], a[4],
                                                               (D3DRESOURCETYPE)a[5], (D3DFORMAT)a[6])
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_CheckDeviceMultiSampleType) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_CheckDeviceMultiSampleType(d, a[1], (D3DDEVTYPE)a[2], (D3DFORMAT)a[3],
                                                                        (BOOL)a[4], (D3DMULTISAMPLE_TYPE)a[5],
                                                                        (DWORD *)PTR(a[6]))
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_CheckDepthStencilMatch) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_CheckDepthStencilMatch(d, a[1], (D3DDEVTYPE)a[2], (D3DFORMAT)a[3],
                                                                    (D3DFORMAT)a[4], (D3DFORMAT)a[5])
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_CheckDeviceFormatConversion) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_CheckDeviceFormatConversion(d, a[1], (D3DDEVTYPE)a[2],
                                                                         (D3DFORMAT)a[3], (D3DFORMAT)a[4])
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_GetDeviceCaps) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)IDirect3D9_GetDeviceCaps(d, a[1], (D3DDEVTYPE)a[2], (D3DCAPS9 *)PTR(a[3]))
                     : (uint32_t)E_POINTER;
}
SHIM(IDirect3D9_GetAdapterMonitor) {
    IDirect3D9 *d = d3d9_this(a[0]);
    (void)c;
    return d != NULL ? (uint32_t)(uintptr_t)IDirect3D9_GetAdapterMonitor(d, a[1]) : 0u;
}

/* dinput8 (IDirectInput8W & IDirectInputDevice8W keyboard/mouse COM bridge). */
static const GUID IID_IDirectInput8W_g = {
    0xbf798031u, 0x483au, 0x4da2u, {0xaau, 0x99u, 0x5du, 0x64u, 0xedu, 0x36u, 0x97u, 0x00u}
};
static const GUID IID_IDirectInputDevice8W_g = {
    0x54d41081u, 0xdc15u, 0x4833u, {0xa4u, 0x1bu, 0x74u, 0x8fu, 0x73u, 0xa3u, 0x81u, 0x79u}
};

SHIM(DirectInput8Create) {
    void *out = NULL;
    HRESULT hr;
    (void)c;
    if (a[3] == 0u || a[2] == 0u) return (uint32_t)E_POINTER;
    hr = DirectInput8Create(GetModuleHandleW(NULL), a[1], (REFIID)GP(a[2]), &out, NULL);
    wr32(a[3], SUCCEEDED(hr) && out != NULL ? com_wrap((IUnknown *)out, &IID_IDirectInput8W_g) : 0u);
    return (uint32_t)hr;
}
static IDirectInput8W *di8_this(uint32_t g) {
    int i = com_index(g);
    return i >= 0 ? (IDirectInput8W *)g_proxy[i].host : NULL;
}
static IDirectInputDevice8W *didev8_this(uint32_t g) {
    int i = com_index(g);
    return i >= 0 ? (IDirectInputDevice8W *)g_proxy[i].host : NULL;
}
SHIM(IDirectInput8W_CreateDevice) {
    IDirectInput8W *di = di8_this(a[0]);
    LPDIRECTINPUTDEVICE8W dev = NULL;
    HRESULT hr;
    (void)c;
    if (di == NULL || a[1] == 0u || a[2] == 0u) return (uint32_t)E_POINTER;
    hr = IDirectInput8_CreateDevice(di, (REFGUID)GP(a[1]), &dev, NULL);
    wr32(a[2], SUCCEEDED(hr) && dev != NULL ? com_wrap((IUnknown *)dev, &IID_IDirectInputDevice8W_g) : 0u);
    return (uint32_t)hr;
}
SHIM(IDirectInput8W_EnumDevices) {
    (void)c; (void)a;
    return DI_OK;
}
SHIM(IDirectInputDevice8W_GetProperty) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    REFGUID prop = a[1] < 0x10000u ? (REFGUID)(uintptr_t)a[1] : (REFGUID)GP(a[1]);
    (void)c;
    _Static_assert(sizeof(DIPROPHEADER) == 16u && sizeof(DIPROPSTRING) == 0x218u, "DIPROP layout");
    if (dev == NULL || a[2] == 0u) return (uint32_t)E_POINTER;
    if (rd32(a[2]) < sizeof(DIPROPHEADER) || rd32(a[2] + 4u) != sizeof(DIPROPHEADER)) return (uint32_t)E_INVALIDARG;
    return (uint32_t)IDirectInputDevice8_GetProperty(dev, prop, (LPDIPROPHEADER)PTR(a[2]));
}
SHIM(IDirectInputDevice8W_SetProperty) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    REFGUID prop = a[1] < 0x10000u ? (REFGUID)(uintptr_t)a[1] : (REFGUID)GP(a[1]);
    (void)c;
    if (dev == NULL || a[2] == 0u) return (uint32_t)E_POINTER;
    if (rd32(a[2]) < sizeof(DIPROPHEADER) || rd32(a[2] + 4u) != sizeof(DIPROPHEADER)) return (uint32_t)E_INVALIDARG;
    return (uint32_t)IDirectInputDevice8_SetProperty(dev, prop, (LPCDIPROPHEADER)PTR(a[2]));
}
SHIM(IDirectInputDevice8W_Acquire) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    (void)c;
    return dev != NULL ? (uint32_t)IDirectInputDevice8_Acquire(dev) : (uint32_t)E_POINTER;
}
SHIM(IDirectInputDevice8W_Unacquire) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    (void)c;
    return dev != NULL ? (uint32_t)IDirectInputDevice8_Unacquire(dev) : (uint32_t)E_POINTER;
}
SHIM(IDirectInputDevice8W_GetDeviceState) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    HRESULT hr;
    (void)c;
    if (dev == NULL) return (uint32_t)E_POINTER;
    hr = IDirectInputDevice8_GetDeviceState(dev, a[1], PTR(a[2]));
    if (inp_active(&g_inp) && a[2] != 0u) {
        if (hr == (HRESULT)DIERR_INPUTLOST || hr == (HRESULT)DIERR_NOTACQUIRED) {
            memset(GP(a[2]), 0, a[1]);
            hr = DI_OK;
        }
        if (SUCCEEDED(hr)) {
            /* the formats SetDataFormat takes: c_dfDIKeyboard 256 bytes, c_dfDIMouse 16, c_dfDIMouse2 20 */
            EnterCriticalSection(&g_win_lock);
            if (a[1] == 256u) {
                inp_di_keyboard(&g_inp, GP(a[2]));
            } else if (a[1] == 16u || a[1] == 20u) {
                inp_di_mouse(&g_inp, GP(a[2]), a[1]);
            }
            LeaveCriticalSection(&g_win_lock);
        }
    }
    return (uint32_t)hr;
}
SHIM(IDirectInputDevice8W_GetDeviceData) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    DIDEVICEOBJECTDATA tmp[256];
    DWORD cnt, i;
    HRESULT hr;
    (void)c;
    if (dev == NULL || a[3] == 0u) return (uint32_t)E_POINTER;
    cnt = rd32(a[3]);
    if (a[2] == 0u) {
        hr = IDirectInputDevice8_GetDeviceData(dev, sizeof(DIDEVICEOBJECTDATA), NULL, &cnt, a[4]);
        wr32(a[3], (uint32_t)cnt);
        return (uint32_t)hr;
    }
    if (a[1] < 16u) return (uint32_t)E_INVALIDARG;
    if (cnt > 256u) cnt = 256u;
    hr = IDirectInputDevice8_GetDeviceData(dev, sizeof(DIDEVICEOBJECTDATA), tmp, &cnt, a[4]);
    wr32(a[3], (uint32_t)cnt);
    if (SUCCEEDED(hr)) {
        for (i = 0u; i < cnt; ++i) {
            uint32_t dst = a[2] + i * a[1];
            wr32(dst + 0u, tmp[i].dwOfs);
            wr32(dst + 4u, tmp[i].dwData);
            wr32(dst + 8u, tmp[i].dwTimeStamp);
            wr32(dst + 12u, tmp[i].dwSequence);
            if (a[1] >= 20u) wr32(dst + 16u, (uint32_t)tmp[i].uAppData);
        }
    }
    return (uint32_t)hr;
}
SHIM(IDirectInputDevice8W_SetDataFormat) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    uint32_t data_sz = a[1] != 0u ? rd32(a[1] + 12u) : 0u;
    const DIDATAFORMAT *fmt;
    (void)c;
    if (dev == NULL || a[1] == 0u) return (uint32_t)E_POINTER;
    fmt = data_sz == 256u ? &c_dfDIKeyboard : data_sz == 16u ? &c_dfDIMouse : data_sz == 20u ? &c_dfDIMouse2 : NULL;
    if (fmt == NULL) {
        stop("IDirectInputDevice8::SetDataFormat unsupported dwDataSize=%u", data_sz);
        return (uint32_t)E_INVALIDARG;
    }
    return (uint32_t)IDirectInputDevice8_SetDataFormat(dev, fmt);
}
SHIM(IDirectInputDevice8W_SetCooperativeLevel) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    DWORD flags = (a[2] & ~(DWORD)DISCL_EXCLUSIVE) | DISCL_NONEXCLUSIVE;
    (void)c;
    return dev != NULL ? (uint32_t)IDirectInputDevice8_SetCooperativeLevel(dev, (HWND)H(a[1]), flags)
                       : (uint32_t)E_POINTER;
}
SHIM(IDirectInputDevice8W_Poll) {
    IDirectInputDevice8W *dev = didev8_this(a[0]);
    (void)c;
    return dev != NULL ? (uint32_t)IDirectInputDevice8_Poll(dev) : (uint32_t)E_POINTER;
}

/* BSTR (OLEAUT32 ordinals 2, 4, 6, 7): byte length, then UTF-16 text and a terminator, in the guest heap. */
static uint32_t bstr_alloc(const void *text, uint32_t chars) {
    uint32_t p = galloc(4u + 2u * chars + 2u, 1);
    if (p == 0u) {
        return 0u;
    }
    wr32(p, 2u * chars);
    if (text != NULL) {
        memcpy(GP(p + 4u), text, 2u * chars);
    }
    return p + 4u;
}
SHIM(SysAllocString) { return a[0] != 0u ? bstr_alloc(GP(a[0]), (uint32_t)wcslen((const wchar_t *)GP(a[0]))) : 0u; }
SHIM(SysAllocStringLen) { return bstr_alloc(PTR(a[0]), a[1]); }
SHIM(SysFreeString) { if (a[0] != 0u) { gfree(a[0] - 4u); } return 0u; }
SHIM(SysStringLen) { return a[0] != 0u ? rd32(a[0] - 4u) / 2u : 0u; }

/* ---- shims: SHELL32, SHLWAPI ----------------------------------------------------------------- */

SHIM(SHGetFolderPathW) {
    int folder = (int)(a[1] & 0xffu);
    if (g_profile[0] != '\0' && (folder == CSIDL_APPDATA || folder == CSIDL_LOCAL_APPDATA || folder == CSIDL_PERSONAL
                                 || folder == CSIDL_COMMON_APPDATA)) {
        MultiByteToWideChar(CP_ACP, 0, g_profile, -1, PTR(a[4]), MAX_PATH);
        return 0u;
    }
    return (uint32_t)SHGetFolderPathW(NULL, (int)a[1], NULL, a[3], PTR(a[4]));
}
SHIM(SHCreateDirectoryExW) {
    DWORD attrs = GetFileAttributesW(PTR(a[1]));
    if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u) {
        return (uint32_t)ERROR_ALREADY_EXISTS; /* what the call answers for an existing directory; nothing is written */
    }
    return write_allowed("SHCreateDirectoryExW", NULL, PTR(a[1])) ? (uint32_t)SHCreateDirectoryExW(NULL, PTR(a[1]), NULL)
                                                                   : (uint32_t)ERROR_ACCESS_DENIED;
}
SHIM(PathAppendW) { return (uint32_t)PathAppendW(PTR(a[0]), PTR(a[1])); }

/* ---- shims: steam_api (cdecl) ------------------------------------------------------------------
 * No Steam client is attached. Callback objects are recorded as the library
 * records them; nothing dispatches them. */

static struct {
    uint32_t object, id;
} g_steam_callbacks[1024];
static uint32_t g_steam_ncallbacks;
static volatile long g_steam_ctx_counter = 1;

SHIM(SteamAPI_RegisterCallback) {
    if (g_steam_ncallbacks == 1024u) {
        stop("Steam callback table full");
        return 0u;
    }
    g_steam_callbacks[g_steam_ncallbacks].object = a[0];
    g_steam_callbacks[g_steam_ncallbacks++].id = a[1];
    /* steam_api.dll marks the callback object itself: flags byte at +4 gets "registered", +8 the callback id
     * (seen in the original process's memory by compare_orig.py). */
    *GP(a[0] + 4u) |= 1u;
    wr32(a[0] + 8u, a[1]);
    return 0u;
}
SHIM(SteamAPI_UnregisterCallback) {
    uint32_t i;
    for (i = 0u; i < g_steam_ncallbacks; ++i) {
        if (g_steam_callbacks[i].object == a[0]) {
            g_steam_callbacks[i] = g_steam_callbacks[--g_steam_ncallbacks];
            break;
        }
    }
    *GP(a[0] + 4u) &= (uint8_t)~1u;
    return 0u;
}
SHIM(SteamAPI_Init) { (void)c; (void)a; return 0u; }
SHIM(SteamAPI_Shutdown) {
    (void)c; (void)a;
    _InterlockedIncrement(&g_steam_ctx_counter);
    return 0u;
}
SHIM(SteamAPI_RunCallbacks) { (void)c; (void)a; return 0u; }
SHIM(SteamAPI_GetHSteamPipe) { (void)c; (void)a; return 0u; }
SHIM(SteamAPI_GetHSteamUser) { (void)c; (void)a; return 0u; }
SHIM(SteamInternal_CreateInterface) { (void)c; (void)a; return 0u; }
SHIM(SteamInternal_ContextInit) {
    uint32_t p = a[0], ctx_ptr = p + 8u;
    uint32_t cur = (uint32_t)g_steam_ctx_counter;
    (void)c;
    if (p != 0u && rd32(p + 4u) != cur) {
        uint32_t fn;
        wr32(p + 4u, cur);
        fn = rd32(p);
        if (fn != 0u) {
            guest_call(fn, 1u, &ctx_ptr);
        }
    }
    return ctx_ptr;
}
SHIM(SteamAPI_RegisterCallResult) { (void)c; (void)a; return 0u; }
SHIM(SteamAPI_UnregisterCallResult) { (void)c; (void)a; return 0u; }
SHIM(SteamGameServer_Shutdown) { (void)c; (void)a; return 0u; }
SHIM(SteamGameServer_RunCallbacks) { (void)c; (void)a; return 0u; }
SHIM(SteamGameServer_GetHSteamPipe) { (void)c; (void)a; return 0u; }
SHIM(SteamGameServer_GetHSteamUser) { (void)c; (void)a; return 0u; }
SHIM(SteamInternal_GameServer_Init) { (void)c; (void)a; return 0u; }

/* ---- shims: offline Winsock (WS2_32, stdcall); OpenSSL (SSLEAY32 / LIBEAY32) is openssl_shims.c ---- */

SHIM(ret0) { (void)c; (void)a; return 0u; }
SHIM(ret1) { (void)c; (void)a; return 1u; }
SHIM(WSAStartup) {
    (void)c;
    if (a[1] != 0u) {
        uint8_t *wsadata = GP(a[1]);
        memset(wsadata, 0, 400u); /* 32-bit WSADATA is 0x190 bytes */
        wr32(a[1], 0x02020202u);   /* wVersion = 2.2, wHighVersion = 2.2 */
    }
    return 0u;
}
SHIM(WSACleanup) { (void)c; (void)a; return 0u; }
SHIM(WSAGetLastError) { (void)c; (void)a; return rd32(FS_BASE + TEB_LAST_ERROR); }
SHIM(WSASetLastError) { (void)c; wr32(FS_BASE + TEB_LAST_ERROR, a[0]); return 0u; }
SHIM(getaddrinfo) {
    (void)c;
    if (a[3] != 0u) wr32(a[3], 0u);
    wr32(FS_BASE + TEB_LAST_ERROR, 11001u); /* WSAHOST_NOT_FOUND */
    return 11001u;
}
SHIM(freeaddrinfo) { (void)c; (void)a; return 0u; }
SHIM(gethostbyname) {
    (void)c; (void)a;
    wr32(FS_BASE + TEB_LAST_ERROR, 11001u); /* WSAHOST_NOT_FOUND */
    return 0u;
}
SHIM(gethostname) {
    (void)c;
    if (a[0] == 0u || (int32_t)a[1] < 10) {
        wr32(FS_BASE + TEB_LAST_ERROR, 10014u); /* WSAEFAULT */
        return 0xffffffffu;
    }
    memcpy(GP(a[0]), "localhost", 10u);
    return 0u;
}
SHIM(htonl) {
    uint32_t v = a[0];
    (void)c;
    return (v >> 24) | ((v >> 8) & 0xff00u) | ((v << 8) & 0xff0000u) | (v << 24);
}
SHIM(htons) {
    uint32_t v = a[0] & 0xffffu;
    (void)c;
    return ((v >> 8) & 0xffu) | ((v & 0xffu) << 8);
}
SHIM(inet_addr) {
    const char *s = a[0] != 0u ? (const char *)GP(a[0]) : NULL;
    uint32_t parts[4] = {0u, 0u, 0u, 0u};
    int idx;
    (void)c;
    if (s == NULL || *s == '\0') return 0xffffffffu;
    for (idx = 0; idx < 4; ++idx) {
        uint32_t val = 0u;
        int digits = 0;
        while (*s >= '0' && *s <= '9') {
            val = val * 10u + (uint32_t)(*s - '0');
            if (val > 255u) return 0xffffffffu;
            ++digits;
            ++s;
        }
        if (digits == 0) return 0xffffffffu;
        parts[idx] = val;
        if (idx < 3) {
            if (*s != '.') return 0xffffffffu;
            ++s;
        }
    }
    if (*s != '\0') return 0xffffffffu;
    return parts[0] | (parts[1] << 8) | (parts[2] << 16) | (parts[3] << 24);
}
SHIM(socket) {
    (void)c; (void)a;
    wr32(FS_BASE + TEB_LAST_ERROR, 10050u); /* WSAENETDOWN */
    return 0xffffffffu;                     /* INVALID_SOCKET */
}
SHIM(wsa_enotsock) {
    (void)c; (void)a;
    wr32(FS_BASE + TEB_LAST_ERROR, 10038u); /* WSAENOTSOCK */
    return 0xffffffffu;                     /* SOCKET_ERROR */
}

/* ---- shims: USER32 windowing, display, input & GDI32, plus temp DXGI placeholder ------------ */

#define H32(T, x) ((T)(intptr_t)(int32_t)(x))
#define RES_STR(v) ((v) < 0x10000u ? (LPCWSTR)(uintptr_t)(v) : (LPCWSTR)GP(v))

static struct {
    int used;
    wchar_t name[128];
    uint32_t guest_wndproc;
} g_wndclasses[64];

static struct {
    int used;
    HWND hwnd;
    uint32_t guest_wndproc;
    uint32_t user_data;
} g_windows[64];

static __declspec(thread) uint32_t g_creating_wndproc, g_creating_param, g_creating_name, g_creating_class;

static void win_set_class(const wchar_t *name, uint32_t proc) {
    size_t i, empty = 64u;
    if (name == NULL || (uintptr_t)name < 0x10000u) return;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_wndclasses[i].used && _wcsicmp(g_wndclasses[i].name, name) == 0) {
            g_wndclasses[i].guest_wndproc = proc;
            LeaveCriticalSection(&g_win_lock);
            return;
        }
        if (!g_wndclasses[i].used && empty == 64u) empty = i;
    }
    if (empty < 64u) {
        g_wndclasses[empty].used = 1;
        wcsncpy(g_wndclasses[empty].name, name, 127u);
        g_wndclasses[empty].name[127] = L'\0';
        g_wndclasses[empty].guest_wndproc = proc;
    }
    LeaveCriticalSection(&g_win_lock);
}

static uint32_t win_find_class(const wchar_t *name) {
    size_t i;
    uint32_t proc = 0u;
    if (name == NULL || (uintptr_t)name < 0x10000u) return 0u;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_wndclasses[i].used && _wcsicmp(g_wndclasses[i].name, name) == 0) {
            proc = g_wndclasses[i].guest_wndproc;
            break;
        }
    }
    LeaveCriticalSection(&g_win_lock);
    return proc;
}

static void win_remove_class(const wchar_t *name) {
    size_t i;
    if (name == NULL || (uintptr_t)name < 0x10000u) return;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_wndclasses[i].used && _wcsicmp(g_wndclasses[i].name, name) == 0) {
            g_wndclasses[i].used = 0;
            g_wndclasses[i].name[0] = L'\0';
            g_wndclasses[i].guest_wndproc = 0u;
        }
    }
    LeaveCriticalSection(&g_win_lock);
}

static uint32_t win_bind_hwnd(HWND hwnd, uint32_t default_proc) {
    size_t i, empty = 64u;
    uint32_t proc = 0u;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_windows[i].used && g_windows[i].hwnd == hwnd) {
            if (g_windows[i].guest_wndproc == 0u && default_proc != 0u) {
                g_windows[i].guest_wndproc = default_proc;
            }
            proc = g_windows[i].guest_wndproc;
            LeaveCriticalSection(&g_win_lock);
            return proc;
        }
        if (!g_windows[i].used && empty == 64u) empty = i;
    }
    if (default_proc != 0u && empty < 64u) {
        g_windows[empty].used = 1;
        g_windows[empty].hwnd = hwnd;
        g_windows[empty].guest_wndproc = default_proc;
        g_windows[empty].user_data = 0u;
        proc = default_proc;
    }
    LeaveCriticalSection(&g_win_lock);
    return proc;
}

static void win_unbind_hwnd(HWND hwnd) {
    size_t i;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_windows[i].used && g_windows[i].hwnd == hwnd) {
            g_windows[i].used = 0;
            g_windows[i].hwnd = NULL;
            g_windows[i].guest_wndproc = 0u;
            g_windows[i].user_data = 0u;
        }
    }
    LeaveCriticalSection(&g_win_lock);
}

/* [wm]: the game's window gets WM_CLOSE or WM_DESTROY (runner-m-quit-attribution). */
static void wm_line(HWND hwnd, UINT msg) {
    HWND fg = GetForegroundWindow();
    char cls[64] = "";
    if (fg != NULL && fg != hwnd) GetClassNameA(fg, cls, (int)sizeof cls);
    printf("[wm] %s for the game's window at frame %llu, thread %lu; foreground window: %s%s%s; %s\n",
           msg == WM_CLOSE ? "WM_CLOSE" : "WM_DESTROY", (unsigned long long)g_present_count, GetCurrentThreadId(),
           fg == hwnd ? "the game's" : fg == NULL ? "none" : "of class \"", cls, fg != hwnd && fg != NULL ? "\"" : "",
           g_scripted_dispatch != 0 ? "sent while a scripted message is dispatched" : "no scripted message being dispatched");
}

static LRESULT CALLBACK host_wndproc_trampoline(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    uint32_t proc = win_bind_hwnd(hwnd, g_creating_wndproc);
    uint32_t args[4];
    int stopped;
    if ((msg == WM_CLOSE || msg == WM_DESTROY) && hwnd != NULL && hwnd == g_main_hwnd) {
        wm_line(hwnd, msg);
    }
    if (proc == 0u || g_c == NULL || g_stopping != 0) {
        if (msg == WM_NCDESTROY) win_unbind_hwnd(hwnd);
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
    /* Never forward host 64-bit pointer-bearing structs directly into 32-bit guest WndProc */
    switch (msg) {
    case WM_GETMINMAXINFO:
    case WM_WINDOWPOSCHANGING:
    case WM_WINDOWPOSCHANGED:
    case WM_NCCALCSIZE:
    case WM_STYLECHANGING:
    case WM_STYLECHANGED:
    case WM_GETTEXT:
    case WM_SETTEXT:
    case WM_COPYDATA:
    case WM_DEVICECHANGE:
    case WM_HELP:
    case WM_SIZING:
    case WM_MOVING:
    case WM_DPICHANGED:
        return DefWindowProcW(hwnd, msg, wp, lp);
    case WM_NCCREATE:
    case WM_CREATE: {
        const CREATESTRUCTW *cs = (const CREATESTRUCTW *)lp;
        uint32_t saved_esp = g_c->r[LM_ESP];
        uint32_t cs32 = (saved_esp - 64u) & ~0xfu;
        LRESULT res;
        g_c->r[LM_ESP] = cs32;
        wr32(cs32 + 0u, g_creating_param);
        wr32(cs32 + 4u, FAKE_EXE);
        wr32(cs32 + 8u, (uint32_t)(uintptr_t)cs->hMenu);
        wr32(cs32 + 12u, (uint32_t)(uintptr_t)cs->hwndParent);
        wr32(cs32 + 16u, (uint32_t)cs->cy);
        wr32(cs32 + 20u, (uint32_t)cs->cx);
        wr32(cs32 + 24u, (uint32_t)cs->y);
        wr32(cs32 + 28u, (uint32_t)cs->x);
        wr32(cs32 + 32u, (uint32_t)cs->style);
        wr32(cs32 + 36u, g_creating_name);  /* lpszName and lpszClass as the guest gave them to CreateWindowExW */
        wr32(cs32 + 40u, g_creating_class);
        wr32(cs32 + 44u, (uint32_t)cs->dwExStyle);
        args[0] = (uint32_t)(uintptr_t)hwnd;
        args[1] = msg;
        args[2] = (uint32_t)wp;
        args[3] = cs32;
        stopped = guest_call(proc, 4u, args);
        res = stopped ? (LRESULT)0 : (LRESULT)(int32_t)g_c->r[LM_EAX];
        if (!stopped) g_c->r[LM_ESP] = saved_esp;
        return res;
    }
    default:
        args[0] = (uint32_t)(uintptr_t)hwnd;
        args[1] = msg;
        args[2] = (uint32_t)wp;
        args[3] = (uint32_t)lp;
        stopped = guest_call(proc, 4u, args);
        if (msg == WM_NCDESTROY) win_unbind_hwnd(hwnd);
        return stopped ? (LRESULT)0 : (LRESULT)(int32_t)g_c->r[LM_EAX];
    }
}

static void read_msg32(uint32_t src, MSG *m) {
    m->hwnd = H32(HWND, rd32(src + 0u));
    m->message = rd32(src + 4u);
    m->wParam = (WPARAM)rd32(src + 8u);
    m->lParam = (LPARAM)(int32_t)rd32(src + 12u);
    m->time = rd32(src + 16u);
    m->pt.x = (LONG)(int32_t)rd32(src + 20u);
    m->pt.y = (LONG)(int32_t)rd32(src + 24u);
}

SHIM(RegisterClassW) {
    WNDCLASSEXW wc;
    uint32_t w = a[0], proc, menu_p, cls_p;
    ATOM r;
    (void)c;
    if (w == 0u) return 0u;
    memset(&wc, 0, sizeof wc);
    wc.cbSize = sizeof wc;
    wc.style = rd32(w + 0u);
    proc = rd32(w + 4u);
    wc.lpfnWndProc = host_wndproc_trampoline;
    wc.cbClsExtra = (int)rd32(w + 8u);
    wc.cbWndExtra = (int)rd32(w + 12u);
    wc.hInstance = GetModuleHandleW(NULL);
    wc.hIcon = H32(HICON, rd32(w + 20u));
    wc.hCursor = H32(HCURSOR, rd32(w + 24u));
    wc.hbrBackground = H32(HBRUSH, rd32(w + 28u));
    menu_p = rd32(w + 32u);
    cls_p = rd32(w + 36u);
    wc.lpszMenuName = menu_p != 0u ? RES_STR(menu_p) : NULL;
    wc.lpszClassName = cls_p != 0u ? RES_STR(cls_p) : NULL;
    win_set_class(wc.lpszClassName, proc);
    r = RegisterClassExW(&wc);
    LAST_ERROR();
    return (uint32_t)r;
}

SHIM(RegisterClassExW) {
    WNDCLASSEXW wc;
    uint32_t w = a[0], proc, menu_p, cls_p;
    ATOM r;
    (void)c;
    if (w == 0u) return 0u;
    memset(&wc, 0, sizeof wc);
    wc.cbSize = sizeof wc;
    wc.style = rd32(w + 4u);
    proc = rd32(w + 8u);
    wc.lpfnWndProc = host_wndproc_trampoline;
    wc.cbClsExtra = (int)rd32(w + 12u);
    wc.cbWndExtra = (int)rd32(w + 16u);
    wc.hInstance = GetModuleHandleW(NULL);
    wc.hIcon = H32(HICON, rd32(w + 24u));
    wc.hCursor = H32(HCURSOR, rd32(w + 28u));
    wc.hbrBackground = H32(HBRUSH, rd32(w + 32u));
    menu_p = rd32(w + 36u);
    cls_p = rd32(w + 40u);
    wc.lpszMenuName = menu_p != 0u ? RES_STR(menu_p) : NULL;
    wc.lpszClassName = cls_p != 0u ? RES_STR(cls_p) : NULL;
    wc.hIconSm = H32(HICON, rd32(w + 44u));
    win_set_class(wc.lpszClassName, proc);
    r = RegisterClassExW(&wc);
    LAST_ERROR();
    return (uint32_t)r;
}

SHIM(UnregisterClassW) {
    LPCWSTR cls = a[0] != 0u ? RES_STR(a[0]) : NULL;
    BOOL ok;
    (void)c;
    ok = UnregisterClassW(cls, GetModuleHandleW(NULL));
    LAST_ERROR();
    if (ok) win_remove_class(cls);
    return (uint32_t)ok;
}

SHIM(CreateWindowExW) {
    LPCWSTR cls = a[1] != 0u ? RES_STR(a[1]) : NULL;
    LPCWSTR title = a[2] != 0u ? (LPCWSTR)GP(a[2]) : NULL;
    uint32_t proc = win_find_class(cls);
    uint32_t prev_proc = g_creating_wndproc, prev_param = g_creating_param;
    uint32_t prev_name = g_creating_name, prev_class = g_creating_class;
    HWND hwnd;
    (void)c;
    g_creating_wndproc = proc;
    g_creating_param = a[11];
    g_creating_name = a[2];
    g_creating_class = a[1];
    hwnd = CreateWindowExW(
        a[0], cls, title, a[3],
        (int)(int32_t)a[4], (int)(int32_t)a[5], (int)(int32_t)a[6], (int)(int32_t)a[7],
        H32(HWND, a[8]), H32(HMENU, a[9]), GetModuleHandleW(NULL), NULL);
    LAST_ERROR();
    g_creating_wndproc = prev_proc;
    g_creating_param = prev_param;
    g_creating_name = prev_name;
    g_creating_class = prev_class;
    if (hwnd != NULL && g_main_hwnd == NULL) {
        g_main_hwnd = hwnd;
    }
    if (hwnd != NULL && proc != 0u) {
        win_bind_hwnd(hwnd, proc);
    }
    return (uint32_t)(uintptr_t)hwnd;
}

SHIM(DestroyWindow) {
    HWND hwnd = H32(HWND, a[0]);
    BOOL ok;
    (void)c;
    if (hwnd != NULL && hwnd == g_main_hwnd) {
        printf("[wm] DestroyWindow of the game's window called from %08x on thread %lu at frame %llu\n", a[-1],
               GetCurrentThreadId(), (unsigned long long)g_present_count);
    }
    ok = DestroyWindow(hwnd);
    LAST_ERROR();
    if (ok) {
        if (hwnd == g_main_hwnd) g_main_hwnd = NULL;
        win_unbind_hwnd(hwnd);
    }
    return (uint32_t)ok;
}

/* DefWindowProcW of a message from guest code, its lParam as Windows takes it. Guest pointers are host pointers,
 * widened without sign (WM_SETTEXT, WM_GETTEXT). WM_NCCREATE and WM_CREATE carry the 32-bit CREATESTRUCTW that
 * host_wndproc_trampoline gave the guest: Windows gets a host one made from it. WM_NCCREATE's DefWindowProcW sets
 * the window text from its lpszName; answered without Windows, it left the game's window untitled. */
static LRESULT def_window_proc32(uint32_t h, uint32_t msg, uint32_t wp, uint32_t lp) {
    HWND hwnd = H32(HWND, h);
    if ((msg == WM_NCCREATE || msg == WM_CREATE) && lp != 0u) {
        CREATESTRUCTW cs;
        cs.lpCreateParams = PTR(rd32(lp + 0u));
        cs.hInstance = GetModuleHandleW(NULL); /* the guest saw FAKE_EXE; CreateWindowExW was given this */
        cs.hMenu = H32(HMENU, rd32(lp + 8u));
        cs.hwndParent = H32(HWND, rd32(lp + 12u));
        cs.cy = (int)(int32_t)rd32(lp + 16u);
        cs.cx = (int)(int32_t)rd32(lp + 20u);
        cs.y = (int)(int32_t)rd32(lp + 24u);
        cs.x = (int)(int32_t)rd32(lp + 28u);
        cs.style = (LONG)rd32(lp + 32u);
        cs.lpszName = (LPCWSTR)PTR(rd32(lp + 36u));
        cs.lpszClass = RES_STR(rd32(lp + 40u));
        cs.dwExStyle = rd32(lp + 44u);
        return DefWindowProcW(hwnd, msg, (WPARAM)wp, (LPARAM)&cs);
    }
    if (msg == WM_SETTEXT || msg == WM_GETTEXT) {
        return DefWindowProcW(hwnd, msg, (WPARAM)wp, (LPARAM)(uintptr_t)lp);
    }
    return DefWindowProcW(hwnd, msg, (WPARAM)wp, (LPARAM)(int32_t)lp);
}

SHIM(DefWindowProcW) {
    (void)c;
    return (uint32_t)def_window_proc32(a[0], a[1], a[2], a[3]);
}

SHIM(CallWindowProcW) {
    uint32_t fn = a[0];
    (void)c;
    if (fn >= LM_IMAGE_BASE && fn < LM_IMAGE_BASE + g_image_size) {
        uint32_t args[4] = {a[1], a[2], a[3], a[4]};
        int stopped = guest_call(fn, 4u, args);
        return stopped ? 0u : g_c->r[LM_EAX];
    }
    return (uint32_t)def_window_proc32(a[1], a[2], a[3], a[4]);
}

SHIM(ShowWindow) { (void)c; return (uint32_t)ShowWindow(H32(HWND, a[0]), (int)(int32_t)a[1]); }
SHIM(UpdateWindow) { (void)c; return (uint32_t)UpdateWindow(H32(HWND, a[0])); }
SHIM(MoveWindow) {
    BOOL ok = MoveWindow(H32(HWND, a[0]), (int)(int32_t)a[1], (int)(int32_t)a[2],
                         (int)(int32_t)a[3], (int)(int32_t)a[4], (BOOL)a[5]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(SetWindowPos) {
    BOOL ok = SetWindowPos(H32(HWND, a[0]), H32(HWND, a[1]), (int)(int32_t)a[2],
                           (int)(int32_t)a[3], (int)(int32_t)a[4], (int)(int32_t)a[5], a[6]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetWindowRect) {
    BOOL ok = GetWindowRect(H32(HWND, a[0]), (LPRECT)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetClientRect) {
    BOOL ok = GetClientRect(H32(HWND, a[0]), (LPRECT)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(AdjustWindowRect) {
    BOOL ok = AdjustWindowRect((LPRECT)PTR(a[0]), a[1], (BOOL)a[2]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetWindowPlacement) {
    BOOL ok = GetWindowPlacement(H32(HWND, a[0]), (WINDOWPLACEMENT *)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(SetWindowPlacement) {
    BOOL ok = SetWindowPlacement(H32(HWND, a[0]), (const WINDOWPLACEMENT *)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetWindowInfo) {
    BOOL ok = GetWindowInfo(H32(HWND, a[0]), (PWINDOWINFO)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(IsWindow) { (void)c; return (uint32_t)IsWindow(H32(HWND, a[0])); }
SHIM(IsWindowVisible) { (void)c; return (uint32_t)IsWindowVisible(H32(HWND, a[0])); }
SHIM(IsIconic) { (void)c; return (uint32_t)IsIconic(H32(HWND, a[0])); }
SHIM(GetDesktopWindow) { (void)c; (void)a; return (uint32_t)(uintptr_t)GetDesktopWindow(); }
SHIM(GetActiveWindow) {
    (void)c; (void)a;
    if (inp_active(&g_inp) && g_main_hwnd != NULL) return (uint32_t)(uintptr_t)g_main_hwnd;
    return (uint32_t)(uintptr_t)GetActiveWindow();
}
SHIM(GetForegroundWindow) {
    (void)c; (void)a;
    if (inp_active(&g_inp) && g_main_hwnd != NULL) return (uint32_t)(uintptr_t)g_main_hwnd;
    return (uint32_t)(uintptr_t)GetForegroundWindow();
}
SHIM(GetFocus) {
    (void)c; (void)a;
    if (inp_active(&g_inp) && g_main_hwnd != NULL) return (uint32_t)(uintptr_t)g_main_hwnd;
    return (uint32_t)(uintptr_t)GetFocus();
}
SHIM(SetFocus) {
    HWND prev = SetFocus(H32(HWND, a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)prev;
}
/* The game's first BringWindowToTop of its window is its own request for the foreground, right after it showed the
 * window (live_input.c, THE WINDOW IN FRONT): when Windows did not give it, the runner asks once with
 * SetForegroundWindow and prints what Windows did. "--front 0" leaves that out: the original's condition. Its launcher
 * could not pass Rome2.exe the right to take the foreground ("AllowSetForegroundWindow: Windows error 5",
 * X:\Sandbox\aeterna-k\records\runs\20261130_210657\launch.txt), and its record of windows (original_windows.txt) has no
 * "DIEmWin", the window DirectInput 8 makes on a device's first Acquire that succeeds. The game's devices ask for
 * DISCL_FOREGROUND (live_input.c), and Acquire of such a device of a window that is not the foreground one is refused
 * (80070005) and makes no window. "--front 0" does not keep the window behind: Windows may give it the foreground on
 * the game's own BringWindowToTop, as it did in a watched menu run of 2026-12-01 02:20 ("window: the game's window has
 * the foreground (the runner did not ask for it: --front 0)", and a DIEmWin in its record of windows). */
static volatile LONG g_front_asked;
static int g_front_ask = 1;
SHIM(BringWindowToTop) {
    HWND hwnd = H32(HWND, a[0]);
    BOOL ok = BringWindowToTop(hwnd);
    DWORD err = GetLastError();
    (void)c;
    if (hwnd == g_main_hwnd && hwnd != NULL && _InterlockedExchange(&g_front_asked, 1) == 0) {
        inp_front f;
        char text[512];
        if (g_front_ask) {
            inp_bring_to_front(hwnd, &f);
            inp_front_text(&f, text, sizeof text);
        } else {
            snprintf(text, sizeof text, "%s (the runner did not ask for it: --front 0)",
                     GetForegroundWindow() == hwnd ? "the game's window has the foreground"
                                                   : "the foreground stays with another window");
        }
        printf("window: %s\n", text);
    }
    wr32(FS_BASE + TEB_LAST_ERROR, err);
    return (uint32_t)ok;
}
SHIM(GetWindowThreadProcessId) {
    DWORD pid = 0u, tid = GetWindowThreadProcessId(H32(HWND, a[0]), a[1] != 0u ? &pid : NULL);
    (void)c;
    if (a[1] != 0u) wr32(a[1], (uint32_t)pid);
    return (uint32_t)tid;
}
SHIM(GetWindowTextW) {
    int r = GetWindowTextW(H32(HWND, a[0]), (LPWSTR)PTR(a[1]), (int)(int32_t)a[2]);
    (void)c; LAST_ERROR(); return (uint32_t)r;
}
SHIM(GetWindowTextLengthW) {
    int r = GetWindowTextLengthW(H32(HWND, a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)r;
}
SHIM(InvalidateRect) {
    BOOL ok = InvalidateRect(H32(HWND, a[0]), (const RECT *)PTR(a[1]), (BOOL)a[2]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetDC) {
    HDC dc = GetDC(H32(HWND, a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)dc;
}
SHIM(ReleaseDC) {
    int r = ReleaseDC(H32(HWND, a[0]), H32(HDC, a[1]));
    (void)c; return (uint32_t)r;
}
SHIM(ScreenToClient) {
    BOOL ok = ScreenToClient(H32(HWND, a[0]), (LPPOINT)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetMenu) { (void)c; return (uint32_t)(uintptr_t)GetMenu(H32(HWND, a[0])); }
SHIM(SetMenu) {
    BOOL ok = SetMenu(H32(HWND, a[0]), H32(HMENU, a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(DestroyMenu) {
    BOOL ok = DestroyMenu(H32(HMENU, a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}

#define GWL32_WNDPROC   (-4)
#define GWL32_HINSTANCE (-6)
#define GWL32_USERDATA  (-21)

SHIM(GetWindowLongW) {
    HWND hwnd = H32(HWND, a[0]);
    int idx = (int)(int32_t)a[1];
    size_t i;
    (void)c;
    if (idx == GWL32_HINSTANCE) return FAKE_EXE;
    if (idx == GWL32_WNDPROC || idx == GWL32_USERDATA) {
        uint32_t val = 0u;
        EnterCriticalSection(&g_win_lock);
        for (i = 0u; i < 64u; ++i) {
            if (g_windows[i].used && g_windows[i].hwnd == hwnd) {
                val = idx == GWL32_WNDPROC ? g_windows[i].guest_wndproc : g_windows[i].user_data;
                break;
            }
        }
        LeaveCriticalSection(&g_win_lock);
        return val;
    }
    {
        LONG r = GetWindowLongW(hwnd, idx);
        LAST_ERROR();
        return (uint32_t)r;
    }
}

SHIM(SetWindowLongW) {
    HWND hwnd = H32(HWND, a[0]);
    int idx = (int)(int32_t)a[1];
    size_t i, empty = 64u;
    (void)c;
    if (idx == GWL32_HINSTANCE) return FAKE_EXE;
    if (idx == GWL32_WNDPROC || idx == GWL32_USERDATA) {
        uint32_t prev = 0u;
        EnterCriticalSection(&g_win_lock);
        for (i = 0u; i < 64u; ++i) {
            if (g_windows[i].used && g_windows[i].hwnd == hwnd) {
                if (idx == GWL32_WNDPROC) {
                    prev = g_windows[i].guest_wndproc;
                    g_windows[i].guest_wndproc = a[2];
                } else {
                    prev = g_windows[i].user_data;
                    g_windows[i].user_data = a[2];
                }
                LeaveCriticalSection(&g_win_lock);
                return prev;
            }
            if (!g_windows[i].used && empty == 64u) empty = i;
        }
        if (empty < 64u) {
            g_windows[empty].used = 1;
            g_windows[empty].hwnd = hwnd;
            g_windows[empty].guest_wndproc = idx == GWL32_WNDPROC ? a[2] : 0u;
            g_windows[empty].user_data = idx == GWL32_USERDATA ? a[2] : 0u;
        }
        LeaveCriticalSection(&g_win_lock);
        return 0u;
    }
    {
        LONG r = SetWindowLongW(hwnd, idx, (LONG)a[2]);
        LAST_ERROR();
        return (uint32_t)r;
    }
}

SHIM(BeginPaint) {
    PAINTSTRUCT ps;
    HDC hdc = BeginPaint(H32(HWND, a[0]), &ps);
    (void)c; LAST_ERROR();
    if (a[1] != 0u) {
        uint32_t dst = a[1];
        wr32(dst + 0u, (uint32_t)(uintptr_t)ps.hdc);
        wr32(dst + 4u, (uint32_t)ps.fErase);
        wr32(dst + 8u, (uint32_t)ps.rcPaint.left);
        wr32(dst + 12u, (uint32_t)ps.rcPaint.top);
        wr32(dst + 16u, (uint32_t)ps.rcPaint.right);
        wr32(dst + 20u, (uint32_t)ps.rcPaint.bottom);
        wr32(dst + 24u, (uint32_t)ps.fRestore);
        wr32(dst + 28u, (uint32_t)ps.fIncUpdate);
        memcpy(GP(dst + 32u), ps.rgbReserved, 32u);
    }
    return (uint32_t)(uintptr_t)hdc;
}

SHIM(EndPaint) {
    PAINTSTRUCT ps;
    (void)c;
    memset(&ps, 0, sizeof ps);
    if (a[1] != 0u) {
        uint32_t src = a[1];
        ps.hdc = H32(HDC, rd32(src + 0u));
        ps.fErase = (BOOL)rd32(src + 4u);
        ps.rcPaint.left = (LONG)(int32_t)rd32(src + 8u);
        ps.rcPaint.top = (LONG)(int32_t)rd32(src + 12u);
        ps.rcPaint.right = (LONG)(int32_t)rd32(src + 16u);
        ps.rcPaint.bottom = (LONG)(int32_t)rd32(src + 20u);
        ps.fRestore = (BOOL)rd32(src + 24u);
        ps.fIncUpdate = (BOOL)rd32(src + 28u);
        memcpy(ps.rgbReserved, GP(src + 32u), 32u);
    }
    return (uint32_t)EndPaint(H32(HWND, a[0]), &ps);
}

SHIM(GetMessageW) {
    HWND hwnd = a[1] != 0u ? H32(HWND, a[1]) : NULL;
    MSG m;
    (void)c;
    for (;;) {
        DWORD w;
        if (g_stopping != 0) return 0u;
        if (PeekMessageW(&m, hwnd, a[2], a[3], PM_REMOVE)) {
            if (a[0] != 0u) write_msg32(a[0], &m);
            return m.message != WM_QUIT ? 1u : 0u;
        }
        w = MsgWaitForMultipleObjectsEx(1u, &g_stop_event, INFINITE, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        if (w == WAIT_OBJECT_0 || g_stopping != 0) return 0u;
        if (w == WAIT_FAILED) {
            LAST_ERROR();
            return 0xffffffffu;
        }
    }
}

SHIM(TranslateMessage) {
    MSG m;
    (void)c;
    if (a[0] == 0u) return 0u;
    read_msg32(a[0], &m);
    return (uint32_t)TranslateMessage(&m);
}

static struct {
    int used;
    HWND hwnd;
    UINT_PTR id;
    uint32_t guest_cb;
} g_timers[64];

static int timer_find(HWND hwnd, UINT_PTR id, uint32_t *cb_out) {
    size_t i;
    int found = 0;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_timers[i].used && g_timers[i].hwnd == hwnd && g_timers[i].id == id) {
            *cb_out = g_timers[i].guest_cb;
            found = 1;
            break;
        }
    }
    LeaveCriticalSection(&g_win_lock);
    return found;
}

static void timer_set_cb(HWND hwnd, UINT_PTR id, uint32_t cb) {
    size_t i, empty = 64u;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_timers[i].used && g_timers[i].hwnd == hwnd && g_timers[i].id == id) {
            g_timers[i].guest_cb = cb;
            LeaveCriticalSection(&g_win_lock);
            return;
        }
        if (!g_timers[i].used && empty == 64u) empty = i;
    }
    if (empty < 64u) {
        g_timers[empty].used = 1;
        g_timers[empty].hwnd = hwnd;
        g_timers[empty].id = id;
        g_timers[empty].guest_cb = cb;
    }
    LeaveCriticalSection(&g_win_lock);
}

static void timer_clear(HWND hwnd, UINT_PTR id) {
    size_t i;
    EnterCriticalSection(&g_win_lock);
    for (i = 0u; i < 64u; ++i) {
        if (g_timers[i].used && g_timers[i].hwnd == hwnd && g_timers[i].id == id) {
            g_timers[i].used = 0;
            g_timers[i].hwnd = NULL;
            g_timers[i].id = 0u;
            g_timers[i].guest_cb = 0u;
        }
    }
    LeaveCriticalSection(&g_win_lock);
}

static VOID CALLBACK host_timerproc_trampoline(HWND hwnd, UINT msg, UINT_PTR id, DWORD time) {
    uint32_t cb = 0u;
    if (g_c == NULL || g_stopping != 0) return;
    if (timer_find(hwnd, id, &cb) && cb != 0u) {
        uint32_t args[4] = {(uint32_t)(uintptr_t)hwnd, msg, (uint32_t)id, time};
        guest_call(cb, 4u, args);
    }
}

SHIM(DispatchMessageW) {
    MSG m;
    (void)c;
    if (a[0] == 0u) return 0u;
    read_msg32(a[0], &m);
    if (m.message == WM_TIMER) {
        uint32_t cb = 0u;
        if (timer_find(m.hwnd, m.wParam, &cb) && cb != 0u) {
            uint32_t args[4] = {(uint32_t)(uintptr_t)m.hwnd, m.message, (uint32_t)m.wParam, m.time};
            int stopped = guest_call(cb, 4u, args);
            return stopped ? 0u : g_c->r[LM_EAX];
        }
    }
    {
        int scripted = inp_active(&g_inp) && m.message == g_scripted_taken.message && m.hwnd == g_scripted_taken.hwnd
                       && m.wParam == g_scripted_taken.wParam && m.lParam == g_scripted_taken.lParam
                       && m.time == g_scripted_taken.time;
        LRESULT r;
        g_scripted_dispatch += scripted;
        r = DispatchMessageW(&m);
        g_scripted_dispatch -= scripted;
        return (uint32_t)r;
    }
}

SHIM(SendMessageW) {
    (void)c;
    if (a[1] == WM_GETTEXT || a[1] == WM_SETTEXT) { /* the text: a guest pointer, which is a host one */
        return (uint32_t)SendMessageW(H32(HWND, a[0]), a[1], (WPARAM)a[2], (LPARAM)(uintptr_t)a[3]);
    }
    return (uint32_t)SendMessageW(H32(HWND, a[0]), a[1], (WPARAM)a[2], (LPARAM)(int32_t)a[3]);
}
SHIM(PostQuitMessage) {
    (void)c;
    printf("[quit] PostQuitMessage(%d) called from %08x on thread %lu at frame %llu\n", (int)(int32_t)a[0], a[-1],
           GetCurrentThreadId(), (unsigned long long)g_present_count);
    PostQuitMessage((int)(int32_t)a[0]);
    return 0u;
}
SHIM(GetMessageExtraInfo) { (void)c; (void)a; return (uint32_t)GetMessageExtraInfo(); }
SHIM(SetTimer) {
    HWND hwnd = a[0] != 0u ? H32(HWND, a[0]) : NULL;
    UINT_PTR r;
    (void)c;
    r = SetTimer(hwnd, (UINT_PTR)a[1], a[2], a[3] != 0u ? host_timerproc_trampoline : NULL);
    LAST_ERROR();
    if (r != 0u && a[3] != 0u) {
        timer_set_cb(hwnd, hwnd != NULL ? (UINT_PTR)a[1] : r, a[3]);
    }
    return (uint32_t)r;
}
SHIM(KillTimer) {
    HWND hwnd = a[0] != 0u ? H32(HWND, a[0]) : NULL;
    BOOL ok = KillTimer(hwnd, (UINT_PTR)a[1]);
    (void)c; LAST_ERROR();
    if (ok) timer_clear(hwnd, (UINT_PTR)a[1]);
    return (uint32_t)ok;
}

SHIM(EnumDisplayDevicesW) {
    BOOL ok = EnumDisplayDevicesW(PTR(a[0]), a[1], (PDISPLAY_DEVICEW)PTR(a[2]), a[3]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(EnumDisplaySettingsW) {
    BOOL ok = EnumDisplaySettingsW(PTR(a[0]), a[1], (DEVMODEW *)PTR(a[2]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
/* Never reaches Windows: no run changes the desktop's display mode (display_start). */
SHIM(ChangeDisplaySettingsW) {
    const DEVMODEW *dm = a[0] != 0u ? (const DEVMODEW *)PTR(a[0]) : NULL;
    (void)c;
    if (InterlockedIncrement(&g_display_ignored) <= 16) {
        printf("[display] ChangeDisplaySettingsW(%s%lux%lu %lu Hz, flags %x) from %08x: not passed to Windows, answered "
               "DISP_CHANGE_SUCCESSFUL (no display mode is set)\n", dm != NULL ? "" : "the registry's mode, ",
               dm != NULL ? dm->dmPelsWidth : 0ul, dm != NULL ? dm->dmPelsHeight : 0ul,
               dm != NULL ? dm->dmDisplayFrequency : 0ul, a[1], a[-1]);
    }
    return DISP_CHANGE_SUCCESSFUL;
}
SHIM(GetSystemMetrics) { (void)c; return (uint32_t)GetSystemMetrics((int)(int32_t)a[0]); }
SHIM(MonitorFromPoint) {
    POINT pt = {(LONG)(int32_t)a[0], (LONG)(int32_t)a[1]};
    (void)c;
    return (uint32_t)(uintptr_t)MonitorFromPoint(pt, a[2]);
}
SHIM(MonitorFromRect) {
    (void)c;
    return (uint32_t)(uintptr_t)MonitorFromRect((LPCRECT)PTR(a[0]), a[1]);
}
SHIM(GetMonitorInfoW) {
    BOOL ok = GetMonitorInfoW(H32(HMONITOR, a[0]), (LPMONITORINFO)PTR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(RegisterDeviceNotificationW) {
    (void)c;
    (void)a;
    wr32(FS_BASE + TEB_LAST_ERROR, ERROR_SERVICE_NOT_ACTIVE);
    return 0u;
}
SHIM(UnregisterDeviceNotification) {
    (void)c;
    return a[0] != 0u ? 1u : 0u;
}

SHIM(LoadIconW) {
    HMODULE hm = a[0] != 0u ? res_module(a[0]) : NULL;
    HICON hi = LoadIconW(hm, RES_STR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)hi;
}
SHIM(LoadCursorW) {
    HMODULE hm = a[0] != 0u ? res_module(a[0]) : NULL;
    HCURSOR hc = LoadCursorW(hm, RES_STR(a[1]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)hc;
}
SHIM(LoadCursorFromFileA) {
    HCURSOR hc = LoadCursorFromFileA((LPCSTR)PTR(a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)hc;
}
SHIM(LoadImageA) {
    HINSTANCE hi = a[0] != 0u ? res_module(a[0]) : NULL;
    LPCSTR name = a[1] < 0x10000u ? (LPCSTR)(uintptr_t)a[1] : (LPCSTR)PTR(a[1]);
    HANDLE h = LoadImageA(hi, name, a[2], (int)(int32_t)a[3], (int)(int32_t)a[4], a[5]);
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)h;
}
SHIM(SetCursor) { (void)c; return (uint32_t)(uintptr_t)SetCursor(H32(HCURSOR, a[0])); }
SHIM(ShowCursor) { (void)c; return (uint32_t)ShowCursor((BOOL)a[0]); }
SHIM(DestroyCursor) {
    BOOL ok = DestroyCursor(H32(HCURSOR, a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(GetCursorPos) {
    if (inp_active(&g_inp) && g_main_hwnd != NULL && a[0] != 0u) {
        POINT pt = {g_inp.x, g_inp.y}; /* the scripted mouse, in the client area */
        ClientToScreen(g_main_hwnd, &pt);
        wr32(a[0] + 0u, (uint32_t)pt.x);
        wr32(a[0] + 4u, (uint32_t)pt.y);
        return 1u;
    }
    {
        BOOL ok = GetCursorPos((LPPOINT)PTR(a[0]));
        (void)c; LAST_ERROR(); return (uint32_t)ok;
    }
}
SHIM(SetCursorPos) { (void)c; (void)a; return 1u; /* do not hijack host pointer */ }
SHIM(GetAsyncKeyState) {
    uint32_t r = (uint32_t)(uint16_t)GetAsyncKeyState((int)(int32_t)a[0]);
    (void)c;
    if (inp_active(&g_inp)) {
        EnterCriticalSection(&g_win_lock);
        if (inp_vk_down(&g_inp, (int)(int32_t)a[0])) r |= 0x8000u; /* a key or button the script holds */
        LeaveCriticalSection(&g_win_lock);
    }
    return r;
}
SHIM(GetKeyboardLayout) { (void)c; return (uint32_t)(uintptr_t)GetKeyboardLayout(a[0]); }
SHIM(GetKeyboardState) {
    BOOL ok = GetKeyboardState((PBYTE)PTR(a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(SetKeyboardState) {
    BOOL ok = SetKeyboardState((LPBYTE)PTR(a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(TrackMouseEvent) {
    TRACKMOUSEEVENT tme;
    BOOL ok;
    (void)c;
    if (a[0] == 0u) return 0u;
    tme.cbSize = sizeof tme;
    tme.dwFlags = rd32(a[0] + 4u);
    tme.hwndTrack = H32(HWND, rd32(a[0] + 8u));
    tme.dwHoverTime = rd32(a[0] + 12u);
    ok = TrackMouseEvent(&tme);
    LAST_ERROR();
    return (uint32_t)ok;
}

/* ---- GDI32 ---- */

SHIM(GetStockObject) { (void)c; return (uint32_t)(uintptr_t)GetStockObject((int)(int32_t)a[0]); }
SHIM(DeleteObject) { (void)c; return (uint32_t)DeleteObject(H32(HGDIOBJ, a[0])); }
SHIM(SelectObject) { (void)c; return (uint32_t)(uintptr_t)SelectObject(H32(HDC, a[0]), H32(HGDIOBJ, a[1])); }
SHIM(CreateCompatibleDC) { (void)c; return (uint32_t)(uintptr_t)CreateCompatibleDC(H32(HDC, a[0])); }
SHIM(CreateDCW) {
    (void)c;
    return (uint32_t)(uintptr_t)CreateDCW(PTR(a[0]), PTR(a[1]), PTR(a[2]), PTR(a[3]));
}
SHIM(DeleteDC) { (void)c; return (uint32_t)DeleteDC(H32(HDC, a[0])); }
SHIM(CreateFontW) {
    HFONT f = CreateFontW(
        (int)(int32_t)a[0], (int)(int32_t)a[1], (int)(int32_t)a[2], (int)(int32_t)a[3],
        (int)(int32_t)a[4], a[5], a[6], a[7], a[8], a[9], a[10], a[11], a[12], PTR(a[13]));
    (void)c; LAST_ERROR(); return (uint32_t)(uintptr_t)f;
}
SHIM(SetBkMode) { (void)c; return (uint32_t)SetBkMode(H32(HDC, a[0]), (int)(int32_t)a[1]); }
SHIM(SetTextColor) { (void)c; return (uint32_t)SetTextColor(H32(HDC, a[0]), (COLORREF)a[1]); }
SHIM(GetTextExtentPoint32W) {
    BOOL ok = GetTextExtentPoint32W(H32(HDC, a[0]), PTR(a[1]), (int)(int32_t)a[2], (LPSIZE)PTR(a[3]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(BitBlt) {
    BOOL ok = BitBlt(H32(HDC, a[0]), (int)(int32_t)a[1], (int)(int32_t)a[2],
                     (int)(int32_t)a[3], (int)(int32_t)a[4],
                     H32(HDC, a[5]), (int)(int32_t)a[6], (int)(int32_t)a[7], a[8]);
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}
SHIM(AddFontMemResourceEx) {
    DWORD nfonts = 0u;
    HANDLE h = AddFontMemResourceEx(PTR(a[0]), a[1], PTR(a[2]), &nfonts);
    (void)c; LAST_ERROR();
    if (a[3] != 0u) wr32(a[3], (uint32_t)nfonts);
    return (uint32_t)(uintptr_t)h;
}
SHIM(RemoveFontMemResourceEx) {
    BOOL ok = RemoveFontMemResourceEx(H(a[0]));
    (void)c; LAST_ERROR(); return (uint32_t)ok;
}

/* ---- Setupapi.dll & remaining WINMM.dll audio mixer queries ---- */
SHIM(SetupDiGetClassDevsW) {
    (void)c; (void)a;
    wr32(FS_BASE + TEB_LAST_ERROR, ERROR_NO_MORE_ITEMS);
    return 0xffffffffu; /* INVALID_HANDLE_VALUE */
}
SHIM(ret_mmsys_baddev) {
    (void)c; (void)a;
    return 2u; /* MMSYSERR_BADDEVICEID */
}
SHIM(ret_nt_unsuccessful) {
    (void)c; (void)a;
    return 0xc0000001u; /* STATUS_UNSUCCESSFUL */
}

/* ---- shims: ADVAPI32 (registry, read side + sandboxed no-op writes) -------------------------- */

#define HK(x) ((HKEY)(intptr_t)(int32_t)(x))
#define FAKE_REG_KEY 0x70f00001u
SHIM(RegOpenKeyExW) {
    HKEY key = NULL;
    LSTATUS r = RegOpenKeyExW(HK(a[0]), PTR(a[1]), a[2], KEY_READ, &key);
    if (a[4] != 0u) wr32(a[4], (uint32_t)(uintptr_t)key);
    return (uint32_t)r;
}
SHIM(RegOpenKeyExA) {
    HKEY key = NULL;
    LSTATUS r = RegOpenKeyExA(HK(a[0]), PTR(a[1]), a[2], KEY_READ, &key);
    if (a[4] != 0u) wr32(a[4], (uint32_t)(uintptr_t)key);
    return (uint32_t)r;
}
SHIM(RegOpenKeyA) {
    HKEY key = NULL;
    LSTATUS r = RegOpenKeyExA(HK(a[0]), PTR(a[1]), 0u, KEY_READ, &key);
    if (a[2] != 0u) wr32(a[2], (uint32_t)(uintptr_t)key);
    return (uint32_t)r;
}
SHIM(RegCreateKeyExW) {
    HKEY key = NULL;
    LSTATUS r = RegOpenKeyExW(HK(a[0]), PTR(a[1]), 0u, KEY_READ, &key);
    if (r == ERROR_SUCCESS) {
        if (a[7] != 0u) wr32(a[7], (uint32_t)(uintptr_t)key);
        if (a[8] != 0u) wr32(a[8], REG_OPENED_EXISTING_KEY);
        return ERROR_SUCCESS;
    }
    if (a[7] != 0u) wr32(a[7], FAKE_REG_KEY);
    if (a[8] != 0u) wr32(a[8], REG_CREATED_NEW_KEY);
    return ERROR_SUCCESS;
}
SHIM(RegQueryValueExW) {
    if (a[0] == FAKE_REG_KEY) return ERROR_FILE_NOT_FOUND;
    return (uint32_t)RegQueryValueExW(HK(a[0]), PTR(a[1]), NULL, PTR(a[3]), PTR(a[4]), PTR(a[5]));
}
SHIM(RegQueryValueExA) {
    if (a[0] == FAKE_REG_KEY) return ERROR_FILE_NOT_FOUND;
    return (uint32_t)RegQueryValueExA(HK(a[0]), PTR(a[1]), NULL, PTR(a[3]), PTR(a[4]), PTR(a[5]));
}
SHIM(RegSetValueExW) { (void)c; (void)a; return ERROR_SUCCESS; }
SHIM(RegSetValueExA) { (void)c; (void)a; return ERROR_SUCCESS; }
SHIM(RegDeleteValueA) { (void)c; (void)a; return ERROR_SUCCESS; }
SHIM(RegCloseKey) {
    if (a[0] == FAKE_REG_KEY) return ERROR_SUCCESS;
    return (uint32_t)RegCloseKey(HK(a[0]));
}

SHIM(BinkGetError) {
    static uint32_t g_bink_err = 0u;
    (void)c;
    (void)a;
    if (g_bink_err == 0u) {
        uint32_t p = gdup("Bink video disabled", 20u);
        if (_InterlockedCompareExchange((volatile long *)&g_bink_err, (long)p, 0) != 0) {
            gfree(p);
        }
    }
    return g_bink_err;
}

#define S(name, nargs) {NULL, #name, nargs, sh_##name, 0u}
#define SF(name, nargs) {NULL, #name, nargs, sh_##name, SH_FREE}
#define SD(dll, name, nargs) {dll, #name, nargs, sh_##name, 0u}
#define SDF(dll, name, nargs) {dll, #name, nargs, sh_##name, SH_FREE}

#include "shim_modules.h" /* Direct3D 11, DirectSound 8, OpenSSL */

static const shim g_shims[] = {
    SF(GetLastError, 0), SF(SetLastError, 1), SF(GetSystemTimeAsFileTime, 1), SF(GetCurrentProcessId, 0),
    SF(GetCurrentThreadId, 0), SF(GetCurrentProcess, 0), SF(GetCurrentThread, 0), SF(GetTickCount, 0),
    SF(QueryPerformanceCounter, 1), SF(QueryPerformanceFrequency, 1), SF(GetVersion, 0), SF(GetVersionExA, 1),
    SF(GetVersionExW, 1), SF(IsProcessorFeaturePresent, 1), SF(IsDebuggerPresent, 0), SF(Sleep, 1), SF(SleepEx, 2),
    SF(SwitchToThread, 0), SF(EncodePointer, 1), SF(DecodePointer, 1), S(SetUnhandledExceptionFilter, 1),
    SF(OutputDebugStringA, 1), SF(OutputDebugStringW, 1), SF(ExitProcess, 1), SF(TerminateProcess, 2),
    SF(RaiseException, 4), SF(RtlUnwind, 4),
    SF(GetProcessHeap, 0), SF(GetProcessHeaps, 2), SF(HeapCreate, 3), SF(HeapDestroy, 1), SF(HeapSetInformation, 4),
    SF(HeapValidate, 3), SF(HeapAlloc, 3), SF(HeapFree, 3), SF(HeapSize, 3), SF(HeapReAlloc, 4), SF(VirtualAlloc, 4),
    SF(VirtualFree, 3), S(VirtualQuery, 3), SF(VirtualProtect, 4), SF(TlsAlloc, 0), SF(TlsFree, 1), SF(TlsGetValue, 1),
    SF(TlsSetValue, 2), SF(FlsAlloc, 1), {NULL, "FlsFree", 1, sh_TlsFree, SH_FREE},
    {NULL, "FlsGetValue", 1, sh_TlsGetValue, SH_FREE}, SF(FlsSetValue, 2),
    SF(InitializeCriticalSection, 1), SF(InitializeCriticalSectionAndSpinCount, 2),
    {NULL, "InitializeCriticalSectionEx", 3, sh_InitializeCriticalSectionAndSpinCount, SH_FREE},
    SF(EnterCriticalSection, 1), SF(LeaveCriticalSection, 1), SF(TryEnterCriticalSection, 1), SF(DeleteCriticalSection, 1),
    SF(InterlockedIncrement, 1), SF(InterlockedDecrement, 1), SF(InterlockedExchange, 2),
    SF(InterlockedExchangeAdd, 2), SF(InterlockedCompareExchange, 3), SF(GetStartupInfoA, 1),
    SF(InitializeConditionVariable, 1), SF(WakeConditionVariable, 1),
    {NULL, "WakeAllConditionVariable", 1, sh_WakeConditionVariable, SH_FREE},
    SF(SleepConditionVariableCS, 3), {NULL, "InitializeSRWLock", 1, sh_InitializeConditionVariable, SH_FREE},
    {NULL, "AcquireSRWLockExclusive", 1, sh_AcquireSRWLock, SH_FREE},
    {NULL, "ReleaseSRWLockExclusive", 1, sh_ReleaseSRWLock, SH_FREE}, SF(TryAcquireSRWLockExclusive, 1),
    SF(SleepConditionVariableSRW, 4), SF(InitializeSListHead, 1), SF(InterlockedPushEntrySList, 2), SF(InterlockedPopEntrySList, 1),
    SF(InterlockedFlushSList, 1), SF(QueryDepthSList, 1),
    {NULL, "GetStartupInfoW", 1, sh_GetStartupInfoA, SH_FREE}, SF(GetStdHandle, 1), SF(GetFileType, 1), SF(SetHandleCount, 1),
    SF(GetCommandLineA, 0), SF(GetCommandLineW, 0), SF(GetEnvironmentStringsW, 0), SF(FreeEnvironmentStringsW, 1),
    SF(GetACP, 0), SF(GetOEMCP, 0), SF(IsValidCodePage, 1), SF(GetCPInfo, 2), SF(GetUserDefaultLCID, 0), SF(IsValidLocale, 2),
    SF(WideCharToMultiByte, 8), SF(MultiByteToWideChar, 6), SF(GetStringTypeW, 4), SF(LCMapStringW, 6), SF(GetLocaleInfoW, 4),
    SF(LCMapStringEx, 9), SF(CompareStringEx, 9), SF(CompareStringW, 6), SF(GetLocaleInfoEx, 4), SF(GetLocaleInfoA, 4),
    SF(GetUserDefaultLocaleName, 2), SF(IsValidLocaleName, 1), SF(LCIDToLocaleName, 4), SF(LocaleNameToLCID, 2),
    SF(AreFileApisANSI, 0), SF(GetSystemTimePreciseAsFileTime, 1), SF(GetTickCount64, 0),
    S(RegOpenKeyExW, 5), S(RegOpenKeyExA, 5), S(RegOpenKeyA, 3), S(RegCreateKeyExW, 9),
    S(RegQueryValueExW, 6), S(RegQueryValueExA, 6), S(RegSetValueExW, 6), S(RegSetValueExA, 6),
    S(RegDeleteValueA, 2), S(RegCloseKey, 1),
    SF(GetSystemInfo, 1), {NULL, "GetNativeSystemInfo", 1, sh_GetSystemInfo, SH_FREE}, SF(IsWow64Process, 2), S(GlobalMemoryStatusEx, 1),
    SF(GetProcessAffinityMask, 3), SF(GetLocalTime, 1), SF(GetSystemTime, 1), SF(timeGetTime, 0),
    SF(GetEnvironmentVariableA, 3), SF(GetEnvironmentVariableW, 3), S(GetCurrentDirectoryA, 2), S(GetCurrentDirectoryW, 2),
    S(SetCurrentDirectoryA, 1), S(SetCurrentDirectoryW, 1), S(SetEnvironmentVariableW, 2),
    SF(ExpandEnvironmentStringsA, 3), SF(ExpandEnvironmentStringsW, 3), SF(GetSystemDirectoryW, 2),
    SF(GetSystemWindowsDirectoryW, 2), SF(GetDriveTypeW, 1), SF(GetTimeZoneInformation, 1),
    SF(SystemTimeToTzSpecificLocalTime, 3), SF(GetComputerNameA, 2), SF(GetSystemPowerStatus, 1),
    SF(lstrcmpW, 2), SF(lstrlenA, 1), SF(VerifyVersionInfoW, 4), SF(VerSetConditionMask, 4), SF(FormatMessageA, 7),
    SF(LocalAlloc, 2), SF(LocalFree, 1), SF(GlobalAlloc, 2), SF(GlobalLock, 1), SF(GlobalUnlock, 1),
    SF(timeBeginPeriod, 1), SF(timeEndPeriod, 1),
    SF(GetFileVersionInfoSizeW, 2), SF(GetFileVersionInfoW, 4), SF(VerQueryValueW, 4),
    SF(UuidToStringA, 2), SF(UuidFromStringA, 2), SF(RpcStringFreeA, 1),
    S(CloseHandle, 1), S(DuplicateHandle, 7), S(CreateFileMappingA, 6), S(CreateFileMappingW, 6),
    S(MapViewOfFile, 5), S(MapViewOfFileEx, 6), S(UnmapViewOfFile, 1),
    SF(CreateEventA, 4), SF(CreateEventW, 4), SF(SetEvent, 1), SF(ResetEvent, 1), SF(CreateMutexA, 3),
    SF(CreateMutexW, 3), SF(ReleaseMutex, 1), SF(CreateSemaphoreA, 4), SF(CreateSemaphoreW, 4), SF(ReleaseSemaphore, 3),
    SF(WaitForSingleObject, 2), SF(WaitForSingleObjectEx, 3), SF(WaitForMultipleObjects, 4), SF(WaitForMultipleObjectsEx, 5),
    SF(CreateThread, 6), SF(ExitThread, 1), SF(FreeLibraryAndExitThread, 2), SF(ResumeThread, 1),
    SF(SetThreadPriority, 2), SF(SetThreadAffinityMask, 2), SF(GetExitCodeThread, 2),
    S(SHGetFolderPathW, 5), S(SHCreateDirectoryExW, 3), S(PathAppendW, 2),
    S(SteamAPI_RegisterCallback, 0), S(SteamAPI_UnregisterCallback, 0),
    SF(SteamAPI_Init, 0), SF(SteamAPI_Shutdown, 0), SF(SteamAPI_RunCallbacks, 0),
    SF(SteamAPI_GetHSteamPipe, 0), SF(SteamAPI_GetHSteamUser, 0),
    SF(SteamInternal_CreateInterface, 0), SF(SteamInternal_ContextInit, 0),
    SF(SteamAPI_RegisterCallResult, 0), SF(SteamAPI_UnregisterCallResult, 0),
    SF(SteamGameServer_Shutdown, 0), SF(SteamGameServer_RunCallbacks, 0),
    SF(SteamGameServer_GetHSteamPipe, 0), SF(SteamGameServer_GetHSteamUser, 0),
    SF(SteamInternal_GameServer_Init, 0),
    {"WS2_32.dll", "#115", 2, sh_WSAStartup, SH_FREE}, {"WS2_32.dll", "#116", 0, sh_WSACleanup, SH_FREE},
    {"WS2_32.dll", "#111", 0, sh_WSAGetLastError, SH_FREE}, {"WS2_32.dll", "#112", 1, sh_WSASetLastError, SH_FREE},
    {"WS2_32.dll", "getaddrinfo", 4, sh_getaddrinfo, SH_FREE}, {"WS2_32.dll", "freeaddrinfo", 1, sh_freeaddrinfo, SH_FREE},
    {"WS2_32.dll", "#52", 1, sh_gethostbyname, SH_FREE}, {"WS2_32.dll", "#57", 2, sh_gethostname, SH_FREE},
    {"WS2_32.dll", "#8", 1, sh_htonl, SH_FREE}, {"WS2_32.dll", "#14", 1, sh_htonl, SH_FREE},
    {"WS2_32.dll", "#9", 1, sh_htons, SH_FREE}, {"WS2_32.dll", "#15", 1, sh_htons, SH_FREE},
    {"WS2_32.dll", "#11", 1, sh_inet_addr, SH_FREE}, {"WS2_32.dll", "#23", 3, sh_socket, SH_FREE},
    {"WS2_32.dll", "#1", 3, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#2", 3, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#3", 1, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#4", 3, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#5", 3, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#6", 3, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#7", 5, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#10", 3, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#13", 2, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#16", 4, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#17", 6, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#18", 5, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#19", 4, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#20", 6, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#21", 5, sh_wsa_enotsock, SH_FREE}, {"WS2_32.dll", "#22", 2, sh_wsa_enotsock, SH_FREE},
    {"WS2_32.dll", "#151", 2, sh_ret0, SH_FREE},
    S(CoInitialize, 1), S(CoInitializeEx, 2), S(CoUninitialize, 0), S(CoCreateInstance, 5),
    SF(CoCreateGuid, 1), SF(CoTaskMemAlloc, 1), SF(CoTaskMemFree, 1),
    {"oleaut32.dll", "#2", 1, sh_SysAllocString, SH_FREE},
    {"oleaut32.dll", "#4", 2, sh_SysAllocStringLen, SH_FREE},
    {"oleaut32.dll", "#6", 1, sh_SysFreeString, SH_FREE},
    {"oleaut32.dll", "#7", 1, sh_SysStringLen, SH_FREE},
    {"com", "IGameExplorer#0", 3, sh_com_QueryInterface, 0u}, {"com", "IGameExplorer#1", 1, sh_com_AddRef, 0u},
    {"com", "IGameExplorer#2", 1, sh_com_Release, 0u}, {"com", "IGameExplorer#3", 5, sh_IGameExplorer_change, 0u},
    {"com", "IGameExplorer#4", 5, sh_IGameExplorer_change, 0u}, {"com", "IGameExplorer#5", 5, sh_IGameExplorer_change, 0u},
    {"com", "IGameExplorer#6", 3, sh_IGameExplorer_VerifyAccess, 0u},
    S(CreateFileA, 7), S(CreateFileW, 7), SF(ReadFile, 5), SF(WriteFile, 5), SF(GetFileSize, 2), SF(GetFileSizeEx, 2),
    SF(SetFilePointer, 4), SF(SetFilePointerEx, 5), SF(GetFileAttributesA, 1), SF(GetFileAttributesW, 1),
    SF(GetFileAttributesExA, 3), SF(GetFileAttributesExW, 3), SF(FileTimeToSystemTime, 2), SF(SystemTimeToFileTime, 2),
    SF(FileTimeToLocalFileTime, 2), SF(GetFullPathNameA, 4), SF(GetFullPathNameW, 4), S(FindFirstFileA, 2),
    S(FindFirstFileW, 2), S(FindFirstFileExW, 6), S(FindNextFileA, 2), S(FindNextFileW, 2), S(FindClose, 1),
    SF(GetFileInformationByHandle, 2), SF(SetEndOfFile, 1), SF(FlushFileBuffers, 1),
    S(CreateDirectoryW, 2), S(DeleteFileW, 1), S(MoveFileExW, 3), S(SetFileAttributesW, 2),
    S(GetTempPathW, 2), S(GetTempFileNameW, 4),
    S(GetModuleHandleA, 1), S(GetModuleHandleW, 1), S(GetModuleHandleExA, 3), S(GetModuleHandleExW, 3),
    S(LoadLibraryA, 1), S(LoadLibraryW, 1), S(LoadLibraryExA, 3), S(LoadLibraryExW, 3), S(FreeLibrary, 1),
    S(GetProcAddress, 2), S(GetModuleFileNameA, 3), S(GetModuleFileNameW, 3),
    S(LoadStringW, 4), S(FindResourceW, 3), S(SizeofResource, 2), S(LoadResource, 2), S(LockResource, 1),
    S(SystemParametersInfoW, 4), SF(MessageBoxW, 4), SF(MessageBoxA, 4),
    SF(PeekMessageW, 5), SF(PeekMessageA, 5),
    SF(RegisterClassW, 1), SF(RegisterClassExW, 1), SF(UnregisterClassW, 2), SF(CreateWindowExW, 12), SF(DestroyWindow, 1),
    SF(DefWindowProcW, 4), SF(CallWindowProcW, 5), SF(ShowWindow, 2), SF(UpdateWindow, 1), SF(MoveWindow, 6),
    SF(SetWindowPos, 7), SF(GetWindowRect, 2), SF(GetClientRect, 2), SF(AdjustWindowRect, 3),
    SF(GetWindowPlacement, 2), SF(SetWindowPlacement, 2), SF(GetWindowInfo, 2),
    SF(IsWindow, 1), SF(IsWindowVisible, 1), SF(IsIconic, 1), SF(GetDesktopWindow, 0), SF(GetActiveWindow, 0),
    SF(GetForegroundWindow, 0), SF(GetFocus, 0), SF(SetFocus, 1), SF(BringWindowToTop, 1),
    SF(GetWindowThreadProcessId, 2), SF(GetWindowTextW, 3), SF(GetWindowTextLengthW, 1),
    SF(InvalidateRect, 3), SF(GetDC, 1), SF(ReleaseDC, 2), SF(ScreenToClient, 2), SF(GetMenu, 1), SF(SetMenu, 2), SF(DestroyMenu, 1),
    SF(GetWindowLongW, 2), SF(SetWindowLongW, 3), SF(BeginPaint, 2), SF(EndPaint, 2),
    SF(GetMessageW, 4), SF(TranslateMessage, 1), SF(DispatchMessageW, 1), SF(SendMessageW, 4), SF(PostQuitMessage, 1),
    SF(GetMessageExtraInfo, 0), SF(SetTimer, 4), SF(KillTimer, 2),
    SF(EnumDisplayDevicesW, 4), SF(EnumDisplaySettingsW, 3), SF(ChangeDisplaySettingsW, 2), SF(GetSystemMetrics, 1),
    SF(MonitorFromPoint, 3), SF(MonitorFromRect, 2), SF(GetMonitorInfoW, 2),
    SF(RegisterDeviceNotificationW, 3), SF(UnregisterDeviceNotification, 1),
    S(LoadIconW, 2), S(LoadCursorW, 2), SF(LoadCursorFromFileA, 1), S(LoadImageA, 6),
    SF(SetCursor, 1), SF(ShowCursor, 1), SF(DestroyCursor, 1),
    SF(GetCursorPos, 1), SF(SetCursorPos, 2), SF(GetAsyncKeyState, 1), SF(GetKeyboardLayout, 1),
    SF(GetKeyboardState, 1), SF(SetKeyboardState, 1), SF(TrackMouseEvent, 1),
    SF(GetStockObject, 1), SF(DeleteObject, 1), SF(SelectObject, 2), SF(CreateCompatibleDC, 1), SF(CreateDCW, 4),
    SF(DeleteDC, 1), SF(CreateFontW, 14), SF(SetBkMode, 2), SF(SetTextColor, 2), SF(GetTextExtentPoint32W, 4),
    SF(BitBlt, 9), SF(AddFontMemResourceEx, 4), SF(RemoveFontMemResourceEx, 1),
    {"setupapi.dll", "SetupDiGetClassDevsW", 4, sh_SetupDiGetClassDevsW, SH_FREE},
    {"setupapi.dll", "SetupDiEnumDeviceInterfaces", 5, sh_ret0, SH_FREE},
    {"setupapi.dll", "SetupDiGetDeviceInterfaceDetailW", 6, sh_ret0, SH_FREE},
    {"setupapi.dll", "SetupDiDestroyDeviceInfoList", 1, sh_ret1, SH_FREE},
    {"setupapi.dll", "SetupDiGetDeviceRegistryPropertyW", 7, sh_ret0, SH_FREE},
    {"gdi32.dll", "D3DKMTOpenAdapterFromHdc", 1, sh_ret_nt_unsuccessful, SH_FREE},
    {"gdi32.dll", "D3DKMTEscape", 1, sh_ret_nt_unsuccessful, SH_FREE},
    {NULL, "waveInGetNumDevs", 0, sh_ret0, SH_FREE},
    {NULL, "mixerGetDevCapsW", 3, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerOpen", 5, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerClose", 1, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerGetLineInfoW", 3, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerGetLineControlsW", 3, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerGetControlDetailsW", 3, sh_ret_mmsys_baddev, SH_FREE},
    {NULL, "mixerSetControlDetails", 3, sh_ret_mmsys_baddev, SH_FREE},
    {"d3d9.dll", "Direct3DCreate9Ex", 2, sh_Direct3DCreate9Ex, SH_FREE},
    {"d3d9.dll", "Direct3DCreate9", 1, sh_Direct3DCreate9, 0u},
    {"com", "IDirect3D9#0", 3, sh_com_QueryInterface, 0u}, {"com", "IDirect3D9#1", 1, sh_com_AddRef, 0u},
    {"com", "IDirect3D9#2", 1, sh_com_Release, 0u}, {"com", "IDirect3D9#3", 2, sh_IDirect3D9_RegisterSoftwareDevice, 0u},
    {"com", "IDirect3D9#4", 1, sh_IDirect3D9_GetAdapterCount, 0u},
    {"com", "IDirect3D9#5", 4, sh_IDirect3D9_GetAdapterIdentifier, 0u},
    {"com", "IDirect3D9#6", 3, sh_IDirect3D9_GetAdapterModeCount, 0u},
    {"com", "IDirect3D9#7", 5, sh_IDirect3D9_EnumAdapterModes, 0u},
    {"com", "IDirect3D9#8", 3, sh_IDirect3D9_GetAdapterDisplayMode, 0u},
    {"com", "IDirect3D9#9", 6, sh_IDirect3D9_CheckDeviceType, 0u},
    {"com", "IDirect3D9#10", 7, sh_IDirect3D9_CheckDeviceFormat, 0u},
    {"com", "IDirect3D9#11", 7, sh_IDirect3D9_CheckDeviceMultiSampleType, 0u},
    {"com", "IDirect3D9#12", 6, sh_IDirect3D9_CheckDepthStencilMatch, 0u},
    {"com", "IDirect3D9#13", 5, sh_IDirect3D9_CheckDeviceFormatConversion, 0u},
    {"com", "IDirect3D9#14", 4, sh_IDirect3D9_GetDeviceCaps, 0u},
    {"com", "IDirect3D9#15", 2, sh_IDirect3D9_GetAdapterMonitor, 0u},
    {"DINPUT8.dll", "DirectInput8Create", 5, sh_DirectInput8Create, 0u},
    {"com", "IDirectInput8W#0", 3, sh_com_QueryInterface, 0u}, {"com", "IDirectInput8W#1", 1, sh_com_AddRef, 0u},
    {"com", "IDirectInput8W#2", 1, sh_com_Release, 0u},
    {"com", "IDirectInput8W#3", 4, sh_IDirectInput8W_CreateDevice, 0u},
    {"com", "IDirectInput8W#4", 5, sh_IDirectInput8W_EnumDevices, 0u},
    {"com", "IDirectInputDevice8W#0", 3, sh_com_QueryInterface, 0u},
    {"com", "IDirectInputDevice8W#1", 1, sh_com_AddRef, 0u},
    {"com", "IDirectInputDevice8W#2", 1, sh_com_Release, 0u},
    {"com", "IDirectInputDevice8W#5", 3, sh_IDirectInputDevice8W_GetProperty, 0u},
    {"com", "IDirectInputDevice8W#6", 3, sh_IDirectInputDevice8W_SetProperty, 0u},
    {"com", "IDirectInputDevice8W#7", 1, sh_IDirectInputDevice8W_Acquire, 0u},
    {"com", "IDirectInputDevice8W#8", 1, sh_IDirectInputDevice8W_Unacquire, 0u},
    {"com", "IDirectInputDevice8W#9", 3, sh_IDirectInputDevice8W_GetDeviceState, 0u},
    {"com", "IDirectInputDevice8W#10", 5, sh_IDirectInputDevice8W_GetDeviceData, 0u},
    {"com", "IDirectInputDevice8W#11", 2, sh_IDirectInputDevice8W_SetDataFormat, 0u},
    {"com", "IDirectInputDevice8W#13", 3, sh_IDirectInputDevice8W_SetCooperativeLevel, 0u},
    {"com", "IDirectInputDevice8W#25", 1, sh_IDirectInputDevice8W_Poll, 0u},
    {"d3d9.dll", "D3DPERF_BeginEvent", 2, sh_ret0, SH_FREE}, {"d3d9.dll", "D3DPERF_EndEvent", 0, sh_ret0, SH_FREE},
    {"d3d9.dll", "D3DPERF_SetMarker", 2, sh_ret0, SH_FREE}, {"d3d9.dll", "D3DPERF_GetStatus", 0, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkOpen@8", 2, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkGetFrameBuffersInfo@8", 2, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkRegisterFrameBuffers@8", 2, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkDoFrame@4", 1, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkNextFrame@4", 1, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkWait@4", 1, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkClose@4", 1, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkGoto@12", 3, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkStartAsyncThread@8", 2, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkWaitStopAsyncThread@4", 1, sh_ret0, SH_FREE},
    {"binkw32.dll", "_BinkGetError@0", 0, sh_BinkGetError, SH_FREE},
    SF(AppPolicyGetThreadInitializationType, 2), SF(AppPolicyGetProcessTerminationMethod, 2),
    SF(AppPolicyGetWindowingModel, 2), SF(AppPolicyGetShowDeveloperDiagnostic, 2),
    LIVE_SHIM_MODULE_ROWS
};

static const shim *find_shim(const char *dll, const char *name) {
    size_t i;
    for (i = 0u; i < sizeof g_shims / sizeof g_shims[0]; ++i) {
        if ((g_shims[i].dll == NULL || (dll != NULL && _stricmp(g_shims[i].dll, dll) == 0))
            && strcmp(g_shims[i].name, name) == 0) {
            return &g_shims[i];
        }
    }
    return NULL;
}

static void capture_swapchain_bmp(uint32_t guest_sc, const char *path, uint64_t frame) {
    IDXGISwapChain *sc = (IDXGISwapChain *)d3d11_bridge_host_object(guest_sc);
    ID3D11Texture2D *bb = NULL, *resolved = NULL, *staging = NULL, *src = NULL;
    ID3D11Device *dev = NULL;
    ID3D11DeviceContext *ctx = NULL;
    D3D11_TEXTURE2D_DESC desc, sdesc;
    D3D11_MAPPED_SUBRESOURCE mapped;
    HRESULT hr;
    FILE *f;
    uint32_t stride, pad, w, h, y, x;
    uint8_t *row;
    int is_bgr, is_1010102;
    BITMAPFILEHEADER bfh;
    BITMAPINFOHEADER bih;

    if (sc == NULL) {
        printf("WARNING: screenshot: guest swapchain %08x not found\n", guest_sc);
        return;
    }
    hr = IDXGISwapChain_GetBuffer(sc, 0u, &IID_ID3D11Texture2D, (void **)&bb);
    if (FAILED(hr) || bb == NULL) {
        printf("WARNING: screenshot: GetBuffer failed (0x%08x)\n", (unsigned)hr);
        return;
    }
    ID3D11Texture2D_GetDevice(bb, &dev);
    ID3D11Device_GetImmediateContext(dev, &ctx);
    ID3D11Texture2D_GetDesc(bb, &desc);
    src = bb;
    if (desc.SampleDesc.Count > 1u) {
        sdesc = desc;
        sdesc.SampleDesc.Count = 1u;
        sdesc.SampleDesc.Quality = 0u;
        sdesc.Usage = D3D11_USAGE_DEFAULT;
        sdesc.BindFlags = 0u;
        sdesc.CPUAccessFlags = 0u;
        sdesc.MiscFlags = 0u;
        hr = ID3D11Device_CreateTexture2D(dev, &sdesc, NULL, &resolved);
        if (FAILED(hr) || resolved == NULL) {
            printf("WARNING: screenshot: resolve texture failed (0x%08x)\n", (unsigned)hr);
            goto cleanup;
        }
        ID3D11DeviceContext_ResolveSubresource(ctx, (ID3D11Resource *)resolved, 0u, (ID3D11Resource *)bb, 0u, desc.Format);
        src = resolved;
    }
    sdesc = desc;
    sdesc.SampleDesc.Count = 1u;
    sdesc.SampleDesc.Quality = 0u;
    sdesc.Usage = D3D11_USAGE_STAGING;
    sdesc.BindFlags = 0u;
    sdesc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    sdesc.MiscFlags = 0u;
    hr = ID3D11Device_CreateTexture2D(dev, &sdesc, NULL, &staging);
    if (FAILED(hr) || staging == NULL) {
        printf("WARNING: screenshot: staging texture failed (0x%08x)\n", (unsigned)hr);
        goto cleanup;
    }
    ID3D11DeviceContext_CopyResource(ctx, (ID3D11Resource *)staging, (ID3D11Resource *)src);
    memset(&mapped, 0, sizeof mapped);
    hr = ID3D11DeviceContext_Map(ctx, (ID3D11Resource *)staging, 0u, D3D11_MAP_READ, 0u, &mapped);
    if (FAILED(hr)) {
        printf("WARNING: screenshot: Map failed (0x%08x)\n", (unsigned)hr);
        goto cleanup;
    }

    w = desc.Width;
    h = desc.Height;
    stride = (w * 3u + 3u) & ~3u;
    pad = stride - w * 3u;
    row = malloc(stride);
    f = row != NULL ? fopen(path, "wb") : NULL;
    if (f == NULL) {
        printf("WARNING: screenshot: cannot open %s\n", path);
        free(row);
        ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)staging, 0u);
        goto cleanup;
    }
    memset(&bfh, 0, sizeof bfh);
    memset(&bih, 0, sizeof bih);
    bfh.bfType = 0x4d42u;
    bfh.bfOffBits = (DWORD)(sizeof bfh + sizeof bih);
    bfh.bfSize = bfh.bfOffBits + stride * h;
    bih.biSize = sizeof bih;
    bih.biWidth = (LONG)w;
    bih.biHeight = (LONG)h;
    bih.biPlanes = 1;
    bih.biBitCount = 24;
    bih.biCompression = BI_RGB;
    bih.biSizeImage = stride * h;
    fwrite(&bfh, sizeof bfh, 1u, f);
    fwrite(&bih, sizeof bih, 1u, f);

    is_bgr = (desc.Format == DXGI_FORMAT_B8G8R8A8_UNORM || desc.Format == DXGI_FORMAT_B8G8R8X8_UNORM
              || desc.Format == DXGI_FORMAT_B8G8R8A8_TYPELESS || desc.Format == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB
              || desc.Format == DXGI_FORMAT_B8G8R8X8_TYPELESS || desc.Format == DXGI_FORMAT_B8G8R8X8_UNORM_SRGB);
    is_1010102 = (desc.Format == DXGI_FORMAT_R10G10B10A2_UNORM);
    for (y = h; y-- > 0u;) {
        const uint8_t *px = (const uint8_t *)mapped.pData + (size_t)y * mapped.RowPitch;
        for (x = 0u; x < w; ++x) {
            uint8_t r, g, b;
            if (is_1010102) {
                uint32_t v;
                memcpy(&v, px + 4u * x, 4u);
                r = (uint8_t)((v & 0x3ffu) >> 2);
                g = (uint8_t)(((v >> 10) & 0x3ffu) >> 2);
                b = (uint8_t)(((v >> 20) & 0x3ffu) >> 2);
            } else if (is_bgr) {
                b = px[4u * x + 0u];
                g = px[4u * x + 1u];
                r = px[4u * x + 2u];
            } else {
                r = px[4u * x + 0u];
                g = px[4u * x + 1u];
                b = px[4u * x + 2u];
            }
            row[3u * x + 0u] = b;
            row[3u * x + 1u] = g;
            row[3u * x + 2u] = r;
        }
        if (pad != 0u) {
            memset(row + 3u * w, 0, pad);
        }
        fwrite(row, 1u, stride, f);
    }
    fclose(f);
    free(row);
    ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)staging, 0u);
    printf("REACHED: saved screenshot %s (%ux%u fmt=%u) at frame %llu\n", path, w, h, (unsigned)desc.Format,
           (unsigned long long)frame);

cleanup:
    if (staging != NULL) ID3D11Texture2D_Release(staging);
    if (resolved != NULL) ID3D11Texture2D_Release(resolved);
    if (ctx != NULL) ID3D11DeviceContext_Release(ctx);
    if (dev != NULL) ID3D11Device_Release(dev);
    if (bb != NULL) ID3D11Texture2D_Release(bb);
}

/* ---- survey ---------------------------------------------------------------------------------
 * A development aid, not execution: with --survey <table of name, stack bytes>
 * an import without a shim returns 0 with the right number of argument bytes
 * removed, and the run goes on so that one run lists the imports the next
 * stretch of code needs. Whatever happens after the first such call did not
 * happen in the real program; the report says so. The table also checks the
 * argument counts of the shims. */

static struct sig {
    char name[96];
    uint32_t bytes;
} *g_sig;
static uint32_t g_nsig, g_survey_hits[256], g_nsurvey;
static uint64_t g_survey_calls;

static int sig_bytes(const import *im) {
    static const char *const cdecl_dlls[] = {"steam_api.dll", "LIBEAY32.dll", "SSLEAY32.dll", "twitchsdk_32_release.dll"};
    const char *at = strrchr(im->name, '@');
    uint32_t i;
    if (at != NULL && at[1] != '\0') {
        return atoi(at + 1); /* decorated stdcall name carries its size */
    }
    for (i = 0u; i < sizeof cdecl_dlls / sizeof cdecl_dlls[0]; ++i) {
        if (_stricmp(im->dll, cdecl_dlls[i]) == 0) {
            return 0;
        }
    }
    for (i = 0u; i < g_nsig; ++i) {
        if (strcmp(g_sig[i].name, im->name) == 0) {
            return (int)g_sig[i].bytes;
        }
    }
    return -1;
}

static void load_signatures(const char *path) {
    FILE *f = fopen(path, "r");
    uint32_t cap = 0u;
    size_t i;
    if (f == NULL) {
        die("cannot read the stack-bytes table");
    }
    for (;;) {
        if (g_nsig == cap) {
            cap = cap != 0u ? cap * 2u : 4096u;
            g_sig = realloc(g_sig, cap * sizeof *g_sig);
            if (g_sig == NULL) {
                die("out of memory");
            }
        }
        if (fscanf(f, "%95s %u", g_sig[g_nsig].name, &g_sig[g_nsig].bytes) != 2) {
            break;
        }
        ++g_nsig;
    }
    fclose(f);
    for (i = 0u; i < sizeof g_shims / sizeof g_shims[0]; ++i) {
        import probe = {"", "", NULL, 0, 0u};
        int bytes;
        if (g_shims[i].name[0] == '#' || strchr(g_shims[i].name, '#') != NULL) {
            continue;
        }
        snprintf(probe.dll, sizeof probe.dll, "%s", g_shims[i].dll != NULL ? g_shims[i].dll : "");
        snprintf(probe.name, sizeof probe.name, "%s", g_shims[i].name);
        bytes = sig_bytes(&probe);
        if (bytes >= 0 && (uint32_t)bytes != 4u * g_shims[i].nargs) {
            printf("SHIM ARGUMENT COUNT: %s removes %u bytes, the SDK says %d\n", g_shims[i].name, 4u * g_shims[i].nargs, bytes);
        }
    }
}

/* ---- dispatch ------------------------------------------------------------------------------- */

static uint8_t *g_cov;       /* one byte per instruction of every function, set when executed */
static uint32_t *g_cov_off;  /* first coverage byte of each function */
static uint32_t *g_entered;  /* times control entered each function at any address */
static char g_cov_out[MAX_PATH]; /* --cov-out: report() writes g_cov and g_entered of the functions that ran there */
static volatile LONG64 *g_fn_steps; /* total steps executed per function when --profile-top > 0 */
static uint64_t g_cache[1u << 18]; /* address << 32 | function index: one word, so threads see whole entries */
static void record_end(uint32_t at);

static int find_fn(uint32_t eip) {
    uint32_t slot = (eip ^ (eip >> 14)) & 0x3ffffu, lo = 0u, hi = g_core->n_fns;
    uint64_t cached = g_cache[slot];
    int fn = -1;
    if (eip != 0u && (uint32_t)(cached >> 32) == eip) {
        return (int)(uint32_t)cached;
    }
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2u;
        if (g_core->fns[mid].entry < eip) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    if (lo < g_core->n_fns && g_core->fns[lo].entry == eip) {
        fn = (int)lo;
    } else {
        lo = 0u;
        hi = g_core->n_ranges;
        while (lo < hi) {
            uint32_t mid = lo + (hi - lo) / 2u;
            if (g_core->ranges[mid].hi <= eip) {
                lo = mid + 1u;
            } else {
                hi = mid;
            }
        }
        if (lo < g_core->n_ranges && g_core->ranges[lo].lo <= eip) {
            fn = (int)g_core->ranges[lo].fn;
        }
    }
    g_cache[slot] = (uint64_t)eip << 32 | (uint32_t)fn;
    return fn;
}

static void describe_stop(const lift_ctx *c) {
    if (c->status == LM_S_UNSUPPORTED) {
        stop("untranslated instruction at %08x", c->ta);
    } else if (c->status == LM_S_BUDGET) {
        stop("instruction budget reached at %08x", c->ta);
    } else if (c->status != LM_S_OK) {
        stop("host exception while executing %08x", c->eip);
    } else if (c->tkind == LM_T_FAULT) {
        stop("guest access violation at %08x, address %08x", c->ta, c->tb);
    } else {
        stop("guest exception class %u at %08x", c->tb, c->ta);
    }
}

/* ---- guest faults ------------------------------------------------------------------------------
 * A fault of lifted code ends its trial (LIVE_JMP_STOP with LM_T_FAULT): an access to an unmapped page
 * (live_access_fault), a #GP of a thunk, or an access the guest's page protection forbids, which faults on the
 * host and is taken here (guest_page_fault). With --guest-faults 1 it is raised to the guest as Windows raises it
 * (guest_fault); else it stops the run. The game does not need that to run: every SEH filter in it that takes
 * access violations is the C runtime's probe of a pointer (0x116c223f) or the crash reporter of entry_point
 * (0x100ee1d0), which would take a fault of the port too and hide it, so it is off by default. */

static uintptr_t g_lifted_lo, g_lifted_hi; /* lifted.dll: lifted code, thunks and the runtime they call */
/* The protection fault guest_page_fault took last on this thread: exception code, access (0 read, 1 write) and
 * address. valid is cleared when guest_fault uses it; a fault without it is an access violation of unknown kind. */
static __declspec(thread) struct {
    uint32_t code, rw, addr, valid;
} g_host_fault;

__declspec(noreturn) static void guest_page_fault_landing(lift_ctx *c) {
    c->status = LM_S_OK;
    c->tkind = LM_T_FAULT;
    c->ta = c->eip;
    c->tb = g_host_fault.addr;
    c->steps--;
    /* lift_exit's work, with the guest's x87 state already taken from the host fault (fx_valid). */
    _mm_setcsr(c->host_mxcsr);
    _xrstor64(c->host_fx, 1u);
    c->in_trial = 0u;
    c->bounce_len = 0u;
    longjmp(c->jb, LIVE_JMP_STOP);
}

/* Vectored handler ahead of lift_rt.c's: a host fault of lifted code at a guest page whose guest protection
 * forbids the access becomes a guest fault, as lift_rt.c's handler ends a thunk's #GP (same register and x87
 * state recovery). Any other host fault goes on to lift_rt.c's handler. Not modelled: registers the generated
 * code had not stored when its access faulted. */
static LONG CALLBACK guest_page_fault(EXCEPTION_POINTERS *ep) {
    lift_ctx *c = g_c;
    const EXCEPTION_RECORD *er = ep->ExceptionRecord;
    CONTEXT *hc = ep->ContextRecord;
    const lift_thunk_desc *td = NULL;
    DWORD code = er->ExceptionCode;
    uint32_t i, pn, p, write;
    if (c == NULL || !c->in_trial || er->NumberParameters < 2u
        || (code != EXCEPTION_ACCESS_VIOLATION && code != STATUS_GUARD_PAGE_VIOLATION)
        || er->ExceptionInformation[1] > 0xffffffffu) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    pn = (uint32_t)er->ExceptionInformation[1] >> 12;
    p = g_pprot[pn];
    write = er->ExceptionInformation[0] == 1u;
    if (g_pstate[pn] != PG_COMMITTED
        || (code == STATUS_GUARD_PAGE_VIOLATION ? (p & PAGE_GUARD) == 0u
                                                : (p & PAGE_NOACCESS) == 0u && !(write && !prot_writable(p)))) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    for (i = 0u; i < c->n_thunks; ++i) {
        if (hc->Rip - (DWORD64)(uintptr_t)c->thunks[i].code < c->thunks[i].size) {
            td = &c->thunks[i];
            break;
        }
    }
    if (td == NULL && (hc->Rip < g_lifted_lo || hc->Rip >= g_lifted_hi)) {
        return EXCEPTION_CONTINUE_SEARCH; /* the runner's own access, in a shim */
    }
    if (code == STATUS_GUARD_PAGE_VIOLATION) {
        g_pprot[pn] = (uint16_t)(p & ~PAGE_GUARD); /* the host page has lost its guard too */
    }
    g_host_fault.code = code;
    g_host_fault.rw = write;
    g_host_fault.addr = (uint32_t)er->ExceptionInformation[1];
    g_host_fault.valid = 1u;
    if (td != NULL) {
        if (td->flags & LIFT_TF_XMM) {
            memcpy(&hc->Xmm6, c->save_xmm[0], 16u);
            memcpy(&hc->Xmm7, c->save_xmm[1], 16u);
        }
        if (td->flags & LIFT_TF_RBX) {
            hc->Rbx = c->save_gpr[0];
        }
        if (td->flags & LIFT_TF_RBP) {
            hc->Rbp = c->save_gpr[1];
        }
        if (td->flags & LIFT_TF_RSI) {
            hc->Rsi = c->save_gpr[2];
        }
        if (td->flags & LIFT_TF_RDI) {
            hc->Rdi = c->save_gpr[3];
        }
    } else {
        hc->Rsp = ((hc->Rsp - 512u) & ~(DWORD64)15) - 8u;
    }
    memcpy(c->fx, &hc->FltSave, LM_FX_SIZE);
    lm_put32(c->fx + LM_FX_MXCSR, hc->MxCsr);
    memcpy(c->fx + LM_FX_XMM, c->xmm, sizeof c->xmm);
    c->fx_valid = 1u;
    hc->FltSave.StatusWord = 0u;
    hc->FltSave.ControlWord = 0x027fu;
    hc->FltSave.MxCsr = c->host_mxcsr;
    hc->MxCsr = c->host_mxcsr;
    hc->EFlags &= ~0x500u; /* DF, TF */
    hc->Rcx = (DWORD64)(uintptr_t)c;
    hc->Rip = (DWORD64)(uintptr_t)guest_page_fault_landing;
    return EXCEPTION_CONTINUE_EXECUTION;
}

/* Raises the fault that ended the trial (c->tkind == LM_T_FAULT) to the guest as Windows does: the exception
 * record and context KiUserExceptionDispatcher gets go on the guest stack below the faulting ESP, and the fs:[0]
 * handlers are called with them (seh_dispatch). 1: a handler continued execution, c is its context; 2: the run
 * stopped; 0: not raised (not a fault, no room on the stack, or no handler took it), c as at the fault. Not
 * modelled: the guest's other exceptions (divide error, breakpoint, x87 and SIMD exceptions; LM_T_EXC), the x87
 * and SIMD state in the context (a handler that continues execution gets the state of the fault), and whether an
 * access to an unmapped page was a read or a write (reported as a read). */
static int guest_fault(lift_ctx *c) {
    uint32_t esp = c->r[LM_ESP], frame = (esp - 0x380u) & ~15u;
    uint32_t exc = frame, ctx = frame + 0x60u, dc = frame + 0x340u, eip = c->eip, ta = c->ta, tb = c->tb;
    uint32_t code = EXCEPTION_ACCESS_VIOLATION, rw = 0u, r[8];
    uint8_t flags[7] = {c->cf, c->pf, c->af, c->zf, c->sf, c->df, c->of};
    uint8_t fx[LM_FX_SIZE], xmm[sizeof c->xmm];
    int how;
    if (c->status != LM_S_OK || c->tkind != LM_T_FAULT) {
        return 0;
    }
    if (g_host_fault.valid) {
        code = g_host_fault.code;
        rw = g_host_fault.rw;
        g_host_fault.valid = 0u;
    }
    if (frame - 12u < rd32(FS_BASE + 8u) || !guest_writable(frame - 12u, esp)) {
        return 0;
    }
    memcpy(r, c->r, sizeof r);
    memcpy(fx, c->fx, LM_FX_SIZE);
    memcpy(xmm, c->xmm, sizeof xmm);
    memset(GP(exc), 0, 80u);
    wr32(exc + 0x00u, code);
    wr32(exc + 0x0cu, ta);
    wr32(exc + 0x10u, 2u);
    wr32(exc + 0x14u, rw);
    wr32(exc + 0x18u, tb);
    ctx_save(ctx, c, ta, esp);
    memset(GP(dc), 0, 16u);
    if (g_log_exceptions) {
        printf("exception %08x (%s %08x) at %08x (thread %lu)\n", code, rw ? "write" : "read", tb, ta, GetCurrentThreadId());
    }
    /* Back to the guest's x87 state and MXCSR, as lift_exit left them in c->fx (live_fp_enter's work). */
    c->host_mxcsr = _mm_getcsr();
    _fxsave64(c->host_fx);
    c->fx_valid = 0u;
    c->in_trial = 1u;
    _mm_setcsr(lm_get32(c->fx + LM_FX_MXCSR));
    _xrstor64(c->fx, 1u);
    how = seh_dispatch(c, exc, ctx, dc, frame - 12u);
    if (how == 1) {
        return 2;
    }
    memcpy(c->fx, fx, LM_FX_SIZE);
    memcpy(c->xmm, xmm, sizeof xmm);
    if (how == 0) {
        ctx_restore(c, ctx);
        _mm_setcsr(lm_get32(c->fx + LM_FX_MXCSR));
        _xrstor64(c->fx, 1u);
        return 1;
    }
    /* No handler: Windows ends the process (the runner's threads have no top-level handler). */
    memcpy(c->r, r, sizeof r);
    c->eip = eip;
    c->cf = flags[0], c->pf = flags[1], c->af = flags[2], c->zf = flags[3], c->sf = flags[4], c->df = flags[5], c->of = flags[6];
    c->status = LM_S_OK;
    c->tkind = LM_T_FAULT;
    c->ta = ta;
    c->tb = tb;
    _mm_setcsr(c->host_mxcsr);
    _xrstor64(c->host_fx, 1u);
    c->in_trial = 0u;
    c->fx_valid = 1u;
    if (g_log_exceptions) {
        printf("exception %08x at %08x: no handler took it\n", code, ta);
    }
    return 0;
}

/* One dispatch loop on the host stack. A shim may call guest_call, which runs a nested loop; the loops of a
 * thread form a chain. */
typedef struct run_level {
    struct run_level *outer;
    uint32_t ceil;    /* guest ESP when the call was made; above it the guest has unwound past the call */
    jmp_buf outer_jb; /* where the enclosing loop resumes */
} run_level;
static __declspec(thread) run_level *g_level;
static int g_reenter_test; /* --selftest-reenter */

/* --selftest-eh NAME: once, at the first call of the import NAME, real throw and fault paths of the image run
 * through guest_call and must come back as their code says:
 *   net_socket_send_seh (0x10c93c00) calls net_socket_send (0x10114740) in a try block with catch (...); send
 *   (WS2_32 #19) fails offline (WSAENOTSOCK), net_socket_send throws CA::String (ThrowInfo 0x11923db4, destructor
 *   0x100f1c80), the catch block (0x10c93c4a) sets the result to 0 and the function returns 0 with fs:[0] as it
 *   was. The try block's registration is the top one when the throw is dispatched, the case that needs the
 *   dispatcher's registrations (see SEH_NESTED). Then again with a second such call made at the first one's send,
 *   so the inner throw is dispatched and caught while the outer call is pending in an enclosing loop.
 *   The C runtime's pointer probe (0x116c223f) returns 1 when it can read the dword and 0 from its __except block
 *   when the read faults: at a mapped address, at address 0 (unmapped), and at a page VirtualProtect made
 *   PAGE_NOACCESS (a host fault, guest_page_fault), then 1 again once it is PAGE_READONLY.
 * No write fault is tested (TODO): no write counterpart of that probe was found. The image's SEH4 frames (those
 * that register the handler 0x116bf590) are the 86 callers of the prolog helper 0x116849b0, which the probe uses, and
 * 3 functions that build the frame inline (push -2, a scope table, 0x116bf590); a second helper, 0x116d9950, has no
 * direct caller. None of their __try bodies stores through a pointer argument before its first call, jump or return
 * (a scan of the disassembly); C++ catch blocks were not searched. */
static const char *g_eh_test_at;
static volatile LONG g_eh_test_ran;
static int g_eh_nest; /* the next send runs a nested net_socket_send_seh first */
#define EH_SEND_SEH 0x10c93c00u
#define EH_CATCH 0x10c93c4au
#define EH_STRING_DTOR 0x100f1c80u
#define EH_PROBE 0x116c223fu

static int eh_check(int ok, const char *what) {
    if (!ok) {
        if (g_stop[0] == '\0') {
            stop("exception self-test failed: %s", what);
        }
        return 1;
    }
    printf("exception self-test: %s\n", what);
    return 0;
}

/* guest_call(entry, nargs, args) with ESP at scratch; 1 when it stopped or broke the calling convention. */
static int eh_call(lift_ctx *c, uint32_t scratch, uint32_t entry, uint32_t nargs, const uint32_t *args) {
    uint32_t keep[4] = {c->r[LM_EBX], c->r[LM_ESI], c->r[LM_EDI], c->r[LM_EBP]}, esp = c->r[LM_ESP];
    uint32_t fs0 = rd32(FS_BASE);
    run_level *level = g_level;
    c->r[LM_ESP] = scratch;
    if (guest_call(entry, nargs, args)) {
        return 1;
    }
    c->r[LM_ESP] = esp;
    if (eh_check(rd32(FS_BASE) == fs0, "fs:[0] is as it was after the call")
        || eh_check(keep[0] == c->r[LM_EBX] && keep[1] == c->r[LM_ESI] && keep[2] == c->r[LM_EDI] && keep[3] == c->r[LM_EBP],
                    "ebx, esi, edi and ebp are as they were after the call")) {
        return 1;
    }
    return eh_check(g_level == level, "the call came back to the loop it was made from");
}

static int eh_send(lift_ctx *c, uint32_t scratch) {
    uint32_t args[4] = {scratch + 0x40u, scratch + 0x44u, 4u, 0u};
    wr32(scratch + 0x40u, 0xffffffffu); /* the socket: INVALID_SOCKET */
    wr32(scratch + 0x44u, 0u);
    return eh_call(c, scratch, EH_SEND_SEH, 4u, args) || eh_check(c->r[LM_EAX] == 0u, "net_socket_send_seh returned 0");
}

static int eh_probe(lift_ctx *c, uint32_t scratch, uint32_t addr, uint32_t want) {
    char what[96];
    snprintf(what, sizeof what, "the pointer probe of %08x returned %u", addr, want);
    return eh_call(c, scratch, EH_PROBE, 1u, &addr) || eh_check(c->r[LM_EAX] == want, what);
}

static int eh_selftest(lift_ctx *c) {
    uint32_t esp = c->r[LM_ESP], scratch = (esp - 0x400u) & ~15u, last_error = rd32(FS_BASE + TEB_LAST_ERROR);
    uint32_t catch_fn = (uint32_t)find_fn(EH_CATCH), dtor_fn = (uint32_t)find_fn(EH_STRING_DTOR), catches, dtors;
    uint32_t offers = g_seh_offers, page, vp[4];
    int faults = g_guest_faults, bad;
    printf("exception self-test at %08x (thread %lu)\n", rd32(esp), GetCurrentThreadId());
    if (find_fn(EH_SEND_SEH) < 0 || find_fn(EH_PROBE) < 0 || (int)catch_fn < 0 || (int)dtor_fn < 0) {
        stop("exception self-test: the vehicles are not lifted");
        return 1;
    }
    catches = g_entered[catch_fn];
    dtors = g_entered[dtor_fn];
    if (eh_send(c, scratch) || eh_check(g_entered[catch_fn] == catches + 1u, "the catch block ran once")
        || eh_check(g_entered[dtor_fn] > dtors, "the thrown CA::String was destroyed")
        || eh_check(g_seh_offers > offers, "the throw went through the SEH handlers")) {
        return 1;
    }
    g_eh_nest = 1;
    if (eh_send(c, scratch) || eh_check(g_eh_nest == 0, "a second throw ran while the first call was pending")
        || eh_check(g_entered[catch_fn] == catches + 3u, "both catch blocks ran")) {
        return 1;
    }
    g_guest_faults = 1;
    bad = eh_probe(c, scratch, LM_IMAGE_BASE, 1u) || eh_probe(c, scratch, 0u, 0u);
    page = bad ? 0u : vm_alloc(0u, LM_PAGE, MEM_RESERVE | MEM_COMMIT);
    if (!bad) {
        vp[0] = page, vp[1] = LM_PAGE, vp[2] = PAGE_NOACCESS, vp[3] = scratch + 0x48u;
        bad = eh_check(page != 0u && sh_VirtualProtect(c, vp) == 1u && rd32(scratch + 0x48u) == PAGE_READWRITE,
                       "VirtualProtect made a page PAGE_NOACCESS")
              || eh_probe(c, scratch, page + 0x10u, 0u);
    }
    if (!bad) {
        vp[2] = PAGE_READONLY;
        bad = eh_check(sh_VirtualProtect(c, vp) == 1u && rd32(scratch + 0x48u) == PAGE_NOACCESS,
                       "VirtualProtect made it PAGE_READONLY")
              || eh_probe(c, scratch, page + 0x10u, 1u);
    }
    g_guest_faults = faults;
    if (page != 0u) {
        vm_free(page, 0u, MEM_RELEASE);
    }
    if (bad) {
        return 1;
    }
    wr32(FS_BASE + TEB_LAST_ERROR, last_error);
    c->r[LM_ESP] = esp;
    printf("exception self-test passed\n");
    return 0;
}

/* --import-times F: the window from the F-th Present to the report. In it, every import call is timed with
 * QueryPerformanceCounter before and after its shim (a shim that runs guest code, DispatchMessageW calling the window
 * procedure among them, includes that code; a shim that leaves by longjmp is not counted; a shim that takes g_lock
 * includes the wait for it), by import, on the main thread and on the others. report() prints the window's frames,
 * instructions by thread, import calls and times, and the d3d11 bridge's copies. 0 (the default): nothing is timed. */
static uint64_t g_window_from;
static volatile LONG g_window_on;
static LARGE_INTEGER g_window_t0;
static volatile LONG64 g_imp_qpc[MAX_IMPORTS][2]; /* [import][0: the main thread, 1: the others] */
static LONG64 g_imp_calls0[MAX_IMPORTS];
static uint64_t g_window_main0, g_window_all0, g_window_copies0[D3D11_BRIDGE_COPY_STATS], g_window_unmap0[D3D11_BRIDGE_UNMAP_TIMES];
static lift_ctx *g_window_ctx[WORKERS_MAX];
static uint64_t g_window_steps0[WORKERS_MAX];
static uint32_t g_window_nctx;
static struct {
    DWORD tid;
    uint32_t start;
    uint64_t steps;
} g_window_ended[WORKERS_MAX]; /* the workers that ended in the window, with their instructions in it */
static uint32_t g_window_nended;

/* Under g_workers_lock (worker_track), as a worker ends: keeps what it ran in the window. A stop ends them all. */
static void window_worker_ended(const lift_ctx *c, DWORD tid, uint32_t start) {
    uint32_t j;
    if (g_window_on == 0 || g_window_nended == WORKERS_MAX) {
        return;
    }
    for (j = 0u; j < g_window_nctx && g_window_ctx[j] != c; ++j) {
    }
    g_window_ended[g_window_nended].tid = tid;
    g_window_ended[g_window_nended].start = start;
    g_window_ended[g_window_nended].steps = c->steps - (j < g_window_nctx ? g_window_steps0[j] : 0u);
    ++g_window_nended;
}

/* On the thread that made the F-th Present: integer arithmetic only (the guest's MXCSR is live). */
static void window_start(void) {
    uint32_t i;
    QueryPerformanceCounter(&g_window_t0);
    for (i = 0u; i < g_nimp; ++i) {
        g_imp_calls0[i] = g_imp[i].calls;
    }
    d3d11_bridge_copy_stats(g_window_copies0);
    d3d11_bridge_unmap_times(g_window_unmap0);
    AcquireSRWLockShared(&g_workers_lock);
    g_window_main0 = g_main_ctx != NULL ? g_main_ctx->steps : 0u;
    g_window_all0 = g_window_main0 + (uint64_t)g_other_steps;
    for (i = 0u; i < g_nworkers; ++i) {
        g_window_ctx[i] = g_workers[i];
        g_window_steps0[i] = g_workers[i]->steps;
        g_window_all0 += g_window_steps0[i];
    }
    g_window_nctx = g_nworkers;
    ReleaseSRWLockShared(&g_workers_lock);
    _InterlockedExchange(&g_window_on, 1);
    printf("[window] frame %llu presented: import calls are timed from here to the report\n", (unsigned long long)g_window_from);
}

static int cmp_window_desc(const void *pa, const void *pb) {
    const uint32_t a = *(const uint32_t *)pa, b = *(const uint32_t *)pb;
    const LONG64 x = g_imp_qpc[a][0] + g_imp_qpc[a][1], y = g_imp_qpc[b][0] + g_imp_qpc[b][1];
    return x < y ? 1 : x > y ? -1 : (a > b) - (a < b);
}

static void report_window(void) {
    LARGE_INTEGER now, freq;
    uint64_t copies[D3D11_BRIDGE_COPY_STATS], main_steps, all_steps, frames;
    uint32_t i, n = 0u, *idx;
    double seconds, ms;
    if (g_window_on == 0) {
        if (g_window_from != 0u) {
            printf("window:                       frame %llu was not presented: nothing timed\n", (unsigned long long)g_window_from);
        }
        return;
    }
    QueryPerformanceCounter(&now);
    QueryPerformanceFrequency(&freq);
    seconds = (double)(now.QuadPart - g_window_t0.QuadPart) / (double)freq.QuadPart;
    ms = 1000.0 / (double)freq.QuadPart;
    frames = (uint64_t)g_present_count - g_window_from;
    printf("window:                       from frame %llu, %.3f s, %llu frames, %.2f fps\n", (unsigned long long)g_window_from,
           seconds, (unsigned long long)frames, seconds > 0.0 ? (double)frames / seconds : 0.0);
    AcquireSRWLockShared(&g_workers_lock);
    main_steps = g_main_ctx->steps - g_window_main0;
    all_steps = g_main_ctx->steps + (uint64_t)g_other_steps;
    for (i = 0u; i < g_nworkers; ++i) {
        all_steps += g_workers[i]->steps;
    }
    printf("window instructions:          main thread %llu (%.1f M/s), all threads %llu (%.1f M/s)\n",
           (unsigned long long)main_steps, (double)main_steps / seconds / 1e6, (unsigned long long)(all_steps - g_window_all0),
           (double)(all_steps - g_window_all0) / seconds / 1e6);
    for (i = 0u; i < g_nworkers; ++i) {
        uint64_t s0, s = g_workers[i]->steps;
        uint32_t j;
        for (j = 0u; j < g_window_nctx && g_window_ctx[j] != g_workers[i]; ++j) {
        }
        s0 = j < g_window_nctx ? g_window_steps0[j] : 0u;
        if (s != s0) {
            printf("window thread:                host thread %lu, guest thread %08x: %llu instructions (%.1f M/s)%s\n",
                   g_worker_tid[i], g_worker_start[i], (unsigned long long)(s - s0), (double)(s - s0) / seconds / 1e6,
                   j < g_window_nctx ? "" : ", started in the window");
        }
    }
    for (i = 0u; i < g_window_nended; ++i) {
        if (g_window_ended[i].steps != 0u) {
            printf("window thread:                host thread %lu, guest thread %08x: %llu instructions (%.1f M/s), ended "
                   "before the report\n", g_window_ended[i].tid, g_window_ended[i].start, (unsigned long long)g_window_ended[i].steps,
                   (double)g_window_ended[i].steps / seconds / 1e6);
        }
    }
    ReleaseSRWLockShared(&g_workers_lock);
    d3d11_bridge_copy_stats(copies);
    printf("window d3d11 bridge copies:   Map fills %llu (%llu bytes), Unmap whole %llu (%llu bytes), Unmap written pages %llu "
           "(%llu bytes)\n", (unsigned long long)(copies[0] - g_window_copies0[0]), (unsigned long long)(copies[1] - g_window_copies0[1]),
           (unsigned long long)(copies[2] - g_window_copies0[2]), (unsigned long long)(copies[3] - g_window_copies0[3]),
           (unsigned long long)(copies[4] - g_window_copies0[4]), (unsigned long long)(copies[5] - g_window_copies0[5]));
    {
        uint64_t t[D3D11_BRIDGE_UNMAP_TIMES];
        d3d11_bridge_unmap_times(t);
        printf("window d3d11 bridge Unmap:    GetWriteWatch %.1f ms, copies %.1f ms, the host's Unmap %.1f ms (all threads)\n",
               (double)(t[0] - g_window_unmap0[0]) * ms, (double)(t[1] - g_window_unmap0[1]) * ms, (double)(t[2] - g_window_unmap0[2]) * ms);
    }
    idx = malloc((size_t)g_nimp * sizeof *idx);
    if (idx == NULL) {
        return;
    }
    for (i = 0u; i < g_nimp; ++i) {
        if (g_imp[i].calls != g_imp_calls0[i] || g_imp_qpc[i][0] + g_imp_qpc[i][1] != 0) {
            idx[n++] = i;
        }
    }
    qsort(idx, n, sizeof *idx, cmp_window_desc);
    printf("window import times:          %u imports called; calls, ms in the shim on the main thread and on the others, us a "
           "call (a shim's time includes guest code it calls back)\n", n);
    for (i = 0u; i < n; ++i) {
        const import *im = &g_imp[idx[i]];
        const uint64_t calls = (uint64_t)(im->calls - g_imp_calls0[idx[i]]);
        const double main_ms = (double)g_imp_qpc[idx[i]][0] * ms, others_ms = (double)g_imp_qpc[idx[i]][1] * ms;
        printf("[import-time] %s!%s calls=%llu main_ms=%.3f others_ms=%.3f us_per_call=%.3f\n", im->dll, im->name,
               (unsigned long long)calls, main_ms, others_ms, calls != 0u ? (main_ms + others_ms) * 1000.0 / (double)calls : 0.0);
    }
    free(idx);
}

/* [fps] after every 50th Present: the rate from frame a's Present to frame b's, and the run time. On a guest thread,
 * so integer arithmetic only (the guest's MXCSR is live). */
static void fps_line(uint64_t b) {
    LARGE_INTEGER freq;
    uint64_t a = b > 50u ? b - 50u : 1u, t0 = (uint64_t)g_frame_qpc[a - 1u], t1 = (uint64_t)g_frame_qpc[b - 1u], centi, ms;
    QueryPerformanceFrequency(&freq);
    if (t0 == 0u || t1 <= t0) {
        return; /* a Present of another thread has not stamped its frame yet */
    }
    centi = (b - a) * (uint64_t)freq.QuadPart * 100u / (t1 - t0);
    ms = (t1 - (uint64_t)g_started.QuadPart) * 1000u / (uint64_t)freq.QuadPart;
    printf("[fps] frames %llu-%llu: %llu.%02llu fps, run %llu.%03llu s\n", (unsigned long long)a, (unsigned long long)b,
           (unsigned long long)(centi / 100u), (unsigned long long)(centi % 100u), (unsigned long long)(ms / 1000u),
           (unsigned long long)(ms % 1000u));
}

/* Runs lifted code from c->eip until it returns to RET_SENTINEL (0) or something stops it (1). */
static int run(uint32_t ceil) {
    lift_ctx *c = g_c;
    run_level level;
    /* Written after setjmp and read after a longjmp. */
    volatile uint32_t last_eip = 0u;
    volatile uint64_t last_steps = 0u;
    volatile int last_fn = -1;
    int jumped, stopped = 1;
    level.outer = g_level;
    level.ceil = ceil;
    memcpy(level.outer_jb, c->jb, sizeof level.outer_jb);
    g_level = &level;
    jumped = setjmp(c->jb);
    /* A zero frame makes longjmp restore registers without unwinding. */
    ((_JUMP_BUFFER *)c->jb)->Frame = 0u;
    if (g_profile_top != 0u && jumped != 0 && last_fn >= 0) {
        uint64_t delta = c->steps - last_steps;
        if (delta != 0ull) {
            _InterlockedExchangeAdd64(&g_fn_steps[last_fn], (LONG64)delta);
        }
        last_fn = -1;
    }
    if (jumped == LIVE_JMP_STOP) {
        int raised = g_guest_faults ? guest_fault(c) : 0;
        if (raised == 0) {
            describe_stop(c);
        }
        if (raised != 1) {
            goto done;
        }
    }
    for (;;) {
        uint32_t eip = c->eip, k = (eip - IMPORT_BASE) / IMPORT_STEP;
        int fn;
        if (g_stopping != 0) {
            goto done;
        }
        if (g_exit_tid != 0) {
            exit_park_if_other(); /* another thread ends the process: this one runs no more guest code */
        }
        if (g_thread_exiting) {
            stopped = 0;
            goto done;
        }
        if (level.outer != NULL && c->r[LM_ESP] > level.ceil) {
            /* The guest left this call without returning from it (an exception unwound past it, or a longjmp):
             * the enclosing loop goes on at c->eip and the host frames in between are dropped. */
            g_level = level.outer;
            memcpy(c->jb, level.outer_jb, sizeof level.outer_jb);
            lift_leave(c);
        }
        g_ring[g_thread_transfers++ % RING] = eip;
        if (eip == g_record_stop && c == g_main_ctx && g_rec != NULL) {
            record_end(rd32(c->r[LM_ESP]));
        }
        if (g_trace != 0u) {
            --g_trace;
            printf("-> %08x esp=%08x eax=%08x\n", eip, c->r[LM_ESP], c->r[LM_EAX]);
        }
        if (eip == RET_SENTINEL) {
            stopped = 0;
            goto done;
        }
        if (eip >= IMPORT_BASE && k < g_nimp && (eip - IMPORT_BASE) % IMPORT_STEP == 0u) {
            import *im = &g_imp[k];
            uint32_t esp = c->r[LM_ESP], rec_at; /* rec_at: this call's index in <record>.trace when its result is recorded */
            if (g_reenter_test && level.outer == NULL) {
                /* 0x100e81a0 returns ecx + 4 (docs/guest32_slice.md). An API call may change eax, ecx and edx. */
                c->r[LM_ECX] = 0x00001000u + (uint32_t)(g_thread_transfers & 0xfffu);
                if (guest_call(0x100e81a0u, 0u, NULL) || c->r[LM_EAX] != c->r[LM_ECX] + 4u || c->r[LM_ESP] != esp) {
                    stop("re-entry self-test failed before %s (eax %08x, ecx %08x)", im->name, c->r[LM_EAX], c->r[LM_ECX]);
                    goto done;
                }
                c->eip = eip;
            }
            if (g_eh_test_at != NULL) {
                if (g_eh_nest && strcmp(im->name, "#19") == 0 && _stricmp(im->dll, "WS2_32.dll") == 0) {
                    g_eh_nest = 0;
                    if (eh_send(c, (esp - 0x400u) & ~15u)) {
                        goto done;
                    }
                    c->eip = eip;
                } else if (strcmp(im->name, g_eh_test_at) == 0 && _InterlockedExchange(&g_eh_test_ran, 1) == 0) {
                    if (eh_selftest(c)) {
                        goto done;
                    }
                    c->eip = eip;
                }
            }
            if (im->sh == NULL) {
                int bytes = g_sig != NULL ? sig_bytes(im) : -1;
                if (bytes < 0 || g_nsurvey == 256u) {
                    stop("import without a shim: %s!%s (called from %08x)", im->dll, im->name, rd32(esp));
                    goto done;
                }
                EnterCriticalSection(&g_lock);
                if (_InterlockedIncrement64(&im->calls) == 1 && g_nsurvey < 256u) {
                    g_survey_hits[g_nsurvey++] = k;
                }
                ++g_survey_calls;
                LeaveCriticalSection(&g_lock);
                wr32(FS_BASE + TEB_LAST_ERROR, ERROR_CALL_NOT_IMPLEMENTED);
                c->r[LM_EAX] = 0u;
                c->eip = rd32(esp);
                c->r[LM_ESP] = esp + 4u + (uint32_t)bytes;
                continue;
            }
            _InterlockedIncrement64(&im->calls);
            rec_at = 0xffffffffu;
            if (g_rec != NULL && im->iat != 0u) {
                uint32_t rec[2] = {im->iat, rd32(esp)};
                fwrite(rec, sizeof rec, 1u, g_rec);
                rec_at = im->rec_result && c == g_main_ctx ? g_rec_n : 0xffffffffu;
                ++g_rec_n;
            }
            if (im->is_present) {
                uint64_t next_frame = (uint64_t)g_present_count + 1ull;
                if (g_screenshot_path[0] != '\0') {
                    uint64_t target_frame = g_screenshot_frame != 0ull ? g_screenshot_frame : (g_max_frames != 0ull ? g_max_frames : 30ull);
                    if (next_frame == target_frame) {
                        capture_swapchain_bmp(rd32(esp + 4u), g_screenshot_path, next_frame);
                    }
                }
                for (uint32_t si = 0u; si < g_shot_n; ++si) {
                    const uint32_t k = g_shots[si].group;
                    if (!g_shots[si].taken && (k == 0u ? g_shots[si].frame == next_frame
                                               : (uint32_t)g_inp.fired >= k && g_inp.start[k] + g_shots[si].frame <= next_frame)) {
                        g_shots[si].taken = 1;
                        capture_swapchain_bmp(rd32(esp + 4u), g_shots[si].path, next_frame);
                    }
                }
                if (g_last_frame_due == 1 && _InterlockedCompareExchange(&g_last_frame_due, 2, 1) == 1) {
                    capture_swapchain_bmp(rd32(esp + 4u), g_last_frame_path, next_frame);
                    SetEvent(g_last_frame_done);
                }
                if (inp_active(&g_inp) && (next_frame == 1ull || (next_frame % 50ull) == 0ull)) {
                    printf("[frame] %llu\n", (unsigned long long)next_frame);
                }
            }
            {
                LARGE_INTEGER q0 = {0}, q1;
                const LONG timed = g_window_on; /* --import-times */
                if (timed) {
                    QueryPerformanceCounter(&q0);
                }
                if ((im->sh->flags & SH_FREE) != 0u) {
                    c->r[LM_EAX] = im->sh->fn(c, (const uint32_t *)GP(esp + 4u));
                } else {
                    EnterCriticalSection(&g_lock);
                    c->r[LM_EAX] = im->sh->fn(c, (const uint32_t *)GP(esp + 4u));
                    LeaveCriticalSection(&g_lock);
                }
                if (timed) {
                    QueryPerformanceCounter(&q1);
                    _InterlockedExchangeAdd64(&g_imp_qpc[k][c != g_main_ctx], q1.QuadPart - q0.QuadPart);
                }
            }
            if (rec_at != 0xffffffffu && g_rec_res != NULL) {
                uint32_t res[2] = {rec_at, c->r[LM_EAX]};
                fwrite(res, sizeof res, 1u, g_rec_res);
            }
            if (g_log_d3d_fail && im->is_d3d && (int32_t)c->r[LM_EAX] < 0) {
                uint32_t hr = c->r[LM_EAX];
                if (hr != 0x887a0002u && hr != 0x80004002u
                    && strcmp(im->name, "ID3D11ShaderReflection_42#6") != 0
                    && strcmp(im->name, "ID3D11ShaderReflectionConstantBuffer_42#0") != 0) {
                    if (_InterlockedIncrement(&g_d3d_fail_logged) <= 64) {
                        const uint32_t *args = (const uint32_t *)GP(esp + 4u);
                        uint32_t na = im->sh->nargs;
                        printf("[d3d-fail] %s!%s -> 0x%08x caller=%08x a0=%08x a1=%08x a2=%08x a3=%08x\n",
                               im->dll, im->name, hr, rd32(esp),
                               na > 0u ? args[0] : 0u, na > 1u ? args[1] : 0u,
                               na > 2u ? args[2] : 0u, na > 3u ? args[3] : 0u);
                        if (strcmp(im->name, "ID3D11Device#5") == 0 && na > 1u && args[1] != 0u) {
                            const D3D11_TEXTURE2D_DESC *d = (const D3D11_TEXTURE2D_DESC *)GP(args[1]);
                            printf("  [tex2d-desc] %ux%u mips=%u arr=%u fmt=%u sample=%u/%u usage=%u bind=0x%x cpu=0x%x misc=0x%x\n",
                                   d->Width, d->Height, d->MipLevels, d->ArraySize, (unsigned)d->Format,
                                   d->SampleDesc.Count, d->SampleDesc.Quality, (unsigned)d->Usage,
                                   d->BindFlags, d->CPUAccessFlags, d->MiscFlags);
                        }
                    }
                }
            }
            if (im->is_present) {
                LONGLONG n = _InterlockedIncrement64(&g_present_count);
                LARGE_INTEGER now;
                QueryPerformanceCounter(&now);
                if ((uint64_t)n <= FRAME_STAMPS) {
                    g_frame_qpc[n - 1] = now.QuadPart;
                    if (n == 1 && g_main_hwnd != NULL) {
                        GetClientRect(g_main_hwnd, &g_client_first);
                    }
                    if (n % 50 == 0) {
                        fps_line((uint64_t)n);
                    }
                }
                if (g_window_from != 0u && (uint64_t)n == g_window_from) {
                    window_start();
                }
                if (c->r[LM_EAX] == 0x087a0001u) { /* DXGI_STATUS_OCCLUDED */
                    _InterlockedIncrement64(&g_present_occluded);
                }
                if (g_main_hwnd != NULL && GetForegroundWindow() != g_main_hwnd) { /* fps_report.py: not valid for timing */
                    _InterlockedIncrement64(&g_present_background);
                }
                if (g_max_frames != 0ull && (uint64_t)n >= g_max_frames) {
                    _InterlockedExchange(&g_frame_limit_hit, 1);
                    _InterlockedExchange(&g_stopping, 1);
                    if (g_stop_event != NULL) {
                        SetEvent(g_stop_event);
                    }
                }
            }
            if (g_stopping != 0) {
                goto done;
            }
            if (g_thread_exiting) {
                stopped = 0;
                goto done;
            }
            c->eip = rd32(esp);
            c->r[LM_ESP] = esp + 4u + 4u * im->sh->nargs;
            continue;
        }
        fn = find_fn(eip);
        if (fn < 0) {
            stop("no lifted code at %08x", eip);
            goto done;
        }
        if (eip == last_eip && c->steps == last_steps) {
            stop("%08x is not an instruction of the function that owns it (%08x)", eip, g_core->fns[fn].entry);
            goto done;
        }
        last_eip = eip;
        last_steps = c->steps;
        last_fn = fn;
        ++g_entered[fn];
        c->cov = g_cov + g_cov_off[fn];
        g_core->fns[fn].fn(c);
        /* A lifted function leaves by returning (live_only.h), and the loop goes on at c->eip. A native stand-in, a
         * shim and the levels of guest_call still leave through lift_leave, to the setjmp above. */
        if (g_profile_top != 0u) {
            uint64_t delta = c->steps - last_steps;
            if (delta != 0ull) {
                _InterlockedExchangeAdd64(&g_fn_steps[fn], (LONG64)delta);
            }
            last_fn = -1;
        }
    }
done:
    g_level = level.outer;
    memcpy(c->jb, level.outer_jb, sizeof level.outer_jb);
    return stopped;
}

/* Calls a stdcall or cdecl guest function from the host; its result is in c->r[LM_EAX]. Re-entrant: a shim may
 * call it. Returns 1 when the run stopped. A shim must not hold a host lock across it, because the guest may
 * leave the call without returning (see run). */
static int guest_call(uint32_t entry, uint32_t nargs, const uint32_t *args) {
    lift_ctx *c = g_c;
    uint32_t i, esp = c->r[LM_ESP];
    int stopped;
    for (i = nargs; i-- > 0u;) {
        c->r[LM_ESP] -= 4u;
        wr32(c->r[LM_ESP], args[i]);
    }
    c->r[LM_ESP] -= 4u;
    wr32(c->r[LM_ESP], RET_SENTINEL);
    c->eip = entry;
    stopped = run(esp);
    if (!stopped) {
        c->r[LM_ESP] = esp; /* a cdecl callee leaves its arguments */
    }
    return stopped;
}

/* ---- loader ---------------------------------------------------------------------------------- */

/* [lo, hi) reserved, the part of it in the heap with MEM_WRITE_WATCH: the Direct3D bridge asks GetWriteWatch
 * which pages of a dynamic resource's shadow the guest wrote (d3d11_bridge.c, Map). */
static int reserve_host_range(uint64_t lo, uint64_t hi) {
    const uint64_t heap_lo = lo > HEAP_LO ? lo : HEAP_LO, heap_hi = hi < HEAP_HI ? hi : HEAP_HI;
    if (heap_lo >= heap_hi) {
        return VirtualAlloc((void *)(uintptr_t)lo, (SIZE_T)(hi - lo), MEM_RESERVE, PAGE_NOACCESS) != NULL;
    }
    return (lo == heap_lo || VirtualAlloc((void *)(uintptr_t)lo, (SIZE_T)(heap_lo - lo), MEM_RESERVE, PAGE_NOACCESS) != NULL) &&
           VirtualAlloc((void *)(uintptr_t)heap_lo, (SIZE_T)(heap_hi - heap_lo), MEM_RESERVE | MEM_WRITE_WATCH, PAGE_NOACCESS) != NULL &&
           (heap_hi == hi || VirtualAlloc((void *)(uintptr_t)heap_hi, (SIZE_T)(hi - heap_hi), MEM_RESERVE, PAGE_NOACCESS) != NULL);
}

/* Reserves every free range of the host's low 4 GiB, so guest address a can be host address a and nothing of the
 * host's lands there later. Pages the host already uses there (the shared-data pages at 0x7ffe0000 on Windows)
 * are marked reserved and never handed to the guest. */
static void reserve_guest_space(void) {
    MEMORY_BASIC_INFORMATION mbi;
    uint64_t a = VM_LO, end = 1ull << 32;
    while (a < end && VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) != 0u) {
        uint64_t lo = (uint64_t)(uintptr_t)mbi.BaseAddress, hi = lo + mbi.RegionSize, pn;
        a = hi;
        if (hi > end) {
            hi = end;
        }
        if (mbi.State != MEM_FREE) {
            for (pn = lo >> 12; pn < hi >> 12; ++pn) {
                g_pstate[pn] = PG_RESERVED;
                g_pbase[pn] = (uint32_t)(lo >> 12);
            }
            continue;
        }
        lo = (lo + 0xffffu) & ~0xffffull; /* allocation granularity; the rest of that block is the host's */
        if (lo < hi && !reserve_host_range(lo, hi)) {
            fprintf(stderr, "live: cannot reserve guest addresses %08llx-%08llx (error %lu)\n", (unsigned long long)lo,
                    (unsigned long long)hi, GetLastError());
            exit(2);
        }
    }
}

static uint32_t load_image(const char *path) {
    FILE *f = fopen(path, "rb");
    long size;
    uint32_t image_size;
    if (f == NULL || fseek(f, 0, SEEK_END) != 0 || (size = ftell(f)) <= 0 || fseek(f, 0, SEEK_SET) != 0) {
        die("cannot read the image");
    }
    g_image_size = image_size = ((uint32_t)size + LM_PAGE - 1u) & ~(LM_PAGE - 1u);
    lift_set_image(g_c, GP(LM_IMAGE_BASE), image_size);
    lift_set_env(g_c, MAIN_TEB, NULL, NULL, 0u);
    g_pstate = calloc(1u << 20, sizeof *g_pstate);
    g_pbase = calloc(1u << 20, sizeof *g_pbase);
    g_pprot = calloc(1u << 20, sizeof *g_pprot);
    if (g_pstate == NULL || g_pbase == NULL || g_pprot == NULL) {
        die("out of memory");
    }
    reserve_guest_space();
    vm_set(0u, VM_LO, PG_RESERVED, 0u);
    vm_set(HOLE_LO, HOLE_HI, PG_RESERVED, HOLE_LO >> 12);
    vm_set(FAKE_EXE, FAKE_EXE + 0x100000u, PG_RESERVED, FAKE_EXE >> 12);
    vm_set(LM_IMAGE_BASE, LM_IMAGE_BASE + image_size, PG_COMMITTED, LM_IMAGE_BASE >> 12);
    vm_set(HEAP_LO, HEAP_HI, PG_COMMITTED, HEAP_LO >> 12);
    vm_set(g_stack_top - STACK_SIZE, g_stack_top, PG_COMMITTED, (g_stack_top - STACK_SIZE) >> 12);
    vm_set(MAIN_TEB, HOLE_HI, PG_COMMITTED, MAIN_TEB >> 12); /* main thread's block, PEB, TLS array */
    if (fread(GP(LM_IMAGE_BASE), 1u, (size_t)size, f) != (size_t)size) {
        die("short read of the image");
    }
    fclose(f);
    return image_size;
}

/* The image's pages get the protection the Windows loader gives them (from the section's characteristics, the
 * headers read-only); bind_imports and init_thread have written what the loader writes. */
static void protect_image(void) {
    static const uint16_t prot[8] = {PAGE_NOACCESS, PAGE_EXECUTE, PAGE_READONLY, PAGE_EXECUTE_READ,
                                     PAGE_WRITECOPY, PAGE_EXECUTE_WRITECOPY, PAGE_WRITECOPY, PAGE_EXECUTE_WRITECOPY};
    uint32_t nt = LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + 0x3cu), sec = nt + 24u + (rd32(nt + 20u) & 0xffffu), i;
    vm_protect(LM_IMAGE_BASE, LM_IMAGE_BASE + rd32(nt + 84u), PAGE_READONLY); /* SizeOfHeaders */
    for (i = 0u; i < (rd32(nt + 6u) & 0xffffu); ++i) {
        uint32_t va = LM_IMAGE_BASE + rd32(sec + 40u * i + 12u);
        vm_protect(va, va + rd32(sec + 40u * i + 8u), prot[rd32(sec + 40u * i + 36u) >> 29]);
    }
}

/* Data directory entry n of the PE32 optional header: address (VA) or 0. */
static uint32_t data_dir(uint32_t n) {
    uint32_t opt = LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + 0x3cu) + 24u, rva = rd32(opt + 96u + 8u * n);
    return rva != 0u ? LM_IMAGE_BASE + rva : 0u;
}

static uint32_t export_addr(const char *name) {
    uint32_t d = data_dir(0u), i, n = d != 0u ? rd32(d + 24u) : 0u;
    for (i = 0u; i < n; ++i) {
        if (strcmp((const char *)GP(LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + rd32(d + 32u) + 4u * i)), name) == 0) {
            uint16_t ordinal;
            memcpy(&ordinal, GP(LM_IMAGE_BASE + rd32(d + 36u) + 2u * i), 2u);
            return LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + rd32(d + 28u) + 4u * ordinal);
        }
    }
    return 0u;
}

/* What Rome2.exe's WinMain (0x402250) does around its call of the DLL's
 * entry_point: reserve 0x14a00000 bytes, then the largest free region below
 * 0x7d000000 less 1 MiB (at most 1 GiB and at most the total virtual size
 * less the first block), and call
 *   entry_point(hInstance, hPrevInstance, lpCmdLine, blocks + 1, &block[0],
 *               size of block[1] (low, high), 0, &relaunch)        cdecl
 * A nonzero result makes the launcher start itself again. */
static int launch(void) {
    uint32_t entry = export_addr("entry_point"), size = g_vm_hi - 0x14a00000u, largest = 0u, mode = 1u, pn, n;
    uint32_t blocks = galloc(16u, 1), relaunch = galloc(4u, 1), args[9];
    if (entry == 0u || blocks == 0u || relaunch == 0u) {
        stop("launcher: no entry_point export or no memory");
        return 1;
    }
    if (g_launch_mirror) {
        /* --mirror: where orig32's launcher got its blocks, so both runs have one memory layout. */
        wr32(blocks, vm_alloc(g_launch_blocks[0], 0x14a00000u, MEM_RESERVE));
        wr32(blocks + 4u, g_launch_blocks[1] != 0u ? vm_alloc(g_launch_blocks[1], g_launch_blocks[2], MEM_RESERVE) : 0u);
        if (rd32(blocks) != g_launch_blocks[0] || rd32(blocks + 4u) != g_launch_blocks[1]) {
            stop("launcher: the original's blocks %08x, %08x cannot be used here", g_launch_blocks[0], g_launch_blocks[1]);
            return 1;
        }
        size = g_launch_blocks[1] != 0u ? g_launch_blocks[2] : 0u;
        mode = g_launch_blocks[1] != 0u ? 2u : 1u;
        g_c->r[LM_ESP] = g_launch_blocks[3] + 40u; /* nine arguments and the return address are pushed below it */
        goto call;
    }
    wr32(blocks, vm_alloc(0u, 0x14a00000u, MEM_RESERVE));
    if (size > 0x40000000u) {
        size = 0x40000000u;
    }
    for (pn = 0u; pn < g_vm_hi >> 12; pn += n) {
        n = vm_run(pn, g_vm_hi >> 12);
        if (g_pstate[pn] == PG_FREE && pn << 12 < 0x7d000000u && n << 12 > largest) {
            largest = n << 12;
        }
    }
    if (largest > 0x500000u) {
        if (size > largest - 0x100000u) {
            size = largest - 0x100000u;
        }
        wr32(blocks + 4u, vm_alloc(0u, size, MEM_RESERVE));
        mode = 2u;
    } else {
        size = 0u;
    }
call:
    printf("launcher: blocks %08x (0x14a00000 bytes), %08x (0x%x bytes)\n", rd32(blocks), rd32(blocks + 4u), size);
    args[0] = FAKE_EXE;
    args[1] = 0u;
    args[2] = gdup("", 1u);
    args[3] = mode + 1u;
    args[4] = blocks;
    args[5] = size;
    args[6] = 0u;
    args[7] = 0u;
    args[8] = relaunch;
    return guest_call(entry, 9u, args);
}

/* What Rome2.exe does once entry_point has returned (the pinned Rome2.exe, 0x4024c3-0x402590 of WinMain, then its C
 * runtime): AL is kept (0x4024c3) and the DLL freed (FreeLibrary at 0x4024c6); a nonzero AL makes it start itself
 * again (GetStartupInfoW, GetCommandLineW, CreateProcessW at 0x4024ff); it writes last_game_version = 0x20004 under
 * HKCU (RegSetValueExA at 0x40257a) and WinMain returns 0 (0x402587), which its C runtime passes to exit (0x40abba):
 * ExitProcess(0), its process-end policy being that of a desktop program (0x4152de). The FreeLibrary sends the DLL
 * DLL_PROCESS_DETACH (lpReserved 0) only when it drops the last reference; otherwise the DLL gets it from the
 * ExitProcess, lpReserved 1, after the other threads have ended. The runner starts nothing and writes no registry
 * value: it says so. Returns 1 when the run stopped. */
static int launcher_end(uint32_t al) {
    LONG refs = _InterlockedDecrement(&g_self_refs);
    uint32_t workers;
    int stopped = 0;
    AcquireSRWLockShared(&g_workers_lock);
    workers = g_nworkers;
    ReleaseSRWLockShared(&g_workers_lock);
    printf("[launcher] FreeLibrary of the game DLL (Rome2.exe 0x4024c6): %ld module references left%s, %u guest worker "
           "threads running\n", (long)refs, g_self_pinned ? ", pinned" : "", workers);
    if (refs <= 0 && !g_self_pinned && g_dll_entry != 0u) {
        uint32_t args[3] = {LM_IMAGE_BASE, DLL_PROCESS_DETACH, 0u};
        EnterCriticalSection(&g_loader_lock);
        stopped = guest_call(g_dll_entry, 3u, args);
        LeaveCriticalSection(&g_loader_lock);
        if (!stopped) {
            printf("REACHED: DLL entry returned %u for DLL_PROCESS_DETACH (FreeLibrary, lpReserved 0)\n", g_c->r[LM_EAX]);
        }
    }
    if (al != 0u) {
        printf("[launcher] entry_point returned %u: Rome2.exe would start itself again (CreateProcessW at 0x4024ff); "
               "this runner does not\n", al);
    }
    printf("[launcher] Rome2.exe's RegSetValueExA of last_game_version = 0x20004 under HKCU (0x40257a) is skipped: a "
           "run writes no registry value\n");
    if (stopped || g_stopping != 0) {
        return stopped;
    }
    printf("[launcher] WinMain returns 0 (Rome2.exe 0x402587); its C runtime ends the process: ExitProcess(0)\n");
    if (refs > 0 || g_self_pinned) {
        stopped = process_exit("Rome2.exe's ExitProcess(0)");
    }
    if (!stopped && g_stopping == 0) {
        printf("REACHED: process exit, code 0\n");
    }
    return stopped;
}

/* The executable's headers at its base (FAKE_EXE), read-only, as the loader maps them: the DLL CRT's exit path reads
 * them through GetModuleHandleW(NULL) (0x1168d2b0-0x1168d2e2: is it a managed program?). Rome2.exe of the game folder;
 * not with --mirror, whose executable is another. */
static void map_exe_headers(void) {
    char path[MAX_PATH + 16];
    uint8_t head[0x1000];
    size_t n;
    FILE *f;
    snprintf(path, sizeof path, "%s\\Rome2.exe", g_game_dir);
    f = fopen(path, "rb");
    n = f != NULL ? fread(head, 1u, sizeof head, f) : 0u;
    if (f != NULL) {
        fclose(f);
    }
    if (n < 0x40u || head[0] != 'M' || head[1] != 'Z') {
        printf("launcher: %s not readable: the executable's headers are not mapped\n", path);
        return;
    }
    {
        uint32_t nt, size_of_headers;
        memcpy(&nt, head + 0x3cu, 4u);
        if (nt > n - 0x40u || memcmp(head + nt, "PE\0\0", 4u) != 0) {
            printf("launcher: %s is not a PE file: the executable's headers are not mapped\n", path);
            return;
        }
        memcpy(&size_of_headers, head + nt + 24u + 60u, 4u); /* the rest of the page is zero, as mapped */
        if (size_of_headers < n) {
            n = size_of_headers;
        }
    }
    vm_set(FAKE_EXE, FAKE_EXE + 0x1000u, PG_COMMITTED, KEEP_BASE);
    memcpy(GP(FAKE_EXE), head, n);
    if (g_page_prot) {
        vm_protect(FAKE_EXE, FAKE_EXE + 0x1000u, PAGE_READONLY);
    }
}

static void bind_imports(void) {
    uint32_t d = data_dir(1u);
    for (; d != 0u && rd32(d + 12u) != 0u; d += 20u) {
        const char *dll = (const char *)GP(LM_IMAGE_BASE + rd32(d + 12u));
        uint32_t names = LM_IMAGE_BASE + (rd32(d) != 0u ? rd32(d) : rd32(d + 16u)), iat = LM_IMAGE_BASE + rd32(d + 16u), v;
        for (; (v = rd32(names)) != 0u; names += 4u, iat += 4u) {
            char ordinal[16];
            snprintf(ordinal, sizeof ordinal, "#%u", v & 0xffffu);
            wr32(iat, import_addr(dll, (v & 0x80000000u) != 0u ? ordinal : (const char *)GP(LM_IMAGE_BASE + v + 2u),
                                  iat - LM_IMAGE_BASE));
        }
    }
    g_static_imports = g_nimp;
}

static void init_thread(void) {
    uint32_t tls = data_dir(9u), cfg = data_dir(10u), cookie = cfg != 0u && rd32(cfg) >= 64u ? rd32(cfg + 60u) : 0u;
    SYSTEM_INFO si;
    /* The Windows loader replaces the image's default stack cookie before the entry runs (load configuration). */
    if (cookie != 0u && rd32(cookie) == 0xbb40e64eu) {
        uint32_t v = (uint32_t)__rdtsc() ^ GetCurrentProcessId() ^ GetTickCount();
        wr32(cookie, v == 0xbb40e64eu || v == 0u ? 0xbb40e64fu : v);
    }
    GetNativeSystemInfo(&si);
    memset(GP(PEB_ADDR), 0, 0x400u);
    wr32(PEB_ADDR + 0x08u, FAKE_EXE);        /* ImageBaseAddress */
    wr32(PEB_ADDR + 0x10u, PROC_PARAMS_ADDR); /* ProcessParameters */
    wr32(PEB_ADDR + 0x18u, 0x00010000u);     /* ProcessHeap */
    wr32(PEB_ADDR + 0x64u, si.dwNumberOfProcessors > 32u ? 32u : si.dwNumberOfProcessors);
    wr32(PEB_ADDR + 0xa4u, 6u);              /* OSMajorVersion */
    wr32(PEB_ADDR + 0xa8u, 2u);              /* OSMinorVersion */
    wr32(PEB_ADDR + 0xacu, 9200u);           /* OSBuildNumber */
    wr32(PEB_ADDR + 0xb0u, 2u);              /* OSPlatformId = VER_PLATFORM_WIN32_NT */
    memset(GP(PROC_PARAMS_ADDR), 0, 0x400u);
    wr32(PROC_PARAMS_ADDR + 0x00u, 0x300u); /* MaximumLength */
    wr32(PROC_PARAMS_ADDR + 0x04u, 0x300u); /* Length */
    wr32(PROC_PARAMS_ADDR + 0x08u, 1u);     /* Flags: RTL_USER_PROC_PARAMS_NORMALIZED */
    wr32(PROC_PARAMS_ADDR + 0x18u, (uint32_t)(uintptr_t)GetStdHandle(STD_INPUT_HANDLE));
    wr32(PROC_PARAMS_ADDR + 0x1cu, (uint32_t)(uintptr_t)GetStdHandle(STD_OUTPUT_HANDLE));
    wr32(PROC_PARAMS_ADDR + 0x20u, (uint32_t)(uintptr_t)GetStdHandle(STD_ERROR_HANDLE));
    write_teb(FS_BASE, g_stack_top, STACK_SIZE, TLS_ARRAY);
    if (tls != 0u) {
        /* Static thread-local storage: this module is index 0. */
        uint32_t start = rd32(tls), end = rd32(tls + 4u), block = galloc(end - start + rd32(tls + 16u), 1);
        memcpy(GP(block), GP(start), end - start);
        wr32(TLS_ARRAY, block);
        wr32(rd32(tls + 8u), 0u);
        if (rd32(tls + 12u) != 0u && rd32(rd32(tls + 12u)) != 0u) {
            fprintf(stderr, "live: TLS callbacks present and not run\n");
        }
    }
    /* The DLL entry gets three arguments and a return address pushed below this. */
    g_c->r[LM_ESP] = g_entry_esp != 0u ? g_entry_esp + 16u : g_stack_top - 0x1000u;
    g_c->mode = 0u;
    g_c->status = LM_S_OK;
    live_fp_enter(g_c);
}

/* 0 not an address, 1 this image, 2 other committed memory (heap, stack, thread block), 3 another module. */
static uint8_t addr_class(uint32_t v) {
    if (v < 0x10000u) {
        return 0u;
    }
    if (v - LM_IMAGE_BASE < g_image_size) {
        return 1u;
    }
    if (v - IMPORT_BASE < g_nimp * IMPORT_STEP || v - FAKE_MODULE < g_nmod * MODULE_STEP || v - FAKE_EXE < 0x100000u) {
        return 3u;
    }
    return g_pstate[v >> 12] == PG_COMMITTED ? 2u : 0u;
}

/* A memory record as orig32.c writes it: n (key, size) pairs, then each region's bytes and one class byte per dword:
 * addr_class of the value | addr_class of the value decoded as the C runtime decodes a pointer << 2 (orig32.c's
 * decoded(): XOR with __security_cookie, then rotated right by its low five bits). */
static void write_regions(const char *path, uint32_t result, uint32_t n, const uint32_t (*region)[3]) {
    uint32_t i, a, head[6], cfg = data_dir(10u), at = cfg != 0u && rd32(cfg) >= 64u ? rd32(cfg + 60u) : 0u;
    uint32_t cookie = at != 0u ? rd32(at) : 0u;
    FILE *f = fopen(path, "wb");
    if (f == NULL) {
        die("cannot write a memory record");
    }
    memcpy(head, "LMEM", 4u);
    head[1] = LM_IMAGE_BASE;
    head[2] = result;
    head[3] = GetCurrentProcessId();
    head[4] = GetCurrentThreadId();
    head[5] = n;
    fwrite(head, sizeof head, 1u, f);
    for (i = 0u; i < n; ++i) {
        fwrite(region[i], 4u, 2u, f); /* key, size */
    }
    for (i = 0u; i < n; ++i) {
        fwrite(GP(region[i][2]), 1u, region[i][1], f);
        for (a = 0u; a < region[i][1]; a += 4u) {
            uint32_t v = rd32(region[i][2] + a);
            fputc(addr_class(v) | addr_class(_rotr(v ^ cookie, (int)(cookie & 31u))) << 2, f);
        }
    }
    fclose(f);
}

/* <prefix>.mem: the writable sections, keyed by RVA. <prefix>.heap: the --place allocations, keyed by address. */
static void write_mem(const char *prefix, uint32_t result) {
    static uint32_t region[8192][3]; /* key, size, guest address */
    uint32_t nt = LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + 0x3cu), sec = nt + 24u + (rd32(nt + 20u) & 0xffffu), i, n = 0u;
    char path[MAX_PATH + 8];
    for (i = 0u; i < (rd32(nt + 6u) & 0xffffu); ++i) {
        if ((rd32(sec + 40u * i + 36u) & IMAGE_SCN_MEM_WRITE) != 0u) {
            region[n][0] = rd32(sec + 40u * i + 12u);
            region[n][1] = rd32(sec + 40u * i + 8u) & ~3u;
            region[n++][2] = LM_IMAGE_BASE + rd32(sec + 40u * i + 12u);
        }
    }
    snprintf(path, sizeof path, "%s.mem", prefix);
    write_regions(path, result, n, region);
    for (i = n = 0u; i < g_place_i; ++i) {
        /* Only what this run allocated too and has not freed since: a page the lifted code does not have is not readable
         * here (orig32 leaves out the same). */
        uint32_t pn = g_place[i][4] >> 12, end = (g_place[i][4] + g_place[i][1] + 0xfffu) >> 12;
        while (pn < end && g_pstate[pn] == PG_COMMITTED) {
            ++pn;
        }
        if (g_place[i][0] == 0u && g_place[i][4] != 0u && (g_place[i][2] & MEM_COMMIT) != 0u && pn == end) {
            region[n][0] = region[n][2] = g_place[i][4];
            region[n++][1] = (g_place[i][1] + 0xfffu) & ~0xfffu;
        }
    }
    snprintf(path, sizeof path, "%s.heap", prefix);
    write_regions(path, result, n, region);
}

static const volatile LONG64 *g_sort_steps;
static const uint32_t *g_sort_entered;
static int cmp_entered_desc(const void *pa, const void *pb) {
    uint32_t a = *(const uint32_t *)pa, b = *(const uint32_t *)pb;
    LONG64 sa = g_sort_steps[a], sb = g_sort_steps[b];
    if (sa != sb) {
        return sa > sb ? -1 : 1;
    }
    if (g_sort_entered[a] != g_sort_entered[b]) {
        return g_sort_entered[a] > g_sort_entered[b] ? -1 : 1;
    }
    return a < b ? -1 : (a > b);
}

/* ---- probes (scripts/lift/live_probes.py) --------------------------------------------------------------------
 * Guest addresses lifted.dll counts as their instruction starts. The first hit of each prints a REACHED line at once;
 * report() prints every count. A lifted.dll built before probes existed has no live_probe_set and reports nothing. */
typedef uint32_t (*probe_set_fn)(live_probe_fn first_hit, const uint32_t **addrs, const volatile int64_t **hits);
static const uint32_t *g_probe_addrs;
static const volatile int64_t *g_probe_hits;
static uint32_t g_probe_n;

/* ---- guest memory against the 4 GiB ceiling -----------------------------------------------------------------------
 * mem_line prints one "[memory]" line: at each probe's first hit and at the game's first TIME TO FIRST FRAME line
 * (input_log). The guest's pages of its user range [VM_LO, g_vm_hi) reserved and committed now; the part of that range
 * still free and its largest free run (the largest block a VirtualAlloc can still get); the runner's process heap
 * (live_heap.c): what is carved from both ends of [HEAP_LO, HEAP_HI) now and at most, and the bytes the guest holds
 * in it; and the Direct3D bridge's shadow blocks in that heap. Read without g_lock or
 * g_heap_lock (a page or block another thread takes meanwhile may or may not be in it) and without floating point (on
 * a guest thread MXCSR is the guest's): MiB with one decimal, rounded. */
static const char *mib(char *buf, uint64_t bytes) {
    uint64_t tenths = (bytes * 10u + (1u << 19)) >> 20;
    snprintf(buf, 24u, "%llu.%llu", (unsigned long long)(tenths / 10u), (unsigned long long)(tenths % 10u));
    return buf;
}
/* Free pages of [VM_LO, g_vm_hi) and the longest run of them. */
static void vm_free_pages(uint32_t *free_pages, uint32_t *largest) {
    uint32_t pn, run = 0u;
    *free_pages = *largest = 0u;
    for (pn = VM_LO >> 12; pn < g_vm_hi >> 12; ++pn) {
        run = g_pstate[pn] == PG_FREE ? run + 1u : 0u;
        *free_pages += run != 0u;
        *largest = run > *largest ? run : *largest;
    }
}
static void mem_line(const char *where) {
    char b[11][24];
    uint32_t free_pages, largest;
    d3d11_bridge_shadows_t sh;
    LARGE_INTEGER freq;
    vm_free_pages(&free_pages, &largest);
    d3d11_bridge_shadows(&sh);
    QueryPerformanceFrequency(&freq);
    printf("[memory] %s: guest %s MiB reserved, %s MiB committed; %s MiB of %s MiB free, the largest free run %s MiB; "
           "runner heap %s MiB carved of %s MiB (%s MiB at most), %s MiB held; Direct3D shadows %s MiB; file views %llu, "
           "%s MiB copied, %llu ms in MapViewOfFile(Ex) under g_lock\n", where,
           mib(b[0], g_vm_reserved << 12), mib(b[1], g_vm_committed << 12), mib(b[2], (uint64_t)free_pages << 12),
           mib(b[3], (uint64_t)(g_vm_hi - VM_LO)), mib(b[4], (uint64_t)largest << 12),
           mib(b[5], (uint64_t)(g_heap_top - HEAP_LO) + (HEAP_HI - g_big_lo)), mib(b[6], HEAP_HI - HEAP_LO),
           mib(b[10], g_heap_carved_peak), mib(b[7], g_heap_live), mib(b[8], sh.mirror_bytes + sh.map_bytes),
           (unsigned long long)g_view_n, mib(b[9], g_view_copied),
           (unsigned long long)(g_view_shim_ticks * 1000u / (uint64_t)freq.QuadPart));
}

static void probe_first_hit(lift_ctx *c, uint32_t i) {
    LARGE_INTEGER now, freq;
    uint64_t ms;
    char where[32];
    QueryPerformanceCounter(&now);
    QueryPerformanceFrequency(&freq);
    ms = (uint64_t)(now.QuadPart - g_started.QuadPart) * 1000u / (uint64_t)freq.QuadPart; /* no FPU: the guest's MXCSR */
    printf("REACHED: guest address %08x, first at %llu.%03llu s, thread %lu%s\n", g_probe_addrs[i],
           (unsigned long long)(ms / 1000u), (unsigned long long)(ms % 1000u), GetCurrentThreadId(),
           c == g_main_ctx ? " (main)" : "");
    snprintf(where, sizeof where, "probe %08x", g_probe_addrs[i]);
    mem_line(where);
    fflush(stdout);
    if (g_stop_after_on && !g_stop_after.is_log && g_probe_addrs[i] == g_stop_after.addr) {
        char what[32];
        snprintf(what, sizeof what, "guest address %08x", g_probe_addrs[i]);
        stop_after_arm("", what);
    }
}

static void probes_init(void) {
    probe_set_fn set = (probe_set_fn)GetProcAddress(GetModuleHandleA("lifted.dll"), "live_probe_set");
    if (set != NULL) {
        g_probe_n = set(probe_first_hit, &g_probe_addrs, &g_probe_hits);
    }
}

/* --max-seconds: a host thread (no guest context) that ends the run the way --max-frames does once the limit has
 * passed: every guest thread leaves at its next import call and report() still runs, so the log keeps its counts. */
static DWORD WINAPI time_limit_thread(LPVOID unused) {
    (void)unused;
    if (WaitForSingleObject(g_stop_event, (DWORD)(g_max_seconds * 1000ull)) == WAIT_TIMEOUT) {
        last_frame_first();
        _InterlockedExchange(&g_time_limit_hit, 1);
        _InterlockedExchange(&g_stopping, 1);
        SetEvent(g_stop_event);
    }
    return 0u;
}

/* --stop-file: a host thread that looks for the file once a second and, when it is there, ends the run the way
 * --max-seconds does (a driver's clean stop: the report is printed and the exit code is 0), so that a launcher
 * watching what live.exe cannot see (battle_ticks.py: the battle's last tick log, a line of the run's output) can end
 * the run with its report. */
static DWORD WINAPI stop_file_thread(LPVOID unused) {
    (void)unused;
    while (WaitForSingleObject(g_stop_event, 1000u) == WAIT_TIMEOUT) {
        if (GetFileAttributesA(g_stop_file) != INVALID_FILE_ATTRIBUTES) {
            LARGE_INTEGER now, freq;
            QueryPerformanceCounter(&now);
            QueryPerformanceFrequency(&freq);
            g_stop_file_ms = (uint64_t)(now.QuadPart - g_started.QuadPart) * 1000u / (uint64_t)freq.QuadPart;
            last_frame_first();
            _InterlockedExchange(&g_stop_file_hit, 1);
            _InterlockedExchange(&g_stopping, 1);
            SetEvent(g_stop_event);
            break;
        }
    }
    return 0u;
}

static int cmp_u64(const void *pa, const void *pb) {
    uint64_t a = *(const uint64_t *)pa, b = *(const uint64_t *)pb;
    return a < b ? -1 : (a > b);
}

/* The times between consecutive Presents (g_frame_qpc): their median and 95th percentile (nearest rank). */
static void report_frame_times(void) {
    LARGE_INTEGER freq;
    uint64_t n = (uint64_t)g_present_count, k, m = 0u, *d;
    if (n > FRAME_STAMPS) n = FRAME_STAMPS;
    d = n > 1u ? malloc((size_t)(n - 1u) * sizeof *d) : NULL;
    for (k = 1u; d != NULL && k < n; ++k) {
        if (g_frame_qpc[k - 1u] != 0 && g_frame_qpc[k] > g_frame_qpc[k - 1u]) {
            d[m++] = (uint64_t)(g_frame_qpc[k] - g_frame_qpc[k - 1u]);
        }
    }
    QueryPerformanceFrequency(&freq);
    if (m == 0u) {
        printf("frame times:                  %llu frames, too few to time\n", (unsigned long long)n);
    } else {
        qsort(d, (size_t)m, sizeof *d, cmp_u64);
        printf("frame times:                  %llu frames%s, median %.2f ms, 95th percentile %.2f ms (Present to Present)\n",
               (unsigned long long)n, (uint64_t)g_present_count > n ? " (the first ones)" : "",
               (double)d[(m - 1u) / 2u] * 1000.0 / (double)freq.QuadPart,
               (double)d[(m * 95u + 99u) / 100u - 1u] * 1000.0 / (double)freq.QuadPart);
    }
    free(d);
}

/* report()'s memory lines (see mem_line): the peaks of the run, what is left of the guest's range, the runner heap by
 * size class, the Direct3D shadows, the file views and the host process; and the names GetProcAddress handed out
 * without a shim. */
static void report_memory(void) {
    char b[8][24];
    uint32_t free_pages, largest, cls, i, n = 0u, free_blocks = 0u;
    uint64_t parked = 0u;
    LARGE_INTEGER freq;
    d3d11_bridge_shadows_t sh;
    PROCESS_MEMORY_COUNTERS_EX pmc;
    vm_free_pages(&free_pages, &largest);
    printf("guest virtual memory peak:    %llu MiB reserved, %llu MiB committed (the most at any time)\n",
           (unsigned long long)(g_vm_reserved_peak >> 8), (unsigned long long)(g_vm_committed_peak >> 8));
    printf("guest address space free:     %s MiB of %s MiB (%08x-%08x), the largest free run %s MiB\n",
           mib(b[0], (uint64_t)free_pages << 12), mib(b[1], (uint64_t)(g_vm_hi - VM_LO)), VM_LO, g_vm_hi,
           mib(b[2], (uint64_t)largest << 12));
    EnterCriticalSection(&g_heap_lock);
    printf("runner heap:                  %s MiB carved of %s MiB (%08x-%08x): %s MiB in classes from the bottom, %s MiB "
           "in whole pages from the top; %s MiB carved at most, %s MiB never carved; %s MiB held at the end, %s MiB at "
           "most\n", mib(b[0], (uint64_t)(g_heap_top - HEAP_LO) + (HEAP_HI - g_big_lo)), mib(b[1], HEAP_HI - HEAP_LO),
           HEAP_LO, HEAP_HI, mib(b[2], g_heap_top - HEAP_LO), mib(b[3], HEAP_HI - g_big_lo), mib(b[4], g_heap_carved_peak),
           mib(b[5], (HEAP_HI - HEAP_LO) - g_heap_carved_peak), mib(b[6], g_heap_live), mib(b[7], g_heap_live_peak));
    printf("runner heap pages:            %u blocks in use %s MiB, %u free runs %s MiB (blocks over %u bytes with the "
           "header)\n", g_big_used_n, mib(b[0], g_big_used_bytes), g_big_free_n, mib(b[1], g_big_free_bytes), HEAP_PAGED);
    printf("runner heap blocks:           ");
    for (cls = 0u; cls < 32u; ++cls) {
        if (g_heap_used_n[cls] != 0u || g_heap_free_n[cls] != 0u) {
            printf("%s2^%u %u in use, %u free", n++ != 0u ? "; " : "", cls, g_heap_used_n[cls], g_heap_free_n[cls]);
            free_blocks += g_heap_free_n[cls];
            parked += (uint64_t)g_heap_free_n[cls] << cls;
        }
    }
    printf("%s\nrunner heap free lists:       %s MiB in %u blocks of the classes, %s MiB in %u runs of pages\n",
           n != 0u ? "" : "none", mib(b[0], parked), free_blocks, mib(b[1], g_big_free_bytes), g_big_free_n);
    LeaveCriticalSection(&g_heap_lock);
    d3d11_bridge_shadows(&sh);
    printf("Direct3D shadows:             %u mirrors %s MiB, at most %s MiB; maps' own %s MiB, at most %s MiB\n", sh.mirrors,
           mib(b[0], sh.mirror_bytes), mib(b[1], sh.mirror_peak), mib(b[2], sh.map_bytes), mib(b[3], sh.map_peak));
    QueryPerformanceFrequency(&freq);
    printf("file views:                   %llu mapped, %s MiB copied in %llu ms; MapViewOfFile(Ex) %llu ms in all, under "
           "g_lock; %s MiB mapped at the end, %s MiB at most\n", (unsigned long long)g_view_n, mib(b[0], g_view_copied),
           (unsigned long long)(g_view_copy_ticks * 1000u / (uint64_t)freq.QuadPart),
           (unsigned long long)(g_view_shim_ticks * 1000u / (uint64_t)freq.QuadPart), mib(b[1], g_view_bytes),
           mib(b[2], g_view_bytes_peak));
    memset(&pmc, 0, sizeof pmc);
    if (GetProcessMemoryInfo(GetCurrentProcess(), (PROCESS_MEMORY_COUNTERS *)&pmc, sizeof pmc)) {
        printf("host process:                 %s MiB committed, at most %s MiB; working set at most %s MiB\n",
               mib(b[0], pmc.PrivateUsage), mib(b[1], pmc.PeakPagefileUsage), mib(b[2], pmc.PeakWorkingSetSize));
    }
    for (i = 0u, n = 0u; i < g_nimp; ++i) {
        n += g_imp[i].looked_up;
    }
    printf("GetProcAddress, no shim:      %u names%s", n, n != 0u ? ":" : "");
    for (i = 0u; i < g_nimp; ++i) {
        if (g_imp[i].looked_up) {
            printf(" %s!%s (%llu calls)", g_imp[i].dll, g_imp[i].name, (unsigned long long)g_imp[i].calls);
        }
    }
    printf("\n");
}

/* --cov-out: for every function control entered or that has a reached instruction, in table order,
 *   F <entry> <n_insn> <n_reached> <bitmap hex>
 *   E <entry> <times entered>
 * with the bitmap as the trial runner's coverage file writes it (docs/lifted_tier.md): bit k (byte k / 8, bit k % 8) is
 * the function's k-th instruction in ascending address order, "-" for a function without instructions. cov and entered
 * are the snapshot report() counted, so the F lines' reached sum to its "distinct instructions reached" and the E lines
 * with a count other than 0 number its "functions executed". Times entered are not exact: threads add to them
 * unlocked, and a count wraps at 2^32 (the F line still lists the function). */
static void cov_write(const uint8_t *cov, const uint32_t *entered, uint32_t fns, uint64_t insns) {
    FILE *f = fopen(g_cov_out, "wb");
    uint32_t i, k;
    if (f == NULL) {
        printf("coverage file:                cannot write %s\n", g_cov_out);
        return;
    }
    setvbuf(f, NULL, _IOFBF, 1u << 20);
    fprintf(f, "# live.exe --cov-out; bitmaps as the trial runner's coverage file (docs/lifted_tier.md)\n"
               "# functions executed %u of %u; distinct instructions reached %llu of %llu\n",
            fns, g_core->n_fns, (unsigned long long)insns, (unsigned long long)g_cov_off[g_core->n_fns]);
    for (i = 0u; i < g_core->n_fns; ++i) {
        const uint8_t *c = cov + g_cov_off[i];
        uint32_t n = g_cov_off[i + 1u] - g_cov_off[i], reached = 0u;
        for (k = 0u; k < n; ++k) {
            reached += c[k];
        }
        if (entered[i] == 0u && reached == 0u) {
            continue;
        }
        fprintf(f, "F %08x %u %u ", g_core->fns[i].entry, n, reached);
        for (k = 0u; k < n; k += 8u) {
            uint32_t byte = 0u, bit;
            for (bit = 0u; bit < 8u && k + bit < n; ++bit) {
                byte |= (uint32_t)(c[k + bit] != 0u) << bit;
            }
            fprintf(f, "%02x", byte);
        }
        fprintf(f, "%s\nE %08x %u\n", n == 0u ? "-" : "", g_core->fns[i].entry, entered[i]);
    }
    if (fclose(f) != 0) {
        printf("coverage file:                cannot write %s\n", g_cov_out);
        return;
    }
    printf("coverage file:                %s\n", g_cov_out);
}

/* port/native/live_native.c: calls at each stand-in's entry while they are on, run natively and handed back; with
 * --native-capture, calls at each entry, records written and sampled calls not recorded; for 0x1156d710 (whose
 * entries are its resume points) where its runs ended, the texels read and the pushes made. */
#define LIVE_NATIVE_N 3
static const char *const g_native_names[LIVE_NATIVE_N] = {"1156a650", "1018ce70", "1156d710"};
void live_native_counts(uint64_t out[2 * LIVE_NATIVE_N]);
void live_native_capture_counts(uint64_t calls[LIVE_NATIVE_N], uint64_t written[LIVE_NATIVE_N], uint64_t skipped[LIVE_NATIVE_N]);
void live_native_tiles_stats(uint64_t out[6]);
int live_native_skip(uint32_t entry);
static int g_native_on = 1;           /* --native 0|1: the native stand-ins (live_native_set), on unless 0 */
static char g_native_skip[64];        /* --native-skip ENTRY (repeatable): those stand-ins off while the others run */
/* Admitted stand-ins that stay off unless --native-on names them. 0x1156d710 (the owner's decision, 2026-12-01): on
 * the Pydna replay's ticks 280-387 it gave 13.53 fps against 10.59 but 6.37 ticks/s against 8.79 (lane p-native's
 * bench, means of 2 exclusive runs each); why faster frames give fewer ticks is not known (lane p-perf's guarded
 * mirrors show the same trade), so the battle's game time keeps the lifted body until it is. */
static const uint32_t g_native_default_off[] = {0x1156d710u};
static char g_native_on_list[64];     /* --native-on ENTRY (repeatable): default-off stand-ins run */
static char g_native_off_default[64]; /* the default-off stand-ins left off in this run, for the report */
static char g_native_capture[MAX_PATH]; /* --native-capture FILE */

static void report(int stopped) {
    uint32_t i, fns = 0u, shimmed = 0u, running = 0u;
    uint64_t insns = 0u, total = g_cov_off[g_core->n_fns], ended_steps, running_steps = 0u, workers_ended;
    /* With --cov-out the counts and the file come from one copy: guest threads can still be running. */
    uint8_t *cov_copy = g_cov_out[0] != '\0' ? malloc((size_t)total + 1u) : NULL;
    uint32_t *entered_copy = cov_copy != NULL ? malloc((size_t)g_core->n_fns * sizeof *entered_copy) : NULL;
    const uint8_t *cov = g_cov;
    const uint32_t *entered = g_entered;
    uint64_t main_steps = g_main_ctx != NULL ? g_main_ctx->steps : 0ull, total_steps;
    uint64_t total_transfers = g_thread_transfers + (uint64_t)g_other_transfers;
    AcquireSRWLockShared(&g_workers_lock); /* a worker that ends meanwhile is counted once */
    for (; running < g_nworkers; ++running) {
        running_steps += g_workers[running]->steps;
    }
    ended_steps = (uint64_t)g_other_steps;
    workers_ended = g_workers_ended;
    ReleaseSRWLockShared(&g_workers_lock);
    total_steps = main_steps + ended_steps + running_steps;
    if (entered_copy != NULL) {
        memcpy(cov_copy, g_cov, (size_t)total);
        memcpy(entered_copy, g_entered, (size_t)g_core->n_fns * sizeof *entered_copy);
        cov = cov_copy;
        entered = entered_copy;
    }
    for (i = 0u; i < g_core->n_fns; ++i) {
        fns += entered[i] != 0u;
    }
    for (i = 0u; i < total; ++i) {
        insns += cov[i];
    }
    for (i = 0u; i < g_static_imports; ++i) {
        shimmed += g_imp[i].sh != NULL;
    }
    if (g_frame_limit_hit != 0 && g_stop[0] == '\0') {
        printf("REACHED: rendered %llu frames (stopped at --max-frames %llu)\n",
               (unsigned long long)g_present_count, (unsigned long long)g_max_frames);
    } else if (g_time_limit_hit != 0 && g_stop[0] == '\0') {
        printf("REACHED: ran %llu s, %llu frames presented (stopped at --max-seconds %llu)\n",
               (unsigned long long)g_max_seconds, (unsigned long long)g_present_count, (unsigned long long)g_max_seconds);
    } else if (g_event_stop_hit != 0 && g_stop[0] == '\0') {
        printf("REACHED: stopped %u s after %s, %llu frames presented (--stop-after)\n", g_stop_after.seconds,
               g_stop_after_what, (unsigned long long)g_present_count);
    } else if (g_stop_file_hit != 0 && g_stop[0] == '\0') {
        printf("REACHED: stop file seen after %llu.%03llu s, %llu frames presented (--stop-file %s)\n",
               (unsigned long long)(g_stop_file_ms / 1000u), (unsigned long long)(g_stop_file_ms % 1000u),
               (unsigned long long)g_present_count, g_stop_file);
    } else if (stopped || g_stopping != 0) {
        const uint32_t *rr = g_stopping != 0 ? g_stop_r : g_c->r;
        uint32_t reip = g_stopping != 0 ? g_stop_eip : g_c->eip;
        const uint32_t *ring = g_stopping != 0 ? g_stop_ring : g_ring;
        uint64_t rt = g_stopping != 0 ? g_stop_transfers : g_thread_transfers;
        printf("STOP: %s\n", g_stop);
        if (g_stopping != 0 && g_stop_thread != (long)GetCurrentThreadId()) {
            printf("  stopped on worker thread %ld\n", g_stop_thread);
        }
        printf("  eip=%08x eax=%08x ecx=%08x edx=%08x ebx=%08x esp=%08x ebp=%08x esi=%08x edi=%08x\n", reip,
               rr[0], rr[1], rr[2], rr[3], rr[4], rr[5], rr[6], rr[7]);
        printf("  last transfers:");
        for (i = 0u; i < RING && i < rt; ++i) {
            printf(" %08x", ring[(rt - 1u - i) % RING]);
        }
        printf("\n");
    }
    printf("instructions executed:        %llu\n", (unsigned long long)total_steps);
    printf("instructions by thread:       main %llu; %llu workers ended, %llu; %u workers running, %llu\n",
           (unsigned long long)main_steps, (unsigned long long)workers_ended, (unsigned long long)ended_steps, running,
           (unsigned long long)running_steps);
    if (g_started.QuadPart != 0) {
        LARGE_INTEGER now, freq;
        double seconds;
        QueryPerformanceCounter(&now);
        QueryPerformanceFrequency(&freq);
        seconds = (double)(now.QuadPart - g_started.QuadPart) / (double)freq.QuadPart;
        printf("run time:                     %.2f s, %.1f million instructions per second (shims included)\n", seconds,
               seconds > 0.0 ? (double)total_steps / seconds / 1e6 : 0.0);
    }
    printf("control transfers:            %llu\n", (unsigned long long)total_transfers);
    printf("functions executed:           %u of %u\n", fns, g_core->n_fns);
    printf("distinct instructions reached: %llu of %llu\n", (unsigned long long)insns, (unsigned long long)total);
    if (g_cov_out[0] != '\0') {
        if (entered_copy != NULL) {
            cov_write(cov, entered, fns, insns);
        } else {
            printf("coverage file:                not written, out of memory\n");
        }
    }
    free(cov_copy);
    free(entered_copy);
    printf("static imports with a shim:   %u of %u\n", shimmed, g_static_imports);
    printf("frames presented:             %llu, %llu of them answered DXGI_STATUS_OCCLUDED (the window's content not "
           "visible)\n", (unsigned long long)g_present_count, (unsigned long long)g_present_occluded);
    printf("frames in the background:     %llu of them made while the game's window was not the foreground one\n",
           (unsigned long long)g_present_background);
    report_frame_times();
    if (g_client_first.right > 0) {
        RECT now = {0, 0, 0, 0};
        if (g_main_hwnd != NULL) GetClientRect(g_main_hwnd, &now);
        printf("client area:                  %ldx%ld at the first Present, %ldx%ld at the end\n", g_client_first.right,
               g_client_first.bottom, now.right, now.bottom);
    }
    {
        char at_end[sizeof g_display_at_start];
        display_modes(at_end, sizeof at_end);
        g_display_changed = strcmp(at_end, g_display_at_start) != 0;
        if (g_display_changed) {
            printf("display mode:                 CHANGED during the run: %s at the start, %s at the end\n",
                   g_display_at_start, at_end);
        } else {
            printf("display mode:                 %s at the start and at the end\n", at_end);
        }
        printf("display mode requests:        %u answered without a change (d3d11 bridge %u, ChangeDisplaySettingsW %ld)\n",
               d3d11_bridge_display_refusals() + (uint32_t)g_display_ignored, d3d11_bridge_display_refusals(),
               (long)g_display_ignored);
    }
    if (g_d3d11_check) {
        uint64_t k[D3D11_BRIDGE_CHECK_STATS];
        d3d11_bridge_check_stats(k);
        printf("d3d11 checked Unmaps:         %llu compared (%llu bytes), %llu with bytes that differ (%llu bytes), %llu not compared\n",
               (unsigned long long)k[0], (unsigned long long)k[1], (unsigned long long)k[2], (unsigned long long)k[3],
               (unsigned long long)k[4]);
    }
    {
        uint64_t n[2 * LIVE_NATIVE_N], t[6];
        int k;
        live_native_counts(n);
        live_native_tiles_stats(t);
        printf("native stand-ins:             %s: ", g_native_on ? "on" : "off (--native 0)");
        for (k = 0; k < LIVE_NATIVE_N; ++k) {
            printf("%s%s ran %llu, handed back %llu", k != 0 ? "; " : "", g_native_names[k], (unsigned long long)n[2 * k],
                   (unsigned long long)n[2 * k + 1]);
        }
        printf(" (calls at their entry while on)\n");
        if (g_native_skip[0] != '\0') {
            printf("native stand-ins skipped:     %s (--native-skip)\n", g_native_skip);
        }
        if (g_native_off_default[0] != '\0') {
            printf("native stand-ins off:         %s (off by default; --native-on <entry> runs it)\n", g_native_off_default);
        }
        printf("native 1156d710 runs:         ended %llu at the last row, %llu at a push the array grows for, %llu at a push "
               "the checks refused, %llu at a count the checks refused; %llu texels read, %llu pushes made\n",
               (unsigned long long)t[0], (unsigned long long)t[1], (unsigned long long)t[2], (unsigned long long)t[3],
               (unsigned long long)t[4], (unsigned long long)t[5]);
        if (g_native_capture[0] != '\0') {
            uint64_t calls[LIVE_NATIVE_N], written[LIVE_NATIVE_N], skipped[LIVE_NATIVE_N];
            live_native_capture_counts(calls, written, skipped);
            printf("native capture:               ");
            for (k = 0; k < LIVE_NATIVE_N; ++k) {
                printf("%s%s %llu calls, %llu recorded, %llu not recorded", k != 0 ? "; " : "", g_native_names[k],
                       (unsigned long long)calls[k], (unsigned long long)written[k], (unsigned long long)skipped[k]);
            }
            printf("; %s\n", g_native_capture);
        }
    }
    printf("guest heap:                   %llu allocations, %llu bytes live\n", (unsigned long long)g_heap_allocs,
           (unsigned long long)g_heap_live);
    printf("guest virtual memory:         %llu MiB reserved, %llu MiB committed\n", (unsigned long long)(g_vm_reserved >> 8),
           (unsigned long long)(g_vm_committed >> 8));
    report_memory();
    if (g_nsurvey != 0u) {
        printf("SURVEY RUN, NOT EXECUTION: %llu calls to %u imports without a shim returned 0. In first-call order:\n",
               (unsigned long long)g_survey_calls, g_nsurvey);
        for (i = 0u; i < g_nsurvey; ++i) {
            const import *im = &g_imp[g_survey_hits[i]];
            printf("  %s!%s x%llu\n", im->dll, im->name, (unsigned long long)im->calls);
        }
    }
    printf("imports called:");
    for (i = 0u; i < g_nimp; ++i) {
        if (g_imp[i].calls != 0u && g_imp[i].sh != NULL) {
            printf(" %s=%llu", g_imp[i].name, (unsigned long long)g_imp[i].calls);
        }
    }
    printf("\n");
    report_window();
    if (g_probe_addrs != NULL) {
        printf("probe hits:                  %s", g_probe_n == 0u ? " none built in" : "");
        for (i = 0u; i < g_probe_n; ++i) {
            printf(" %08x=%lld", g_probe_addrs[i], (long long)g_probe_hits[i]);
        }
        printf("\n");
    }
    if (g_profile_top > 0u) {
        uint32_t *idx = malloc((size_t)g_core->n_fns * sizeof *idx);
        if (idx != NULL) {
            uint32_t n = 0u, show;
            uint64_t cum_steps = 0ull;
            double denom = total_steps != 0ull ? (double)total_steps : 1.0;
            for (i = 0u; i < g_core->n_fns; ++i) {
                if (g_entered[i] != 0u || g_fn_steps[i] != 0) {
                    idx[n++] = i;
                }
            }
            g_sort_steps = g_fn_steps;
            g_sort_entered = g_entered;
            qsort(idx, n, sizeof *idx, cmp_entered_desc);
            show = g_profile_top < n ? g_profile_top : n;
            for (i = 0u; i < show; ++i) {
                uint32_t f = idx[i];
                uint64_t fs = (uint64_t)g_fn_steps[f];
                const lift_fn_entry *fe = &g_core->fns[f];
                cum_steps += fs;
                printf("[profile-top] 0x%08x steps=%llu (%.2f%%, cum=%.2f%%) entries=%u n_insn=%u\n",
                       fe->entry, (unsigned long long)fs, 100.0 * (double)fs / denom,
                       100.0 * (double)cum_steps / denom, g_entered[f], fe->n_insn);
            }
            free(idx);
        }
    }
}

/* --record-stop: the main thread is about to run the address, with top on top of its stack (for a function entry,
 * the caller's return address), which the memory record holds in place of a result; or the run ended without getting
 * there (0xffffffff). The records end here; at the address the process ends too, as orig32's does there. */
static void record_end(uint32_t top) {
    fclose(g_rec);
    g_rec = NULL;
    fclose(g_rec_res);
    g_rec_res = NULL;
    write_mem(g_record_path, top);
    if (top != 0xffffffffu) {
        printf("REACHED: --record-stop %08x on the main thread, called from %08x\n", g_record_stop, top);
        report(0);
        fflush(NULL);
        TerminateProcess(GetCurrentProcess(), g_display_changed ? 1u : 0u);
    }
}

static void parse_input_spec(const char *spec) {
    char bad[256] = "";
    const char *err = inp_parse(&g_inp, spec, bad, sizeof bad);
    if (err != NULL) {
        fprintf(stderr, "live: --input entry \"%s\": %s\n%s", bad, err, INP_USAGE);
        exit(2);
    }
}

static void parse_shots_spec(const char *spec) {
    char *buf = _strdup(spec), *tok, *ctx = NULL;
    if (buf == NULL) die("out of memory");
    for (tok = strtok_s(buf, ";", &ctx); tok != NULL; tok = strtok_s(NULL, ";", &ctx)) {
        char *colon = strchr(tok, ':');
        if (colon == NULL) die("bad --screenshots entry");
        if (g_shot_n >= SHOTS_MAX) die("too many --screenshots entries");
        *colon = '\0';
        g_shots[g_shot_n].group = 0u;
        if (strncmp(tok, "on", 2u) == 0) {
            char *plus;
            g_shots[g_shot_n].group = (uint32_t)strtoul(tok + 2, &plus, 10);
            if (*plus != '+' || g_shots[g_shot_n].group == 0u || g_shots[g_shot_n].group > INP_TRIGGERS)
                die("bad --screenshots entry (onK+F: K an on: entry of --input, from 1)");
            tok = plus + 1;
        }
        g_shots[g_shot_n].frame = strtoull(tok, NULL, 0);
        GetFullPathNameA(colon + 1, sizeof g_shots[g_shot_n].path, g_shots[g_shot_n].path, NULL);
        g_shots[g_shot_n].taken = 0;
        ++g_shot_n;
    }
    free(buf);
}

int main(int argc, char **argv) {
    const char *image = NULL;
    uint32_t i, off = 0u, args[3] = {LM_IMAGE_BASE, DLL_PROCESS_ATTACH, 0u};
    wchar_t wide[2048];
    char cmd[2048] = "", record[MAX_PATH] = "", path[MAX_PATH + 8];
    uint32_t record_stop = 0u;
    int stopped;

    /* stdout in a pipe or a file is fully buffered by the C runtime (it has no line buffering: _IOLBF is _IOFBF),
     * so a kill or a hang would lose the runner's last lines. Unbuffered, each printf is one write. stderr, where the
     * guest's messages go, is unbuffered already. */
    setvbuf(stdout, NULL, _IONBF, 0);
    display_start();
    InitializeCriticalSection(&g_lock);
    InitializeCriticalSection(&g_heap_lock);
    InitializeCriticalSection(&g_loader_lock);
    InitializeCriticalSection(&g_stop_lock);
    InitializeCriticalSection(&g_win_lock);
    g_stop_event = CreateEventA(NULL, TRUE, FALSE, NULL);

    for (i = 1; i + 1u < (uint32_t)argc; i += 2u) {
        if (strcmp(argv[i], "--image") == 0) {
            image = argv[i + 1];
        } else if (strcmp(argv[i], "--game-dir") == 0) {
            snprintf(g_game_dir, sizeof g_game_dir, "%s", argv[i + 1]);
        } else if (strcmp(argv[i], "--max-insns") == 0) {
            g_max_insns = strtoull(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--max-frames") == 0) {
            g_max_frames = strtoull(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--max-seconds") == 0) {
            g_max_seconds = strtoull(argv[i + 1], NULL, 0);
            if (g_max_seconds > 86400ull) die("--max-seconds: at most 86400");
        } else if (strcmp(argv[i], "--stop-after") == 0) {
            const char *err = inp_parse_stop_after(argv[i + 1], &g_stop_after);
            if (err != NULL) {
                fprintf(stderr, "live: --stop-after \"%s\": %s\n%s", argv[i + 1], err, INP_STOP_USAGE);
                exit(2);
            }
            g_stop_after_on = 1;
        } else if (strcmp(argv[i], "--stop-file") == 0) {
            if (GetFullPathNameA(argv[i + 1], sizeof g_stop_file, g_stop_file, NULL) == 0u) die("--stop-file: not a path");
        } else if (strcmp(argv[i], "--screenshot") == 0) {
            GetFullPathNameA(argv[i + 1], sizeof g_screenshot_path, g_screenshot_path, NULL);
        } else if (strcmp(argv[i], "--screenshot-frame") == 0) {
            g_screenshot_frame = strtoull(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--screenshots") == 0) {
            parse_shots_spec(argv[i + 1]);
        } else if (strcmp(argv[i], "--last-frame") == 0) {
            if (GetFullPathNameA(argv[i + 1], sizeof g_last_frame_path, g_last_frame_path, NULL) == 0u) die("--last-frame: not a path");
            g_last_frame_done = CreateEventA(NULL, TRUE, FALSE, NULL);
        } else if (strcmp(argv[i], "--input") == 0) {
            parse_input_spec(argv[i + 1]);
        } else if (strcmp(argv[i], "--log-d3d-fail") == 0) {
            g_log_d3d_fail = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--profile-top") == 0) {
            g_profile_top = (uint32_t)strtoul(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--native") == 0) {
            if (strcmp(argv[i + 1], "0") != 0 && strcmp(argv[i + 1], "1") != 0) die("--native: 0 (off) or 1 (on, the default)");
            g_native_on = argv[i + 1][0] == '1';
        } else if (strcmp(argv[i], "--native-skip") == 0) {
            uint32_t entry = (uint32_t)strtoul(argv[i + 1], NULL, 16);
            if (!live_native_skip(entry)) die("--native-skip: not a stand-in's entry (1156a650, 1018ce70, 1156d710)");
            if (strlen(g_native_skip) + 10u < sizeof g_native_skip) {
                sprintf(g_native_skip + strlen(g_native_skip), "%s%08x", g_native_skip[0] != '\0' ? " " : "", entry);
            }
        } else if (strcmp(argv[i], "--native-on") == 0) {
            uint32_t entry = (uint32_t)strtoul(argv[i + 1], NULL, 16);
            if (strlen(g_native_on_list) + 10u < sizeof g_native_on_list) {
                sprintf(g_native_on_list + strlen(g_native_on_list), " %08x ", entry);
            }
        } else if (strcmp(argv[i], "--native-capture") == 0) {
            GetFullPathNameA(argv[i + 1], sizeof g_native_capture, g_native_capture, NULL); /* before the game directory */
        } else if (strcmp(argv[i], "--cov-out") == 0) {
            GetFullPathNameA(argv[i + 1], sizeof g_cov_out, g_cov_out, NULL); /* before the game directory is entered */
        } else if (strcmp(argv[i], "--import-times") == 0) {
            g_window_from = strtoull(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--d3d11-check-unmaps") == 0) {
            g_d3d11_check = atoi(argv[i + 1]) != 0;
            d3d11_bridge_check_unmaps(g_d3d11_check);
        } else if (strcmp(argv[i], "--trace") == 0) {
            g_trace = strtoull(argv[i + 1], NULL, 0);
        } else if (strcmp(argv[i], "--survey") == 0) {
            load_signatures(argv[i + 1]);
        } else if (strcmp(argv[i], "--selftest-reenter") == 0) {
            g_reenter_test = atoi(argv[i + 1]); /* a nested guest call before every import call */
        } else if (strcmp(argv[i], "--selftest-eh") == 0) {
            g_eh_test_at = argv[i + 1]; /* import name: the exception self-test runs at its first call */
        } else if (strcmp(argv[i], "--guest-faults") == 0) {
            g_guest_faults = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--page-protections") == 0) {
            g_page_prot = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--log-exceptions") == 0) {
            g_log_exceptions = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--allow-writes") == 0) {
            g_allow_writes = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--dpi-aware") == 0) {
            /* read by display_start */
        } else if (strcmp(argv[i], "--front") == 0) {
            g_front_ask = atoi(argv[i + 1]);
        } else if (strcmp(argv[i], "--profile") == 0) {
            CreateDirectoryA(argv[i + 1], NULL);
            GetFullPathNameA(argv[i + 1], sizeof g_profile, g_profile, NULL);
        } else if (strcmp(argv[i], "--place") == 0) {
            FILE *f = fopen(argv[i + 1], "rb");
            g_place = malloc(8192u * sizeof *g_place);
            if (f == NULL || g_place == NULL) {
                die("cannot read the --place file");
            }
            g_place_n = (uint32_t)fread(g_place, sizeof *g_place, 8192u, f);
            fclose(f);
        } else if (strcmp(argv[i], "--record") == 0) {
            GetFullPathNameA(argv[i + 1], sizeof record, record, NULL);
        } else if (strcmp(argv[i], "--record-stop") == 0) {
            record_stop = (uint32_t)strtoul(argv[i + 1], NULL, 16);
        } else if (strcmp(argv[i], "--mirror") == 0) {
            /* orig32's .env file: executable path; command line; stack base and ESP at the DLL entry (hex). */
            FILE *f = fopen(argv[i + 1], "rb");
            if (f == NULL || fgets(g_exe_path, sizeof g_exe_path, f) == NULL || fgets(cmd, sizeof cmd, f) == NULL
                || fscanf(f, "%x %x", &g_stack_top, &g_entry_esp) != 2) {
                die("cannot read the --mirror file");
            }
            /* A fourth line when orig32 ran entry_point: its launcher's blocks, the second block's size and ESP at
             * entry_point (hex). */
            g_launch_mirror = fscanf(f, "%x %x %x %x", &g_launch_blocks[0], &g_launch_blocks[1], &g_launch_blocks[2],
                                     &g_launch_blocks[3]) == 4;
            fclose(f);
            g_exe_path[strcspn(g_exe_path, "\r\n")] = '\0';
            cmd[strcspn(cmd, "\r\n")] = '\0';
            g_vm_hi = VM_HI_2G;
        }
    }
    if (image == NULL) {
        die("usage: live --image <image.bin> [--game-dir <dir>] [--max-insns <n>] [--max-frames <n>] [--max-seconds <s>]\n"
            "            [--stop-after SPEC[+S]] [--stop-file <path>] [--trace <n>] [--input <events>] [--cov-out <file>]\n"
            "  --stop-file <path>     end the run cleanly within a second of a file of that path appearing (it must not\n"
            "                        exist at the start)\n"
            "  --last-frame <path>    when --stop-after, --stop-file or --max-seconds ends the run, save the next frame\n"
            "                        presented to this .bmp first (waiting at most 10 s for it)\n"
            "  --native 0|1           the native stand-ins of port/native/ off or on (the default)\n"
            "  --native-skip <entry>  that stand-in off while the others run (repeatable; hex entry, e.g. 1156d710)\n"
            "  --native-on <entry>    run a stand-in that is off by default (repeatable; 1156d710 is)\n"
            "  --native-capture <path>  record sampled calls at the stand-ins' entries (port/native/native_cases.h)\n"
            INP_STOP_USAGE
            INP_USAGE);
    }
    if (GetFullPathNameA(g_game_dir, sizeof path, path, NULL) != 0u) {
        strcpy(g_game_dir, path);
    }

    g_core = live_core_get();
    live_native_set(g_native_on);
    {
        size_t k;
        for (k = 0u; k < sizeof g_native_default_off / sizeof g_native_default_off[0]; ++k) {
            char key[16];
            sprintf(key, " %08x ", g_native_default_off[k]);
            if (strstr(g_native_on_list, key) == NULL && live_native_skip(g_native_default_off[k])) {
                sprintf(g_native_off_default + strlen(g_native_off_default), "%s%08x", g_native_off_default[0] != '\0' ? " " : "",
                        g_native_default_off[k]);
            }
        }
    }
    if (g_native_capture[0] != '\0' && !live_native_capture_open(g_native_capture)) {
        die("--native-capture: cannot create the file");
    }
    probes_init();
    if (g_stop_after_on && !g_stop_after.is_log) {
        uint32_t k;
        for (k = 0u; k < g_probe_n && g_probe_addrs[k] != g_stop_after.addr; ++k) {
        }
        if (k == g_probe_n) {
            fprintf(stderr, "live: --stop-after %08x: not a probe built into this lifted.dll; its probes:", g_stop_after.addr);
            for (k = 0u; k < g_probe_n; ++k) {
                fprintf(stderr, " %08x", g_probe_addrs[k]);
            }
            fprintf(stderr, "%s\n", g_probe_n == 0u ? " none" : "");
            exit(2);
        }
    }
    g_main_ctx = g_c = lift_ctx_create();
    g_pt = g_c->pt;
    {
        HMODULE lifted = NULL;
        const IMAGE_NT_HEADERS64 *nt;
        if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                                (LPCWSTR)(uintptr_t)g_core->fns[0].fn, &lifted)) {
            die("cannot find the lifted code's module");
        }
        nt = (const IMAGE_NT_HEADERS64 *)((const uint8_t *)lifted + ((const IMAGE_DOS_HEADER *)lifted)->e_lfanew);
        g_lifted_lo = (uintptr_t)lifted;
        g_lifted_hi = g_lifted_lo + nt->OptionalHeader.SizeOfImage;
        /* Ahead of lift_rt.c's handler, which lift_ctx_create has added. */
        if (AddVectoredExceptionHandler(1u, guest_page_fault) == NULL) {
            die("cannot add the guest page fault handler");
        }
    }
    lift_set_thunks(g_c, g_core->thunks, g_core->n_thunks);
    load_image(image);
    g_cov_off = calloc(g_core->n_fns + 1u, sizeof *g_cov_off);
    g_entered = calloc(g_core->n_fns, sizeof *g_entered);
    g_fn_steps = g_profile_top != 0u ? calloc(g_core->n_fns, sizeof *g_fn_steps) : NULL;
    for (i = 0u; i < g_core->n_fns; ++i) {
        g_cov_off[i] = off;
        off += g_core->fns[i].n_insn;
    }
    g_cov_off[g_core->n_fns] = off;
    g_cov = calloc(off + 1u, 1u);
    if (g_cov_off == NULL || g_entered == NULL || g_cov == NULL || (g_profile_top != 0u && g_fn_steps == NULL)) {
        die("out of memory");
    }
    g_c->limit = g_c->budget = g_max_insns != 0ull ? g_max_insns : ~0ull;

    if (cmd[0] == '\0') {
        snprintf(cmd, sizeof cmd, "\"%s\\Rome2.exe\"", g_game_dir);
    }
    g_cmdline_a = gdup(cmd, (uint32_t)strlen(cmd) + 1u);
    i = (uint32_t)MultiByteToWideChar(CP_ACP, 0, cmd, -1, wide, (int)(sizeof wide / sizeof wide[0]));
    g_cmdline_w = gdup(wide, i * (uint32_t)sizeof wide[0]);
    bind_imports();
    init_thread();
    if (g_page_prot) {
        protect_image();
    }
    if (g_exe_path[0] == '\0') {
        map_exe_headers();
    }
    /* The launcher runs in the game directory; relative paths the engine opens are relative to it. */
    if (!SetCurrentDirectoryA(g_game_dir)) {
        die("cannot enter the game directory");
    }

    g_dll_entry = LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + rd32(LM_IMAGE_BASE + 0x3cu) + 24u + 16u);
    printf("image %s, %u lifted functions (%u in their atomic form), DLL entry %08x\n", image, g_core->n_fns,
           g_core->n_atomic, g_dll_entry);
    printf("display: %s at the start; DPI-aware: SetProcessDPIAware %s, the process %s DPI-aware before it\n",
           g_display_at_start, g_dpi_declared < 0 ? "not called (--dpi-aware 0)" : g_dpi_declared ? "succeeded" : "failed",
           g_dpi_aware_before ? "was already" : "was not");
    printf("native stand-ins: %s%s%s\n", g_native_on ? "on" : "off (--native 0)",
           g_native_capture[0] != '\0' ? "; recording calls at their entries to " : "", g_native_capture);
    printf("[thread] host thread %lu is the main thread\n", GetCurrentThreadId());
    if (record[0] != '\0') {
        snprintf(path, sizeof path, "%s.trace", record);
        if ((g_rec = fopen(path, "wb")) == NULL) {
            die("cannot write the call record");
        }
        snprintf(path, sizeof path, "%s.results", record);
        if ((g_rec_res = fopen(path, "wb")) == NULL) {
            die("cannot write the call record");
        }
        strcpy(g_record_path, record);
    }
    QueryPerformanceCounter(&g_started);
    if (g_max_seconds != 0ull) {
        HANDLE timer = CreateThread(NULL, 0u, time_limit_thread, NULL, 0u, NULL);
        if (timer == NULL) die("cannot start the --max-seconds thread");
        CloseHandle(timer);
    }
    if (g_stop_file[0] != '\0') {
        HANDLE watcher;
        if (GetFileAttributesA(g_stop_file) != INVALID_FILE_ATTRIBUTES) die("--stop-file: the file exists already");
        watcher = CreateThread(NULL, 0u, stop_file_thread, NULL, 0u, NULL);
        if (watcher == NULL) die("cannot start the --stop-file thread");
        CloseHandle(watcher);
    }
    stopped = guest_call(g_dll_entry, 3u, args);
    if (g_rec != NULL && record_stop == 0u) {
        /* A recording covers the DLL entry only, which is what orig32 observes. */
        fclose(g_rec);
        fclose(g_rec_res);
        write_mem(record, stopped ? 0xffffffffu : g_c->r[LM_EAX]);
        report(stopped);
        return stopped || g_display_changed;
    }
    if (!stopped) {
        printf("REACHED: DLL entry returned %u for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)\n",
               g_c->r[LM_EAX]);
        g_record_stop = record_stop; /* armed for entry_point, not the DLL entry */
        stopped = launch();
        if (!stopped) {
            printf("REACHED: entry_point returned %u\n", g_c->r[LM_EAX] & 0xffu);
            if (g_rec == NULL) {
                stopped = launcher_end(g_c->r[LM_EAX] & 0xffu);
            }
        }
    }
    if (g_rec != NULL) {
        record_end(0xffffffffu); /* --record-stop not reached */
    }
    report(stopped);
    if (g_display_changed) {
        return 1; /* the desktop's display mode changed while the run lasted: no run may (report()'s line) */
    }
    return (stopped || g_stopping != 0)
           && !((g_frame_limit_hit != 0 || g_time_limit_hit != 0 || g_event_stop_hit != 0 || g_stop_file_hit != 0)
                && g_stop[0] == '\0');
}
