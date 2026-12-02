/*
 * live_profile.c - where a live run spends its time.
 *
 *     live_profile <samples.tsv> <lifted.dll> <live.exe> [arguments for live.exe]
 *
 * Starts live.exe and, every few milliseconds, looks at each of its threads
 * that has run since the last look: stops it, walks its stack, lets it go.
 * One line per look goes to samples.tsv:
 *
 *     milliseconds since the start <tab> thread id <tab> kind <tab> name <tab> cycles
 *
 * cycles is the processor time the thread used since its last line: the
 * weight of the line. A look costs the thread a little time itself (it is
 * stopped through the kernel even when it waits), so a thread is looked at
 * only after it has used MIN_CYCLES, and a waiting thread hardly ever.
 *
 *     G  a lifted function, executing its own code; name is its guest address
 *     H  the same, executing a helper it called (a memory access, the flags of
 *        an addition, an x87 or SSE instruction): what inlining would remove
 *     R  the runner: the function of live.exe nearest the top of the stack (a
 *        shim with everything it calls, the dispatch loop)
 *     M  anything else; name is the module the thread was in
 *     W  the thread was blocked in a wait at the look (its user context is at
 *        the return of one of the system calls of g_wait: a wait, a sleep, a
 *        message wait, a GPU wait); name is that call. Its cycles were used
 *        before it blocked, at a place the look cannot see, so they are not
 *        charged to the wait (a look sees a thread that runs short bursts
 *        between waits almost only while it waits)
 *
 * R and W lines have two more fields: the runner function's caller in
 * live.exe (R) or the runner function nearest the top (W), "-" when there is
 * none, and the guest address of the lifted function below them, 0 when
 * none. H lines have two more fields too: where the helper is, as
 * lifted.dll!<rva of its function> (from the unwind tables; lifted.dll@<rva
 * of the address> for code without them) or the name of another module, and
 * "-". The first line is "#" and the start as a FILETIME; the last, when the
 * run ends, "#" and the milliseconds, the time-stamp counter's ticks and the
 * performance counter's ticks between the start and the end, and its
 * frequency: the cycles of the lines are the time-stamp counter's
 * (QueryThreadCycleTime), so the two give them in seconds.
 *
 * Looks come every INTERVAL_MS: this program asks Windows for a 1 ms timer
 * (timeBeginPeriod), without which a 4 ms wait lasts a timer tick, 15.6 ms.
 *
 * The lifted functions are found by their host addresses: this program loads
 * the same lifted.dll and reads the table it exports (live_core_get), and a
 * function's extent comes from the DLL's unwind tables. live.exe's functions
 * are named from live.pdb, next to it. scripts/lift/profile_live.py builds
 * this, runs it on a copy of the last build and sums the lines up.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <dbghelp.h>
#include <psapi.h>
#include <tlhelp32.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "live.h"

#include <intrin.h>
#include <mmsystem.h>

#pragma comment(lib, "dbghelp.lib")
#pragma comment(lib, "psapi.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "winmm.lib")

#define INTERVAL_MS 4u
#define MIN_CYCLES 200000u
#define MAX_THREADS 256u
#define MAX_DEPTH 64u

typedef struct watched {
    DWORD tid;
    HANDLE h;
    ULONG64 cycles;
    int seen; /* in the last thread listing */
} watched;

typedef struct host_fn {
    uint32_t rva, entry;
} host_fn;

static watched g_thread[MAX_THREADS];
static uint32_t g_nthreads;
static HANDLE g_proc;
static const uint8_t *g_local; /* lifted.dll as loaded here */
static host_fn *g_fn;          /* ascending by rva */
static uint32_t g_nfn;
static uint64_t g_lifted_lo, g_lifted_hi, g_exe_lo, g_exe_hi; /* in the child */
static FILE *g_out;

/* System calls a blocked thread waits in. ntdll.dll and win32u.dll are at the same address in every process of the
 * session, so their addresses here are the child's. A stub is "mov r10, rcx; mov eax, n; test; jne; syscall; ret":
 * a thread blocked in it has its user context at the ret after the syscall. */
