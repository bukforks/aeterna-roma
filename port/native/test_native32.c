/*
 * test_native32.c - differential test of the native cores in port/native/ against the original bytes.
 *
 * A 32-bit process maps the original code of 0x1156a650 (dxt1_strip.h) and 0x1018ce70 (grid_cells.h) at their
 * own addresses, copied from the flat image (guest address A at file offset A - 0x10000000), runs it on
 * randomised structured inputs, then runs the native core on the same memory at the same addresses and
 * compares every guest-visible effect that the stand-ins in live_native.c reproduce:
 *   memory: every byte of the case's buffers and the bytes between and around them, the image page
 *           0x1173e000, and the stack above the final ESP;
 *   EAX..EDI, ESP, CF PF AF ZF SF OF, XMM0-7, MXCSR (sticky flags included), x87 FCW FSW tag word ST0-7.
 * The native side's registers, flags and XMM registers are derived the way live_native.c derives them.
 * Not compared, as in live_native.c: the dead frame below the final ESP, and guest instruction counts.
 *
 *   build (x86): cl /nologo /W4 /O2 /TC /I<port/native> test_native32.c /link /LARGEADDRESSAWARE
 *   run:         test_native32.exe <image.bin> [iterations per function, default 20000]
 *                test_native32.exe <image.bin> cases <file>    the calls live.exe --native-capture recorded (below)
 * One summary line per function; up to 10 detailed mismatch reports; exit status 0 only without mismatches.
 */
#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS
#endif
#if !defined(_M_IX86)
#error "test_native32.c runs 32-bit guest code: build it with the x86 compiler"
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "dxt1_strip.h"
#include "grid_cells.h"
#include "native_cases.h"
#include "tile_feedback.h"

/* grid_cells.h declares this and leaves the x87 instructions to the includer (live_native.c: byte thunks). */
static int32_t native_x87_round2(const uint32_t *v, const uint32_t *m) {
    int32_t r;
    __asm {
        mov eax, v
        mov edx, m
        fld dword ptr [eax]
        fadd st(0), st(0)
        fadd dword ptr [edx]
        fistp dword ptr [r]
    }
    return r;
}

#define IMAGE_BASE 0x10000000u
#define DXT_ENTRY 0x1156a650u
#define DXT_END 0x1156aca8u   /* one past `ret 4` at 0x1156aca5 */
#define CELLS_ENTRY 0x1018ce70u
#define CELLS_END 0x1018d19bu /* one past `ret 0xc` at 0x1018d198 */
#define DXT_NINSN 521u        /* instructions in 0x1156a650..0x1156aca5 (linear disassembly) */
#define CELLS_NINSN 240u      /* instructions in 0x1018ce70..0x1018d198 */
#define ALLOC_ENTRY 0x100fcc80u
#define FREE_ENTRY 0x100fcc50u
#define TABLE_PAGE 0x1173e000u
#define TABLE_ADDR 0x1173e300u
#define GUARD 32u
#define FLAGS_MASK 0x8d5u /* CF PF AF ZF SF OF */

/* ---- small helpers ---------------------------------------------------------------------------------------- */
static uint32_t g_rng = 0x2545f491u;
static uint32_t rnd(void) { /* xorshift32, fixed seed */
    uint32_t x = g_rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    g_rng = x;
    return x;
}
static uint32_t rn(uint32_t n) { return n != 0u ? rnd() % n : 0u; }
static float frand(void) { return (float)(rnd() >> 8) * (1.0f / 16777216.0f); }
static float fbits(uint32_t b) { float f; memcpy(&f, &b, 4u); return f; }
static uint32_t bitsf(float f) { uint32_t b; memcpy(&b, &f, 4u); return b; }
static uint32_t nan_bits(void) { return (0x7f800001u + rn(0x7fffffu)) | (rn(2) << 31); }

static void fatal(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    fputs("test_native32: ", stderr);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    exit(2);
}

static int ovl(uint32_t a, uint64_t alen, uint32_t b, uint64_t blen) { /* [a,a+alen) and [b,b+blen) share a byte */
    return alen != 0u && blen != 0u && (uint64_t)a < (uint64_t)b + blen && (uint64_t)b < (uint64_t)a + alen;
}

static uint32_t parity_flag(uint32_t r) { /* PF: even number of set bits in the low byte */
    r &= 0xffu;
    r ^= r >> 4;
    r ^= r >> 2;
    r ^= r >> 1;
    return (r & 1u) != 0u ? 0u : 4u;
}
static uint32_t add_flags(uint32_t a, uint32_t b) {
    uint32_t r = a + b;
    return (r < a ? 1u : 0u) | parity_flag(r) | ((a ^ b ^ r) & 0x10u) | (r == 0u ? 0x40u : 0u) |
           ((r >> 24) & 0x80u) | ((((a ^ r) & (b ^ r)) >> 20) & 0x800u);
}
static uint32_t sub_flags(uint32_t a, uint32_t b) {
    uint32_t r = a - b;
    return (a < b ? 1u : 0u) | parity_flag(r) | ((a ^ b ^ r) & 0x10u) | (r == 0u ? 0x40u : 0u) |
           ((r >> 24) & 0x80u) | ((((a ^ b) & (a ^ r)) >> 20) & 0x800u);
}

/* ---- mismatch reports --------------------------------------------------------------------------------- */
static char g_rep[8192];
static size_t g_rep_len;
static int g_details;

static void rep(const char *fmt, ...) {
    va_list ap;
    int n;
    if (g_rep_len + 1u >= sizeof g_rep) {
        return;
    }
    va_start(ap, fmt);
    n = vsnprintf(g_rep + g_rep_len, sizeof g_rep - g_rep_len, fmt, ap);
    va_end(ap);
    if (n > 0) {
        g_rep_len += (size_t)n < sizeof g_rep - g_rep_len ? (size_t)n : sizeof g_rep - g_rep_len - 1u;
    }
}
static void rep_clear(void) {
    g_rep_len = 0u;
    g_rep[0] = '\0';
}
static void rep_print(const char *head) {
    if (g_details < 10) {
        printf("mismatch %d: %s\n%s", g_details + 1, head, g_rep);
        ++g_details;
    }
    rep_clear();
}
static int cmp_u32(const char *what, uint32_t orig, uint32_t nat) {
    if (orig == nat) {
        return 0;
    }
    rep("  %s: original 0x%08x, native 0x%08x\n", what, orig, nat);
    return 1;
}
static int cmp_bytes(const char *what, uint32_t addr, const uint8_t *orig, const uint8_t *nat, uint32_t len) {
    uint32_t i, n = 0u, first = 0u;
    for (i = 0u; i < len; ++i) {
        if (orig[i] != nat[i]) {
            if (n == 0u) {
                first = i;
            }
            ++n;
        }
    }
    if (n != 0u) {
        rep("  %s: %u bytes differ, first at 0x%08x: original %02x, native %02x\n", what, n, addr + first,
            orig[first], nat[first]);
    }
    return n != 0u;
}

/* ---- the CPU state around a call ---------------------------------------------------------------------
 * call_guest runs the original: FP state from fp_setup, registers from g_in, ESP = g_esp0 at entry with the
 * return address that `call` pushes at [g_esp0]; afterwards it stores the registers, EFLAGS and (fp_capture)
 * XMM0-7, MXCSR and an fxsave image. The native side brackets the core with fp_setup / fp_capture. */
static uint32_t g_target, g_esp0, g_host_esp;
static uint32_t g_in[8]; /* eax ecx edx ebx (esp) ebp esi edi */
static uint32_t g_out[8];
static uint32_t g_out_fl;
static __declspec(align(16)) uint8_t g_xmm_in[128];
static __declspec(align(16)) uint8_t g_xmm_out[128];
static __declspec(align(16)) uint8_t g_fx_out[512];
static __declspec(align(16)) uint64_t g_x87_vals[8];
static uint32_t g_x87_npop, g_mx_in, g_mx_out, g_mx_default = 0x1f80u;
static uint16_t g_fcw_in, g_fcw_default = 0x027fu;

/* Instruction coverage of the original: on sampled cases an extra, uncompared run single-steps it (TF) and
 * marks every EIP inside the function; stepping stops when EIP reaches the return address. */
static volatile uint32_t g_step_on, g_step_ret, g_step_lo, g_step_hi;
static uint8_t *g_cov;
static uint8_t g_cov_dxt[0x1156aca8u - 0x1156a650u], g_cov_cells[0x1018d19bu - 0x1018ce70u];

static LONG CALLBACK step_veh(EXCEPTION_POINTERS *ep) {
    uint32_t eip;
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_SINGLE_STEP || !g_step_on) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    eip = (uint32_t)ep->ContextRecord->Eip;
    if (g_step_ret == 0u) {
        g_step_ret = *(const uint32_t *)(uintptr_t)ep->ContextRecord->Esp; /* first trap: at the entry */
    }
    if (eip == g_step_ret) {
        ep->ContextRecord->EFlags &= ~0x100ul;
        g_step_on = 0u;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (eip - g_step_lo < g_step_hi - g_step_lo) {
        g_cov[eip - g_step_lo] = 1u;
    }
    ep->ContextRecord->EFlags |= 0x100ul;
    return EXCEPTION_CONTINUE_EXECUTION;
}
static uint32_t cov_count(const uint8_t *cov, uint32_t len) {
    uint32_t i, n = 0u;
    for (i = 0u; i < len; ++i) {
        n += cov[i];
    }
    return n;
}

/* A recorded call (cases mode): fp_setup loads its x87 state, MXCSR and XMM0-7 with one fxrstor of g_fx_in. */
static uint32_t g_fx_mode;
static __declspec(align(16)) uint8_t g_fx_in[512];

/* fninit, ST7..ST0 <- g_x87_vals (so every physical register holds a known value), pop g_x87_npop of them,
 * FCW under test, fnclex, MXCSR, XMM0-7. Clobbers EAX and EFLAGS. */
static __declspec(naked) void fp_setup(void) {
    __asm {
        cmp g_fx_mode, 0
        je random_case
        fxrstor g_fx_in
        ret
    random_case:
        fninit
        fld qword ptr [g_x87_vals]
        fld qword ptr [g_x87_vals+8]
        fld qword ptr [g_x87_vals+16]
        fld qword ptr [g_x87_vals+24]
        fld qword ptr [g_x87_vals+32]
        fld qword ptr [g_x87_vals+40]
        fld qword ptr [g_x87_vals+48]
        fld qword ptr [g_x87_vals+56]
        mov eax, g_x87_npop
    pop_more:
        test eax, eax
        jz popped
        fstp st(0)
        dec eax
        jmp pop_more
    popped:
        fldcw g_fcw_in
        fnclex
        ldmxcsr g_mx_in
        movups xmm0, xmmword ptr [g_xmm_in]
        movups xmm1, xmmword ptr [g_xmm_in+16]
        movups xmm2, xmmword ptr [g_xmm_in+32]
        movups xmm3, xmmword ptr [g_xmm_in+48]
        movups xmm4, xmmword ptr [g_xmm_in+64]
        movups xmm5, xmmword ptr [g_xmm_in+80]
        movups xmm6, xmmword ptr [g_xmm_in+96]
        movups xmm7, xmmword ptr [g_xmm_in+112]
        ret
    }
}

/* MXCSR, XMM0-7, fxsave; then the harness's own FP defaults again. Clobbers EAX. */
static __declspec(naked) void fp_capture(void) {
    __asm {
        stmxcsr g_mx_out
        movups xmmword ptr [g_xmm_out], xmm0
        movups xmmword ptr [g_xmm_out+16], xmm1
        movups xmmword ptr [g_xmm_out+32], xmm2
        movups xmmword ptr [g_xmm_out+48], xmm3
        movups xmmword ptr [g_xmm_out+64], xmm4
        movups xmmword ptr [g_xmm_out+80], xmm5
        movups xmmword ptr [g_xmm_out+96], xmm6
        movups xmmword ptr [g_xmm_out+112], xmm7
        lea eax, g_fx_out
        fxsave [eax]
        fninit
        fldcw g_fcw_default
        ldmxcsr g_mx_default
        ret
    }
}

static __declspec(naked) void fp_reset(void) {
    __asm {
        fninit
        fldcw g_fcw_default
        ldmxcsr g_mx_default
        ret
    }
}

static __declspec(naked) void call_guest(void) {
    __asm {
        pushad
        pushfd
        cld
        call fp_setup
        mov g_host_esp, esp
        mov esp, g_esp0
        add esp, 4
        mov eax, dword ptr [g_in]
        mov ecx, dword ptr [g_in+4]
        mov edx, dword ptr [g_in+8]
        mov ebx, dword ptr [g_in+12]
        mov ebp, dword ptr [g_in+20]
        mov esi, dword ptr [g_in+24]
        mov edi, dword ptr [g_in+28]
        cmp g_step_on, 0
        je no_trap
        pushfd
        or dword ptr [esp], 0x100 ; TF: the first trap comes after the call, at the entry
        popfd
    no_trap:
        call dword ptr [g_target]
        mov dword ptr [g_out+16], esp
        mov dword ptr [g_out], eax
        mov dword ptr [g_out+4], ecx
        mov dword ptr [g_out+8], edx
        mov dword ptr [g_out+12], ebx
        mov dword ptr [g_out+20], ebp
        mov dword ptr [g_out+24], esi
        mov dword ptr [g_out+28], edi
        pushfd
        pop dword ptr [g_out_fl]
        mov esp, g_host_esp
        call fp_capture
        popfd
        popad
        ret
    }
}

static DWORD g_exc_code;
static uint32_t g_exc_eip, g_exc_addr;

static int orig_filter(EXCEPTION_POINTERS *ep) {
    g_exc_code = ep->ExceptionRecord->ExceptionCode;
    g_exc_eip = (uint32_t)ep->ContextRecord->Eip;
    g_exc_addr = ep->ExceptionRecord->NumberParameters >= 2u ? (uint32_t)ep->ExceptionRecord->ExceptionInformation[1] : 0u;
    return EXCEPTION_EXECUTE_HANDLER;
}

/* Runs the original once; 0 when it raised (the guest stack lies inside this thread's stack, so SEH works). */
static __declspec(noinline) int run_orig(void) {
    int ok = 1;
    __try {
        call_guest();
    } __except (orig_filter(GetExceptionInformation())) {
        ok = 0;
    }
    if (!ok) {
        fp_reset();
    }
    return ok;
}

static void run_orig_stepped(uint32_t lo, uint32_t hi, uint8_t *cov) {
    g_step_lo = lo;
    g_step_hi = hi;
    g_cov = cov;
    g_step_ret = 0u;
    g_step_on = 1u;
    (void)run_orig();
    g_step_on = 0u;
}

typedef struct cpu_state {
    uint32_t r[8]; /* eax ecx edx ebx esp ebp esi edi */
    uint32_t fl;
    uint8_t xmm[8][16];
    uint32_t mxcsr;
    uint8_t fx[512];
} cpu_state;

static void save_state(cpu_state *s) {
    memcpy(s->r, g_out, sizeof s->r);
    s->fl = g_out_fl;
    memcpy(s->xmm, g_xmm_out, sizeof s->xmm);
    s->mxcsr = g_mx_out;
    memcpy(s->fx, g_fx_out, sizeof s->fx);
}

/* x87 part of two fxsave images: FCW, FSW (TOP included), abridged tag word, ST0-7. FOP/FIP/FDP hold
 * instruction and data addresses of the harness or the core and are not guest state. */
static int cmp_fp(const cpu_state *o, const cpu_state *n) {
    int bad = 0, i;
    char what[32];
    bad |= cmp_u32("MXCSR", o->mxcsr, n->mxcsr);
    bad |= cmp_u32("x87 FCW", (uint32_t)o->fx[0] | (uint32_t)o->fx[1] << 8, (uint32_t)n->fx[0] | (uint32_t)n->fx[1] << 8);
    bad |= cmp_u32("x87 FSW", (uint32_t)o->fx[2] | (uint32_t)o->fx[3] << 8, (uint32_t)n->fx[2] | (uint32_t)n->fx[3] << 8);
    bad |= cmp_u32("x87 tag (abridged)", o->fx[4], n->fx[4]);
    for (i = 0; i < 8; ++i) {
        sprintf(what, "x87 ST%d", i);
        bad |= cmp_bytes(what, 0u, o->fx + 32 + 16 * i, n->fx + 32 + 16 * i, 10u);
    }
    return bad;
}

