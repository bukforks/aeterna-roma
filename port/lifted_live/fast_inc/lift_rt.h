/*
 * fast_inc/lift_rt.h - live-only inline fast paths for lifted batch code.
 *
 * Included ahead of port/lifted_runtime/ when compiling generated C in compile_core()
 * only (never for live_rt.c or live_main.c). Logic matches port/lifted_runtime/lift_rt.c
 * byte-for-byte, including undefined P-core flag rules and fault atomicity.
 */
#ifndef ROME2_LIVE_FAST_LIFT_RT_H
#define ROME2_LIVE_FAST_LIFT_RT_H

#include "../../lifted_runtime/lift_rt.h"

#include <string.h>

static __forceinline uint32_t live_fast_r8(lift_ctx *c, uint32_t addr) {
    const uint8_t *p = c->pt[addr >> 12];
    if (p != NULL) {
        return p[addr & (LM_PAGE - 1u)];
    }
    return (lift_r8)(c, addr);
}

static __forceinline uint32_t live_fast_r16(lift_ctx *c, uint32_t addr) {
    const uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 2u) {
        uint16_t v;
        memcpy(&v, p + off, 2u);
        return v;
    }
    return (lift_r16)(c, addr);
}

static __forceinline uint32_t live_fast_r32(lift_ctx *c, uint32_t addr) {
    const uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 4u) {
        uint32_t v;
        memcpy(&v, p + off, 4u);
        return v;
    }
    return (lift_r32)(c, addr);
}

static __forceinline void live_fast_w8(lift_ctx *c, uint32_t addr, uint32_t v) {
    uint8_t *p = c->pt[addr >> 12];
    if (p != NULL) {
        p[addr & (LM_PAGE - 1u)] = (uint8_t)v;
        return;
    }
    (lift_w8)(c, addr, v);
}

static __forceinline void live_fast_w16(lift_ctx *c, uint32_t addr, uint32_t v) {
    uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 2u) {
        uint16_t w = (uint16_t)v;
        memcpy(p + off, &w, 2u);
        return;
    }
    (lift_w16)(c, addr, v);
}

static __forceinline void live_fast_w32(lift_ctx *c, uint32_t addr, uint32_t v) {
    uint8_t *p = c->pt[addr >> 12];
    uint32_t off = addr & (LM_PAGE - 1u);
    if (p != NULL && off <= LM_PAGE - 4u) {
        memcpy(p + off, &v, 4u);
        return;
    }
    (lift_w32)(c, addr, v);
}

static __forceinline void live_fast_push32(lift_ctx *c, uint32_t v) {
    uint32_t sp = c->r[LM_ESP] - 4u;
    live_fast_w32(c, sp, v);
    c->r[LM_ESP] = sp;
}

static __forceinline uint32_t live_fast_pop32(lift_ctx *c) {
    uint32_t v = live_fast_r32(c, c->r[LM_ESP]);
    c->r[LM_ESP] += 4u;
    return v;
}

static __forceinline uint32_t live_fast_mask_of(uint32_t bits) {
    return bits == 32u ? 0xffffffffu : ((1u << bits) - 1u);
}

static __forceinline uint8_t live_fast_parity8(uint32_t x) {
    x ^= x >> 4;
    return (uint8_t)((0x9669u >> (x & 15u)) & 1u);
}

static __forceinline void live_fast_set_szp(lift_ctx *c, uint32_t r, uint32_t bits) {
    c->zf = (uint8_t)(r == 0u);
    c->sf = (uint8_t)((r >> (bits - 1u)) & 1u);
    c->pf = live_fast_parity8(r);
}