static const struct {
    const char *dll, *name;
} g_wait[] = {
    {"ntdll.dll", "NtWaitForSingleObject"},         {"ntdll.dll", "NtWaitForMultipleObjects"},
    {"ntdll.dll", "NtDelayExecution"},              {"ntdll.dll", "NtWaitForAlertByThreadId"},
    {"ntdll.dll", "NtRemoveIoCompletion"},          {"ntdll.dll", "NtRemoveIoCompletionEx"},
    {"ntdll.dll", "NtWaitForKeyedEvent"},           {"ntdll.dll", "NtSignalAndWaitForSingleObject"},
    {"ntdll.dll", "NtWaitForWorkViaWorkerFactory"}, {"win32u.dll", "NtUserMsgWaitForMultipleObjectsEx"},
    {"win32u.dll", "NtUserGetMessage"},             {"win32u.dll", "NtUserWaitMessage"},
    {"win32u.dll", "NtUserRealWaitMessageEx"},      {"win32u.dll", "NtGdiDdDDIWaitForSynchronizationObjectFromCpu"},
    {"win32u.dll", "NtGdiDdDDIWaitForSynchronizationObject"}, {"win32u.dll", "NtGdiDdDDIWaitForVerticalBlankEvent"},
    {"win32u.dll", "NtGdiDdDDIWaitForVerticalBlankEvent2"},
};
#define N_WAITS (sizeof g_wait / sizeof g_wait[0])
static uint64_t g_wait_ret[N_WAITS]; /* the address after each one's syscall; 0 when not found */

static void find_waits(void) {
    uint32_t i;
    for (i = 0u; i < N_WAITS; ++i) {
        const HMODULE m = LoadLibraryA(g_wait[i].dll);
        const uint8_t *p = m != NULL ? (const uint8_t *)(uintptr_t)GetProcAddress(m, g_wait[i].name) : NULL;
        uint32_t k;
        for (k = 0u; p != NULL && k < 32u; ++k) {
            if (p[k] == 0x0fu && p[k + 1u] == 0x05u) { /* syscall */
                g_wait_ret[i] = (uint64_t)(uintptr_t)(p + k + 2u);
                break;
            }
        }
    }
}

static const char *wait_at(uint64_t pc) {
    uint32_t i;
    for (i = 0u; i < N_WAITS; ++i) {
        if (g_wait_ret[i] != 0u && g_wait_ret[i] == pc) {
            return g_wait[i].name;
        }
    }
    return NULL;
}

static void die(const char *what) {
    fprintf(stderr, "live_profile: %s (error %lu)\n", what, GetLastError());
    exit(2);
}

static int by_rva(const void *a, const void *b) {
    const uint32_t x = ((const host_fn *)a)->rva, y = ((const host_fn *)b)->rva;
    return x < y ? -1 : x > y;
}

static void load_table(const char *dll) {
    typedef const live_core *(*get_core)(void);
    const HMODULE lib = LoadLibraryA(dll);
    const get_core get = lib != NULL ? (get_core)(uintptr_t)GetProcAddress(lib, "live_core_get") : NULL;
    const live_core *core;
    uint32_t i;
    if (get == NULL) {
        die("cannot load lifted.dll or it has no live_core_get");
    }
    core = get();
    g_local = (const uint8_t *)lib;
    g_nfn = core->n_fns;
    g_fn = malloc((size_t)g_nfn * sizeof *g_fn);
    if (g_fn == NULL) {
        die("out of memory");
    }
    for (i = 0u; i < g_nfn; ++i) {
        g_fn[i].rva = (uint32_t)((const uint8_t *)(uintptr_t)core->fns[i].fn - g_local);
        g_fn[i].entry = core->fns[i].entry;
    }
    qsort(g_fn, g_nfn, sizeof *g_fn, by_rva);
}

/* The guest address of the lifted function that owns this address of lifted.dll, 0 when none does (a helper,
 * a thunk, the lifted runtime). */
static uint32_t lifted_entry(uint64_t child_pc) {
    DWORD64 base = 0u;
    const RUNTIME_FUNCTION *rf = RtlLookupFunctionEntry((DWORD64)(uintptr_t)(g_local + (child_pc - g_lifted_lo)), &base, NULL);
    uint32_t lo = 0u, hi = g_nfn;
    if (rf == NULL) {
        return 0u;
    }
    for (;;) { /* a function in several pieces: the later ones chain to the first */
        const uint8_t *info = g_local + rf->UnwindData;
        if (((info[0] >> 3) & UNW_FLAG_CHAININFO) == 0u) {
            break;
        }
        rf = (const RUNTIME_FUNCTION *)(info + 4u + 2u * ((info[2] + 1u) & ~1u));
    }
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        if (g_fn[mid].rva < rf->BeginAddress) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < g_nfn && g_fn[lo].rva == rf->BeginAddress ? g_fn[lo].entry : 0u;
}