static int cmp_xmm(int i, const uint8_t orig[16], const uint8_t want[16]) {
    uint32_t a[4], b[4];
    if (memcmp(orig, want, 16u) == 0) {
        return 0;
    }
    memcpy(a, orig, 16u);
    memcpy(b, want, 16u);
    rep("  XMM%d: original %08x %08x %08x %08x, native %08x %08x %08x %08x (lanes 3..0)\n", i, a[3], a[2], a[1], a[0],
        b[3], b[2], b[1], b[0]);
    return 1;
}

/* x87 stack depth at entry: mostly 0..3, sometimes nearly or completely full (8: the first fld overflows). */
static uint32_t pick_depth(void) {
    uint32_t r = rn(100);
    return r < 85u ? rn(4) : r < 90u ? 4u + rn(3) : r < 95u ? 7u : 8u;
}

/* Per-case FP state: random XMM0-7 (all lanes), random finite x87 values, stack depth, FCW, MXCSR. */
static void fp_case_setup(uint16_t fcw, uint32_t depth) {
    uint32_t i;
    for (i = 0u; i < 128u; i += 4u) {
        uint32_t v = rnd();
        memcpy(g_xmm_in + i, &v, 4u);
    }
    for (i = 0u; i < 8u; ++i) {
        uint64_t m = ((uint64_t)rnd() << 32 | rnd()) & 0x800fffffffffffffull;
        g_x87_vals[i] = m | (uint64_t)(0x3ffu - 40u + rn(80)) << 52;
    }
    g_x87_npop = 8u - depth;
    g_fcw_in = fcw;
    g_mx_in = rn(10) == 0u ? 0x1f80u | rn(64) : 0x1f80u;
}

/* ---- guest stack: inside this thread's stack, below every harness frame ------------------------------- */
#define STK_LO 0x100u /* pattern bytes below esp0 */
#define STK_HI 0x40u  /* pattern bytes from esp0 up */
static uint32_t g_stack_top;
static uint8_t g_stk_pat[STK_LO + STK_HI], g_stk_ready[STK_LO + STK_HI];

static __declspec(noinline) uint32_t commit_stack(void) {
    volatile uint8_t buf[0x60000]; /* __chkstk commits every page of it */
    uint32_t a;
    buf[0] = 1u;
    buf[sizeof buf - 1u] = 1u;
    a = (uint32_t)(uintptr_t)buf;
    return (a + 0x20000u) & ~0xfu;
}

static void stack_prep(uint32_t esp0, const uint32_t *args, uint32_t nargs) {
    uint32_t i;
    memcpy(NATIVE_GP(esp0 - STK_LO), g_stk_pat, sizeof g_stk_pat);
    native_wr32(esp0, 0xdeadc0deu); /* the original's `call` overwrites it with the return address */
    for (i = 0u; i < nargs; ++i) {
        native_wr32(esp0 + 4u + 4u * i, args[i]);
    }
}
static void stack_pattern(void) {
    uint32_t i;
    for (i = 0u; i < sizeof g_stk_pat; ++i) {
        g_stk_pat[i] = (uint8_t)rnd();
    }
}
/* The stack from `from` (above the final ESP) up to esp0 + STK_HI is as stack_prep left it. */
static int stack_above_same(uint32_t esp0, uint32_t from) {
    return memcmp(NATIVE_GP(from), g_stk_ready + (from - (esp0 - STK_LO)), esp0 + STK_HI - from) == 0;
}

/* ---- case memory ---------------------------------------------------------------------------------------
 * Each case lays its buffers out in one arena with random gaps; every byte of the used part is compared. */
#define ARENA_SIZE 0x200000u
#define HEAP_SIZE 0x400000u
static uint8_t *g_arena, *g_snap, *g_res;
static uint32_t g_ar, g_ar_used;
static uint8_t g_table_pristine[4096], g_img_snap[4096], g_img_res[4096];

static void ar_reset(void) { g_ar_used = 0u; }
static uint32_t ar_take(uint32_t size) {
    uint32_t gap = rn(24), a, i;
    if (size > ARENA_SIZE || g_ar_used + gap + size > ARENA_SIZE) {
        fatal("case arena full (%u + %u + %u)", g_ar_used, gap, size);
    }
    for (i = g_ar_used; i < g_ar_used + gap + size; i += 4u) {
        uint32_t v = rnd();
        memcpy(g_arena + i, &v, 4u); /* the arena has slack past ARENA_SIZE for this */
    }
    a = g_ar + g_ar_used + gap;
    g_ar_used += gap + size;
    return a;
}

/* ---- 0x100fcc80 / 0x100fcc50: `push target; ret` stubs into these cdecl functions -------------------- */
static uint8_t *g_heap;
static uint32_t g_heap_used, g_alloc_n, g_free_n, g_alloc_size[4], g_alloc_heap[4], g_free_ptr[4];

static void heap_reset(void) {
    g_heap_used = 0u;
    g_alloc_n = 0u;
    g_free_n = 0u;
}
static uint32_t __cdecl h_alloc(uint32_t size, uint32_t heap) {
    uint32_t p;
    if (g_alloc_n < 4u) {
        g_alloc_size[g_alloc_n] = size;
        g_alloc_heap[g_alloc_n] = heap;
    }
    ++g_alloc_n;
    if (size > HEAP_SIZE / 2u || g_heap_used + size + 64u > HEAP_SIZE / 2u) {
        return 0u; /* the original then faults on its store through it; SEH ends the run */
    }
    p = (uint32_t)(uintptr_t)g_heap + g_heap_used;
    g_heap_used += ((size + 15u) & ~15u) + 64u;
    return p;
}
static void __cdecl h_free(uint32_t ptr) {
    if (g_free_n < 4u) {
        g_free_ptr[g_free_n] = ptr;
    }
    ++g_free_n;
}

/* ---- mapping the original ------------------------------------------------------------------------------ */
static void map_fixed(uint32_t lo, uint32_t hi, const char *what) {
    uint32_t base = lo & ~0xffffu, end = (hi + 0xfffu) & ~0xfffu, a;
    void *p;
    for (a = base; a < end; a += 0x1000u) {
        MEMORY_BASIC_INFORMATION mbi;
        if (VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) == 0u) {
            fatal("%s: VirtualQuery(0x%08x) failed (%lu)", what, a, (unsigned long)GetLastError());
        }
        if (mbi.State != MEM_FREE) {
            fatal("%s: guest page 0x%08x is in use in this process (state 0x%lx)", what, a, (unsigned long)mbi.State);
        }
    }
    p = VirtualAlloc((void *)(uintptr_t)base, end - base, MEM_RESERVE | MEM_COMMIT, PAGE_EXECUTE_READWRITE);
    if (p != (void *)(uintptr_t)base) {
        fatal("%s: VirtualAlloc(0x%08x, 0x%x) returned %p (%lu)", what, base, end - base, p, (unsigned long)GetLastError());
    }
    memset(p, 0xcc, end - base); /* int3 around the copied bytes */
}
static void read_image(FILE *f, uint32_t addr, uint32_t len) {
    if (fseek(f, (long)(addr - IMAGE_BASE), SEEK_SET) != 0 || fread(NATIVE_GP(addr), 1u, len, f) != len) {
        fatal("cannot read 0x%x bytes at guest 0x%08x from the image", len, addr);
    }
}
static void expect_bytes(uint32_t addr, const uint8_t *want, uint32_t len) {
    if (memcmp(NATIVE_GP(addr), want, len) != 0) {
        fatal("the image bytes at 0x%08x are not the expected ones; wrong image.bin?", addr);
    }
}
static void put_stub(uint32_t at, uint32_t target) {
    uint8_t *p = NATIVE_GP(at);
    p[0] = 0x68u; /* push imm32 */
    memcpy(p + 1, &target, 4u);
    p[5] = 0xc3u; /* ret */
}

/* ==== 0x1156a650: DXT1 strip ============================================================================ */
enum { DX_NORMAL, DX_OVERLAP, DX_EMPTY_HUGE, DX_DST_CTX, DX_DST_RANGE, DX_SRC_FRAME, DX_DST_FRAME, DX_PLAN_END, DX_PLAN_WIDTH };
static const char *const k_dx_cat[] = {"normal", "src/dst overlap", "begin>=end, huge", "dst over ctx",
                                       "dst over range", "src rows in frame", "dst in frame", "end > 0xfffffffc",
                                       "width > 0xfffffffc"};
static const uint16_t k_fcw[5] = {0x027fu, 0x007fu, 0x037fu, 0x0e7fu, 0x067fu};

typedef struct dxt_stats {
    int cases, mismatches, compared, with_blocks, overlap, zero_width, empty, odd_width, odd_begin, odd_rows,
        neg_pitch, short_pitch, deleg_plan, deleg_check, deleg_unexpected, stepped;
    unsigned long long blocks, transparent_blocks, opaque_idx3;
} dxt_stats;

/* Pixel classes: 0 uniform, 1 two colours, 2 gradient, 3 0x00/0xff extremes, 4 random, 5 mostly transparent,
 * 6 small palette (ties). Pixels are 4 bytes (b0, b1, b2, a). */
static void fill_pixels(uint32_t addr, uint32_t len, uint32_t cls) {
    static const uint8_t pal[8] = {0u, 1u, 2u, 3u, 85u, 170u, 254u, 255u};
    uint8_t *p = NATIVE_GP(addr);
    uint32_t c0 = rnd(), c1 = rnd(), step = 1u + rn(17), i;
    if (cls == 0u && rn(4) == 0u) {
        c0 = rn(2) ? 0xff000000u : rnd() & 0x00ffffffu; /* opaque black, or all transparent */
    }
    for (i = 0u; i + 4u <= len; i += 4u) {
        uint32_t px = i >> 2, v, g;
        switch (cls) {
        case 0u: v = c0; break;
        case 1u: v = rn(2) ? c1 : c0; break;
        case 2u:
            g = px * step;
            v = (g & 0xffu) | (g * 3u & 0xffu) << 8 | (g >> 2 & 0xffu) << 16 | 0xff000000u;
            break;
        case 3u:
            v = (rn(2) ? 0xffu : 0u) | (rn(2) ? 0xff00u : 0u) | (rn(2) ? 0xff0000u : 0u) |
                (rn(2) ? 0xff000000u : 0x01000000u * rn(2));
            break;
        case 4u: v = rnd(); break;
        case 5u:
            v = rnd();
            if (rn(10) < 7u) {
                v &= 0x00ffffffu;
            }
            break;
        default:
            v = (uint32_t)pal[rn(8)] | (uint32_t)pal[rn(8)] << 8 | (uint32_t)pal[rn(8)] << 16 | (1u + rn(255)) << 24;
            break;
        }
        if (cls >= 1u && cls <= 4u && rn(12) == 0u) {
            v &= 0x00ffffffu;
        }
        memcpy(p + i, &v, 4u);
    }
    for (; i < len; ++i) {
        p[i] = (uint8_t)rnd();
    }
}

/* The core as live_native_1156a650 calls it: 0 plan_make refused, 1 check refused, 2 ran, -1 it raised. */
static __declspec(noinline) int run_native_dxt(uint32_t ctx, uint32_t range, uint32_t esp0, native_dxt1_plan *p,
                                               uint8_t row3[16], int *ran) {
    int st = 2;
    __try {
        fp_setup();
        if (!native_dxt1_plan_make(ctx, range, p)) {
            st = 0;
        } else if (!native_dxt1_check(NULL, p, ctx, range, esp0)) {
            st = 1;
        } else {
            *ran = native_dxt1_run(p, row3);
        }
        fp_capture();
    } __except (orig_filter(GetExceptionInformation())) {
        st = -1;
        fp_reset();
    }
    return st;
}

/* Block statistics from the source as it was before the call and the native output (non-overlap cases). */
static void dxt_block_stats(const native_dxt1_plan *p, dxt_stats *st) {
    uint32_t s, b, i, n = 0u;
    for (s = 0u; s < p->strips; ++s) {
        for (b = 0u; b < p->blocks; ++b, ++n) {
            uint32_t sp = p->pitch * (p->begin + 4u * s) + p->src + 16u * b, bits = native_rd32(p->dst + 8u * n + 4u);
            uint32_t opaque = 0u;
            for (i = 0u; i < 16u; ++i) {
                if (g_snap[sp + (i >> 2) * p->pitch + 4u * (i & 3u) + 3u - g_ar] != 0u) {
                    ++opaque;
                    if ((bits >> (2u * i) & 3u) == 3u) {
                        ++st->opaque_idx3;
                    }
                }
            }
            if (opaque == 0u) {
                ++st->transparent_blocks;
            }
            ++st->blocks;
        }
    }
}

