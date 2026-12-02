/*
 * tile_feedback.h - native C for the loop of 0x1156d710: a texture read back from the GPU is walked texel by texel;
 * a texel names a cell of one of the object's grids, whose 16-bit count goes up by one (saturating at 0xfffe), and
 * a count that becomes 1 has its address appended to the object's dword array (0x100eaf40, the array's push).
 * Render code (work/module_map: render, engine); its caller is 0x115c0940 (0x115c0956), which hands the array on to
 * 0x11576670. The function is thiscall, `ret 8`.
 *
 * What the bytes show (each line of the loop below cites the instruction it follows):
 *   ECX     the object: +0 grid table, +4 grid count (unsigned), +8 the array {+8 capacity, +0xc count, +0x10 data},
 *           which 0x100eaf40 reads as {+0, +4, +8}; 0x1156d728 sets the count to 0 before the texture is mapped
 *   grid    16 bytes: +0 counts (u16, row-major), +4 width, +8 height (unsigned compares)
 *   [esp+4] the read-back ring: its +4 byte picks the texel's byte order (0x1156d71e), and 0x1156df00 (thiscall on
 *           it) maps its current texture: the data in EAX (0: nothing mapped), and through its out arguments the
 *           texels a row, the rows (into the argument slot [esp+8]) and the row pitch in dwords
 *   texel   4 bytes b0 b1 b2 b3: b3 = grid index + 1 (0: no cell); byte +4 of the ring 0: x = (b2 & 0xf) << 8 | b0,
 *           y = (b2 & 0xf0) << 4 | b1 (0x1156d790); else b0 and b2 change places (0x1156d8d0)
 * The two byte orders are two copies of the code: A (0x1156d73f-0x1156d86f) and B (0x1156d872-0x1156d9af).
 *
 * The frame, at S = ESP after 0x1156df00 returns (0x1156d749 / 0x1156d87c):
 *   S+0..0xc saved EDI ESI EBP EBX;   S+0x10 A texels a row, B rows left;   S+0x14 the row's address;
 *   S+0x18 A rows left, B texels a row;   S+0x1c the pitch, in dwords until 0x1156d76c / 0x1156d89f shift it to bytes;
 *   S+0x20 return address;   S+0x24 the ring;   S+0x28 the rows, then scratch: b3 into its low byte at each texel
 *   (0x1156d788), a count's address before a push (0x1156d7f0), which 0x100eaf40 reads through its argument.
 *
 * The stand-in (live_native.c) takes over where the lifted function resumes after 0x1156df00 (0x1156d749,
 * 0x1156d87c) and after 0x100eaf40 (0x1156d7fd, 0x1156d93d), runs the loop with every register as the original has
 * it, and gives the lifted function back the state at one of these instructions:
 *   DONE   0x1156d827 / 0x1156d967  every row walked (the epilogue, 0x1156df00's unmap call and the statistic follow)
 *   PUSH   0x1156d7ec / 0x1156d92c  a push the array must grow for (0x100eaf40 calls the allocator), or whose slot is
 *                                   not a mapped dword outside what the loop keeps
 *   COUNT  0x1156d7d8 / 0x1156d918  a count that is not a mapped word outside what the loop keeps
 * A push that does not grow the array is 0x100eaf40's first path, done here: data[count] = the address, count + 1;
 * its frame below S is not written (live_native.c). Before writing anything it declines (eip 0) a state whose frame,
 * object, reachable grid table or texel rows are not mapped, overlap one another, or are implausibly large.
 * Kept while it runs (no count or slot may touch them): the frame S..S+0x2c, the object +0..+0x14, the grid table
 * entries a texel can reach (b3 - 1 <= 254), and the texel rows; so the only memory it re-reads is the counts.
 */
#ifndef ROME2_NATIVE_TILE_FEEDBACK_H
#define ROME2_NATIVE_TILE_FEEDBACK_H

#include "native_guest.h"

#define NATIVE_TILES_ENTRY 0x1156d710u
#define NATIVE_TILES_MAPPED_A 0x1156d749u /* return from 0x1156df00 (A) */
#define NATIVE_TILES_PUSHED_A 0x1156d7fdu /* return from 0x100eaf40 (A) */
#define NATIVE_TILES_COUNT_A 0x1156d7d8u
#define NATIVE_TILES_PUSH_A 0x1156d7ecu
#define NATIVE_TILES_DONE_A 0x1156d827u
#define NATIVE_TILES_MAPPED_B 0x1156d87cu
#define NATIVE_TILES_PUSHED_B 0x1156d93du
#define NATIVE_TILES_COUNT_B 0x1156d918u
#define NATIVE_TILES_PUSH_B 0x1156d92cu
#define NATIVE_TILES_DONE_B 0x1156d967u
#define NATIVE_TILES_VCALL 0x1156d833u   /* A: call [eax+0x9c], the first call after DONE (B: 0x1156d973) */
#define NATIVE_TILES_DEVICE 0x120f5cccu  /* the object whose method +0x9c that call makes (0x1156d82b / 0x1156d96b) */