/* Where an H line's helper is: lifted.dll!<rva of its function>, lifted.dll@<rva> without unwind data, or the
 * name of another module. */
static void helper_where(uint64_t pc, char *out, size_t n) {
    MEMORY_BASIC_INFORMATION mbi;
    if (pc >= g_lifted_lo && pc < g_lifted_hi) {
        DWORD64 base = 0u;
        const RUNTIME_FUNCTION *rf = RtlLookupFunctionEntry((DWORD64)(uintptr_t)(g_local + (pc - g_lifted_lo)), &base, NULL);
        if (rf == NULL) {
            snprintf(out, n, "lifted.dll@%llx", (unsigned long long)(pc - g_lifted_lo));
            return;
        }
        for (;;) {
            const uint8_t *info = g_local + rf->UnwindData;
            if (((info[0] >> 3) & UNW_FLAG_CHAININFO) == 0u) {
                break;
            }
            rf = (const RUNTIME_FUNCTION *)(info + 4u + 2u * ((info[2] + 1u) & ~1u));
        }
        snprintf(out, n, "lifted.dll!%lx", (unsigned long)rf->BeginAddress);
        return;
    }
    if (VirtualQueryEx(g_proc, (LPCVOID)(uintptr_t)pc, &mbi, sizeof mbi) != 0u && mbi.AllocationBase != NULL
        && GetModuleBaseNameA(g_proc, (HMODULE)mbi.AllocationBase, out, (DWORD)n) != 0u) {
        return;
    }
    snprintf(out, n, "?");
}

static void find_modules(void) {
    HMODULE mods[1024];
    DWORD bytes = 0u, i;
    if (!EnumProcessModules(g_proc, mods, sizeof mods, &bytes)) {
        return;
    }
    for (i = 0u; i < bytes / sizeof mods[0] && i < 1024u; ++i) {
        char name[MAX_PATH];
        MODULEINFO mi;
        if (GetModuleBaseNameA(g_proc, mods[i], name, sizeof name) == 0u || !GetModuleInformation(g_proc, mods[i], &mi, sizeof mi)) {
            continue;
        }
        if (_stricmp(name, "lifted.dll") == 0) {
            g_lifted_lo = (uint64_t)(uintptr_t)mi.lpBaseOfDll;
            g_lifted_hi = g_lifted_lo + mi.SizeOfImage;
        } else if (i == 0u) {
            g_exe_lo = (uint64_t)(uintptr_t)mi.lpBaseOfDll;
            g_exe_hi = g_exe_lo + mi.SizeOfImage;
        }
    }
    SymRefreshModuleList(g_proc);
}

static void list_threads(DWORD pid) {
    const HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0u);
    THREADENTRY32 te;
    uint32_t i, kept = 0u;
    if (snap == INVALID_HANDLE_VALUE) {
        return;
    }
    for (i = 0u; i < g_nthreads; ++i) {
        g_thread[i].seen = 0;
    }
    te.dwSize = sizeof te;
    if (Thread32First(snap, &te)) {
        do {
            if (te.th32OwnerProcessID != pid) {
                continue;
            }
            for (i = 0u; i < g_nthreads && g_thread[i].tid != te.th32ThreadID; ++i) {
            }
            if (i == g_nthreads && g_nthreads < MAX_THREADS) {
                g_thread[i].h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, te.th32ThreadID);
                if (g_thread[i].h == NULL) {
                    continue;
                }
                g_thread[i].tid = te.th32ThreadID;
                g_thread[i].cycles = 0u;
                QueryThreadCycleTime(g_thread[i].h, &g_thread[i].cycles); /* what it used before it was seen is not sampled */
                ++g_nthreads;
            }
            if (i < g_nthreads) {
                g_thread[i].seen = 1;
            }
        } while (Thread32Next(snap, &te));
    }
    CloseHandle(snap);
    for (i = 0u; i < g_nthreads; ++i) {
        if (g_thread[i].seen) {
            g_thread[kept++] = g_thread[i];
        } else {
            CloseHandle(g_thread[i].h);
        }
    }
    g_nthreads = kept;
}

