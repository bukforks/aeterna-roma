/*
 * test_live_sync.c - live_sync.c, the runner's synchronisation shims, next to the Windows functions they stand
 * for, under many threads.
 *
 * The test plays the guest. Its guest memory is a block of the host's low 4 GiB used at its own address, as the
 * runner's guest space is (live_main.c maps it identity); each test thread gets a thread block there, whose
 * last-error field the shims read and write. live_sync.c is included the way live_main.c includes it, with the
 * definitions it asks of its includer, so the code under test is the runner's own. Guest threads are host
 * threads in the runner too, so a test thread calling a shim is what a guest thread does.
 *
 * Every scenario runs twice through one table of operations: on Windows (kernel32 on host objects, x64) and on
 * the shims (guest objects in their 32-bit layouts, called with the dwords a 32-bit caller pushes). What a
 * scenario records - return values, last errors, the fields a caller can read, the totals of its stress loops -
 * must be the same both times. A value recorded with note() may differ: the line says why, and it does not
 * fail. A value recorded with check() must also hold in both runs (a total the scenario can compute). A
 * scenario that does not end within its time limit fails the test (a deadlock). A lost wake-up does not hang
 * the shims: their WaitOnAddress waits look again every 50 ms, so it costs the waiter the rest of its slice.
 * The stress and queued-waiter scenarios check that next to no acquisition or sleep took that long; a wake-up
 * lost every time fails them, one lost once in many thousand contended leaves does not. The last checks are
 * the runner's own: every wait ends once the run stops.
 *
 *     python scripts/lift/check_sync.py         builds this with live.exe's flags and runs it
 *     test_live_sync.exe [--long] [scenario]    --long: ten times the stress iterations
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <intrin.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#pragma comment(lib, "synchronization.lib")

/* ---- the runner's side: what live_sync.c asks of its includer --------------------------------------------- */

typedef struct lift_ctx lift_ctx; /* the shims of live_sync.c do not use their context */
#define SHIM(n) static uint32_t sh_##n(lift_ctx *c, const uint32_t *a)
#define GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))
#define PTR(a) ((a) != 0u ? (void *)GP(a) : NULL)
#define H(x) ((HANDLE)(intptr_t)(int32_t)(x))
#define HANDLE32(h) ((uint32_t)(uintptr_t)(h))
#define TEB_LAST_ERROR 0x34u
#define TLS_SLOTS 1088u
#define FS_BASE (teb())
#define LAST_ERROR() wr32(FS_BASE + TEB_LAST_ERROR, GetLastError())

static uint32_t rd32(uint32_t a) {
    uint32_t v;
    memcpy(&v, GP(a), 4u);
    return v;
}
static void wr32(uint32_t a, uint32_t v) {
    memcpy(GP(a), &v, 4u);
}

static __declspec(thread) uint32_t g_tls[TLS_SLOTS];
static uint32_t g_tls_next = 1u;
static volatile long g_stopping;
static HANDLE g_stop_event;

/* live_main.c's ends the run; here it is a failure: no scenario asks for what the shims cannot do */
static void stop(const char *fmt, ...) {
    va_list ap;
    printf("FAILED   stop: ");
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    exit(1);
}

static uint32_t galloc(uint32_t size);
static __declspec(thread) uint32_t t_teb, t_scratch;
static uint32_t teb(void) { /* this thread's block */
    if (t_teb == 0u) {
        t_teb = galloc(0x1000u);
    }
    return t_teb;
}
static uint32_t scratch(void) { /* this thread's guest buffer for arguments: handle arrays, names, out values */
    if (t_scratch == 0u) {
        t_scratch = galloc(0x1000u);
    }
    return t_scratch;
}

#include "live_sync.c"

/* ---- guest memory ----------------------------------------------------------------------------------------- */

#define GUEST_SIZE (64u << 20)
static uint32_t g_guest;
static volatile long g_guest_used;

static void guest_map(void) {
    uint32_t base;
    for (base = 0x30000000u; base < 0xf0000000u; base += 0x01000000u) {
        if (VirtualAlloc(GP(base), GUEST_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) != NULL) {
            g_guest = base;
            return;
        }
    }
    printf("FAILED   no room for guest memory below 4 GiB\n");
    exit(1);
}
static uint32_t galloc(uint32_t size) { /* zeroed, 16-byte aligned, never freed */
    uint32_t step = (size + 15u) & ~15u, off = (uint32_t)_InterlockedExchangeAdd(&g_guest_used, (long)step);
    if (off + step > GUEST_SIZE) {
        printf("FAILED   guest memory exhausted\n");
        exit(1);
    }
    return g_guest + off;
}

/* ---- the operations, on Windows and on the shims ------------------------------------------------------------ */

/* An object is a host pointer on Windows and a guest address on the shims; a kernel object is a handle value. */
typedef uintptr_t obj;
typedef struct ops {
    const char *name;
    uint32_t (*get_error)(void);
    void (*set_error)(uint32_t e);
    /* critical sections; how: 0 InitializeCriticalSection, 1 ...AndSpinCount, 2 ...Ex */
    obj (*cs_new)(int how, uint32_t spin, uint32_t flags);
    void (*cs_enter)(obj cs);
    void (*cs_leave)(obj cs);
    int (*cs_try)(obj cs);
    void (*cs_fields)(obj cs, uint32_t f[6]); /* DebugInfo LockCount RecursionCount OwningThread LockSemaphore SpinCount */
    /* condition variables and slim locks; word: an object's first dword */
    obj (*cv_new)(void);
    void (*cv_wake)(obj cv);
    void (*cv_wake_all)(obj cv);
    int (*cv_sleep)(obj cv, obj cs, uint32_t ms);
    obj (*srw_new)(void);
    void (*srw_acquire)(obj l);
    void (*srw_release)(obj l);
    uint32_t (*word)(obj o);
    /* interlocked operations on a dword */
    obj (*long_new)(uint32_t v);
    uint32_t (*inc)(obj p);
    uint32_t (*dec)(obj p);
    uint32_t (*xchg)(obj p, uint32_t v);
    uint32_t (*xadd)(obj p, uint32_t v);
    uint32_t (*cmpxchg)(obj p, uint32_t v, uint32_t cmp);
    /* interlocked singly linked lists; an entry carries an index */
    obj (*sl_new)(void);
    obj (*sl_entry)(uint32_t index);
    obj (*sl_push)(obj h, obj e);
    obj (*sl_pop)(obj h);
    obj (*sl_flush)(obj h);
    obj (*sl_next)(obj e);
    uint32_t (*sl_index)(obj e);
    uint32_t (*sl_depth)(obj h);
    /* thread-local and fiber-local slots */
    uint32_t (*tls_alloc)(void);
    int (*tls_set)(uint32_t i, uint32_t v);
    uint32_t (*tls_get)(uint32_t i);
    uint32_t (*fls_alloc)(void);
    int (*fls_set)(uint32_t i, uint32_t v);
    uint32_t (*fls_get)(uint32_t i);
    /* kernel objects; the DLL imports CreateEventW, CreateMutexW and CreateSemaphoreA */
    uint32_t (*event_new)(int manual, int initial, const wchar_t *name);
    uint32_t (*mutex_new)(int owned, const wchar_t *name);
    uint32_t (*sem_new)(int32_t initial, int32_t max, const char *name);
    int (*set_event)(uint32_t h);
    int (*reset_event)(uint32_t h);
    int (*release_mutex)(uint32_t h);
    int (*release_sem)(uint32_t h, int32_t n, uint32_t *prev); /* *prev keeps its value unless written */
    uint32_t (*wait1)(uint32_t h, uint32_t ms, int alertable);
    uint32_t (*waitn)(uint32_t n, const uint32_t *hs, int all, uint32_t ms, int alertable);
    /* the two the CRT's table of newer Windows functions looks up by GetProcAddress */
    int (*srw_try)(obj l);
    int (*cv_sleep_srw)(obj cv, obj l, uint32_t ms, uint32_t flags);
} ops;

/* Windows */
static uint32_t w_get_error(void) { return GetLastError(); }
static void w_set_error(uint32_t e) { SetLastError(e); }
static obj w_cs_new(int how, uint32_t spin, uint32_t flags) {
    CRITICAL_SECTION *cs = calloc(1u, sizeof *cs);
    if (how == 0) {
        InitializeCriticalSection(cs);
    } else if (how == 1) {
        InitializeCriticalSectionAndSpinCount(cs, spin);
    } else {
        InitializeCriticalSectionEx(cs, spin, flags);
    }
    return (obj)cs;
}
static void w_cs_enter(obj cs) { EnterCriticalSection((CRITICAL_SECTION *)cs); }
static void w_cs_leave(obj cs) { LeaveCriticalSection((CRITICAL_SECTION *)cs); }
static int w_cs_try(obj cs) { return TryEnterCriticalSection((CRITICAL_SECTION *)cs) != 0; }
static void w_cs_fields(obj o, uint32_t f[6]) {
    const volatile RTL_CRITICAL_SECTION *cs = (const volatile RTL_CRITICAL_SECTION *)o;
    f[0] = (uint32_t)(uintptr_t)cs->DebugInfo;
    f[1] = (uint32_t)cs->LockCount;
    f[2] = (uint32_t)cs->RecursionCount;
    f[3] = (uint32_t)(uintptr_t)cs->OwningThread;
    f[4] = (uint32_t)(uintptr_t)cs->LockSemaphore;
    f[5] = (uint32_t)cs->SpinCount;
}
static obj w_cv_new(void) {
    CONDITION_VARIABLE *cv = calloc(1u, sizeof *cv);
    InitializeConditionVariable(cv);
    return (obj)cv;
}
static void w_cv_wake(obj cv) { WakeConditionVariable((CONDITION_VARIABLE *)cv); }
static void w_cv_wake_all(obj cv) { WakeAllConditionVariable((CONDITION_VARIABLE *)cv); }
static int w_cv_sleep(obj cv, obj cs, uint32_t ms) {
    return SleepConditionVariableCS((CONDITION_VARIABLE *)cv, (CRITICAL_SECTION *)cs, ms) != 0;
}
static obj w_srw_new(void) {
    SRWLOCK *l = calloc(1u, sizeof *l);
    InitializeSRWLock(l);
    return (obj)l;
}
static void w_srw_acquire(obj l) { AcquireSRWLockExclusive((SRWLOCK *)l); }
static void w_srw_release(obj l) { ReleaseSRWLockExclusive((SRWLOCK *)l); }
static uint32_t w_word(obj o) { return *(volatile uint32_t *)o; }
static obj w_long_new(uint32_t v) {
    long *p = _aligned_malloc(sizeof *p, 8u);
    *p = (long)v;
    return (obj)p;
}
static uint32_t w_inc(obj p) { return (uint32_t)_InterlockedIncrement((volatile long *)p); }
static uint32_t w_dec(obj p) { return (uint32_t)_InterlockedDecrement((volatile long *)p); }
static uint32_t w_xchg(obj p, uint32_t v) { return (uint32_t)_InterlockedExchange((volatile long *)p, (long)v); }
static uint32_t w_xadd(obj p, uint32_t v) { return (uint32_t)_InterlockedExchangeAdd((volatile long *)p, (long)v); }
static uint32_t w_cmpxchg(obj p, uint32_t v, uint32_t cmp) {
    return (uint32_t)_InterlockedCompareExchange((volatile long *)p, (long)v, (long)cmp);
}
typedef struct w_entry {
    SLIST_ENTRY link;
    uint32_t index;
} w_entry;
static obj w_sl_new(void) {
    SLIST_HEADER *h = _aligned_malloc(sizeof *h, MEMORY_ALLOCATION_ALIGNMENT);
    InitializeSListHead(h);
    return (obj)h;
}
static obj w_sl_entry(uint32_t index) {
    w_entry *e = _aligned_malloc(sizeof *e, MEMORY_ALLOCATION_ALIGNMENT);
    e->link.Next = NULL;
    e->index = index;
    return (obj)e;
}
static obj w_sl_push(obj h, obj e) { return (obj)InterlockedPushEntrySList((SLIST_HEADER *)h, (SLIST_ENTRY *)e); }
static obj w_sl_pop(obj h) { return (obj)InterlockedPopEntrySList((SLIST_HEADER *)h); }
static obj w_sl_flush(obj h) { return (obj)InterlockedFlushSList((SLIST_HEADER *)h); }
static obj w_sl_next(obj e) { return (obj)((SLIST_ENTRY *)e)->Next; }
static uint32_t w_sl_index(obj e) { return ((w_entry *)e)->index; }
static uint32_t w_sl_depth(obj h) { return QueryDepthSList((SLIST_HEADER *)h); }
static uint32_t w_tls_alloc(void) { return TlsAlloc(); }
static int w_tls_set(uint32_t i, uint32_t v) { return TlsSetValue(i, (void *)(uintptr_t)v) != 0; }
static uint32_t w_tls_get(uint32_t i) { return (uint32_t)(uintptr_t)TlsGetValue(i); }
static uint32_t w_fls_alloc(void) { return FlsAlloc(NULL); }
static int w_fls_set(uint32_t i, uint32_t v) { return FlsSetValue(i, (void *)(uintptr_t)v) != 0; }
static uint32_t w_fls_get(uint32_t i) { return (uint32_t)(uintptr_t)FlsGetValue(i); }
static uint32_t w_event_new(int manual, int initial, const wchar_t *name) {
    return HANDLE32(CreateEventW(NULL, manual, initial, name));
}
static uint32_t w_mutex_new(int owned, const wchar_t *name) { return HANDLE32(CreateMutexW(NULL, owned, name)); }
static uint32_t w_sem_new(int32_t initial, int32_t max, const char *name) {
    return HANDLE32(CreateSemaphoreA(NULL, initial, max, name));
}
static int w_set_event(uint32_t h) { return SetEvent(H(h)) != 0; }
static int w_reset_event(uint32_t h) { return ResetEvent(H(h)) != 0; }
static int w_release_mutex(uint32_t h) { return ReleaseMutex(H(h)) != 0; }
static int w_release_sem(uint32_t h, int32_t n, uint32_t *prev) {
    LONG p = (LONG)*prev;
    BOOL ok = ReleaseSemaphore(H(h), n, &p);
    *prev = (uint32_t)p;
    return ok != 0;
}
static uint32_t w_wait1(uint32_t h, uint32_t ms, int alertable) {
    return alertable ? WaitForSingleObjectEx(H(h), ms, TRUE) : WaitForSingleObject(H(h), ms);
}
static uint32_t w_waitn(uint32_t n, const uint32_t *hs, int all, uint32_t ms, int alertable) {
    HANDLE h[128];
    uint32_t i;
    for (i = 0u; i < n && i < 128u; ++i) {
        h[i] = H(hs[i]);
    }
    return alertable ? WaitForMultipleObjectsEx(n, h, all, ms, TRUE) : WaitForMultipleObjects(n, h, all, ms);
}
static int w_srw_try(obj l) { return TryAcquireSRWLockExclusive((SRWLOCK *)l) != 0; }
static int w_cv_sleep_srw(obj cv, obj l, uint32_t ms, uint32_t flags) {
    return SleepConditionVariableSRW((CONDITION_VARIABLE *)cv, (SRWLOCK *)l, ms, flags) != 0;
}
static const ops WINDOWS = {
    "Windows", w_get_error, w_set_error, w_cs_new, w_cs_enter, w_cs_leave, w_cs_try, w_cs_fields, w_cv_new,
    w_cv_wake, w_cv_wake_all, w_cv_sleep, w_srw_new, w_srw_acquire, w_srw_release, w_word, w_long_new, w_inc,
    w_dec, w_xchg, w_xadd, w_cmpxchg, w_sl_new, w_sl_entry, w_sl_push, w_sl_pop, w_sl_flush, w_sl_next,
    w_sl_index, w_sl_depth, w_tls_alloc, w_tls_set, w_tls_get, w_fls_alloc, w_fls_set, w_fls_get, w_event_new,
    w_mutex_new, w_sem_new, w_set_event, w_reset_event, w_release_mutex, w_release_sem, w_wait1, w_waitn,
    w_srw_try, w_cv_sleep_srw,
};

