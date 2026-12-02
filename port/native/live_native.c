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
#include "tile_feedback.h"

LIFT_NORETURN void atomic_1156a650(lift_ctx *c);
LIFT_NORETURN void atomic_1018ce70(lift_ctx *c);
LIFT_NORETURN void atomic_1156d710(lift_ctx *c);

#define NATIVE_N 3u /* the stand-ins, in the order of live.exe's report: 0x1156a650, 0x1018ce70, 0x1156d710 */

/* ---- on/off ---------------------------------------------------------------------------------------------
 * The stand-ins are on unless live.exe is given --native 0, which hands every call to the lifted function, so
 * one build can be timed and compared both ways (the owner's decision of 2026-12-01; a command-line option, not
 * an environment variable, because live.exe hands its environment to the guest). From 2026-11-28 they were off
 * unless the environment had LIVE_NATIVE=1, after two of four battle-load runs with LIVE_NATIVE=1 hung during
 * the database load. The cause was not the stand-ins: the PeekMessage shims gave Windows a host MSG for the null
 * lpMsg of the game's message drains, so with a WM_PAINT pending a drain never ended (commit 6f0559d; the hang
 * was seen with and without the stand-ins). live_native_set switches them (live.exe's option, a test harness). */
static volatile long native_mode = 1, native_skipped;

static int native_on(void) {
    return (int)native_mode;
}

/* Stand-in k (the order of native_counts below) on: the stand-ins on and k not skipped (live.exe --native-skip). */
static int native_on_k(unsigned k) {
    return (int)native_mode && (native_skipped & (1l << k)) == 0;
}

int live_native_set(int on) {
    long prev = InterlockedExchange(&native_mode, on != 0);
    return (int)prev;
}

/* live.exe --native-skip ENTRY: that stand-in hands every call to its lifted function while the others run, so one
 * build can be timed with and without it. 0 when ENTRY is not a stand-in's. */
int live_native_skip(uint32_t entry) {
    static const uint32_t entries[NATIVE_N] = {0x1156a650u, 0x1018ce70u, 0x1156d710u};
    unsigned k;
    for (k = 0u; k < NATIVE_N; ++k) {
        if (entries[k] == entry) {
            _InterlockedOr(&native_skipped, 1l << k);
            return 1;
        }
    }
    return 0;
}

/* Calls at a stand-in's entry while the stand-ins are on: [2k] ran natively, [2k+1] handed to the lifted
 * function by a check, for k = 0 (0x1156a650), 1 (0x1018ce70) and 2 (0x1156d710, whose "entries" are its four
 * resume points, tile_feedback.h). live.exe prints them in its report. */
static volatile __int64 native_counts[2u * NATIVE_N];

static void native_count(unsigned k) {
    _InterlockedIncrement64(&native_counts[k]);
}

void live_native_counts(uint64_t out[2u * NATIVE_N]) {
    unsigned k;
    for (k = 0u; k < 2u * NATIVE_N; ++k) {
        out[k] = (uint64_t)native_counts[k];
    }
}

/* ---- capture (live.exe --native-capture FILE) -------------------------------------------------------------
 * At a stand-in's entry, with the stand-ins on or off and before either form runs, a sample of the calls is
 * written to FILE as native_cases.h records: the first CAP_FIRST calls of each function, then every CAP_EVERY-th,
 * at most CAP_CASES records of a function and CAP_BYTES bytes in all. A record holds the ranges the function's
 * core header names as read or written (dxt1_strip.h, grid_cells.h, tile_feedback.h); a call with one of them
 * unmapped, or with more than CAP_CASE_BYTES of them, is not recorded (counted as skipped). 0x1156d710's records
 * hold a read-back texture each: its calls (at its resume points) are sampled more thinly (CAP_TILES_FIRST,
 * CAP_TILES_EVERY) and its records have a budget of their own (CAP_TILES_BYTES), so that they cannot crowd out the
 * others'. The Pydna replay (388 ticks) makes 10241 calls at the resume points, and its records are about 12 MiB
 * each (the grids' cells), so a sample of the first 64 and every 8th filled the budget with the first 63 calls
 * (2026-12-01, native_admit_off): the first 4 and every 192nd spread about 57 over the whole battle.
 * Nothing guest-visible changes: the x87 state is read with fxsave, MXCSR with stmxcsr. */
#define CAP_FIRST 1024u
#define CAP_EVERY 64u
#define CAP_TILES_FIRST 4u
#define CAP_TILES_EVERY 192u
#define CAP_CASES 16384u
#define CAP_CASE_BYTES 0x1000000u      /* 16 MiB */
#define CAP_TILES_BYTES 0x30000000ull  /* 768 MiB */
#define CAP_BYTES 0x80000000ull        /* 2 GiB */