static void look(watched *w, DWORD ms) {
    CONTEXT ctx;
    STACKFRAME64 f;
    ULONG64 cycles = 0u, used;
    uint64_t first = 0u;
    uint32_t depth, entry = 0u;
    char name[sizeof(SYMBOL_INFO) + 256u], caller_name[sizeof(SYMBOL_INFO) + 256u], module[MAX_PATH], caller[320] = "";
    uint32_t guest = 0u;
    const char *kind = "M", *text = "?", *wait = NULL;
    if (!QueryThreadCycleTime(w->h, &cycles) || cycles - w->cycles < MIN_CYCLES) {
        return; /* has not run since the last look, or only for the look itself */
    }
    used = cycles - w->cycles;
    w->cycles = cycles;
    if (SuspendThread(w->h) == (DWORD)-1) {
        return;
    }
    ctx.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
    if (GetThreadContext(w->h, &ctx)) {
        memset(&f, 0, sizeof f);
        f.AddrPC.Offset = ctx.Rip;
        f.AddrFrame.Offset = ctx.Rbp;
        f.AddrStack.Offset = ctx.Rsp;
        f.AddrPC.Mode = f.AddrFrame.Mode = f.AddrStack.Mode = AddrModeFlat;
        first = ctx.Rip;
        wait = wait_at(first);
        for (depth = 0u; depth < MAX_DEPTH; ++depth) {
            const uint64_t pc = depth == 0u ? first : f.AddrPC.Offset;
            if (kind[0] != 'R' && pc >= g_lifted_lo && pc < g_lifted_hi && (entry = lifted_entry(pc)) != 0u) {
                kind = depth == 0u ? "G" : "H";
                break;
            }
            if (pc >= g_exe_lo && pc < g_exe_hi && kind[0] == 'R') {
                /* above a runner leaf: the first other live.exe function is its caller */
                SYMBOL_INFO *sym = (SYMBOL_INFO *)caller_name;
                IMAGEHLP_LINE64 line = {sizeof line};
                DWORD64 off = 0u;
                DWORD col = 0u;
                sym->SizeOfStruct = sizeof(SYMBOL_INFO);
                sym->MaxNameLen = 255u;
                if (caller[0] == '\0' && SymFromAddr(g_proc, pc - 1u, &off, sym) && strcmp(sym->Name, text) != 0) {
                    if (SymGetLineFromAddr64(g_proc, pc - 1u, &col, &line)) {
                        const char *base = strrchr(line.FileName, '\\');
                        snprintf(caller, sizeof caller, "%s:%s:%lu", sym->Name, base != NULL ? base + 1 : line.FileName, line.LineNumber);
                    } else {
                        snprintf(caller, sizeof caller, "%s", sym->Name);
                    }
                }
            } else if (pc >= g_lifted_lo && pc < g_lifted_hi && kind[0] == 'R' && (guest = lifted_entry(pc)) != 0u) {
                break; /* the lifted function that called into the runner */
            } else if (pc >= g_exe_lo && pc < g_exe_hi) {
                SYMBOL_INFO *sym = (SYMBOL_INFO *)name;
                DWORD64 off = 0u;
                sym->SizeOfStruct = sizeof(SYMBOL_INFO);
                sym->MaxNameLen = 255u;
                kind = "R";
                text = SymFromAddr(g_proc, pc, &off, sym) ? sym->Name : "live.exe";
            }
            if (!StackWalk64(IMAGE_FILE_MACHINE_AMD64, g_proc, w->h, &f, &ctx, NULL, SymFunctionTableAccess64, SymGetModuleBase64, NULL)
                || f.AddrPC.Offset == 0u) {
                break;
            }
        }
    }
    ResumeThread(w->h);
    if (first == 0u) {
        return;
    }
    if (wait != NULL) {
        fprintf(g_out, "%lu\t%lu\tW\t%s\t%llu\t%s\t%08x\n", ms, w->tid, wait, used, kind[0] == 'R' ? text : "-",
                kind[0] == 'R' ? guest : entry);
        return;
    }
    if (entry != 0u && kind[0] == 'H') {
        char where[MAX_PATH];
        helper_where(first, where, sizeof where);
        fprintf(g_out, "%lu\t%lu\tH\t%08x\t%llu\t%s\t-\n", ms, w->tid, entry, used, where);
        return;
    }
    if (entry != 0u) {
        fprintf(g_out, "%lu\t%lu\t%s\t%08x\t%llu\n", ms, w->tid, kind, entry, used);
        return;
    }
    if (kind[0] == 'M') {
        HMODULE mod = NULL;
        MEMORY_BASIC_INFORMATION mbi;
        text = "?";
        if (VirtualQueryEx(g_proc, (LPCVOID)(uintptr_t)first, &mbi, sizeof mbi) != 0u && (mod = (HMODULE)mbi.AllocationBase) != NULL
            && GetModuleBaseNameA(g_proc, mod, module, sizeof module) != 0u) {
            text = module;
        }
    }
    if (kind[0] == 'R') {
        fprintf(g_out, "%lu\t%lu\t%s\t%s\t%llu\t%s\t%08x\n", ms, w->tid, kind, text, used, caller[0] != '\0' ? caller : "-", guest);
        return;
    }
    fprintf(g_out, "%lu\t%lu\t%s\t%s\t%llu\n", ms, w->tid, kind, text, used);
}