static void dxt_case(int it, dxt_stats *st) {
    uint32_t r = rn(1000), cat, width, begin, end, pitch, blocks, strips, row_len, wlen, dst_off;
    uint32_t esp0 = g_stack_top - 4u * rn(4), src, src_region = 0u, src_size, dst_w, ctx, range, cls = rn(7);
    int64_t lo = 0, hi = 16;
    native_dxt1_plan p;
    uint8_t row3[16], want[16];
    int ok, nst, ran = 0, bad = 0, stk_orig, stk_nat, i;
    cpu_state so, sn;
    char head[512];

    cat = r < 800u ? DX_NORMAL : r < 880u ? DX_OVERLAP : r < 900u ? DX_EMPTY_HUGE : r < 920u ? DX_DST_CTX
        : r < 940u ? DX_DST_RANGE : r < 960u ? DX_SRC_FRAME : r < 980u ? DX_DST_FRAME : r < 990u ? DX_PLAN_END
        : DX_PLAN_WIDTH;
    r = rn(100);
    width = r < 5u ? 0u : r < 40u ? 4u * rn(17) : rn(65);
    begin = rn(2) ? 4u * rn(11) : rn(41);
    end = rn(10) == 0u ? rn(begin + 1u) : begin + 1u + rn(64);
    if (cat >= DX_DST_CTX && cat <= DX_DST_FRAME) {
        if (width == 0u) {
            width = 1u + rn(64);
        }
        if (end <= begin) {
            end = begin + 1u + rn(64);
        }
    } else if (cat == DX_EMPTY_HUGE) {
        begin = 0xffffffffu - rn(16);
        end = rn(2) ? begin - rn(1000) : rn(64);
        width = rn(2) ? rnd() : rn(65);
    } else if (cat == DX_PLAN_END) {
        end = 0xfffffffdu + rn(3);
    } else if (cat == DX_PLAN_WIDTH) {
        width = 0xfffffffdu + rn(3);
        if (end <= begin) {
            end = begin + 1u;
        }
    }
    strips = begin < end && cat != DX_PLAN_END ? (end - begin + 3u) / 4u : 0u;
    blocks = width <= 64u ? (width + 3u) / 4u : 0u;
    row_len = 16u * blocks;
    r = rn(20);
    if (r == 0u) {
        pitch = row_len;
    } else if (r < 10u) {
        pitch = row_len + 4u * rn(5);
    } else if (r < 14u) {
        pitch = row_len + rn(64);
    } else if (r == 14u) {
        pitch = 4u * rn(4); /* rows overlap */
    } else if (r < 17u) {
        pitch = 0u - (row_len + 4u * rn(8)); /* bottom-up */
    } else if (r == 17u) {
        pitch = 0u;
    } else {
        pitch = row_len + 16u * rn(4);
    }
    if (strips != 0u && blocks != 0u) {
        int64_t a = (int64_t)(int32_t)pitch * begin, b = (int64_t)(int32_t)pitch * (begin + 4u * strips - 1u);
        lo = a < b ? a : b;
        hi = (a < b ? b : a) + row_len;
    }
    wlen = 8u * blocks * strips;
    dst_off = (begin * width) >> 1;

    ar_reset();
    ctx = ar_take(0x18u);
    range = ar_take(0xcu);
    if (cat == DX_SRC_FRAME) {
        src = esp0 - 0xa8u + rn(0xa8u) - (uint32_t)lo; /* the first row read starts in the frame */
    } else {
        src_size = (uint32_t)(hi - lo) + 2u * GUARD + (cat == DX_OVERLAP ? wlen + GUARD : 0u);
        src_region = ar_take(src_size);
        fill_pixels(src_region, src_size, cls);
        src = src_region + GUARD - (uint32_t)lo;
    }
    if (cat == DX_OVERLAP) {
        dst_w = src_region + GUARD + rn((uint32_t)(hi - lo) + 1u);
    } else if (cat == DX_DST_FRAME) {
        dst_w = esp0 - 0xa8u + rn(0xb0u);
    } else {
        dst_w = ar_take(wlen + 2u * GUARD) + GUARD;
    }
    if (cat == DX_DST_CTX) {
        ctx = dst_w + rn(wlen);
    } else if (cat == DX_DST_RANGE) {
        range = dst_w + rn(wlen);
    }
    (void)ar_take(GUARD);
    native_wr32(ctx, src);
    native_wr32(ctx + 4u, dst_w - dst_off);
    native_wr32(ctx + 8u, width);
    native_wr32(ctx + 0xcu, rnd());
    native_wr32(ctx + 0x10u, pitch);
    native_wr32(range, begin);
    native_wr32(range + 4u, end);
    native_wr32(range + 8u, 4u);
    sprintf(head, "0x1156a650 iteration %d (%s): width=%u begin=%u end=%u pitch=0x%08x class=%u src=0x%08x "
                  "dst=0x%08x ctx=0x%08x range=0x%08x esp0=0x%08x",
            it, k_dx_cat[cat], width, begin, end, pitch, cls, src, dst_w - dst_off, ctx, range, esp0);
    ++st->cases;

    if (cat >= DX_DST_CTX) { /* must be handed to the lifted code; the original is not run */
        int pm = native_dxt1_plan_make(ctx, range, &p), ck = pm ? native_dxt1_check(NULL, &p, ctx, range, esp0) : 0;
        int want_pm = cat < DX_PLAN_END;
        if (pm != want_pm || ck != 0) {
            rep("  plan_make %d, check %d; expected plan_make %d and no accepted plan\n", pm, ck, want_pm);
            ++st->mismatches;
            rep_print(head);
        } else if (pm == 0) {
            ++st->deleg_plan;
        } else {
            ++st->deleg_check;
        }
        return;
    }

    fp_case_setup(k_fcw[rn(5)], pick_depth());
    g_in[0] = rnd();
    g_in[1] = ctx;
    g_in[2] = rnd();
    g_in[3] = rnd();
    g_in[4] = 0u;
    g_in[5] = rnd();
    g_in[6] = rnd();
    g_in[7] = rnd();
    g_target = DXT_ENTRY;
    g_esp0 = esp0;
    stack_pattern();
    memcpy(g_snap, g_arena, g_ar_used);
    stack_prep(esp0, &range, 1u);
    memcpy(g_stk_ready, NATIVE_GP(esp0 - STK_LO), sizeof g_stk_ready);
    ok = run_orig();
    save_state(&so);
    stk_orig = stack_above_same(esp0, esp0 + 8u);
    memcpy(g_res, g_arena, g_ar_used);

    memcpy(g_arena, g_snap, g_ar_used);
    stack_prep(esp0, &range, 1u);
    nst = run_native_dxt(ctx, range, esp0, &p, row3, &ran);
    save_state(&sn);
    stk_nat = stack_above_same(esp0, esp0 + 8u);

    if (nst < 0) {
        rep("  the core raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip,
            g_exc_addr);
        ++st->mismatches;
        rep_print(head);
        return;
    }
    if (nst != 2) { /* accepted inputs the core hands back: allowed, counted */
        ++st->deleg_unexpected;
        if (nst == 0) {
            ++st->deleg_plan;
        } else {
            ++st->deleg_check;
        }
        if (memcmp(g_arena, g_snap, g_ar_used) != 0) {
            rep("  the core wrote memory before handing the call back\n");
            ++st->mismatches;
            rep_print(head);
        }
        return;
    }
    ++st->compared;
    st->with_blocks += ran;
    st->overlap += cat == DX_OVERLAP;
    st->zero_width += width == 0u && begin < end;
    st->empty += begin >= end;
    st->odd_width += (width & 3u) != 0u && strips != 0u;
    st->odd_begin += (begin & 3u) != 0u && strips != 0u;
    st->odd_rows += strips != 0u && ((end - begin) & 3u) != 0u;
    st->neg_pitch += (int32_t)pitch < 0 && wlen != 0u;
    st->short_pitch += pitch < row_len && (int32_t)pitch >= 0 && wlen != 0u;

    if (!ok) {
        rep("  the original raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip,
            g_exc_addr);
        bad = 1;
    } else {
        bad |= cmp_bytes("case memory", g_ar, g_res, g_arena, g_ar_used);
        if (!stk_orig || !stk_nat) {
            rep("  stack above the final ESP changed (original %s, native %s)\n", stk_orig ? "kept" : "changed",
                stk_nat ? "kept" : "changed");
            bad = 1;
        }
        bad |= cmp_u32("EAX", so.r[0], range);
        bad |= cmp_u32("ECX", so.r[1], ctx);
        bad |= cmp_u32("EDX", so.r[2], p.width);
        bad |= cmp_u32("EBX", so.r[3], g_in[3]);
        bad |= cmp_u32("ESP", so.r[4], esp0 + 8u);
        bad |= cmp_u32("EBP", so.r[5], g_in[5]);
        bad |= cmp_u32("ESI", so.r[6], g_in[6]);
        bad |= cmp_u32("EDI", so.r[7], g_in[7]);
        bad |= cmp_u32("EFLAGS & 0x8d5", so.fl & FLAGS_MASK, add_flags(esp0 - 0x98u, 0x98u));
        for (i = 0; i < 8; ++i) {
            memcpy(want, i == 0 && ran ? row3 : g_xmm_in + 16 * i, 16u);
            bad |= cmp_xmm(i, so.xmm[i], want);
        }
        bad |= cmp_fp(&so, &sn);
    }
    if (bad) {
        ++st->mismatches;
        rep_print(head);
        return;
    }
    if (cat == DX_NORMAL) {
        dxt_block_stats(&p, st);
    }
    if ((it & 3) == 0 && p.strips * p.blocks <= 2u) { /* coverage sample: the same input once more, stepped */
        memcpy(g_arena, g_snap, g_ar_used);
        stack_prep(esp0, &range, 1u);
        run_orig_stepped(DXT_ENTRY, DXT_END, g_cov_dxt);
        ++st->stepped;
    }
}

/* ==== 0x1018ce70: grid cells within a circle ============================================================== */
enum { CL_NORMAL, CL_H, CL_C, CL_G, CL_T, CL_A1A, CL_A1B, CL_A2A, CL_A2B, CL_A3, CL_A4 };
static const char *const k_cl_cat[] = {"normal", "slot over the array header", "slot over the centre",
                                       "slot over grid+0x10..0x27", "slot over the 0x1173e300 table", "count = grid+0x1c",
                                       "count = grid+0x20", "count = centre.x", "count = centre.y",
                                       "count in the 0x1173e300 table", "centre in the frame"};
#define CELLS_LIMIT 2500u

typedef struct cells_case {
    uint32_t cat, fcw, depth;
    uint32_t bias, maxidx, b_off, b_cs, b_scale, b_cx, b_cy, b_r; /* field values, floats as bits */
    uint32_t grid, centre, arr, esp0, count, cap, data;
    uint64_t cells; /* cells the loops visit */
} cells_case;

typedef struct cells_stats {
    int cases, mismatches, compared, rows0, nocells, with_hits, deleg, d_alloc, d_fault, d_upfront, d_slot, partial,
        alias, alias_deleg, x87_full, fcw_n[5], stepped, d_st7;
    unsigned long long cells, hits;
} cells_stats;

/* The original's rounding (1018cebf..cec9) under a given FCW, for sizing the case only. */
static int32_t est_round2(uint32_t vbits, uint32_t fcw32) {
    uint32_t half = 0xbf000000u;
    uint16_t cw = (uint16_t)fcw32, old = 0u;
    int32_t r;
    __asm {
        fnstcw old
        fldcw cw
        fld dword ptr vbits
        fadd st(0), st(0)
        fadd dword ptr half
        fistp dword ptr r
        fnclex
        fldcw old
    }
    return r;
}
static uint32_t floor_raw(float v, uint32_t fcw) { /* + sar 1 (1018cecd) */
    uint32_t r = (uint32_t)est_round2(bitsf(v), fcw);
    return (r >> 1) | (r & 0x80000000u);
}
static uint32_t umin32(uint32_t raw, uint32_t lim) { return lim >= raw ? raw : lim; } /* cmp lim, raw; cmovae */

/* Cells the loops of the original visit: the bounds of 1018ce98..1018cf98. Used to size the case's buffers
 * and for the statistics, never as an expected value. With all 8 x87 registers in use at entry the first
 * fld (1018cebf) overflows: masked, it loads the indefinite QNaN, so fistp stores 0x80000000 (sar: 0xc0000000);
 * its fistp frees that register again, so the other three roundings are normal. */
static uint64_t cells_count(uint32_t bcx, uint32_t bcy, uint32_t br, uint32_t bs, uint32_t bias, uint32_t maxi,
                            uint32_t fcw, uint32_t depth, uint32_t *rows) {
    float cx = fbits(bcx), cy = fbits(bcy), r = fbits(br), s = fbits(bs);
    uint32_t y0 = umin32(bias + (depth >= 8u ? 0xc0000000u : floor_raw((cy - r) * s, fcw)), maxi);
    uint32_t x0 = umin32(floor_raw((cx - r) * s, fcw) + bias, maxi);
    uint32_t y1 = umin32(floor_raw(s * (cy + r), fcw) + bias, maxi);
    uint32_t x1 = umin32(floor_raw((cx + r) * s, fcw) + bias, maxi);
    uint32_t yend = y1 + 1u, xend = x1 + 1u, nr = y0 < yend ? yend - y0 : 0u, nc = x0 < xend ? xend - x0 : 0u;
    *rows = nr;
    return (uint64_t)nr * nc;
}

static float pick_cs(void) {
    static const float t[8] = {1.0f, 0.5f, 2.0f, 4.0f, 0.25f, 8.0f, 3.7f, 1.5f};
    uint32_t r = rn(10);
    return r < 8u ? t[r] : 0.1f + 20.0f * frand();
}
static int scale_usable(float s) {
    float a = fbits(bitsf(s) & 0x7fffffffu);
    return a >= 1e-3f && a <= 1e3f;
}
static float frac_pick(void) {
    switch (rn(6)) {
    case 0u: return 0.0f;
    case 1u: return 0.5f;
    case 2u: return 0.25f;
    case 3u: return 0.75f;
    default: return frand();
    }
}
static const uint32_t k_extreme[14] = {
    0x7fc00000u, 0xffc00000u, 0x7f800001u, /* NaNs (one signalling) */
    0x7f800000u, 0xff800000u,              /* +-inf */
    0x7149f2cau, 0xf149f2cau,              /* +-1e30 */
    0x4f32d05eu, 0xcf32d05eu,              /* +-3e9 */
    0x00000000u, 0x80000000u, 0x00000001u, /* +-0, smallest denormal */
    0x4b800001u, 0x4b189680u};             /* 16777218, 1e7 */

static void pick_centre(cells_case *k, float cs) {
    float s = fbits(k->b_scale), u, v;
    float bf = (int32_t)k->bias >= -64 && (int32_t)k->bias <= 64 ? (float)(int32_t)k->bias : 0.0f;
    uint32_t lim = k->maxidx < 64u ? k->maxidx : 64u, r = rn(100);
    if (r < 65u) { /* inside the grid, often on .0 / .5 / .25 */
        u = (float)((int32_t)rn(lim + 9u) - 4) + frac_pick();
        v = (float)((int32_t)rn(lim + 9u) - 4) + frac_pick();
    } else if (r < 75u) { /* exact .5 boundaries after scaling */
        u = (float)rn(lim + 1u) + 0.5f;
        v = (float)rn(lim + 1u) + (rn(2) ? 0.5f : 0.0f);
    } else if (r < 82u) {
        k->b_cx = rn(3) ? k_extreme[rn(14)] : bitsf(frand() * 50.0f);
        k->b_cy = rn(3) ? k_extreme[rn(14)] : bitsf(frand() * 50.0f);
        return;
    } else if (r < 90u) {
        u = -frand() * 100.0f;
        v = -frand() * 100.0f;
    } else {
        u = frand() * 2000.0f - 1000.0f;
        v = frand() * 2000.0f - 1000.0f;
    }
    if (scale_usable(s)) {
        k->b_cx = bitsf((u - bf) / s);
        k->b_cy = bitsf((v - bf) / s);
    } else {
        k->b_cx = bitsf(u * cs);
        k->b_cy = bitsf(v * cs);
    }
}

static uint32_t pick_radius(float cs, uint32_t bs) {
    float s = fbits(bs);
    uint32_t r = rn(100);
    if (r < 30u) return bitsf(frand() * 4.0f * cs);
    if (r < 55u) return bitsf((1.0f + frand() * 7.0f) * cs);
    if (r < 60u) return 0u;
    if (r < 62u) return 0x80000000u;
    if (r < 67u) return bitsf(-frand() * 4.0f * cs);
    if (r < 70u) return bitsf(1e-6f * cs);
    if (r < 73u) return 1u + rn(0x7fffffu); /* denormal */
    if (r < 77u) return nan_bits();
    if (r < 80u) return 0x7f800000u;
    if (r < 82u) return 0xff800000u;
    if (r < 88u) return bitsf(10.0f + frand() * 1e6f);
    if (r < 92u) return 0x7149f2cau; /* 1e30 */
    return scale_usable(s) ? bitsf((float)rn(9) * 0.5f / s) : bitsf(0.5f * (float)rn(9));
}

static void cells_params(cells_case *k) {
    float cs = pick_cs();
    uint32_t r, tries, rows;
    k->fcw = rn(2) ? k_fcw[0] : k_fcw[rn(5)];
    k->b_cs = bitsf(cs);
    r = rn(100);
    if (r < 72u) k->b_scale = bitsf(1.0f / cs);
    else if (r < 82u) k->b_scale = bitsf(frand() * 8.0f - 4.0f);
    else if (r < 85u) k->b_scale = rn(2) ? 0u : 0x80000000u;
    else if (r < 88u) k->b_scale = bitsf(-1.0f / cs);
    else if (r < 91u) k->b_scale = nan_bits();
    else if (r < 94u) k->b_scale = rn(2) ? 0x7f800000u : 0xff800000u;
    else if (r < 97u) k->b_scale = rnd();
    else k->b_scale = bitsf(1.0f / cs * (float)(1u << rn(4)) / (float)(1u << rn(4)));
    r = rn(100);
    k->bias = r < 70u ? (uint32_t)((int32_t)rn(17) - 8) : r < 85u ? 0u : r < 90u ? 0x7fffffffu - rn(4)
            : r < 95u ? 0x80000000u + rn(4) : rnd();
    r = rn(5); /* 0, 1: offset = bias cells, so that cell (x, y) of the loops lies at the circle's coordinates */
    k->b_off = r < 2u ? bitsf((int32_t)k->bias >= -64 && (int32_t)k->bias <= 64 ? (float)(int32_t)k->bias * cs : 0.0f)
             : r == 2u ? bitsf(cs * (float)((int32_t)rn(9) - 4) * 0.5f)
             : r == 3u ? bitsf(frand() * 100.0f - 50.0f) : rn(2) ? 0x80000000u : 1u + rn(0x7fffffu);
    r = rn(100);
    k->maxidx = r < 70u ? rn(65) : r < 85u ? rn(8) : r < 90u ? 0xffffffffu - rn(2) : r < 95u ? 0x7fffffffu + rn(2) : rnd();
    pick_centre(k, cs);
    k->b_r = pick_radius(cs, k->b_scale);
    for (tries = 0u;; ++tries) { /* bound the work: rows (each costs a pass even without cells) and cells */
        k->cells = cells_count(k->b_cx, k->b_cy, k->b_r, k->b_scale, k->bias, k->maxidx, k->fcw, k->depth, &rows);
        if (k->cells + rows <= CELLS_LIMIT) {
            break;
        }
        if (tries < 8u) {
            k->b_r = bitsf(frand() * 2.0f * cs);
        } else {
            k->maxidx = rn(33); /* at most 33 * 33 cells */
        }
    }
}

