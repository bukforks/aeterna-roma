/*
 * live_sse.h - live-only inline SSE/SSE2 intrinsic helpers for lifted hot code.
 *
 * Included ONLY by generated live_hot_*.c shards in compile_core() (never
 * included in live_rt.c, live_main.c, or batch/trial code). Matches the
 * semantics of ops/thunks.py + lift_rt.c, including #GP alignment faults on
 * aligned 128-bit memory operands and page-fault atomicity on unmapped/straddling
 * accesses via lift_mptr / LIFT_MDONE().
 */
#ifndef ROME2_LIVE_SSE_H
#define ROME2_LIVE_SSE_H

#include <emmintrin.h>
#include <string.h>

/* ---- guest memory helpers -------------------------------------------------- */

static __forceinline __m128 live_sse_ld(const lift_ctx *c, uint32_t r) {
    return _mm_loadu_ps((const float *)c->xmm[r]);
}

static __forceinline void live_sse_st(lift_ctx *c, uint32_t r, __m128 v) {
    _mm_storeu_ps((float *)c->xmm[r], v);
}

static __forceinline __m128d live_sse_ld_pd(const lift_ctx *c, uint32_t r) {
    return _mm_loadu_pd((const double *)c->xmm[r]);
}

static __forceinline void live_sse_st_pd(lift_ctx *c, uint32_t r, __m128d v) {
    _mm_storeu_pd((double *)c->xmm[r], v);
}

static __forceinline __m128i live_sse_ld_si(const lift_ctx *c, uint32_t r) {
    return _mm_loadu_si128((const __m128i *)c->xmm[r]);
}

static __forceinline void live_sse_st_si(lift_ctx *c, uint32_t r, __m128i v) {
    _mm_storeu_si128((__m128i *)c->xmm[r], v);
}

static __forceinline __m128 live_sse_r32_ps(lift_ctx *c, uint32_t addr) {
    uint32_t u = lift_r32(c, addr);
    return _mm_castsi128_ps(_mm_cvtsi32_si128((int)u));
}

static __forceinline uint64_t live_sse_r64_u64(lift_ctx *c, uint32_t addr) {
    const uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    uint64_t v;
    if (p != NULL && off <= LM_PAGE - 8u) {
        memcpy(&v, p + off, 8u);
        return v;
    }
    memcpy(&v, lift_mptr(c, addr, 8u), 8u);
    return v;
}

static __forceinline void live_sse_w64_u64(lift_ctx *c, uint32_t addr, uint64_t v) {
    uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 8u) {
        memcpy(p + off, &v, 8u);
        return;
    }
    memcpy(lift_mptr(c, addr, 8u), &v, 8u);
    LIFT_MDONE();
}

static __forceinline __m128d live_sse_r64_pd(lift_ctx *c, uint32_t addr) {
    return _mm_castsi128_pd(_mm_cvtsi64_si128((long long)live_sse_r64_u64(c, addr)));
}

static __forceinline __m128 live_sse_r128_ps(lift_ctx *c, uint32_t addr) {
    const uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 16u) {
        return _mm_loadu_ps((const float *)(p + off));
    }
    return _mm_loadu_ps((const float *)lift_mptr(c, addr, 16u));
}

static __forceinline __m128 live_sse_r128_ps_a16(lift_ctx *c, uint32_t addr) {
    if ((addr & 15u) != 0u) {
        lift_fault_gp(c);
    }
    return live_sse_r128_ps(c, addr);
}

static __forceinline void live_sse_w128_ps(lift_ctx *c, uint32_t addr, __m128 v) {
    uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 16u) {
        _mm_storeu_ps((float *)(p + off), v);
        return;
    }
    _mm_storeu_ps((float *)lift_mptr(c, addr, 16u), v);
    LIFT_MDONE();
}

static __forceinline void live_sse_w128_ps_a16(lift_ctx *c, uint32_t addr, __m128 v) {
    if ((addr & 15u) != 0u) {
        lift_fault_gp(c);
    }
    live_sse_w128_ps(c, addr, v);
}

/* ---- moves ----------------------------------------------------------------- */

static __forceinline void live_sse_movss_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st(c, d, _mm_move_ss(live_sse_ld(c, d), live_sse_ld(c, s)));
}

static __forceinline void live_sse_movss_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, live_sse_r32_ps(c, addr));
}

