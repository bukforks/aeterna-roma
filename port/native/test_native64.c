/*
 * test_native64.c - each native stand-in (port/native/live_native.c) against the lifted function it replaces,
 * in one x64 process linked against lifted.dll, under the live runner's protocol.
 *
 *     test_native64.exe <image.bin> [iterations]     differential: exit code 0 when every case agrees
 *     test_native64.exe <image.bin> bench            time per call, lifted and native, on typical inputs
 *     test_native64.exe <image.bin> cases <file>     the calls live.exe --native-capture recorded (below)
 *
 * Guest memory is identity-mapped as in the runner (port/lifted_live/live_main.c): fixed low host addresses
 * whose lift_ctx.pt entries point at themselves. A small dispatch loop does what live_main.c run() does with
 * the function table (live_core_get) and stands in for the allocator 0x100fcc80 and free 0x100fcc50.
 * Each case runs twice from the same memory, registers, flags, XMM, MXCSR and x87 state: once with the
 * stand-ins off (live_native_set(0): the table row hands every call to atomic_<entry>) and once on. Compared:
 * EAX..EDI, EIP, the arithmetic flags and DF, XMM0-7, MXCSR, the x87 control/status/tag words and registers,
 * every guest byte except the stack below the final ESP (see live_native.c), the allocator/free calls, and
 * how the run ended.
 */
#include <windows.h>
#include <immintrin.h>
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#include "live.h"
#include "native_cases.h"
#include "tile_feedback.h"

#define SENTINEL 0xfffffff0u
#define DATA_LO 0x20000000u
#define DATA_SIZE 0x00400000u
#define STACK_LO 0x21000000u
#define STACK_SIZE 0x00010000u
#define TABLE_PAGE 0x1173e000u
#define UNMAPPED 0x30000000u
#define ALLOC_FN 0x100fcc80u
#define FREE_FN 0x100fcc50u
#define MAX_CALLS 64
#define DEVICE_PAGE 0x120f5000u /* 0x1156d710: [0x120f5ccc] = DEVICE_OBJ, [DEVICE_OBJ] = DEVICE_VT, [DEVICE_VT + 0x9c] = SENTINEL */
#define DEVICE_OBJ 0x120f5d00u
#define DEVICE_VT 0x120f5d10u

/* lifted.dll (live_native.c): per stand-in k, [2k] calls run natively, [2k + 1] handed to the lifted body by a check */
void live_native_counts(uint64_t out[6]);
/* 0x1156d710's runs: ended [0] at DONE, [1] at PUSH to grow, [2] at a refused PUSH, [3] at COUNT; [4] texels, [5] pushes */
void live_native_tiles_stats(uint64_t out[6]);

#define G32(a) (*(volatile uint32_t *)(uintptr_t)(uint32_t)(a))
#define GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))

typedef struct {
    uint32_t target, ret, esp, a0, a1, eax;
} call_ev;

typedef struct {
    uint32_t r[8], eip;
    uint8_t flags[7]; /* cf pf af zf sf of df */
    uint8_t xmm[8][16];
    uint32_t mxcsr;
    uint8_t x87[160]; /* fxsave image with FOP, FIP and FDP cleared */
    int end;          /* 0 returned to the sentinel, 1 stopped, 2 no code, 4 too many calls */
    call_ev calls[MAX_CALLS];
    int n_calls;
    uint8_t *mem; /* data [DATA_LO, data_hi) then the live stack [final ESP, stack top) */
    uint32_t mem_len, live_esp;
    int fallback; /* the lifted body ran (its coverage bytes were set) */
} outcome;

static const live_core *g_core;
static lift_ctx *g_c;
static uint8_t g_cov[4096];
static uint32_t g_data_hi, g_arena;
static uint32_t g_rng = 0x12345678u;

static uint32_t rnd(void) {
    g_rng ^= g_rng << 13;
    g_rng ^= g_rng >> 17;
    g_rng ^= g_rng << 5;
    return g_rng;
}

static uint32_t galloc(uint32_t size) { /* a guest block in the data region, 16-aligned */
    uint32_t p = (g_data_hi + 15u) & ~15u;
    if (p + size > DATA_LO + DATA_SIZE - 0x10000u) {
        fprintf(stderr, "test_native64: data region exhausted\n");
        exit(2);
    }
    g_data_hi = p + size;
    return p;
}

/* fldcw word [rcx] */
LIFT_THUNK(t_fldcw) = {0xd9, 0x29, 0xc3};
/* fld dword [rcx] */
LIFT_THUNK(t_fld) = {0xd9, 0x01, 0xc3};

/* Called before lift_ctx_create, whose allocations could otherwise land on these addresses. */
static void map_region(uint32_t lo, uint32_t size, DWORD watch) { /* watch: 0 or MEM_WRITE_WATCH */
    uint32_t base = lo & ~0xffffu; /* a reservation starts on the 64 KiB allocation granularity */
    if (VirtualAlloc((void *)(uintptr_t)base, lo + size - base, MEM_RESERVE | MEM_COMMIT | watch, PAGE_READWRITE) != (void *)(uintptr_t)base) {
        MEMORY_BASIC_INFORMATION mbi;
        char owner[MAX_PATH] = "";
        VirtualQuery((void *)(uintptr_t)lo, &mbi, sizeof mbi);
        GetModuleFileNameA((HMODULE)mbi.AllocationBase, owner, sizeof owner);
        fprintf(stderr, "test_native64: cannot map guest range %08x+%x at its own address (in %p+%zx, state %lx type %lx %s)\n",
                lo, size, mbi.AllocationBase, mbi.RegionSize, mbi.State, mbi.Type, owner);
        {
            uint64_t a = 0x10000u;
            while (a < (1ull << 32) && VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) != 0u) {
                if (mbi.State != MEM_FREE) {
                    fprintf(stderr, "  in use: %p+%zx (allocation %p, type %lx)\n", mbi.BaseAddress, mbi.RegionSize, mbi.AllocationBase,
                            mbi.Type);
                }
                a = (uint64_t)(uintptr_t)mbi.BaseAddress + mbi.RegionSize;
            }
        }
        exit(2);
    }
}

static void set_pages(uint32_t lo, uint32_t size) {
    uint32_t pn;
    for (pn = lo >> 12; pn < (lo + size) >> 12; ++pn) {
        g_c->pt[pn] = GP(pn << 12);
    }
}

static const lift_fn_entry *find_fn(uint32_t eip) {
    uint32_t lo = 0u, hi = g_core->n_ranges;
    while (lo < hi) {
        uint32_t mid = (lo + hi) / 2u;
        const live_range *r = &g_core->ranges[mid];
        if (eip < r->lo) {
            hi = mid;
        } else if (eip >= r->hi) {
            lo = mid + 1u;
        } else {
            return &g_core->fns[r->fn];
        }
    }
    return NULL;
}

static void stub(lift_ctx *c, outcome *o) { /* cdecl: the caller pops the arguments */
    uint32_t esp = c->r[LM_ESP];
    call_ev *e = &o->calls[o->n_calls++];
    e->target = c->eip;
    e->ret = G32(esp);
    e->esp = esp;
    e->a0 = G32(esp + 4u);
    e->a1 = G32(esp + 8u);
    if (c->eip == ALLOC_FN) {
        uint32_t size = e->a0 > 0x10000u ? 0x10000u : e->a0;
        g_arena = (g_arena + 15u) & ~15u;
        e->eax = g_arena;
        g_arena += size + 16u;
    } else {
        e->eax = 0u;
    }
    c->r[LM_EAX] = e->eax;
    c->r[LM_ECX] = 0x5eed0000u ^ (uint32_t)o->n_calls;
    c->r[LM_EDX] = 0x5eed1000u ^ (uint32_t)o->n_calls;
    c->eip = e->ret;
    c->r[LM_ESP] = esp + 4u;
}

