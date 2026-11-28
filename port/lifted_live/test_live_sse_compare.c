/*
 * test_live_sse_compare.c - live_sse.h's comiss / ucomiss / comisd / ucomisd helpers against the instructions.
 *
 * Built like a hot shard (scripts/lift/check_native.py: /O2 and fast_inc ahead of port/lifted_runtime) and run
 * on pairs of values that include quiet and signalling NaNs, infinities, zeros, denormals and ordinary numbers.
 * For each pair and instruction it compares ZF, PF, CF, OF, SF, AF and MXCSR (sticky flags cleared before) with
 * what the instruction itself leaves. Exit code 0 when everything agrees.
 */
#include "lift_rt.h"
#include "live_sse.h"

#include <stdio.h>
#include <windows.h>

/* movups xmm0, [rcx]; movups xmm1, [rcx+16]; <op> xmm0, xmm1; pushfq; pop rax; ret */
static const unsigned char k_head[] = {0x0f, 0x10, 0x01, 0x0f, 0x10, 0x49, 0x10};
static const unsigned char k_tail[] = {0x9c, 0x58, 0xc3};

typedef uint64_t (*flags_fn)(const void *operands);

typedef struct {
    const char *name;
    unsigned char op[4];
    unsigned op_len;
    int is_double;
    void (*helper)(lift_ctx *c, __m128i a, __m128i b);
} compare_op;

static void h_comiss(lift_ctx *c, __m128i a, __m128i b) { live_sse_comiss_v(c, _mm_castsi128_ps(a), _mm_castsi128_ps(b)); }
static void h_ucomiss(lift_ctx *c, __m128i a, __m128i b) { live_sse_ucomiss_v(c, _mm_castsi128_ps(a), _mm_castsi128_ps(b)); }
static void h_comisd(lift_ctx *c, __m128i a, __m128i b) { live_sse_comisd_v(c, _mm_castsi128_pd(a), _mm_castsi128_pd(b)); }
static void h_ucomisd(lift_ctx *c, __m128i a, __m128i b) { live_sse_ucomisd_v(c, _mm_castsi128_pd(a), _mm_castsi128_pd(b)); }

static const compare_op k_ops[] = {
    {"comiss", {0x0f, 0x2f, 0xc1}, 3u, 0, h_comiss},
    {"ucomiss", {0x0f, 0x2e, 0xc1}, 3u, 0, h_ucomiss},
    {"comisd", {0x66, 0x0f, 0x2f, 0xc1}, 4u, 1, h_comisd},
    {"ucomisd", {0x66, 0x0f, 0x2e, 0xc1}, 4u, 1, h_ucomisd},
};

static const uint32_t k_f32[] = {
    0x7fc00000u, 0xffc00001u, 0x7f800001u, 0x7fa00000u, /* QNaN, -QNaN, SNaN, SNaN */
    0x7f800000u, 0xff800000u, 0x00000000u, 0x80000000u, /* +inf, -inf, +0, -0 */
    0x00000001u, 0x807fffffu, 0x3f800000u, 0xbf800000u, /* denormals, 1, -1 */
    0x40000000u, 0x7f7fffffu, 0x3f800001u,               /* 2, FLT_MAX, 1 + ulp */
};
static const uint64_t k_f64[] = {
    0x7ff8000000000000ull, 0xfff8000000000001ull, 0x7ff0000000000001ull, 0x7ff4000000000000ull,
    0x7ff0000000000000ull, 0xfff0000000000000ull, 0x0000000000000000ull, 0x8000000000000000ull,
    0x0000000000000001ull, 0x800fffffffffffffull, 0x3ff0000000000000ull, 0xbff0000000000000ull,
    0x4000000000000000ull, 0x7fefffffffffffffull, 0x3ff0000000000001ull,
};

int main(void) {
    static lift_ctx c; /* only the flag fields are used */
    unsigned char *code = VirtualAlloc(NULL, 4096u, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    unsigned k, i, j, checked = 0u, bad = 0u;
    if (code == NULL) {
        fprintf(stderr, "VirtualAlloc failed\n");
        return 2;
    }
    for (k = 0u; k < sizeof k_ops / sizeof k_ops[0]; ++k) {
        const compare_op *op = &k_ops[k];
        unsigned n = op->is_double ? (unsigned)(sizeof k_f64 / sizeof k_f64[0]) : (unsigned)(sizeof k_f32 / sizeof k_f32[0]);
        unsigned char *p = code + 64u * k;
        memcpy(p, k_head, sizeof k_head);
        memcpy(p + sizeof k_head, op->op, op->op_len);
        memcpy(p + sizeof k_head + op->op_len, k_tail, sizeof k_tail);
        for (i = 0u; i < n; ++i) {
            for (j = 0u; j < n; ++j) {
                uint8_t operands[32];
                __m128i a, b;
                uint64_t hw;
                uint32_t hw_csr, sw_csr;
                memset(operands, 0, sizeof operands);
                if (op->is_double) {
                    memcpy(operands, &k_f64[i], 8u);
                    memcpy(operands + 16, &k_f64[j], 8u);
                } else {
                    memcpy(operands, &k_f32[i], 4u);
                    memcpy(operands + 16, &k_f32[j], 4u);
                }
                a = _mm_loadu_si128((const __m128i *)operands);
                b = _mm_loadu_si128((const __m128i *)(operands + 16));
                _mm_setcsr(0x1f80u);
                hw = ((flags_fn)(void *)p)(operands);
                hw_csr = _mm_getcsr();
                _mm_setcsr(0x1f80u);
                memset(&c.cf, 0x55, 7u); /* cf..df: any stale value must be overwritten (df excepted) */
                op->helper(&c, a, b);
                sw_csr = _mm_getcsr();
                _mm_setcsr(0x1f80u);
                ++checked;
                if (c.zf != ((hw >> 6) & 1u) || c.pf != ((hw >> 2) & 1u) || c.cf != (hw & 1u) || c.of != ((hw >> 11) & 1u) ||
                    c.sf != ((hw >> 7) & 1u) || c.af != ((hw >> 4) & 1u) || sw_csr != hw_csr) {
                    if (bad < 10u) {
                        printf("MISMATCH %s a=#%u b=#%u: hw zf=%u pf=%u cf=%u of=%u sf=%u af=%u mxcsr=%04x | helper zf=%u pf=%u cf=%u "
                               "of=%u sf=%u af=%u mxcsr=%04x\n",
                               op->name, i, j, (unsigned)((hw >> 6) & 1u), (unsigned)((hw >> 2) & 1u), (unsigned)(hw & 1u),
                               (unsigned)((hw >> 11) & 1u), (unsigned)((hw >> 7) & 1u), (unsigned)((hw >> 4) & 1u), hw_csr, c.zf,
                               c.pf, c.cf, c.of, c.sf, c.af, sw_csr);
                    }
                    ++bad;
                }
            }
        }
    }
    printf("live_sse compare helpers: %u cases, %u mismatches\n", checked, bad);
    return bad != 0u;
}
