/*
 * test_live_heap.c - live_heap.c, the runner's process heap (galloc, gfree, blk_class, blk_room), run on its own.
 *
 * live_heap.c is included the way live_main.c includes it, with the definitions it asks of its includer, so the code
 * under test is the runner's own. The heap's range is 16 MiB of the host's low 4 GiB at HEAP_LO, used at its own
 * address as the runner's guest space is; the runner's range is 240 MiB, which changes nothing the checks look at
 * but when the two ends meet. stop() records its message here instead of ending a run.
 *
 * What it checks:
 *   - blocks up to HEAP_PAGED bytes (with the header) are placed as before whole-page blocks existed: power-of-two
 *     classes carved upwards from HEAP_LO, freed blocks reused last in, first out by class; and the whole-page
 *     blocks between them move none of them;
 *   - larger blocks take whole pages downwards from HEAP_HI; a freed one joins its free neighbours and goes back to
 *     the middle when it is the lowest; a request takes the smallest free run that holds it, its upper part;
 *   - the two ends meet: a request neither a free block nor the middle holds fails, and a free makes room again;
 *   - blk_room, what HeapReAlloc may grow a block to in place; blk_class refuses what is no live block;
 *   - random requests and frees, one thread and eight at once: no two live blocks overlap, each block keeps its
 *     bytes, the table of page runs stays whole (contiguous from g_big_lo to HEAP_HI, no two free runs side by side,
 *     the lowest one live), the counters match, and freeing everything gives every page run back.
 *
 *     python scripts/lift/check_heap.py       builds this with live.exe's flags and runs it
 *     test_live_heap.exe [--long]              --long: ten times the random operations
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---- the runner's side: what live_heap.c asks of its includer --------------------------------------------- */

#define HEAP_LO 0x60000000u
#define HEAP_HI 0x61000000u
#define GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))

static uint32_t rd32(uint32_t a) {
    uint32_t v;
    memcpy(&v, GP(a), 4u);
    return v;
}
static void wr32(uint32_t a, uint32_t v) {
    memcpy(GP(a), &v, 4u);
}

static CRITICAL_SECTION g_heap_lock;
static volatile long g_stops;
static char g_stop_msg[256];

/* live_main.c's ends the run; here it is recorded, and the checks that expect one look */
static void stop(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_stop_msg, sizeof g_stop_msg, fmt, ap);
    va_end(ap);
    _InterlockedIncrement(&g_stops);
}

#include "live_heap.c"

/* ---- the checks ------------------------------------------------------------------------------------------- */

static int g_failed;
static int g_long;

static void verdict(int ok, const char *what, const char *fmt, ...) {
    va_list ap;
    printf("%s %s: ", ok ? "ok      " : "FAILED  ", what);
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    g_failed |= !ok;
}

static void heap_reset(void) {
    memset(GP(HEAP_LO), 0, HEAP_HI - HEAP_LO);
    g_heap_top = HEAP_LO;
    memset(g_free, 0, sizeof g_free);
    g_heap_live = g_heap_allocs = g_heap_live_peak = g_heap_carved_peak = 0u;
    memset(g_heap_used_n, 0, sizeof g_heap_used_n);
    memset(g_heap_free_n, 0, sizeof g_heap_free_n);
    g_big_n = 0u;
    g_big_lo = HEAP_HI;
    g_big_used_n = g_big_free_n = 0u;
    g_big_used_bytes = g_big_free_bytes = 0u;
    g_stops = 0;
    g_stop_msg[0] = '\0';
}

/* The class rule of the runner's heap before whole-page blocks: the smallest power of two from 16 that holds the
 * request and its 8-byte header. */
static uint32_t class_of(uint32_t size) {
    uint32_t cls = 4u;
    while ((1u << cls) < size + 8u) {
        ++cls;
    }
    return cls;
}