static int drive(lift_ctx *c, outcome *o) {
    int j = setjmp(c->jb);
    ((_JUMP_BUFFER *)c->jb)->Frame = 0u; /* as live_main.c run(): longjmp without unwinding */
    if (j == LIVE_JMP_STOP) {
        return 1;
    }
    for (;;) {
        const lift_fn_entry *fe;
        if (c->eip == SENTINEL) {
            return 0;
        }
        if (c->eip == ALLOC_FN || c->eip == FREE_FN) {
            if (o->n_calls == MAX_CALLS) {
                return 4;
            }
            stub(c, o);
            continue;
        }
        fe = find_fn(c->eip);
        if (fe == NULL) {
            return 2;
        }
        c->cov = g_cov;
        /* As live_main.c run(): a lifted function returns (port/lifted_live/live_only.h); a stand-in, and the atomic
         * form it hands its calls to, leave through lift_leave, which jumps to the setjmp above. */
        fe->fn(c);
    }
}

/* ---- one case: the state it starts from, run both ways --------------------------------------------- */
typedef struct {
    uint32_t r[8], entry, esp0, pop; /* pop: bytes ret pops after the return address */
    uint8_t flags[7], xmm[8][16];
    uint32_t mxcsr;
    uint16_t fcw;
    uint32_t x87_depth, x87_vals[8]; /* values on the x87 stack at entry (the ABI has none) */
    uint32_t resume; /* 0x1156d710's resume points: the run ends at the call after DONE, ESP = esp0 - 4 */
} start_state;

static uint8_t *g_snap_data, *g_snap_stack;
static void restore(void);
static int64_t g_ticks; /* time spent in drive(), the call itself */

static void run_case(const start_state *s, int native, outcome *o) {
    lift_ctx *c = g_c;
    uint8_t fx[512 + 64], *fxa = (uint8_t *)(((uintptr_t)fx + 63u) & ~(uintptr_t)63u);
    uint32_t final_esp;
    restore();
    g_arena = (g_data_hi + 0x1000u) & ~0xfffu;
    memset(g_cov, 0, sizeof g_cov);
    memset(o->calls, 0, sizeof o->calls);
    o->n_calls = 0;
    memcpy(c->r, s->r, sizeof c->r);
    c->eip = s->entry;
    memcpy(&c->cf, s->flags, 7u);
    c->steps = 0u;
    live_fp_enter(c); /* clears c->xmm: set after */
    memcpy(c->xmm, s->xmm, sizeof c->xmm);
    {
        uint32_t k;
        for (k = 0u; k < s->x87_depth; ++k) {
            LIFT_TX(t_fld)((void *)&s->x87_vals[k]);
        }
    }
    LIFT_TX(t_fldcw)((void *)&s->fcw);
    _mm_setcsr(s->mxcsr);
    live_native_set(native);
    {
        LARGE_INTEGER t0, t1;
        QueryPerformanceCounter(&t0);
        o->end = drive(c, o);
        QueryPerformanceCounter(&t1);
        g_ticks += t1.QuadPart - t0.QuadPart;
    }
    o->mxcsr = _mm_getcsr();
    _fxsave64(fxa);
    _mm_setcsr(0x1f80u);
    memcpy(o->x87, fxa, sizeof o->x87);
    memset(o->x87 + 6, 0, 18u); /* FOP, FIP, FDP: host addresses */
    memset(o->x87 + 24, 0, 8u); /* MXCSR (compared on its own), MXCSR_MASK */
    memcpy(o->r, c->r, sizeof o->r);
    o->eip = c->eip;
    memcpy(o->flags, &c->cf, 7u);
    memcpy(o->xmm, c->xmm, sizeof o->xmm);
    final_esp = o->end == 0 ? (s->resume ? s->esp0 - 4u : s->esp0 + 4u + s->pop) : s->esp0;
    if (final_esp < STACK_LO || final_esp > STACK_LO + STACK_SIZE) {
        final_esp = STACK_LO + STACK_SIZE;
    }
    o->live_esp = final_esp;
    o->mem_len = (g_arena - DATA_LO) + (STACK_LO + STACK_SIZE - final_esp);
    o->mem = realloc(o->mem, o->mem_len);
    memcpy(o->mem, GP(DATA_LO), g_arena - DATA_LO);
    memcpy(o->mem + (g_arena - DATA_LO), GP(final_esp), STACK_LO + STACK_SIZE - final_esp);
    o->fallback = 0;
    {
        size_t k;
        for (k = 0u; k < sizeof g_cov; ++k) {
            o->fallback |= g_cov[k];
        }
    }
}

static int g_shown, g_changed; /* g_changed: cases whose run changed the data region (blocks or cells written) */
static char g_case_note[512]; /* what a maker says of its case, printed with a mismatch */

static int compare(const char *fn, int idx, const outcome *a, const outcome *b) {
    const char *what = NULL;
    if (a->end != b->end) what = "how the run ended";
    else if (memcmp(a->r, b->r, sizeof a->r) != 0 || a->eip != b->eip) what = "registers";
    else if (memcmp(a->flags, b->flags, 7u) != 0) what = "flags";
    else if (memcmp(a->xmm, b->xmm, sizeof a->xmm) != 0) what = "xmm";
    else if (a->mxcsr != b->mxcsr) what = "mxcsr";
    else if (memcmp(a->x87, b->x87, sizeof a->x87) != 0) what = "x87";
    else if (a->n_calls != b->n_calls || memcmp(a->calls, b->calls, sizeof a->calls) != 0) what = "calls";
    else if (a->mem_len != b->mem_len || memcmp(a->mem, b->mem, a->mem_len) != 0) what = "memory";
    if (what == NULL) {
        return 0;
    }
    if (g_shown++ < 10) {
        int k;
        printf("MISMATCH %s case %d: %s (end %d/%d, fallback %d/%d)\n", fn, idx, what, a->end, b->end, a->fallback, b->fallback);
        printf("  lifted:");
        for (k = 0; k < 8; ++k) printf(" %08x", a->r[k]);
        printf(" eip %08x mxcsr %04x flags %u%u%u%u%u%u%u\n", a->eip, a->mxcsr, a->flags[0], a->flags[1], a->flags[2],
               a->flags[3], a->flags[4], a->flags[5], a->flags[6]);
        printf("  native:");
        for (k = 0; k < 8; ++k) printf(" %08x", b->r[k]);
        printf(" eip %08x mxcsr %04x flags %u%u%u%u%u%u%u\n", b->eip, b->mxcsr, b->flags[0], b->flags[1], b->flags[2],
               b->flags[3], b->flags[4], b->flags[5], b->flags[6]);
        if (a->mem_len == b->mem_len) {
            uint32_t m, shown = 0u;
            for (m = 0u; m < a->mem_len && shown < 8u; ++m) {
                if (a->mem[m] != b->mem[m]) {
                    printf("  memory difference at offset %u: %02x vs %02x\n", m, a->mem[m], b->mem[m]);
                    ++shown;
                }
            }
        }
        if (g_case_note[0] != '\0') printf("  case: %s\n", g_case_note);
        for (k = 0; k < 8; ++k) {
            if (memcmp(a->xmm[k], b->xmm[k], 16u) != 0) printf("  xmm%d differs\n", k);
        }
    }
    return 1;
}