/* Alias cases: few cells, hits likely (radius NaN for the table-header case, so that it never appends). */
static void cells_alias_params(cells_case *k) {
    float cs = fbits(k->b_cs), u, v;
    k->maxidx = k->cat == CL_T ? rn(4) : rn(17);
    k->bias = (uint32_t)((int32_t)rn(9) - 4);
    k->b_scale = bitsf(1.0f / cs);
    u = (float)rn(k->maxidx + 1u) + frand();
    v = (float)rn(k->maxidx + 1u) + frand();
    k->b_cx = bitsf((u - (float)(int32_t)k->bias) * cs);
    k->b_cy = bitsf((v - (float)(int32_t)k->bias) * cs);
    k->b_off = bitsf((float)(int32_t)k->bias * cs);
    k->b_r = k->cat == CL_A3 ? nan_bits() : bitsf((0.5f + 2.5f * frand()) * cs);
}

/* A data buffer of nslots elements; [count, nslots) hold 0xee bytes (no element value the cores store). */
static uint32_t data_region(const cells_case *k, uint32_t nslots) {
    uint32_t region = ar_take(0x40u + 8u * nslots + 0x40u), data = region + 0x40u;
    if (nslots > k->count) {
        memset(NATIVE_GP(data + 8u * k->count), 0xee, 8u * (nslots - k->count));
    }
    return data;
}
static void put_grid(const cells_case *k) {
    native_wr32(k->grid + 0x10u, k->bias);
    native_wr32(k->grid + 0x14u, k->maxidx);
    native_wr32(k->grid + 0x1cu, k->b_off);
    native_wr32(k->grid + 0x20u, k->b_cs);
    native_wr32(k->grid + 0x24u, k->b_scale);
}
static void put_centre(const cells_case *k) {
    native_wr32(k->centre, k->b_cx);
    native_wr32(k->centre + 4u, k->b_cy);
}
static void put_arr(const cells_case *k) {
    native_wr32(k->arr, k->cap);
    native_wr32(k->arr + 4u, k->count);
    native_wr32(k->arr + 8u, k->data);
}

static void cells_layout(cells_case *k) {
    uint32_t bound = (uint32_t)k->cells, kk, m, s, region;
    ar_reset();
    memcpy(NATIVE_GP(TABLE_PAGE), g_table_pristine, 4096u);
    k->esp0 = g_stack_top - 4u * rn(4);
    switch (k->cat) {
    case CL_NORMAL:
        k->grid = ar_take(0x28u);
        k->centre = ar_take(8u);
        k->arr = ar_take(12u);
        m = rn(100);
        k->count = rn(8);
        if (m < 45u) {
            k->cap = k->count + bound + rn(16); /* room for every hit */
        } else if (m < 60u) {
            k->cap = k->count + rn(bound + 1u); /* fills up part way */
        } else if (m < 72u) {
            k->cap = k->count; /* exactly full */
        } else if (m < 82u) {
            k->cap = 0u;
            k->count = rn(4) == 0u ? rn(3) : 0u;
        } else if (m < 92u) {
            k->cap = 1u + rn(4);
            k->count = k->cap + 1u + rn(4); /* count > capacity */
        } else {
            k->cap = 0x80000000u + rn(0x7fffffffu);
        }
        k->data = data_region(k, k->count + bound + 140u);
        if (k->cap == 0u && rn(2)) {
            k->data = 0u;
        }
        put_grid(k);
        put_centre(k);
        put_arr(k);
        break;
    case CL_H: /* data slot [count] covers [arr-4, arr+4) or [arr, arr+8) */
        k->grid = ar_take(0x28u);
        k->centre = ar_take(8u);
        k->count = k->maxidx + 2u + rn(4); /* every later slot index (<= maxidx + 1) stays below the header */
        k->cap = k->count + 300u + rn(100);
        region = ar_take(0x20u + 8u * k->count + 0x40u);
        k->data = region + 0x20u;
        s = k->data + 8u * k->count;
        k->arr = rn(2) ? s + 4u : s;
        put_grid(k);
        put_centre(k);
        put_arr(k);
        break;
    case CL_C:
    case CL_G:
    case CL_T: /* data slot [count + kk] overlaps the centre, grid+0x1c..0x24 or the table */
        kk = k->cat == CL_T ? rn(3) : rn(4);
        k->count = k->cat == CL_T ? rn(8) : rn(6);
        k->cap = k->count + (k->cat == CL_T ? 100u : 300u + rn(100));
        if (k->cat != CL_G) {
            k->grid = ar_take(0x28u);
        }
        if (k->cat != CL_C) {
            k->centre = ar_take(8u);
        }
        k->arr = ar_take(12u);
        k->data = k->cat == CL_T ? TABLE_ADDR + rn(23) - 7u - 8u * (k->count + kk) : data_region(k, k->count + 300u);
        s = k->data + 8u * (k->count + kk);
        if (k->cat == CL_C) {
            k->centre = s + rn(15) - 7u;
        } else if (k->cat == CL_G) {
            k->grid = s + rn(15) - 7u - 0x1cu;
        }
        put_grid(k);
        put_centre(k);
        put_arr(k);
        break;
    case CL_A1A:
    case CL_A1B: /* the array header inside the grid: count = offset (+0x1c) or cell size (+0x20) */
        k->centre = ar_take(8u);
        k->count = rn(6);
        k->cap = k->count + 300u + rn(100);
        k->data = data_region(k, k->count + 300u);
        k->grid = ar_take(0x28u);
        if (k->cat == CL_A1A) {
            k->arr = k->grid + 0x18u;
            k->b_off = k->count;
            k->b_cs = k->data;
        } else {
            k->arr = k->grid + 0x1cu;
            k->cap = 0x3f800000u + rn(0x800000u);
            k->b_off = k->cap;
            k->b_cs = k->count;
            k->b_scale = k->data;
        }
        put_grid(k);
        put_centre(k);
        put_arr(k);
        break;
    case CL_A2A:
    case CL_A2B: /* the array header over the centre: count = centre.x or centre.y */
        k->grid = ar_take(0x28u);
        k->count = rn(6);
        k->cap = k->count + 300u + rn(100);
        k->data = data_region(k, k->count + 300u);
        region = ar_take(12u);
        k->arr = region;
        if (k->cat == CL_A2A) {
            k->centre = region + 4u;
            k->b_cx = k->count;
            k->b_cy = k->data;
        } else {
            k->centre = region;
            k->cap = 0x3f800000u + rn(0x800000u);
            k->b_cx = k->cap;
            k->b_cy = k->count;
        }
        put_grid(k);
        put_arr(k);
        put_centre(k);
        break;
    case CL_A3: /* the count field inside the table (radius NaN: no append) */
        k->grid = ar_take(0x28u);
        k->centre = ar_take(8u);
        k->arr = 0x1173e2fcu + 4u * rn(4);
        k->cap = native_rd32(k->arr);
        k->count = native_rd32(k->arr + 4u);
        k->data = native_rd32(k->arr + 8u);
        put_grid(k);
        put_centre(k);
        break;
    default: /* CL_A4: the centre inside the original's frame; cells_stack puts it there */
        k->grid = ar_take(0x28u);
        k->arr = ar_take(12u);
        k->count = rn(6);
        k->cap = k->count + 300u + rn(100);
        k->data = data_region(k, k->count + 300u);
        k->centre = k->esp0 - 0x48u + 4u * rn(17);
        put_grid(k);
        put_arr(k);
        break;
    }
    (void)ar_take(GUARD);
}

/* [esp0] return address, [esp0+4] centre, [esp0+8] radius, [esp0+0xc] array. */
static void cells_stack(const cells_case *k) {
    uint32_t args[3];
    args[0] = k->centre;
    args[1] = k->b_r;
    args[2] = k->arr;
    stack_prep(k->esp0, args, 3u);
    if (k->cat == CL_A4) {
        put_centre(k);
    }
}

/* The core as live_native_1018ce70 calls it (native_fp_default holds for every FCW and MXCSR used here). */
static __declspec(noinline) int run_native_cells(uint32_t grid, uint32_t esp0, native_cells_out *o) {
    int r = -1;
    __try {
        fp_setup();
        r = native_cells(NULL, grid, esp0, o);
        fp_capture();
    } __except (orig_filter(GetExceptionInformation())) {
        r = -1;
        fp_reset();
    }
    return r;
}

/* What the original reads again after a store (disassembly): the array header at every append (1018d079,
 * d07c, d08a, d160), grid+0x1c and +0x20 at every cell (cfeb, cff0), the centre at every cell (d013, d024),
 * the table at every row and cell (cfcb, d007), and its own frame [esp0-0x48, esp0+0x10). Also what a run from
 * the entry reads before the loop, since a hand-back re-runs the function: grid+0x10, +0x14 and +0x24 (1018ceb0,
 * ced6, cedd and the reads after them). */
static int slot_alias(const cells_case *k, uint32_t slot) {
    uint32_t stk = k->esp0 - 0x48u;
    return (uint64_t)slot + 8u > 0x100000000ull || ovl(slot, 8u, stk, 0x58u) || ovl(slot, 8u, k->arr, 12u) ||
           ovl(slot, 8u, k->grid + 0x10u, 0x18u) || ovl(slot, 8u, k->centre, 8u) || ovl(slot, 8u, TABLE_ADDR, 16u);
}
/* The count store (inc [edi+4], 1018d160) changes something re-read, or an input lies in the frame. */
static int upfront_alias(const cells_case *k) {
    uint32_t stk = k->esp0 - 0x48u;
    return ovl(k->arr + 4u, 4u, k->grid + 0x1cu, 8u) || ovl(k->arr + 4u, 4u, k->centre, 8u) ||
           ovl(k->arr + 4u, 4u, TABLE_ADDR, 16u) || ovl(k->grid + 0x10u, 0x18u, stk, 0x58u) ||
           ovl(k->centre, 8u, stk, 0x58u) || ovl(k->arr, 12u, stk, 0x58u);
}
static uint32_t res32(uint32_t addr) { /* the original's final dword in the case arena or the image page */
    uint32_t v = 0u;
    if (addr - g_ar <= g_ar_used - 4u) {
        memcpy(&v, g_res + (addr - g_ar), 4u);
    } else if (addr - TABLE_PAGE <= 0x1000u - 4u) {
        memcpy(&v, g_img_res + (addr - TABLE_PAGE), 4u);
    }
    return v;
}
/* After a delegation: the core changed only data slots in [count, cap), each to the original's value there. */
static int check_partial(const cells_case *k, uint32_t *nwritten) {
    uint64_t lo = (uint64_t)k->data + 8ull * k->count, hi = (uint64_t)k->data + 8ull * k->cap;
    uint32_t i, n = 0u;
    int bad = 0, pass;
    for (pass = 0; pass < 2; ++pass) {
        const uint8_t *now = pass == 0 ? g_arena : NATIVE_GP(TABLE_PAGE);
        const uint8_t *was = pass == 0 ? g_snap : g_img_snap, *orig = pass == 0 ? g_res : g_img_res;
        uint32_t base = pass == 0 ? g_ar : TABLE_PAGE, len = pass == 0 ? g_ar_used : 4096u;
        for (i = 0u; i < len; ++i) {
            uint64_t a = (uint64_t)base + i;
            if (now[i] == was[i]) {
                continue;
            }
            ++n;
            if (k->cap <= k->count || a < lo || a >= hi || now[i] != orig[i]) {
                if (!bad) {
                    rep("  delegated, but the core changed 0x%08x to %02x (before %02x, the original left %02x)\n",
                        (uint32_t)a, now[i], was[i], orig[i]);
                }
                bad = 1;
            }
        }
    }
    *nwritten = n;
    return bad;
}

