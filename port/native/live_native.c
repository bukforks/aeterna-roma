/*
 * live_native.c - native stand-ins for lifted functions in the live runner (lifted.dll).
 *
 * scripts/lift/live_ops.py lists the entries in NATIVE; build_live.py points their row of the function
 * table at live_native_<entry> and still lifts each one as atomic_<entry>. A stand-in follows the lifted
 * function's protocol (port/lifted_live/live.h): it is entered at any address of the function's ranges,
 * leaves through lift_leave with ESP and EIP as the function's ret leaves them, and never returns. It hands
 * the call to atomic_<entry> when it is entered anywhere but the entry, while the stand-ins are off
 * (live.exe --native 0), and when its checks find a case it does not reproduce; it does that before it writes
 * anything the lifted code would not write the same way.
 *
 * Guest-visible state at the ret is the lifted function's: memory above the final ESP, EAX..EDI, the
 * arithmetic flags, XMM0-7, MXCSR and the x87 state. The frame below the final ESP is not written (as for
 * live_ops.INLINE_LEAFS), and no instructions are counted (as for import shims).
 *
 * scripts/lift/verify_native.py admits a stand-in (port/native/admitted.json): its lifted function's ledger row,
 * the original bytes and the lifted function on randomised calls and on calls recorded from a real battle run
 * (live.exe --native-capture, below), and the Pydna replay's ticks with the stand-ins on and off.
 */
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include "../lifted_live/live.h"

#include <intrin.h>
#include <stdlib.h>

#include "dxt1_strip.h"
#include "grid_cells.h"
#include "native_cases.h"

LIFT_NORETURN void atomic_1156a650(lift_ctx *c);
LIFT_NORETURN void atomic_1018ce70(lift_ctx *c);

/* ---- on/off ---------------------------------------------------------------------------------------------
 * The stand-ins are on unless live.exe is given --native 0, which hands every call to the lifted function, so
 * one build can be timed and compared both ways (the owner's decision of 2026-12-01; a command-line option, not
 * an environment variable, because live.exe hands its environment to the guest). From 2026-11-28 they were off
 * unless the environment had LIVE_NATIVE=1, after two of four battle-load runs with LIVE_NATIVE=1 hung during
 * the database load. The cause was not the stand-ins: the PeekMessage shims gave Windows a host MSG for the null
 * lpMsg of the game's message drains, so with a WM_PAINT pending a drain never ended (commit 6f0559d; the hang
 * was seen with and without the stand-ins). live_native_set switches them (live.exe's option, a test harness). */
static volatile long native_mode = 1;

static int native_on(void) {
    return (int)native_mode;
}

int live_native_set(int on) {
    long prev = InterlockedExchange(&native_mode, on != 0);
    return (int)prev;
}

/* Calls at a stand-in's entry while the stand-ins are on: [2k] ran natively, [2k+1] handed to the lifted
 * function by a check, for k = 0 (0x1156a650) and 1 (0x1018ce70). live.exe prints them in its report. */
static volatile __int64 native_counts[4];

static void native_count(unsigned k) {
    _InterlockedIncrement64(&native_counts[k]);
}

void live_native_counts(uint64_t out[4]) {
    unsigned k;
    for (k = 0u; k < 4u; ++k) {
        out[k] = (uint64_t)native_counts[k];
    }
}

/* ---- capture (live.exe --native-capture FILE) -------------------------------------------------------------
 * At a stand-in's entry, with the stand-ins on or off and before either form runs, a sample of the calls is
 * written to FILE as native_cases.h records: the first CAP_FIRST calls of each function, then every CAP_EVERY-th,
 * at most CAP_CASES records of a function and CAP_BYTES bytes in all. A record holds the ranges the function's
 * core header names as read or written (dxt1_strip.h, grid_cells.h); a call with one of them unmapped, or with
 * more than CAP_CASE_BYTES of them, is not recorded (counted as skipped). Nothing guest-visible changes: the
 * x87 state is read with fxsave, MXCSR with stmxcsr. */
#define CAP_FIRST 1024u
#define CAP_EVERY 64u
#define CAP_CASES 16384u
#define CAP_CASE_BYTES 0x1000000u /* 16 MiB */
#define CAP_BYTES 0x40000000ull   /* 1 GiB */

