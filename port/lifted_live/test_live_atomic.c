/*
 * test_live_atomic.c - live_rt.c's atomic helpers (live_lock_xadd, inc, dec, or, and, cmpxchg and xchg, 8, 16 and 32
 * bits), which the live build's code calls for every LOCK-prefixed instruction and XCHG with memory
 * (scripts/lift/live_ops.py), against the processor's own locked instructions and under contention.
 *
 * Built with live_rt.c itself (scripts/lift/check_atomic.py compiles live_rt.c as build_live.py does for lifted.dll,
 * and this file with live.exe's flags). The tables build_live.py generates for lifted.dll are empty here: no lifted
 * function is linked. Guest memory is a block of the host's low 4 GiB used at its own address, as the runner's guest
 * space is, entered page by page in the page table the contexts share (live_ctx_create_worker).
 *
 * One thread: each helper, at each width, on pairs of values and with the status flags clear and set before it. The
 * same locked instruction runs from a code buffer with those flags (popfq before it, pushfq after it); the memory
 * operand, the register the instruction leaves its result in (xadd and xchg: the source register; cmpxchg: the
 * accumulator) and CF, PF, AF, ZF, SF and OF must agree. AND and OR leave AF undefined, so it is not compared there.
 *
 * Contention: threads apply the helpers to shared cells, and narrower cells share a dword with neighbours another
 * helper changes at the same time. The totals must be the arithmetic ones; every value a 32-bit xadd of 1 returns
 * must come once; a thread's bit set by OR (cleared by AND) must be set (clear) when it looks; a cmpxchg must report
 * ZF exactly when it stored; and the tokens the threads pass around with xchg must all be there at the end, once each.
 *
 *     python scripts/lift/check_atomic.py          builds this and runs it
 *     test_live_atomic.exe [--long]                --long: ten times the contention iterations
 */
#include "live.h"

#include <intrin.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

/* ---- what lifted.dll's generated sources define (live.h, lift_rt.h): empty ---------------------------------- */
const lift_fn_entry lift_batch_fns[1] = {{0u, NULL, 0u}};
const uint32_t lift_batch_fn_count = 0u;
const lift_thunk_desc lift_batch_thunks[1] = {{NULL, 0u, 0u}};
const uint32_t lift_batch_thunk_count = 0u;
const live_range live_ranges[1] = {{0u, 0u, 0u}};
const uint32_t live_range_count = 0u;
const lift_fn_entry live_extra_fns[1] = {{0u, NULL, 0u}};
const uint32_t live_extra_fn_count = 0u;
const lift_thunk_desc live_extra_thunks[1] = {{NULL, 0u, 0u}};
const uint32_t live_extra_thunk_count = 0u;
const uint32_t live_probe_addrs[1] = {0u};
const uint32_t live_probe_count = 0u;
volatile int64_t live_probe_hits[1];

/* ---- guest memory --------------------------------------------------------------------------------------------- */
#define GUEST_SIZE (1u << 20)
#define GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))
static uint32_t g_guest;
static uint8_t **g_pt; /* the main context's page table, which every thread's context shares */

static lift_ctx *ctx_main(void) {
    lift_ctx *c = lift_ctx_create();
    uint32_t base, pn;
    for (base = 0x30000000u; base < 0xf0000000u; base += 0x01000000u) {
        if (VirtualAlloc(GP(base), GUEST_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) != NULL) {
            g_guest = base;
            break;
        }
    }
    if (g_guest == 0u) {
        printf("FAILED   no room for guest memory below 4 GiB\n");
        exit(1);
    }
    for (pn = g_guest >> 12; pn < (g_guest + GUEST_SIZE) >> 12; ++pn) {
        c->pt[pn] = GP(pn << 12);
    }
    g_pt = c->pt;
    return c;
}

