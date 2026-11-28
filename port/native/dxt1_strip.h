/*
 * dxt1_strip.h - native C for 0x1156a650, the job body that DXT1-encodes a strip of 4-row blocks
 * (callers: the job thunk 0x11584100, vtable 0x118e9bdc slot 1, and the serial path of the enqueuer
 * 0x115543a0; the context is built by the imposter-page code at 0x1157c150).
 *
 * thiscall, `ret 4`.  ECX = ctx, [esp+4] = range.  Fields read, and nothing else:
 *   ctx+0x00 source base     ctx+0x04 destination base   ctx+0x08 width in pixels
 *   ctx+0x10 source pitch    range+0 first row           range+4 end row (exclusive)
 * Source pixels are 4 bytes (b0, b1, b2, a); a == 0 marks a pixel transparent. Each block of 4x4 pixels
 * becomes 8 bytes: two 565 colours with color0 <= color1 (3-colour mode) and 16 2-bit indices.
 *
 * Guest addresses are 32-bit; NATIVE_GP turns one into a host pointer. That is exact in the live runner
 * (guest address = host address) and in a 32-bit process. Each line cites the instruction it follows.
 */
#ifndef ROME2_NATIVE_DXT1_STRIP_H
#define ROME2_NATIVE_DXT1_STRIP_H

#include "native_guest.h"

static __inline uint32_t native_sar32(uint32_t v, unsigned s) {
    return (v >> s) | ((v & 0x80000000u) != 0u ? ~(0xffffffffu >> s) : 0u);
}

static __inline uint32_t native_absdiff(uint32_t a, uint32_t b) {
    return a >= b ? a - b : b - a;
}