static void base_state(start_state *s, uint32_t entry, uint32_t pop) {
    int k;
    memset(s, 0, sizeof *s);
    s->entry = entry;
    s->pop = pop;
    for (k = 0; k < 8; ++k) s->r[k] = rnd();
    for (k = 0; k < 7; ++k) s->flags[k] = (uint8_t)(rnd() & 1u);
    s->flags[6] = 0u; /* DF clear, as the ABI requires at a call */
    for (k = 0; k < 8; ++k) {
        int b;
        for (b = 0; b < 16; ++b) s->xmm[k][b] = (uint8_t)rnd();
    }
    s->mxcsr = 0x1f80u;
    s->fcw = 0x027fu;
    s->esp0 = STACK_LO + STACK_SIZE - 0x200u - 4u * (rnd() % 16u);
    s->r[LM_ESP] = s->esp0;
}

/* Every run starts from the case's bytes [DATA_LO, g_data_hi) and the stack, and zero in the rest of the data
 * region: what an earlier case made there is cleared when the case is taken, and whatever a run wrote there (a
 * count at a stray address, the allocator stub's arena) when the next run starts (the region's write watch). */
static uint32_t g_made_hi = DATA_LO;

static void snapshot(void) {
    if (g_made_hi > g_data_hi) memset(GP(g_data_hi), 0, g_made_hi - g_data_hi);
    g_made_hi = g_data_hi;
    memcpy(g_snap_data, GP(DATA_LO), g_data_hi - DATA_LO);
    memcpy(g_snap_stack, GP(STACK_LO), STACK_SIZE);
}

static void restore(void) {
    void *pages[DATA_SIZE >> 12];
    ULONG_PTR n = DATA_SIZE >> 12, k;
    ULONG gran;
    if (GetWriteWatch(WRITE_WATCH_FLAG_RESET, GP(DATA_LO), DATA_SIZE, pages, &n, &gran) != 0u) {
        fprintf(stderr, "test_native64: GetWriteWatch failed (%lu)\n", GetLastError());
        exit(2);
    }
    for (k = 0u; k < n; ++k) {
        uint32_t lo = (uint32_t)(uintptr_t)pages[k], hi = lo + 4096u;
        if (lo < g_data_hi) lo = g_data_hi;
        if (hi > lo) memset(GP(lo), 0, hi - lo);
    }
    memcpy(GP(DATA_LO), g_snap_data, g_data_hi - DATA_LO);
    memcpy(GP(STACK_LO), g_snap_stack, STACK_SIZE);
}

static void fill(uint32_t addr, uint32_t len, int mode) {
    uint32_t k;
    for (k = 0u; k < len; ++k) {
        uint8_t v;
        switch (mode) {
        case 0: v = (uint8_t)rnd(); break;
        case 1: v = (uint8_t)((rnd() % 4u) * 85u); break;
        case 2: v = (uint8_t)(rnd() % 3u); break;
        case 3: v = (uint8_t)(rnd() & 1u ? 0u : 0xffu); break;
        default: v = (uint8_t)(k * 7u + (k >> 6)); break;
        }
        if ((k & 3u) == 3u && mode != 4) v = rnd() % 3u == 0u ? 0u : (uint8_t)(1u + rnd() % 255u);
        GP(addr)[k] = v;
    }
}

/* ---- 0x1156a650 -------------------------------------------------------------------------------------- */
static void make_dxt(start_state *s, int bench) {
    uint32_t w = bench ? 256u : rnd() % 65u, begin, end, bpr, pitch, rows, src, dst, ctx, range, dst_len, strips;
    if (!bench && rnd() % 3u == 0u) w &= ~3u;
    begin = bench ? 0u : rnd() % 24u;
    end = bench ? 16u : rnd() % 40u;
    if (!bench && rnd() % 2u) begin &= ~3u;
    bpr = (w + 3u) / 4u;
    pitch = bpr * 16u + (bench ? 0u : (rnd() % 3u) * 4u + (rnd() % 2u ? 0u : 16u));
    rows = (end > begin ? end : begin) + 8u;
    g_data_hi = DATA_LO;
    src = galloc(pitch * rows + 64u);
    fill(src, pitch * rows + 64u, bench ? 0 : (int)(rnd() % 5u));
    strips = end > begin ? (end - begin + 3u) / 4u : 0u;
    dst_len = ((begin * w) >> 1) + strips * bpr * 8u + 64u;
    if (!bench && rnd() % 16u == 0u) {
        dst = src + 16u * (rnd() % 8u); /* overlapping source and destination */
    } else {
        dst = galloc(dst_len);
        memset(GP(dst), 0xcd, dst_len);
    }
    ctx = galloc(0x18u);
    G32(ctx) = src;
    G32(ctx + 4u) = dst;
    G32(ctx + 8u) = w;
    G32(ctx + 0xcu) = 0xdeadbeefu;
    G32(ctx + 0x10u) = pitch;
    G32(ctx + 0x14u) = 0u;
    if (!bench && rnd() % 64u == 0u) G32(ctx) = UNMAPPED; /* faults in both */
    range = galloc(12u);
    G32(range) = begin;
    G32(range + 4u) = end;
    G32(range + 8u) = 4u;
    base_state(s, 0x1156a650u, 4u);
    s->r[LM_ECX] = ctx;
    G32(s->esp0) = SENTINEL;
    G32(s->esp0 + 4u) = range;
}

/* ---- 0x1018ce70 -------------------------------------------------------------------------------------- */
static uint32_t fbits(float f) {
    uint32_t u;
    memcpy(&u, &f, 4u);
    return u;
}

static uint32_t odd_float(void) {
    static const uint32_t k[] = {0x7fc00000u, 0xff800000u, 0x7f800000u, 0x00000001u, 0x80000000u, 0x00000000u, 0x7f7fffffu};
    return k[rnd() % (sizeof k / sizeof k[0])];
}

