/*
 * test_live_rt.c - the live runtime's own code (port/lifted_live/live_rt.c) against what it stands in for. No ledger
 * covers it (docs/lifted_tier.md, "Not covered by either ledger"). Built and run by scripts/lift/check_live_rt.py,
 * linked with live_rt.c and, with -DLIVE_RT_LEAFS, with the generated live_rt_leaves.c.
 *
 *     test_live_rt.exe [cases]     exit code 0 when every comparison agrees; cases: random cases per helper (20000)
 *
 * lock   live_lock_{xadd,inc,dec,or,and,cmpxchg,xchg}{8,16,32} against the host's LOCK-prefixed instruction (XCHG with
 *        memory locks without the prefix), run in a code thunk on a copy of the same memory under the same incoming
 *        flags. Compared: the register the code scripts/lift/live_ops.py emits writes (XADD's and XCHG's register
 *        operand, CMPXCHG's accumulator), the operand's cache line, CF PF AF ZF SF OF. The operand stays inside one
 *        cache line (a split lock can trap). Edge values pairwise, then random ones.
 * vex    live_vpxor(_m), live_vpcmpeq, live_vpmovmskb, live_vpermq, live_vpshufd, live_vmovdqu_{load,store,rr} and
 *        live_vzeroupper against the AVX2 instructions (intrinsics) on random registers and memory, 128 and 256 bits;
 *        a VEX.128 instruction zeroes bits 255:128 of its destination. Memory operands may straddle two guest pages
 *        that are not adjacent in host memory. Skipped without AVX2.
 * leave  lift_leave: the MXCSR and x87 control word in force when control leaves a function are in force where the
 *        runner resumes (longjmp would reload the ones setjmp saved).
 * stub   lift_stub_insn: CPUID (leaves 0, 1 and 7.0), RDTSC, RDTSCP and XGETBV write the registers the instructions
 *        write, with what the host gives on the same processor; any other kind raises the trap exception.
 * fault  live_access_fault through lift_r8/16/32 and lift_w32: an access inside mapped pages does not fault, one that
 *        straddles into an unmapped page faults at that page's first byte and writes nothing, one inside an
 *        unmapped page faults at its address.
 * leafs  each live_ops.INLINE_LEAFS snippet against the lifted callee entered through the call (return address
 *        pushed) and left through its ret, on the same registers, flags and memory: EAX..EDI, the flags image, the
 *        data pages and the stack at and above the final ESP, and that the callee returned to the pushed address.
 *        A case whose pointer is unmapped must fault in both at the same data address.
 */
#include <windows.h>
#include <immintrin.h>
#include <intrin.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "live.h"

/* What lifted.dll's generated objects define and live_rt.c's live_core_get and live_probe_set read: empty here. */
const lift_fn_entry lift_batch_fns[1] = {{0}};
const uint32_t lift_batch_fn_count = 0u;
const lift_thunk_desc lift_batch_thunks[1] = {{0}};
const uint32_t lift_batch_thunk_count = 0u;
const lift_fn_entry live_extra_fns[1] = {{0}};
const uint32_t live_extra_fn_count = 0u;
const lift_thunk_desc live_extra_thunks[1] = {{0}};
const uint32_t live_extra_thunk_count = 0u;
const live_range live_ranges[1] = {{0}};
const uint32_t live_range_count = 0u;
const uint32_t live_probe_addrs[1] = {0u};
const uint32_t live_probe_count = 0u;
volatile int64_t live_probe_hits[1];

#ifdef LIVE_RT_LEAFS
typedef struct live_rt_leaf {
    uint32_t entry;
    void (*lifted)(lift_ctx *c);  /* the callee's verified C (lifter.lift_function) */
    void (*snippet)(lift_ctx *c); /* what the live build puts in place of the call (live_ops.INLINE_LEAFS) */
} live_rt_leaf;
extern const live_rt_leaf live_rt_leafs[];
extern const uint32_t live_rt_leaf_count;
#endif

#define FL_MASK 0xd501u /* lift_flags_pack: SF ZF AF PF CF in bits 15, 14, 12, 10, 8, OF in bit 0 */
#define DATA_PAGE 0x20000u /* guest page numbers the tests map */
#define VEX_PAGE 0x20010u
#define FAULT_PAGE 0x20020u
#define LEAF_PAGE 0x20030u
#define STACK_PAGE 0x20040u
#define UNMAPPED 0x30000000u
#define RET_SENTINEL 0x7ffe0000u

static uint32_t g_rng = 0x2545f491u;
static uint64_t g_cases, g_failed;
static uint8_t *g_code; /* executable scratch page */
static uint8_t g_cov[64];

static uint32_t rnd(void) {
    g_rng ^= g_rng << 13;
    g_rng ^= g_rng >> 17;
    g_rng ^= g_rng << 5;
    return g_rng;
}

static const uint32_t k_edges[] = {
    0x00000000u, 0x00000001u, 0x00000002u, 0x00000003u, 0x0000000fu, 0x00000010u, 0x0000007fu, 0x00000080u,
    0x000000ffu, 0x00000100u, 0x00007fffu, 0x00008000u, 0x0000ffffu, 0x00010000u, 0x7fffffffu, 0x80000000u,
    0xffffffffu, 0xfffffffeu, 0x55555555u, 0xaaaaaaaau, 0x00ff00ffu, 0x80008080u, 0x7f7f7f7fu, 0xffff8000u,
    0xffffff80u, 0x000000feu, 0x0000fffeu, 0x40000000u, 0xc0000000u, 0x00004000u, 0x00000040u, 0x000000c0u,
};
#define N_EDGES (sizeof k_edges / sizeof k_edges[0])