/* The table of page runs and the counters: "" when they hold, else what does not. */
static const char *big_table_bad(void) {
    static char why[160];
    uint32_t i, used_n = 0u, free_n = 0u;
    uint64_t used = 0u, freeb = 0u;
    uint32_t at = g_big_lo;
    if (g_big_lo < g_heap_top || g_big_lo > HEAP_HI || (g_big_lo & 0xfffu) != 0u) {
        snprintf(why, sizeof why, "g_big_lo %08x against g_heap_top %08x", g_big_lo, g_heap_top);
        return why;
    }
    for (i = 0u; i < g_big_n; ++i) {
        if (g_big[i].addr != at || g_big[i].bytes == 0u || (g_big[i].bytes & 0xfffu) != 0u) {
            snprintf(why, sizeof why, "entry %u: %08x+%x, expected at %08x", i, g_big[i].addr, g_big[i].bytes, at);
            return why;
        }
        if (!g_big[i].live && (i == 0u || (i + 1u < g_big_n && !g_big[i + 1u].live))) {
            snprintf(why, sizeof why, "entry %u (%08x): a free run %s", i, g_big[i].addr,
                     i == 0u ? "at the bottom" : "next to a free run");
            return why;
        }
        at += g_big[i].bytes;
        if (g_big[i].live) {
            ++used_n;
            used += g_big[i].bytes;
        } else {
            ++free_n;
            freeb += g_big[i].bytes;
        }
    }
    if (at != HEAP_HI) {
        snprintf(why, sizeof why, "the runs end at %08x", at);
        return why;
    }
    if (used_n != g_big_used_n || free_n != g_big_free_n || used != g_big_used_bytes || freeb != g_big_free_bytes) {
        snprintf(why, sizeof why, "counters %u/%u %llx/%llx, table %u/%u %llx/%llx", g_big_used_n, g_big_free_n,
                 (unsigned long long)g_big_used_bytes, (unsigned long long)g_big_free_bytes, used_n, free_n,
                 (unsigned long long)used, (unsigned long long)freeb);
        return why;
    }
    return "";
}

static void sc_classes(void) {
    static const uint32_t sizes[] = {1u, 8u, 9u, 100u, 4000u, 0xfff8u, 24u, 0u, 300u, 70000u, 2u, 0x1fffu};
    const uint32_t n = sizeof sizes / sizeof sizes[0];
    uint32_t alone[16], mixed[16], i, top = HEAP_LO, bad = 0u, reuse_ok;
    heap_reset();
    for (i = 0u; i < n; ++i) {
        uint32_t cls = class_of(sizes[i]);
        alone[i] = galloc(sizes[i], 0);
        if (sizes[i] + 8u <= HEAP_PAGED) {
            bad += alone[i] != top + 8u || rd32(alone[i] - 8u) != sizes[i] || rd32(alone[i] - 4u) != (BLK_LIVE | cls);
            top += 1u << cls;
        }
    }
    verdict(bad == 0u && g_heap_top == top, "classes from the bottom",
            "%u requests up to %u bytes, each at the address the power-of-two carve gives; %u differ", n, HEAP_PAGED, bad);
    /* the same requests with whole-page blocks between them */
    heap_reset();
    for (i = 0u, bad = 0u; i < n; ++i) {
        mixed[i] = galloc(sizes[i], 0);
        if (i % 3u == 0u && galloc(0x30000u + i * 0x1000u, 0) == 0u) {
            ++bad;
        }
        if (sizes[i] + 8u <= HEAP_PAGED) {
            bad += mixed[i] != alone[i];
        }
    }
    verdict(bad == 0u, "whole-page blocks move no class block", "%u requests with %u page blocks between them; %u differ",
            n, (n + 2u) / 3u, bad);
    /* last in, first out by class */
    gfree(mixed[0]);
    gfree(mixed[1]);
    reuse_ok = galloc(3u, 0) == mixed[1] && galloc(5u, 0) == mixed[0] && galloc(7u, 0) == top + 8u;
    verdict(reuse_ok && g_stops == 0, "free lists", "two freed 16-byte blocks reused last in, first out, then the carve");
}