#define NATIVE_TILES_ROWS_MAX 0x1000000u  /* rows, and texels left in a row, above these: declined */
#define NATIVE_TILES_SPAN_MAX 0x10000000u /* texel bytes from the lowest to the highest: 256 MiB */

/* Which of the four resume points eip is: 0 MAPPED_A, 1 PUSHED_A, 2 MAPPED_B, 3 PUSHED_B; -1 none. */
static __inline int native_tiles_entry(uint32_t eip) {
    return eip == NATIVE_TILES_MAPPED_A ? 0 : eip == NATIVE_TILES_PUSHED_A ? 1 : eip == NATIVE_TILES_MAPPED_B ? 2
         : eip == NATIVE_TILES_PUSHED_B ? 3 : -1;
}

typedef struct native_tiles_keep {
    uint32_t lo[4];
    uint64_t hi[4];
} native_tiles_keep;

typedef struct native_tiles_out {
    uint32_t eip;       /* where the lifted function goes on; 0: declined at the resume point, nothing written */
    uint32_t r[8];      /* EAX ECX EDX EBX ESP EBP ESI EDI there */
    uint32_t fl_add;    /* the flags there: those of fl_a + fl_b (1) or fl_a - fl_b (0) */
    uint32_t fl_a, fl_b;
    uint32_t texels, pushes; /* texels read, pushes made here */
} native_tiles_out;

static __inline uint16_t native_rd16(uint32_t addr) {
    uint16_t v;
    memcpy(&v, NATIVE_GP(addr), 2u);
    return v;
}

static __inline void native_wr16(uint32_t addr, uint16_t v) {
    memcpy(NATIVE_GP(addr), &v, 2u);
}

/* [a, a + len) is mapped and touches none of the kept ranges. */
static __inline int native_tiles_free(uint8_t *const *pt, const native_tiles_keep *k, uint32_t a, uint32_t len) {
    unsigned i;
    if (!native_mapped(pt, a, len)) {
        return 0;
    }
    for (i = 0u; i < 4u; ++i) { /* an empty range (no table, no texels) touches nothing */
        if (k->hi[i] > k->lo[i] && (uint64_t)a < k->hi[i] && (uint64_t)k->lo[i] < (uint64_t)a + len) {
            return 0;
        }
    }
    return 1;
}

/* [a, ahi) and [b, bhi) are both non-empty and share a byte. */
static __inline int native_tiles_meet(uint32_t a, uint64_t ahi, uint32_t b, uint64_t bhi) {
    return a < ahi && b < bhi && (uint64_t)a < bhi && (uint64_t)b < ahi;
}