static void make_cells(start_state *s, int bench) {
    static const uint16_t fcws[] = {0x027fu, 0x007fu, 0x037fu, 0x0e7fu, 0x067fu, 0x0a7fu, 0x027eu};
    static const uint32_t csrs[] = {0x1f80u, 0x1f80u, 0x1f80u, 0x1f80u, 0x9f80u, 0x3f80u, 0x1fc0u, 0x1f00u, 0x1f81u, 0x1fa0u};
    uint32_t grid, centre, arr, data, cap, count, maxi, kind = bench ? 0u : rnd() % 16u;
    float cs = bench ? 1.0f : (float)(1u + rnd() % 8u) * 0.5f, cx, cy, r;
    g_data_hi = DATA_LO;
    maxi = bench ? 255u : (rnd() % 4u == 0u ? rnd() : rnd() % 48u);
    grid = galloc(0x30u);
    fill(grid, 0x30u, 0);
    G32(grid + 0x10u) = bench ? 0u : (rnd() % 4u == 0u ? rnd() : rnd() % 9u - 4u);
    G32(grid + 0x14u) = maxi;
    G32(grid + 0x1cu) = fbits(bench ? 0.0f : (float)(int)(rnd() % 64u) - 32.0f);
    G32(grid + 0x20u) = fbits(cs);
    G32(grid + 0x24u) = fbits(1.0f / cs);
    cx = bench ? (float)(rnd() % 240u) + 8.0f : (float)(int)(rnd() % 80u) - 16.0f + (float)(rnd() % 8u) * 0.25f;
    cy = bench ? (float)(rnd() % 240u) + 8.0f : (float)(int)(rnd() % 80u) - 16.0f + (float)(rnd() % 8u) * 0.25f;
    r = bench ? 2.0f + (float)(rnd() % 6u) : (float)(rnd() % 24u) * 0.375f;
    centre = galloc(8u);
    G32(centre) = fbits(cx);
    G32(centre + 4u) = fbits(cy);
    base_state(s, 0x1018ce70u, 0xcu);
    G32(s->esp0 + 8u) = fbits(r);
    if (kind == 1u) G32(centre + (rnd() & 4u)) = odd_float();
    if (kind == 2u) G32(s->esp0 + 8u) = odd_float();
    if (kind == 3u) G32(grid + 0x1cu + 4u * (rnd() % 3u)) = odd_float();
    if (kind == 4u) G32(s->esp0 + 8u) = fbits(-r);
    if (kind == 5u) G32(s->esp0 + 8u) = fbits(r * 1000.0f);
    if (kind >= 1u && kind <= 5u && maxi > 47u) {
        maxi = rnd() % 48u; /* the cell range can reach the clamp: keep it small */
        G32(grid + 0x14u) = maxi;
    }
    cap = bench ? 4096u : (rnd() % 5u == 0u ? 0u : 1u + rnd() % 300u);
    count = cap == 0u ? 0u : (rnd() % 4u == 0u ? cap : rnd() % (cap + 1u));
    if (!bench && rnd() % 32u == 0u) count = cap + 1u + rnd() % 4u;
    if (bench) count = 0u;
    if (kind == 7u) { /* a few slots, so the appends over the grid fields are followed by a grow */
        cap = 1u + rnd() % 3u;
        count = rnd() % cap;
    }
    arr = galloc(12u);
    data = cap != 0u ? galloc(8u * cap + 32u) : 0u;
    if (data != 0u) fill(data, 8u * cap + 32u, 0);
    if (kind == 6u && data != 0u) arr = data + 8u * (rnd() % (cap + 1u)); /* the array header inside its data */
    if (kind == 7u && cap != 0u) data = grid + 0x10u - 8u * (rnd() % 4u); /* data over the grid fields */
    if (kind == 8u && cap != 0u) data = centre - 8u * (rnd() % 3u);       /* data over the centre */
    if (kind == 9u && cap != 0u) data = s->esp0 - 0x40u;                  /* data over the frame */
    if (kind == 10u) data = UNMAPPED;                                     /* appends fault in both */
    G32(arr) = cap;
    G32(arr + 4u) = count;
    G32(arr + 8u) = data;
    s->r[LM_ECX] = grid;
    G32(s->esp0) = SENTINEL;
    G32(s->esp0 + 4u) = centre;
    G32(s->esp0 + 0xcu) = arr;
    if (!bench) {
        if (rnd() % 8u == 0u) {
            uint32_t k;
            s->x87_depth = 6u + rnd() % 3u; /* 8: ST7 in use at entry */
            for (k = 0u; k < 8u; ++k) s->x87_vals[k] = fbits((float)(k + 1u));
            if (maxi > 47u) { /* the overflowing fld makes y0 0xc0000000 + bias, clamped only by the largest index */
                maxi = rnd() % 48u;
                G32(grid + 0x14u) = maxi;
            }
        }
        s->fcw = rnd() % 3u == 0u ? fcws[rnd() % (sizeof fcws / sizeof fcws[0])] : 0x027fu;
        s->mxcsr = rnd() % 3u == 0u ? csrs[rnd() % (sizeof csrs / sizeof csrs[0])] : 0x1f80u;
    }
}

/* ---- 0x1156d710 (tile_feedback.h) ------------------------------------------------------------------------
 * A case starts at one of the four resume points with the frame at ESP (S) and runs to the first call after DONE,
 * `call [eax+0x9c]` (0x1156d833 / 0x1156d973, ESP = S there) through the object at 0x120f5ccc, whose method +0x9c
 * this harness makes SENTINEL (the device page); [S+0x20], the return address, is SENTINEL too, for the path with
 * nothing mapped (0x1156d74f: `ret 8`). The final ESP is S - 4 either way. With the stand-ins on the lifted
 * function still runs from where the core hands back, so its coverage is always set: the cases the core declined
 * at a resume point are counted from live_native_counts ([5]). */
static void device_page(void) {
    memset(GP(DEVICE_PAGE), 0, 4096u);
    G32(NATIVE_TILES_DEVICE) = DEVICE_OBJ;
    G32(DEVICE_OBJ) = DEVICE_VT;
    G32(DEVICE_VT + 0x9cu) = SENTINEL;
}

static uint16_t t_count(void) {
    static const uint16_t k[] = {0u, 0u, 0u, 0u, 0u, 1u, 2u, 3u, 0xfffdu, 0xfffeu, 0xffffu, 0x7fffu};
    return rnd() % 4u == 0u ? (uint16_t)rnd() : k[rnd() % (sizeof k / sizeof k[0])];
}

/* A texel naming cell (x, y) of grid b3 - 1 in byte order A (swap 0) or B. */
static uint32_t t_texel(uint32_t b3, uint32_t x, uint32_t y, int swap) {
    uint32_t lo = x & 0xffu, mid = y & 0xffu, hi = ((x >> 8) & 0xfu) | ((y >> 8) & 0xfu) << 4;
    return swap ? (hi | mid << 8 | lo << 16 | b3 << 24) : (lo | mid << 8 | hi << 16 | b3 << 24);
}

