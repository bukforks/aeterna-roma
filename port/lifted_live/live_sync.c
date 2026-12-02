/*
 * live_sync.c - the runner's synchronisation shims: thread-local and fiber-local slots, critical sections,
 * interlocked operations, condition variables, slim locks, interlocked singly linked lists, events, mutexes,
 * semaphores and the waits on them.
 *
 * Not a translation unit of its own: live_main.c includes it among its KERNEL32 shims, and
 * test_live_sync.c includes it the same way to run these shims next to the Windows functions they stand for
 * (scripts/lift/check_sync.py builds and runs that test). The includer defines what the shims use:
 *
 *   SHIM(n)                  the shim signature, uint32_t sh_<n>(lift_ctx *c, const uint32_t *a)
 *   GP, PTR, H, HANDLE32     guest address to host pointer, to pointer or NULL, to handle; handle to dword
 *   rd32, wr32               guest dword access
 *   FS_BASE, TEB_LAST_ERROR  the calling guest thread's block and its last-error field
 *   LAST_ERROR()             copies the host's last error to the guest's
 *   TLS_SLOTS, g_tls         slot count, and the calling thread's slot values (thread-local)
 *   g_tls_next               the next slot TlsAlloc hands out
 *   g_stopping, g_stop_event set when the run stops; every wait here ends when they are
 *   stop(fmt, ...)           ends the run with a message: a call the shims cannot answer faithfully
 */

/* Thread-local and fiber-local slots share one index space; the values are per guest thread. An FLS slot's
 * callback runs when a thread ends with a nonzero value in it (worker_thread_proc). */
static uint32_t g_fls_callback[TLS_SLOTS];
SHIM(TlsAlloc) {
    uint32_t i = (uint32_t)_InterlockedExchangeAdd((volatile long *)&g_tls_next, 1);
    return i < TLS_SLOTS ? i : 0xffffffffu;
}
SHIM(TlsFree) { return 1u; }
SHIM(TlsGetValue) { wr32(FS_BASE + TEB_LAST_ERROR, 0u); return a[0] < TLS_SLOTS ? g_tls[a[0]] : 0u; }
SHIM(TlsSetValue) { if (a[0] >= TLS_SLOTS) { return 0u; } g_tls[a[0]] = a[1]; return 1u; }
SHIM(FlsAlloc) {
    uint32_t i = sh_TlsAlloc(c, a);
    if (i != 0xffffffffu) {
        g_fls_callback[i] = a[0];
    }
    return i;
}
SHIM(FlsSetValue) { if (a[0] >= TLS_SLOTS) { return 0u; } g_tls[a[0]] = a[1]; return 1u; }

/* Locks work on the guest's own fields, so they need no table and cost one interlocked operation when free. A
 * waiter sleeps in WaitOnAddress on a guest dword.
 *
 * Critical sections keep the 32-bit layout: DebugInfo, LockCount, RecursionCount, OwningThread, LockSemaphore,
 * SpinCount. LockCount is -1 when free and counts owners' entries and waiters above that; LockSemaphore counts
 * wake-ups handed to waiters. At rest the fields hold what Windows leaves in an uncontended section. */
#define CS_COUNT(cs) ((volatile long *)GP((cs) + 4u))
#define CS_WAKES(cs) ((volatile long *)GP((cs) + 16u))