static void cells_case_run(int it, cells_stats *st) {
    cells_case k;
    cpu_state so, sn;
    native_cells_out o;
    uint32_t r = rn(1000), rows = 0u, j, j0 = 0u, n_alloc, n_free, nw = 0u, hits = 0u, fi;
    int ok, nat, bad = 0, upfront, r_alloc, have_j0 = 0, reached, deleg_ok, stk_orig, stk_nat, stk_all, i;
    char head[768];

    memset(&k, 0, sizeof k);
    k.cat = r < 880u ? CL_NORMAL : r < 900u ? CL_H : r < 920u ? CL_C : r < 940u ? CL_G : r < 955u ? CL_T
          : r < 965u ? CL_A1A : r < 975u ? CL_A1B : r < 980u ? CL_A2A : r < 985u ? CL_A2B : r < 990u ? CL_A3 : CL_A4;
    k.depth = pick_depth();
    cells_params(&k);
    if (k.cat != CL_NORMAL) {
        cells_alias_params(&k);
    }
    cells_layout(&k);
    if (k.cat != CL_A4) { /* the bounds from the values in memory (the A4 original reads its own frame) */
        k.cells = cells_count(native_rd32(k.centre), native_rd32(k.centre + 4u), k.b_r, native_rd32(k.grid + 0x24u),
                              native_rd32(k.grid + 0x10u), native_rd32(k.grid + 0x14u), k.fcw, k.depth, &rows);
    }
    fp_case_setup((uint16_t)k.fcw, k.depth);
    g_in[0] = rnd();
    g_in[1] = k.grid;
    g_in[2] = rnd();
    g_in[3] = rnd();
    g_in[4] = 0u;
    g_in[5] = rnd();
    g_in[6] = rnd();
    g_in[7] = rnd();
    g_target = CELLS_ENTRY;
    g_esp0 = k.esp0;
    stack_pattern();
    cells_stack(&k);
    memcpy(g_stk_ready, NATIVE_GP(k.esp0 - STK_LO), sizeof g_stk_ready);
    memcpy(g_snap, g_arena, g_ar_used);
    memcpy(g_img_snap, NATIVE_GP(TABLE_PAGE), 4096u);
    sprintf(head, "0x1018ce70 iteration %d (%s): fcw=%04x x87 depth=%u mxcsr=%04x bias=0x%08x maxidx=0x%08x "
                  "offset=%08x cell=%08x scale=%08x centre=(%08x, %08x) radius=%08x cap=%u count=%u data=0x%08x "
                  "grid=0x%08x centre@0x%08x array@0x%08x esp0=0x%08x cells=%llu",
            it, k_cl_cat[k.cat], k.fcw, k.depth, g_mx_in, native_rd32(k.grid + 0x10u), native_rd32(k.grid + 0x14u),
            native_rd32(k.grid + 0x1cu), native_rd32(k.grid + 0x20u), native_rd32(k.grid + 0x24u),
            native_rd32(k.centre), native_rd32(k.centre + 4u), k.b_r, k.cap, k.count, k.data, k.grid, k.centre,
            k.arr, k.esp0, (unsigned long long)k.cells);

    heap_reset();
    ok = run_orig();
    save_state(&so);
    n_alloc = g_alloc_n;
    n_free = g_free_n;
    stk_orig = stack_above_same(k.esp0, k.esp0 + 0x10u);
    memcpy(g_res, g_arena, g_ar_used);
    memcpy(g_img_res, NATIVE_GP(TABLE_PAGE), 4096u);

    memcpy(g_arena, g_snap, g_ar_used);
    memcpy(NATIVE_GP(TABLE_PAGE), g_img_snap, 4096u);
    cells_stack(&k);
    heap_reset();
    memset(&o, 0, sizeof o);
    /* live_native.c native_fp_default: with ST7 in use (all 8 registers) the glue hands back before the core */
    nat = k.depth >= 8u ? 0 : run_native_cells(k.grid, k.esp0, &o);
    save_state(&sn);
    stk_nat = stack_above_same(k.esp0, k.esp0 + 0x10u);
    stk_all = memcmp(NATIVE_GP(k.esp0 - STK_LO), g_stk_ready, sizeof g_stk_ready) == 0;

    ++st->cases;
    for (fi = 0u; fi < 5u; ++fi) {
        st->fcw_n[fi] += k.fcw == k_fcw[fi];
    }
    st->x87_full += k.depth >= 7u;
    if (g_alloc_n != 0u || g_free_n != 0u) {
        rep("  the core called the allocator or free\n");
        bad = 1;
    }
    upfront = upfront_alias(&k);
    r_alloc = n_alloc != 0u || n_free != 0u;
    if (k.cap > k.count) {
        uint64_t lim = (uint64_t)k.count + k.cells + 1u; /* slots the loops can reach */
        for (j = k.count; j < k.cap && j < lim; ++j) {
            if (slot_alias(&k, k.data + 8u * j)) {
                j0 = j;
                have_j0 = 1;
                break;
            }
        }
    }
    if (k.cat == CL_H) { /* the first append stores into the header */
        reached = have_j0 && memcmp(g_res + (k.arr - g_ar), g_snap + (k.arr - g_ar), 12u) != 0;
    } else if (ok && !r_alloc && !upfront) {
        hits = res32(k.arr + 4u) - k.count;
        reached = have_j0 && hits > j0 - k.count;
    } else {
        reached = have_j0;
    }
    deleg_ok = r_alloc || !ok || upfront || reached || k.depth >= 8u;
    if (k.cat != CL_NORMAL) {
        ++st->alias;
        st->alias_deleg += nat == 0;
    }

    if (nat < 0) {
        rep("  the core raised 0x%08lx at eip 0x%08x (address 0x%08x); the original %s\n", (unsigned long)g_exc_code,
            g_exc_eip, g_exc_addr, ok ? "returned" : "raised too");
        bad = 1;
    } else if (nat == 0) {
        ++st->deleg;
        if (!deleg_ok) {
            rep("  the core delegated, but the original called no allocator, raised nothing and stored into no "
                "aliasing slot (%u appends)\n", hits);
            bad = 1;
        }
        bad |= check_partial(&k, &nw);
        if (!stk_all) {
            rep("  delegated, but the core changed the stack\n");
            bad = 1;
        }
        if (k.depth >= 8u) {
            ++st->d_st7;
        } else if (r_alloc) {
            ++st->d_alloc;
        } else if (!ok) {
            ++st->d_fault;
        } else if (upfront) {
            ++st->d_upfront;
        } else if (reached) {
            ++st->d_slot;
        }
        st->partial += nw != 0u;
    } else {
        ++st->compared;
        if (deleg_ok) {
            rep("  the core returned 1, but the original %s\n",
                r_alloc ? "called the allocator or free" : !ok ? "raised"
                : upfront ? "has an alias that only it handles" : "stored into a slot that aliases what it re-reads");
            bad = 1;
        }
        if (!ok) {
            rep("  the original raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code,
                g_exc_eip, g_exc_addr);
            bad = 1;
        } else {
            bad |= cmp_bytes("case memory", g_ar, g_res, g_arena, g_ar_used);
            bad |= cmp_bytes("image page 0x1173e000", TABLE_PAGE, g_img_res, NATIVE_GP(TABLE_PAGE), 4096u);
            if (!stk_orig || !stk_nat) {
                rep("  stack above the final ESP changed (original %s, native %s)\n", stk_orig ? "kept" : "changed",
                    stk_nat ? "kept" : "changed");
                bad = 1;
            }
            bad |= cmp_u32("EAX", so.r[0], o.eax);
            bad |= cmp_u32("ECX", so.r[1], o.ecx);
            bad |= cmp_u32("EDX", so.r[2], o.edx);
            bad |= cmp_u32("EBX", so.r[3], g_in[3]);
            bad |= cmp_u32("ESP", so.r[4], k.esp0 + 0x10u);
            bad |= cmp_u32("EBP", so.r[5], g_in[5]);
            bad |= cmp_u32("ESI", so.r[6], g_in[6]);
            bad |= cmp_u32("EDI", so.r[7], g_in[7]);
            bad |= cmp_u32("EFLAGS & 0x8d5", so.fl & FLAGS_MASK, sub_flags(o.cmp_a, o.cmp_b));
            for (i = 0; i < 8; ++i) {
                bad |= cmp_xmm(i, so.xmm[i], i < 7 && (o.xmm_mask >> i & 1u) != 0u ? o.xmm[i] : g_xmm_in + 16 * i);
            }
            bad |= cmp_fp(&so, &sn);
        }
        st->rows0 += k.cat != CL_A4 && rows == 0u;
        st->nocells += k.cat != CL_A4 && rows != 0u && k.cells == 0u;
        st->cells += k.cells;
        st->hits += hits;
        st->with_hits += hits != 0u;
    }
    if (bad) {
        ++st->mismatches;
        rep_print(head);
    } else {
        rep_clear();
    }
    if ((it & 7) == 0 && k.cat != CL_A4 && k.cells + rows <= 40u) { /* coverage sample, stepped, not compared */
        memcpy(g_arena, g_snap, g_ar_used);
        memcpy(NATIVE_GP(TABLE_PAGE), g_img_snap, 4096u);
        cells_stack(&k);
        heap_reset();
        run_orig_stepped(CELLS_ENTRY, CELLS_END, g_cov_cells);
        ++st->stepped;
    }
}

/* ==== recorded calls (cases mode) ==========================================================================
 * test_native32.exe <image.bin> cases <file>: every call of a NATIVE function that live.exe --native-capture
 * recorded (native_cases.h) runs twice, as the original bytes and as the native core, from the recorded
 * registers, XMM0-7, MXCSR, x87 state and guest bytes, and is judged as a random case of its function is. The
 * recorded ranges go to their own addresses when this process has them free, else all of them one offset away
 * (the frame, ESP and every recorded pointer to them moved with them): one offset keeps every distance and
 * overlap between them. An image range (NATIVE_RANGE_IMAGE: the table 0x1173e300) is never moved; its recorded
 * bytes must be this image's. Memory compared: every byte of the mapped 64 KiB blocks (the ranges, filled
 * around with a pattern) except the stack below the final ESP. */
#define REC_MARGIN 0x4000u /* stack below the recorded ESP: the original's frame, its calls of the stubs, an exception */
#define BLOCK 0x10000u

typedef struct rec_run {
    uint32_t lo, hi; /* mapped [lo, hi), 64 KiB aligned */
    uint8_t *snap, *res;
} rec_run;

typedef struct rec_stats {
    int cases, own, moved, unmapped, image_differs, mismatches, compared, handed_back, with_blocks, grows, appends;
    unsigned long long blocks;
} rec_stats;

static rec_run *g_runs;
static uint32_t g_nruns, g_runs_cap;

static void rec_unmap(void) {
    uint32_t i;
    for (i = 0u; i < g_nruns; ++i) {
        VirtualFree(NATIVE_GP(g_runs[i].lo), 0u, MEM_RELEASE);
        free(g_runs[i].snap);
        free(g_runs[i].res);
    }
    g_nruns = 0u;
}

static int block_free(uint32_t b) {
    MEMORY_BASIC_INFORMATION mbi;
    uint32_t a = b * BLOCK;
    if (b == 0u || b >= 0xffffu || VirtualQuery((void *)(uintptr_t)a, &mbi, sizeof mbi) == 0u) {
        return 0;
    }
    return mbi.State == MEM_FREE && (uint64_t)(uintptr_t)mbi.BaseAddress + mbi.RegionSize >= (uint64_t)a + BLOCK;
}

/* The 64 KiB blocks [lo, hi) of the case moved by delta, as an ascending list of block numbers; 0 when a range
 * would leave the 32-bit space. */
static uint32_t *g_blocks;
static uint32_t g_nblocks, g_blocks_cap;

static void add_blocks(uint64_t lo, uint64_t hi) {
    uint32_t b;
    for (b = (uint32_t)(lo / BLOCK); (uint64_t)b * BLOCK < hi; ++b) {
        if (g_nblocks == g_blocks_cap) {
            g_blocks_cap = g_blocks_cap != 0u ? 2u * g_blocks_cap : 256u;
            g_blocks = realloc(g_blocks, g_blocks_cap * sizeof *g_blocks);
            if (g_blocks == NULL) fatal("out of memory");
        }
        g_blocks[g_nblocks++] = b;
    }
}

static int u32_order(const void *a, const void *b) {
    uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;
    return x < y ? -1 : x > y ? 1 : 0;
}

static int case_blocks(const native_case_head *h, const native_case_range *const *rg, uint32_t delta) {
    uint32_t i, n = 0u;
    uint64_t esp = (uint64_t)((h->r[4] + delta) & 0xffffffffu);
    g_nblocks = 0u;
    for (i = 0u; i < h->n_ranges; ++i) {
        uint64_t lo;
        if (rg[i]->flags & NATIVE_RANGE_IMAGE) continue;
        lo = (uint64_t)rg[i]->addr + delta;
        if (lo >= 0x100000000ull) lo -= 0x100000000ull;
        if (lo + rg[i]->len > 0xffff0000ull || lo < BLOCK) return 0;
        add_blocks(lo, lo + rg[i]->len);
    }
    if (esp < BLOCK + REC_MARGIN || esp > 0xffff0000ull) return 0;
    add_blocks(esp - REC_MARGIN, esp + 4u);
    qsort(g_blocks, g_nblocks, sizeof *g_blocks, u32_order);
    for (i = 0u; i < g_nblocks; ++i) {
        if (n == 0u || g_blocks[n - 1u] != g_blocks[i]) g_blocks[n++] = g_blocks[i];
    }
    g_nblocks = n;
    for (i = 0u; i < n; ++i) {
        if (!block_free(g_blocks[i])) return 0;
    }
    return 1;
}

static int map_blocks(void) {
    uint32_t i = 0u;
    while (i < g_nblocks) {
        uint32_t j = i + 1u, lo = g_blocks[i] * BLOCK, size;
        while (j < g_nblocks && g_blocks[j] == g_blocks[j - 1u] + 1u) ++j;
        size = (g_blocks[j - 1u] - g_blocks[i] + 1u) * BLOCK;
        if (VirtualAlloc(NATIVE_GP(lo), size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) != NATIVE_GP(lo)) {
            rec_unmap();
            return 0;
        }
        if (g_nruns == g_runs_cap) {
            g_runs_cap = g_runs_cap != 0u ? 2u * g_runs_cap : 16u;
            g_runs = realloc(g_runs, g_runs_cap * sizeof *g_runs);
            if (g_runs == NULL) fatal("out of memory");
        }
        g_runs[g_nruns].lo = lo;
        g_runs[g_nruns].hi = lo + size;
        g_runs[g_nruns].snap = malloc(size);
        g_runs[g_nruns].res = malloc(size);
        if (g_runs[g_nruns].snap == NULL || g_runs[g_nruns].res == NULL) fatal("out of memory");
        ++g_nruns;
        i = j;
    }
    return 1;
}

static void runs_copy(int what) { /* 0: snapshot, 1: result, 2: restore the snapshot */
    uint32_t i;
    for (i = 0u; i < g_nruns; ++i) {
        uint8_t *mem = NATIVE_GP(g_runs[i].lo);
        uint32_t len = g_runs[i].hi - g_runs[i].lo;
        if (what == 0) memcpy(g_runs[i].snap, mem, len);
        else if (what == 1) memcpy(g_runs[i].res, mem, len);
        else memcpy(mem, g_runs[i].snap, len);
    }
}

/* The original's final dword at addr (0 outside the mapped blocks; the image page is not written by a compared run). */
static uint32_t rec_res32(uint32_t addr) {
    uint32_t i, v = 0u;
    for (i = 0u; i < g_nruns; ++i) {
        if (addr >= g_runs[i].lo && (uint64_t)addr + 4u <= g_runs[i].hi) {
            memcpy(&v, g_runs[i].res + (addr - g_runs[i].lo), 4u);
        }
    }
    return v;
}

/* Bytes of the blocks where `against` (0 the snapshot, 1 the original's result) and memory now differ: outside
 * [lo, hi), or with `inside` set only in it; reports the first. */
static int rec_cmp(const char *what, int against, uint32_t lo, uint32_t hi, int inside) {
    uint32_t i, n = 0u, first = 0u;
    uint8_t was = 0u, now = 0u;
    for (i = 0u; i < g_nruns; ++i) {
        const uint8_t *ref = against == 0 ? g_runs[i].snap : g_runs[i].res, *mem = NATIVE_GP(g_runs[i].lo);
        uint32_t k, len = g_runs[i].hi - g_runs[i].lo;
        for (k = 0u; k < len; ++k) {
            uint32_t a = g_runs[i].lo + k;
            if ((a >= lo && a < hi) != (inside != 0)) continue;
            if (ref[k] != mem[k]) {
                if (n++ == 0u) {
                    first = a;
                    was = ref[k];
                    now = mem[k];
                }
            }
        }
    }
    if (n != 0u) {
        rep("  %s: %u bytes differ, first at 0x%08x: %s %02x, native %02x\n", what, n, first,
            against == 0 ? "before" : "original", was, now);
    }
    return n != 0u;
}

/* After a hand-back: the core changed only data slots in [count, cap), each to the original's value there. */
static int rec_partial(const cells_case *k) {
    uint64_t lo = (uint64_t)k->data + 8ull * k->count, hi = (uint64_t)k->data + 8ull * k->cap;
    uint32_t i;
    for (i = 0u; i < g_nruns; ++i) {
        const uint8_t *mem = NATIVE_GP(g_runs[i].lo);
        uint32_t j, len = g_runs[i].hi - g_runs[i].lo;
        for (j = 0u; j < len; ++j) {
            uint64_t a = (uint64_t)g_runs[i].lo + j;
            if (mem[j] != g_runs[i].snap[j] && (k->cap <= k->count || a < lo || a >= hi || mem[j] != g_runs[i].res[j])) {
                rep("  handed back, but the core changed 0x%08x to %02x (before %02x, the original left %02x)\n",
                    (uint32_t)a, mem[j], g_runs[i].snap[j], g_runs[i].res[j]);
                return 1;
            }
        }
    }
    return 0;
}