static void make_tiles(start_state *s, int bench) {
    static const uint32_t entries[4] = {NATIVE_TILES_MAPPED_A, NATIVE_TILES_PUSHED_A, NATIVE_TILES_MAPPED_B, NATIVE_TILES_PUSHED_B};
    uint32_t at = bench ? 0u : rnd() % 4u, swap = at >= 2u, kind = bench ? 99u : rnd() % 24u, S, obj, grids, count, reach;
    uint32_t i, tex, width, rows, pitchd, cap, size, data, gw[8], gh[8], gc[8];
    uint32_t rows_at = swap ? 0x10u : 0x18u, width_at = swap ? 0x18u : 0x10u;
    g_data_hi = DATA_LO;
    base_state(s, entries[at], 8u);
    s->resume = 1u;
    S = s->esp0;
    fill(S, 0x2cu, 0);
    /* bench: synthetic, 128 x 32 texels over 4 grids of 64 x 64 cells, a quarter of the texels naming no cell */
    width = bench ? 128u : rnd() % 8u == 0u ? 0u : 1u + rnd() % 40u;
    if ((at & 1u) != 0u && width == 0u) width = 1u + rnd() % 4u;
    rows = bench ? 32u : 1u + rnd() % 8u;
    pitchd = bench ? 128u : width + rnd() % 3u;
    if (kind == 14u && width > 1u) pitchd = rnd() % width; /* rows that overlap */
    count = bench ? 4u : rnd() % 10u == 0u ? 255u + rnd() % 40u : rnd() % 7u;
    reach = count < 255u ? count : 255u;
    grids = galloc(16u * reach + 4u);
    fill(grids, 16u * reach + 4u, 0);
    for (i = 0u; i < reach; ++i) {
        uint32_t e = grids + 16u * i, n, j;
        if (i >= 8u) { /* the texels name only the first 8; these hold no cells */
            G32(e + 4u) = rnd() % 2u ? 0u : rnd();
            G32(e + 8u) = 0u;
            continue;
        }
        gw[i] = bench ? 64u : rnd() % 6u == 0u ? 0u : 1u + rnd() % 10u;
        gh[i] = bench ? 64u : rnd() % 6u == 0u ? 0u : 1u + rnd() % 10u;
        if (!bench && i == 0u && rnd() % 20u == 0u) { /* x reaches 0xfff */
            gw[i] = 0xffeu + rnd() % 4u;
            gh[i] = 1u + rnd() % 2u;
        }
        n = gw[i] * gh[i];
        gc[i] = galloc(2u * n + 4u) + (!bench && rnd() % 4u == 0u ? 1u : 0u);
        for (j = 0u; j < n; ++j) {
            uint16_t v = bench ? (uint16_t)(rnd() % 8u == 0u ? 0u : 1u + rnd() % 200u) : t_count();
            memcpy(GP(gc[i] + 2u * j), &v, 2u);
        }
        G32(e) = gc[i];
        G32(e + 4u) = gw[i];
        G32(e + 8u) = gh[i];
    }
    tex = galloc(4u * (pitchd * (rows - 1u) + width) + 16u);
    fill(tex, 4u * (pitchd * (rows - 1u) + width) + 16u, 0);
    for (i = 0u; i < rows; ++i) {
        uint32_t c;
        for (c = 0u; c < width; ++c) {
            uint32_t a = tex + 4u * (i * pitchd + c), b3, x, y, q = rnd() % 10u;
            if (bench) {
                b3 = rnd() % 4u == 0u ? 0u : 1u + rnd() % 4u;
                x = rnd() % 64u;
                y = rnd() % 64u;
            } else {
                b3 = q < 3u ? 0u : q < 9u && reach != 0u ? 1u + rnd() % (reach < 8u ? reach : 8u) : rnd() % 256u;
                if (b3 != 0u && b3 - 1u < reach && b3 <= 8u && gw[b3 - 1u] != 0u && gh[b3 - 1u] != 0u && rnd() % 5u != 0u) {
                    x = rnd() % (gw[b3 - 1u] < 0x1000u ? gw[b3 - 1u] : 0x1000u);
                    y = rnd() % gh[b3 - 1u];
                    if (rnd() % 10u == 0u) x = gw[b3 - 1u] + rnd() % 3u;
                    if (rnd() % 10u == 0u) y = gh[b3 - 1u] + rnd() % 3u;
                } else {
                    x = rnd() % 0x1000u;
                    y = rnd() % 0x1000u;
                }
            }
            G32(a) = t_texel(b3, x & 0xfffu, y & 0xfffu, (int)swap);
        }
    }
    cap = bench ? 4096u : rnd() % 5u == 0u ? 0u : rnd() % 8u;
    size = bench ? 0u : cap != 0u ? rnd() % (cap + 1u) : 0u;
    if (!bench && rnd() % 16u == 0u) size = cap + rnd() % 3u;
    data = cap != 0u || size != 0u ? galloc(4u * (cap > size ? cap : size) + 8u) : (rnd() % 2u ? 0u : galloc(8u));
    obj = galloc(0x14u);
    if (reach != 0u && gw[0] != 0u && gh[0] != 0u && gw[0] < 0x1000u) {
        static const uint32_t at_s[5] = {0u, 4u, 8u, 0xcu, 0x28u}, at_o[3] = {8u, 0xcu, 0x10u}, at_t[5] = {0u, 4u, 8u, 0xcu, 0xeu};
        uint32_t to = 0u;
        if (kind == 1u) to = tex + 2u * (rnd() % (2u * width * rows + 1u)); /* cells over the texels */
        if (kind == 2u) to = obj + at_o[rnd() % 3u];                         /* over the object */
        if (kind == 3u) to = S + at_s[rnd() % 5u];                           /* over the frame */
        if (kind == 4u) to = grids + 16u * (rnd() % reach) + at_t[rnd() % 5u]; /* over the grid table */
        if (kind == 6u && data != 0u) data = gc[0] + 2u * (rnd() % (gw[0] * gh[0])); /* slots over cells */
        if (kind == 7u && reach > 1u && gw[1] * gh[1] <= gw[0] * gh[0]) G32(grids + 16u) = gc[0]; /* shared cells */
        if (kind == 18u) to = UNMAPPED;                                      /* counts fault in both */
        if (to != 0u) { /* one cell, put over what it is put over */
            G32(grids) = to;
            G32(grids + 4u) = 1u;
            G32(grids + 8u) = 1u;
        }
    }
    if (kind == 5u) { /* the one free slot over what the loop keeps */
        static const uint32_t at_s[5] = {0u, 4u, 8u, 0xcu, 0x28u};
        uint32_t q = rnd() % 3u, to = q == 0u ? tex + 4u * (rnd() % (width * rows + 1u)) : q == 1u ? S + at_s[rnd() % 5u] : obj + 0x10u;
        size = rnd() % 4u;
        cap = size + 1u;
        data = to - 4u * size;
    }
    if (kind == 9u && reach != 0u) obj = grids + 4u * (rnd() % (4u * reach - 4u + 1u)); /* object over the table */
    if (kind == 10u) tex = S + 4u * (rnd() % 10u);                                     /* texels over the frame */
    if (kind == 11u) { cap = 0u; size = 0u; data = 0u; }                               /* the first push allocates */
    if (kind == 16u) data = UNMAPPED;                                                  /* pushes fault in both */
    if (kind == 17u) tex = UNMAPPED;                                                   /* texels fault in both */
    G32(obj) = grids;
    G32(obj + 4u) = count;
    G32(obj + 8u) = cap;
    G32(obj + 0xcu) = size;
    G32(obj + 0x10u) = data;
    s->r[LM_ESI] = obj;
    G32(S + 0x20u) = SENTINEL;
    G32(S + width_at) = width;
    if ((at & 1u) == 0u) {
        s->r[LM_EAX] = kind == 12u ? 0u : tex;
        G32(S + 0x28u) = kind == 13u ? 0u : rows;
        G32(S + 0x1cu) = pitchd;
    } else {
        uint32_t r0 = rnd() % rows, c = 1u + rnd() % width;
        s->r[LM_EBX] = tex + 4u * (r0 * pitchd + c);
        s->r[LM_EBP] = width - c + 1u;
        G32(S + 0x14u) = tex + 4u * r0 * pitchd;
        G32(S + rows_at) = rows - r0;
        G32(S + 0x1cu) = 4u * pitchd;
        if (kind == 15u) s->r[LM_EBP] = 0u;
    }
    snprintf(g_case_note, sizeof g_case_note, "at %08x kind %u, %u x %u texels at %08x (pitch %u), %u grids at %08x, "
             "object %08x {cap %u, size %u, data %08x}, S %08x", s->entry, kind, width, rows, tex, pitchd, count, grids, obj,
             cap, size, data, S);
}

/* After a mismatch: the core alone from the case's snapshot (what it would hand back). */
static void tiles_dry(const start_state *s) {
    native_tiles_out o;
    int ran;
    restore();
    ran = native_tiles_run(g_c->pt, s->entry, s->r, &o);
    printf("  the core alone: %s at %08x after %u texels, %u pushes\n", ran ? "hands back" : "declines", ran ? o.eip : 0u,
           ran ? o.texels : 0u, ran ? o.pushes : 0u);
}

/* ---- recorded calls (cases mode) -----------------------------------------------------------------------
 * test_native64.exe <image.bin> cases <file>: every call of a NATIVE function that live.exe --native-capture
 * recorded (native_cases.h), at its own addresses: this process reserves the free part of its low 4 GiB before
 * lifted.dll is loaded, as live.exe does, and commits the pages of one case at a time. Each case runs from the
 * recorded registers, flags, XMM0-7, MXCSR, x87 state and guest bytes with the stand-ins off and on and is
 * compared as a random case is: memory over every page of the case (the recorded bytes, zero around them) except
 * the stack below the final ESP, and the allocator stub's arena, a 16 MiB run of free pages no case uses. */
#define REC_MARGIN 0x4000u
#define ARENA_SIZE 0x01000000u

/* fxsave64 [rcx] / fxrstor64 [rcx] */
LIFT_THUNK(t_fxsave64) = {0x48, 0x0f, 0xae, 0x01, 0xc3};
LIFT_THUNK(t_fxrstor64) = {0x48, 0x0f, 0xae, 0x09, 0xc3};

/* The recorded x87 state and MXCSR; every XMM register keeps its value (the image is this moment's fxsave). */
static __declspec(noinline) void load_x87(const uint8_t *fx, uint32_t mxcsr) {
    __declspec(align(16)) uint8_t img[512];
    LIFT_TX(t_fxsave64)(img);
    memcpy(img, fx, 6u); /* FCW, FSW, abridged tag word, reserved */
    memset(img + 6, 0, 18u);
    memcpy(img + 24, &mxcsr, 4u);
    memcpy(img + 32, fx + 32, 128u); /* ST0-7 */
    LIFT_TX(t_fxrstor64)(img);
}