/* One block: blk holds the 4 source rows (16 bytes each) as 0x1156a6b5..a6f4 copies them; out gets 8 bytes. */
static __inline void native_dxt1_block(const uint8_t blk[64], uint8_t out[8]) {
    uint8_t mn0 = 0xffu, mn1 = 0xffu, mn2 = 0xffu, mx0 = 0u, mx1 = 0u, mx2 = 0u; /* 1156a6b3..a6ec */
    uint32_t c_hi, c_lo, bits = 0u;
    uint32_t hiE[3], loE[3], mid[3];
    const uint32_t *e0, *e1;
    int i;
    for (i = 0; i < 16; ++i) { /* 1156a700..a7cc */
        const uint8_t *p = blk + 4 * i;
        if (p[3] == 0u) { /* a700 / a721 jbe */
            continue;
        }
        if (p[0] < mn0) mn0 = p[0]; /* a72b..a769, unsigned */
        if (p[1] < mn1) mn1 = p[1];
        if (p[2] < mn2) mn2 = p[2];
        if (p[0] > mx0) mx0 = p[0]; /* a76c..a7a6 */
        if (p[1] > mx1) mx1 = p[1];
        if (p[2] > mx2) mx2 = p[2];
    }
    {
        uint8_t d0 = (uint8_t)native_sar32((uint32_t)mx0 - mn0, 4u); /* a7d2..a809 */
        uint8_t d1 = (uint8_t)native_sar32((uint32_t)mx1 - mn1, 4u);
        uint8_t d2 = (uint8_t)native_sar32((uint32_t)mx2 - mn2, 4u);
        uint8_t lo0 = (uint32_t)d0 + mn0 > 0xffu ? 0xffu : (uint8_t)(mn0 + d0); /* a80d..a86b */
        uint8_t lo1 = (uint32_t)d1 + mn1 > 0xffu ? 0xffu : (uint8_t)(mn1 + d1);
        uint8_t lo2 = (uint32_t)d2 + mn2 > 0xffu ? 0xffu : (uint8_t)(mn2 + d2);
        uint8_t hi0 = mx0 < d0 ? 0u : (uint8_t)(mx0 - d0); /* a870..a8b2 */
        uint8_t hi1 = mx1 < d1 ? 0u : (uint8_t)(mx1 - d1);
        uint8_t hi2 = mx2 < d2 ? 0u : (uint8_t)(mx2 - d2);
        c_hi = ((hi2 & 0xf8u) << 8) | ((hi1 & 0xfcu) << 3) | ((uint32_t)hi0 >> 3); /* a8b5..a8e5 */
        c_lo = ((lo2 & 0xf8u) << 8) | ((lo1 & 0xfcu) << 3) | ((uint32_t)lo0 >> 3); /* a8e0..a915 */
        hiE[0] = (hi0 & 0xf8u) | ((uint32_t)hi0 >> 5); /* a925..a95f */
        hiE[1] = (hi1 & 0xfcu) | ((uint32_t)hi1 >> 6);
        hiE[2] = (hi2 & 0xf8u) | ((uint32_t)hi2 >> 5);
        loE[0] = (lo0 & 0xf8u) | ((uint32_t)lo0 >> 5); /* a96c..a9ac */
        loE[1] = (lo1 & 0xfcu) | ((uint32_t)lo1 >> 6);
        loE[2] = (lo2 & 0xf8u) | ((uint32_t)lo2 >> 5);
    }
    for (i = 0; i < 3; ++i) {
        mid[i] = hiE[i] / 2u + loE[i] / 2u; /* a9ae..a9f2: each half truncated */
    }
    if (c_lo <= c_hi) { /* a9fc cmp cx,ax; aa03 ja */
        out[2] = (uint8_t)c_hi; /* aa09 */
        out[0] = (uint8_t)c_lo; /* aa10 */
        out[3] = (uint8_t)(c_hi >> 8); /* aa17 */
        out[1] = (uint8_t)(c_lo >> 8); /* aa1c */
        e0 = loE;
        e1 = hiE;
    } else {
        out[0] = (uint8_t)c_hi; /* ab1d */
        out[1] = (uint8_t)(c_hi >> 8); /* ab24 */
        out[2] = (uint8_t)c_lo; /* ab32 */
        out[3] = (uint8_t)(c_lo >> 8); /* ab39 */
        e0 = hiE;
        e1 = loE;
    }
    for (i = 15; i >= 0; --i) { /* aa30..ab12 / ab40..ac23 */
        const uint8_t *p = blk + 4 * i;
        uint32_t d_0 = native_absdiff(e0[0], p[0]) + native_absdiff(e0[1], p[1]) + native_absdiff(e0[2], p[2]);
        uint32_t d_1 = native_absdiff(e1[0], p[0]) + native_absdiff(e1[1], p[1]) + native_absdiff(e1[2], p[2]);
        uint32_t d_m = native_absdiff(mid[0], p[0]) + native_absdiff(mid[1], p[1]) + native_absdiff(mid[2], p[2]);
        uint32_t idx = d_1 <= d_m && d_1 <= d_0 ? 1u : 0u; /* aabf..aacb / abc8..abd4 */
        if (p[3] == 0u) {
            idx = 3u; /* aacd..aad7 / abda..abe4 */
        }
        idx |= d_m <= d_1 && d_m <= d_0 ? 2u : 0u; /* aada..aaf2 / abe7..ac03 */
        bits |= idx << (2 * i); /* aaf8..ab05 / ac09..ac16 */
    }
    out[4] = (uint8_t)bits; /* ac4b, ac55, ac5c, ac5f */
    out[5] = (uint8_t)(bits >> 8);
    out[6] = (uint8_t)(bits >> 16);
    out[7] = (uint8_t)(bits >> 24);
}

/* What one call does, read from ctx and range the way 0x1156a650 reads them. */
typedef struct native_dxt1_plan {
    uint32_t src, dst, width, pitch, begin, end;
    uint32_t strips; /* row loop iterations: ceil((end - begin) / 4), 0 when begin >= end */
    uint32_t blocks; /* blocks per strip: ceil(width / 4), 0 when width == 0 */
} native_dxt1_plan;