static HANDLE cap_file = INVALID_HANDLE_VALUE;
static SRWLOCK cap_lock = SRWLOCK_INIT;
static uint64_t cap_bytes;
static volatile __int64 cap_calls[2], cap_written[2], cap_skipped[2];

int live_native_capture_open(const char *path) {
    native_cases_file h = {NATIVE_CASES_MAGIC, NATIVE_CASES_VERSION, (uint32_t)sizeof(native_case_head), 0u};
    DWORD wrote = 0u;
    HANDLE f = CreateFileA(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) {
        return 0;
    }
    if (!WriteFile(f, &h, (DWORD)sizeof h, &wrote, NULL) || wrote != sizeof h) {
        CloseHandle(f);
        return 0;
    }
    cap_bytes = sizeof h;
    cap_file = f;
    return 1;
}

/* [k]: 0 = 0x1156a650, 1 = 0x1018ce70: calls at the entry, records written, sampled calls not recorded. */
void live_native_capture_counts(uint64_t calls[2], uint64_t written[2], uint64_t skipped[2]) {
    unsigned k;
    for (k = 0u; k < 2u; ++k) {
        calls[k] = (uint64_t)cap_calls[k];
        written[k] = (uint64_t)cap_written[k];
        skipped[k] = (uint64_t)cap_skipped[k];
    }
}

typedef struct cap_case {
    native_case_range rg[512];
    native_case_ptr ptr[8];
    uint32_t n, np;
    int bad; /* a range unmapped, or too many */
} cap_case;

static void cap_range(cap_case *k, uint8_t *const *pt, uint32_t addr, uint64_t len, uint32_t flags) {
    if (len == 0u) {
        return;
    }
    if (len > CAP_CASE_BYTES || !native_mapped(pt, addr, len) || k->n == sizeof k->rg / sizeof k->rg[0]) {
        k->bad = 1;
        return;
    }
    k->rg[k->n].addr = addr;
    k->rg[k->n].len = (uint32_t)len;
    k->rg[k->n].flags = flags;
    ++k->n;
}

static void cap_ptr(cap_case *k, uint32_t kind, uint32_t where) {
    k->ptr[k->np].kind = kind;
    k->ptr[k->np].where = where;
    ++k->np;
}

static int cap_order(const void *a, const void *b) {
    const native_case_range *x = a, *y = b;
    return x->addr < y->addr ? -1 : x->addr > y->addr ? 1 : 0;
}

/* Sorts the ranges and joins those that overlap or touch and have the same flags. */
static void cap_merge(cap_case *k) {
    uint32_t i, n = 0u;
    qsort(k->rg, k->n, sizeof k->rg[0], cap_order);
    for (i = 0u; i < k->n; ++i) {
        native_case_range *last = n != 0u ? &k->rg[n - 1u] : NULL;
        if (last != NULL && last->flags == k->rg[i].flags && (uint64_t)k->rg[i].addr <= (uint64_t)last->addr + last->len) {
            uint64_t end = (uint64_t)k->rg[i].addr + k->rg[i].len;
            if (end > (uint64_t)last->addr + last->len) {
                last->len = (uint32_t)(end - last->addr);
            }
        } else {
            k->rg[n++] = k->rg[i];
        }
    }
    k->n = n;
}

/* Whether call number `call` of stand-in idx is in the sample. */
static int cap_wanted(unsigned idx, uint64_t call) {
    return cap_file != INVALID_HANDLE_VALUE && (call < CAP_FIRST || call % CAP_EVERY == 0u) &&
           (uint64_t)cap_written[idx] < CAP_CASES;
}