static void rec_dxt(const native_case_head *h, const char *head, rec_stats *st) {
    native_dxt1_plan p;
    uint8_t row3[16], want[16];
    uint32_t esp0 = g_esp0, ctx = g_in[1], range = native_rd32(g_esp0 + 4u), dead = esp0 - REC_MARGIN;
    int ok, nst, ran = 0, bad = 0, i;
    cpu_state so, sn;
    heap_reset();
    ok = run_orig();
    save_state(&so);
    runs_copy(1);
    runs_copy(2);
    nst = run_native_dxt(ctx, range, esp0, &p, row3, &ran);
    save_state(&sn);
    if (nst < 0) {
        rep("  the core raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip, g_exc_addr);
        bad = 1;
    } else if (nst != 2) {
        ++st->handed_back;
        bad |= rec_cmp("handed back, but the core wrote memory", 0, 0u, 0u, 0);
    } else if (!ok) {
        rep("  the original raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip,
            g_exc_addr);
        bad = 1;
    } else {
        ++st->compared;
        st->with_blocks += ran;
        st->blocks += (unsigned long long)p.strips * p.blocks;
        bad |= rec_cmp("memory", 1, dead, esp0 + 8u, 0);
        bad |= rec_cmp("the stack below the final ESP, which the core never writes", 0, dead, esp0 + 8u, 1);
        bad |= cmp_u32("EAX", so.r[0], range);
        bad |= cmp_u32("ECX", so.r[1], ctx);
        bad |= cmp_u32("EDX", so.r[2], p.width);
        bad |= cmp_u32("EBX", so.r[3], g_in[3]);
        bad |= cmp_u32("ESP", so.r[4], esp0 + 8u);
        bad |= cmp_u32("EBP", so.r[5], g_in[5]);
        bad |= cmp_u32("ESI", so.r[6], g_in[6]);
        bad |= cmp_u32("EDI", so.r[7], g_in[7]);
        bad |= cmp_u32("EFLAGS & 0x8d5", so.fl & FLAGS_MASK, add_flags(esp0 - 0x98u, 0x98u));
        for (i = 0; i < 8; ++i) {
            memcpy(want, i == 0 && ran ? row3 : h->xmm[i], 16u);
            bad |= cmp_xmm(i, so.xmm[i], want);
        }
        bad |= cmp_fp(&so, &sn);
    }
    if (bad) {
        ++st->mismatches;
        rep_print(head);
    } else {
        rep_clear();
    }
}

static void rec_cells(const native_case_head *h, const char *head, rec_stats *st) {
    cells_case k;
    cpu_state so, sn;
    native_cells_out o;
    uint32_t fcw = (uint32_t)h->fx[0] | (uint32_t)h->fx[1] << 8, top = ((uint32_t)h->fx[3] >> 3) & 7u;
    uint32_t rows = 0u, j, j0 = 0u, n_alloc, n_free, hits = 0u, dead;
    int st7 = (h->fx[4] >> ((top + 7u) & 7u)) & 1, fp_default, ok, nat, bad = 0, upfront, r_alloc, have_j0 = 0;
    int reached, deleg_ok, i;
    memset(&k, 0, sizeof k);
    k.esp0 = g_esp0;
    k.grid = g_in[1];
    k.centre = native_rd32(k.esp0 + 4u);
    k.b_r = native_rd32(k.esp0 + 8u);
    k.arr = native_rd32(k.esp0 + 0xcu);
    k.cap = native_rd32(k.arr);
    k.count = native_rd32(k.arr + 4u);
    k.data = native_rd32(k.arr + 8u);
    k.fcw = fcw;
    k.depth = st7 ? 8u : 0u;
    k.cells = cells_count(native_rd32(k.centre), native_rd32(k.centre + 4u), k.b_r, native_rd32(k.grid + 0x24u),
                          native_rd32(k.grid + 0x10u), native_rd32(k.grid + 0x14u), fcw, k.depth, &rows);
    dead = k.esp0 - REC_MARGIN;
    /* live_native.c native_fp_default */
    fp_default = (h->mxcsr & ~0x3fu) == 0x1f80u && (fcw & 0x3fu) == 0x3fu && !st7;
    heap_reset();
    ok = run_orig();
    save_state(&so);
    n_alloc = g_alloc_n;
    n_free = g_free_n;
    runs_copy(1);
    runs_copy(2);
    heap_reset();
    memset(&o, 0, sizeof o);
    nat = fp_default ? run_native_cells(k.grid, k.esp0, &o) : 0;
    save_state(&sn);
    if (g_alloc_n != 0u || g_free_n != 0u) {
        rep("  the core called the allocator or free\n");
        bad = 1;
    }
    upfront = upfront_alias(&k);
    r_alloc = n_alloc != 0u || n_free != 0u;
    st->grows += r_alloc;
    if (k.cap > k.count) {
        uint64_t lim = (uint64_t)k.count + k.cells + 1u;
        for (j = k.count; j < k.cap && j < lim; ++j) {
            if (slot_alias(&k, k.data + 8u * j)) {
                j0 = j;
                have_j0 = 1;
                break;
            }
        }
    }
    if (ok && !r_alloc && !upfront) {
        hits = rec_res32(k.arr + 4u) - k.count;
        reached = have_j0 && hits > j0 - k.count;
    } else {
        reached = have_j0;
    }
    deleg_ok = r_alloc || !ok || upfront || reached || !fp_default;
    if (nat < 0) {
        rep("  the core raised 0x%08lx at eip 0x%08x (address 0x%08x); the original %s\n", (unsigned long)g_exc_code,
            g_exc_eip, g_exc_addr, ok ? "returned" : "raised too");
        bad = 1;
    } else if (nat == 0) {
        ++st->handed_back;
        if (!deleg_ok) {
            rep("  handed back, but the original called no allocator, raised nothing and stored into no aliasing slot "
                "(%u appends)\n", hits);
            bad = 1;
        }
        bad |= rec_partial(&k);
    } else {
        ++st->compared;
        if (deleg_ok) {
            rep("  the core returned 1, but the original %s\n", r_alloc ? "called the allocator or free" : !ok ? "raised"
                : upfront ? "has an alias that only it handles" : "stored into a slot that aliases what it re-reads");
            bad = 1;
        }
        if (!ok) {
            rep("  the original raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip,
                g_exc_addr);
            bad = 1;
        } else {
            bad |= rec_cmp("memory", 1, dead, k.esp0 + 0x10u, 0);
            bad |= rec_cmp("the stack below the final ESP, which the core never writes", 0, dead, k.esp0 + 0x10u, 1);
            bad |= cmp_u32("EAX", so.r[0], o.eax);
            bad |= cmp_u32("ECX", so.r[1], o.ecx);
            bad |= cmp_u32("EDX", so.r[2], o.edx);
            bad |= cmp_u32("EBX", so.r[3], g_in[3]);
            bad |= cmp_u32("ESP", so.r[4], k.esp0 + 0x10u);
            bad |= cmp_u32("EBP", so.r[5], g_in[5]);
            bad |= cmp_u32("ESI", so.r[6], g_in[6]);
            bad |= cmp_u32("EDI", so.r[7], g_in[7]);
            bad |= cmp_u32("EFLAGS & 0x8d5", so.fl & FLAGS_MASK, sub_flags(o.cmp_a, o.cmp_b));
            for (i = 0; i < 8; ++i) {
                bad |= cmp_xmm(i, so.xmm[i], i < 7 && (o.xmm_mask >> i & 1u) != 0u ? o.xmm[i] : h->xmm[i]);
            }
            bad |= cmp_fp(&so, &sn);
        }
        st->appends += (int)hits;
    }
    if (bad) {
        ++st->mismatches;
        rep_print(head);
    } else {
        rep_clear();
    }
}

/* ==== 0x1156d710: the read-back texels' grid counts (tile_feedback.h) ====================================
 * The core runs from one of the function's four resume points to where it hands back (DONE, PUSH or COUNT); the
 * original bytes then run on from there to the call that follows DONE, `call [eax+0x9c]` through the object at
 * 0x120f5ccc, whose method +0x9c this harness makes seg_stop: native, then original, as live.exe runs the stand-in
 * and then the lifted function. That is compared with the original bytes run from the resume point to the same
 * call: every byte of the case's blocks except the stack below the final ESP (S - 4), the harness heap the
 * allocator stub hands out and the allocator and free calls, EAX..EDI, ESP, CF PF AF ZF SF OF, XMM0-7, MXCSR and the
 * x87 state. 0x100eaf40 (the array's push) runs from its original bytes; its grow calls the stubs. A resume point
 * the core declines must leave memory as it was. [S+0x20], the function's return address, is made seg_stop's
 * address, so that the path for no mapped texture (0x1156d74f: the epilogue and `ret 8`) ends there too. */
#define TILES_LO 0x1156d710u
#define TILES_HI 0x1156d9b2u /* one past `ret 8` at 0x1156d9af */
#define PUSH_LO 0x100eaf40u
#define PUSH_HI 0x100eb017u /* one past `ret 4` at 0x100eb014 */
#define DEVICE_PAGE 0x120f5000u
#define DEVICE_OBJ 0x120f5d00u /* [0x120f5ccc] = DEVICE_OBJ, [DEVICE_OBJ] = DEVICE_VT, [DEVICE_VT + 0x9c] = seg_stop */
#define DEVICE_VT 0x120f5d10u

static uint32_t g_in_fl;

/* Runs the guest from g_target with ESP = g_esp0, registers g_in (ESP aside), EFLAGS g_in_fl and the FP state
 * fp_setup loads, without a call: the run ends when the guest reaches seg_stop. */
static __declspec(naked) void jump_guest(void) {
    __asm {
        pushad
        pushfd
        cld
        call fp_setup
        mov g_host_esp, esp
        push g_in_fl
        popfd
        mov esp, g_esp0
        mov eax, dword ptr [g_in]
        mov ecx, dword ptr [g_in+4]
        mov edx, dword ptr [g_in+8]
        mov ebx, dword ptr [g_in+12]
        mov ebp, dword ptr [g_in+20]
        mov esi, dword ptr [g_in+24]
        mov edi, dword ptr [g_in+28]
        jmp dword ptr [g_target]
    }
}

/* The guest's call [eax+0x9c] (or its ret 8) lands here: the registers and EFLAGS as the guest has them. */
static __declspec(naked) void seg_stop(void) {
    __asm {
        mov dword ptr [g_out+16], esp
        mov dword ptr [g_out], eax
        mov dword ptr [g_out+4], ecx
        mov dword ptr [g_out+8], edx
        mov dword ptr [g_out+12], ebx
        mov dword ptr [g_out+20], ebp
        mov dword ptr [g_out+24], esi
        mov dword ptr [g_out+28], edi
        pushfd
        pop dword ptr [g_out_fl]
        mov esp, g_host_esp
        call fp_capture
        popfd
        popad
        ret
    }
}

static __declspec(noinline) int run_seg(uint32_t eip, const uint32_t r[8], uint32_t fl) {
    int ok = 1;
    memcpy(g_in, r, sizeof g_in);
    g_esp0 = r[4];
    g_target = eip;
    g_in_fl = 0x202u | (fl & FLAGS_MASK);
    __try {
        jump_guest();
    } __except (orig_filter(GetExceptionInformation())) {
        ok = 0;
    }
    if (!ok) {
        fp_reset();
    }
    return ok;
}

static __declspec(noinline) int run_native_tiles(uint32_t eip, const uint32_t r[8], native_tiles_out *o) {
    int st = 1;
    __try {
        if (!native_tiles_run(NULL, eip, r, o)) {
            st = 0;
        }
    } __except (orig_filter(GetExceptionInformation())) {
        st = -1;
    }
    return st;
}

typedef struct tiles_stats {
    int cases, mismatches, compared, raised, handed_back, at[4], stop[3], own, moved, unmapped, image_differs, grows, kinds[24];
    unsigned long long texels, pushes;
} tiles_stats;

static uint8_t g_heap_res[0x10000];
static uint32_t g_heap_res_used, g_res_alloc_n, g_res_free_n, g_res_alloc_size[4], g_res_free_ptr[4];

/* The case: memory in g_runs (snapshot taken), registers r at the resume point `entry` (ESP = S), flags fl. */
static void tiles_compare(uint32_t entry, const uint32_t r[8], uint32_t fl, const char *head, tiles_stats *st) {
    native_tiles_out o;
    cpu_state so, sn;
    DWORD oc = 0u;
    uint32_t S = r[4], ofl, i, oe = 0u, oa = 0u;
    int nat, ok, ok2, bad = 0, k = native_tiles_entry(entry);
    ++st->at[k < 0 ? 0 : k];
    heap_reset();
    nat = run_native_tiles(entry, r, &o);
    if (nat < 0) {
        rep("  the core raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code, g_exc_eip, g_exc_addr);
        bad = 1;
    } else if (nat == 0) {
        ++st->handed_back;
        bad |= rec_cmp("declined, but the core wrote memory", 0, 0u, 0u, 0);
    } else {
        runs_copy(2);
        heap_reset();
        ok = run_seg(entry, r, fl);
        save_state(&so);
        oc = g_exc_code;
        oe = g_exc_eip;
        oa = g_exc_addr;
        runs_copy(1);
        g_heap_res_used = g_heap_used < sizeof g_heap_res ? g_heap_used : (uint32_t)sizeof g_heap_res;
        memcpy(g_heap_res, g_heap, g_heap_res_used);
        g_res_alloc_n = g_alloc_n;
        g_res_free_n = g_free_n;
        memcpy(g_res_alloc_size, g_alloc_size, sizeof g_alloc_size);
        memcpy(g_res_free_ptr, g_free_ptr, sizeof g_free_ptr);
        st->grows += g_alloc_n != 0u;
        runs_copy(2);
        heap_reset();
        (void)run_native_tiles(entry, r, &o);
        ofl = o.fl_add ? add_flags(o.fl_a, o.fl_b) : sub_flags(o.fl_a, o.fl_b);
        ok2 = run_seg(o.eip, o.r, ofl);
        save_state(&sn);
        if (!ok && !ok2 && oc == g_exc_code && oe == g_exc_eip && oa == g_exc_addr) {
            /* the case's input makes the original fault: the composition must fault at the same instruction and
             * address, with memory as the original left it (registers at the fault are not compared) */
            ++st->raised;
            bad |= rec_cmp("memory at the fault", 1, S - REC_MARGIN, S - 4u, 0);
            bad |= cmp_u32("allocator calls", g_res_alloc_n, g_alloc_n);
            bad |= cmp_u32("free calls", g_res_free_n, g_free_n);
        } else if (!ok) {
            rep("  the original raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)oc, oe, oa);
            if (!ok2) {
                rep("  the composition raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", (unsigned long)g_exc_code,
                    g_exc_eip, g_exc_addr);
            }
            bad = 1;
        } else if (!ok2) {
            rep("  the original, run on from the core's 0x%08x, raised 0x%08lx at eip 0x%08x (address 0x%08x)\n", o.eip,
                (unsigned long)g_exc_code, g_exc_eip, g_exc_addr);
            bad = 1;
        } else {
            ++st->compared;
            ++st->stop[o.eip == NATIVE_TILES_DONE_A || o.eip == NATIVE_TILES_DONE_B ? 0 :
                       o.eip == NATIVE_TILES_PUSH_A || o.eip == NATIVE_TILES_PUSH_B ? 1 : 2];
            st->texels += o.texels;
            st->pushes += o.pushes;
            bad |= rec_cmp("memory", 1, S - REC_MARGIN, S - 4u, 0);
            for (i = 0u; i < 8u; ++i) {
                static const char *const names[8] = {"EAX", "ECX", "EDX", "EBX", "ESP", "EBP", "ESI", "EDI"};
                bad |= cmp_u32(names[i], so.r[i], sn.r[i]);
            }
            bad |= cmp_u32("EFLAGS & 0x8d5", so.fl & FLAGS_MASK, sn.fl & FLAGS_MASK);
            for (i = 0u; i < 8u; ++i) {
                bad |= cmp_xmm((int)i, so.xmm[i], sn.xmm[i]);
            }
            bad |= cmp_fp(&so, &sn);
            bad |= cmp_u32("allocator calls", g_res_alloc_n, g_alloc_n);
            bad |= cmp_u32("free calls", g_res_free_n, g_free_n);
            for (i = 0u; i < 4u && i < g_alloc_n; ++i) {
                bad |= cmp_u32("allocator size", g_res_alloc_size[i], g_alloc_size[i]);
            }
            for (i = 0u; i < 4u && i < g_free_n; ++i) {
                bad |= cmp_u32("freed pointer", g_res_free_ptr[i], g_free_ptr[i]);
            }
            bad |= cmp_u32("heap bytes handed out", g_heap_res_used,
                           g_heap_used < sizeof g_heap_res ? g_heap_used : (uint32_t)sizeof g_heap_res);
            if (g_heap_res_used == (g_heap_used < sizeof g_heap_res ? g_heap_used : (uint32_t)sizeof g_heap_res)) {
                bad |= cmp_bytes("heap", (uint32_t)(uintptr_t)g_heap, g_heap_res, g_heap, g_heap_res_used);
            }
        }
    }
    if (bad) {
        ++st->mismatches;
        rep("  core: %s at 0x%08x, %u texels, %u pushes; registers in", nat > 0 ? "handed back" : "declined", o.eip,
            nat > 0 ? o.texels : 0u, nat > 0 ? o.pushes : 0u);
        for (i = 0u; i < 8u; ++i) rep(" %08x", r[i]);
        rep("\n");
        rep_print(head);
    } else {
        rep_clear();
    }
}

/* ---- randomised cases: the frame in this thread's stack (as for the other functions' cases, so that a fault of
 * the guest unwinds), the case's buffers in one 128 KiB block; both are compared. Aliases only put cells or slots
 * over kept fields whose change the walk survives (the saved registers, the scratch dword, the object's count,
 * capacity, size and data's low half, the low halves of the table's fields and its padding, the texels). */
#define TREG_SIZE 0x20000u
#define TSTK_BELOW (REC_MARGIN + 0x200u)
#define TSTK_ABOVE 0x40u
static uint32_t g_treg, g_thp;
static rec_run g_trun[2];

static uint32_t t_take(uint32_t n, uint32_t align) {
    uint32_t a = (g_thp + 4u * rn(4) + align - 1u) & ~(align - 1u);
    if ((uint64_t)a + n > (uint64_t)g_treg + TREG_SIZE - 64u) {
        fatal("0x1156d710 case block full (%u bytes more)", n);
    }
    g_thp = a + n;
    return a;
}

static uint16_t t_count(void) {
    static const uint16_t k[] = {0u, 0u, 0u, 0u, 0u, 1u, 2u, 3u, 0xfffdu, 0xfffeu, 0xffffu, 0x7fffu};
    return rn(4) == 0u ? (uint16_t)rnd() : k[rn(sizeof k / sizeof k[0])];
}

/* A texel naming cell (x, y) of grid b3 - 1 in byte order A (swap 0) or B. */
static uint32_t t_texel(uint32_t b3, uint32_t x, uint32_t y, int swap) {
    uint32_t lo = x & 0xffu, mid = (y & 0xffu), hi = ((x >> 8) & 0xfu) | ((y >> 8) & 0xfu) << 4;
    return swap ? (hi | mid << 8 | lo << 16 | b3 << 24) : (lo | mid << 8 | hi << 16 | b3 << 24);
}

static void tiles_case(int it, tiles_stats *st) {
    uint32_t at = rn(4), swap = at >= 2u, kind = rn(24), S, obj, grids, count, reach, i, tex, width, rows, pitchd;
    uint32_t cap, size, data, gw[256], gh[256], gc[256], r[8], fl, rows_at = swap ? 0x10u : 0x18u, width_at = swap ? 0x18u : 0x10u;
    char head[256];
    ++st->cases;
    ++st->kinds[kind];
    for (i = 0u; i < TREG_SIZE; i += 4u) native_wr32(g_treg + i, rnd());
    for (i = g_trun[1].lo; i < g_trun[1].hi; i += 4u) native_wr32(i, rnd());
    S = g_stack_top - 4u * rn(64);
    g_thp = g_treg + 0x40u;
    width = rn(8) == 0u ? 0u : 1u + rn(20);
    if ((at & 1u) != 0u && width == 0u) width = 1u + rn(4);
    rows = 1u + rn(6);
    pitchd = width + rn(3);
    if (kind == 14u && width > 1u) pitchd = rn(width); /* rows that overlap */
    count = rn(10) == 0u ? 255u + rn(40) : rn(7);
    reach = count < 255u ? count : 255u;
    grids = t_take(16u * reach + 4u, 4u);
    for (i = 0u; i < reach; ++i) {
        uint32_t e = grids + 16u * i, n, j;
        if (i >= 8u) { /* many grids: the texels name only the first 8, the others hold no cells */
            gw[i] = gh[i] = gc[i] = 0u;
            native_wr32(e, rnd());
            native_wr32(e + 4u, rn(2) ? 0u : rnd());
            native_wr32(e + 8u, 0u);
            continue;
        }
        gw[i] = rn(6) == 0u ? 0u : 1u + rn(10);
        gh[i] = rn(6) == 0u ? 0u : 1u + rn(10);
        if (i == 0u && rn(20) == 0u) { /* x reaches 0xfff */
            gw[i] = 0xffeu + rn(4);
            gh[i] = 1u + rn(2);
        }
        n = gw[i] * gh[i];
        gc[i] = t_take(2u * n + 2u, rn(4) == 0u ? 1u : 2u);
        for (j = 0u; j < n; ++j) native_wr16(gc[i] + 2u * j, t_count());
        native_wr32(e, gc[i]);
        native_wr32(e + 4u, gw[i]);
        native_wr32(e + 8u, gh[i]);
    }
    tex = t_take(4u * (pitchd * (rows - 1u) + width) + 16u, 4u);
    for (i = 0u; i < rows; ++i) {
        uint32_t c;
        for (c = 0u; c < width; ++c) {
            uint32_t a = tex + 4u * (i * pitchd + c), b3, x, y, q = rn(10);
            b3 = q < 3u ? 0u : q < 9u && reach != 0u ? 1u + rn(reach < 8u ? reach : 8u) : rn(256);
            if (b3 != 0u && b3 - 1u < reach && gw[b3 - 1u] != 0u && gh[b3 - 1u] != 0u && rn(5) != 0u) {
                x = rn(gw[b3 - 1u] < 0x1000u ? gw[b3 - 1u] : 0x1000u);
                y = rn(gh[b3 - 1u]);
                if (rn(10) == 0u) x = gw[b3 - 1u] + rn(3);
                if (rn(10) == 0u) y = gh[b3 - 1u] + rn(3);
            } else {
                x = rn(0x1000u);
                y = rn(0x1000u);
            }
            native_wr32(a, t_texel(b3, x & 0xfffu, y & 0xfffu, (int)swap));
        }
    }
    cap = rn(5) == 0u ? 0u : rn(8);
    size = cap != 0u ? rn(cap + 1u) : 0u;
    if (rn(16) == 0u) size = cap + rn(3);
    data = cap != 0u || size != 0u ? t_take(4u * (cap > size ? cap : size) + 8u, 4u) : (rn(2) ? 0u : t_take(8u, 4u));
    obj = t_take(0x14u, 4u);
    if (reach != 0u && gw[0] != 0u && gh[0] != 0u && gw[0] < 0x1000u) {
        uint32_t len = 2u * gw[0] * gh[0], to = 0u;
        static const uint32_t at_s[5] = {0u, 4u, 8u, 0xcu, 0x28u}, at_o[3] = {8u, 0xcu, 0x10u}, at_t[5] = {0u, 4u, 8u, 0xcu, 0xeu};
        if (kind == 1u) to = tex + 2u * rn(2u * width * rows + 1u);   /* cells over the texels: COUNT */
        if (kind == 2u) to = obj + at_o[rn(3)];                       /* over the object */
        if (kind == 3u) to = S + at_s[rn(5)];                         /* over the frame */
        if (kind == 4u) { /* over the grid table: a field of grid k's entry, k one of grids 1-7, which hold cells (k 0:
                           * no cell). Over grid 0's own width or height its cells grow onto the field's high half,
                           * and a grid past the 8th gains cells at its random pointer: counts outside the case block,
                           * in whatever this process has mapped there, which differs from run to run (with the heap
                           * 0x40000 above the block, case 14275's original and composition counted in heap bytes the
                           * other had left, 2026-12-02). Two draws, as before, so that every other case stays. */
            uint32_t k = rn(reach < 8u ? reach : 8u), f = at_t[rn(5)];
            if (k != 0u) to = grids + 16u * k + f;
        }
        if (kind == 6u && data != 0u) { to = 0u; data = gc[0] + 2u * rn(gw[0] * gh[0]); } /* slots over cells */
        if (kind == 7u && reach > 1u && gw[1] * gh[1] <= gw[0] * gh[0]) native_wr32(grids + 16u, gc[0]); /* shared cells */
        (void)len;
        if (to != 0u) { /* one cell, put over what it is put over */
            native_wr32(grids, to);
            native_wr32(grids + 4u, 1u);
            native_wr32(grids + 8u, 1u);
            gw[0] = gh[0] = 1u;
        }
    }
    if (kind == 5u) { /* the one free slot lies over what the loop keeps (PUSH), in places whose change the walk survives */
        static const uint32_t at_s[5] = {0u, 4u, 8u, 0xcu, 0x28u};
        uint32_t q = rn(3), to = q == 0u ? tex + 4u * rn(width * rows + 1u) : q == 1u ? S + at_s[rn(5)] : obj + 0x10u;
        size = rn(4);
        cap = size + 1u;
        data = to - 4u * size;
    }
    if (kind == 9u && reach != 0u) obj = grids + 4u * rn(4u * reach - 4u);       /* object over the table: declined */
    if (kind == 10u) tex = S + 4u * rn(10);                                       /* texels over the frame: declined */
    if (kind == 11u) { cap = 0u; size = 0u; data = 0u; }                          /* the first push allocates */
    native_wr32(obj, grids);
    native_wr32(obj + 4u, count);
    native_wr32(obj + 8u, cap);
    native_wr32(obj + 0xcu, size);
    native_wr32(obj + 0x10u, data);
    for (i = 0u; i < 8u; ++i) r[i] = rnd();
    r[4] = S;
    r[6] = obj;
    native_wr32(S + 0x20u, (uint32_t)(uintptr_t)&seg_stop);
    native_wr32(S + width_at, width);
    if ((at & 1u) == 0u) {
        r[0] = kind == 12u ? 0u : tex;
        native_wr32(S + 0x28u, kind == 13u ? 0u : rows);
        native_wr32(S + 0x1cu, pitchd);
    } else {
        uint32_t r0 = rn(rows), c = 1u + rn(width);
        r[3] = tex + 4u * (r0 * pitchd + c);
        r[5] = width - c + 1u;
        native_wr32(S + 0x14u, tex + 4u * r0 * pitchd);
        native_wr32(S + rows_at, rows - r0);
        native_wr32(S + 0x1cu, 4u * pitchd);
        if (kind == 15u) r[5] = 0u; /* 4 billion texels: declined */
    }
    fl = rnd() & FLAGS_MASK;
    fp_case_setup(0x027fu, rn(4));
    g_fx_mode = 0u;
    g_nruns = 2u;
    g_runs = g_trun;
    runs_copy(0);
    sprintf(head, "0x1156d710 case %d: at 0x%08x, kind %u, %u x %u texels (pitch %u dwords), %u grids, capacity %u, count %u",
            it, at == 0u ? NATIVE_TILES_MAPPED_A : at == 1u ? NATIVE_TILES_PUSHED_A : at == 2u ? NATIVE_TILES_MAPPED_B
            : NATIVE_TILES_PUSHED_B, kind, width, rows, pitchd, count, cap, size);
    tiles_compare(at == 0u ? NATIVE_TILES_MAPPED_A : at == 1u ? NATIVE_TILES_PUSHED_A : at == 2u ? NATIVE_TILES_MAPPED_B
                  : NATIVE_TILES_PUSHED_B, r, fl, head, st);
    g_runs = NULL;
    g_nruns = 0u;
}

/* A recorded call at a resume point: run_cases has mapped its blocks, written its bytes and moved its pointers. */
static void rec_tiles(const native_case_head *h, const char *head, tiles_stats *st) {
    uint32_t r[8], i, fl = 0u;
    static const uint32_t bits[6] = {0x1u, 0x4u, 0x10u, 0x40u, 0x80u, 0x800u}; /* CF PF AF ZF SF OF */
    for (i = 0u; i < 8u; ++i) r[i] = g_in[i];
    r[4] = g_esp0;
    for (i = 0u; i < 6u; ++i) fl |= h->flags[i] ? bits[i] : 0u;
    native_wr32(g_esp0 + 0x20u, (uint32_t)(uintptr_t)&seg_stop); /* the return address */
    runs_copy(0);
    tiles_compare(h->entry, r, fl, head, st);
}

/* Delta 0 when every block is free here, else the first base address (from 0x80000000 up, then from 0x01000000)
 * that takes the lowest block of the case and leaves every block free. Returns 0 and sets *found when one fits. */
static uint32_t pick_delta(const native_case_head *h, const native_case_range *const *rg, int *found) {
    uint32_t i, lo = h->r[4] - REC_MARGIN, base;
    *found = 1;
    if (case_blocks(h, rg, 0u)) return 0u;
    for (i = 0u; i < h->n_ranges; ++i) {
        if (!(rg[i]->flags & NATIVE_RANGE_IMAGE) && rg[i]->addr < lo) lo = rg[i]->addr;
    }
    lo &= ~(BLOCK - 1u);
    for (base = 0x80000000u; base < 0xfe000000u; base += 0x01000000u) {
        if (case_blocks(h, rg, base - lo)) return base - lo;
    }
    for (base = 0x01000000u; base < 0x80000000u; base += 0x01000000u) {
        if (case_blocks(h, rg, base - lo)) return base - lo;
    }
    *found = 0;
    return 0u;
}

static int run_cases(const char *path) {
    native_cases_file fh;
    rec_stats st[2];
    tiles_stats tst;
    FILE *f = fopen(path, "rb");
    uint8_t *buf = NULL;
    size_t cap = 0u;
    uint32_t partial = 0u, other = 0u, n;
    int fi;
    if (f == NULL || fread(&fh, sizeof fh, 1u, f) != 1u || fh.magic != NATIVE_CASES_MAGIC || fh.version != NATIVE_CASES_VERSION ||
        fh.head_size != sizeof(native_case_head)) {
        fatal("%s: not a native cases file of version %u", path, NATIVE_CASES_VERSION);
    }
    memset(st, 0, sizeof st);
    memset(&tst, 0, sizeof tst);
    for (n = 0u;; ++n) {
        native_case_head h;
        const native_case_ptr *ptr;
        const native_case_range **rg;
        const uint8_t **bytes;
        const uint8_t *q, *end;
        uint32_t i, delta;
        int found, image_ok = 1;
        rec_stats *s, tiles_dummy;
        int tiles;
        char head[256];
        if (fread(&h, sizeof h, 1u, f) != 1u) break;
        if (h.magic != NATIVE_CASE_MAGIC || h.size < sizeof h) fatal("%s: record %u: bad header", path, n);
        if (h.size > cap) {
            cap = h.size;
            buf = realloc(buf, cap);
            if (buf == NULL) fatal("out of memory");
        }
        memcpy(buf, &h, sizeof h);
        if (fread(buf + sizeof h, 1u, h.size - sizeof h, f) != h.size - sizeof h) {
            ++partial; /* the run ended in the middle of the record */
            break;
        }
        tiles = native_tiles_entry(h.entry) >= 0;
        if (h.entry != DXT_ENTRY && h.entry != CELLS_ENTRY && !tiles) {
            ++other;
            continue;
        }
        memset(&tiles_dummy, 0, sizeof tiles_dummy);
        s = tiles ? &tiles_dummy : &st[h.entry == CELLS_ENTRY];
        ++s->cases;
        tst.cases += tiles;
        ptr = (const native_case_ptr *)(buf + sizeof h);
        rg = malloc((h.n_ranges + 1u) * sizeof *rg);
        bytes = malloc((h.n_ranges + 1u) * sizeof *bytes);
        if (rg == NULL || bytes == NULL) fatal("out of memory");
        q = (const uint8_t *)(ptr + h.n_ptrs);
        end = buf + h.size;
        for (i = 0u; i < h.n_ranges; ++i) {
            if (q + sizeof(native_case_range) > end) fatal("%s: record %u: ranges past its end", path, n);
            rg[i] = (const native_case_range *)q;
            bytes[i] = q + sizeof(native_case_range);
            q = bytes[i] + ((rg[i]->len + 3u) & ~3u);
            if (q > end) fatal("%s: record %u: range bytes past its end", path, n);
        }
        delta = pick_delta(&h, rg, &found);
        if (!found || !map_blocks()) {
            ++s->unmapped;
            tst.unmapped += tiles;
            printf("NOT MAPPED %08x call %u: no offset gives its %u ranges free blocks in this process\n", h.entry, h.call,
                   h.n_ranges);
            free(rg);
            free((void *)bytes);
            continue;
        }
        if (delta == 0u) ++s->own; else ++s->moved;
        if (tiles) {
            if (delta == 0u) ++tst.own; else ++tst.moved;
        }
        for (i = 0u; i < g_nruns; ++i) { /* a pattern around the ranges */
            uint32_t a;
            for (a = g_runs[i].lo; a < g_runs[i].hi; a += 4u) native_wr32(a, rnd());
        }
        for (i = 0u; i < h.n_ranges; ++i) {
            if (rg[i]->flags & NATIVE_RANGE_IMAGE) {
                if (rg[i]->addr < TABLE_PAGE || (uint64_t)rg[i]->addr + rg[i]->len > TABLE_PAGE + 0x1000u ||
                    memcmp(NATIVE_GP(rg[i]->addr), bytes[i], rg[i]->len) != 0) {
                    image_ok = 0;
                }
            } else {
                memcpy(NATIVE_GP(rg[i]->addr + delta), bytes[i], rg[i]->len);
            }
        }
        memset(g_in, 0, sizeof g_in);
        for (i = 0u; i < 8u; ++i) g_in[i] = h.r[i];
        g_esp0 = h.r[4] + delta;
        for (i = 0u; i < h.n_ptrs; ++i) {
            if (ptr[i].kind == NATIVE_PTR_REG && ptr[i].where < 8u && ptr[i].where != 4u && g_in[ptr[i].where] != 0u) {
                g_in[ptr[i].where] += delta;
            } else if (ptr[i].kind == NATIVE_PTR_MEM) {
                uint32_t at = ptr[i].where + delta, v = native_rd32(at);
                if (v != 0u) native_wr32(at, v + delta);
            }
        }
        g_in[4] = 0u;
        memset(g_fx_in, 0, sizeof g_fx_in);
        memcpy(g_fx_in, h.fx, 160u);
        memcpy(g_fx_in + 24, &h.mxcsr, 4u);
        memset(g_fx_in + 28, 0, 4u);
        memcpy(g_fx_in + 160, h.xmm, 128u);
        g_fx_mode = 1u;
        g_target = h.entry;
        runs_copy(0);
        sprintf(head, "%08x recorded call %u (thread %u): esp0=0x%08x ecx=0x%08x, %u ranges, %s by 0x%08x, fcw %04x mxcsr %04x",
                h.entry, h.call, h.thread, h.r[4], h.r[1], h.n_ranges, delta == 0u ? "at its own addresses" : "moved",
                delta, (uint32_t)h.fx[0] | (uint32_t)h.fx[1] << 8, h.mxcsr);
        if (!image_ok) {
            ++s->image_differs;
            ++s->mismatches;
            tst.image_differs += tiles;
            tst.mismatches += tiles;
            rep("  its recorded bytes of the image are not this image's\n");
            rep_print(head);
        } else if (tiles) {
            rec_tiles(&h, head, &tst);
        } else if (h.entry == DXT_ENTRY) {
            rec_dxt(&h, head, s);
        } else {
            rec_cells(&h, head, s);
        }
        g_fx_mode = 0u;
        memcpy(NATIVE_GP(TABLE_PAGE), g_table_pristine, 4096u);
        rec_unmap();
        free(rg);
        free((void *)bytes);
    }
    fclose(f);
    free(buf);
    for (fi = 0; fi < 2; ++fi) {
        const rec_stats *s = &st[fi];
        printf("recorded %s: %d cases, %d mismatches, %d compared, %d handed back to the lifted body, %d at their own "
               "addresses, %d moved, %d not mapped\n", fi == 0 ? "0x1156a650" : "0x1018ce70", s->cases, s->mismatches,
               s->compared, s->handed_back, s->own, s->moved, s->unmapped);
        printf("RESULT original recorded %s cases=%d mismatches=%d compared=%d handed_back=%d own=%d moved=%d unmapped=%d "
               "image_differs=%d with_blocks=%d blocks=%llu grows=%d appends=%d\n", fi == 0 ? "1156a650" : "1018ce70",
               s->cases, s->mismatches, s->compared, s->handed_back, s->own, s->moved, s->unmapped, s->image_differs,
               s->with_blocks, s->blocks, s->grows, s->appends);
    }
    printf("recorded 0x1156d710: %d cases, %d mismatches, %d compared, %d faulted alike, %d handed back to the lifted body, %d at their own "
           "addresses, %d moved, %d not mapped\n", tst.cases, tst.mismatches, tst.compared, tst.raised, tst.handed_back, tst.own, tst.moved,
           tst.unmapped);
    printf("RESULT original recorded 1156d710 cases=%d mismatches=%d compared=%d raised=%d handed_back=%d own=%d moved=%d unmapped=%d "
           "image_differs=%d at_mapped_a=%d at_pushed_a=%d at_mapped_b=%d at_pushed_b=%d done=%d push=%d count=%d grows=%d "
           "texels=%llu pushes=%llu\n", tst.cases, tst.mismatches, tst.compared, tst.raised, tst.handed_back, tst.own, tst.moved, tst.unmapped,
           tst.image_differs, tst.at[0], tst.at[1], tst.at[2], tst.at[3], tst.stop[0], tst.stop[1], tst.stop[2], tst.grows,
           tst.texels, tst.pushes);
    printf("recorded file %s: %u records read, %u of other functions, %u cut short at the end\n", path, n, other, partial);
    return st[0].mismatches == 0 && st[1].mismatches == 0 && st[0].unmapped == 0 && st[1].unmapped == 0 &&
           tst.mismatches == 0 && tst.unmapped == 0 ? 0 : 1;
}

/* ==== main ============================================================================================= */
int main(int argc, char **argv) {
    static const uint8_t dxt_head[6] = {0x81u, 0xecu, 0x98u, 0x00u, 0x00u, 0x00u}; /* sub esp, 0x98 */
    static const uint8_t cells_head[6] = {0x55u, 0x8bu, 0xecu, 0x83u, 0xe4u, 0xf8u}; /* push ebp; mov ebp, esp; and esp, -8 */
    static const uint8_t ret4[3] = {0xc2u, 0x04u, 0x00u}, retc[3] = {0xc2u, 0x0cu, 0x00u}, ret8[3] = {0xc2u, 0x08u, 0x00u};
    static const uint8_t tiles_head[8] = {0x83u, 0xecu, 0x10u, 0x53u, 0x8bu, 0x5cu, 0x24u, 0x18u}; /* sub esp, 0x10; push ebx; mov ebx, [esp+0x18] */
    static const uint8_t push_head[4] = {0x56u, 0x8bu, 0xf1u, 0x57u};                              /* push esi; mov esi, ecx; push edi */
    static const uint8_t table[16] = {0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u, 0xf0u, 0x41u};
    dxt_stats ds;
    cells_stats cst;
    tiles_stats tst;
    FILE *f;
    const char *cov, *cases = NULL;
    int iters = 20000, it;

    if (argc == 4 && strcmp(argv[2], "cases") == 0) {
        cases = argv[3];
    } else if (argc < 2 || argc > 3) {
        fprintf(stderr, "usage: %s <image.bin> [iterations per function]\n       %s <image.bin> cases <file>\n", argv[0],
                argv[0]);
        return 2;
    }
    if (argc == 3) {
        iters = atoi(argv[2]);
        if (iters <= 0) {
            fatal("bad iteration count '%s'", argv[2]);
        }
    }
    g_stack_top = commit_stack();
    f = fopen(argv[1], "rb");
    if (f == NULL) {
        fatal("cannot open %s", argv[1]);
    }
    map_fixed(DXT_ENTRY, TILES_HI, "0x1156a650 and 0x1156d710");
    map_fixed(CELLS_ENTRY, CELLS_END, "0x1018ce70");
    map_fixed(PUSH_LO, PUSH_HI, "0x100eaf40");
    map_fixed(DEVICE_PAGE, DEVICE_PAGE + 0x1000u, "the page of 0x120f5ccc");
    map_fixed(FREE_ENTRY, ALLOC_ENTRY + 6u, "0x100fcc50/0x100fcc80 stubs");
    map_fixed(TABLE_PAGE, TABLE_PAGE + 0x1000u, "image page 0x1173e000");
    read_image(f, DXT_ENTRY, DXT_END - DXT_ENTRY);
    read_image(f, CELLS_ENTRY, CELLS_END - CELLS_ENTRY);
    read_image(f, TABLE_PAGE, 0x1000u);
    read_image(f, TILES_LO, TILES_HI - TILES_LO);
    read_image(f, PUSH_LO, PUSH_HI - PUSH_LO);
    fclose(f);
    expect_bytes(DXT_ENTRY, dxt_head, 6u);
    expect_bytes(DXT_END - 3u, ret4, 3u);
    expect_bytes(CELLS_ENTRY, cells_head, 6u);
    expect_bytes(CELLS_END - 3u, retc, 3u);
    expect_bytes(TABLE_ADDR, table, 16u);
    expect_bytes(TILES_LO, tiles_head, 8u);
    expect_bytes(TILES_HI - 3u, ret8, 3u);
    expect_bytes(PUSH_LO, push_head, 4u);
    expect_bytes(PUSH_HI - 3u, ret4, 3u);
    memset(NATIVE_GP(DEVICE_PAGE), 0, 0x1000u);
    native_wr32(NATIVE_TILES_DEVICE, DEVICE_OBJ);
    native_wr32(DEVICE_OBJ, DEVICE_VT);
    native_wr32(DEVICE_VT + 0x9cu, (uint32_t)(uintptr_t)&seg_stop);
    put_stub(ALLOC_ENTRY, (uint32_t)(uintptr_t)&h_alloc);
    put_stub(FREE_ENTRY, (uint32_t)(uintptr_t)&h_free);
    FlushInstructionCache(GetCurrentProcess(), NULL, 0u);
    memcpy(g_table_pristine, NATIVE_GP(TABLE_PAGE), 4096u);

    /* Reserved, uncommitted space after the arena and the heap: a run-away store faults instead of landing in
     * harness memory. */
    g_arena = (uint8_t *)VirtualAlloc(NULL, ARENA_SIZE + 0x100000u, MEM_RESERVE, PAGE_NOACCESS);
    g_heap = (uint8_t *)VirtualAlloc(NULL, HEAP_SIZE + 0x100000u, MEM_RESERVE, PAGE_NOACCESS);
    if (g_arena == NULL || g_heap == NULL ||
        VirtualAlloc(g_arena, ARENA_SIZE + 0x1000u, MEM_COMMIT, PAGE_READWRITE) == NULL ||
        VirtualAlloc(g_heap, HEAP_SIZE, MEM_COMMIT, PAGE_READWRITE) == NULL) {
        fatal("cannot allocate the case arena");
    }
    g_snap = (uint8_t *)malloc(ARENA_SIZE);
    g_res = (uint8_t *)malloc(ARENA_SIZE);
    if (g_arena == NULL || g_heap == NULL || g_snap == NULL || g_res == NULL) {
        fatal("out of memory");
    }
    g_ar = (uint32_t)(uintptr_t)g_arena;

    if (AddVectoredExceptionHandler(1u, step_veh) == NULL) {
        fatal("AddVectoredExceptionHandler failed");
    }
    if (cases != NULL) {
        return run_cases(cases);
    }
    memset(&ds, 0, sizeof ds);
    memset(&cst, 0, sizeof cst);
    for (it = 0; it < iters; ++it) {
        dxt_case(it, &ds);
    }
    for (it = 0; it < iters; ++it) {
        cells_case_run(it, &cst);
    }
    memset(&tst, 0, sizeof tst);
    g_treg = (uint32_t)(uintptr_t)VirtualAlloc(NULL, TREG_SIZE + 0x10000u, MEM_RESERVE, PAGE_NOACCESS);
    if (g_treg == 0u || VirtualAlloc(NATIVE_GP(g_treg), TREG_SIZE, MEM_COMMIT, PAGE_READWRITE) == NULL) {
        fatal("cannot allocate the 0x1156d710 case block");
    }
    g_trun[0].lo = g_treg;
    g_trun[0].hi = g_treg + TREG_SIZE;
    g_trun[1].lo = (g_stack_top - 0x100u - TSTK_BELOW) & ~0xfu;
    g_trun[1].hi = g_stack_top + TSTK_ABOVE;
    for (it = 0; it < 2; ++it) {
        g_trun[it].snap = (uint8_t *)malloc(g_trun[it].hi - g_trun[it].lo);
        g_trun[it].res = (uint8_t *)malloc(g_trun[it].hi - g_trun[it].lo);
    }
    if (g_trun[0].snap == NULL || g_trun[0].res == NULL || g_trun[1].snap == NULL || g_trun[1].res == NULL) {
        fatal("out of memory");
    }
    for (it = 0; it < iters; ++it) {
        tiles_case(it, &tst);
    }
    printf("0x1156a650: %d cases, %d mismatches, %d compared (%d ran blocks: %llu blocks, %llu all transparent, "
           "%llu opaque pixels given index 3; %d src/dst overlap, %d zero width, %d begin>=end, %d width%%4!=0, "
           "%d begin%%4!=0, %d rows%%4!=0, %d bottom-up pitch, %d pitch<row), %d delegated (%d plan_make=0, "
           "%d check=0; %d of them from runnable inputs), single-stepped %d cases: %u of %u instructions reached\n",
           ds.cases, ds.mismatches, ds.compared, ds.with_blocks, ds.blocks, ds.transparent_blocks, ds.opaque_idx3,
           ds.overlap, ds.zero_width, ds.empty, ds.odd_width, ds.odd_begin, ds.odd_rows, ds.neg_pitch, ds.short_pitch,
           ds.deleg_plan + ds.deleg_check, ds.deleg_plan, ds.deleg_check, ds.deleg_unexpected, ds.stepped,
           cov_count(g_cov_dxt, sizeof g_cov_dxt), DXT_NINSN);
    printf("0x1018ce70: %d cases, %d mismatches, %d compared (%d no rows, %d no cells, %llu cells, %llu appends, "
           "%d with appends), %d delegated (%d ST7 in use, %d allocator, %d alias before the loop, %d aliasing slot, "
           "%d original raised; %d after writing slots), %d alias cases (%d delegated), %d x87 stack depth>=7, "
           "FCW 027f/007f/037f/0e7f/067f %d/%d/%d/%d/%d, single-stepped %d cases: %u of %u instructions reached\n",
           cst.cases, cst.mismatches, cst.compared, cst.rows0, cst.nocells, cst.cells, cst.hits, cst.with_hits,
           cst.deleg, cst.d_st7, cst.d_alloc, cst.d_upfront, cst.d_slot, cst.d_fault, cst.partial, cst.alias, cst.alias_deleg,
           cst.x87_full, cst.fcw_n[0], cst.fcw_n[1], cst.fcw_n[2], cst.fcw_n[3], cst.fcw_n[4], cst.stepped,
           cov_count(g_cov_cells, sizeof g_cov_cells), CELLS_NINSN);
    printf("0x1156d710: %d cases, %d mismatches, %d compared, %d where the original and the composition fault alike (from 0x1156d749/7fd/87c/93d %d/%d/%d/%d; ended at the last "
           "row %d, at a push %d, at a count %d; %d grew the array; %llu texels, %llu pushes made by the core), "
           "%d handed to the lifted body (declined at the resume point)\n", tst.cases, tst.mismatches, tst.compared, tst.raised,
           tst.at[0], tst.at[1], tst.at[2], tst.at[3], tst.stop[0], tst.stop[1], tst.stop[2], tst.grows, tst.texels,
           tst.pushes, tst.handed_back);
    cov = getenv("TEST_NATIVE32_COVERAGE"); /* optional: the reached instruction addresses, one per line */
    if (cov != NULL && cov[0] != '\0' && (f = fopen(cov, "w")) != NULL) {
        uint32_t a;
        for (a = 0u; a < sizeof g_cov_dxt; ++a) {
            if (g_cov_dxt[a]) {
                fprintf(f, "%08x\n", DXT_ENTRY + a);
            }
        }
        for (a = 0u; a < sizeof g_cov_cells; ++a) {
            if (g_cov_cells[a]) {
                fprintf(f, "%08x\n", CELLS_ENTRY + a);
            }
        }
        fclose(f);
    }
    return ds.mismatches == 0 && cst.mismatches == 0 && tst.mismatches == 0 ? 0 : 1;
}