static void cs_enter(uint32_t cs) {
    uint32_t self = GetCurrentThreadId();
    if (_InterlockedIncrement(CS_COUNT(cs)) != 0) {
        if (rd32(cs + 12u) == self) {
            wr32(cs + 8u, rd32(cs + 8u) + 1u);
            return;
        }
        for (;;) { /* take one wake-up */
            long wakes = *CS_WAKES(cs);
            if (g_stopping != 0) {
                return;
            }
            if (wakes <= 0) {
                WaitOnAddress(CS_WAKES(cs), &wakes, sizeof wakes, 50u);
            } else if (_InterlockedCompareExchange(CS_WAKES(cs), wakes - 1, wakes) == wakes) {
                break;
            }
        }
    }
    wr32(cs + 12u, self);
    wr32(cs + 8u, 1u);
}
static void cs_leave(uint32_t cs) {
    uint32_t depth = rd32(cs + 8u) - 1u;
    wr32(cs + 8u, depth);
    if (depth != 0u) {
        _InterlockedDecrement(CS_COUNT(cs));
        return;
    }
    wr32(cs + 12u, 0u);
    if (_InterlockedDecrement(CS_COUNT(cs)) >= 0) { /* somebody waits */
        _InterlockedIncrement(CS_WAKES(cs));
        WakeByAddressSingle((void *)CS_WAKES(cs));
    }
}
SHIM(InitializeCriticalSection) {
    memset(GP(a[0]), 0, 24u);
    wr32(a[0], 0xffffffffu); /* no debug record, as Windows 10 and later leave it */
    wr32(a[0] + 4u, 0xffffffffu);
    wr32(a[0] + 20u, 0x020007d0u); /* the default: 2000 spins, adjusted dynamically */
    return 1u;
}
SHIM(InitializeCriticalSectionAndSpinCount) {
    sh_InitializeCriticalSection(c, a);
    wr32(a[0] + 20u, a[1]);
    return 1u;
}
SHIM(EnterCriticalSection) { cs_enter(a[0]); return 1u; }
SHIM(LeaveCriticalSection) { cs_leave(a[0]); return 0u; }
SHIM(TryEnterCriticalSection) {
    uint32_t self = GetCurrentThreadId();
    if (_InterlockedCompareExchange(CS_COUNT(a[0]), 0, -1) == -1) {
        wr32(a[0] + 12u, self);
        wr32(a[0] + 8u, 1u);
        return 1u;
    }
    if (rd32(a[0] + 12u) == self) {
        _InterlockedIncrement(CS_COUNT(a[0]));
        wr32(a[0] + 8u, rd32(a[0] + 8u) + 1u);
        return 1u;
    }
    return 0u;
}
SHIM(DeleteCriticalSection) { memset(GP(a[0]), 0, 24u); return 0u; }

SHIM(InterlockedIncrement) { return (uint32_t)_InterlockedIncrement((long *)GP(a[0])); }
SHIM(InterlockedDecrement) { return (uint32_t)_InterlockedDecrement((long *)GP(a[0])); }
SHIM(InterlockedExchange) { return (uint32_t)_InterlockedExchange((long *)GP(a[0]), (long)a[1]); }
SHIM(InterlockedExchangeAdd) { return (uint32_t)_InterlockedExchangeAdd((long *)GP(a[0]), (long)a[1]); }
SHIM(InterlockedCompareExchange) {
    return (uint32_t)_InterlockedCompareExchange((long *)GP(a[0]), (long)a[1], (long)a[2]);
}

/* A condition variable is one guest dword: waiters in the low word, a wake sequence in the high word. It is 0
 * whenever nobody waits, as on Windows. Every wake releases all waiters, which the interface allows (a waiter
 * must recheck its condition). */
SHIM(InitializeConditionVariable) { wr32(a[0], 0u); return 0u; }
SHIM(WakeConditionVariable) {
    volatile long *cv = (volatile long *)GP(a[0]);
    long seen = *cv;
    while ((seen & 0xffff) != 0) {
        long was = _InterlockedCompareExchange(cv, seen + 0x10000, seen);
        if (was == seen) {
            WakeByAddressAll((void *)cv);
            break;
        }
        seen = was;
    }
    return 0u;
}
/* The sleep of a thread that has joined cv's waiters (mine: what its increment left) and let go of its lock: until a
 * wake, the time-out ms or the run's stop. Returns whether a wake ended it; leaves the waiters. */
