/*
 * live_native.c - native stand-ins for lifted functions in the live runner (lifted.dll).
 *
 * scripts/lift/live_ops.py lists the entries in NATIVE; build_live.py points their row of the function
 * table at live_native_<entry> and still lifts each one as atomic_<entry>. A stand-in follows the lifted
 * function's protocol (port/lifted_live/live.h): it is entered at any address of the function's ranges,
 * leaves through lift_leave with ESP and EIP as the function's ret leaves them, and never returns. It hands
 * the call to atomic_<entry> when it is entered anywhere but the entry, unless LIVE_NATIVE=1, and when its
 * checks find a case it does not reproduce; it does that before it writes anything the lifted code would
 * not write the same way.
 *
 * Guest-visible state at the ret is the lifted function's: memory above the final ESP, EAX..EDI, the
 * arithmetic flags, XMM0-7, MXCSR and the x87 state. The frame below the final ESP is not written (as for
 * live_ops.INLINE_LEAFS), and no instructions are counted (as for import shims).
 */
#include "../lifted_live/live.h"

#include <intrin.h>
#include <stdlib.h>

#include "dxt1_strip.h"
#include "grid_cells.h"

LIFT_NORETURN void atomic_1156a650(lift_ctx *c);
LIFT_NORETURN void atomic_1018ce70(lift_ctx *c);

/* ---- on/off ---------------------------------------------------------------------------------------------
 * The stand-ins are off unless the environment has LIVE_NATIVE=1: every stand-in hands its calls to the
 * lifted function, so one build can be timed both ways. Off by default since 2026-11-28, when two of four
 * battle-load runs with LIVE_NATIVE=1 hung during the database load. The cause was not the stand-ins: the
 * PeekMessage shims gave Windows a host MSG for the null lpMsg of the game's message drains, so with a
 * WM_PAINT pending a drain never ended (commit 6f0559d; the hang was seen with and without the stand-ins).
 * The default stays off until the owner decides it. live_native_set switches them for a test harness. */
static volatile long native_mode = -1;

static int native_on(void) {
    long m = native_mode;
    if (m < 0) {
        const char *e = getenv("LIVE_NATIVE");
        m = e != NULL && e[0] == '1' && e[1] == '\0' ? 1 : 0;
        native_mode = m;
    }
    return (int)m;
}

int live_native_set(int on) {
    int prev = native_on();
    native_mode = on != 0;
    return prev;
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