/* ---- the helpers and the instructions --------------------------------------------------------------------------- */
enum { XADD, INC, DEC, OR, AND, CMPXCHG, XCHG, N_OPS };
static const char *const OP_NAME[N_OPS] = {"xadd", "inc", "dec", "or", "and", "cmpxchg", "xchg"};
#define STATUS 0x8d5u /* CF PF AF ZF SF OF */
#define F_AF 0x10u
#define F_ZF 0x40u

/* w: 0 for 8 bits, 1 for 16, 2 for 32. Returns the helper's result (xadd, cmpxchg, xchg) or 0. */
static uint32_t helper(lift_ctx *c, int op, int w, uint32_t addr, uint32_t src, uint32_t acc) {
#define CASES(bits)                                                                                                    \
    switch (op) {                                                                                                      \
    case XADD: return live_lock_xadd##bits(c, addr, src);                                                              \
    case INC: live_lock_inc##bits(c, addr); return 0u;                                                                 \
    case DEC: live_lock_dec##bits(c, addr); return 0u;                                                                 \
    case OR: live_lock_or##bits(c, addr, src); return 0u;                                                              \
    case AND: live_lock_and##bits(c, addr, src); return 0u;                                                            \
    case CMPXCHG: return live_lock_cmpxchg##bits(c, addr, acc, src);                                                   \
    default: return live_lock_xchg##bits(c, addr, src);                                                                \
    }
    if (w == 0) {
        CASES(8)
    } else if (w == 1) {
        CASES(16)
    } else {
        CASES(32)
    }
#undef CASES
}

/* The instruction on [rcx] with source dl/dx/edx and accumulator al/ax/eax, by width; the register it leaves its
 * result in: 1 the source (rdx), 2 the accumulator (rax), 0 none. */
static const struct {
    uint8_t code[3][6];
    uint8_t len[3];
    int out;
} INSN[N_OPS] = {
    {{{0xf0, 0x0f, 0xc0, 0x11}, {0x66, 0xf0, 0x0f, 0xc1, 0x11}, {0xf0, 0x0f, 0xc1, 0x11}}, {4, 5, 4}, 1}, /* lock xadd [rcx], dl */
    {{{0xf0, 0xfe, 0x01}, {0x66, 0xf0, 0xff, 0x01}, {0xf0, 0xff, 0x01}}, {3, 4, 3}, 0},                   /* lock inc [rcx] */
    {{{0xf0, 0xfe, 0x09}, {0x66, 0xf0, 0xff, 0x09}, {0xf0, 0xff, 0x09}}, {3, 4, 3}, 0},                   /* lock dec [rcx] */
    {{{0xf0, 0x08, 0x11}, {0x66, 0xf0, 0x09, 0x11}, {0xf0, 0x09, 0x11}}, {3, 4, 3}, 0},                   /* lock or [rcx], dl */
    {{{0xf0, 0x20, 0x11}, {0x66, 0xf0, 0x21, 0x11}, {0xf0, 0x21, 0x11}}, {3, 4, 3}, 0},                   /* lock and [rcx], dl */
    {{{0xf0, 0x0f, 0xb0, 0x11}, {0x66, 0xf0, 0x0f, 0xb1, 0x11}, {0xf0, 0x0f, 0xb1, 0x11}}, {4, 5, 4}, 2}, /* lock cmpxchg [rcx], dl */
    {{{0x86, 0x11}, {0x66, 0x87, 0x11}, {0x87, 0x11}}, {2, 3, 2}, 1},                                     /* xchg [rcx], dl */
};
/* uint64_t f(void *mem, uint64_t src, uint64_t flags, uint64_t *io): push r8; popfq; mov rax, [r9]; <insn>;
 * mov [r9], rdx or rax; pushfq; pop rax; ret. *io is the accumulator before and the result register after. */
typedef uint64_t (*insn_fn)(void *mem, uint64_t src, uint64_t flags, uint64_t *io);
static insn_fn g_insn[N_OPS][3];