/* Runs from the resume point eip with the registers r (EAX ECX EDX EBX ESP EBP ESI EDI); pt as native_mapped. */
static int native_tiles_run(uint8_t *const *pt, uint32_t eip, const uint32_t r[8], native_tiles_out *o) {
    const int at = native_tiles_entry(eip), swap = at >= 2;
    const uint32_t S = r[4], esi = r[6], rows_at = swap ? 0x10u : 0x18u, width_at = swap ? 0x18u : 0x10u;
    uint32_t eax = r[0], ecx = r[1], edx = r[2], ebx = r[3], ebp = r[5], edi = r[7];
    uint32_t grids, count, cap, size, data, reach, rowptr, rows, width, pitch, scratch, stop, fa = 0u, fb = 0u, fl_add = 0u;
    uint32_t texels = 0u, pushes = 0u;
    uint64_t lo, hi, row_lo = 0u, row_hi = 0u, cur_lo = 0u, cur_hi = 0u;
    native_tiles_keep k;
    o->eip = 0u;
    if (at < 0 || !native_mapped(pt, S, 0x2cu) || !native_mapped(pt, esi, 0x14u) ||
        native_tiles_meet(S, (uint64_t)S + 0x2cu, esi, (uint64_t)esi + 0x14u)) {
        return 0;
    }
    grids = native_rd32(esi);
    count = native_rd32(esi + 4u);
    cap = native_rd32(esi + 8u);
    size = native_rd32(esi + 0xcu);
    data = native_rd32(esi + 0x10u);
    reach = count < 255u ? count : 255u; /* b3 - 1 < count and b3 - 1 <= 254 */
    if (reach != 0u && (!native_mapped(pt, grids, 16u * (uint64_t)reach) ||
                        native_tiles_meet(grids, (uint64_t)grids + 16u * reach, S, (uint64_t)S + 0x2cu) ||
                        native_tiles_meet(grids, (uint64_t)grids + 16u * reach, esi, (uint64_t)esi + 0x14u))) {
        return 0;
    }
    width = native_rd32(S + width_at);
    scratch = native_rd32(S + 0x28u);
    if ((at & 1) == 0) {
        /* 0x1156d749 / 0x1156d87c: mov [esp+0x14], eax; test eax, eax; je (nothing mapped) */
        if (eax == 0u) {
            return 0;
        }
        rows = scratch; /* mov edx, [esp+0x28]; mov [esp+0x18|0x10], edx; test edx, edx; je */
        if (rows == 0u || rows > NATIVE_TILES_ROWS_MAX) {
            return 0;
        }
        pitch = native_rd32(S + 0x1cu) << 2; /* mov ecx, [esp+0x1c]; shl ecx, 2; mov [esp+0x1c], ecx */
        rowptr = eax;
        if (width != 0u) {
            row_lo = rowptr;
            row_hi = (uint64_t)rowptr + (uint64_t)(rows - 1u) * pitch + 4ull * width;
        }
    } else {
        /* 0x1156d7fd / 0x1156d93d: the rest of this row from EBX, then the rows after it */
        rowptr = native_rd32(S + 0x14u);
        rows = native_rd32(S + rows_at);
        pitch = native_rd32(S + 0x1cu);
        if (ebp - 1u > NATIVE_TILES_ROWS_MAX || rows - 1u > NATIVE_TILES_ROWS_MAX) {
            return 0;
        }
        cur_lo = ebx;
        cur_hi = (uint64_t)ebx + 4ull * (ebp - 1u);
        if (width != 0u && rows > 1u) {
            row_lo = (uint64_t)rowptr + pitch;
            row_hi = row_lo + (uint64_t)(rows - 2u) * pitch + 4ull * width;
        }
    }
    if (row_hi > 0x100000000ull || cur_hi > 0x100000000ull || row_lo >= 0x100000000ull ||
        !native_mapped(pt, (uint32_t)row_lo, row_hi - row_lo) || !native_mapped(pt, (uint32_t)cur_lo, cur_hi - cur_lo)) {
        return 0;
    }
    lo = row_hi > row_lo ? row_lo : cur_lo;
    hi = row_hi > row_lo ? row_hi : cur_hi;
    if (cur_hi > cur_lo) {
        lo = cur_lo < lo ? cur_lo : lo;
        hi = cur_hi > hi ? cur_hi : hi;
    }
    if (hi - lo > NATIVE_TILES_SPAN_MAX ||
        (hi > lo && (native_tiles_meet((uint32_t)lo, hi, S, (uint64_t)S + 0x2cu) ||
                     native_tiles_meet((uint32_t)lo, hi, esi, (uint64_t)esi + 0x14u)))) {
        return 0;
    }
    k.lo[0] = S;
    k.hi[0] = (uint64_t)S + 0x2cu;
    k.lo[1] = esi;
    k.hi[1] = (uint64_t)esi + 0x14u;
    k.lo[2] = grids;
    k.hi[2] = (uint64_t)grids + 16u * reach;
    k.lo[3] = (uint32_t)lo;
    k.hi[3] = hi;

    if ((at & 1) != 0) {
        goto next;
    }
    edx = rows;  /* 0x1156d755 */
    ecx = width; /* 0x1156d770 mov ecx, [esp+0x10] (B: 0x1156d8a3 [esp+0x18]) */
row:             /* 0x1156d774 / 0x1156d8b0: EAX the row's address, ECX texels a row, EDX rows left */
    ebx = eax;
    if (ecx == 0u) {
        goto row_end; /* test ecx, ecx; je 0x1156d812 */
    }
    ebp = ecx;
texel: /* 0x1156d780 / 0x1156d8c0 */
    {
        uint32_t t, b3, b1;
        edi = ebx;
        ebx += 4u;
        t = native_rd32(edi);
        b3 = t >> 24;
        eax = (eax & 0xffffff00u) | b3; /* mov al, [edi+3] */
        scratch = (scratch & 0xffffff00u) | b3; /* mov [esp+0x28], al */
        ++texels;
        if (b3 != 0u) { /* test al, al; je */
            if (!swap) {
                ecx = (t >> 16) & 0xffu; /* movzx ecx, byte [edi+2] */
                eax = t & 0xffu;         /* movzx eax, byte [edi] */
            } else {
                ecx = t & 0xffu;
                eax = (t >> 16) & 0xffu;
            }
            b1 = (t >> 8) & 0xffu;
            edx = ((ecx & 0xfu) << 8) + eax;        /* mov edx, ecx; and edx, 0xf; shl edx, 8; add edx, eax */
            ecx = ((ecx & 0xfffffff0u) << 4) + b1; /* and ecx, -0x10; shl ecx, 4; movzx eax, [edi+1]; add ecx, eax */
            eax = b3 - 1u;                          /* movzx eax, byte [esp+0x28]; dec eax */
            if (eax < count) {                      /* cmp eax, [esi+4]; jae */
                uint32_t entry = (eax << 4) + grids; /* shl eax, 4; add eax, [esi] */
                eax = entry;
                edi = native_rd32(entry + 4u); /* mov edi, [eax+4] */
                if (edx < edi && ecx < native_rd32(entry + 8u)) { /* cmp edx, edi; jae; cmp ecx, [eax+8]; jae */
                    uint32_t v;
                    eax = native_rd32(entry); /* mov eax, [eax] */
                    edi *= ecx;               /* imul edi, ecx */
                    ecx = 0xfffeu;
                    fa = edi;
                    fb = edx;
                    edi += edx;               /* add edi, edx */
                    edx = eax + edi * 2u;     /* lea edx, [eax+edi*2] */
                    if (!native_tiles_free(pt, &k, edx, 2u)) {
                        fl_add = 1u;
                        stop = swap ? NATIVE_TILES_COUNT_B : NATIVE_TILES_COUNT_A;
                        goto out;
                    }
                    v = (uint32_t)native_rd16(edx) + 1u; /* movzx eax, word [edx]; inc eax */
                    if (v < ecx) {                       /* cmp eax, ecx; cmovb ecx, eax */
                        ecx = v;
                    }
                    eax = ecx & 0xffffu; /* movzx eax, cx */
                    native_wr16(edx, (uint16_t)eax);
                    if (eax == 1u) { /* cmp eax, 1; jne */
                        uint32_t slot = data + size * 4u;
                        if (size >= cap || !native_tiles_free(pt, &k, slot, 4u)) {
                            fa = 1u;
                            fb = 1u;
                            stop = swap ? NATIVE_TILES_PUSH_B : NATIVE_TILES_PUSH_A;
                            goto out;
                        }
                        /* lea eax, [esp+0x28]; mov [esp+0x28], edx; push eax; lea ecx, [esi+8]; call 0x100eaf40:
                         * mov edi, [esi+4]; mov eax, [esi]; cmp edi, eax; jae (grow); mov ecx, [esi+8];
                         * mov eax, [esp+0xc]; mov eax, [eax]; mov [ecx+edi*4], eax; inc dword [esi+4]; pop edi;
                         * pop esi; ret 4 */
                        scratch = edx;
                        native_wr32(slot, edx);
                        ++size;
                        eax = edx;
                        ecx = data;
                        ++pushes;
                    }
                }
            }
        }
    }
next: /* 0x1156d7fd / 0x1156d93d: sub ebp, 1; jne */
    ebp -= 1u;
    if (ebp != 0u) {
        goto texel;
    }
    eax = rowptr; /* mov eax, [esp+0x14] */
    edx = rows;   /* mov edx, [esp+0x18] (B: [esp+0x10]) */
    ecx = width;  /* mov ecx, [esp+0x10] (B: [esp+0x18]) */
row_end:          /* 0x1156d812 / 0x1156d952: add eax, [esp+0x1c]; sub edx, 1; mov [esp+0x14], eax; mov [esp+0x18], edx */
    eax += pitch;
    edx -= 1u;
    rowptr = eax;
    rows = edx;
    if (edx != 0u) {
        goto row;
    }
    fa = 1u; /* the flags of sub edx, 1 with EDX 1 */
    fb = 1u;
    stop = swap ? NATIVE_TILES_DONE_B : NATIVE_TILES_DONE_A;
out:
    native_wr32(S + 0x14u, rowptr);
    native_wr32(S + rows_at, rows);
    native_wr32(S + 0x1cu, pitch);
    native_wr32(S + 0x28u, scratch);
    native_wr32(esi + 0xcu, size);
    o->eip = stop;
    o->r[0] = eax;
    o->r[1] = ecx;
    o->r[2] = edx;
    o->r[3] = ebx;
    o->r[4] = S;
    o->r[5] = ebp;
    o->r[6] = esi;
    o->r[7] = edi;
    o->fl_add = fl_add;
    o->fl_a = fa;
    o->fl_b = fb;
    o->texels = texels;
    o->pushes = pushes;
    return 1;
}

#endif /* ROME2_NATIVE_TILE_FEEDBACK_H */