/* The shims, called as a guest call reaches them: the dwords the caller pushed, its thread block for the last
 * error. In the runner the host thread's own last error is whatever the runner's last host call left (a
 * WaitOnAddress time-out in cs_enter leaves ERROR_TIMEOUT), unrelated to the guest's; set_error leaves it so. */
#define A(...) ((const uint32_t[]){__VA_ARGS__})
static uint32_t s_get_error(void) { return rd32(teb() + TEB_LAST_ERROR); }
static void s_set_error(uint32_t e) {
    wr32(teb() + TEB_LAST_ERROR, e);
    SetLastError(ERROR_TIMEOUT);
}
static obj s_cs_new(int how, uint32_t spin, uint32_t flags) {
    uint32_t cs = galloc(24u);
    if (how == 0) {
        sh_InitializeCriticalSection(NULL, A(cs));
    } else { /* live_main.c binds InitializeCriticalSectionEx to this shim too */
        sh_InitializeCriticalSectionAndSpinCount(NULL, A(cs, spin, flags));
    }
    return cs;
}
static void s_cs_enter(obj cs) { sh_EnterCriticalSection(NULL, A((uint32_t)cs)); }
static void s_cs_leave(obj cs) { sh_LeaveCriticalSection(NULL, A((uint32_t)cs)); }
static int s_cs_try(obj cs) { return sh_TryEnterCriticalSection(NULL, A((uint32_t)cs)) != 0u; }
static void s_cs_fields(obj cs, uint32_t f[6]) {
    int i;
    for (i = 0; i < 6; ++i) {
        f[i] = *(volatile uint32_t *)GP(cs + 4u * (uint32_t)i);
    }
}
static obj s_cv_new(void) {
    uint32_t cv = galloc(4u);
    sh_InitializeConditionVariable(NULL, A(cv));
    return cv;
}
/* live_main.c binds WakeAllConditionVariable to the WakeConditionVariable shim, InitializeSRWLock to the
 * InitializeConditionVariable shim, and AcquireSRWLockExclusive and ReleaseSRWLockExclusive to these two. */
static void s_cv_wake(obj cv) { sh_WakeConditionVariable(NULL, A((uint32_t)cv)); }
static int s_cv_sleep(obj cv, obj cs, uint32_t ms) {
    return sh_SleepConditionVariableCS(NULL, A((uint32_t)cv, (uint32_t)cs, ms)) != 0u;
}
static obj s_srw_new(void) {
    uint32_t l = galloc(4u);
    sh_InitializeConditionVariable(NULL, A(l));
    return l;
}
static void s_srw_acquire(obj l) { sh_AcquireSRWLock(NULL, A((uint32_t)l)); }
static void s_srw_release(obj l) { sh_ReleaseSRWLock(NULL, A((uint32_t)l)); }
static uint32_t s_word(obj o) { return *(volatile uint32_t *)GP(o); }
static obj s_long_new(uint32_t v) {
    uint32_t p = galloc(4u);
    wr32(p, v);
    return p;
}
static uint32_t s_inc(obj p) { return sh_InterlockedIncrement(NULL, A((uint32_t)p)); }
static uint32_t s_dec(obj p) { return sh_InterlockedDecrement(NULL, A((uint32_t)p)); }
static uint32_t s_xchg(obj p, uint32_t v) { return sh_InterlockedExchange(NULL, A((uint32_t)p, v)); }
static uint32_t s_xadd(obj p, uint32_t v) { return sh_InterlockedExchangeAdd(NULL, A((uint32_t)p, v)); }
static uint32_t s_cmpxchg(obj p, uint32_t v, uint32_t cmp) {
    return sh_InterlockedCompareExchange(NULL, A((uint32_t)p, v, cmp));
}
static obj s_sl_new(void) {
    uint32_t h = galloc(8u);
    sh_InitializeSListHead(NULL, A(h));
    return h;
}
static obj s_sl_entry(uint32_t index) { /* Next, then the index */
    uint32_t e = galloc(8u);
    wr32(e + 4u, index);
    return e;
}
static obj s_sl_push(obj h, obj e) { return sh_InterlockedPushEntrySList(NULL, A((uint32_t)h, (uint32_t)e)); }
static obj s_sl_pop(obj h) { return sh_InterlockedPopEntrySList(NULL, A((uint32_t)h)); }
static obj s_sl_flush(obj h) { return sh_InterlockedFlushSList(NULL, A((uint32_t)h)); }
static obj s_sl_next(obj e) { return rd32((uint32_t)e); }
static uint32_t s_sl_index(obj e) { return rd32((uint32_t)e + 4u); }
static uint32_t s_sl_depth(obj h) { return sh_QueryDepthSList(NULL, A((uint32_t)h)); }
static uint32_t s_tls_alloc(void) { return sh_TlsAlloc(NULL, A(0u)); }
static int s_tls_set(uint32_t i, uint32_t v) { return sh_TlsSetValue(NULL, A(i, v)) != 0u; }
static uint32_t s_tls_get(uint32_t i) { return sh_TlsGetValue(NULL, A(i)); }
static uint32_t s_fls_alloc(void) { return sh_FlsAlloc(NULL, A(0u)); }
static int s_fls_set(uint32_t i, uint32_t v) { return sh_FlsSetValue(NULL, A(i, v)) != 0u; }
static uint32_t s_fls_get(uint32_t i) { return sh_TlsGetValue(NULL, A(i)); } /* FlsGetValue's shim */
static uint32_t s_name_w(const wchar_t *name) {
    if (name == NULL) {
        return 0u;
    }
    memcpy(GP(scratch() + 0x800u), name, (wcslen(name) + 1u) * sizeof *name);
    return scratch() + 0x800u;
}
static uint32_t s_event_new(int manual, int initial, const wchar_t *name) {
    return sh_CreateEventW(NULL, A(0u, (uint32_t)manual, (uint32_t)initial, s_name_w(name)));
}
static uint32_t s_mutex_new(int owned, const wchar_t *name) {
    return sh_CreateMutexW(NULL, A(0u, (uint32_t)owned, s_name_w(name)));
}
static uint32_t s_sem_new(int32_t initial, int32_t max, const char *name) {
    uint32_t n = 0u;
    if (name != NULL) {
        n = scratch() + 0x800u;
        memcpy(GP(n), name, strlen(name) + 1u);
    }
    return sh_CreateSemaphoreA(NULL, A(0u, (uint32_t)initial, (uint32_t)max, n));
}
static int s_set_event(uint32_t h) { return sh_SetEvent(NULL, A(h)) != 0u; }
static int s_reset_event(uint32_t h) { return sh_ResetEvent(NULL, A(h)) != 0u; }
static int s_release_mutex(uint32_t h) { return sh_ReleaseMutex(NULL, A(h)) != 0u; }
static int s_release_sem(uint32_t h, int32_t n, uint32_t *prev) {
    uint32_t p = scratch() + 0xc00u, ok;
    wr32(p, *prev);
    ok = sh_ReleaseSemaphore(NULL, A(h, (uint32_t)n, p));
    *prev = rd32(p);
    return ok != 0u;
}
static uint32_t s_wait1(uint32_t h, uint32_t ms, int alertable) {
    return alertable ? sh_WaitForSingleObjectEx(NULL, A(h, ms, 1u)) : sh_WaitForSingleObject(NULL, A(h, ms));
}
static uint32_t s_waitn(uint32_t n, const uint32_t *hs, int all, uint32_t ms, int alertable) {
    uint32_t arr = scratch(), i;
    for (i = 0u; i < n && i < 128u; ++i) {
        wr32(arr + 4u * i, hs[i]);
    }
    return alertable ? sh_WaitForMultipleObjectsEx(NULL, A(n, arr, (uint32_t)all, ms, 1u))
                     : sh_WaitForMultipleObjects(NULL, A(n, arr, (uint32_t)all, ms));
}
static int s_srw_try(obj l) { return sh_TryAcquireSRWLockExclusive(NULL, A((uint32_t)l)) != 0u; }
static int s_cv_sleep_srw(obj cv, obj l, uint32_t ms, uint32_t flags) {
    return sh_SleepConditionVariableSRW(NULL, A((uint32_t)cv, (uint32_t)l, ms, flags)) != 0u;
}
static const ops SHIMS = {
    "shims", s_get_error, s_set_error, s_cs_new, s_cs_enter, s_cs_leave, s_cs_try, s_cs_fields, s_cv_new,
    s_cv_wake, s_cv_wake, s_cv_sleep, s_srw_new, s_srw_acquire, s_srw_release, s_word, s_long_new, s_inc,
    s_dec, s_xchg, s_xadd, s_cmpxchg, s_sl_new, s_sl_entry, s_sl_push, s_sl_pop, s_sl_flush, s_sl_next,
    s_sl_index, s_sl_depth, s_tls_alloc, s_tls_set, s_tls_get, s_fls_alloc, s_fls_set, s_fls_get, s_event_new,
    s_mutex_new, s_sem_new, s_set_event, s_reset_event, s_release_mutex, s_release_sem, s_wait1, s_waitn,
    s_srw_try, s_cv_sleep_srw,
};