static uint32_t cv_wait(volatile long *cv, long mine, uint32_t ms) {
    long now;
    uint32_t woke = 1u;
    ULONGLONG deadline = ms == INFINITE ? ~0ull : GetTickCount64() + ms;
    while ((((now = *cv) ^ mine) >> 16) == 0) { /* no wake since this thread joined */
        DWORD slice = 50u;
        if (g_stopping != 0) {
            woke = 0u;
            break;
        }
        if (ms != INFINITE) {
            ULONGLONG t = GetTickCount64();
            if (t >= deadline) {
                woke = 0u;
                break;
            }
            if (deadline - t < slice) {
                slice = (DWORD)(deadline - t);
            }
        }
        if (!WaitOnAddress(cv, &now, sizeof now, slice) && GetLastError() != ERROR_TIMEOUT) {
            woke = 0u;
            break;
        }
    }
    do { /* one waiter fewer; the last one clears the sequence */
        now = *cv;
    } while (_InterlockedCompareExchange(cv, ((now - 1) & 0xffff) != 0 ? now - 1 : 0, now) != now);
    return woke;
}
SHIM(SleepConditionVariableCS) {
    volatile long *cv = (volatile long *)GP(a[0]);
    long mine = _InterlockedIncrement(cv);
    uint32_t woke;
    cs_leave(a[1]);
    woke = cv_wait(cv, mine, a[2]);
    cs_enter(a[1]);
    if (!woke) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_TIMEOUT);
    }
    return woke;
}
/* A slim lock held exclusively is 1, as on Windows; shared acquisition has no shim (the image neither imports nor
 * names AcquireSRWLockShared). */
SHIM(AcquireSRWLock) {
    volatile long *lock = (volatile long *)GP(a[0]);
    long seen;
    while ((seen = _InterlockedCompareExchange(lock, 1, 0)) != 0) {
        if (g_stopping != 0) {
            return 0u;
        }
        WaitOnAddress(lock, &seen, sizeof seen, 50u);
    }
    return 1u;
}
SHIM(ReleaseSRWLock) {
    _InterlockedExchange((volatile long *)GP(a[0]), 0);
    WakeByAddressAll(GP(a[0]));
    return 0u;
}
/* TryAcquireSRWLockExclusive: a BOOLEAN, TRUE when the lock was free and is now this thread's, FALSE when it is held,
 * by this thread too (a slim lock is not recursive). */
SHIM(TryAcquireSRWLockExclusive) { return _InterlockedCompareExchange((volatile long *)GP(a[0]), 1, 0) == 0; }
/* SleepConditionVariableSRW(cv, lock, ms, flags) with the lock held exclusively (flags 0): let go of it, sleep as
 * SleepConditionVariableCS does, take it again, FALSE and ERROR_TIMEOUT when no wake came. Flags other than 0 and
 * CONDITION_VARIABLE_LOCKMODE_SHARED are refused as on Windows, before anything else. Shared mode needs a lock held
 * shared, which no shim gives: it stops the run. */
SHIM(SleepConditionVariableSRW) {
    volatile long *cv = (volatile long *)GP(a[0]);
    long mine;
    uint32_t woke;
    if ((a[3] & ~(uint32_t)CONDITION_VARIABLE_LOCKMODE_SHARED) != 0u) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return 0u;
    }
    if (a[3] != 0u) {
        stop("SleepConditionVariableSRW in shared mode (flags %08x): the shims hold slim locks only exclusively", a[3]);
        return 0u;
    }
    mine = _InterlockedIncrement(cv);
    sh_ReleaseSRWLock(c, a + 1);
    woke = cv_wait(cv, mine, a[2]);
    sh_AcquireSRWLock(c, a + 1);
    if (!woke) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_TIMEOUT);
    }
    return woke;
}

/* Interlocked singly linked lists, 32-bit header: Next, Depth (word), Sequence (word); one 64-bit compare and
 * exchange per operation. */