static void build_insns(void) {
    uint8_t *code = VirtualAlloc(NULL, 4096u, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE), *p;
    int op, w;
    if (code == NULL) {
        printf("FAILED   VirtualAlloc of the code buffer\n");
        exit(1);
    }
    for (op = 0; op < N_OPS; ++op) {
        for (w = 0; w < 3; ++w) {
            static const uint8_t head[] = {0x41, 0x50, 0x9d, 0x49, 0x8b, 0x01};
            static const uint8_t out_rdx[] = {0x49, 0x89, 0x11}, out_rax[] = {0x49, 0x89, 0x01}, tail[] = {0x9c, 0x58, 0xc3};
            p = code + 64 * (op * 3 + w);
            g_insn[op][w] = (insn_fn)(void *)p;
            memcpy(p, head, sizeof head);
            p += sizeof head;
            memcpy(p, INSN[op].code[w], INSN[op].len[w]);
            p += INSN[op].len[w];
            memcpy(p, INSN[op].out == 2 ? out_rax : out_rdx, 3u);
            p += 3;
            memcpy(p, tail, sizeof tail);
        }
    }
    FlushInstructionCache(GetCurrentProcess(), code, 4096u);
}

/* ---- one thread: the helpers against the instructions ----------------------------------------------------------- */
static const uint32_t VALUES[] = {0u, 1u, 2u, 0x7fu, 0x80u, 0xffu, 0x7fffu, 0x8000u, 0xffffu, 0x7fffffffu,
                                  0x80000000u, 0xffffffffu, 0x12345678u, 0x0f0f0f0fu, 0xdeadbeefu, 0x00ff00ffu};
#define N_VALUES (sizeof VALUES / sizeof VALUES[0])

static int compare_one(lift_ctx *c, int op, int w, uint32_t dest, uint32_t src, uint32_t acc, uint32_t flags,
                       unsigned *checked) {
    const uint32_t size = 1u << w, mask = w == 2 ? 0xffffffffu : (1u << (8u * size)) - 1u;
    const uint32_t cmp = op == OR || op == AND ? STATUS & ~F_AF : STATUS;
    uint8_t *hw = GP(g_guest + 0x100u), *sw = GP(g_guest + 0x200u); /* the operand at +4, guard bytes around it */
    uint64_t io = acc;
    uint32_t hw_flags, sw_flags, sw_r, hw_mem = 0u, sw_mem = 0u, hw_r;
    memset(hw, 0xa5, 16u);
    memset(sw, 0xa5, 16u);
    memcpy(hw + 4, &dest, size);
    memcpy(sw + 4, &dest, size);
    hw_flags = (uint32_t)g_insn[op][w](hw + 4, src, 0x202u | flags, &io) & STATUS;
    hw_r = (uint32_t)io & mask;
    lift_eflags_set(c, 0x202u | flags);
    sw_r = helper(c, op, w, g_guest + 0x204u, src & mask, acc & mask) & mask;
    sw_flags = lift_eflags_get(c) & STATUS;
    memcpy(&hw_mem, hw + 4, size);
    memcpy(&sw_mem, sw + 4, size);
    ++*checked;
    if (memcmp(hw, sw, 16u) != 0 || (INSN[op].out != 0 && hw_r != sw_r) || (hw_flags & cmp) != (sw_flags & cmp)) {
        printf("FAILED   %s%u dest %08x src %08x acc %08x flags %03x: instruction mem %08x result %08x flags %03x, "
               "helper mem %08x result %08x flags %03x%s\n", OP_NAME[op], 8u * size, dest & mask, src & mask, acc & mask,
               flags, hw_mem, INSN[op].out != 0 ? hw_r : 0u, hw_flags, sw_mem, INSN[op].out != 0 ? sw_r : 0u, sw_flags,
               memcmp(hw, sw, 16u) != 0 && hw_mem == sw_mem ? " (a neighbouring byte differs)" : "");
        return 1;
    }
    return 0;
}