static void cap_write(lift_ctx *c, unsigned idx, uint64_t call, cap_case *k) {
    __declspec(align(16)) uint8_t fx[512];
    native_case_head h;
    uint64_t size = sizeof h + (uint64_t)k->np * sizeof(native_case_ptr), data = 0u;
    uint32_t i;
    uint8_t *buf, *p;
    DWORD wrote = 0u;
    int ok;
    if (k->bad) {
        _InterlockedIncrement64(&cap_skipped[idx]);
        return;
    }
    cap_merge(k);
    for (i = 0u; i < k->n; ++i) {
        data += sizeof(native_case_range) + ((k->rg[i].len + 3u) & ~3ull);
    }
    if (data > CAP_CASE_BYTES || (buf = malloc((size_t)(size + data))) == NULL) {
        _InterlockedIncrement64(&cap_skipped[idx]);
        return;
    }
    _fxsave64(fx);
    memset(fx + 6, 0, 18u);   /* FOP, FIP, FDP: host addresses */
    memset(fx + 160, 0, 352u); /* the host's XMM registers and the reserved area */
    memset(&h, 0, sizeof h);
    h.magic = NATIVE_CASE_MAGIC;
    h.size = (uint32_t)(size + data);
    h.entry = c->eip;
    h.call = (uint32_t)call;
    h.thread = GetCurrentThreadId();
    memcpy(h.r, c->r, sizeof h.r);
    memcpy(h.flags, &c->cf, 7u);
    h.mxcsr = _mm_getcsr();
    h.n_ptrs = k->np;
    h.n_ranges = k->n;
    memcpy(h.xmm, c->xmm, sizeof h.xmm);
    memcpy(h.fx, fx, sizeof h.fx);
    p = buf;
    memcpy(p, &h, sizeof h);
    p += sizeof h;
    memcpy(p, k->ptr, k->np * sizeof(native_case_ptr));
    p += k->np * sizeof(native_case_ptr);
    for (i = 0u; i < k->n; ++i) {
        uint32_t pad = ((k->rg[i].len + 3u) & ~3u) - k->rg[i].len;
        memcpy(p, &k->rg[i], sizeof k->rg[i]);
        p += sizeof k->rg[i];
        memcpy(p, NATIVE_GP(k->rg[i].addr), k->rg[i].len);
        p += k->rg[i].len;
        memset(p, 0, pad);
        p += pad;
    }
    AcquireSRWLockExclusive(&cap_lock);
    ok = cap_bytes + size + data <= CAP_BYTES && (uint64_t)cap_written[idx] < CAP_CASES;
    if (ok) {
        ok = WriteFile(cap_file, buf, (DWORD)(size + data), &wrote, NULL) && wrote == size + data;
        cap_bytes += wrote;
    }
    ReleaseSRWLockExclusive(&cap_lock);
    free(buf);
    _InterlockedIncrement64(ok ? &cap_written[idx] : &cap_skipped[idx]);
}

/* 0x1156a650: the frame [esp0 - 0xa8, esp0 + 8), ctx+0..0x14, range+0..8, the source rows, the destination
 * (dxt1_strip.h); pointers: ESP, ECX = ctx, [esp0+4] = range, ctx+0 = source, ctx+4 = destination. */
static void cap_1156a650(lift_ctx *c) {
    uint64_t call = (uint64_t)_InterlockedIncrement64(&cap_calls[0]) - 1u;
    uint32_t esp0 = c->r[LM_ESP], ctx = c->r[LM_ECX], range, s, r;
    native_dxt1_plan p;
    cap_case k;
    if (!cap_wanted(0u, call)) {
        return;
    }
    memset(&k, 0, sizeof k);
    cap_range(&k, c->pt, esp0 - 0xa8u, 0xb0u, 0u);
    cap_range(&k, c->pt, ctx, 0x14u, 0u);
    if (k.bad) {
        cap_write(c, 0u, call, &k);
        return;
    }
    range = native_rd32(esp0 + 4u);
    cap_range(&k, c->pt, range, 8u, 0u);
    if (k.bad || !native_dxt1_plan_make(ctx, range, &p)) {
        k.bad = 1;
        cap_write(c, 0u, call, &k);
        return;
    }
    cap_range(&k, c->pt, p.dst, (uint64_t)8u * p.blocks * p.strips, 0u);
    for (s = 0u; s < p.strips && p.blocks != 0u; ++s) {
        for (r = 0u; r < 4u; ++r) {
            cap_range(&k, c->pt, p.pitch * (p.begin + 4u * s + r) + p.src, (uint64_t)16u * p.blocks, 0u);
        }
        if (k.n > sizeof k.rg / sizeof k.rg[0] - 4u) {
            cap_merge(&k);
        }
    }
    cap_ptr(&k, NATIVE_PTR_REG, LM_ESP);
    cap_ptr(&k, NATIVE_PTR_REG, LM_ECX);
    cap_ptr(&k, NATIVE_PTR_MEM, esp0 + 4u);
    cap_ptr(&k, NATIVE_PTR_MEM, ctx);
    cap_ptr(&k, NATIVE_PTR_MEM, ctx + 4u);
    cap_write(c, 0u, call, &k);
}