/* ---- recording, threads, time ------------------------------------------------------------------------------ */

#define MAX_VALUES 160
typedef struct rec {
    int n, broken;
    struct {
        char label[64];
        uint32_t v;
        const char *why; /* note(): may differ, and why */
        int must;        /* check(): must hold */
    } e[MAX_VALUES];
} rec;

static const ops *O;   /* the operations the running scenario uses */
static rec *R;         /* what it records */
static int g_scale = 1; /* --long: 10 */

static void add(const char *label, uint32_t v, const char *why, int must) {
    if (R->n == MAX_VALUES) {
        printf("FAILED   too many values recorded\n");
        exit(1);
    }
    snprintf(R->e[R->n].label, sizeof R->e[R->n].label, "%s", label);
    R->e[R->n].v = v;
    R->e[R->n].why = why;
    R->e[R->n].must = must;
    ++R->n;
    if (must && v == 0u) {
        printf("FAILED   %s on %s: %s\n", "check", O->name, label);
        R->broken = 1;
    }
}
static void put(const char *label, uint32_t v) { add(label, v, NULL, 0); }
static void note(const char *label, uint32_t v, const char *why) { add(label, v, why, 0); }
static void check(const char *label, int cond) { add(label, cond != 0, NULL, 1); }
static void putf(uint32_t v, const char *fmt, ...) {
    char label[64];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(label, sizeof label, fmt, ap);
    va_end(ap);
    put(label, v);
}
static void info(const char *fmt, ...) {
    va_list ap;
    printf("    info %-7s ", O->name);
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
}

static double now_ms(void) {
    static LARGE_INTEGER f;
    LARGE_INTEGER t;
    if (f.QuadPart == 0) {
        QueryPerformanceFrequency(&f);
    }
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart * 1000.0 / (double)f.QuadPart;
}

static HANDLE spawn(LPTHREAD_START_ROUTINE fn, void *arg) {
    HANDLE h = CreateThread(NULL, 0u, fn, arg, 0u, NULL);
    if (h == NULL) {
        printf("FAILED   CreateThread\n");
        exit(1);
    }
    return h;
}
static void join(HANDLE h) {
    WaitForSingleObject(h, INFINITE);
    CloseHandle(h);
}
static void join_all(HANDLE *h, int n) {
    int i;
    for (i = 0; i < n; ++i) {
        join(h[i]);
    }
}
/* Waits for *v to reach at least target (the harness's own polling, not an operation under test). */
static int reach(volatile long *v, long target, DWORD ms) {
    double end = now_ms() + ms;
    while (*v < target) {
        if (now_ms() > end) {
            return 0;
        }
        Sleep(1);
    }
    return 1;
}
static void name_of(wchar_t *out, size_t cap, const char *tag) {
    swprintf(out, cap, L"Local\\live_sync_%lu_%hs_%hs", GetCurrentProcessId(), O->name, tag);
}

/* ---- critical sections -------------------------------------------------------------------------------------- */

static const char *const CS_FIELD[6] = {"DebugInfo", "LockCount", "RecursionCount", "OwningThread", "LockSemaphore", "SpinCount"};
#define WHY_LOCKCOUNT "while held: Windows keeps a lock bit and a waiter count in LockCount, the shim counts entries less one"
#define WHY_SPIN "Windows turns a spin count of 0 into its default and keeps InitializeCriticalSectionEx's flags in the top byte; the shim stores the count it is given"
#define WHY_WAITED "after threads have waited on it Windows' section has a debug record, LockSemaphore ffffffff and a spin count it adjusts; the shim's stay as initialised"

/* The fields a caller can read. why_spin: SpinCount may differ; waited: threads have waited on the section. */
static void put_fields_why(obj cs, const char *what, const char *why_spin, int waited) {
    uint32_t f[6];
    int i;
    O->cs_fields(cs, f);
    for (i = 0; i < 6; ++i) {
        char label[64];
        snprintf(label, sizeof label, "%s: %s", what, CS_FIELD[i]);
        if (i == 3) {
            put(label, f[3] == 0u ? 0u : f[3] == GetCurrentThreadId() ? 1u : 2u); /* none, this thread, another */
        } else if (i == 1 && f[2] != 0u) {
            note(label, f[1], WHY_LOCKCOUNT);
        } else if (waited && (i == 0 || i == 4 || i == 5)) {
            note(label, f[i], WHY_WAITED);
        } else if (i == 5 && why_spin != NULL) {
            note(label, f[i], why_spin);
        } else {
            put(label, f[i]);
        }
    }
}
static void put_fields(obj cs, const char *what) { put_fields_why(cs, what, NULL, 0); }
static void put_fields_waited(obj cs, const char *what) { put_fields_why(cs, what, NULL, 1); }

static void sc_cs_fields(void) {
    static const struct {
        const char *name;
        int how;
        uint32_t spin, flags;
        const char *why_spin;
    } kinds[] = {
        {"Initialize", 0, 0u, 0u, NULL},
        {"AndSpinCount(4000)", 1, 4000u, 0u, NULL},
        {"AndSpinCount(0)", 1, 0u, 0u, WHY_SPIN},
        {"Ex(4000, 0)", 2, 4000u, 0u, NULL},
        {"Ex(4000, NO_DEBUG_INFO)", 2, 4000u, CRITICAL_SECTION_NO_DEBUG_INFO, WHY_SPIN},
    };
    size_t k;
    for (k = 0u; k < sizeof kinds / sizeof kinds[0]; ++k) {
        obj cs = O->cs_new(kinds[k].how, kinds[k].spin, kinds[k].flags);
        char what[64];
        snprintf(what, sizeof what, "%s, new", kinds[k].name);
        put_fields_why(cs, what, kinds[k].why_spin, 0);
        O->cs_enter(cs);
        snprintf(what, sizeof what, "%s, held", kinds[k].name);
        put_fields_why(cs, what, kinds[k].why_spin, 0);
        O->cs_leave(cs);
        snprintf(what, sizeof what, "%s, left", kinds[k].name);
        put_fields_why(cs, what, kinds[k].why_spin, 0);
    }
}

static void sc_cs_recursion(void) {
    obj cs = O->cs_new(0, 0u, 0u);
    O->cs_enter(cs);
    O->cs_enter(cs);
    put_fields(cs, "entered twice");
    put("TryEnter by the owner", (uint32_t)O->cs_try(cs));
    put_fields(cs, "and once more by TryEnter");
    O->cs_leave(cs);
    O->cs_leave(cs);
    put_fields(cs, "left twice");
    O->cs_leave(cs);
    put_fields(cs, "left three times");
}

typedef struct cs_x {
    obj cs;
    HANDLE step[6];
    DWORD tid;
    volatile long entered;
} cs_x;
static DWORD WINAPI cs_owner_thread(void *p) {
    cs_x *x = p;
    O->cs_enter(x->cs);
    O->cs_enter(x->cs);
    x->tid = GetCurrentThreadId();
    SetEvent(x->step[0]);
    WaitForSingleObject(x->step[1], INFINITE);
    O->cs_leave(x->cs);
    SetEvent(x->step[2]);
    WaitForSingleObject(x->step[3], INFINITE);
    O->cs_leave(x->cs);
    SetEvent(x->step[4]);
    WaitForSingleObject(x->step[5], INFINITE); /* the main thread holds it now */
    O->cs_enter(x->cs);
    x->entered = 1;
    O->cs_leave(x->cs);
    return 0;
}
static void sc_cs_threads(void) {
    cs_x x = {0};
    uint32_t f[6];
    HANDLE t;
    int i;
    x.cs = O->cs_new(0, 0u, 0u);
    for (i = 0; i < 6; ++i) {
        x.step[i] = CreateEventW(NULL, FALSE, FALSE, NULL);
    }
    t = spawn(cs_owner_thread, &x);
    WaitForSingleObject(x.step[0], INFINITE);
    put("TryEnter while another thread holds it twice", (uint32_t)O->cs_try(x.cs));
    O->cs_fields(x.cs, f);
    put("  OwningThread is that thread", f[3] == x.tid);
    put("  RecursionCount", f[2]);
    SetEvent(x.step[1]);
    WaitForSingleObject(x.step[2], INFINITE);
    put("TryEnter while it holds it once", (uint32_t)O->cs_try(x.cs));
    SetEvent(x.step[3]);
    WaitForSingleObject(x.step[4], INFINITE);
    put("TryEnter once it left", (uint32_t)O->cs_try(x.cs));
    put_fields(x.cs, "taken by TryEnter");
    SetEvent(x.step[5]);
    Sleep(30);
    put("the other thread entered while this one holds it", (uint32_t)x.entered);
    O->cs_leave(x.cs);
    join(t);
    put("the other thread entered after", (uint32_t)x.entered);
    put_fields_waited(x.cs, "at the end");
    for (i = 0; i < 6; ++i) {
        CloseHandle(x.step[i]);
    }
}

static DWORD WINAPI cs_exit_thread(void *p) {
    cs_x *x = p;
    O->cs_enter(x->cs);
    O->cs_enter(x->cs);
    x->tid = GetCurrentThreadId();
    return 0; /* ends holding it */
}
static void sc_cs_exit_holding(void) {
    cs_x x = {0};
    uint32_t f[6];
    x.cs = O->cs_new(0, 0u, 0u);
    join(spawn(cs_exit_thread, &x));
    put("TryEnter after its owner ended", (uint32_t)O->cs_try(x.cs));
    O->cs_fields(x.cs, f);
    put("OwningThread is the ended thread", f[3] == x.tid);
    put("RecursionCount", f[2]);
}

#define STRESS_THREADS 8
static struct {
    obj cs, cv[2], lock, mutex, event[2], sem;
    volatile long inside, violations, owner_bad, counter, done, arrived, slow, slow_try;
    volatile long queue[4], head, tail, count, produced, consumed;
    volatile long long sum;
    int iters;
    int srw; /* the queue's condition variables are slept on with the slim lock S.lock, not the section S.cs */
} S;

static DWORD WINAPI cs_stress_thread(void *p) {
    int i;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        double t0 = now_ms();
        uint32_t f[6];
        if (i % 5 == 0) {
            while (!O->cs_try(S.cs)) {
                SwitchToThread();
            }
        } else {
            O->cs_enter(S.cs);
        }
        if (now_ms() - t0 > 45.0) { /* a lost wake-up costs a waiter its 50 ms WaitOnAddress slice */
            _InterlockedIncrement(i % 5 == 0 ? &S.slow_try : &S.slow);
        }
        if (_InterlockedIncrement(&S.inside) != 1) {
            _InterlockedIncrement(&S.violations);
        }
        O->cs_fields(S.cs, f);
        if (f[3] != GetCurrentThreadId()) {
            _InterlockedIncrement(&S.owner_bad);
        }
        if (i % 7 == 0) {
            O->cs_enter(S.cs);
            S.counter = S.counter + 1;
            O->cs_leave(S.cs);
        } else {
            S.counter = S.counter + 1;
        }
        _InterlockedDecrement(&S.inside);
        O->cs_leave(S.cs);
    }
    return 0;
}
static void sc_cs_stress(void) {
    HANDLE t[STRESS_THREADS];
    int i;
    memset(&S, 0, sizeof S);
    S.iters = 20000 * g_scale;
    S.cs = O->cs_new(1, 4000u, 0u);
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(cs_stress_thread, NULL);
    }
    join_all(t, STRESS_THREADS);
    check("every entry counted", S.counter == (long)STRESS_THREADS * S.iters);
    check("never two owners", S.violations == 0);
    check("OwningThread is the owner while held", S.owner_bad == 0);
    put_fields_waited(S.cs, "after");
    info("%d threads x %d entries: %ld EnterCriticalSection and %ld TryEnterCriticalSection loops took longer than 45 ms",
         STRESS_THREADS, S.iters, S.slow, S.slow_try);
    check("at most 1 in 1000 entries took over 45 ms", S.slow + S.slow_try <= (long)STRESS_THREADS * S.iters / 1000);
}