static int single_thread(lift_ctx *c) {
    static const uint32_t FLAGS[] = {0u, STATUS};
    unsigned checked = 0u, bad = 0u, i, j, f, k;
    int op, w;
    for (op = 0; op < N_OPS; ++op) {
        unsigned before = checked, bad_before = bad;
        for (w = 0; w < 3; ++w) {
            for (i = 0u; i < N_VALUES; ++i) {
                for (j = 0u; j < N_VALUES; ++j) {
                    for (f = 0u; f < 2u; ++f) {
                        /* cmpxchg: the accumulator equal to the destination, one off it, and the source */
                        const uint32_t accs[3] = {VALUES[i], VALUES[i] ^ 1u, VALUES[j]};
                        for (k = 0u; k < (op == CMPXCHG ? 3u : 1u); ++k) {
                            bad += (unsigned)compare_one(c, op, w, VALUES[i], VALUES[j], accs[k], FLAGS[f], &checked);
                        }
                    }
                }
            }
        }
        printf("%s %-8s 8, 16 and 32 bits: %u cases against the instruction\n", bad == bad_before ? "ok      " : "FAILED  ",
               OP_NAME[op], checked - before);
    }
    return bad != 0u;
}

/* ---- contention ------------------------------------------------------------------------------------------------- */
#define THREADS 8
static int g_iters = 100003; /* odd, so that no total is 0 in a byte or word cell by its own wrap-around */
static volatile long g_go;
/* The cells, at these offsets of guest memory. The byte cells share a dword, so do the word cells, and the xchg
 * cells of 8 and 16 bits share one with each other. */
#define C_BYTES 0x1000u   /* +0 xadd 1, +1 inc, +2 dec, +3 cmpxchg increments */
#define C_WORDS 0x1004u   /* +0 xadd 1, +2 dec */
#define C_XADD 0x1010u    /* 32 bits, xadd 1: every value returned once (g_seen) */
#define C_INC 0x1014u
#define C_DEC 0x1018u
#define C_CMPXCHG 0x101cu
#define C_XCHG32 0x1020u  /* xchg tokens: 0 in the cell, 1..THREADS with the threads */
#define C_XCHG16 0x1024u
#define C_XCHG8 0x1026u
#define C_BITS 0x1030u    /* OR and AND at width w on C_BITS + 4w: thread t owns bit_of(t, w) */
static volatile long *g_seen; /* bit v: a 32-bit xadd of 1 returned v */
static struct {
    volatile long bit_lost, zf_wrong, seen_twice, cmpxchg_tries;
    uint32_t token[3][THREADS]; /* by width: what each thread holds at the end */
} R;

static uint32_t rd(uint32_t off, uint32_t size) {
    uint32_t v = 0u;
    memcpy(&v, GP(g_guest + off), size);
    return v;
}
/* Thread t's bit at width w (0, 1, 2): spread over the operand, t * 1, 2 or 4. */
static uint32_t bit_of(uint32_t t, int w) {
    return 1u << (t << w);
}
/* A cmpxchg increment of the cell, retried until it stores: ZF must say each time whether it stored. */
static uint32_t cmpxchg_increment(lift_ctx *c, uint32_t off, int w) {
    const uint32_t mask = w == 0 ? 0xffu : 0xffffffffu;
    uint32_t old, r, tries = 0u;
    int stored;
    do {
        old = rd(off, w == 0 ? 1u : 4u);
        r = w == 0 ? live_lock_cmpxchg8(c, g_guest + off, old, (old + 1u) & mask)
                   : live_lock_cmpxchg32(c, g_guest + off, old, old + 1u);
        stored = (lift_eflags_get(c) & F_ZF) != 0u;
        ++tries;
        if (stored != (r == old)) {
            _InterlockedIncrement(&R.zf_wrong);
        }
    } while (!stored);
    return tries;
}