SHIM(InitializeSListHead) { memset(GP(a[0]), 0, 8u); return 0u; }
static uint32_t slist_swap(uint32_t head, uint32_t push, int flush) {
    volatile LONG64 *h = (volatile LONG64 *)GP(head);
    for (;;) {
        LONG64 old = *h;
        uint32_t first = (uint32_t)old, counts = (uint32_t)((uint64_t)old >> 32), next;
        if (push != 0u) {
            wr32(push, first);
            next = push;
            counts += 0x00010001u; /* depth + 1, sequence + 1 */
        } else if (first == 0u) {
            return 0u;
        } else if (flush) {
            next = 0u;
            counts &= 0xffff0000u;
        } else {
            next = rd32(first);
            counts += 0x0000ffffu; /* depth - 1, sequence + 1 */
        }
        if (_InterlockedCompareExchange64(h, (LONG64)((uint64_t)counts << 32 | next), old) == old) {
            return first;
        }
    }
}
SHIM(InterlockedPushEntrySList) { return slist_swap(a[0], a[1], 0); }
SHIM(InterlockedPopEntrySList) { return slist_swap(a[0], 0u, 0); }
SHIM(InterlockedFlushSList) { return slist_swap(a[0], 0u, 1); }
SHIM(QueryDepthSList) { return rd32(a[0] + 4u) & 0xffffu; }

/* A named event, mutex or semaphore of the guest is made private to this live.exe process: the host object is
 * "<name> (live.exe <pid>)". The game's single-instance check (0x100df270 calls CreateMutexW at 0x100df2d7 with
 * "%s instance verification mutex", 0x1173f460; on ERROR_ALREADY_EXISTS the code at 0x100df2ef shows "Mutex
 * error: Another instance of Total War: ROME 2 is running." and ends the process unless byte +0x2c of the
 * launcher's packet is nonzero) would otherwise stop every live.exe that starts while another one runs (shared
 * live-run slots, live_lock.py). Within one process the names behave as on Windows (a second create answers
 * ERROR_ALREADY_EXISTS and opens the same object); no other process sees them, which is what the original gets
 * when it runs alone. */
#define PRIVATE_NAME_CAP 600u
static const wchar_t *private_name_w(const wchar_t *name, wchar_t *buf) {
    if (name == NULL) {
        return NULL;
    }
    _snwprintf_s(buf, PRIVATE_NAME_CAP, _TRUNCATE, L"%ls (live.exe %lu)", name, GetCurrentProcessId());
    return buf;
}
static const char *private_name_a(const char *name, char *buf) {
    if (name == NULL) {
        return NULL;
    }
    _snprintf_s(buf, PRIVATE_NAME_CAP, _TRUNCATE, "%s (live.exe %lu)", name, GetCurrentProcessId());
    return buf;
}

SHIM(CreateEventA) {
    char n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateEventA(NULL, (BOOL)a[1], (BOOL)a[2], private_name_a(PTR(a[3]), n)));
    LAST_ERROR();
    return r;
}
SHIM(CreateEventW) {
    wchar_t n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateEventW(NULL, (BOOL)a[1], (BOOL)a[2], private_name_w(PTR(a[3]), n)));
    LAST_ERROR();
    return r;
}
/* These calls, and the waits below, set the caller's last error only when they fail (WAIT_FAILED for a wait): a
 * wait that is satisfied, abandoned, interrupted by a queued call or timed out leaves it as it was, as on Windows.
 * The host thread's own last error is whatever the runner's last host call left. */
