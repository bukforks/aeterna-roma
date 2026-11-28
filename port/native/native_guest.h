/*
 * native_guest.h - guest memory access for the native C in port/native/.
 *
 * A guest address is 32-bit. In the live runner guest address = host address (port/lifted_live/live_main.c
 * maps the low 4 GiB that way) and in a 32-bit test process it is the address itself, so NATIVE_GP is a
 * cast in both. `pt` is the runner's page table (lift_ctx.pt: host page or NULL per guest page); a test
 * harness that maps everything it uses passes NULL.
 */
#ifndef ROME2_NATIVE_GUEST_H
#define ROME2_NATIVE_GUEST_H

#include <stdint.h>
#include <string.h>

#define NATIVE_GP(a) ((uint8_t *)(uintptr_t)(uint32_t)(a))

static __inline uint32_t native_rd32(uint32_t addr) {
    uint32_t v;
    memcpy(&v, NATIVE_GP(addr), 4u);
    return v;
}

static __inline void native_wr32(uint32_t addr, uint32_t v) {
    memcpy(NATIVE_GP(addr), &v, 4u);
}

/* Every byte of [addr, addr + len) is a mapped guest byte, and the range does not run past 4 GiB. */
static __inline int native_mapped(uint8_t *const *pt, uint32_t addr, uint64_t len) {
    uint64_t end = (uint64_t)addr + len;
    uint32_t page, last;
    if (len == 0u) {
        return 1;
    }
    if (end > 0x100000000ull) {
        return 0;
    }
    if (pt == NULL) {
        return 1;
    }
    last = (uint32_t)((end - 1u) >> 12);
    for (page = addr >> 12; page <= last; ++page) {
        if (pt[page] == NULL) {
            return 0;
        }
    }
    return 1;
}

/* [a, a + alen) and [b, b + blen) share a byte. Neither range may run past 4 GiB (native_mapped checks that). */
static __inline int native_overlap(uint32_t a, uint64_t alen, uint32_t b, uint64_t blen) {
    return alen != 0u && blen != 0u && (uint64_t)a < (uint64_t)b + blen && (uint64_t)b < (uint64_t)a + alen;
}

#endif /* ROME2_NATIVE_GUEST_H */