/* Waiters queued on a held section (kind 0) or slim lock (1), or asleep on a condition variable with a section (2)
 * or a slim lock (3): once the owner leaves, or wakes them all, every one of them gets it in turn. A wake-up the
 * shims lost would show as a waiter that sleeps out its 50 ms WaitOnAddress slice, so a round that takes 20 ms or
 * more is slow. */
static DWORD WINAPI queue_thread(void *p) {
    int kind = (int)(intptr_t)p;
    if (kind == 3) {
        O->srw_acquire(S.lock);
        _InterlockedIncrement(&S.arrived);
        while (!S.done) {
            O->cv_sleep_srw(S.cv[0], S.lock, INFINITE, 0u);
        }
    } else if (kind == 2) {
        O->cs_enter(S.cs);
        _InterlockedIncrement(&S.arrived);
        while (!S.done) {
            O->cv_sleep(S.cv[0], S.cs, INFINITE);
        }
    } else {
        _InterlockedIncrement(&S.arrived);
        if (kind == 1) {
            O->srw_acquire(S.lock);
        } else {
            O->cs_enter(S.cs);
        }
    }
    S.counter = S.counter + 1;
    if (kind == 1 || kind == 3) {
        O->srw_release(S.lock);
    } else {
        O->cs_leave(S.cs);
    }
    return 0;
}
static void handoff(int kind) {
    HANDLE t[STRESS_THREADS];
    int round, i, rounds = 20 * g_scale, slow = 0;
    double worst = 0.0, best = 1e9;
    memset(&S, 0, sizeof S);
    if (kind == 1 || kind == 3) {
        S.lock = O->srw_new();
    } else {
        S.cs = O->cs_new(0, 0u, 0u);
    }
    if (kind >= 2) {
        S.cv[0] = O->cv_new();
    }
    for (round = 0; round < rounds; ++round) {
        double t0, took;
        S.arrived = 0;
        S.done = 0;
        if (kind == 1) {
            O->srw_acquire(S.lock);
        } else if (kind == 0) {
            O->cs_enter(S.cs);
        }
        for (i = 0; i < STRESS_THREADS; ++i) {
            t[i] = spawn(queue_thread, (void *)(intptr_t)kind);
        }
        /* Then 5 ms for them to fall asleep, both timed by the performance counter rather than Sleep's 1-16 ms
         * steps: the wake comes about 45 ms before the slice a sleeper began on arrival runs out. */
        t0 = now_ms();
        while (S.arrived < STRESS_THREADS && now_ms() - t0 < 5000.0) {
            SwitchToThread();
        }
        for (t0 = now_ms() + 5.0; now_ms() < t0;) {
            SwitchToThread();
        }
        if (kind == 2) {
            O->cs_enter(S.cs); /* every sleeper has left the section for its sleep */
        } else if (kind == 3) {
            O->srw_acquire(S.lock); /* every sleeper has let go of the lock for its sleep */
        }
        t0 = now_ms();
        if (kind == 3) {
            S.done = 1;
            O->cv_wake_all(S.cv[0]);
            O->srw_release(S.lock);
        } else if (kind == 1) {
            O->srw_release(S.lock);
        } else {
            if (kind == 2) {
                S.done = 1;
                O->cv_wake_all(S.cv[0]);
            }
            O->cs_leave(S.cs);
        }
        join_all(t, STRESS_THREADS);
        took = now_ms() - t0;
        worst = took > worst ? took : worst;
        best = took < best ? took : best;
        slow += took >= 20.0;
    }
    check("every queued waiter got it", S.counter == (long)rounds * STRESS_THREADS);
    if (kind == 0) {
        put_fields_waited(S.cs, "after");
    } else {
        put("after: word", O->word(kind == 1 ? S.lock : S.cv[0]));
    }
    if (kind == 3) {
        put("after: lock word", O->word(S.lock));
    }
    info("%d rounds of %d queued waiters: %.1f-%.1f ms a round, %d took 20 ms or more", rounds, STRESS_THREADS, best,
         worst, slow);
    check("at most 1 in 4 rounds took 20 ms or more", slow * 4 <= rounds);
}
static void sc_cs_handoff(void) { handoff(0); }
static void sc_srw_handoff(void) { handoff(1); }
static void sc_cv_handoff(void) { handoff(2); }
static void sc_cv_srw_handoff(void) { handoff(3); }

/* ---- condition variables ------------------------------------------------------------------------------------ */

static void sc_cv_basic(void) {
    obj cs = O->cs_new(0, 0u, 0u), cv = O->cv_new();
    uint32_t f[6];
    put("new: word", O->word(cv));
    O->cs_enter(cs);
    O->set_error(0u);
    put("SleepConditionVariableCS(0 ms)", (uint32_t)O->cv_sleep(cv, cs, 0u));
    put("  last error", O->get_error());
    O->cs_fields(cs, f);
    put("  holds the section again", f[3] == GetCurrentThreadId() && f[2] == 1u);
    O->set_error(0u);
    put("SleepConditionVariableCS(20 ms)", (uint32_t)O->cv_sleep(cv, cs, 20u));
    put("  last error", O->get_error());
    O->cs_fields(cs, f);
    put("  holds the section again", f[3] == GetCurrentThreadId() && f[2] == 1u);
    put("  word", O->word(cv));
    O->cs_leave(cs);
    O->cv_wake(cv);
    O->cv_wake_all(cv);
    put("woken with nobody waiting: word", O->word(cv));
    O->cs_enter(cs);
    put("a wake-up with nobody waiting is not kept", (uint32_t)O->cv_sleep(cv, cs, 10u));
    O->cs_leave(cs);
    put_fields(cs, "the section after");
}

typedef struct cv_x {
    obj cs, cv;
    volatile long ready, returns, go, entered_during;
    uint32_t r, depth_after, owner_after;
    HANDLE sleeping;
} cv_x;
static DWORD WINAPI cv_waiter_thread(void *p) {
    cv_x *x = p;
    O->cs_enter(x->cs);
    _InterlockedIncrement(&x->ready);
    while (!x->go) {
        O->cv_sleep(x->cv, x->cs, INFINITE);
        _InterlockedIncrement(&x->returns);
    }
    O->cs_leave(x->cs);
    return 0;
}
static void sc_cv_wake_counts(void) {
    cv_x x = {0};
    HANDLE t[4];
    int i;
    x.cs = O->cs_new(0, 0u, 0u);
    x.cv = O->cv_new();
    for (i = 0; i < 4; ++i) {
        t[i] = spawn(cv_waiter_thread, &x);
    }
    reach(&x.ready, 4, 5000u);
    O->cs_enter(x.cs); /* every waiter has left the section for its sleep */
    O->cv_wake(x.cv);
    O->cs_leave(x.cs);
    reach(&x.returns, 1, 5000u);
    Sleep(50);
    note("sleeps that returned after one WakeConditionVariable", (uint32_t)x.returns,
         "the shim wakes every waiter, which the interface allows: a waiter rechecks its condition");
    O->cs_enter(x.cs);
    x.go = 1;
    O->cv_wake_all(x.cv);
    O->cs_leave(x.cs);
    join_all(t, 4);
    check("every waiter returned after WakeAllConditionVariable", x.returns >= 4);
    put("word when nobody waits", O->word(x.cv));
}

static DWORD WINAPI cv_recursive_thread(void *p) {
    cv_x *x = p;
    uint32_t f[6];
    O->cs_enter(x->cs);
    O->cs_enter(x->cs);
    SetEvent(x->sleeping);
    x->r = (uint32_t)O->cv_sleep(x->cv, x->cs, 500u);
    O->cs_fields(x->cs, f);
    x->depth_after = f[2];
    x->owner_after = f[3] == GetCurrentThreadId();
    O->cs_leave(x->cs);
    O->cs_leave(x->cs);
    return 0;
}
/* The interface asks for a section entered once; this records what each does with one entered twice: whether
 * another thread can enter it during the sleep, and how the sleeper holds it after. */
static void sc_cv_recursive(void) {
    cv_x x = {0};
    HANDLE t;
    x.cs = O->cs_new(0, 0u, 0u);
    x.cv = O->cv_new();
    x.sleeping = CreateEventW(NULL, FALSE, FALSE, NULL);
    t = spawn(cv_recursive_thread, &x);
    WaitForSingleObject(x.sleeping, INFINITE);
    Sleep(50);
    x.entered_during = O->cs_try(x.cs);
    if (x.entered_during) {
        O->cs_leave(x.cs);
    }
    join(t);
    put("another thread enters the section during the sleep", (uint32_t)x.entered_during);
    put("the sleep times out", x.r);
    put("RecursionCount after the sleep", x.depth_after);
    put("the sleeper owns it after the sleep", x.owner_after);
    CloseHandle(x.sleeping);
}

/* A bounded queue, four producers and four consumers, one section and two condition variables. A sleep that a
 * lost wake-up leaves to its 50 ms WaitOnAddress slice takes over 45 ms. */
static void q_enter(void) {
    if (S.srw) {
        O->srw_acquire(S.lock);
    } else {
        O->cs_enter(S.cs);
    }
}
static void q_leave(void) {
    if (S.srw) {
        O->srw_release(S.lock);
    } else {
        O->cs_leave(S.cs);
    }
}
static void cv_sleep_timed(obj cv) {
    double t0 = now_ms();
    if (S.srw) {
        O->cv_sleep_srw(cv, S.lock, INFINITE, 0u);
    } else {
        O->cv_sleep(cv, S.cs, INFINITE);
    }
    if (now_ms() - t0 > 45.0) {
        _InterlockedIncrement(&S.slow);
    }
}
static DWORD WINAPI cv_producer_thread(void *p) {
    int i, base = (int)(intptr_t)p * S.iters;
    for (i = 0; i < S.iters; ++i) {
        q_enter();
        while (S.count == 4) {
            cv_sleep_timed(S.cv[1]);
        }
        S.queue[S.tail] = base + i + 1;
        S.tail = (S.tail + 1) % 4;
        S.count = S.count + 1;
        S.produced = S.produced + 1;
        O->cv_wake(S.cv[0]);
        q_leave();
    }
    return 0;
}
static DWORD WINAPI cv_consumer_thread(void *p) {
    (void)p;
    for (;;) {
        q_enter();
        while (S.count == 0 && !S.done) {
            cv_sleep_timed(S.cv[0]);
        }
        if (S.count == 0) {
            q_leave();
            return 0;
        }
        S.sum = S.sum + S.queue[S.head];
        S.head = (S.head + 1) % 4;
        S.count = S.count - 1;
        S.consumed = S.consumed + 1;
        O->cv_wake(S.cv[1]);
        q_leave();
    }
}
/* srw: the slim lock (SleepConditionVariableSRW) in place of the section */
static void cv_queue(int srw) {
    HANDLE prod[4], cons[4];
    long long n;
    int i;
    memset(&S, 0, sizeof S);
    S.iters = 5000 * g_scale;
    S.srw = srw;
    if (srw) {
        S.lock = O->srw_new();
    } else {
        S.cs = O->cs_new(1, 4000u, 0u);
    }
    S.cv[0] = O->cv_new();
    S.cv[1] = O->cv_new();
    for (i = 0; i < 4; ++i) {
        cons[i] = spawn(cv_consumer_thread, NULL);
        prod[i] = spawn(cv_producer_thread, (void *)(intptr_t)i);
    }
    join_all(prod, 4);
    q_enter();
    S.done = 1;
    O->cv_wake_all(S.cv[0]);
    q_leave();
    join_all(cons, 4);
    n = 4LL * S.iters;
    check("every item consumed", S.consumed == n && S.produced == n);
    check("each once", S.sum == n * (n + 1) / 2);
    info("%lld items: %ld sleeps took longer than 45 ms", n, S.slow);
    check("at most 1 in 1000 items had a sleep over 45 ms", S.slow <= n / 1000);
    put("not-empty word when nobody waits", O->word(S.cv[0]));
    put("not-full word when nobody waits", O->word(S.cv[1]));
    if (srw) {
        put("the lock word after", O->word(S.lock));
    } else {
        put_fields_waited(S.cs, "the section after");
    }
}
static void sc_cv_queue(void) { cv_queue(0); }
static void sc_cv_srw_queue(void) { cv_queue(1); }