/* 0x1018ce70: the frame [esp0 - 0x48, esp0 + 0x10), grid+0x10..0x28, the centre, the array header, the table
 * 0x1173e300 (the image's, never moved), and the array's data [data, data + 8 * capacity), which an append writes
 * and a grow copies from (grid_cells.h); pointers: ESP, ECX = grid, [esp0+4] = centre, [esp0+0xc] = array, and
 * array+8 = data when the data was recorded. */
static void cap_1018ce70(lift_ctx *c) {
    uint64_t call = (uint64_t)_InterlockedIncrement64(&cap_calls[1]) - 1u;
    uint32_t esp0 = c->r[LM_ESP], grid = c->r[LM_ECX], centre, arr, cap, data;
    cap_case k;
    if (!cap_wanted(1u, call)) {
        return;
    }
    memset(&k, 0, sizeof k);
    cap_range(&k, c->pt, esp0 - 0x48u, 0x58u, 0u);
    if (k.bad) {
        cap_write(c, 1u, call, &k);
        return;
    }
    centre = native_rd32(esp0 + 4u);
    arr = native_rd32(esp0 + 0xcu);
    cap_range(&k, c->pt, grid + 0x10u, 0x18u, 0u);
    cap_range(&k, c->pt, centre, 8u, 0u);
    cap_range(&k, c->pt, arr, 12u, 0u);
    cap_range(&k, c->pt, NATIVE_U2D_TABLE, 16u, NATIVE_RANGE_IMAGE);
    if (k.bad) {
        cap_write(c, 1u, call, &k);
        return;
    }
    cap = native_rd32(arr);
    data = native_rd32(arr + 8u);
    cap_ptr(&k, NATIVE_PTR_REG, LM_ESP);
    cap_ptr(&k, NATIVE_PTR_REG, LM_ECX);
    cap_ptr(&k, NATIVE_PTR_MEM, esp0 + 4u);
    cap_ptr(&k, NATIVE_PTR_MEM, esp0 + 0xcu);
    if (cap != 0u && data != 0u) {
        cap_range(&k, c->pt, data, (uint64_t)8u * cap, 0u);
        cap_ptr(&k, NATIVE_PTR_MEM, arr + 8u);
    }
    cap_write(c, 1u, call, &k);
}

/* ---- x87 -------------------------------------------------------------------------------------------------
 * The host x87 unit holds the guest's x87 state (as for the lifted code's own x87 thunks). */
LIFT_THUNK(native_x87_fld_m32) = {0xd9, 0x01, 0xc3};   /* fld dword [rcx] */
LIFT_THUNK(native_x87_fadd_st0) = {0xdc, 0xc0, 0xc3};  /* fadd st0, st0 */
LIFT_THUNK(native_x87_fadd_m32) = {0xd8, 0x01, 0xc3};  /* fadd dword [rcx] */
LIFT_THUNK(native_x87_fistp_m32) = {0xdb, 0x19, 0xc3}; /* fistp dword [rcx] */
LIFT_THUNK(native_x87_fnstenv) = {0xd9, 0x31, 0xd9, 0x29, 0xc3}; /* fnstenv [rcx]; fldcw [rcx]: the CW fnstenv masked */

static int32_t native_x87_round2(const uint32_t *v, const uint32_t *m) {
    int32_t r;
    LIFT_TX(native_x87_fld_m32)((void *)v);
    LIFT_TX(native_x87_fadd_st0)(NULL);
    LIFT_TX(native_x87_fadd_m32)((void *)m);
    LIFT_TX(native_x87_fistp_m32)(&r);
    return r;
}