static void sc_pages(void) {
    uint32_t a, b, c, d, room_a, room_c;
    heap_reset();
    a = galloc(0xfff9u, 1);       /* 0x10001 with the header: 17 pages */
    b = galloc(0x20000u - 8u, 0); /* 0x20000 with the header: 32 pages */
    c = galloc(0x10000u - 8u, 0); /* 0x10000 with the header: a class-16 block */
    d = galloc(0x123456u, 0);
    room_a = blk_room(a, blk_class(a, "test"));
    room_c = blk_room(c, blk_class(c, "test"));
    verdict(a == HEAP_HI - 0x11000u + 8u && b == HEAP_HI - 0x31000u + 8u && c == HEAP_LO + 8u &&
                d == HEAP_HI - 0x31000u - 0x124000u + 8u && rd32(a - 8u) == 0xfff9u &&
                rd32(a - 4u) == (BLK_LIVE | CLS_PAGED) && rd32(c - 4u) == (BLK_LIVE | 16u) &&
                room_a == 0x11000u - 8u && room_c == 0x10000u - 8u && g_heap_top == HEAP_LO + 0x10000u &&
                *big_table_bad() == '\0' && g_stops == 0,
            "whole pages from the top", "%08x %08x %08x (a class block) %08x; room %x and %x; %s", a, b, c, d, room_a,
            room_c, big_table_bad());
    gfree(b); /* between two live runs: one free run */
    {
        int one = g_big_free_n == 1u && g_big_free_bytes == 0x20000u && g_big_n == 3u;
        gfree(a); /* joins b's */
        one = one && g_big_free_n == 1u && g_big_free_bytes == 0x31000u && g_big_n == 2u;
        gfree(d); /* the lowest: it and the run above go back to the middle */
        verdict(one && g_big_n == 0u && g_big_lo == HEAP_HI && g_big_free_n == 0u && g_big_free_bytes == 0u &&
                    *big_table_bad() == '\0' && g_stops == 0,
                "freed runs joined and given back", "%u entries left, g_big_lo %08x", g_big_n, g_big_lo);
    }
    gfree(c);
}

#define PAGES(n) ((n) * 4096u - 8u) /* the request that takes n whole pages with its header */
static void sc_best_fit(void) {
    uint32_t a, b, c, d, e, f, x, y, z, lo_before;
    heap_reset();
    a = galloc(PAGES(20u), 0); /* from the top down: 20 pages, 17, 21, 17, 25, 17 */
    b = galloc(PAGES(17u), 0);
    c = galloc(PAGES(21u), 0);
    d = galloc(PAGES(17u), 0);
    e = galloc(PAGES(25u), 0);
    f = galloc(PAGES(17u), 0); /* the lowest: e's run stays a free run when freed */
    gfree(a);
    gfree(c);
    gfree(e);
    lo_before = g_big_lo;
    x = galloc(PAGES(18u), 0); /* the smallest free run holding 18 pages is a's 20: its upper 18 */
    y = galloc(PAGES(21u), 0); /* c's 21, exactly */
    z = galloc(PAGES(26u), 0); /* no free run holds 26: the middle */
    verdict(a == HEAP_HI - 20u * 4096u + 8u && x == a + 2u * 4096u && y == c && z == lo_before - 26u * 4096u + 8u &&
                g_big_free_n == 2u && g_big_free_bytes == 27u * 4096u && *big_table_bad() == '\0' && g_stops == 0,
            "the smallest free run that holds it", "free runs of 20, 21 and 25 pages: 18 pages at %08x (the 20 at %08x), "
            "21 at %08x (%08x), 26 at %08x (the middle ended at %08x); 2 and 25 pages left free: %u runs, %llu pages; %s",
            x, a - 8u, y, c, z, lo_before, g_big_free_n, (unsigned long long)(g_big_free_bytes >> 12), big_table_bad());
    (void)b;
    (void)d;
    (void)f;
}

static void sc_meet(void) {
    uint32_t big[64], nb = 0u, small = 0u, p, freed, again, small_after;
    uint64_t carved;
    heap_reset();
    while (nb < 64u && (p = galloc(0x100000u - 8u, 0)) != 0u) { /* 1 MiB blocks until the range is full */
        big[nb++] = p;
    }
    while ((p = galloc(0x8000u - 8u, 0)) != 0u) { /* then 32 KiB class blocks */
        ++small;
    }
    carved = (uint64_t)(g_heap_top - HEAP_LO) + (HEAP_HI - g_big_lo);
    freed = big[nb / 2u];
    gfree(freed);
    again = galloc(0x100000u - 8u, 0);
    small_after = galloc(0x8000u - 8u, 0);
    verdict(nb == 16u && small == 0u && carved == HEAP_HI - HEAP_LO && again == freed && small_after == 0u &&
                galloc(0x20000001u, 0) == 0u && galloc(0x100000u - 8u, 0) == 0u && *big_table_bad() == '\0' && g_stops == 0,
            "the two ends meet", "%u 1-MiB blocks fill the 16 MiB, then %u class blocks fit; a freed one is taken again "
            "(%08x), not by a class block", nb, small, again);
    heap_reset();
    for (small = 0u; (p = galloc(0x8000u - 8u, 0)) != 0u;) {
        ++small;
    }
    verdict(small == 512u && galloc(0x10001u, 0) == 0u && g_heap_top == HEAP_HI, "the classes fill it too",
            "%u 32 KiB class blocks, then no room for whole pages", small);
}