SHIM(SetEvent) { uint32_t r = (uint32_t)SetEvent(H(a[0])); if (r == 0u) { LAST_ERROR(); } return r; }
SHIM(ResetEvent) { uint32_t r = (uint32_t)ResetEvent(H(a[0])); if (r == 0u) { LAST_ERROR(); } return r; }
SHIM(CreateMutexA) {
    char n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateMutexA(NULL, (BOOL)a[1], private_name_a(PTR(a[2]), n)));
    LAST_ERROR();
    return r;
}
SHIM(CreateMutexW) {
    wchar_t n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateMutexW(NULL, (BOOL)a[1], private_name_w(PTR(a[2]), n)));
    LAST_ERROR();
    return r;
}
SHIM(ReleaseMutex) { uint32_t r = (uint32_t)ReleaseMutex(H(a[0])); if (r == 0u) { LAST_ERROR(); } return r; }
SHIM(CreateSemaphoreA) {
    char n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateSemaphoreA(NULL, (LONG)a[1], (LONG)a[2], private_name_a(PTR(a[3]), n)));
    LAST_ERROR();
    return r;
}
SHIM(CreateSemaphoreW) {
    wchar_t n[PRIVATE_NAME_CAP];
    uint32_t r = HANDLE32(CreateSemaphoreW(NULL, (LONG)a[1], (LONG)a[2], private_name_w(PTR(a[3]), n)));
    LAST_ERROR();
    return r;
}
SHIM(ReleaseSemaphore) {
    uint32_t r = (uint32_t)ReleaseSemaphore(H(a[0]), (LONG)a[1], PTR(a[2]));
    if (r == 0u) {
        LAST_ERROR();
    }
    return r;
}
SHIM(WaitForSingleObjectEx) {
    if (g_stop_event != NULL) {
        HANDLE hh[2] = {H(a[0]), g_stop_event};
        DWORD r = WaitForMultipleObjectsEx(2u, hh, FALSE, a[1], (BOOL)a[2]);
        if (r == WAIT_OBJECT_0 + 1u) {
            return WAIT_FAILED;
        }
        if (r == WAIT_FAILED) {
            LAST_ERROR();
        }
        return r;
    }
    {
        uint32_t r = WaitForSingleObjectEx(H(a[0]), a[1], (BOOL)a[2]);
        if (r == WAIT_FAILED) {
            LAST_ERROR();
        }
        return r;
    }
}
SHIM(WaitForSingleObject) {
    uint32_t ex_args[3] = {a[0], a[1], 0u};
    return sh_WaitForSingleObjectEx(c, ex_args);
}
SHIM(WaitForMultipleObjectsEx) {
    HANDLE handles[MAXIMUM_WAIT_OBJECTS];
    uint32_t i, n = a[0], r;
    if (n == 0u || n > MAXIMUM_WAIT_OBJECTS) {
        wr32(FS_BASE + TEB_LAST_ERROR, ERROR_INVALID_PARAMETER);
        return WAIT_FAILED;
    }
    for (i = 0u; i < n; ++i) {
        handles[i] = H(rd32(a[1] + 4u * i));
    }
    if (!a[2] && n < MAXIMUM_WAIT_OBJECTS && g_stop_event != NULL) {
        handles[n] = g_stop_event;
        r = WaitForMultipleObjectsEx(n + 1u, handles, FALSE, a[3], (BOOL)a[4]);
        if (r == WAIT_OBJECT_0 + n) {
            return WAIT_FAILED;
        }
        if (r == WAIT_FAILED) {
            LAST_ERROR();
        }
        return r;
    }
    {
        /* Waits for all, and for any of 64, have no room for the stop event: slices, then one look at the
         * objects once the time is up, so a wait of 0 ms tests them as Windows does. */
        ULONGLONG deadline = a[3] == INFINITE ? ~0ull : GetTickCount64() + a[3];
        for (;;) {
            DWORD slice = 50u;
            if (g_stopping != 0) {
                return WAIT_FAILED;
            }
            if (a[3] != INFINITE) {
                ULONGLONG t = GetTickCount64();
                if (t >= deadline) {
                    slice = 0u;
                } else if (deadline - t < slice) {
                    slice = (DWORD)(deadline - t);
                }
            }
            r = WaitForMultipleObjectsEx(n, handles, (BOOL)a[2], slice, (BOOL)a[4]);
            if (r != WAIT_TIMEOUT || slice == 0u) {
                if (r == WAIT_FAILED) {
                    LAST_ERROR();
                }
                return r;
            }
        }
    }
}
SHIM(WaitForMultipleObjects) {
    uint32_t ex_args[5] = {a[0], a[1], a[2], a[3], 0u};
    return sh_WaitForMultipleObjectsEx(c, ex_args);
}