/* Returns 0 when a loop counter of the original could wrap (then the original never ends). */
static __inline int native_dxt1_plan_make(uint32_t ctx, uint32_t range, native_dxt1_plan *p) {
    p->width = native_rd32(ctx + 8u);                       /* 1156a65d */
    p->begin = native_rd32(range);                          /* a662 */
    p->dst = ((p->begin * p->width) >> 1) + native_rd32(ctx + 4u); /* a664..a673: imul low half, shr */
    p->end = native_rd32(range + 4u);                       /* a67a */
    p->src = native_rd32(ctx);
    p->pitch = native_rd32(ctx + 0x10u);
    p->strips = 0u;
    p->blocks = 0u;
    if (p->begin >= p->end) {                               /* a67d jae: return */
        return 1;
    }
    if (p->end > 0xfffffffcu || p->width > 0xfffffffcu) {   /* row += 4 / col += 4 could wrap (ac8b, ac3e) */
        return 0;
    }
    p->strips = (p->end - p->begin + 3u) / 4u;
    p->blocks = (p->width + 3u) / 4u;
    return 1;
}

/* Whether native_dxt1_run reproduces the original for this plan. esp0 is ESP at entry; the original's frame
 * (return address and argument included) is [esp0 - 0xa8, esp0 + 8).
 * - Every byte the original reads or writes is mapped, so neither faults where the other would not.
 * - No destination byte overlaps a field the original re-reads (width per block, source and pitch per row,
 *   range end and the range pointer per row) or its frame, and no read overlaps the frame it writes.
 * Source and destination may overlap each other: native_dxt1_run keeps the original's per-block order. */
static __inline int native_dxt1_check(uint8_t *const *pt, const native_dxt1_plan *p, uint32_t ctx, uint32_t range,
                                      uint32_t esp0) {
    uint32_t frame = esp0 - 0xa8u, s, k;
    uint64_t dst_len = (uint64_t)8u * p->blocks * p->strips, row_len = (uint64_t)16u * p->blocks;
    if (!native_mapped(pt, frame, 0xb0u) || !native_mapped(pt, ctx, 0x14u) || !native_mapped(pt, range, 8u) ||
        native_overlap(ctx, 0x14u, frame, 0xa8u) || native_overlap(range, 8u, frame, 0xa8u)) {
        return 0;
    }
    if (dst_len == 0u) {
        return 1;
    }
    if (!native_mapped(pt, p->dst, dst_len) || native_overlap(p->dst, dst_len, ctx, 0x14u) ||
        native_overlap(p->dst, dst_len, range, 8u) || native_overlap(p->dst, dst_len, frame, 0xb0u)) {
        return 0;
    }
    for (s = 0u; s < p->strips; ++s) {
        uint32_t sp = p->pitch * (p->begin + 4u * s) + p->src;
        for (k = 0u; k < 4u; ++k) {
            uint32_t row = sp + k * p->pitch;
            if (!native_mapped(pt, row, row_len) || native_overlap(row, row_len, frame, 0xa8u)) {
                return 0;
            }
        }
    }
    return 1;
}

/* Runs a plan native_dxt1_check accepted, in the original's order (rows, then blocks, each block loaded
 * before it is stored, so overlapping source and destination behave the same).
 * last_row3 receives the last block's fourth row (xmm0 at return) when a block ran; returns whether one did. */
static __inline int native_dxt1_run(const native_dxt1_plan *p, uint8_t last_row3[16]) {
    uint32_t dst = p->dst, row = p->begin, s, b;
    for (s = 0u; s < p->strips; ++s, row += 4u) {           /* a690..ac95 */
        uint32_t sp = p->pitch * row + p->src;              /* a690..a69e */
        for (b = 0u; b < p->blocks; ++b, sp += 16u, dst += 8u) { /* a6b0..ac76 */
            uint8_t blk[64];
            memcpy(blk, NATIVE_GP(sp), 16u);                         /* a6b5 */
            memcpy(blk + 16, NATIVE_GP(sp + p->pitch), 16u);         /* a6d0 */
            memcpy(blk + 32, NATIVE_GP(sp + 2u * p->pitch), 16u);    /* a6da */
            memcpy(blk + 48, NATIVE_GP(sp + 3u * p->pitch), 16u);    /* a6e5 */
            native_dxt1_block(blk, NATIVE_GP(dst));
            memcpy(last_row3, blk + 48, 16u);
        }
    }
    return p->strips != 0u && p->blocks != 0u;
}

#endif /* ROME2_NATIVE_DXT1_STRIP_H */