static uint8_t g_block_used[0x10000]; /* 64 KiB blocks of the low 4 GiB: 1 reserved here, 2 a case's */
static uint32_t g_arena_lo;

static void reserve_low(void) {
    MEMORY_BASIC_INFORMATION mbi;
    uint64_t a = 0x10000u;
    while (a < (1ull << 32) && VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) != 0u) {
        uint64_t lo = ((uint64_t)(uintptr_t)mbi.BaseAddress + 0xffffu) & ~0xffffull, hi = (uint64_t)(uintptr_t)mbi.BaseAddress + mbi.RegionSize;
        a = hi;
        if (hi > (1ull << 32)) hi = 1ull << 32;
        hi &= ~0xffffull;
        if (mbi.State == MEM_FREE && lo < hi && VirtualAlloc((void *)(uintptr_t)lo, (SIZE_T)(hi - lo), MEM_RESERVE, PAGE_NOACCESS) != NULL) {
            memset(g_block_used + (lo >> 16), 1, (size_t)((hi - lo) >> 16));
        }
    }
}

typedef struct rec_ref {
    const native_case_head *h;
    const native_case_ptr *ptr;
    const native_case_range **rg;
    const uint8_t **bytes;
} rec_ref;

static uint32_t *g_pages, g_npages, g_pages_cap;
static uint8_t *g_page_snap;

static void add_pages(uint64_t lo, uint64_t hi) {
    uint64_t p;
    for (p = lo >> 12; p << 12 < hi; ++p) {
        if (g_npages == g_pages_cap) {
            g_pages_cap = g_pages_cap != 0u ? 2u * g_pages_cap : 1024u;
            g_pages = realloc(g_pages, g_pages_cap * sizeof *g_pages);
            if (g_pages == NULL) exit(2);
        }
        g_pages[g_npages++] = (uint32_t)p;
    }
}

static int u32_order(const void *a, const void *b) {
    uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;
    return x < y ? -1 : x > y ? 1 : 0;
}

/* The pages of a case: its ranges and REC_MARGIN of stack below its ESP. 0 when one leaves the 32-bit space. */
static int case_pages(const rec_ref *k) {
    uint32_t i, n = 0u, esp = k->h->r[LM_ESP];
    g_npages = 0u;
    for (i = 0u; i < k->h->n_ranges; ++i) {
        if ((uint64_t)k->rg[i]->addr + k->rg[i]->len > 1ull << 32) return 0;
        add_pages(k->rg[i]->addr, (uint64_t)k->rg[i]->addr + k->rg[i]->len);
    }
    if (esp < 0x10000u + REC_MARGIN || esp > 0xfffffff0u) return 0;
    add_pages(esp - REC_MARGIN, (uint64_t)esp + 4u);
    qsort(g_pages, g_npages, sizeof *g_pages, u32_order);
    for (i = 0u; i < g_npages; ++i) {
        if (n == 0u || g_pages[n - 1u] != g_pages[i]) g_pages[n++] = g_pages[i];
    }
    g_npages = n;
    return 1;
}

static void unmap_pages(void) {
    uint32_t i;
    for (i = 0u; i < g_npages; ++i) {
        VirtualFree(GP(g_pages[i] << 12), 4096u, MEM_DECOMMIT);
        g_c->pt[g_pages[i]] = NULL;
    }
}

static int map_pages(void) {
    uint32_t i;
    for (i = 0u; i < g_npages; ++i) {
        if (g_block_used[g_pages[i] >> 4] == 0u || g_block_used[g_pages[i] >> 4] == 3u ||
            VirtualAlloc(GP(g_pages[i] << 12), 4096u, MEM_COMMIT, PAGE_READWRITE) != GP(g_pages[i] << 12)) {
            g_npages = i;
            unmap_pages();
            return 0;
        }
        g_c->pt[g_pages[i]] = GP(g_pages[i] << 12);
    }
    return 1;
}

static void run_rec(const rec_ref *k, int native, uint32_t pop, outcome *o) {
    lift_ctx *c = g_c;
    uint8_t fx[512 + 64], *fxa = (uint8_t *)(((uintptr_t)fx + 63u) & ~(uintptr_t)63u);
    uint32_t i, final_esp, esp0 = k->h->r[LM_ESP], off, len;
    for (i = 0u; i < g_npages; ++i) {
        memcpy(GP(g_pages[i] << 12), g_page_snap + (size_t)i * 4096u, 4096u);
    }
    memset(GP(g_arena_lo), 0, g_arena - g_arena_lo);
    g_arena = g_arena_lo;
    memset(g_cov, 0, sizeof g_cov);
    memset(o->calls, 0, sizeof o->calls);
    o->n_calls = 0;
    memcpy(c->r, k->h->r, sizeof c->r);
    c->eip = k->h->entry;
    memcpy(&c->cf, k->h->flags, 7u);
    c->steps = 0u;
    live_fp_enter(c); /* clears c->xmm: set after */
    memcpy(c->xmm, k->h->xmm, sizeof c->xmm);
    load_x87(k->h->fx, k->h->mxcsr);
    live_native_set(native);
    o->end = drive(c, o);
    o->mxcsr = _mm_getcsr();
    _fxsave64(fxa);
    _mm_setcsr(0x1f80u);
    memcpy(o->x87, fxa, sizeof o->x87);
    memset(o->x87 + 6, 0, 18u);
    memset(o->x87 + 24, 0, 8u);
    memcpy(o->r, c->r, sizeof o->r);
    o->eip = c->eip;
    memcpy(o->flags, &c->cf, 7u);
    memcpy(o->xmm, c->xmm, sizeof o->xmm);
    final_esp = o->end == 0 ? (native_tiles_entry(k->h->entry) >= 0 ? esp0 - 4u : esp0 + 4u + pop) : esp0;
    o->live_esp = final_esp;
    len = g_npages * 4096u + (g_arena - g_arena_lo);
    o->mem_len = len;
    o->mem = realloc(o->mem, len);
    for (i = 0u; i < g_npages; ++i) {
        uint32_t base = g_pages[i] << 12, b;
        memcpy(o->mem + (size_t)i * 4096u, GP(base), 4096u);
        for (b = 0u; b < 4096u; ++b) { /* the stack below the final ESP: not compared */
            if (base + b >= esp0 - REC_MARGIN && base + b < final_esp) o->mem[(size_t)i * 4096u + b] = 0u;
        }
    }
    off = g_npages * 4096u;
    memcpy(o->mem + off, GP(g_arena_lo), g_arena - g_arena_lo);
    o->fallback = 0;
    for (i = 0u; i < sizeof g_cov; ++i) {
        o->fallback |= g_cov[i];
    }
}