/* ---- slim locks --------------------------------------------------------------------------------------------- */

static DWORD WINAPI srw_stress_thread(void *p) {
    int i;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        double t0 = now_ms();
        O->srw_acquire(S.lock);
        if (now_ms() - t0 > 45.0) { /* a lost wake-up costs a waiter its 50 ms WaitOnAddress slice */
            _InterlockedIncrement(&S.slow);
        }
        if (_InterlockedIncrement(&S.inside) != 1) {
            _InterlockedIncrement(&S.violations);
        }
        S.counter = S.counter + 1;
        _InterlockedDecrement(&S.inside);
        O->srw_release(S.lock);
    }
    return 0;
}
static DWORD WINAPI srw_exit_thread(void *p) {
    O->srw_acquire((obj)p);
    return 0;
}
static void sc_srw(void) {
    HANDLE t[STRESS_THREADS];
    obj l = O->srw_new();
    int i;
    put("new: word", O->word(l));
    O->srw_acquire(l);
    put("held: word", O->word(l));
    O->srw_release(l);
    put("released: word", O->word(l));
    memset(&S, 0, sizeof S);
    S.iters = 20000 * g_scale;
    S.lock = O->srw_new();
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(srw_stress_thread, NULL);
    }
    join_all(t, STRESS_THREADS);
    check("every acquisition counted", S.counter == (long)STRESS_THREADS * S.iters);
    check("never two owners", S.violations == 0);
    info("%d threads x %d acquisitions: %ld took longer than 45 ms", STRESS_THREADS, S.iters, S.slow);
    check("at most 1 in 1000 acquisitions took over 45 ms", S.slow <= (long)STRESS_THREADS * S.iters / 1000);
    put("after the stress: word", O->word(S.lock));
    l = O->srw_new();
    join(spawn(srw_exit_thread, (void *)l));
    put("its owner ended holding it: word", O->word(l));
}

/* TryAcquireSRWLockExclusive: free, held by the caller (a slim lock is not recursive), held by another thread; then
 * many threads, some taking the lock only by trying. */
typedef struct srw_x {
    obj l, cv;
    HANDLE held, go;
    volatile long ready, returns, quit;
} srw_x;
static DWORD WINAPI srw_holder_thread(void *p) {
    srw_x *x = p;
    O->srw_acquire(x->l);
    SetEvent(x->held);
    WaitForSingleObject(x->go, INFINITE);
    O->srw_release(x->l);
    return 0;
}
static DWORD WINAPI srw_try_stress_thread(void *p) {
    int i;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        if (i % 3 == 0) {
            while (!O->srw_try(S.lock)) {
                SwitchToThread();
            }
        } else {
            O->srw_acquire(S.lock);
        }
        if (_InterlockedIncrement(&S.inside) != 1) {
            _InterlockedIncrement(&S.violations);
        }
        S.counter = S.counter + 1;
        _InterlockedDecrement(&S.inside);
        O->srw_release(S.lock);
    }
    return 0;
}
static void sc_srw_try(void) {
    HANDLE t[STRESS_THREADS];
    srw_x x = {0};
    int i;
    x.l = O->srw_new();
    put("TryAcquire of a free lock", (uint32_t)O->srw_try(x.l));
    put("  word", O->word(x.l));
    put("TryAcquire by its owner", (uint32_t)O->srw_try(x.l));
    put("  word", O->word(x.l));
    O->srw_release(x.l);
    put("released: word", O->word(x.l));
    x.held = CreateEventW(NULL, FALSE, FALSE, NULL);
    x.go = CreateEventW(NULL, FALSE, FALSE, NULL);
    t[0] = spawn(srw_holder_thread, &x);
    WaitForSingleObject(x.held, INFINITE);
    put("TryAcquire while another thread holds it", (uint32_t)O->srw_try(x.l));
    put("  word", O->word(x.l));
    SetEvent(x.go);
    join(t[0]);
    put("TryAcquire once it let go", (uint32_t)O->srw_try(x.l));
    O->srw_release(x.l);
    CloseHandle(x.held);
    CloseHandle(x.go);
    memset(&S, 0, sizeof S);
    S.iters = 20000 * g_scale;
    S.lock = O->srw_new();
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(srw_try_stress_thread, NULL);
    }
    join_all(t, STRESS_THREADS);
    check("every acquisition counted", S.counter == (long)STRESS_THREADS * S.iters);
    check("never two owners", S.violations == 0);
    put("after the stress: word", O->word(S.lock));
}

/* SleepConditionVariableSRW with the lock held exclusively: time-outs, its last error and the lock taken again,
 * flags it refuses, and the waiters each wake releases. */
static void sc_cv_srw_basic(void) {
    obj l = O->srw_new(), cv = O->cv_new();
    O->srw_acquire(l);
    O->set_error(0u);
    put("SleepConditionVariableSRW(0 ms)", (uint32_t)O->cv_sleep_srw(cv, l, 0u, 0u));
    put("  last error", O->get_error());
    put("  the lock is held again: word", O->word(l));
    O->set_error(0u);
    put("SleepConditionVariableSRW(20 ms)", (uint32_t)O->cv_sleep_srw(cv, l, 20u, 0u));
    put("  last error", O->get_error());
    put("  the lock is held again: word", O->word(l));
    put("  condition word", O->word(cv));
    O->set_error(0u);
    put("flags 2", (uint32_t)O->cv_sleep_srw(cv, l, 20u, 2u));
    put("  last error", O->get_error());
    put("  the lock word", O->word(l));
    put("  condition word", O->word(cv));
    O->srw_release(l);
    put("released: word", O->word(l));
    O->cv_wake(cv);
    O->cv_wake_all(cv);
    O->srw_acquire(l);
    put("a wake-up with nobody waiting is not kept", (uint32_t)O->cv_sleep_srw(cv, l, 10u, 0u));
    O->srw_release(l);
}
static DWORD WINAPI cv_srw_waiter_thread(void *p) {
    srw_x *x = p;
    O->srw_acquire(x->l);
    _InterlockedIncrement(&x->ready);
    while (!x->quit) {
        O->cv_sleep_srw(x->cv, x->l, INFINITE, 0u);
        _InterlockedIncrement(&x->returns);
    }
    O->srw_release(x->l);
    return 0;
}
static void sc_cv_srw_wake_counts(void) {
    srw_x x = {0};
    HANDLE t[4];
    int i;
    x.l = O->srw_new();
    x.cv = O->cv_new();
    for (i = 0; i < 4; ++i) {
        t[i] = spawn(cv_srw_waiter_thread, &x);
    }
    reach(&x.ready, 4, 5000u);
    O->srw_acquire(x.l); /* every waiter has let go of the lock for its sleep */
    O->cv_wake(x.cv);
    O->srw_release(x.l);
    reach(&x.returns, 1, 5000u);
    Sleep(50);
    note("sleeps that returned after one WakeConditionVariable", (uint32_t)x.returns,
         "the shim wakes every waiter, which the interface allows: a waiter rechecks its condition");
    O->srw_acquire(x.l);
    x.quit = 1;
    O->cv_wake_all(x.cv);
    O->srw_release(x.l);
    join_all(t, 4);
    check("every waiter returned after WakeAllConditionVariable", x.returns >= 4);
    put("condition word when nobody waits", O->word(x.cv));
    put("lock word", O->word(x.l));
}

/* ---- interlocked operations ------------------------------------------------------------------------------- */

static DWORD WINAPI interlocked_thread(void *p) {
    obj v = (obj)p;
    int i;
    for (i = 0; i < S.iters; ++i) {
        uint32_t seen;
        O->inc(v);
        O->xadd(v, 3u);
        O->dec(v);
        do {
            seen = O->xadd(v, 0u);
        } while (O->cmpxchg(v, seen + 2u, seen) != seen);
    }
    return 0;
}
static void sc_interlocked(void) {
    HANDLE t[STRESS_THREADS];
    obj v = O->long_new(0x7fffffffu);
    int i;
    put("Increment 7fffffff", O->inc(v));
    put("Decrement", O->dec(v));
    put("Exchange(5)", O->xchg(v, 5u));
    put("  value", O->word(v));
    put("ExchangeAdd(-7)", O->xadd(v, (uint32_t)-7));
    put("  value", O->word(v));
    put("CompareExchange(9, 1)", O->cmpxchg(v, 9u, 1u));
    put("  value", O->word(v));
    put("CompareExchange(9, fffffffe)", O->cmpxchg(v, 9u, 0xfffffffeu));
    put("  value", O->word(v));
    O->xchg(v, 0xffffffffu);
    put("Increment ffffffff", O->inc(v));
    memset(&S, 0, sizeof S);
    S.iters = 50000 * g_scale;
    v = O->long_new(0u);
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(interlocked_thread, (void *)v);
    }
    join_all(t, STRESS_THREADS);
    check("the stress total", O->word(v) == (uint32_t)(5 * STRESS_THREADS * S.iters));
}

/* ---- interlocked singly linked lists ----------------------------------------------------------------------- */

#define SL_ENTRIES 256
static obj g_sl_entry[SL_ENTRIES + 1];
static volatile long g_sl_busy[SL_ENTRIES + 1];
static uint32_t sl_idx(obj e) { return e == 0u ? 0xffffffffu : O->sl_index(e); }
static DWORD WINAPI slist_thread(void *p) {
    obj h = (obj)p;
    int i;
    for (i = 0; i < S.iters; ++i) {
        obj e = O->sl_pop(h);
        if (e == 0u) {
            continue;
        }
        if (_InterlockedExchange(&g_sl_busy[O->sl_index(e)], 1) != 0) {
            _InterlockedIncrement(&S.violations);
        }
        _InterlockedExchange(&g_sl_busy[O->sl_index(e)], 0);
        O->sl_push(h, e);
    }
    return 0;
}
static void sc_slist(void) {
    HANDLE t[STRESS_THREADS];
    obj h = O->sl_new(), e;
    uint32_t i, seen = 0u, dup = 0u;
    static uint8_t mark[SL_ENTRIES + 1];
    for (i = 1u; i <= 3u; ++i) {
        g_sl_entry[i] = O->sl_entry(i);
    }
    put("new: depth", O->sl_depth(h));
    put("pop from empty", sl_idx(O->sl_pop(h)));
    put("flush empty", sl_idx(O->sl_flush(h)));
    for (i = 1u; i <= 3u; ++i) {
        putf(sl_idx(O->sl_push(h, g_sl_entry[i])), "push %u returns", i);
    }
    put("depth", O->sl_depth(h));
    put("pop", sl_idx(O->sl_pop(h)));
    put("depth", O->sl_depth(h));
    e = O->sl_flush(h);
    put("flush returns", sl_idx(e));
    put("  then", sl_idx(O->sl_next(e)));
    put("  then", sl_idx(O->sl_next(O->sl_next(e))));
    put("depth after flush", O->sl_depth(h));
    memset(&S, 0, sizeof S);
    S.iters = 20000 * g_scale;
    h = O->sl_new();
    for (i = 1u; i <= SL_ENTRIES; ++i) {
        g_sl_entry[i] = O->sl_entry(i);
        g_sl_busy[i] = 0;
        O->sl_push(h, g_sl_entry[i]);
    }
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(slist_thread, (void *)h);
    }
    join_all(t, STRESS_THREADS);
    check("no entry popped twice at once", S.violations == 0);
    check("depth after the stress", O->sl_depth(h) == SL_ENTRIES);
    memset(mark, 0, sizeof mark);
    for (e = O->sl_flush(h); e != 0u; e = O->sl_next(e)) {
        uint32_t k = O->sl_index(e);
        if (k == 0u || k > SL_ENTRIES || mark[k]++ != 0u) {
            ++dup;
        }
        ++seen;
    }
    check("every entry on the list once", seen == SL_ENTRIES && dup == 0u);
}

/* ---- thread-local and fiber-local slots -------------------------------------------------------------------- */