static DWORD WINAPI contend(void *p) {
    const uint32_t t = (uint32_t)(uintptr_t)p;
    lift_ctx *c = live_ctx_create_worker(g_pt);
    uint32_t token[3], tries = 0u, r;
    int i, w;
    token[0] = token[1] = token[2] = t + 1u;
    while (!g_go) {
        SwitchToThread();
    }
    for (i = 0; i < g_iters; ++i) {
        live_lock_xadd8(c, g_guest + C_BYTES, 1u);
        live_lock_inc8(c, g_guest + C_BYTES + 1u);
        live_lock_dec8(c, g_guest + C_BYTES + 2u);
        tries += cmpxchg_increment(c, C_BYTES + 3u, 0);
        live_lock_xadd16(c, g_guest + C_WORDS, 1u);
        live_lock_dec16(c, g_guest + C_WORDS + 2u);
        r = live_lock_xadd32(c, g_guest + C_XADD, 1u);
        if (r >= (uint32_t)(THREADS * g_iters) || _interlockedbittestandset(&g_seen[r >> 5], (long)(r & 31u))) {
            _InterlockedIncrement(&R.seen_twice);
        }
        live_lock_inc32(c, g_guest + C_INC);
        live_lock_dec32(c, g_guest + C_DEC);
        tries += cmpxchg_increment(c, C_CMPXCHG, 2);
        token[2] = live_lock_xchg32(c, g_guest + C_XCHG32, token[2]);
        token[1] = live_lock_xchg16(c, g_guest + C_XCHG16, token[1]);
        token[0] = live_lock_xchg8(c, g_guest + C_XCHG8, token[0]);
        for (w = 0; w < 3; ++w) { /* this thread's bit, set and cleared, looked at after each */
            const uint32_t off = C_BITS + 4u * (uint32_t)w, bit = bit_of(t, w);
            if (w == 0) {
                live_lock_or8(c, g_guest + off, bit);
            } else if (w == 1) {
                live_lock_or16(c, g_guest + off, bit);
            } else {
                live_lock_or32(c, g_guest + off, bit);
            }
            if ((rd(off, 4u) & bit) == 0u) {
                _InterlockedIncrement(&R.bit_lost);
            }
            if (w == 0) {
                live_lock_and8(c, g_guest + off, ~bit);
            } else if (w == 1) {
                live_lock_and16(c, g_guest + off, ~bit);
            } else {
                live_lock_and32(c, g_guest + off, ~bit);
            }
            if ((rd(off, 4u) & bit) != 0u) {
                _InterlockedIncrement(&R.bit_lost);
            }
        }
    }
    for (w = 0; w < 3; ++w) {
        R.token[w][t] = token[w];
    }
    _InterlockedExchangeAdd(&R.cmpxchg_tries, (long)tries);
    live_ctx_destroy_worker(c);
    return 0;
}

static int verdict(const char *what, int ok, const char *fmt, ...) {
    va_list ap;
    printf("%s %s: ", ok ? "ok      " : "FAILED  ", what);
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    return !ok;
}

/* Whether the threads and the cell hold the tokens 0..THREADS once each. */
static int tokens_kept(int w, uint32_t cell) {
    uint32_t k, t, n;
    for (k = 0u; k <= THREADS; ++k) {
        n = cell == k;
        for (t = 0u; t < THREADS; ++t) {
            n += R.token[w][t] == k;
        }
        if (n != 1u) {
            return 0;
        }
    }
    return 1;
}