/* MXCSR (sticky flags aside) is 0x1f80 and the x87 control word masks every exception: then no SSE or x87
 * instruction traps and SSE rounds to nearest with no flush-to-zero, the environment the native code assumes.
 * The x87 rounding itself runs the guest's instructions under the guest's precision and rounding control.
 * ST7, where the first fld (1018cebf) pushes, is empty: else that fld overflows and frees the register, and a
 * later return 0 would have the lifted body start from a different x87 stack than the original's. */
static int native_fp_default(void) {
    uint32_t env[7]; /* control, status, tag word, ... */
    LIFT_TX(native_x87_fnstenv)(env);
    return (_mm_getcsr() & ~0x3fu) == 0x1f80u && (env[0] & 0x3fu) == 0x3fu &&
           ((env[2] >> (2u * (((env[1] >> 11) + 7u) & 7u))) & 3u) == 3u;
}

/* ---- 0x1156a650: DXT1 strip (dxt1_strip.h) ------------------------------------------------------------ */
void live_native_1156a650(lift_ctx *c) {
    native_dxt1_plan p;
    uint8_t row3[16];
    uint32_t esp0 = c->r[LM_ESP], ctx = c->r[LM_ECX], range, ret;
    if (cap_file != INVALID_HANDLE_VALUE && c->eip == 0x1156a650u) {
        cap_1156a650(c);
    }
    if (c->eip != 0x1156a650u || !native_on()) {
        atomic_1156a650(c);
    }
    if (!native_mapped(c->pt, esp0 - 0xa8u, 0xb0u)) {
        native_count(1u);
        atomic_1156a650(c);
    }
    range = native_rd32(esp0 + 4u);
    if (!native_mapped(c->pt, ctx, 0x14u) || !native_mapped(c->pt, range, 8u) ||
        !native_dxt1_plan_make(ctx, range, &p) || !native_dxt1_check(c->pt, &p, ctx, range, esp0)) {
        native_count(1u);
        atomic_1156a650(c);
    }
    native_count(0u);
    if (native_dxt1_run(&p, row3)) {
        memcpy(c->xmm[0], row3, 16u); /* 1156a6e5 movups xmm0, the last block's fourth row */
    }
    c->r[LM_EAX] = range;   /* 1156ac84 */
    c->r[LM_EDX] = p.width; /* the last width read (1156a65d / ac66) */
    /* ECX: the context, reloaded at 1156ac58 */
    (void)lift_add32(c, esp0 - 0x98u, 0x98u); /* 1156ac9f add esp, 0x98: the flags at ret */
    ret = lift_r32(c, esp0);
    c->r[LM_ESP] = esp0 + 8u; /* 1156aca5 ret 4 */
    c->eip = ret;
    lift_leave(c);
}

/* ---- 0x1018ce70: grid cells in a circle (grid_cells.h) ----------------------------------------------- */
void live_native_1018ce70(lift_ctx *c) {
    native_cells_out o;
    uint32_t esp0 = c->r[LM_ESP], ret, i;
    if (cap_file != INVALID_HANDLE_VALUE && c->eip == 0x1018ce70u) {
        cap_1018ce70(c);
    }
    if (c->eip != 0x1018ce70u || !native_on()) {
        atomic_1018ce70(c); /* also every return into the function from the allocator or free */
    }
    if (!native_fp_default() || !native_cells(c->pt, c->r[LM_ECX], esp0, &o)) {
        native_count(3u);
        atomic_1018ce70(c);
    }
    native_count(2u);
    c->r[LM_EAX] = o.eax;
    c->r[LM_ECX] = o.ecx;
    c->r[LM_EDX] = o.edx;
    (void)lift_sub32(c, o.cmp_a, o.cmp_b); /* 1018cfa1 / d188 cmp: the flags at ret */
    for (i = 0u; i < 7u; ++i) {
        if ((o.xmm_mask >> i) & 1u) {
            memcpy(c->xmm[i], o.xmm[i], 16u);
        }
    }
    ret = lift_r32(c, esp0);
    c->r[LM_ESP] = esp0 + 0x10u; /* 1018d198 ret 0xc */
    c->eip = ret;
    lift_leave(c);
}