static volatile long g_tls_got[STRESS_THREADS * 4];
static DWORD WINAPI tls_alloc_thread(void *p) {
    int i, k = (int)(intptr_t)p;
    for (i = 0; i < 4; ++i) {
        g_tls_got[k * 4 + i] = (long)O->tls_alloc();
    }
    return 0;
}
typedef struct tls_x {
    uint32_t slot, fls, seen, fls_seen, set;
} tls_x;
static DWORD WINAPI tls_other_thread(void *p) {
    tls_x *x = p;
    x->seen = O->tls_get(x->slot);
    x->fls_seen = O->fls_get(x->fls);
    x->set = (uint32_t)O->tls_set(x->slot, 0x2222u);
    return 0;
}
static void sc_tls(void) {
    HANDLE t[STRESS_THREADS];
    tls_x x = {0};
    int i, j, distinct = 1;
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(tls_alloc_thread, (void *)(intptr_t)i);
    }
    join_all(t, STRESS_THREADS);
    for (i = 0; i < STRESS_THREADS * 4; ++i) {
        for (j = 0; j < i; ++j) {
            distinct &= g_tls_got[i] != g_tls_got[j];
        }
        distinct &= (uint32_t)g_tls_got[i] != TLS_OUT_OF_INDEXES;
    }
    check("TlsAlloc from 8 threads at once: 32 distinct slots", distinct);
    x.slot = (uint32_t)g_tls_got[0];
    x.fls = O->fls_alloc();
    check("FlsAlloc", x.fls != FLS_OUT_OF_INDEXES);
    put("a new slot holds", O->tls_get(x.slot));
    put("TlsSetValue", (uint32_t)O->tls_set(x.slot, 0x1111u));
    put("FlsSetValue", (uint32_t)O->fls_set(x.fls, 0x3333u));
    join(spawn(tls_other_thread, &x));
    put("another thread reads the slot", x.seen);
    put("another thread reads the fiber slot", x.fls_seen);
    put("another thread sets it", x.set);
    put("this thread's value", O->tls_get(x.slot));
    put("this thread's fiber value", O->fls_get(x.fls));
    O->set_error(5u);
    O->tls_get(x.slot);
    put("TlsGetValue's last error", O->get_error());
}

/* ---- events, mutexes, semaphores ----------------------------------------------------------------------------- */

typedef struct wait_x {
    uint32_t h;
    volatile long released;
    uint32_t r;
} wait_x;
static DWORD WINAPI waiter_thread(void *p) {
    wait_x *x = p;
    x->r = O->wait1(x->h, INFINITE, 0);
    _InterlockedIncrement(&x->released);
    return 0;
}

static void sc_event(void) {
    wchar_t name[96];
    uint32_t e = O->event_new(0, 1, NULL), e2;
    put("auto-reset, signalled: wait(0)", O->wait1(e, 0u, 0));
    put("  again", O->wait1(e, 0u, 0));
    put("SetEvent", (uint32_t)O->set_event(e));
    put("  wait(0)", O->wait1(e, 0u, 0));
    O->set_error(0x4321u);
    O->set_event(e);
    put("  last error", O->get_error());
    put("SetEvent, ResetEvent", (uint32_t)O->reset_event(e));
    put("  last error", O->get_error());
    put("  wait(0)", O->wait1(e, 0u, 0));
    CloseHandle(H(e));
    e = O->event_new(1, 0, NULL);
    put("manual-reset: wait(0)", O->wait1(e, 0u, 0));
    O->set_event(e);
    put("  set: wait(0)", O->wait1(e, 0u, 0));
    put("  again", O->wait1(e, 0u, 0));
    O->reset_event(e);
    put("  reset: wait(0)", O->wait1(e, 0u, 0));
    CloseHandle(H(e));
    name_of(name, 96u, "event");
    O->set_error(77u);
    e = O->event_new(1, 0, name);
    put("named, new: last error", O->get_error());
    O->set_error(77u);
    e2 = O->event_new(0, 1, name);
    put("named, again: last error", O->get_error());
    put("  the same event: not signalled", O->wait1(e2, 0u, 0));
    O->set_event(e);
    put("  set through the first handle", O->wait1(e2, 0u, 0));
    CloseHandle(H(e));
    CloseHandle(H(e2));
    O->set_error(0u);
    put("SetEvent(NULL)", (uint32_t)O->set_event(0u));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("ResetEvent(NULL)", (uint32_t)O->reset_event(0u));
    put("  last error", O->get_error());
}

static void sc_event_release(void) {
    wait_x x[2] = {{0}};
    HANDLE t[2][4];
    int k, i;
    for (k = 0; k < 2; ++k) { /* auto-reset, then manual-reset */
        x[k].h = O->event_new(k, 0, NULL);
        for (i = 0; i < 4; ++i) {
            t[k][i] = spawn(waiter_thread, &x[k]);
        }
        Sleep(20);
    }
    O->set_event(x[0].h);
    reach(&x[0].released, 1, 5000u);
    Sleep(50);
    put("auto-reset, 4 waiters, one SetEvent: released", (uint32_t)x[0].released);
    for (i = 2; i <= 4; ++i) {
        O->set_event(x[0].h);
        reach(&x[0].released, i, 5000u);
    }
    join_all(t[0], 4);
    put("  three more: released", (uint32_t)x[0].released);
    put("  left signalled", O->wait1(x[0].h, 0u, 0));
    O->set_event(x[1].h);
    join_all(t[1], 4);
    put("manual-reset, 4 waiters, one SetEvent: released", (uint32_t)x[1].released);
    put("  results", x[0].r | x[1].r);
    put("  still signalled", O->wait1(x[1].h, 0u, 0));
    CloseHandle(H(x[0].h));
    CloseHandle(H(x[1].h));
}

/* Two threads hand a turn back and forth through two auto-reset events. */
static DWORD WINAPI pingpong_thread(void *p) {
    int i;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        if (O->wait1((uint32_t)S.event[0], INFINITE, 0) != WAIT_OBJECT_0) {
            _InterlockedIncrement(&S.violations);
        }
        S.counter = S.counter + 1;
        O->set_event((uint32_t)S.event[1]);
    }
    return 0;
}
static void sc_event_pingpong(void) {
    HANDLE t;
    int i;
    memset(&S, 0, sizeof S);
    S.iters = 5000 * g_scale;
    S.event[0] = O->event_new(0, 0, NULL);
    S.event[1] = O->event_new(0, 0, NULL);
    S.sem = O->event_new(0, 0, NULL); /* never set */
    t = spawn(pingpong_thread, NULL);
    for (i = 0; i < S.iters; ++i) {
        uint32_t hs[2] = {(uint32_t)S.event[1], (uint32_t)S.sem};
        O->set_event((uint32_t)S.event[0]);
        if (O->waitn(2u, hs, 0, INFINITE, 0) != WAIT_OBJECT_0) {
            _InterlockedIncrement(&S.violations);
        }
    }
    join(t);
    check("every turn handed over", S.counter == S.iters);
    check("every wait returned its event", S.violations == 0);
    put("auto-reset events left unsignalled", O->wait1((uint32_t)S.event[0], 0u, 0) == WAIT_TIMEOUT
                                                   && O->wait1((uint32_t)S.event[1], 0u, 0) == WAIT_TIMEOUT);
    CloseHandle(H((uint32_t)S.event[0]));
    CloseHandle(H((uint32_t)S.event[1]));
    CloseHandle(H((uint32_t)S.sem));
}

static DWORD WINAPI mutex_take_thread(void *p) {
    wait_x *x = p;
    x->r = O->wait1(x->h, INFINITE, 0);
    return 0; /* ends owning it */
}
static DWORD WINAPI mutex_release_thread(void *p) {
    wait_x *x = p;
    O->set_error(0u);
    x->released = O->release_mutex(x->h);
    x->r = O->get_error();
    return 0;
}
static void sc_mutex(void) {
    wchar_t name[96];
    wait_x x = {0};
    uint32_t m, m2, e, hs[2];
    O->set_error(77u);
    m = O->mutex_new(1, NULL);
    put("created owned: last error", O->get_error());
    put("the owner waits again", O->wait1(m, 0u, 0));
    x.h = m;
    join(spawn(mutex_release_thread, &x));
    put("another thread releases it", (uint32_t)x.released);
    put("  last error", x.r);
    O->set_error(0x4321u);
    put("release", (uint32_t)O->release_mutex(m));
    put("  last error", O->get_error());
    put("release", (uint32_t)O->release_mutex(m));
    O->set_error(0u);
    put("release once more", (uint32_t)O->release_mutex(m));
    put("  last error", O->get_error());
    put("free: wait(0)", O->wait1(m, 0u, 0));
    O->release_mutex(m);
    CloseHandle(H(m));

    name_of(name, 96u, "mutex");
    O->set_error(77u);
    m = O->mutex_new(0, name);
    put("named, new: last error", O->get_error());
    O->set_error(77u);
    m2 = O->mutex_new(0, name);
    put("named, again: last error", O->get_error());
    CloseHandle(H(m));
    CloseHandle(H(m2));

    /* Abandoned: the owner ends without releasing it. */
    x.h = m = O->mutex_new(0, NULL);
    join(spawn(mutex_take_thread, &x));
    put("abandoned: the owner's wait", x.r);
    O->set_error(0x4321u);
    put("  wait(0)", O->wait1(m, 0u, 0));
    put("  last error", O->get_error());
    put("  wait(0) again", O->wait1(m, 0u, 0));
    put("  release", (uint32_t)O->release_mutex(m));
    put("  release", (uint32_t)O->release_mutex(m));
    CloseHandle(H(m));
    e = O->event_new(1, 0, NULL);
    x.h = m = O->mutex_new(0, NULL);
    join(spawn(mutex_take_thread, &x));
    hs[0] = e;
    hs[1] = m;
    put("abandoned, wait for any of (event, mutex)", O->waitn(2u, hs, 0, 0u, 0));
    O->release_mutex(m);
    CloseHandle(H(m));
    O->set_event(e);
    x.h = m = O->mutex_new(0, NULL);
    join(spawn(mutex_take_thread, &x));
    hs[1] = m;
    put("abandoned, wait for all of (set event, mutex), 100 ms", O->waitn(2u, hs, 1, 100u, 0));
    O->release_mutex(m);
    CloseHandle(H(m));
    x.h = m = O->mutex_new(0, NULL);
    join(spawn(mutex_take_thread, &x));
    hs[1] = m;
    put("abandoned, wait for all of (set event, mutex), 0 ms", O->waitn(2u, hs, 1, 0u, 0));
    O->release_mutex(m);
    CloseHandle(H(m));
    CloseHandle(H(e));
}

static void sc_semaphore(void) {
    wchar_t wname[96];
    char name[96];
    uint32_t s, s2, prev;
    O->set_error(77u);
    s = O->sem_new(2, 3, NULL);
    put("(2, 3): last error", O->get_error());
    put("wait(0)", O->wait1(s, 0u, 0));
    put("wait(0)", O->wait1(s, 0u, 0));
    put("wait(0)", O->wait1(s, 0u, 0));
    prev = 0xaaaau;
    O->set_error(0x4321u);
    put("release 1", (uint32_t)O->release_sem(s, 1, &prev));
    put("  previous count", prev);
    put("  last error", O->get_error());
    put("release 2", (uint32_t)O->release_sem(s, 2, &prev));
    put("  previous count", prev);
    prev = 0xaaaau;
    O->set_error(0u);
    put("release 1 past the maximum", (uint32_t)O->release_sem(s, 1, &prev));
    put("  last error", O->get_error());
    put("  previous count", prev);
    O->set_error(0u);
    put("release 0", (uint32_t)O->release_sem(s, 0, &prev));
    put("  last error", O->get_error());
    put("wait(0)", O->wait1(s, 0u, 0));
    put("wait(0)", O->wait1(s, 0u, 0));
    put("wait(0)", O->wait1(s, 0u, 0));
    put("wait(0)", O->wait1(s, 0u, 0));
    CloseHandle(H(s));
    O->set_error(0u);
    put("(5, 3)", O->sem_new(5, 3, NULL));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("(-1, 3)", O->sem_new(-1, 3, NULL));
    put("  last error", O->get_error());
    name_of(wname, 96u, "semaphore");
    snprintf(name, sizeof name, "%ls", wname);
    O->set_error(77u);
    s = O->sem_new(0, 10, name);
    put("named, new: last error", O->get_error());
    O->set_error(77u);
    s2 = O->sem_new(5, 10, name);
    put("named, again: last error", O->get_error());
    put("  the same semaphore: wait(0)", O->wait1(s2, 0u, 0));
    CloseHandle(H(s));
    CloseHandle(H(s2));
}