static void sc_refused(void) {
    uint32_t p, q, cls;
    heap_reset();
    p = galloc(100u, 0);
    q = galloc(0x40000u, 0);
    cls = blk_class(p + 16u, "test");
    verdict(cls == 0u && g_stops == 1 && strstr(g_stop_msg, "is not a live heap block") != NULL, "no live block",
            "a pointer into a block: %s", g_stop_msg);
    gfree(q);
    gfree(q); /* twice: given back to the middle, so out of range */
    gfree(p);
    gfree(p); /* twice: in a free list */
    verdict(g_stops == 3 && *big_table_bad() == '\0', "freed twice", "%ld stops, the last: %s", (long)g_stops, g_stop_msg);
}

/* ---- random requests ---- */

static uint32_t rng_next(uint64_t *s) {
    *s ^= *s << 13;
    *s ^= *s >> 7;
    *s ^= *s << 17;
    return (uint32_t)(*s >> 16);
}
static uint32_t random_size(uint64_t *s) {
    uint32_t r = rng_next(s) % 100u;
    return r < 85u ? 1u + rng_next(s) % 4096u : r < 95u ? 4096u + rng_next(s) % 0xc000u : 0xfff9u + rng_next(s) % 0xf0000u;
}
typedef struct slot {
    uint32_t p, size;
    uint8_t mark;
} slot;
/* the block's bytes: its first and last 64, and one in each 4 KiB, still its mark */
static int block_kept(const slot *s) {
    uint32_t i = 0u;
    while (i < s->size) {
        if (GP(s->p)[i] != s->mark) {
            return 0;
        }
        if (i < 63u || i + 65u > s->size) {
            ++i;
        } else {
            i = (i | 0xfffu) + 1u;
            i = i + 64u > s->size ? s->size - 64u : i;
        }
    }
    return 1;
}
static void block_fill(slot *s, uint8_t mark) {
    s->mark = mark;
    memset(GP(s->p), mark, s->size);
}

static int cmp_slot(const void *a, const void *b) {
    uint32_t x = ((const slot *)a)->p, y = ((const slot *)b)->p;
    return x < y ? -1 : x > y;
}
/* live blocks inside the heap, their headers and bytes overlapping no other's */
static uint32_t overlaps(slot *live, uint32_t n) {
    uint32_t i, bad = 0u;
    qsort(live, n, sizeof live[0], cmp_slot);
    for (i = 0u; i < n; ++i) {
        uint32_t lo = live[i].p - 8u, hi = live[i].p + live[i].size;
        bad += lo < HEAP_LO || hi > HEAP_HI || (i + 1u < n && hi > live[i + 1u].p - 8u);
    }
    return bad;
}

#define SLOTS 256u
static void sc_random(void) {
    static slot s[SLOTS], live[SLOTS];
    uint64_t rng = 0x9e3779b97f4a7c15ull, held = 0u;
    uint32_t ops = g_long ? 2000000u : 200000u, i, k, n, bad_bytes = 0u, bad_overlap = 0u, bad_table = 0u, full = 0u;
    const char *why = "";
    heap_reset();
    memset(s, 0, sizeof s);
    for (i = 0u; i < ops; ++i) {
        slot *t = &s[rng_next(&rng) % SLOTS];
        if (t->p != 0u) {
            bad_bytes += !block_kept(t) || rd32(t->p - 8u) != t->size;
            held -= t->size;
            gfree(t->p);
            t->p = 0u;
        } else {
            t->size = random_size(&rng);
            t->p = galloc(t->size, 0);
            if (t->p == 0u) {
                ++full;
                continue;
            }
            held += t->size;
            block_fill(t, (uint8_t)(i * 131u + 7u));
        }
        if (i % 1024u == 0u) {
            for (k = 0u, n = 0u; k < SLOTS; ++k) {
                if (s[k].p != 0u) {
                    live[n++] = s[k];
                }
            }
            bad_overlap += overlaps(live, n);
            if (*big_table_bad() != '\0') {
                ++bad_table;
                why = big_table_bad();
            }
        }
    }
    for (k = 0u; k < SLOTS; ++k) {
        if (s[k].p != 0u) {
            bad_bytes += !block_kept(&s[k]);
            held -= s[k].size;
            gfree(s[k].p);
        }
    }
    verdict(bad_bytes == 0u && bad_overlap == 0u && bad_table == 0u && held == 0u && g_heap_live == 0u && g_big_n == 0u &&
                g_big_lo == HEAP_HI && g_big_used_n == 0u && g_stops == 0,
            "random requests, one thread", "%u operations (%u found no room): %u blocks changed, %u overlaps, %u table "
            "checks failed%s%s; at the end %u page runs, %llu bytes held; carved at most %llu KiB of %u", ops, full,
            bad_bytes, bad_overlap, bad_table, *why ? ": " : "", why, g_big_n, (unsigned long long)g_heap_live,
            (unsigned long long)(g_heap_carved_peak >> 10), (HEAP_HI - HEAP_LO) >> 10);
}