static HANDLE cap_file = INVALID_HANDLE_VALUE;
static SRWLOCK cap_lock = SRWLOCK_INIT;
static uint64_t cap_bytes, cap_fn_bytes[NATIVE_N];
static volatile __int64 cap_calls[NATIVE_N], cap_written[NATIVE_N], cap_skipped[NATIVE_N];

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

/* [k]: 0 = 0x1156a650, 1 = 0x1018ce70, 2 = 0x1156d710 (its resume points): calls at the entry, records written,
 * sampled calls not recorded. */
void live_native_capture_counts(uint64_t calls[NATIVE_N], uint64_t written[NATIVE_N], uint64_t skipped[NATIVE_N]) {
    unsigned k;
    for (k = 0u; k < NATIVE_N; ++k) {
        calls[k] = (uint64_t)cap_calls[k];
        written[k] = (uint64_t)cap_written[k];
        skipped[k] = (uint64_t)cap_skipped[k];
    }
}

typedef struct cap_case {
    native_case_range rg[512];
    native_case_ptr ptr[264]; /* 0x1156d710: six, and one for each grid of the table a texel can reach (255) */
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
    uint64_t first = idx == 2u ? CAP_TILES_FIRST : CAP_FIRST, every = idx == 2u ? CAP_TILES_EVERY : CAP_EVERY;
    return cap_file != INVALID_HANDLE_VALUE && (call < first || call % every == 0u) && (uint64_t)cap_written[idx] < CAP_CASES;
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
    ok = cap_bytes + size + data <= CAP_BYTES && (uint64_t)cap_written[idx] < CAP_CASES &&
         (idx != 2u || cap_fn_bytes[idx] + size + data <= CAP_TILES_BYTES);
    if (ok) {
        ok = WriteFile(cap_file, buf, (DWORD)(size + data), &wrote, NULL) && wrote == size + data;
        cap_bytes += wrote;
        cap_fn_bytes[idx] += wrote;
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

/* 0x1156d710 at a resume point (tile_feedback.h): the frame [S, S + 0x2c), the object +0..0x14, the grid table
 * entries a texel can reach, the cells of each such grid a texel can name (x < min(width, 0x1000), y < min(height,
 * 0x1000): 12 bits each), the texel rows the loop reads from there on, and the array's data [data, data + 4 *
 * max(capacity, count)), which a push writes and a grow copies. Pointers: ESP, ESI, the texels (EAX at 0x1156d749 /
 * 0x1156d87c; EBX and the row's address S+0x14 at 0x1156d7fd / 0x1156d93d), object+0 (the table), object+0x10 (the
 * data, when recorded) and each grid's +0 (its cells). A grid whose cells cannot be one range is not recorded. */
static void cap_1156d710(lift_ctx *c) {
    uint64_t call = (uint64_t)_InterlockedIncrement64(&cap_calls[2]) - 1u;
    uint32_t S = c->r[LM_ESP], esi = c->r[LM_ESI], at = (uint32_t)native_tiles_entry(c->eip), swap = at >= 2u;
    uint32_t grids, count, cap, size, data, reach, i, width, rows, pitch;
    cap_case k;
    if (!cap_wanted(2u, call)) {
        return;
    }
    memset(&k, 0, sizeof k);
    cap_range(&k, c->pt, S, 0x2cu, 0u);
    cap_range(&k, c->pt, esi, 0x14u, 0u);
    if (k.bad) {
        cap_write(c, 2u, call, &k);
        return;
    }
    cap_ptr(&k, NATIVE_PTR_REG, LM_ESP);
    cap_ptr(&k, NATIVE_PTR_REG, LM_ESI);
    grids = native_rd32(esi);
    count = native_rd32(esi + 4u);
    cap = native_rd32(esi + 8u);
    size = native_rd32(esi + 0xcu);
    data = native_rd32(esi + 0x10u);
    reach = count < 255u ? count : 255u;
    if (reach != 0u) {
        cap_range(&k, c->pt, grids, 16ull * reach, 0u);
        cap_ptr(&k, NATIVE_PTR_MEM, esi);
    }
    for (i = 0u; i < reach && !k.bad; ++i) {
        uint32_t e = grids + 16u * i, cells = native_rd32(e), w = native_rd32(e + 4u), h = native_rd32(e + 8u);
        uint64_t wx = w < 0x1000u ? w : 0x1000u, hy = h < 0x1000u ? h : 0x1000u, last;
        if (wx == 0u || hy == 0u) {
            continue;
        }
        last = (uint64_t)w * (hy - 1u) + (wx - 1u); /* the largest index imul/add can give */
        if (last >= 0x80000000ull) {                /* lea edx, [eax+edi*2] would wrap */
            k.bad = 1;
            break;
        }
        cap_range(&k, c->pt, cells, 2u * (last + 1u), 0u);
        cap_ptr(&k, NATIVE_PTR_MEM, e);
        if (k.n > sizeof k.rg / sizeof k.rg[0] - 8u) {
            cap_merge(&k);
        }
    }
    width = native_rd32(S + (swap ? 0x18u : 0x10u));
    if ((at & 1u) == 0u) {
        uint32_t eax = c->r[LM_EAX];
        rows = native_rd32(S + 0x28u);
        pitch = native_rd32(S + 0x1cu) << 2;
        if (eax != 0u && rows != 0u && rows <= NATIVE_TILES_ROWS_MAX && width != 0u) {
            cap_range(&k, c->pt, eax, (uint64_t)(rows - 1u) * pitch + 4ull * width, 0u);
            cap_ptr(&k, NATIVE_PTR_REG, LM_EAX);
        }
    } else {
        uint32_t rowptr = native_rd32(S + 0x14u), ebp = c->r[LM_EBP], ebx = c->r[LM_EBX];
        rows = native_rd32(S + (swap ? 0x10u : 0x18u));
        pitch = native_rd32(S + 0x1cu);
        if (ebp - 1u <= NATIVE_TILES_ROWS_MAX && rows - 1u <= NATIVE_TILES_ROWS_MAX) {
            cap_range(&k, c->pt, ebx, 4ull * (ebp - 1u), 0u);
            if (width != 0u && rows > 1u) {
                if ((uint64_t)rowptr + pitch >= 0x100000000ull) {
                    k.bad = 1;
                } else {
                    cap_range(&k, c->pt, rowptr + pitch, (uint64_t)(rows - 2u) * pitch + 4ull * width, 0u);
                }
            }
            cap_ptr(&k, NATIVE_PTR_REG, LM_EBX);
            cap_ptr(&k, NATIVE_PTR_MEM, S + 0x14u);
        }
    }
    if (data != 0u && (cap > size ? cap : size) != 0u) {
        cap_range(&k, c->pt, data, 4ull * (cap > size ? cap : size), 0u);
        cap_ptr(&k, NATIVE_PTR_MEM, esi + 0x10u);
    }
    cap_write(c, 2u, call, &k);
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
    if (c->eip != 0x1156a650u || !native_on_k(0u)) {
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
    if (c->eip != 0x1018ce70u || !native_on_k(1u)) {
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

/* ---- 0x1156d710: the read-back texels' grid counts (tile_feedback.h) ------------------------------------
 * The stand-in runs only at the function's four resume points; everywhere else, the entry included (it maps the
 * texture through 0x1156df00), it hands over to the lifted function at the same address. From a resume point it
 * runs the loop and hands over at DONE, PUSH or COUNT with the state the original has there. What the runs did,
 * for live.exe's report: [0] ended at DONE, [1] at PUSH with the array full (0x100eaf40 grows it), [2] at PUSH for
 * a slot the checks refused, [3] at COUNT; [4] texels read, [5] pushes made here. */
static volatile __int64 tiles_stats[6];

void live_native_tiles_stats(uint64_t out[6]) {
    unsigned k;
    for (k = 0u; k < 6u; ++k) {
        out[k] = (uint64_t)tiles_stats[k];
    }
}

void live_native_1156d710(lift_ctx *c) {
    native_tiles_out o;
    uint32_t i;
    int at = native_tiles_entry(c->eip);
    if (at >= 0 && cap_file != INVALID_HANDLE_VALUE) {
        cap_1156d710(c);
    }
    if (at < 0 || !native_on_k(2u)) {
        atomic_1156d710(c);
    }
    if (!native_tiles_run(c->pt, c->eip, c->r, &o)) {
        native_count(5u);
        atomic_1156d710(c);
    }
    native_count(4u);
    if (o.eip == NATIVE_TILES_DONE_A || o.eip == NATIVE_TILES_DONE_B) {
        i = 0u;
    } else if (o.eip == NATIVE_TILES_PUSH_A || o.eip == NATIVE_TILES_PUSH_B) {
        i = native_rd32(c->r[LM_ESI] + 0xcu) >= native_rd32(c->r[LM_ESI] + 8u) ? 1u : 2u;
    } else {
        i = 3u;
    }
    _InterlockedIncrement64(&tiles_stats[i]);
    _InterlockedExchangeAdd64(&tiles_stats[4], (__int64)o.texels);
    _InterlockedExchangeAdd64(&tiles_stats[5], (__int64)o.pushes);
    for (i = 0u; i < 8u; ++i) {
        c->r[i] = o.r[i]; /* ESP and ESI are unchanged */
    }
    if (o.fl_add) {
        (void)lift_add32(c, o.fl_a, o.fl_b); /* 0x1156d7d3 add edi, edx */
    } else {
        (void)lift_sub32(c, o.fl_a, o.fl_b); /* 0x1156d816 sub edx, 1 / 0x1156d7e7 cmp eax, 1 */
    }
    c->eip = o.eip;
    atomic_1156d710(c);
}