static DWORD WINAPI sem_producer_thread(void *p) {
    int i;
    uint32_t prev = 0u;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        if (!O->release_sem((uint32_t)S.sem, 1, &prev)) {
            _InterlockedIncrement(&S.violations);
        }
    }
    return 0;
}
static DWORD WINAPI sem_consumer_thread(void *p) {
    int i;
    (void)p;
    for (i = 0; i < S.iters; ++i) {
        if (O->wait1((uint32_t)S.sem, INFINITE, 0) != WAIT_OBJECT_0) {
            _InterlockedIncrement(&S.violations);
        }
        _InterlockedIncrement(&S.consumed);
    }
    return 0;
}
static void sc_semaphore_stress(void) {
    HANDLE t[8];
    int i;
    memset(&S, 0, sizeof S);
    S.iters = 5000 * g_scale;
    S.sem = O->sem_new(0, 0x7fffffff, NULL);
    for (i = 0; i < 4; ++i) {
        t[i] = spawn(sem_consumer_thread, NULL);
        t[4 + i] = spawn(sem_producer_thread, NULL);
    }
    join_all(t, 8);
    check("every release and wait succeeded", S.violations == 0);
    check("every count consumed", S.consumed == 4L * S.iters);
    put("count left: wait(0)", O->wait1((uint32_t)S.sem, 0u, 0));
    CloseHandle(H((uint32_t)S.sem));
}

/* ---- waits ---------------------------------------------------------------------------------------------------- */