#define THREADS 8u
#define TSLOTS 32u
static slot g_ts[THREADS][TSLOTS];
static volatile long g_t_bad, g_t_full;
static DWORD WINAPI thread_proc(LPVOID arg) {
    uint32_t t = (uint32_t)(uintptr_t)arg, i, ops = g_long ? 500000u : 50000u;
    uint64_t rng = 0x2545f4914f6cdd1dull * (t + 1u);
    for (i = 0u; i < ops; ++i) {
        slot *x = &g_ts[t][rng_next(&rng) % TSLOTS];
        if (x->p != 0u) {
            if (!block_kept(x) || rd32(x->p - 8u) != x->size) {
                _InterlockedIncrement(&g_t_bad);
            }
            gfree(x->p);
            x->p = 0u;
        } else {
            x->size = random_size(&rng) / 2u + 1u;
            x->p = galloc(x->size, 0);
            if (x->p == 0u) {
                _InterlockedIncrement(&g_t_full);
                continue;
            }
            block_fill(x, (uint8_t)(t * 31u + i));
        }
    }
    return 0u;
}
static void sc_threads(void) {
    static slot live[THREADS * TSLOTS];
    HANDLE h[THREADS];
    uint32_t t, k, n = 0u, bad_overlap;
    heap_reset();
    memset(g_ts, 0, sizeof g_ts);
    for (t = 0u; t < THREADS; ++t) {
        h[t] = CreateThread(NULL, 0u, thread_proc, (LPVOID)(uintptr_t)t, 0u, NULL);
    }
    WaitForMultipleObjects(THREADS, h, TRUE, INFINITE);
    for (t = 0u; t < THREADS; ++t) {
        CloseHandle(h[t]);
        for (k = 0u; k < TSLOTS; ++k) {
            if (g_ts[t][k].p != 0u) {
                live[n++] = g_ts[t][k];
            }
        }
    }
    bad_overlap = overlaps(live, n);
    {
        const char *why = big_table_bad();
        int table_ok = *why == '\0';
        for (k = 0u; k < n; ++k) {
            g_t_bad += !block_kept(&live[k]);
            gfree(live[k].p);
        }
        verdict(g_t_bad == 0 && bad_overlap == 0u && table_ok && g_heap_live == 0u && g_big_n == 0u && g_stops == 0,
                "random requests, eight threads", "%u threads x %u operations (%ld found no room): %ld blocks changed, "
                "%u overlaps among the %u live at the end, page runs %s; at the end %u page runs", THREADS,
                g_long ? 500000u : 50000u, (long)g_t_full, (long)g_t_bad, bad_overlap, n, table_ok ? "whole" : why, g_big_n);
    }
}

int main(int argc, char **argv) {
    int i;
    for (i = 1; i < argc; ++i) {
        g_long |= strcmp(argv[i], "--long") == 0;
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    if (VirtualAlloc((void *)(uintptr_t)HEAP_LO, HEAP_HI - HEAP_LO, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) == NULL) {
        printf("FAILED   %08x-%08x is not free in this process (error %lu)\ntest_live_heap: FAILED\n", HEAP_LO, HEAP_HI,
               GetLastError());
        return 1;
    }
    InitializeCriticalSection(&g_heap_lock);
    sc_classes();
    sc_pages();
    sc_best_fit();
    sc_meet();
    sc_refused();
    sc_random();
    sc_threads();
    printf("test_live_heap: %s\n", g_failed ? "FAILED" : "passed");
    return g_failed ? 1 : 0;
}