int main(int argc, char **argv) {
    static char cmd[32768];
    STARTUPINFOA si = {sizeof si};
    PROCESS_INFORMATION pi;
    DWORD code = 0u, tick = 0u;
    LARGE_INTEGER freq, start, now;
    FILETIME at;
    uint64_t tsc0;
    size_t n = 0u;
    int i;
    if (argc < 4) {
        fprintf(stderr, "usage: live_profile <samples.tsv> <lifted.dll> <live.exe> [arguments for live.exe]\n");
        return 2;
    }
    load_table(argv[2]);
    g_out = fopen(argv[1], "wb");
    if (g_out == NULL) {
        die("cannot write the samples file");
    }
    for (i = 3; i < argc; ++i) {
        n += (size_t)snprintf(cmd + n, sizeof cmd - n, "%s\"%s\"", i == 3 ? "" : " ", argv[i]);
        if (n >= sizeof cmd) {
            die("command line too long");
        }
    }
    if (!CreateProcessA(NULL, cmd, NULL, NULL, TRUE, 0u, NULL, NULL, &si, &pi)) {
        die("cannot start live.exe");
    }
    AllowSetForegroundWindow(pi.dwProcessId); /* passes on the launcher's right to the foreground, if it gave one */
    g_proc = pi.hProcess;
    SymSetOptions(SYMOPT_DEFERRED_LOADS | SYMOPT_UNDNAME | SYMOPT_LOAD_LINES);
    SymInitialize(g_proc, NULL, FALSE);
    find_waits();
    timeBeginPeriod(1u);
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&start);
    GetSystemTimePreciseAsFileTime(&at);
    tsc0 = __rdtsc();
    fprintf(g_out, "#\t%llu\n", ((unsigned long long)at.dwHighDateTime << 32) | at.dwLowDateTime);
    while (WaitForSingleObject(g_proc, INTERVAL_MS) == WAIT_TIMEOUT) {
        DWORD ms;
        uint32_t k;
        QueryPerformanceCounter(&now);
        ms = (DWORD)((now.QuadPart - start.QuadPart) * 1000 / freq.QuadPart);
        if (tick++ % 64u == 0u) {
            list_threads(pi.dwProcessId);
            find_modules();
        }
        if (g_lifted_lo == 0u) {
            continue; /* still loading */
        }
        for (k = 0u; k < g_nthreads; ++k) {
            look(&g_thread[k], ms);
        }
    }
    GetExitCodeProcess(g_proc, &code);
    QueryPerformanceCounter(&now);
    fprintf(g_out, "#\t%llu\t%llu\t%llu\t%llu\n", (unsigned long long)((now.QuadPart - start.QuadPart) * 1000 / freq.QuadPart),
            (unsigned long long)(__rdtsc() - tsc0), (unsigned long long)(now.QuadPart - start.QuadPart),
            (unsigned long long)freq.QuadPart);
    timeEndPeriod(1u);
    fclose(g_out);
    return (int)code;
}
