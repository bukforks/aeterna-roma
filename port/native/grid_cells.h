/*
 * grid_cells.h - native C for 0x1018ce70: the cells of a grid whose corners lie within a circle, appended
 * as {x, y} pairs to a growable array. Battle-grid code; its hot callers are 0x1026f6f0 and 0x10270410.
 *
 * thiscall, `ret 0xc`.  ECX = grid, [esp+4] = centre (float x, float y), [esp+8] = radius (float),
 * [esp+0xc] = array {+0 capacity, +4 count, +8 data}; elements are 8 bytes {x, y}.
 * Grid fields read: +0x10 index bias, +0x14 largest index (unsigned), +0x1c offset, +0x20 cell size,
 * +0x24 scale (floats). The image table at 0x1173e300 is {0.0, 2^32} (unsigned-to-double fix-up).
 *
 * Every SSE operation of the original runs here as the same instruction on the same values in the same
 * order, so results and the MXCSR flags it raises match. The four x87 roundings run the original's x87
 * instructions (native_x87_round2, defined by the includer). Growing the array calls the engine allocator
 * (0x100fcc80) and free (0x100fcc50); that path is left to the original: native_cells reports it instead.
 * Each line cites the instruction it follows.
 */
#ifndef ROME2_NATIVE_GRID_CELLS_H
#define ROME2_NATIVE_GRID_CELLS_H

#include <emmintrin.h>

#include "native_guest.h"

#define NATIVE_U2D_TABLE 0x1173e300u

/* fld dword [v]; fadd st0, st0; fadd dword [m]; fistp: the result, as the includer runs those instructions. */
static int32_t native_x87_round2(const uint32_t *v, const uint32_t *m);

typedef struct native_cells_out {
    uint32_t eax, ecx, edx; /* at ret */
    uint32_t cmp_a, cmp_b;  /* the flags at ret are those of cmp cmp_a, cmp_b */
    uint32_t xmm_mask;      /* bit i: xmm[i] holds xmm<i> at ret; the others are unchanged */
    uint8_t xmm[7][16];
} native_cells_out;

static __inline __m128 native_ld_ss(uint32_t addr) { /* movss xmm, dword [addr] */
    return _mm_castsi128_ps(_mm_cvtsi32_si128((int)native_rd32(addr)));
}

static __inline __m128d native_ld_sd(uint32_t addr) { /* the m64 operand of addsd */
    return _mm_castsi128_pd(_mm_loadl_epi64((const __m128i *)NATIVE_GP(addr)));
}

static __inline uint32_t native_floor_at(__m128 v) { /* movss [t], v; fld/fadd/fadd/fistp; sar [t], 1 */
    uint32_t bits = (uint32_t)_mm_cvtsi128_si32(_mm_castps_si128(v)), half = 0xbf000000u; /* -0.5f */
    uint32_t r = (uint32_t)native_x87_round2(&bits, &half);
    return (r >> 1) | (r & 0x80000000u);
}

static __inline uint32_t native_umin(uint32_t raw, uint32_t lim) { /* cmp lim, raw; cmovae lim, raw */
    return lim >= raw ? raw : lim;
}

/* Guest bytes an append must not write: what the original reads after the append, and what a run of it from
 * the entry reads (the lifted body after a return 0): the frame and arguments, the array header, the grid's
 * +0x10 bias, +0x14 largest index, +0x1c offset, +0x20 cell size and +0x24 scale, the centre and the table. */
typedef struct native_cells_keep {
    uint32_t stack, arr, grid, centre;
} native_cells_keep;

static __inline int native_cells_slot_ok(uint8_t *const *pt, const native_cells_keep *k, uint32_t slot) {
    return native_mapped(pt, slot, 8u) && !native_overlap(slot, 8u, k->stack, 0x58u) &&
           !native_overlap(slot, 8u, k->arr, 12u) && !native_overlap(slot, 8u, k->grid + 0x10u, 0x18u) &&
           !native_overlap(slot, 8u, k->centre, 8u) && !native_overlap(slot, 8u, NATIVE_U2D_TABLE, 16u);
}

/* esp0 = ESP at entry. Returns 1 when done: the cells are appended, the count is stored, *o holds the
 * registers. Returns 0 when the original has to run instead (an append needs the array to grow, or memory
 * it uses is unmapped or overlaps): nothing has been written then except data slots in [count, capacity),
 * each with the value the original stores there before it grows the array. */