static void sc_wait_errors(void) {
    uint32_t hs[65], e = O->event_new(1, 1, NULL), i;
    for (i = 0u; i < 65u; ++i) {
        hs[i] = e;
    }
    O->set_error(0u);
    put("wait(NULL)", O->wait1(0u, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("wait for any of 0", O->waitn(0u, hs, 0, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("wait for any of 65", O->waitn(65u, hs, 0, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("wait for all of 65", O->waitn(65u, hs, 1, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("wait for any of (e, e)", O->waitn(2u, hs, 0, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    put("wait for all of (e, e)", O->waitn(2u, hs, 1, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0u);
    hs[1] = 0u;
    put("wait for any of (set event, NULL)", O->waitn(2u, hs, 0, 0u, 0));
    put("  last error", O->get_error());
    CloseHandle(H(e));
}

/* What a successful or timed-out wait leaves in the caller's last error. */
static void sc_wait_last_error(void) {
    uint32_t on = O->event_new(1, 1, NULL), off = O->event_new(1, 0, NULL), hs[2] = {on, on};
    O->set_error(0x4321u);
    put("wait(signalled)", O->wait1(on, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0x4321u);
    put("wait(unsignalled, 0)", O->wait1(off, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0x4321u);
    put("wait(unsignalled, 10)", O->wait1(off, 10u, 0));
    put("  last error", O->get_error());
    hs[1] = off;
    O->set_error(0x4321u);
    put("wait for any", O->waitn(2u, hs, 0, 0u, 0));
    put("  last error", O->get_error());
    O->set_error(0x4321u);
    put("wait for all, times out", O->waitn(2u, hs, 1, 10u, 0));
    put("  last error", O->get_error());
    O->set_event(off);
    O->set_error(0x4321u);
    put("wait for all, 10 ms", O->waitn(2u, hs, 1, 10u, 0));
    put("  last error", O->get_error());
    CloseHandle(H(on));
    CloseHandle(H(off));
}

static DWORD WINAPI set_later_thread(void *p) {
    const uint32_t *hs = p;
    Sleep(20);
    O->set_event(hs[0]);
    Sleep(30);
    O->set_event(hs[1]);
    return 0;
}
static void sc_wait_any_all(void) {
    uint32_t m0 = O->event_new(1, 0, NULL), m1 = O->event_new(1, 1, NULL), m2 = O->event_new(1, 1, NULL);
    uint32_t a1 = O->event_new(0, 1, NULL), a2 = O->event_new(0, 1, NULL), hs[3];
    HANDLE t;
    hs[0] = m0, hs[1] = m1, hs[2] = m2;
    put("any of (unset, set, set), 0 ms", O->waitn(3u, hs, 0, 0u, 0));
    put("all of (unset, set, set), 0 ms", O->waitn(3u, hs, 1, 0u, 0));
    put("all of (set, set), 0 ms", O->waitn(2u, hs + 1, 1, 0u, 0));
    put("all of (set, set), 10 ms", O->waitn(2u, hs + 1, 1, 10u, 0));
    O->reset_event(m1);
    put("any of (unset, unset), 0 ms", O->waitn(2u, hs, 0, 0u, 0));
    put("any of (unset, unset), 20 ms", O->waitn(2u, hs, 0, 20u, 0));
    hs[0] = a1, hs[1] = a2;
    put("all of (auto set, auto set), 0 ms", O->waitn(2u, hs, 1, 0u, 0));
    put("  then the first: wait(0)", O->wait1(a1, 0u, 0));
    put("  and the second", O->wait1(a2, 0u, 0));
    O->set_event(a1);
    hs[1] = m0;
    put("all of (auto set, unset), 0 ms", O->waitn(2u, hs, 1, 0u, 0));
    put("all of (auto set, unset), 30 ms", O->waitn(2u, hs, 1, 30u, 0));
    put("  the auto-reset event is left set", O->wait1(a1, 0u, 0));
    hs[0] = a1, hs[1] = a2;
    t = spawn(set_later_thread, hs);
    put("all of (auto, auto), set 20 ms and 50 ms later", O->waitn(2u, hs, 1, INFINITE, 0));
    join(t);
    put("  both consumed", O->wait1(a1, 0u, 0) == WAIT_TIMEOUT && O->wait1(a2, 0u, 0) == WAIT_TIMEOUT);
    O->set_event(a1);
    O->set_event(a2);
    put("any of (auto set, auto set)", O->waitn(2u, hs, 0, INFINITE, 0));
    put("  the second is left set", O->wait1(a2, 0u, 0));
    CloseHandle(H(m0));
    CloseHandle(H(m1));
    CloseHandle(H(m2));
    CloseHandle(H(a1));
    CloseHandle(H(a2));
}

/* 63 handles leave the shims room for their stop event, 64 do not. */
static void sc_wait_many(void) {
    uint32_t hs[64], i, n;
    HANDLE t;
    for (i = 0u; i < 64u; ++i) {
        hs[i] = O->event_new(1, 0, NULL);
    }
    for (n = 63u; n <= 64u; ++n) {
        uint32_t later[2] = {hs[10], hs[11]};
        putf(O->waitn(n, hs, 0, 0u, 0), "any of %u, none set, 0 ms", n);
        O->set_event(hs[n - 1u]);
        putf(O->waitn(n, hs, 0, 0u, 0), "any of %u, the last set, 0 ms", n);
        putf(O->waitn(n, hs, 0, 10u, 0), "any of %u, the last set, 10 ms", n);
        O->set_event(hs[5]);
        putf(O->waitn(n, hs, 0, 0u, 0), "any of %u, 5 and the last set", n);
        O->reset_event(hs[5]);
        putf(O->waitn(n, hs, 1, 0u, 0), "all of %u, the last set, 0 ms", n);
        O->reset_event(hs[n - 1u]);
        t = spawn(set_later_thread, later);
        putf(O->waitn(n, hs, 0, INFINITE, 0), "any of %u, 10 set 20 ms later", n);
        join(t);
        O->reset_event(hs[10]);
        O->reset_event(hs[11]);
        for (i = 0u; i < n; ++i) {
            O->set_event(hs[i]);
        }
        putf(O->waitn(n, hs, 1, 0u, 0), "all of %u, all set, 0 ms", n);
        putf(O->waitn(n, hs, 1, INFINITE, 0), "all of %u, all set", n);
        for (i = 0u; i < n; ++i) {
            O->reset_event(hs[i]);
        }
    }
    for (i = 0u; i < 64u; ++i) {
        CloseHandle(H(hs[i]));
    }
}

static VOID CALLBACK apc_fn(ULONG_PTR p) { _InterlockedIncrement((volatile long *)p); }
typedef struct apc_x {
    uint32_t e, hs[2];
    volatile long ran, waiting;
    uint32_t r[4], err[4];
} apc_x;
static DWORD WINAPI alertable_thread(void *p) {
    apc_x *x = p;
    int k;
    for (k = 0; k < 4; ++k) {
        O->set_error(0x4321u);
        x->waiting = k + 1;
        x->r[k] = k == 0 ? O->wait1(x->e, INFINITE, 1)
                : k == 1 ? O->waitn(2u, x->hs, 0, INFINITE, 1)
                : k == 2 ? O->waitn(2u, x->hs, 1, INFINITE, 1)
                         : O->wait1(x->e, 60u, 0); /* not alertable: the queued call waits */
        x->err[k] = O->get_error();
    }
    for (k = 0; k < 500 && x->ran < 4; ++k) { /* the call queued during the last wait runs here */
        SleepEx(10u, TRUE);
    }
    return 0;
}
static void sc_wait_alertable(void) {
    apc_x x = {0};
    HANDLE t;
    long k;
    x.e = O->event_new(1, 0, NULL);
    x.hs[0] = x.e;
    x.hs[1] = O->event_new(1, 0, NULL);
    t = spawn(alertable_thread, &x);
    for (k = 1; k <= 4; ++k) {
        reach(&x.waiting, k, 5000u);
        Sleep(20);
        QueueUserAPC(apc_fn, t, (ULONG_PTR)&x.ran);
    }
    join(t);
    put("alertable wait, a queued call", x.r[0]);
    put("  last error", x.err[0]);
    put("alertable wait for any", x.r[1]);
    put("  last error", x.err[1]);
    put("alertable wait for all", x.r[2]);
    put("  last error", x.err[2]);
    put("wait that is not alertable", x.r[3]);
    put("  last error", x.err[3]);
    put("queued calls that ran", (uint32_t)x.ran);
    CloseHandle(H(x.hs[0]));
    CloseHandle(H(x.hs[1]));
}

static DWORD WINAPI short_thread(void *p) {
    (void)p;
    Sleep(200);
    return 7;
}
static void sc_wait_thread(void) {
    HANDLE t = spawn(short_thread, NULL);
    uint32_t h = HANDLE32(t);
    put("a running thread: wait(0)", O->wait1(h, 0u, 0));
    put("wait for its end", O->wait1(h, INFINITE, 0));
    put("ended: wait(0)", O->wait1(h, 0u, 0));
    CloseHandle(t);
}

/* Timed waits: how long each took, against how long it was asked to wait. */
static void sc_wait_timeouts(void) {
    obj cs = O->cs_new(0, 0u, 0u), cv = O->cv_new();
    uint32_t e = O->event_new(1, 0, NULL), hs[2], i;
    double least[3] = {1e9, 1e9, 1e9}, most[3] = {0, 0, 0};
    hs[0] = e;
    hs[1] = O->event_new(1, 1, NULL);
    for (i = 0u; i < 10u; ++i) {
        double t0 = now_ms(), d[3];
        O->wait1(e, 30u, 0);
        d[0] = now_ms() - t0;
        t0 = now_ms();
        O->waitn(2u, hs, 1, 30u, 0);
        d[1] = now_ms() - t0;
        O->cs_enter(cs);
        t0 = now_ms();
        O->cv_sleep(cv, cs, 30u);
        d[2] = now_ms() - t0;
        O->cs_leave(cs);
        for (int k = 0; k < 3; ++k) {
            least[k] = d[k] < least[k] ? d[k] : least[k];
            most[k] = d[k] > most[k] ? d[k] : most[k];
        }
    }
    info("30 ms time-outs, 10 each, shortest and longest: wait %.1f-%.1f, wait for all %.1f-%.1f, condition %.1f-%.1f",
         least[0], most[0], least[1], most[1], least[2], most[2]);
    CloseHandle(H(hs[0]));
    CloseHandle(H(hs[1]));
}

/* ---- locks taken in a fixed order: a section, a slim lock, a mutex -------------------------------------------- */

static DWORD WINAPI nested_thread(void *p) {
    int i, outer = ((int)(intptr_t)p & 1) == 0;
    for (i = 0; i < S.iters; ++i) {
        double t0 = now_ms();
        if (outer) {
            O->cs_enter(S.cs);
        }
        O->srw_acquire(S.lock);
        if (O->wait1((uint32_t)S.mutex, INFINITE, 0) != WAIT_OBJECT_0) {
            _InterlockedIncrement(&S.violations);
        }
        if (now_ms() - t0 > 45.0) { /* a lost wake-up costs a waiter its 50 ms WaitOnAddress slice */
            _InterlockedIncrement(&S.slow);
        }
        if (_InterlockedIncrement(&S.inside) != 1) {
            _InterlockedIncrement(&S.violations);
        }
        S.counter = S.counter + 1;
        _InterlockedDecrement(&S.inside);
        O->release_mutex((uint32_t)S.mutex);
        O->srw_release(S.lock);
        if (outer) {
            O->cs_leave(S.cs);
        }
    }
    return 0;
}
static void sc_nested(void) {
    HANDLE t[STRESS_THREADS];
    int i;
    memset(&S, 0, sizeof S);
    S.iters = 2000 * g_scale;
    S.cs = O->cs_new(0, 0u, 0u);
    S.lock = O->srw_new();
    S.mutex = O->mutex_new(0, NULL);
    for (i = 0; i < STRESS_THREADS; ++i) {
        t[i] = spawn(nested_thread, (void *)(intptr_t)i);
    }
    join_all(t, STRESS_THREADS);
    check("every pass counted", S.counter == (long)STRESS_THREADS * S.iters);
    check("one owner at a time, every wait succeeded", S.violations == 0);
    info("%d threads x %d passes: %ld took longer than 45 ms to take the locks", STRESS_THREADS, S.iters, S.slow);
    check("at most 1 in 1000 passes took over 45 ms", S.slow <= (long)STRESS_THREADS * S.iters / 1000);
    put("the mutex is free: wait(0)", O->wait1((uint32_t)S.mutex, 0u, 0));
    O->release_mutex((uint32_t)S.mutex);
    CloseHandle(H((uint32_t)S.mutex));
}

/* ---- the runner's own: every wait ends once the run stops ---------------------------------------------------- */

typedef struct stop_x {
    int kind;
    obj o, cs;
    uint32_t hs[64];
    volatile long back;
    uint32_t r;
} stop_x;
static DWORD WINAPI stopped_thread(void *p) {
    stop_x *x = p;
    switch (x->kind) {
    case 0: x->r = O->wait1(x->hs[0], INFINITE, 0); break;
    case 1: x->r = O->waitn(2u, x->hs, 0, INFINITE, 0); break;
    case 2: x->r = O->waitn(2u, x->hs, 1, INFINITE, 0); break;
    case 3: x->r = O->waitn(64u, x->hs, 0, INFINITE, 0); break;
    case 4: O->cs_enter(x->o); x->r = 0u; break;
    case 5: O->cs_enter(x->cs); x->r = (uint32_t)O->cv_sleep(x->o, x->cs, INFINITE); break;
    case 6: O->srw_acquire(x->o); x->r = 0u; break;
    case 8: O->srw_acquire(x->cs); x->r = (uint32_t)O->cv_sleep_srw(x->o, x->cs, INFINITE, 0u); break;
    default: x->r = O->wait1(x->hs[0], INFINITE, 1); break;
    }
    x->back = 1;
    return 0;
}
static int shim_stop_check(void) {
    static const char *const what[9] = {"WaitForSingleObject", "WaitForMultipleObjects, any of 2",
                                        "WaitForMultipleObjects, all of 2", "WaitForMultipleObjects, any of 64",
                                        "EnterCriticalSection of a held section", "SleepConditionVariableCS",
                                        "AcquireSRWLockExclusive of a held lock", "WaitForSingleObjectEx, alertable",
                                        "SleepConditionVariableSRW"};
    stop_x x[9];
    HANDLE t[9];
    obj held_cs, held_lock;
    uint32_t i, k, bad = 0u;
    double t0;
    O = &SHIMS;
    memset(x, 0, sizeof x);
    held_cs = O->cs_new(0, 0u, 0u);
    held_lock = O->srw_new();
    O->cs_enter(held_cs);
    O->srw_acquire(held_lock);
    for (k = 0u; k < 9u; ++k) {
        x[k].kind = (int)k;
        for (i = 0u; i < 64u; ++i) {
            x[k].hs[i] = O->event_new(1, 0, NULL);
        }
        x[k].o = k == 4u ? held_cs : k == 6u ? held_lock : O->cv_new();
        x[k].cs = k == 8u ? O->srw_new() : O->cs_new(0, 0u, 0u); /* the slim lock it sleeps with */
        t[k] = spawn(stopped_thread, &x[k]);
    }
    Sleep(100);
    t0 = now_ms();
    _InterlockedExchange(&g_stopping, 1);
    SetEvent(g_stop_event);
    for (k = 0u; k < 9u; ++k) {
        DWORD w = WaitForSingleObject(t[k], 3000u);
        printf("%s %-41s returned %08x after the stop\n", w == WAIT_OBJECT_0 ? "ok      " : "FAILED  ", what[k], x[k].r);
        bad += w != WAIT_OBJECT_0;
    }
    printf("%s every wait ended within %.0f ms of the stop\n", bad ? "FAILED  " : "ok      ", now_ms() - t0);
    return bad != 0u;
}

/* ---- the scenarios ------------------------------------------------------------------------------------------ */

static const struct {
    const char *name;
    void (*fn)(void);
} SCENARIOS[] = {
    {"critical section fields", sc_cs_fields},
    {"critical section recursion", sc_cs_recursion},
    {"critical section across threads", sc_cs_threads},
    {"critical section, owner ends holding it", sc_cs_exit_holding},
    {"critical section stress", sc_cs_stress},
    {"critical section queued waiters", sc_cs_handoff},
    {"condition variable", sc_cv_basic},
    {"condition variable wake counts", sc_cv_wake_counts},
    {"condition variable, section entered twice", sc_cv_recursive},
    {"condition variable queue stress", sc_cv_queue},
    {"condition variable sleepers woken", sc_cv_handoff},
    {"slim lock", sc_srw},
    {"slim lock queued waiters", sc_srw_handoff},
    {"slim lock TryAcquire", sc_srw_try},
    {"condition variable with a slim lock", sc_cv_srw_basic},
    {"condition variable with a slim lock, wake counts", sc_cv_srw_wake_counts},
    {"condition variable with a slim lock, queue stress", sc_cv_srw_queue},
    {"condition variable with a slim lock, sleepers woken", sc_cv_srw_handoff},
    {"interlocked", sc_interlocked},
    {"interlocked list", sc_slist},
    {"thread-local slots", sc_tls},
    {"event", sc_event},
    {"event waiters released", sc_event_release},
    {"event ping-pong", sc_event_pingpong},
    {"mutex", sc_mutex},
    {"semaphore", sc_semaphore},
    {"semaphore stress", sc_semaphore_stress},
    {"wait errors", sc_wait_errors},
    {"wait last error", sc_wait_last_error},
    {"wait for any and all", sc_wait_any_all},
    {"wait for 63 and 64", sc_wait_many},
    {"alertable waits", sc_wait_alertable},
    {"wait for a thread", sc_wait_thread},
    {"wait time-outs", sc_wait_timeouts},
    {"locks in a fixed order", sc_nested},
};

static DWORD WINAPI scenario_thread(void *p) {
    SCENARIOS[(intptr_t)p].fn();
    return 0;
}
/* Runs scenario k on ops o into r; a scenario that does not end in time has deadlocked or lost a wake-up. */
static void run_on(intptr_t k, const ops *o, rec *r) {
    HANDLE t;
    memset(r, 0, sizeof *r);
    O = o;
    R = r;
    t = spawn(scenario_thread, (void *)k);
    if (WaitForSingleObject(t, 60000u * (DWORD)g_scale) != WAIT_OBJECT_0) {
        printf("FAILED   %s on %s: did not end within %d s (a deadlock or a lost wake-up)\n", SCENARIOS[k].name, o->name,
               60 * g_scale);
        fflush(stdout);
        TerminateProcess(GetCurrentProcess(), 1u);
    }
    CloseHandle(t);
}

/* A named object of the guest is private to its live.exe process (private_name_w in live_sync.c): the plain name
 * stays free for other processes (another live.exe's own check, 0x100df2d7), the private one is the object, and a
 * second create in the same process still answers ERROR_ALREADY_EXISTS. */
static int shim_private_name_check(void) {
    wchar_t name[96], priv[160];
    uint32_t m, m2, e1, e2;
    HANDLE plain, opened;
    int bad = 0;
    O = &SHIMS;
    swprintf(name, 96u, L"Local\\live_sync_%lu_private", GetCurrentProcessId());
    swprintf(priv, 160u, L"%ls (live.exe %lu)", name, GetCurrentProcessId());
    m = O->mutex_new(0, name);
    e1 = O->get_error();
    m2 = O->mutex_new(0, name);
    e2 = O->get_error();
    plain = CreateMutexW(NULL, FALSE, name); /* as another process would ask for the plain name */
    bad |= plain == NULL || GetLastError() == ERROR_ALREADY_EXISTS;
    opened = OpenMutexW(SYNCHRONIZE, FALSE, priv);
    bad |= m == 0u || m2 == 0u || e1 != 0u || e2 != ERROR_ALREADY_EXISTS || opened == NULL;
    printf("%s private names: shim create %08x then %08x, plain name free, private name opens: %s\n",
           bad ? "FAILED  " : "same    ", e1, e2, opened != NULL ? "yes" : "no");
    if (plain != NULL) {
        CloseHandle(plain);
    }
    if (opened != NULL) {
        CloseHandle(opened);
    }
    CloseHandle(H(m));
    CloseHandle(H(m2));
    return bad;
}

int main(int argc, char **argv) {
    static rec w, s;
    size_t k;
    int i, failed = 0, notes = 0, values = 0, ran = 0;
    const char *only = NULL;
    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--long") == 0) {
            g_scale = 10;
        } else {
            only = argv[i];
        }
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    guest_map();
    g_stop_event = CreateEventA(NULL, TRUE, FALSE, NULL); /* as live_main.c makes it */
    for (k = 0u; k < sizeof SCENARIOS / sizeof SCENARIOS[0]; ++k) {
        int bad = 0, differ = 0, j;
        if (only != NULL && strstr(SCENARIOS[k].name, only) == NULL) {
            continue;
        }
        ++ran;
        run_on((intptr_t)k, &WINDOWS, &w);
        run_on((intptr_t)k, &SHIMS, &s);
        bad = w.broken || s.broken;
        if (w.n != s.n) {
            printf("FAILED   %s: %d values on Windows, %d on the shims\n", SCENARIOS[k].name, w.n, s.n);
            bad = 1;
        }
        for (j = 0; j < w.n && j < s.n; ++j) {
            if (strcmp(w.e[j].label, s.e[j].label) != 0) {
                printf("FAILED   %s: value %d is %s on Windows, %s on the shims\n", SCENARIOS[k].name, j, w.e[j].label, s.e[j].label);
                bad = 1;
                break;
            }
            if (w.e[j].v == s.e[j].v) {
                continue;
            }
            if (w.e[j].why != NULL) {
                printf("note     %s: %s: Windows %08x, shims %08x (%s)\n", SCENARIOS[k].name, w.e[j].label, w.e[j].v, s.e[j].v,
                       w.e[j].why);
                ++differ;
            } else {
                printf("FAILED   %s: %s: Windows %08x, shims %08x\n", SCENARIOS[k].name, w.e[j].label, w.e[j].v, s.e[j].v);
                bad = 1;
            }
        }
        values += w.n;
        notes += differ;
        failed += bad;
        if (!bad) {
            printf("same     %s (%d values%s)\n", SCENARIOS[k].name, w.n, differ ? ", notes above" : "");
        }
    }
    if (only == NULL || strcmp(only, "stop") == 0) {
        failed += shim_stop_check();
        ++ran;
    }
    if (only == NULL || strcmp(only, "private") == 0) {
        failed += shim_private_name_check();
        ++ran;
    }
    printf("test_live_sync: %d scenarios, %d values compared with Windows, %d notes, %s\n", ran, values, notes,
           failed ? "FAILED" : "passed");
    return failed ? 1 : 0;
}