static __forceinline void live_sse_movss_mr(lift_ctx *c, uint32_t addr, uint32_t s) {
    lift_w32(c, addr, (uint32_t)_mm_cvtsi128_si32(live_sse_ld_si(c, s)));
}

static __forceinline void live_sse_movsd_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st_pd(c, d, _mm_move_sd(live_sse_ld_pd(c, d), live_sse_ld_pd(c, s)));
}

static __forceinline void live_sse_movsd_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st_pd(c, d, live_sse_r64_pd(c, addr));
}

static __forceinline void live_sse_movsd_mr(lift_ctx *c, uint32_t addr, uint32_t s) {
    live_sse_w64_u64(c, addr, (uint64_t)_mm_cvtsi128_si64(live_sse_ld_si(c, s)));
}

static __forceinline void live_sse_mov128_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st(c, d, live_sse_ld(c, s));
}

static __forceinline void live_sse_mov128_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, live_sse_r128_ps(c, addr));
}

static __forceinline void live_sse_mov128_mr(lift_ctx *c, uint32_t addr, uint32_t s) {
    live_sse_w128_ps(c, addr, live_sse_ld(c, s));
}

static __forceinline void live_sse_mov128_rm_a16(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, live_sse_r128_ps_a16(c, addr));
}

static __forceinline void live_sse_mov128_mr_a16(lift_ctx *c, uint32_t addr, uint32_t s) {
    live_sse_w128_ps_a16(c, addr, live_sse_ld(c, s));
}

static __forceinline void live_sse_movd_xr(lift_ctx *c, uint32_t d, uint32_t val) {
    live_sse_st_si(c, d, _mm_cvtsi32_si128((int)val));
}

static __forceinline void live_sse_movd_xm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st_si(c, d, _mm_cvtsi32_si128((int)lift_r32(c, addr)));
}

static __forceinline uint32_t live_sse_movd_rx(const lift_ctx *c, uint32_t s) {
    return (uint32_t)_mm_cvtsi128_si32(live_sse_ld_si(c, s));
}

static __forceinline void live_sse_movd_mx(lift_ctx *c, uint32_t addr, uint32_t s) {
    lift_w32(c, addr, live_sse_movd_rx(c, s));
}

static __forceinline void live_sse_movq_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st_si(c, d, _mm_move_epi64(live_sse_ld_si(c, s)));
}

static __forceinline void live_sse_movq_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st_si(c, d, _mm_cvtsi64_si128((long long)live_sse_r64_u64(c, addr)));
}

static __forceinline void live_sse_movq_mr(lift_ctx *c, uint32_t addr, uint32_t s) {
    live_sse_w64_u64(c, addr, (uint64_t)_mm_cvtsi128_si64(live_sse_ld_si(c, s)));
}

/* ---- scalar single-precision (ss) ------------------------------------------ */

#define LIVE_SSE_SS_OP(name, intrin) \
    static __forceinline void live_sse_##name##_rr(lift_ctx *c, uint32_t d, uint32_t s) { \
        live_sse_st(c, d, intrin(live_sse_ld(c, d), live_sse_ld(c, s))); \
    } \
    static __forceinline void live_sse_##name##_rm(lift_ctx *c, uint32_t d, uint32_t addr) { \
        live_sse_st(c, d, intrin(live_sse_ld(c, d), live_sse_r32_ps(c, addr))); \
    }

LIVE_SSE_SS_OP(addss, _mm_add_ss)
LIVE_SSE_SS_OP(subss, _mm_sub_ss)
LIVE_SSE_SS_OP(mulss, _mm_mul_ss)
LIVE_SSE_SS_OP(divss, _mm_div_ss)
LIVE_SSE_SS_OP(minss, _mm_min_ss)
LIVE_SSE_SS_OP(maxss, _mm_max_ss)
#undef LIVE_SSE_SS_OP

static __forceinline void live_sse_sqrtss_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st(c, d, _mm_move_ss(live_sse_ld(c, d), _mm_sqrt_ss(live_sse_ld(c, s))));
}

static __forceinline void live_sse_sqrtss_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, _mm_move_ss(live_sse_ld(c, d), _mm_sqrt_ss(live_sse_r32_ps(c, addr))));
}

/* ---- scalar double-precision (sd) ------------------------------------------ */