static __forceinline uint32_t live_fast_add_n(lift_ctx *c, uint32_t a, uint32_t b, uint32_t carry, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits), r;
    uint64_t wide;
    a &= m;
    b &= m;
    wide = (uint64_t)a + b + carry;
    r = (uint32_t)wide & m;
    c->cf = (uint8_t)((wide >> bits) & 1u);
    c->af = (uint8_t)(((a ^ b ^ r) >> 4) & 1u);
    c->of = (uint8_t)((((a ^ r) & (b ^ r)) >> (bits - 1u)) & 1u);
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_sub_n(lift_ctx *c, uint32_t a, uint32_t b, uint32_t borrow, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits), r;
    uint64_t wide;
    a &= m;
    b &= m;
    wide = (uint64_t)a - b - borrow;
    r = (uint32_t)wide & m;
    c->cf = (uint8_t)(wide >> 63);
    c->af = (uint8_t)(((a ^ b ^ r) >> 4) & 1u);
    c->of = (uint8_t)((((a ^ b) & (a ^ r)) >> (bits - 1u)) & 1u);
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_logic_n(lift_ctx *c, uint32_t r, uint32_t bits) {
    r &= live_fast_mask_of(bits);
    c->cf = 0u;
    c->of = 0u;
    c->af = 0u;
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_inc_n(lift_ctx *c, uint32_t a, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits);
    uint32_t r = (a + 1u) & m;
    c->af = (uint8_t)((r & 15u) == 0u);
    c->of = (uint8_t)(r == (1u << (bits - 1u)));
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_dec_n(lift_ctx *c, uint32_t a, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits);
    uint32_t r = (a - 1u) & m;
    c->af = (uint8_t)((r & 15u) == 15u);
    c->of = (uint8_t)(r == (m >> 1));
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_shl_n(lift_ctx *c, uint32_t a, uint32_t n, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits), r;
    uint64_t wide;
    a &= m;
    n &= 31u;
    if (n == 0u) {
        return a;
    }
    wide = (uint64_t)a << n;
    r = (uint32_t)wide & m;
    c->cf = (uint8_t)((wide >> bits) & 1u);
    c->of = (uint8_t)(((a >> (bits - 1u)) ^ (a >> (bits - 2u))) & 1u);
    c->af = 0u;
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_shr_n(lift_ctx *c, uint32_t a, uint32_t n, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits), r;
    a &= m;
    n &= 31u;
    if (n == 0u) {
        return a;
    }
    r = a >> n;
    c->cf = (uint8_t)((a >> (n - 1u)) & 1u);
    c->of = (uint8_t)((a >> (bits - 1u)) & 1u);
    c->af = 0u;
    live_fast_set_szp(c, r, bits);
    return r;
}

static __forceinline uint32_t live_fast_sar_n(lift_ctx *c, uint32_t a, uint32_t n, uint32_t bits) {
    uint32_t m = live_fast_mask_of(bits), r;
    int64_t wide;
    a &= m;
    n &= 31u;
    if (n == 0u) {
        return a;
    }
    wide = (int64_t)((uint64_t)a << (64u - bits)) >> (64u - bits);
    r = (uint32_t)(wide >> n) & m;
    c->cf = (uint8_t)((wide >> (n - 1u)) & 1);
    c->of = 0u;
    c->af = 0u;
    live_fast_set_szp(c, r, bits);
    return r;
}

#define LIVE_FAST_BINARY(name, expr) \
    static __forceinline uint32_t live_fast_##name##8(lift_ctx *c, uint32_t a, uint32_t b) { enum { BITS = 8 }; return expr; } \
    static __forceinline uint32_t live_fast_##name##16(lift_ctx *c, uint32_t a, uint32_t b) { enum { BITS = 16 }; return expr; } \
    static __forceinline uint32_t live_fast_##name##32(lift_ctx *c, uint32_t a, uint32_t b) { enum { BITS = 32 }; return expr; }

#define LIVE_FAST_UNARY(name, expr) \
    static __forceinline uint32_t live_fast_##name##8(lift_ctx *c, uint32_t a) { enum { BITS = 8 }; return expr; } \
    static __forceinline uint32_t live_fast_##name##16(lift_ctx *c, uint32_t a) { enum { BITS = 16 }; return expr; } \
    static __forceinline uint32_t live_fast_##name##32(lift_ctx *c, uint32_t a) { enum { BITS = 32 }; return expr; }

LIVE_FAST_BINARY(add, live_fast_add_n(c, a, b, 0u, BITS))
LIVE_FAST_BINARY(adc, live_fast_add_n(c, a, b, c->cf, BITS))
LIVE_FAST_BINARY(sub, live_fast_sub_n(c, a, b, 0u, BITS))
LIVE_FAST_BINARY(sbb, live_fast_sub_n(c, a, b, c->cf, BITS))
LIVE_FAST_UNARY(logic, live_fast_logic_n(c, a, BITS))
LIVE_FAST_UNARY(inc, live_fast_inc_n(c, a, BITS))
LIVE_FAST_UNARY(dec, live_fast_dec_n(c, a, BITS))
LIVE_FAST_UNARY(neg, live_fast_sub_n(c, 0u, a, 0u, BITS))
LIVE_FAST_BINARY(shl, live_fast_shl_n(c, a, b, BITS))
LIVE_FAST_BINARY(shr, live_fast_shr_n(c, a, b, BITS))
LIVE_FAST_BINARY(sar, live_fast_sar_n(c, a, b, BITS))