static int native_cells(uint8_t *const *pt, uint32_t grid, uint32_t esp0, native_cells_out *o) {
    native_cells_keep k;
    uint32_t centre, arr, count, cap, data, hits = 0u;
    uint32_t y0raw, ly0, x0raw, x0, y0, y1raw, ly1, x1raw, y1, x1, yend, xend;
    __m128 x0r, x1r, x2r, x3r, x4r, x5r, x6r;

    /* The frame [esp0 - 0x48, esp0 + 0x10): saved registers, locals, return address, arguments. */
    k.stack = esp0 - 0x48u;
    if (!native_mapped(pt, k.stack, 0x58u)) {
        return 0;
    }
    centre = native_rd32(esp0 + 4u);
    arr = native_rd32(esp0 + 0xcu);
    k.arr = arr;
    k.grid = grid;
    k.centre = centre;
    if (!native_mapped(pt, grid + 0x10u, 0x18u) || !native_mapped(pt, centre, 8u) || !native_mapped(pt, arr, 12u) ||
        !native_mapped(pt, NATIVE_U2D_TABLE, 16u) || native_overlap(grid + 0x10u, 0x18u, k.stack, 0x58u) ||
        native_overlap(centre, 8u, k.stack, 0x58u) || native_overlap(arr, 12u, k.stack, 0x58u) ||
        native_overlap(arr + 4u, 4u, grid + 0x1cu, 8u) || native_overlap(arr + 4u, 4u, centre, 8u) ||
        native_overlap(arr + 4u, 4u, NATIVE_U2D_TABLE, 16u)) {
        return 0;
    }

    x5r = native_ld_ss(esp0 + 8u);                           /* 1018ce7c movss xmm5, radius */
    x0r = native_ld_ss(centre + 4u);                         /* ce8c */
    x1r = native_ld_ss(centre);                              /* ce91 */
    x2r = x0r;                                               /* ce95 movaps */
    x0r = _mm_sub_ss(x0r, x5r);                              /* ce98 cy - r */
    x3r = x1r;                                               /* cea1 */
    x2r = _mm_add_ss(x2r, x5r);                              /* cea4 cy + r */
    x3r = _mm_add_ss(x3r, x5r);                              /* ceac cx + r */
    x0r = _mm_mul_ss(x0r, native_ld_ss(grid + 0x24u));       /* ceb0 */
    x1r = _mm_sub_ss(x1r, x5r);                              /* ceb5 cx - r */
    y0raw = native_floor_at(x0r);                            /* ceb9..cecd */
    x1r = _mm_mul_ss(x1r, native_ld_ss(grid + 0x24u));       /* ced1 */
    y0raw = native_rd32(grid + 0x10u) + y0raw;               /* ced6 ced9 */
    ly0 = native_rd32(grid + 0x14u);                         /* cedd */
    x0raw = native_floor_at(x1r);                            /* cee0..cefc */
    x0raw = x0raw + native_rd32(grid + 0x10u);               /* cf00 cf04 */
    x0 = native_umin(x0raw, native_rd32(grid + 0x14u));      /* cf07 cf0a cf11 */
    x0r = native_ld_ss(grid + 0x24u);                        /* cf0c */
    x0r = _mm_mul_ss(x0r, x2r);                              /* cf14 f24 * (cy + r) */
    y0 = native_umin(y0raw, ly0);                            /* cf18 cf26 */
    y1raw = native_floor_at(x0r);                            /* cf2d..cf41 */
    x3r = _mm_mul_ss(x3r, native_ld_ss(grid + 0x24u));       /* cf45 */
    y1raw = native_rd32(grid + 0x10u) + y1raw;               /* cf4a cf4d */
    ly1 = native_rd32(grid + 0x14u);                         /* cf51 */
    x1raw = native_floor_at(x3r);                            /* cf54..cf70 */
    x1raw = x1raw + native_rd32(grid + 0x10u);               /* cf74 cf78 */
    y1 = native_umin(y1raw, ly1);                            /* cf7b cf80 */
    x1 = native_umin(x1raw, native_rd32(grid + 0x14u));      /* cf7d cf87 cf89 */
    x5r = _mm_mul_ss(x5r, x5r);                              /* cf83 r * r (stored to [ebp+0xc], dead after ret) */
    yend = y1 + 1u;                                          /* cf8c */
    xend = x1 + 1u;                                          /* cf98 */

    o->ecx = xend;
    if (y0 >= yend) {                                        /* cfa1 cmp edx, ebx; jae 1018d192 */
        o->eax = x1raw;
        o->edx = y0;
        o->cmp_a = y0;
        o->cmp_b = yend;
    } else {
        o->eax = x0;                                         /* cfa9 / d17f */
        o->edx = yend;
        o->cmp_a = yend;                                     /* d188 cmp edx, [esp+0x24] */
        o->cmp_b = yend;
    }
    o->xmm_mask = 0x2fu; /* xmm0-3, xmm5 */
    if (y0 < yend && x0 < xend) {
        uint32_t y;
        count = native_rd32(arr + 4u);
        cap = native_rd32(arr);
        data = native_rd32(arr + 8u);
        o->xmm_mask = 0x7fu; /* xmm0-6 */
        x4r = _mm_setzero_ps();
        x6r = _mm_setzero_ps();
        for (y = y0; y < yend; ++y) {                        /* cfb0..d18c */
            uint32_t x = x0;
            __m128d d = _mm_cvtepi32_pd(_mm_cvtsi32_si128((int)y));           /* cfbe movd, cfc4 cvtdq2pd */
            d = _mm_add_sd(d, native_ld_sd(NATIVE_U2D_TABLE + 8u * (y >> 31))); /* cfcb */
            x6r = _mm_cvtpd_ps(d);                                          /* cfd4 */
            do {                                                            /* cfe0..d179 */
                uint32_t i;
                __m128d dx = _mm_cvtsi32_sd(_mm_setzero_pd(), (int)x);      /* cfe4 xorps, cfe7 cvtsi2sd */
                x4r = native_ld_ss(grid + 0x20u);                           /* cfeb cell size */
                x1r = native_ld_ss(grid + 0x1cu);                           /* cff0 offset */
                x3r = x4r;                                                  /* cff5 */
                x3r = _mm_mul_ss(x3r, x6r);                                 /* cffa */
                x3r = _mm_sub_ss(x3r, x1r);                                 /* d003 */
                dx = _mm_add_sd(dx, native_ld_sd(NATIVE_U2D_TABLE + 8u * (x >> 31))); /* d007 */
                x3r = _mm_sub_ss(x3r, native_ld_ss(centre + 4u));          /* d013 dy */
                x2r = _mm_cvtpd_ps(dx);                                     /* d018 */
                x2r = _mm_mul_ss(x2r, x4r);                                 /* d01c */
                x2r = _mm_sub_ss(x2r, x1r);                                 /* d020 */
                x2r = _mm_sub_ss(x2r, native_ld_ss(centre));               /* d024 dx */
                for (i = 0u; i < 4u; ++i) {                                 /* d030..d072 */
                    x1r = _mm_mul_ss(x2r, x2r);                             /* d030 movaps, d036 */
                    x0r = _mm_mul_ss(x3r, x3r);                             /* d033 movaps, d03a */
                    x1r = _mm_add_ss(x1r, x0r);                             /* d03e */
                    if (_mm_comige_ss(x5r, x1r)) {                          /* d042 comiss xmm5, xmm1; d045 jae */
                        uint32_t slot;
                        if (count + hits >= cap) {                          /* d086 cmp esi, eax; jae grow */
                            return 0;
                        }
                        slot = data + 8u * (count + hits);                  /* d08a..d090 [eax + esi*8] */
                        if (!native_cells_slot_ok(pt, &k, slot)) {
                            return 0;
                        }
                        native_wr32(slot, x);
                        native_wr32(slot + 4u, y);
                        ++hits;                                             /* d160 inc dword [edi+4] */
                        break;
                    }
                    if (i == 0u) {
                        x0r = x4r;                                          /* d067 */
                        x2r = _mm_add_ss(x2r, x0r);                         /* d06a */
                    } else if (i == 1u) {
                        x0r = x4r;                                          /* d05e */
                        x3r = _mm_add_ss(x3r, x0r);                         /* d061 */
                    } else if (i == 2u) {
                        x2r = _mm_sub_ss(x2r, x4r);                         /* d058 */
                    }
                }
            } while (++x < xend);                                           /* d172..d179 */
        }
        if (hits != 0u) { /* once, at the end: a return 0 must leave the count as the lifted body's re-run needs it */
            native_wr32(arr + 4u, count + hits);
        }
        _mm_storeu_ps((float *)o->xmm[4], x4r);
        _mm_storeu_ps((float *)o->xmm[6], x6r);
    }
    _mm_storeu_ps((float *)o->xmm[0], x0r);
    _mm_storeu_ps((float *)o->xmm[1], x1r);
    _mm_storeu_ps((float *)o->xmm[2], x2r);
    _mm_storeu_ps((float *)o->xmm[3], x3r);
    _mm_storeu_ps((float *)o->xmm[5], x5r);
    return 1;
}

#endif /* ROME2_NATIVE_GRID_CELLS_H */