#define LIVE_SSE_SD_OP(name, intrin) \
    static __forceinline void live_sse_##name##_rr(lift_ctx *c, uint32_t d, uint32_t s) { \
        live_sse_st_pd(c, d, intrin(live_sse_ld_pd(c, d), live_sse_ld_pd(c, s))); \
    } \
    static __forceinline void live_sse_##name##_rm(lift_ctx *c, uint32_t d, uint32_t addr) { \
        live_sse_st_pd(c, d, intrin(live_sse_ld_pd(c, d), live_sse_r64_pd(c, addr))); \
    }

LIVE_SSE_SD_OP(addsd, _mm_add_sd)
LIVE_SSE_SD_OP(subsd, _mm_sub_sd)
LIVE_SSE_SD_OP(mulsd, _mm_mul_sd)
LIVE_SSE_SD_OP(divsd, _mm_div_sd)
LIVE_SSE_SD_OP(minsd, _mm_min_sd)
LIVE_SSE_SD_OP(maxsd, _mm_max_sd)
LIVE_SSE_SD_OP(sqrtsd, _mm_sqrt_sd)
#undef LIVE_SSE_SD_OP

/* ---- packed 128-bit single-precision & bitwise ----------------------------- */

#define LIVE_SSE_PS_OP(name, intrin) \
    static __forceinline void live_sse_##name##_rr(lift_ctx *c, uint32_t d, uint32_t s) { \
        live_sse_st(c, d, intrin(live_sse_ld(c, d), live_sse_ld(c, s))); \
    } \
    static __forceinline void live_sse_##name##_rm(lift_ctx *c, uint32_t d, uint32_t addr) { \
        live_sse_st(c, d, intrin(live_sse_ld(c, d), live_sse_r128_ps_a16(c, addr))); \
    }

LIVE_SSE_PS_OP(addps, _mm_add_ps)
LIVE_SSE_PS_OP(subps, _mm_sub_ps)
LIVE_SSE_PS_OP(mulps, _mm_mul_ps)
LIVE_SSE_PS_OP(divps, _mm_div_ps)
LIVE_SSE_PS_OP(minps, _mm_min_ps)
LIVE_SSE_PS_OP(maxps, _mm_max_ps)
LIVE_SSE_PS_OP(xorps, _mm_xor_ps)
LIVE_SSE_PS_OP(andps, _mm_and_ps)
LIVE_SSE_PS_OP(orps, _mm_or_ps)
LIVE_SSE_PS_OP(andnps, _mm_andnot_ps)
#undef LIVE_SSE_PS_OP

static __forceinline void live_sse_sqrtps_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st(c, d, _mm_sqrt_ps(live_sse_ld(c, s)));
}

static __forceinline void live_sse_sqrtps_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, _mm_sqrt_ps(live_sse_r128_ps_a16(c, addr)));
}

#define LIVE_SSE_PD_BIT(name, intrin) \
    static __forceinline void live_sse_##name##_rr(lift_ctx *c, uint32_t d, uint32_t s) { \
        live_sse_st_pd(c, d, intrin(live_sse_ld_pd(c, d), live_sse_ld_pd(c, s))); \
    } \
    static __forceinline void live_sse_##name##_rm(lift_ctx *c, uint32_t d, uint32_t addr) { \
        live_sse_st_pd(c, d, intrin(live_sse_ld_pd(c, d), _mm_castps_pd(live_sse_r128_ps_a16(c, addr)))); \
    }

LIVE_SSE_PD_BIT(xorpd, _mm_xor_pd)
LIVE_SSE_PD_BIT(andpd, _mm_and_pd)
LIVE_SSE_PD_BIT(orpd, _mm_or_pd)
LIVE_SSE_PD_BIT(andnpd, _mm_andnot_pd)
#undef LIVE_SSE_PD_BIT

#define LIVE_SSE_SI_BIT(name, intrin) \
    static __forceinline void live_sse_##name##_rr(lift_ctx *c, uint32_t d, uint32_t s) { \
        live_sse_st_si(c, d, intrin(live_sse_ld_si(c, d), live_sse_ld_si(c, s))); \
    } \
    static __forceinline void live_sse_##name##_rm(lift_ctx *c, uint32_t d, uint32_t addr) { \
        live_sse_st_si(c, d, intrin(live_sse_ld_si(c, d), _mm_castps_si128(live_sse_r128_ps_a16(c, addr)))); \
    }