static int contention(void) {
    HANDLE th[THREADS];
    const uint32_t n = (uint32_t)(THREADS * g_iters), n8 = n & 0xffu, n16 = n & 0xffffu;
    const uint32_t neg8 = (0u - n) & 0xffu, neg16 = (0u - n) & 0xffffu;
    uint32_t t;
    int bad = 0;
    memset(GP(g_guest + 0x1000u), 0, 0x100u);
    g_seen = calloc((n + 31u) / 32u, sizeof *g_seen);
    if (g_seen == NULL) {
        printf("FAILED   out of memory\n");
        return 1;
    }
    for (t = 0u; t < THREADS; ++t) {
        th[t] = CreateThread(NULL, 0u, contend, (void *)(uintptr_t)t, 0u, NULL);
        if (th[t] == NULL) {
            printf("FAILED   CreateThread\n");
            exit(1);
        }
    }
    _InterlockedExchange(&g_go, 1);
    for (t = 0u; t < THREADS; ++t) {
        WaitForSingleObject(th[t], INFINITE);
        CloseHandle(th[t]);
    }
    bad += verdict("8-bit cells sharing a dword", rd(C_BYTES, 4u) == (n8 | n8 << 8 | neg8 << 16 | n8 << 24),
                   "xadd %02x, inc %02x, dec %02x, cmpxchg %02x; must be %02x, %02x, %02x, %02x", rd(C_BYTES, 1u),
                   rd(C_BYTES + 1u, 1u), rd(C_BYTES + 2u, 1u), rd(C_BYTES + 3u, 1u), n8, n8, neg8, n8);
    bad += verdict("16-bit cells sharing a dword", rd(C_WORDS, 4u) == (n16 | neg16 << 16),
                   "xadd %04x, dec %04x; must be %04x, %04x", rd(C_WORDS, 2u), rd(C_WORDS + 2u, 2u), n16, neg16);
    bad += verdict("32-bit cells", rd(C_XADD, 4u) == n && rd(C_INC, 4u) == n && rd(C_DEC, 4u) == 0u - n
                   && rd(C_CMPXCHG, 4u) == n, "xadd %u, inc %u, dec %u, cmpxchg %u; must be %u, %u, %u, %u",
                   rd(C_XADD, 4u), rd(C_INC, 4u), rd(C_DEC, 4u), rd(C_CMPXCHG, 4u), n, n, 0u - n, n);
    bad += verdict("32-bit xadd results", R.seen_twice == 0, "%ld of %u values returned twice or out of range",
                   R.seen_twice, n);
    bad += verdict("cmpxchg ZF", R.zf_wrong == 0, "%ld of %ld tries reported ZF unlike what they did (%u stored)",
                   R.zf_wrong, R.cmpxchg_tries, 2u * n);
    bad += verdict("OR and AND on a thread's own bit", R.bit_lost == 0 && rd(C_BITS, 4u) == 0u && rd(C_BITS + 4u, 4u) == 0u
                   && rd(C_BITS + 8u, 4u) == 0u, "%ld of %u looks found a bit not as its owner left it; at the end "
                   "%08x, %08x, %08x", R.bit_lost, 6u * n, rd(C_BITS, 4u), rd(C_BITS + 4u, 4u), rd(C_BITS + 8u, 4u));
    bad += verdict("xchg tokens", tokens_kept(0, rd(C_XCHG8, 1u)) && tokens_kept(1, rd(C_XCHG16, 2u))
                   && tokens_kept(2, rd(C_XCHG32, 4u)) && rd(C_XCHG8 + 1u, 1u) == 0u,
                   "8, 16 and 32 bits: the cell and the %d threads hold 0..%d once each", THREADS, THREADS);
    free((void *)g_seen);
    return bad;
}

int main(int argc, char **argv) {
    lift_ctx *c;
    int failed, i;
    for (i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--long") == 0) {
            g_iters *= 10;
        }
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    c = ctx_main();
    build_insns();
    failed = single_thread(c);
    printf("contention: %d threads x %d iterations\n", THREADS, g_iters);
    failed |= contention() != 0;
    printf("test_live_atomic: %s\n", failed ? "FAILED" : "passed");
    return failed ? 1 : 0;
}