static uint32_t operand(void) {
    uint32_t r = rnd();
    switch (r & 7u) {
    case 0u: return k_edges[(r >> 3) % N_EDGES];
    case 1u: return (r >> 3) & 0xffu;
    case 2u: return 0u - ((r >> 3) & 0xffu);
    default: return rnd();
    }
}

static int fail(const char *fmt, ...) {
    va_list ap;
    if (++g_failed <= 40u) {
        va_start(ap, fmt);
        printf("MISMATCH ");
        vprintf(fmt, ap);
        printf("\n");
        va_end(ap);
    }
    return 0;
}

static uint8_t *host_page(void) {
    uint8_t *p = VirtualAlloc(NULL, LM_PAGE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (p == NULL) {
        fprintf(stderr, "test_live_rt: out of memory\n");
        exit(2);
    }
    return p;
}

/* Guest pages first..first+n-1, each on a host page of its own (not adjacent unless contiguous is set). */
static uint8_t *map_pages(lift_ctx *c, uint32_t first, uint32_t n, int contiguous) {
    uint8_t *base = NULL;
    uint32_t k;
    if (contiguous) {
        base = VirtualAlloc(NULL, (SIZE_T)n * LM_PAGE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (base == NULL) {
            fprintf(stderr, "test_live_rt: out of memory\n");
            exit(2);
        }
    }
    for (k = 0u; k < n; ++k) {
        c->pt[first + k] = contiguous ? base + (size_t)k * LM_PAGE : host_page();
    }
    return base;
}

static void fill_page(lift_ctx *c, uint32_t pn) {
    uint32_t k;
    for (k = 0u; k < LM_PAGE; k += 4u) {
        uint32_t v = rnd();
        memcpy(c->pt[pn] + k, &v, 4u);
    }
}

/* ---- lock ----------------------------------------------------------------------------------------------------- */

typedef struct lock_io {
    uint32_t a, b, n, fl_in; /* eax, edx, ecx in; packed flags in */
    uint32_t ra, rb, rn, fl_out;
    uint64_t mem; /* host address of the operand */
} lock_io;
_Static_assert(offsetof(lock_io, mem) == 32u, "the thunk reads mem at r8+32");

typedef void (*lock_fn)(lock_io *io);

enum { OP_XADD, OP_INC, OP_DEC, OP_OR, OP_AND, OP_CMPXCHG, OP_XCHG, OP_COUNT };
static const char *const k_ops[OP_COUNT] = {"xadd", "inc", "dec", "or", "and", "cmpxchg", "xchg"};

/* The instruction on [r9], with edx the register operand and eax / ax / al CMPXCHG's accumulator. */
static size_t lock_insn(int op, uint32_t bits, uint8_t *out) {
    uint8_t *p = out;
    int b8 = bits == 8u;
    if (op != OP_XCHG) {
        *p++ = 0xf0; /* lock */
    }
    if (bits == 16u) {
        *p++ = 0x66;
    }
    *p++ = 0x41; /* REX.B: r9 */
    switch (op) {
    case OP_XADD: *p++ = 0x0f; *p++ = b8 ? 0xc0 : 0xc1; *p++ = 0x11; break;  /* xadd [r9], edx */
    case OP_INC: *p++ = b8 ? 0xfe : 0xff; *p++ = 0x01; break;                  /* inc [r9] */
    case OP_DEC: *p++ = b8 ? 0xfe : 0xff; *p++ = 0x09; break;                  /* dec [r9] */
    case OP_OR: *p++ = b8 ? 0x08 : 0x09; *p++ = 0x11; break;                   /* or [r9], edx */
    case OP_AND: *p++ = b8 ? 0x20 : 0x21; *p++ = 0x11; break;                  /* and [r9], edx */
    case OP_CMPXCHG: *p++ = 0x0f; *p++ = b8 ? 0xb0 : 0xb1; *p++ = 0x11; break; /* cmpxchg [r9], edx */
    default: *p++ = b8 ? 0x86 : 0x87; *p++ = 0x11; break;                      /* xchg [r9], edx */
    }
    return (size_t)(p - out);
}

/* host thunk: r8 = io; flags, eax, edx, ecx and r9 loaded; <insn>; outputs stored (as lift_flagtest.c's). */
static lock_fn lock_thunk(int op, uint32_t bits) {
    static const uint8_t pre[] = {
        0x49, 0x89, 0xc8,       /* mov r8, rcx */
        0x41, 0x8b, 0x40, 0x0c, /* mov eax, [r8+12] */
        0x04, 0x7f,             /* add al, 7fh      ; OF from bit 0 */
        0x9e,                   /* sahf */
        0x4d, 0x8b, 0x48, 0x20, /* mov r9, [r8+32] */
        0x41, 0x8b, 0x00,       /* mov eax, [r8] */
        0x41, 0x8b, 0x50, 0x04, /* mov edx, [r8+4] */
        0x41, 0x8b, 0x48, 0x08, /* mov ecx, [r8+8] */
    };
    static const uint8_t post[] = {
        0x41, 0x89, 0x40, 0x10, /* mov [r8+16], eax */
        0x41, 0x89, 0x50, 0x14, /* mov [r8+20], edx */
        0x41, 0x89, 0x48, 0x18, /* mov [r8+24], ecx */
        0x0f, 0x90, 0xc0,       /* seto al */
        0x9f,                   /* lahf */
        0x41, 0x89, 0x40, 0x1c, /* mov [r8+28], eax */
        0xc3,                   /* ret */
    };
    uint8_t *p = g_code;
    memcpy(p, pre, sizeof pre);
    p += sizeof pre;
    p += lock_insn(op, bits, p);
    memcpy(p, post, sizeof post);
    FlushInstructionCache(GetCurrentProcess(), g_code, 256u);
    return (lock_fn)(void *)g_code;
}

/* The helper as live_ops.py emits its call; returns the register value the emitted code then writes. */
static uint32_t lock_model(lift_ctx *c, int op, uint32_t bits, uint32_t addr, uint32_t src, uint32_t acc) {
    uint32_t d;
#define BY_BITS(name, args) (bits == 8u ? name##8 args : bits == 16u ? name##16 args : name##32 args)
    switch (op) {
    case OP_XADD: return BY_BITS(live_lock_xadd, (c, addr, src));
    case OP_INC: BY_BITS(live_lock_inc, (c, addr)); return 0u;
    case OP_DEC: BY_BITS(live_lock_dec, (c, addr)); return 0u;
    case OP_OR: BY_BITS(live_lock_or, (c, addr, src)); return 0u;
    case OP_AND: BY_BITS(live_lock_and, (c, addr, src)); return 0u;
    case OP_CMPXCHG:
        d = BY_BITS(live_lock_cmpxchg, (c, addr, acc, src));
        return c->zf ? acc : d; /* if (!c->zf) { <accumulator> = d } */
    default: return BY_BITS(live_lock_xchg, (c, addr, src));
    }
#undef BY_BITS
}

static int lock_case(lift_ctx *c, int op, uint32_t bits, uint32_t mem, uint32_t src, uint32_t acc, uint32_t fl,
                     uint8_t *ref_page) {
    uint32_t m = bits == 32u ? 0xffffffffu : (1u << bits) - 1u, bytes = bits / 8u;
    uint32_t line = (rnd() % 63u) * 64u, off = line + rnd() % (65u - bytes), addr = (DATA_PAGE << 12) + off, got;
    uint32_t want_reg, flags_model;
    lock_io io;
    uint32_t k;
    for (k = 0u; k < 64u; k += 4u) {
        uint32_t v = rnd();
        memcpy(c->pt[DATA_PAGE] + line + k, &v, 4u);
    }
    memcpy(c->pt[DATA_PAGE] + off, &mem, bytes);
    memcpy(ref_page + line, c->pt[DATA_PAGE] + line, 64u);
    memset(&io, 0, sizeof io);
    io.a = acc & m;
    io.b = src & m;
    io.n = rnd();
    io.fl_in = fl;
    io.mem = (uint64_t)(uintptr_t)(ref_page + off);
    lock_thunk(op, bits)(&io);
    lift_flags_unpack(c, fl);
    c->eip = 0x10001000u;
    got = lock_model(c, op, bits, addr, src & m, acc & m);
    flags_model = lift_flags_pack(c) & FL_MASK;
    want_reg = op == OP_CMPXCHG ? io.ra : io.rb;
    ++g_cases;
    if (memcmp(c->pt[DATA_PAGE] + line, ref_page + line, 64u) != 0) {
        uint32_t now = 0u, ref = 0u;
        memcpy(&now, c->pt[DATA_PAGE] + off, bytes);
        memcpy(&ref, ref_page + off, bytes);
        return fail("lock %s%u mem=%08x src=%08x acc=%08x flags=%04x: memory %08x, the instruction leaves %08x",
                    k_ops[op], bits, mem & m, src & m, acc & m, fl, now, ref);
    }
    if ((op == OP_XADD || op == OP_CMPXCHG || op == OP_XCHG) && (got & m) != (want_reg & m)) {
        return fail("lock %s%u mem=%08x src=%08x acc=%08x flags=%04x: register %08x, the instruction leaves %08x",
                    k_ops[op], bits, mem & m, src & m, acc & m, fl, got & m, want_reg & m);
    }
    if (flags_model != (io.fl_out & FL_MASK)) {
        return fail("lock %s%u mem=%08x src=%08x acc=%08x flags=%04x: flags %04x, the instruction leaves %04x",
                    k_ops[op], bits, mem & m, src & m, acc & m, fl, flags_model, io.fl_out & FL_MASK);
    }
    return 1;
}

static void test_lock(lift_ctx *c, uint32_t cases) {
    static const uint32_t k_flags[] = {0x0200u, FL_MASK | 0x0200u, 0x0300u, (FL_MASK & ~0x0100u) | 0x0200u};
    uint8_t *ref_page = host_page();
    int op;
    uint32_t bits, i, j, n;
    map_pages(c, DATA_PAGE, 1u, 0);
    for (op = 0; op < OP_COUNT; ++op) {
        for (bits = 8u; bits <= 32u; bits *= 2u) {
            uint64_t failed = g_failed, before = g_cases;
            for (i = 0u; i < N_EDGES; ++i) {
                for (j = 0u; j < N_EDGES; ++j) {
                    uint32_t acc = (i + j) & 1u ? k_edges[i] : k_edges[(i * 7u + j) % N_EDGES];
                    lock_case(c, op, bits, k_edges[i], k_edges[j], acc, k_flags[(i + j) & 3u], ref_page);
                }
            }
            for (n = 0u; n < cases; ++n) {
                uint32_t mem = operand(), acc = rnd() & 1u ? mem : operand();
                lock_case(c, op, bits, mem, operand(), acc, (rnd() & FL_MASK) | 0x200u, ref_page);
            }
            printf("lock    live_lock_%s%u: %llu cases, %llu mismatches\n", k_ops[op], bits,
                   (unsigned long long)(g_cases - before), (unsigned long long)(g_failed - failed));
        }
    }
}

/* ---- vex -------------------------------------------------------------------------------------------------------- */

#define PERMQ(i) case i: return _mm256_permute4x64_epi64(v, i);
#define SHUF256(i) case i: return _mm256_shuffle_epi32(v, i);
#define SHUF128(i) case i: return _mm_shuffle_epi32(v, i);
#define R4(X, b) X(b) X(b + 1) X(b + 2) X(b + 3)
#define R16(X, b) R4(X, b) R4(X, b + 4) R4(X, b + 8) R4(X, b + 12)
#define R64(X, b) R16(X, b) R16(X, b + 16) R16(X, b + 32) R16(X, b + 48)
#define R256(X) R64(X, 0) R64(X, 64) R64(X, 128) R64(X, 192)

static __m256i ref_permq(__m256i v, uint32_t imm) {
    switch (imm) { R256(PERMQ) }
    return v;
}
static __m256i ref_shuf256(__m256i v, uint32_t imm) {
    switch (imm) { R256(SHUF256) }
    return v;
}
static __m128i ref_shuf128(__m128i v, uint32_t imm) {
    switch (imm) { R256(SHUF128) }
    return v;
}

/* What a VEX.128 instruction leaves in the whole register: its result, bits 255:128 zeroed. */
static __m256i vex128(__m128i x) {
    return _mm256_zextsi128_si256(x);
}

static uint32_t vex_addr(uint32_t size) { /* inside VEX_PAGE, or straddling into the next guest page */
    return (VEX_PAGE << 12) + (rnd() & 1u ? LM_PAGE - (rnd() % size) - 1u : rnd() % (LM_PAGE - size));
}

static void vex_read(lift_ctx *c, uint32_t addr, uint8_t *out, uint32_t n) {
    uint32_t k;
    for (k = 0u; k < n; ++k) {
        out[k] = c->pt[(addr + k) >> 12][(addr + k) & (LM_PAGE - 1u)];
    }
}

static int vex_compare(lift_ctx *c, const __m256i *reg, const char *what, uint32_t size) {
    uint8_t got[32];
    uint32_t r;
    for (r = 0u; r < 8u; ++r) {
        uint32_t scratch = (VEX_PAGE << 12) + 2u * LM_PAGE - 64u; /* second page, clear of the operands */
        live_vmovdqu_store(c, scratch, r, 32u);
        vex_read(c, scratch, got, 32u);
        if (memcmp(got, &reg[r], 32u) != 0 || memcmp(c->xmm[r], &reg[r], 16u) != 0) {
            return fail("vex %s (%u bytes): ymm%u differs from the instruction's", what, size, r);
        }
    }
    return 1;
}

static void test_vex(lift_ctx *c, uint32_t cases) {
    __m256i reg[8];
    uint32_t n, r, k;
    uint64_t failed = g_failed, before = g_cases;
    int cpu[4];
    __cpuidex(cpu, 7, 0);
    if (((cpu[1] >> 5) & 1) == 0 || (_xgetbv(0) & 6u) != 6u) {
        printf("vex     SKIPPED: the host has no AVX2 the OS has enabled\n");
        return;
    }
    map_pages(c, VEX_PAGE, 2u, 0);
    fill_page(c, VEX_PAGE);
    fill_page(c, VEX_PAGE + 1u);
    for (r = 0u; r < 8u; ++r) { /* full registers from memory */
        uint32_t a = vex_addr(32u);
        uint8_t bytes[32];
        live_vmovdqu_load(c, r, a, 32u);
        vex_read(c, a, bytes, 32u);
        reg[r] = _mm256_loadu_si256((const __m256i *)bytes);
    }
    for (n = 0u; n < cases; ++n) {
        uint32_t d = rnd() & 7u, a = rnd() & 7u, b = rnd() & 7u, size = rnd() & 1u ? 32u : 16u, imm = rnd() & 0xffu;
        uint32_t kind = rnd() % 11u, addr = vex_addr(size);
        uint8_t bytes[32];
        __m256i m;
        const char *what = "";
        vex_read(c, addr, bytes, 32u);
        m = size == 32u ? _mm256_loadu_si256((const __m256i *)bytes) : vex128(_mm_loadu_si128((const __m128i *)bytes));
        ++g_cases;
        switch (kind) {
        case 0u:
            what = "vpxor";
            live_vpxor(c, d, a, b, size);
            reg[d] = size == 32u ? _mm256_xor_si256(reg[a], reg[b])
                                 : vex128(_mm_xor_si128(_mm256_castsi256_si128(reg[a]), _mm256_castsi256_si128(reg[b])));
            break;
        case 1u:
            what = "vpxor m";
            live_vpxor_m(c, d, a, addr, size);
            reg[d] = size == 32u ? _mm256_xor_si256(reg[a], m)
                                 : vex128(_mm_xor_si128(_mm256_castsi256_si128(reg[a]), _mm256_castsi256_si128(m)));
            break;
        case 2u:
        case 3u: {
            uint32_t elem = kind == 2u ? 1u : 2u;
            int is_mem = (int)(rnd() & 1u);
            __m256i y;
            __m128i x, xa;
            what = elem == 1u ? "vpcmpeqb" : "vpcmpeqw";
            if (rnd() & 1u) { /* the comparand: ymm a with a few bytes changed, so that lanes are equal and not */
                uint8_t alike[32];
                uint32_t flips = rnd() % 4u;
                memcpy(alike, &reg[a], 32u);
                while (flips-- != 0u) {
                    alike[rnd() % 32u] ^= (uint8_t)(1u + rnd() % 255u);
                }
                if (is_mem) {
                    for (k = 0u; k < size; ++k) {
                        c->pt[(addr + k) >> 12][(addr + k) & (LM_PAGE - 1u)] = alike[k];
                    }
                    m = size == 32u ? _mm256_loadu_si256((const __m256i *)alike) : vex128(_mm_loadu_si128((const __m128i *)alike));
                } else if (b != a) {
                    uint32_t scratch = (VEX_PAGE << 12) + 2u * LM_PAGE - 64u;
                    memcpy(c->pt[VEX_PAGE + 1u] + LM_PAGE - 64u, alike, 32u);
                    live_vmovdqu_load(c, b, scratch, 32u);
                    reg[b] = _mm256_loadu_si256((const __m256i *)alike);
                }
            }
            y = is_mem ? m : reg[b];
            x = _mm256_castsi256_si128(y);
            xa = _mm256_castsi256_si128(reg[a]);
            live_vpcmpeq(c, d, a, b, addr, is_mem, elem, size);
            if (size == 32u) {
                reg[d] = elem == 1u ? _mm256_cmpeq_epi8(reg[a], y) : _mm256_cmpeq_epi16(reg[a], y);
            } else {
                reg[d] = vex128(elem == 1u ? _mm_cmpeq_epi8(xa, x) : _mm_cmpeq_epi16(xa, x));
            }
            break;
        }
        case 4u: {
            uint32_t got = live_vpmovmskb(c, a, size);
            uint32_t want = size == 32u ? (uint32_t)_mm256_movemask_epi8(reg[a])
                                        : (uint32_t)_mm_movemask_epi8(_mm256_castsi256_si128(reg[a]));
            if (got != want) {
                fail("vex vpmovmskb (%u bytes) ymm%u: %08x, the instruction gives %08x", size, a, got, want);
            }
            continue;
        }
        case 5u:
            what = "vzeroupper";
            live_vzeroupper(c);
            for (r = 0u; r < 8u; ++r) {
                reg[r] = vex128(_mm256_castsi256_si128(reg[r]));
            }
            break;
        case 6u: {
            int is_mem = (int)(rnd() & 1u);
            uint8_t full[32];
            uint32_t a32 = vex_addr(32u);
            vex_read(c, a32, full, 32u);
            what = "vpermq";
            live_vpermq(c, d, a, a32, is_mem, imm);
            reg[d] = ref_permq(is_mem ? _mm256_loadu_si256((const __m256i *)full) : reg[a], imm);
            break;
        }
        case 7u: {
            int is_mem = (int)(rnd() & 1u);
            __m256i y = is_mem ? m : reg[a];
            what = "vpshufd";
            live_vpshufd(c, d, a, addr, is_mem, imm, size);
            reg[d] = size == 32u ? ref_shuf256(y, imm) : vex128(ref_shuf128(_mm256_castsi256_si128(y), imm));
            break;
        }
        case 8u: {
            uint8_t got[32], want[32];
            what = "vmovdqu store";
            live_vmovdqu_store(c, addr, a, size);
            vex_read(c, addr, got, size);
            memcpy(want, &reg[a], 32u);
            if (memcmp(got, want, size) != 0) {
                fail("vex vmovdqu store (%u bytes) ymm%u at %08x: memory differs from the instruction's", size, a, addr);
            }
            continue;
        }
        case 9u:
            what = "vmovdqu load";
            live_vmovdqu_load(c, d, addr, size);
            reg[d] = m;
            break;
        default:
            what = "vmovdqu rr";
            live_vmovdqu_rr(c, d, a, size);
            reg[d] = size == 32u ? reg[a] : vex128(_mm256_castsi256_si128(reg[a]));
            break;
        }
        if (!vex_compare(c, reg, what, size)) {
            /* resynchronise: the next cases compare against the helper's registers again */
            for (k = 0u; k < 8u; ++k) {
                uint8_t got[32];
                live_vmovdqu_store(c, (VEX_PAGE << 12) + 2u * LM_PAGE - 64u, k, 32u);
                vex_read(c, (VEX_PAGE << 12) + 2u * LM_PAGE - 64u, got, 32u);
                reg[k] = _mm256_loadu_si256((const __m256i *)got);
            }
        }
    }
    _mm256_zeroupper();
    printf("vex     live_v*: %llu cases, %llu mismatches\n", (unsigned long long)(g_cases - before),
           (unsigned long long)(g_failed - failed));
}

/* ---- leave ------------------------------------------------------------------------------------------------------ */

LIFT_THUNK(t_fnstcw) = {0xd9, 0x39, 0xc3}; /* fnstcw [rcx]; ret */
LIFT_THUNK(t_fldcw) = {0xd9, 0x29, 0xc3};  /* fldcw [rcx]; ret */

static void test_leave(lift_ctx *c) {
    static const uint32_t k_mxcsr[] = {0x1f80u, 0x3f80u, 0x5f80u, 0x7f80u, 0x9fc0u, 0x9f80u}; /* exceptions masked */
    static const uint16_t k_fcw[] = {0x027fu, 0x037fu, 0x067fu, 0x0a7fu, 0x0e7fu, 0x007fu};
    uint64_t failed = g_failed, before = g_cases;
    uint32_t i;
    for (i = 0u; i < sizeof k_mxcsr / sizeof k_mxcsr[0]; ++i) {
        volatile uint16_t fcw = k_fcw[i], got_fcw = 0u, host_fcw = 0x027fu;
        volatile uint32_t got_mxcsr;
        c->eip = 0x10001000u;
        if (setjmp(c->jb) == 0) {
            _mm_setcsr(k_mxcsr[i]);
            LIFT_TX(t_fldcw)((void *)&fcw);
            lift_leave(c);
        }
        got_mxcsr = _mm_getcsr();
        LIFT_TX(t_fnstcw)((void *)&got_fcw);
        _mm_setcsr(0x1f80u);
        LIFT_TX(t_fldcw)((void *)&host_fcw);
        ++g_cases;
        if ((got_mxcsr & ~0x3fu) != k_mxcsr[i] || got_fcw != fcw) {
            fail("leave: MXCSR %08x and FCW %04x before lift_leave, %08x and %04x after it", k_mxcsr[i], fcw,
                 got_mxcsr, got_fcw);
        }
    }
    printf("leave   lift_leave: %llu cases, %llu mismatches\n", (unsigned long long)(g_cases - before),
           (unsigned long long)(g_failed - failed));
}

/* ---- stub ------------------------------------------------------------------------------------------------------- */

static int stub_cpuid(lift_ctx *c, uint32_t leaf, uint32_t sub) {
    int r[4];
    c->r[LM_EAX] = leaf;
    c->r[LM_ECX] = sub;
    c->r[LM_EBX] = c->r[LM_EDX] = 0xdeadbeefu;
    lift_stub_insn(c, LM_INSN_CPUID);
    __cpuidex(r, (int)leaf, (int)sub);
    ++g_cases;
    if (c->r[LM_EAX] != (uint32_t)r[0] || c->r[LM_EBX] != (uint32_t)r[1] || c->r[LM_ECX] != (uint32_t)r[2] ||
        c->r[LM_EDX] != (uint32_t)r[3]) {
        return fail("stub CPUID %x.%x: %08x %08x %08x %08x, the instruction gives %08x %08x %08x %08x", leaf, sub,
                    c->r[LM_EAX], c->r[LM_EBX], c->r[LM_ECX], c->r[LM_EDX], r[0], r[1], r[2], r[3]);
    }
    return 1;
}

static void test_stub(lift_ctx *c) {
    uint64_t failed = g_failed, before = g_cases, t0, t1, tm;
    unsigned aux = 0u;
    int r[4];
    DWORD_PTR process = 0u, system = 0u, one = 1u;
    GetProcessAffinityMask(GetCurrentProcess(), &process, &system);
    while (one != 0u && (one & process) == 0u) {
        one <<= 1;
    }
    SetThreadAffinityMask(GetCurrentThread(), one); /* one processor: CPUID and RDTSCP answer per processor */
    Sleep(0);
    stub_cpuid(c, 0u, 0u);
    stub_cpuid(c, 1u, 0u);
    stub_cpuid(c, 7u, 0u);
    t0 = __rdtsc();
    lift_stub_insn(c, LM_INSN_RDTSC);
    t1 = __rdtsc();
    tm = ((uint64_t)c->r[LM_EDX] << 32) | c->r[LM_EAX];
    ++g_cases;
    if (tm < t0 || tm > t1) {
        fail("stub RDTSC: EDX:EAX %016llx, not between the host's %016llx and %016llx", tm, t0, t1);
    }
    t0 = __rdtscp(&aux);
    c->r[LM_ECX] = 0xdeadbeefu;
    lift_stub_insn(c, LM_INSN_RDTSCP);
    t1 = __rdtscp(&aux);
    tm = ((uint64_t)c->r[LM_EDX] << 32) | c->r[LM_EAX];
    ++g_cases;
    if (tm < t0 || tm > t1 || c->r[LM_ECX] != aux) {
        fail("stub RDTSCP: EDX:EAX %016llx ECX %08x, the host's %016llx..%016llx and %08x", tm, c->r[LM_ECX], t0, t1, aux);
    }
    __cpuidex(r, 1, 0);
    if ((r[2] >> 27) & 1) { /* OSXSAVE */
        uint64_t x = _xgetbv(0);
        c->r[LM_ECX] = 0u;
        lift_stub_insn(c, LM_INSN_XGETBV);
        ++g_cases;
        if (c->r[LM_EAX] != (uint32_t)x || c->r[LM_EDX] != (uint32_t)(x >> 32)) {
            fail("stub XGETBV 0: EDX:EAX %08x:%08x, the instruction gives %016llx", c->r[LM_EDX], c->r[LM_EAX], x);
        }
    }
    live_fp_enter(c); /* lift_exit restores the host state live_fp_enter saved */
    c->eip = 0x10001000u;
    ++g_cases;
    if (setjmp(c->jb) == 0) {
        lift_stub_insn(c, LM_INSN_TRAP);
        fail("stub kind %u returned", LM_INSN_TRAP);
    } else if (c->tkind != LM_T_EXC || c->tb != LM_X_TRAP || c->ta != 0x10001000u) {
        fail("stub kind %u: terminal %u at %08x class %u, not the trap exception", LM_INSN_TRAP, c->tkind, c->ta, c->tb);
    }
    SetThreadAffinityMask(GetCurrentThread(), process);
    printf("stub    lift_stub_insn: %llu cases, %llu mismatches\n", (unsigned long long)(g_cases - before),
           (unsigned long long)(g_failed - failed));
}

/* ---- fault ------------------------------------------------------------------------------------------------------ */

/* 0 when the access did not fault, else 1 with the faulting data address in *at. */
static int try_access(lift_ctx *c, uint32_t kind, uint32_t addr, uint32_t *at) {
    live_fp_enter(c);
    c->eip = 0x10002000u;
    c->tkind = 0u;
    if (setjmp(c->jb) == 0) {
        switch (kind) {
        case 1u: (void)lift_r8(c, addr); break;
        case 2u: (void)lift_r16(c, addr); break;
        case 4u: (void)lift_r32(c, addr); break;
        default: lift_w32(c, addr, 0x11223344u); break;
        }
        return 0;
    }
    *at = c->tb;
    return c->tkind == LM_T_FAULT ? 1 : 2;
}

static void test_fault(lift_ctx *c) {
    static const struct {
        uint32_t kind, addr; /* kind 1, 2, 4: read of that size; 0: a 4-byte write */
        int faults;
        uint32_t at;
    } k_cases[] = {
        {4u, (FAULT_PAGE << 12) + 0xff0u, 0, 0u},
        {4u, (FAULT_PAGE << 12) + 0xffcu, 0, 0u},
        {4u, (FAULT_PAGE << 12) + 0xffeu, 1, (FAULT_PAGE + 1u) << 12},
        {2u, (FAULT_PAGE << 12) + 0xfffu, 1, (FAULT_PAGE + 1u) << 12},
        {1u, ((FAULT_PAGE + 1u) << 12) + 4u, 1, ((FAULT_PAGE + 1u) << 12) + 4u},
        {0u, (FAULT_PAGE << 12) + 0xffdu, 1, (FAULT_PAGE + 1u) << 12},
        {0u, ((FAULT_PAGE + 1u) << 12) - 4u, 0, 0u},
    };
    uint64_t failed = g_failed, before = g_cases;
    uint32_t i;
    map_pages(c, FAULT_PAGE, 1u, 0); /* FAULT_PAGE + 1 stays unmapped */
    for (i = 0u; i < sizeof k_cases / sizeof k_cases[0]; ++i) {
        uint8_t before_bytes[8];
        uint32_t at = 0u;
        int got;
        fill_page(c, FAULT_PAGE);
        memcpy(before_bytes, c->pt[FAULT_PAGE] + LM_PAGE - 8u, 8u);
        got = try_access(c, k_cases[i].kind, k_cases[i].addr, &at);
        ++g_cases;
        if (got != k_cases[i].faults || (got && at != k_cases[i].at)) {
            fail("fault: %s of %u bytes at %08x: %s %08x, expected %s %08x", k_cases[i].kind ? "read" : "write",
                 k_cases[i].kind ? k_cases[i].kind : 4u, k_cases[i].addr, got ? "fault at" : "no fault", at,
                 k_cases[i].faults ? "a fault at" : "no fault", k_cases[i].at);
        } else if (got && memcmp(before_bytes, c->pt[FAULT_PAGE] + LM_PAGE - 8u, 8u) != 0) {
            fail("fault: the faulting write at %08x changed the mapped page", k_cases[i].addr);
        }
    }
    printf("fault   live_access_fault: %llu cases, %llu mismatches\n", (unsigned long long)(g_cases - before),
           (unsigned long long)(g_failed - failed));
}

/* ---- leafs ------------------------------------------------------------------------------------------------------ */

#ifdef LIVE_RT_LEAFS
typedef struct leaf_state {
    uint32_t r[8], eflags, eip;
    int end; /* 2 control left through ret, 0 the snippet ran through, 1 stopped (a fault) */
    uint32_t tkind, tb;
    uint8_t data[2][LM_PAGE], stack[2][LM_PAGE];
} leaf_state;

static void leaf_load(lift_ctx *c, const leaf_state *s) {
    memcpy(c->r, s->r, sizeof s->r);
    lift_eflags_set(c, s->eflags);
    memcpy(c->pt[LEAF_PAGE], s->data[0], LM_PAGE);
    memcpy(c->pt[LEAF_PAGE + 1u], s->data[1], LM_PAGE);
    memcpy(c->pt[STACK_PAGE], s->stack[0], LM_PAGE);
    memcpy(c->pt[STACK_PAGE + 1u], s->stack[1], LM_PAGE);
    c->cov = g_cov;
    c->steps = 0u;
    c->budget = c->limit = ~0ull;
    c->tkind = 0u;
    live_fp_enter(c);
}

static void leaf_save(const lift_ctx *c, leaf_state *s, int end) {
    memcpy(s->r, c->r, sizeof s->r);
    s->eflags = lift_eflags_get(c);
    s->eip = c->eip;
    s->end = end;
    s->tkind = c->tkind;
    s->tb = c->tb;
    memcpy(s->data[0], c->pt[LEAF_PAGE], LM_PAGE);
    memcpy(s->data[1], c->pt[LEAF_PAGE + 1u], LM_PAGE);
    memcpy(s->stack[0], c->pt[STACK_PAGE], LM_PAGE);
    memcpy(s->stack[1], c->pt[STACK_PAGE + 1u], LM_PAGE);
}

static void run_lifted(lift_ctx *c, const live_rt_leaf *leaf, leaf_state *out) {
    int j;
    lift_push32(c, RET_SENTINEL); /* the call */
    c->eip = leaf->entry;
    j = setjmp(c->jb);
    if (j == 0) {
        leaf->lifted(c);
        j = 3; /* a lifted function never returns */
    }
    leaf_save(c, out, j);
}

static void run_snippet(lift_ctx *c, const live_rt_leaf *leaf, leaf_state *out) {
    int j;
    c->eip = leaf->entry; /* only a fault's address (ta, not compared) depends on it */
    j = setjmp(c->jb);
    if (j == 0) {
        leaf->snippet(c);
    }
    leaf_save(c, out, j);
}

static uint32_t leaf_pointer(void) { /* mostly into the data pages (also across their boundary), else unmapped */
    return (rnd() & 7u) != 0u ? (LEAF_PAGE << 12) + rnd() % (2u * LM_PAGE - 12u) : UNMAPPED + (rnd() & 0xffcu);
}

static void test_leafs(lift_ctx *c, uint32_t cases) {
    static leaf_state init, lifted, snippet;
    uint32_t i, n;
    map_pages(c, LEAF_PAGE, 2u, 1);
    map_pages(c, STACK_PAGE, 2u, 1);
    for (i = 0u; i < live_rt_leaf_count; ++i) {
        const live_rt_leaf *leaf = &live_rt_leafs[i];
        uint64_t failed = g_failed, before = g_cases, faults = 0u;
        for (n = 0u; n < cases; ++n) {
            uint32_t k, esp = (STACK_PAGE << 12) + 0x1000u + (rnd() % 0x300u) * 4u;
            for (k = 0u; k < 8u; ++k) {
                init.r[k] = operand();
            }
            init.r[LM_ECX] = leaf_pointer();
            init.r[LM_ESP] = esp;
            init.eflags = (rnd() & 0xcd5u) | 0x2u; /* CF PF AF ZF SF DF OF */
            for (k = 0u; k < LM_PAGE; k += 4u) {
                uint32_t v[4] = {rnd(), rnd(), rnd(), rnd()};
                memcpy(init.data[0] + k, &v[0], 4u);
                memcpy(init.data[1] + k, &v[1], 4u);
                memcpy(init.stack[0] + k, &v[2], 4u);
                memcpy(init.stack[1] + k, &v[3], 4u);
            }
            { /* the argument the caller pushed: a pointer (as 0x1011fe30 takes) or a value */
                uint32_t arg = rnd() & 1u ? leaf_pointer() : operand(), off = esp - (STACK_PAGE << 12);
                memcpy(init.stack[off >> 12] + (off & (LM_PAGE - 1u)), &arg, 4u);
            }
            leaf_load(c, &init);
            run_lifted(c, leaf, &lifted);
            leaf_load(c, &init);
            run_snippet(c, leaf, &snippet);
            ++g_cases;
            if (lifted.end == 1 || snippet.end == 1) {
                ++faults;
                if (lifted.end != snippet.end || lifted.tkind != snippet.tkind || lifted.tb != snippet.tb) {
                    fail("leaf %08x ecx=%08x arg case %u: the callee ends %d (%u at %08x), the snippet %d (%u at %08x)",
                         leaf->entry, init.r[LM_ECX], n, lifted.end, lifted.tkind, lifted.tb, snippet.end,
                         snippet.tkind, snippet.tb);
                }
                continue;
            }
            if (lifted.end != 2 || lifted.eip != RET_SENTINEL || snippet.end != 0) {
                fail("leaf %08x case %u: the callee ends %d at %08x, the snippet %d", leaf->entry, n, lifted.end,
                     lifted.eip, snippet.end);
                continue;
            }
            if (memcmp(lifted.r, snippet.r, sizeof lifted.r) != 0 || lifted.eflags != snippet.eflags) {
                fail("leaf %08x case %u: eax..edi %08x %08x %08x %08x %08x %08x %08x %08x flags %08x after the call, "
                     "%08x %08x %08x %08x %08x %08x %08x %08x flags %08x after the snippet", leaf->entry, n,
                     lifted.r[0], lifted.r[1], lifted.r[2], lifted.r[3], lifted.r[4], lifted.r[5], lifted.r[6],
                     lifted.r[7], lifted.eflags, snippet.r[0], snippet.r[1], snippet.r[2], snippet.r[3], snippet.r[4],
                     snippet.r[5], snippet.r[6], snippet.r[7], snippet.eflags);
                continue;
            }
            {
                uint32_t live_off = lifted.r[LM_ESP] - (STACK_PAGE << 12);
                const uint8_t *a = &lifted.stack[0][0], *b = &snippet.stack[0][0];
                if (memcmp(lifted.data, snippet.data, sizeof lifted.data) != 0 ||
                    memcmp(a + live_off, b + live_off, 2u * LM_PAGE - live_off) != 0) {
                    fail("leaf %08x case %u: memory differs (data pages, or the stack at and above ESP %08x)",
                         leaf->entry, n, lifted.r[LM_ESP]);
                }
            }
        }
        printf("leafs   %08x inlined against the callee: %llu cases (%llu faulting), %llu mismatches\n", leaf->entry,
               (unsigned long long)(g_cases - before), (unsigned long long)faults,
               (unsigned long long)(g_failed - failed));
    }
}
#endif

int main(int argc, char **argv) {
    uint32_t cases = argc > 1 ? (uint32_t)strtoul(argv[1], NULL, 0) : 20000u;
    lift_ctx *c;
    setvbuf(stdout, NULL, _IONBF, 0);
    lift_pin_performance_cores(); /* the flag helpers model the performance cores (lift_rt.h) */
    g_code = VirtualAlloc(NULL, 4096u, MEM_RESERVE | MEM_COMMIT, PAGE_EXECUTE_READWRITE);
    c = lift_ctx_create();
    if (g_code == NULL || c == NULL) {
        fprintf(stderr, "test_live_rt: out of memory\n");
        return 2;
    }
    test_lock(c, cases);
    test_vex(c, cases * 4u);
    test_leave(c);
    test_stub(c);
    test_fault(c);
#ifdef LIVE_RT_LEAFS
    test_leafs(c, cases);
#else
    printf("leafs   SKIPPED: built without the generated callees\n");
#endif
    printf("test_live_rt: %llu cases, %llu mismatches\n", (unsigned long long)g_cases, (unsigned long long)g_failed);
    return g_failed != 0u;
}
