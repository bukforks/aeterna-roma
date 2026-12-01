/*
 * live_heap.c - the runner's process heap: the guest's HeapAlloc blocks and the shims' own (the bridges' shadows).
 *
 * Not a translation unit of its own: live_main.c includes it, and test_live_heap.c includes it the same way to run
 * it (scripts/lift/check_heap.py builds and runs that test). The includer defines what it uses:
 *
 *   HEAP_LO, HEAP_HI         the heap's range of guest addresses, committed before the first block is asked for
 *   GP, rd32, wr32           guest address to host pointer; guest dword access
 *   g_heap_lock              a critical section, initialised before the first block is asked for
 *   stop(fmt, ...)           ends the run with a message: a pointer that is no live block, or a full block table
 *
 * Two kinds of block, each with an 8-byte header (dword requested size, dword BLK_LIVE or BLK_FREE | class) before
 * the user bytes, which are 8-byte aligned as the 32-bit process heap gives:
 *
 *   - Up to HEAP_PAGED bytes with the header: power-of-two size classes with free lists, carved upwards from HEAP_LO
 *     (g_heap_top, never lowered: a freed block stays in its class's free list).
 *   - Larger ones: whole pages, carved downwards from HEAP_HI (g_big_lo), class CLS_PAGED. A freed one joins its free
 *     neighbours, and goes back to the uncarved middle when it is the lowest; a request takes the smallest free run
 *     that holds it (its upper part, when larger). g_big[] lists them by address.
 *
 * The two meet in the middle: a request fails (0) when neither a free block nor the middle holds it. The battle run
 * of 2026-12-01 (gate.py, lane m-mem at 0398988) carved 155.5 MiB of the 240 MiB when every block was a power of
 * two, with 85.2 MiB held at most; blocks of 2^17 bytes and more took 153.1 MiB of it (the report's blocks by class at
 * the end). g_heap_lock guards all of it.
 */

#define BLK_LIVE 0xa110c000u
#define BLK_FREE 0xf4ee0000u
#define HEAP_PAGED 0x10000u /* the largest power-of-two block (class 16); a block larger than this takes whole pages */
#define CLS_PAGED 0xffu
#define BIG_MAX 4096u        /* entries of g_big[]: live and free runs of whole pages */

static uint32_t g_heap_top = HEAP_LO; /* the end of the classes' part */
static uint32_t g_free[32];
static uint64_t g_heap_live, g_heap_allocs;
static struct {
    uint32_t addr, bytes, live;
} g_big[BIG_MAX];
static uint32_t g_big_n, g_big_lo = HEAP_HI; /* the start of the pages' part */
/* For the report: the most bytes the guest held at once; the blocks of each class in use and in free lists; the
 * whole-page blocks in use and free, and their bytes; the most bytes carved at once from both ends. */
static uint64_t g_heap_live_peak;
static uint32_t g_heap_used_n[32], g_heap_free_n[32];
static uint32_t g_big_used_n, g_big_free_n;
static uint64_t g_big_used_bytes, g_big_free_bytes, g_heap_carved_peak;

static void heap_carved(void) {
    uint64_t carved = (uint64_t)(g_heap_top - HEAP_LO) + (HEAP_HI - g_big_lo);
    g_heap_carved_peak = carved > g_heap_carved_peak ? carved : g_heap_carved_peak;
}