LIVE_SSE_SI_BIT(pxor, _mm_xor_si128)
LIVE_SSE_SI_BIT(pand, _mm_and_si128)
LIVE_SSE_SI_BIT(por, _mm_or_si128)
LIVE_SSE_SI_BIT(pandn, _mm_andnot_si128)
#undef LIVE_SSE_SI_BIT

/* ---- comparisons (comiss / ucomiss / comisd / ucomisd) ---------------------
 * The instructions set ZF, PF, CF = 1, 1, 1 when the operands are unordered, else ZF = (a == b), PF = 0,
 * CF = (a < b). MSVC's _mm_[u]comi* intrinsics return the IEEE result instead (0 for == and < when
 * unordered), so the unordered case comes from cmpunord, a quiet compare: it raises no MXCSR flag that the
 * [u]comi instructions on the same operands do not raise already. */

static __forceinline void live_sse_comiss_v(lift_ctx *c, __m128 a, __m128 b) {
    uint8_t un = (uint8_t)(_mm_movemask_ps(_mm_cmpunord_ss(a, b)) & 1);
    c->zf = (uint8_t)(un | (uint8_t)_mm_comieq_ss(a, b));
    c->cf = (uint8_t)(un | (uint8_t)_mm_comilt_ss(a, b));
    c->pf = un;
    c->of = 0u;
    c->af = 0u;
    c->sf = 0u;
}

static __forceinline void live_sse_ucomiss_v(lift_ctx *c, __m128 a, __m128 b) {
    uint8_t un = (uint8_t)(_mm_movemask_ps(_mm_cmpunord_ss(a, b)) & 1);
    c->zf = (uint8_t)(un | (uint8_t)_mm_ucomieq_ss(a, b));
    c->cf = (uint8_t)(un | (uint8_t)_mm_ucomilt_ss(a, b));
    c->pf = un;
    c->of = 0u;
    c->af = 0u;
    c->sf = 0u;
}

static __forceinline void live_sse_comisd_v(lift_ctx *c, __m128d a, __m128d b) {
    uint8_t un = (uint8_t)(_mm_movemask_pd(_mm_cmpunord_sd(a, b)) & 1);
    c->zf = (uint8_t)(un | (uint8_t)_mm_comieq_sd(a, b));
    c->cf = (uint8_t)(un | (uint8_t)_mm_comilt_sd(a, b));
    c->pf = un;
    c->of = 0u;
    c->af = 0u;
    c->sf = 0u;
}

static __forceinline void live_sse_ucomisd_v(lift_ctx *c, __m128d a, __m128d b) {
    uint8_t un = (uint8_t)(_mm_movemask_pd(_mm_cmpunord_sd(a, b)) & 1);
    c->zf = (uint8_t)(un | (uint8_t)_mm_ucomieq_sd(a, b));
    c->cf = (uint8_t)(un | (uint8_t)_mm_ucomilt_sd(a, b));
    c->pf = un;
    c->of = 0u;
    c->af = 0u;
    c->sf = 0u;
}

static __forceinline void live_sse_comiss_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_comiss_v(c, live_sse_ld(c, d), live_sse_ld(c, s));
}

static __forceinline void live_sse_comiss_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_comiss_v(c, live_sse_ld(c, d), live_sse_r32_ps(c, addr));
}

static __forceinline void live_sse_ucomiss_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_ucomiss_v(c, live_sse_ld(c, d), live_sse_ld(c, s));
}

static __forceinline void live_sse_ucomiss_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_ucomiss_v(c, live_sse_ld(c, d), live_sse_r32_ps(c, addr));
}

static __forceinline void live_sse_comisd_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_comisd_v(c, live_sse_ld_pd(c, d), live_sse_ld_pd(c, s));
}

static __forceinline void live_sse_comisd_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_comisd_v(c, live_sse_ld_pd(c, d), live_sse_r64_pd(c, addr));
}

static __forceinline void live_sse_ucomisd_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_ucomisd_v(c, live_sse_ld_pd(c, d), live_sse_ld_pd(c, s));
}

static __forceinline void live_sse_ucomisd_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_ucomisd_v(c, live_sse_ld_pd(c, d), live_sse_r64_pd(c, addr));
}

/* ---- conversions ----------------------------------------------------------- */

static __forceinline void live_sse_cvtsi2ss_xr(lift_ctx *c, uint32_t d, uint32_t val) {
    live_sse_st(c, d, _mm_cvtsi32_ss(live_sse_ld(c, d), (int32_t)val));
}