static int run_cases(const char *path, const uint8_t *table_page) {
    static outcome a, b;
    native_cases_file fh;
    uint8_t *file;
    size_t size, pos;
    rec_ref *refs = NULL;
    uint32_t n = 0u, cap = 0u, i, partial = 0u, other = 0u, run;
    int cases[3] = {0, 0, 0}, bad[3] = {0, 0, 0}, back[3] = {0, 0, 0}, unmapped[3] = {0, 0, 0}, image[3] = {0, 0, 0}, fi;
    uint64_t tiles_ran = 0u;
    static const char *const names[3] = {"1156a650", "1018ce70", "1156d710"};
    FILE *f = fopen(path, "rb");
    if (f == NULL || _fseeki64(f, 0, SEEK_END) != 0) {
        fprintf(stderr, "test_native64: cannot read %s\n", path);
        return 2;
    }
    size = (size_t)_ftelli64(f);
    file = malloc(size + 1u);
    if (file == NULL || _fseeki64(f, 0, SEEK_SET) != 0 || fread(file, 1u, size, f) != size) {
        fprintf(stderr, "test_native64: cannot read %s\n", path);
        return 2;
    }
    fclose(f);
    memcpy(&fh, file, size >= sizeof fh ? sizeof fh : 0u);
    if (size < sizeof fh || fh.magic != NATIVE_CASES_MAGIC || fh.version != NATIVE_CASES_VERSION || fh.head_size != sizeof(native_case_head)) {
        fprintf(stderr, "test_native64: %s: not a native cases file of version %u\n", path, NATIVE_CASES_VERSION);
        return 2;
    }
    for (pos = sizeof fh; pos + sizeof(native_case_head) <= size;) { /* the index, and the blocks the cases use */
        const native_case_head *h = (const native_case_head *)(file + pos);
        const uint8_t *q, *end;
        rec_ref r;
        if (h->magic != NATIVE_CASE_MAGIC || h->size < sizeof *h) {
            fprintf(stderr, "test_native64: %s: bad record at offset %zu\n", path, pos);
            return 2;
        }
        if (pos + h->size > size) {
            ++partial;
            break;
        }
        pos += h->size;
        if (h->entry != 0x1156a650u && h->entry != 0x1018ce70u && native_tiles_entry(h->entry) < 0) {
            ++other;
            continue;
        }
        r.h = h;
        r.ptr = (const native_case_ptr *)(h + 1);
        r.rg = malloc((h->n_ranges + 1u) * sizeof *r.rg);
        r.bytes = malloc((h->n_ranges + 1u) * sizeof *r.bytes);
        if (r.rg == NULL || r.bytes == NULL) exit(2);
        q = (const uint8_t *)(r.ptr + h->n_ptrs);
        end = (const uint8_t *)h + h->size;
        for (i = 0u; i < h->n_ranges; ++i) {
            if (q + sizeof(native_case_range) > end) exit(2);
            r.rg[i] = (const native_case_range *)q;
            r.bytes[i] = q + sizeof(native_case_range);
            q = r.bytes[i] + ((r.rg[i]->len + 3u) & ~3u);
            if (q > end) {
                fprintf(stderr, "test_native64: %s: record past its end at offset %zu\n", path, pos);
                return 2;
            }
        }
        if (n == cap) {
            cap = cap != 0u ? 2u * cap : 1024u;
            refs = realloc(refs, cap * sizeof *refs);
            if (refs == NULL) exit(2);
        }
        refs[n++] = r;
        if (case_pages(&r)) {
            for (i = 0u; i < g_npages; ++i) {
                if (g_block_used[g_pages[i] >> 4] == 1u) g_block_used[g_pages[i] >> 4] = 2u;
            }
        }
    }
    for (run = 0u, i = 0x10u; i < 0x10000u && run < ARENA_SIZE >> 16; ++i) { /* the arena: free blocks no case uses */
        run = g_block_used[i] == 1u ? run + 1u : 0u;
    }
    if (run < ARENA_SIZE >> 16) {
        fprintf(stderr, "test_native64: no 16 MiB of the low 4 GiB is free of every case\n");
        return 2;
    }
    g_arena_lo = (i - run) << 16;
    if (VirtualAlloc(GP(g_arena_lo), ARENA_SIZE, MEM_COMMIT, PAGE_READWRITE) != GP(g_arena_lo)) {
        fprintf(stderr, "test_native64: cannot commit the arena at %08x\n", g_arena_lo);
        return 2;
    }
    set_pages(g_arena_lo, ARENA_SIZE);
    g_arena = g_arena_lo;
    for (i = 0u; i < n; ++i) {
        const rec_ref *k = &refs[i];
        uint32_t j, pop = k->h->entry == 0x1156a650u ? 4u : 0xcu;
        int image_ok = 1;
        fi = native_tiles_entry(k->h->entry) >= 0 ? 2 : k->h->entry == 0x1018ce70u;
        ++cases[fi];
        if (!case_pages(k) || !map_pages()) {
            ++unmapped[fi];
            printf("NOT MAPPED %08x call %u: a page of its %u ranges is not free in this process\n", k->h->entry, k->h->call,
                   k->h->n_ranges);
            continue;
        }
        for (j = 0u; j < k->h->n_ranges; ++j) {
            const native_case_range *r = k->rg[j];
            if ((r->flags & NATIVE_RANGE_IMAGE) && (r->addr < TABLE_PAGE || (uint64_t)r->addr + r->len > TABLE_PAGE + 4096u ||
                                                    memcmp(table_page + (r->addr - TABLE_PAGE), k->bytes[j], r->len) != 0)) {
                image_ok = 0;
            }
            memcpy(GP(r->addr), k->bytes[j], r->len);
        }
        if (fi == 2) {
            G32(k->h->r[LM_ESP] + 0x20u) = SENTINEL; /* the return address, above the frame (tile_feedback.h) */
        } else {
            G32(k->h->r[LM_ESP]) = SENTINEL; /* the return address */
        }
        g_page_snap = realloc(g_page_snap, (size_t)g_npages * 4096u);
        if (g_page_snap == NULL) exit(2);
        for (j = 0u; j < g_npages; ++j) {
            memcpy(g_page_snap + (size_t)j * 4096u, GP(g_pages[j] << 12), 4096u);
        }
        if (!image_ok) {
            ++image[fi];
            ++bad[fi];
            printf("MISMATCH %08x recorded call %u: its recorded bytes of the image are not this image's\n", k->h->entry, k->h->call);
        } else {
            char name[64];
            uint64_t n0[6], n1[6];
            run_rec(k, 0, pop, &a);
            live_native_counts(n0);
            run_rec(k, 1, pop, &b);
            live_native_counts(n1);
            sprintf(name, "%08x recorded call %u", k->h->entry, k->h->call);
            bad[fi] += compare(name, (int)i, &a, &b);
            if (fi == 2) {
                back[fi] += n1[5] != n0[5]; /* declined at a resume point (the lifted function runs the rest either way) */
                tiles_ran += n1[4] - n0[4];
            } else {
                back[fi] += b.fallback;
            }
            if (!a.fallback) {
                printf("INVALID %s: with the stand-ins off the lifted body did not run\n", name);
                ++bad[fi];
            }
        }
        unmap_pages();
    }
    for (fi = 0; fi < 3; ++fi) {
        printf("recorded 0x%s: %d cases, %d mismatches, %d handed to the lifted body, %d not mapped\n", names[fi], cases[fi],
               bad[fi], back[fi], unmapped[fi]);
        printf("RESULT lifted recorded %s cases=%d mismatches=%d handed_back=%d unmapped=%d image_differs=%d", names[fi],
               cases[fi], bad[fi], back[fi], unmapped[fi], image[fi]);
        if (fi == 2) printf(" core_runs=%llu", (unsigned long long)tiles_ran);
        printf("\n");
    }
    printf("recorded file %s: %u records of these functions, %u of other functions, %u cut short at the end\n", path, n,
           other, partial);
    return bad[0] != 0 || bad[1] != 0 || bad[2] != 0 || unmapped[0] != 0 || unmapped[1] != 0 || unmapped[2] != 0;
}

typedef void (*maker)(start_state *s, int bench);

/* declined_k < 0: a case was handed to the lifted body when its coverage was set; else when live_native_counts
 * [declined_k] went up (0x1156d710, whose lifted function runs the rest of every call). */