/* The entry of g_big[] at addr (a block's start), or g_big_n. */
static uint32_t big_find(uint32_t addr) {
    uint32_t lo = 0u, hi = g_big_n;
    while (lo < hi) {
        uint32_t mid = (lo + hi) / 2u;
        if (g_big[mid].addr < addr) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < g_big_n && g_big[lo].addr == addr ? lo : g_big_n;
}
static int big_insert(uint32_t at, uint32_t addr, uint32_t bytes, uint32_t live) {
    if (g_big_n == BIG_MAX) {
        stop("the runner heap's table of whole-page blocks is full (%u entries)", BIG_MAX);
        return 0;
    }
    memmove(&g_big[at + 1u], &g_big[at], (g_big_n - at) * sizeof g_big[0]);
    g_big[at].addr = addr;
    g_big[at].bytes = bytes;
    g_big[at].live = live;
    ++g_big_n;
    return 1;
}
static void big_remove(uint32_t at) {
    --g_big_n;
    memmove(&g_big[at], &g_big[at + 1u], (g_big_n - at) * sizeof g_big[0]);
}

/* A run of whole pages for bytes (a multiple of 4096), or 0. Under g_heap_lock. */
static uint32_t big_alloc(uint32_t bytes) {
    uint32_t i, best = g_big_n, a;
    for (i = 0u; i < g_big_n; ++i) {
        if (!g_big[i].live && g_big[i].bytes >= bytes && (best == g_big_n || g_big[i].bytes < g_big[best].bytes)) {
            best = i;
        }
    }
    if (best != g_big_n) {
        --g_big_free_n;
        g_big_free_bytes -= bytes;
        if (g_big[best].bytes == bytes) {
            g_big[best].live = 1u;
            return g_big[best].addr;
        }
        a = g_big[best].addr + g_big[best].bytes - bytes; /* the upper part; the lower stays free */
        if (!big_insert(best + 1u, a, bytes, 1u)) {
            ++g_big_free_n;
            g_big_free_bytes += bytes;
            return 0u;
        }
        g_big[best].bytes -= bytes;
        ++g_big_free_n;
        return a;
    }
    if (bytes > g_big_lo - g_heap_top || !big_insert(0u, g_big_lo - bytes, bytes, 1u)) {
        return 0u;
    }
    g_big_lo -= bytes;
    heap_carved();
    return g_big_lo;
}
/* Frees the run at g_big[i]: joined with free neighbours, given back to the middle when it is the lowest. */
static void big_free(uint32_t i) {
    g_big[i].live = 0u;
    ++g_big_free_n;
    g_big_free_bytes += g_big[i].bytes;
    if (i + 1u < g_big_n && !g_big[i + 1u].live) {
        g_big[i].bytes += g_big[i + 1u].bytes;
        big_remove(i + 1u);
        --g_big_free_n;
    }
    if (i > 0u && !g_big[i - 1u].live) {
        g_big[i - 1u].bytes += g_big[i].bytes;
        big_remove(i);
        --g_big_free_n;
        --i;
    }
    if (i == 0u) {
        g_big_lo += g_big[0].bytes;
        g_big_free_bytes -= g_big[0].bytes;
        --g_big_free_n;
        big_remove(0u);
    }
}

static uint32_t galloc(uint32_t size, int zero) {
    uint32_t cls = 4u, a = 0u;
    if (size > 0x20000000u) {
        return 0u;
    }
    if (size + 8u > HEAP_PAGED) {
        uint32_t bytes = (size + 8u + 0xfffu) & ~0xfffu;
        EnterCriticalSection(&g_heap_lock);
        a = big_alloc(bytes);
        if (a != 0u) {
            ++g_big_used_n;
            g_big_used_bytes += bytes;
        }
        cls = CLS_PAGED;
    } else {
        while ((1u << cls) < size + 8u) {
            ++cls;
        }
        EnterCriticalSection(&g_heap_lock);
        a = g_free[cls];
        if (a != 0u) {
            g_free[cls] = rd32(a + 8u);
            --g_heap_free_n[cls];
        } else if ((1u << cls) <= g_big_lo - g_heap_top) {
            a = g_heap_top;
            g_heap_top += 1u << cls;
            heap_carved();
        }
        if (a != 0u) {
            ++g_heap_used_n[cls];
        }
    }
    if (a != 0u) {
        wr32(a, size);
        wr32(a + 4u, BLK_LIVE | cls);
        g_heap_live += size;
        g_heap_live_peak = g_heap_live > g_heap_live_peak ? g_heap_live : g_heap_live_peak;
        ++g_heap_allocs;
    }
    LeaveCriticalSection(&g_heap_lock);
    if (a == 0u) {
        return 0u;
    }
    if (zero) {
        memset(GP(a + 8u), 0, size);
    }
    return a + 8u;
}
/* The class of the live block at p (CLS_PAGED for whole pages); 0 after stop() when p is none. */
static uint32_t blk_class(uint32_t p, const char *who) {
    uint32_t tag = ((p >= HEAP_LO + 8u && p < g_heap_top) || (p >= g_big_lo + 8u && p < HEAP_HI)) ? rd32(p - 4u) : 0u;
    if ((tag & 0xffffff00u) != BLK_LIVE) {
        stop("%s: %08x is not a live heap block", who, p);
        return 0u;
    }
    return tag & 0xffu;
}
/* The bytes the live block at p can hold, its class cls: what HeapReAlloc may grow it to in place. Under
 * g_heap_lock. */
static uint32_t blk_room(uint32_t p, uint32_t cls) {
    uint32_t i;
    if (cls != CLS_PAGED) {
        return (1u << cls) - 8u;
    }
    i = big_find(p - 8u);
    return i < g_big_n ? g_big[i].bytes - 8u : rd32(p - 8u);
}
static void gfree(uint32_t p) {
    uint32_t cls, i;
    if (p == 0u || (cls = blk_class(p, "free")) == 0u) {
        return;
    }
    EnterCriticalSection(&g_heap_lock);
    g_heap_live -= rd32(p - 8u);
    wr32(p - 4u, BLK_FREE | cls);
    if (cls == CLS_PAGED) {
        i = big_find(p - 8u);
        if (i == g_big_n || !g_big[i].live) {
            LeaveCriticalSection(&g_heap_lock);
            stop("free: %08x is not in the runner heap's table of whole-page blocks", p);
            return;
        }
        --g_big_used_n;
        g_big_used_bytes -= g_big[i].bytes;
        big_free(i);
    } else {
        wr32(p, g_free[cls]);
        g_free[cls] = p - 8u;
        --g_heap_used_n[cls];
        ++g_heap_free_n[cls];
    }
    LeaveCriticalSection(&g_heap_lock);
}