#undef LIVE_FAST_BINARY
#undef LIVE_FAST_UNARY

static __forceinline void live_fast_sahf(lift_ctx *c, uint32_t ah) {
    c->cf = (uint8_t)(ah & 1u);
    c->pf = (uint8_t)((ah >> 2) & 1u);
    c->af = (uint8_t)((ah >> 4) & 1u);
    c->zf = (uint8_t)((ah >> 6) & 1u);
    c->sf = (uint8_t)((ah >> 7) & 1u);
}

static __forceinline uint32_t live_fast_flags_pack(const lift_ctx *c) {
    return ((uint32_t)c->sf << 15) | ((uint32_t)c->zf << 14) | ((uint32_t)c->af << 12) | ((uint32_t)c->pf << 10) |
           0x200u | ((uint32_t)c->cf << 8) | c->of;
}

static __forceinline void live_fast_flags_unpack(lift_ctx *c, uint32_t ax) {
    live_fast_sahf(c, ax >> 8);
    c->of = (uint8_t)(ax & 1u);
}

#define lift_r8(c, a) live_fast_r8((c), (a))
#define lift_r16(c, a) live_fast_r16((c), (a))
#define lift_r32(c, a) live_fast_r32((c), (a))
#define lift_w8(c, a, v) live_fast_w8((c), (a), (v))
#define lift_w16(c, a, v) live_fast_w16((c), (a), (v))
#define lift_w32(c, a, v) live_fast_w32((c), (a), (v))
#define lift_push32(c, v) live_fast_push32((c), (v))
#define lift_pop32(c) live_fast_pop32((c))

#define lift_add8(c, a, b) live_fast_add8((c), (a), (b))
#define lift_add16(c, a, b) live_fast_add16((c), (a), (b))
#define lift_add32(c, a, b) live_fast_add32((c), (a), (b))
#define lift_adc8(c, a, b) live_fast_adc8((c), (a), (b))
#define lift_adc16(c, a, b) live_fast_adc16((c), (a), (b))
#define lift_adc32(c, a, b) live_fast_adc32((c), (a), (b))
#define lift_sub8(c, a, b) live_fast_sub8((c), (a), (b))
#define lift_sub16(c, a, b) live_fast_sub16((c), (a), (b))
#define lift_sub32(c, a, b) live_fast_sub32((c), (a), (b))
#define lift_sbb8(c, a, b) live_fast_sbb8((c), (a), (b))
#define lift_sbb16(c, a, b) live_fast_sbb16((c), (a), (b))
#define lift_sbb32(c, a, b) live_fast_sbb32((c), (a), (b))
#define lift_logic8(c, r) live_fast_logic8((c), (r))
#define lift_logic16(c, r) live_fast_logic16((c), (r))
#define lift_logic32(c, r) live_fast_logic32((c), (r))
#define lift_inc8(c, a) live_fast_inc8((c), (a))
#define lift_inc16(c, a) live_fast_inc16((c), (a))
#define lift_inc32(c, a) live_fast_inc32((c), (a))
#define lift_dec8(c, a) live_fast_dec8((c), (a))
#define lift_dec16(c, a) live_fast_dec16((c), (a))
#define lift_dec32(c, a) live_fast_dec32((c), (a))
#define lift_neg8(c, a) live_fast_neg8((c), (a))
#define lift_neg16(c, a) live_fast_neg16((c), (a))
#define lift_neg32(c, a) live_fast_neg32((c), (a))
#define lift_shl8(c, a, n) live_fast_shl8((c), (a), (n))
#define lift_shl16(c, a, n) live_fast_shl16((c), (a), (n))
#define lift_shl32(c, a, n) live_fast_shl32((c), (a), (n))
#define lift_shr8(c, a, n) live_fast_shr8((c), (a), (n))
#define lift_shr16(c, a, n) live_fast_shr16((c), (a), (n))
#define lift_shr32(c, a, n) live_fast_shr32((c), (a), (n))
#define lift_sar8(c, a, n) live_fast_sar8((c), (a), (n))
#define lift_sar16(c, a, n) live_fast_sar16((c), (a), (n))
#define lift_sar32(c, a, n) live_fast_sar32((c), (a), (n))
#define lift_sahf(c, ah) live_fast_sahf((c), (ah))
#define lift_flags_pack(c) live_fast_flags_pack((c))
#define lift_flags_unpack(c, ax) live_fast_flags_unpack((c), (ax))

#endif /* ROME2_LIVE_FAST_LIFT_RT_H */