static int differential(const char *name, maker make, int iterations, int *fallbacks, int declined_k) {
    static outcome a, b;
    int i, bad = 0;
    *fallbacks = 0;
    for (i = 0; i < iterations; ++i) {
        start_state s;
        uint64_t n0[6], n1[6], t0[6], t1[6];
        make(&s, 0);
        snapshot();
        run_case(&s, 0, &a);
        live_native_counts(n0);
        live_native_tiles_stats(t0);
        run_case(&s, 1, &b);
        live_native_counts(n1);
        live_native_tiles_stats(t1);
        {
            int shown = g_shown, d = compare(name, i, &a, &b);
            bad += d;
            if (d && declined_k == 5 && shown < 10) {
                tiles_dry(&s);
                printf("  the on run: the core ran %llu times (ended %llu DONE, %llu PUSH grow, %llu PUSH refused, %llu COUNT; "
                       "%llu texels, %llu pushes), declined %llu times\n", (unsigned long long)(n1[4] - n0[4]),
                       (unsigned long long)(t1[0] - t0[0]), (unsigned long long)(t1[1] - t0[1]), (unsigned long long)(t1[2] - t0[2]),
                       (unsigned long long)(t1[3] - t0[3]), (unsigned long long)(t1[4] - t0[4]), (unsigned long long)(t1[5] - t0[5]),
                       (unsigned long long)(n1[5] - n0[5]));
            }
        }
        *fallbacks += declined_k < 0 ? b.fallback : n1[declined_k] != n0[declined_k];
        if (!a.fallback && a.end != 2) {
            printf("INVALID %s case %d: with the stand-ins off the lifted body did not run\n", name, i);
            ++bad;
        }
        if (memcmp(a.mem, g_snap_data, a.mem_len < g_data_hi - DATA_LO ? a.mem_len : g_data_hi - DATA_LO) != 0) {
            ++g_changed;
        }
    }
    return bad;
}

static double bench_one(maker make, int native, int calls, int *fallbacks) {
    static outcome o;
    LARGE_INTEGER f;
    double best = 1e30;
    int rep, i;
    QueryPerformanceFrequency(&f);
    *fallbacks = 0;
    for (rep = 0; rep < 5; ++rep) {
        g_rng = 0xbeef1234u;
        g_ticks = 0;
        for (i = 0; i < calls; ++i) {
            start_state s;
            make(&s, 1);
            snapshot();
            run_case(&s, native, &o);
            *fallbacks += native && o.fallback;
        }
        if ((double)g_ticks / (double)f.QuadPart < best) best = (double)g_ticks / (double)f.QuadPart;
    }
    return best / calls;
}

int main(int argc, char **argv) {
    FILE *f;
    uint8_t page[4096];
    int iterations = 20000, bad = 0, fb1, fb2;
    if (argc < 2) {
        fprintf(stderr, "usage: test_native64 <image.bin> [iterations|bench]\n");
        return 2;
    }
    f = fopen(argv[1], "rb");
    if (f == NULL || fseek(f, (long)(TABLE_PAGE - 0x10000000u), SEEK_SET) != 0 || fread(page, 1u, sizeof page, f) != sizeof page) {
        fprintf(stderr, "test_native64: cannot read %s\n", argv[1]);
        return 2;
    }
    fclose(f);
    if (argc == 4 && strcmp(argv[2], "cases") == 0) {
        reserve_low(); /* before lifted.dll is loaded and lift_ctx_create allocates */
        if (g_block_used[DEVICE_PAGE >> 16] != 1u || VirtualAlloc(GP(DEVICE_PAGE), 4096u, MEM_COMMIT, PAGE_READWRITE) != GP(DEVICE_PAGE)) {
            fprintf(stderr, "test_native64: cannot commit the page of 0x120f5ccc\n");
            return 2;
        }
        g_block_used[DEVICE_PAGE >> 16] = 3u; /* no case's page, nor the arena */
        g_core = live_core_get();
        g_c = lift_ctx_create();
        lift_set_thunks(g_c, g_core->thunks, g_core->n_thunks);
        g_c->budget = g_c->limit = ~0ull;
        set_pages(DEVICE_PAGE, 4096u);
        device_page();
        return run_cases(argv[3], page);
    }
    map_region(DATA_LO, DATA_SIZE, MEM_WRITE_WATCH);
    map_region(STACK_LO, STACK_SIZE, 0u);
    map_region(TABLE_PAGE, 4096u, 0u);
    memcpy(GP(TABLE_PAGE), page, sizeof page);
    map_region(DEVICE_PAGE, 4096u, 0u);
    device_page();
    g_core = live_core_get();
    g_c = lift_ctx_create();
    lift_set_thunks(g_c, g_core->thunks, g_core->n_thunks);
    g_c->budget = g_c->limit = ~0ull;
    set_pages(DATA_LO, DATA_SIZE);
    set_pages(STACK_LO, STACK_SIZE);
    set_pages(TABLE_PAGE, 4096u);
    set_pages(DEVICE_PAGE, 4096u);
    g_snap_data = malloc(DATA_SIZE);
    g_snap_stack = malloc(STACK_SIZE);
    if (argc > 2 && strcmp(argv[2], "bench") == 0) {
        int f1, f2, f3, f4;
        double l1 = bench_one(make_dxt, 0, 400, &f1), n1 = bench_one(make_dxt, 1, 400, &f2);
        double l2 = bench_one(make_cells, 0, 400, &f3), n2 = bench_one(make_cells, 1, 400, &f4);
        printf("0x1156a650 (256 px x 16 rows per call): lifted %.1f us, native %.1f us per call (%.1fx), %d native calls handed back\n",
               l1 * 1e6, n1 * 1e6, l1 / n1, f2);
        printf("0x1018ce70 (radius 2-7 cells, empty array): lifted %.2f us, native %.2f us per call (%.1fx), %d native calls handed back\n",
               l2 * 1e6, n2 * 1e6, l2 / n2, f4);
        {
            uint64_t c0[6], c1[6];
            int f5, f6;
            double l3 = bench_one(make_tiles, 0, 400, &f5), n3;
            live_native_counts(c0);
            n3 = bench_one(make_tiles, 1, 400, &f6);
            live_native_counts(c1);
            printf("0x1156d710 (synthetic: 128 x 32 texels, 4 grids of 64 x 64, from 0x1156d749 to the call after DONE): "
                   "lifted %.1f us, native %.1f us per call (%.1fx), %llu core runs, %llu declined\n", l3 * 1e6, n3 * 1e6, l3 / n3,
                   (unsigned long long)(c1[4] - c0[4]), (unsigned long long)(c1[5] - c0[5]));
            (void)f5;
            (void)f6;
        }
        (void)f1;
        (void)f3;
        return 0;
    }
    if (argc > 2) iterations = atoi(argv[2]);
    bad = differential("0x1156a650", make_dxt, iterations, &fb1, -1);
    printf("0x1156a650: %d cases, %d mismatches, %d handed to the lifted body, %d wrote memory\n", iterations, bad, fb1, g_changed);
    g_changed = 0;
    {
        int bad2 = differential("0x1018ce70", make_cells, iterations, &fb2, -1);
        printf("0x1018ce70: %d cases, %d mismatches, %d handed to the lifted body, %d wrote memory\n", iterations, bad2, fb2, g_changed);
        bad += bad2;
    }
    g_changed = 0;
    {
        uint64_t n0[6], n1[6];
        int fb3, bad3;
        live_native_counts(n0);
        bad3 = differential("0x1156d710", make_tiles, iterations, &fb3, 5);
        live_native_counts(n1);
        printf("0x1156d710: %d cases, %d mismatches, %d handed to the lifted body (declined at the resume point), %d wrote "
               "memory; the core ran %llu times\n", iterations, bad3, fb3, g_changed, (unsigned long long)(n1[4] - n0[4]));
        bad += bad3;
    }
    return bad != 0;
}