static __forceinline void live_sse_cvtsi2ss_xm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_cvtsi2ss_xr(c, d, lift_r32(c, addr));
}

static __forceinline void live_sse_cvtsi2sd_xr(lift_ctx *c, uint32_t d, uint32_t val) {
    live_sse_st_pd(c, d, _mm_cvtsi32_sd(live_sse_ld_pd(c, d), (int32_t)val));
}

static __forceinline void live_sse_cvtsi2sd_xm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_cvtsi2sd_xr(c, d, lift_r32(c, addr));
}

static __forceinline uint32_t live_sse_cvttss2si_rx(const lift_ctx *c, uint32_t s) {
    return (uint32_t)_mm_cvttss_si32(live_sse_ld(c, s));
}

static __forceinline uint32_t live_sse_cvttss2si_rm(lift_ctx *c, uint32_t addr) {
    return (uint32_t)_mm_cvttss_si32(live_sse_r32_ps(c, addr));
}

static __forceinline uint32_t live_sse_cvtss2si_rx(const lift_ctx *c, uint32_t s) {
    return (uint32_t)_mm_cvtss_si32(live_sse_ld(c, s));
}

static __forceinline uint32_t live_sse_cvtss2si_rm(lift_ctx *c, uint32_t addr) {
    return (uint32_t)_mm_cvtss_si32(live_sse_r32_ps(c, addr));
}

static __forceinline uint32_t live_sse_cvttsd2si_rx(const lift_ctx *c, uint32_t s) {
    return (uint32_t)_mm_cvttsd_si32(live_sse_ld_pd(c, s));
}

static __forceinline uint32_t live_sse_cvttsd2si_rm(lift_ctx *c, uint32_t addr) {
    return (uint32_t)_mm_cvttsd_si32(live_sse_r64_pd(c, addr));
}

static __forceinline uint32_t live_sse_cvtsd2si_rx(const lift_ctx *c, uint32_t s) {
    return (uint32_t)_mm_cvtsd_si32(live_sse_ld_pd(c, s));
}

static __forceinline uint32_t live_sse_cvtsd2si_rm(lift_ctx *c, uint32_t addr) {
    return (uint32_t)_mm_cvtsd_si32(live_sse_r64_pd(c, addr));
}

static __forceinline void live_sse_cvtss2sd_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st_pd(c, d, _mm_cvtss_sd(live_sse_ld_pd(c, d), live_sse_ld(c, s)));
}

static __forceinline void live_sse_cvtss2sd_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st_pd(c, d, _mm_cvtss_sd(live_sse_ld_pd(c, d), live_sse_r32_ps(c, addr)));
}

static __forceinline void live_sse_cvtsd2ss_rr(lift_ctx *c, uint32_t d, uint32_t s) {
    live_sse_st(c, d, _mm_cvtsd_ss(live_sse_ld(c, d), live_sse_ld_pd(c, s)));
}

static __forceinline void live_sse_cvtsd2ss_rm(lift_ctx *c, uint32_t d, uint32_t addr) {
    live_sse_st(c, d, _mm_cvtsd_ss(live_sse_ld(c, d), live_sse_r64_pd(c, addr)));
}

/* ---- shuffles (macro wrappers for compile-time immediate intrinsics) ------- */

#define LIVE_SSE_SHUFPS_RR(c, d, s, imm) \
    live_sse_st((c), (d), _mm_shuffle_ps(live_sse_ld((c), (d)), live_sse_ld((c), (s)), (imm)))

#define LIVE_SSE_SHUFPS_RM(c, d, addr, imm) \
    live_sse_st((c), (d), _mm_shuffle_ps(live_sse_ld((c), (d)), live_sse_r128_ps_a16((c), (addr)), (imm)))

#define LIVE_SSE_PSHUFD_RR(c, d, s, imm) \
    live_sse_st_si((c), (d), _mm_shuffle_epi32(live_sse_ld_si((c), (s)), (imm)))

#define LIVE_SSE_PSHUFD_RM(c, d, addr, imm) \
    live_sse_st_si((c), (d), _mm_shuffle_epi32(_mm_castps_si128(live_sse_r128_ps_a16((c), (addr))), (imm)))

#endif /* ROME2_LIVE_SSE_H */
