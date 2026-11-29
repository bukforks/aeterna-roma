/*
 * live_rt.c - the lifted runtime with real control transfers. See live.h.
 *
 * lift_rt.c is compiled unchanged; only the two entry points that stand in
 * for the outside world during a trial are replaced:
 *
 *   lift_leave      a trial records a call event and applies a stub; here the
 *                   transfer is real and goes back to the dispatch loop.
 *   lift_stub_insn  a trial writes seed-derived values; here CPUID, RDTSC,
 *                   RDTSCP and XGETBV execute on the host.
 *
 * Faults, exceptions, untranslated instructions and the instruction budget
 * keep lift_rt.c's behaviour and end the run (LIVE_JMP_STOP).
 */
#include "../lifted_runtime/lift_model.h"

/* A guest page is valid when the runner has mapped it (lift_ctx.pt), not
 * when the trial model's fixed image and arena ranges say so. */
static int live_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr);

/* lift_rt.c keeps the context its host-fault handler serves in one static, `g_ctx`. Each guest thread has its
 * own context, so here the name stands for a per-thread slot: its declaration in lift_rt.c then declares the
 * accessor below, and every use reads or writes the calling thread's slot. */
#define g_ctx (*live_ctx_slot())
#define lm_access_fault live_access_fault
#define lift_leave lift_leave_trial
#define lift_stub_insn lift_stub_insn_trial
#include "../lifted_runtime/lift_rt.c"
#undef g_ctx
#undef lm_access_fault
#undef lift_leave
#undef lift_stub_insn

static __declspec(thread) lift_ctx *live_thread_ctx;
static lift_ctx **live_ctx_slot(void) {
    return &live_thread_ctx;
}

static int live_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr) {
    const lift_ctx *c = (const lift_ctx *)((const char *)env - offsetof(lift_ctx, env));
    uint32_t last = addr + (len - 1u);
    if (c->pt[addr >> 12] == NULL) {
        *fault_addr = addr;
        return 1;
    }
    if (((addr ^ last) >> 12) != 0u && c->pt[last >> 12] == NULL) {
        *fault_addr = last & ~(LM_PAGE - 1u);
        return 1;
    }
    return 0;
}

#include "live.h"

#include <intrin.h>

/* fnstcw word ptr [rcx]; ret */
LIFT_THUNK(live_fnstcw) = {0xd9, 0x39, 0xc3};

void lift_leave(lift_ctx *c) {
    /* longjmp reloads MXCSR and the x87 control word from the buffer; they
     * are the guest's and must survive the transfer. (It also executes
     * FNCLEX, so pending x87 exception flags do not survive a transfer.) */
    _JUMP_BUFFER *jb = (_JUMP_BUFFER *)c->jb;
    jb->MxCsr = _mm_getcsr();
    LIFT_TX(live_fnstcw)(&jb->FpCsr);
    longjmp(c->jb, LIVE_JMP_TRANSFER);
}

void lift_stub_insn(lift_ctx *c, uint32_t kind) {
    int r[4];
    uint64_t v;
    unsigned aux;
    switch (kind) {
    case LM_INSN_CPUID:
        __cpuidex(r, (int)c->r[LM_EAX], (int)c->r[LM_ECX]);
        c->r[LM_EAX] = (uint32_t)r[0];
        c->r[LM_EBX] = (uint32_t)r[1];
        c->r[LM_ECX] = (uint32_t)r[2];
        c->r[LM_EDX] = (uint32_t)r[3];
        break;
    case LM_INSN_RDTSC:
        v = __rdtsc();
        c->r[LM_EAX] = (uint32_t)v;
        c->r[LM_EDX] = (uint32_t)(v >> 32);
        break;
    case LM_INSN_RDTSCP:
        v = __rdtscp(&aux);
        c->r[LM_EAX] = (uint32_t)v;
        c->r[LM_EDX] = (uint32_t)(v >> 32);
        c->r[LM_ECX] = aux;
        break;
    case LM_INSN_XGETBV:
        v = _xgetbv(c->r[LM_ECX]);
        c->r[LM_EAX] = (uint32_t)v;
        c->r[LM_EDX] = (uint32_t)(v >> 32);
        break;
    default:
        lift_exc(c, LM_X_TRAP);
    }
}

/* ---- atomic read-modify-write ---------------------------------------------------------------
 * LOCK-prefixed instructions and XCHG with memory, as scripts/lift/live_ops.py emits them for the live build.
 * Flags come from the same helpers the trial tier uses, applied to the value the atomic operation saw. The guest
 * space is contiguous in host memory, so an operand that straddles a page is still one host operand. */
static void *lock_ptr(lift_ctx *c, uint32_t addr, uint32_t len) {
    lift_probe(c, addr, len); /* a guest fault when the operand is not mapped */
    return c->pt[addr >> 12] + (addr & (LM_PAGE - 1u));
}

#define LIVE_LOCK(bits, S, U, sfx) \
    uint32_t live_lock_xadd##bits(lift_ctx *c, uint32_t addr, uint32_t src) { \
        uint32_t old = (U)_InterlockedExchangeAdd##sfx(lock_ptr(c, addr, bits / 8u), (S)src); \
        (void)lift_add##bits(c, old, src); \
        return old; \
    } \
    void live_lock_inc##bits(lift_ctx *c, uint32_t addr) { \
        (void)lift_inc##bits(c, (U)_InterlockedExchangeAdd##sfx(lock_ptr(c, addr, bits / 8u), 1)); \
    } \
    void live_lock_dec##bits(lift_ctx *c, uint32_t addr) { \
        (void)lift_dec##bits(c, (U)_InterlockedExchangeAdd##sfx(lock_ptr(c, addr, bits / 8u), -1)); \
    } \
    void live_lock_or##bits(lift_ctx *c, uint32_t addr, uint32_t src) { \
        (void)lift_logic##bits(c, (U)_InterlockedOr##sfx(lock_ptr(c, addr, bits / 8u), (S)src) | src); \
    } \
    void live_lock_and##bits(lift_ctx *c, uint32_t addr, uint32_t src) { \
        (void)lift_logic##bits(c, (U)_InterlockedAnd##sfx(lock_ptr(c, addr, bits / 8u), (S)src) & src); \
    } \
    /* Returns what the destination held; ZF says whether src was stored. */ \
    uint32_t live_lock_cmpxchg##bits(lift_ctx *c, uint32_t addr, uint32_t acc, uint32_t src) { \
        uint32_t old = (U)_InterlockedCompareExchange##sfx(lock_ptr(c, addr, bits / 8u), (S)src, (S)acc); \
        (void)lift_sub##bits(c, acc, old); \
        return old; \
    } \
    uint32_t live_lock_xchg##bits(lift_ctx *c, uint32_t addr, uint32_t src) { \
        return (U)_InterlockedExchange##sfx(lock_ptr(c, addr, bits / 8u), (S)src); \
    }
LIVE_LOCK(8, char, uint8_t, 8)
LIVE_LOCK(16, short, uint16_t, 16)
LIVE_LOCK(32, long, uint32_t, )

/* ---- live-only VEX/AVX2 helpers ------------------------------------------------------------
 * Low 128 bits live in c->xmm[0..7]; high 128 bits live per-thread in live_ymm_hi[0..7]. */
static __declspec(thread) uint8_t live_ymm_hi[8][16];

static void vmem_read(lift_ctx *c, uint32_t addr, uint8_t *dst, uint32_t len) {
    uint32_t off = addr & (LM_PAGE - 1u), first = LM_PAGE - off;
    lift_probe(c, addr, len);
    if (len <= first) {
        memcpy(dst, c->pt[addr >> 12] + off, len);
    } else {
        memcpy(dst, c->pt[addr >> 12] + off, first);
        memcpy(dst + first, c->pt[(addr + first) >> 12], len - first);
    }
}

static void vmem_write(lift_ctx *c, uint32_t addr, const uint8_t *src, uint32_t len) {
    uint32_t off = addr & (LM_PAGE - 1u), first = LM_PAGE - off;
    lift_probe(c, addr, len);
    if (len <= first) {
        memcpy(c->pt[addr >> 12] + off, src, len);
    } else {
        memcpy(c->pt[addr >> 12] + off, src, first);
        memcpy(c->pt[(addr + first) >> 12], src + first, len - first);
    }
}

static void ymm_get(const lift_ctx *c, uint32_t r, uint8_t out[32], uint32_t size) {
    memcpy(out, c->xmm[r], 16u);
    if (size > 16u) {
        memcpy(out + 16, live_ymm_hi[r], 16u);
    } else {
        memset(out + 16, 0, 16u);
    }
}

static void ymm_set(lift_ctx *c, uint32_t r, const uint8_t in[32], uint32_t size) {
    memcpy(c->xmm[r], in, 16u);
    if (size > 16u) {
        memcpy(live_ymm_hi[r], in + 16, 16u);
    } else {
        memset(live_ymm_hi[r], 0, 16u); /* VEX 128-bit instructions zero the upper lane */
    }
}

void live_vpxor(lift_ctx *c, uint32_t d, uint32_t a, uint32_t b, uint32_t size) {
    uint8_t va[32], vb[32], out[32];
    uint32_t k;
    ymm_get(c, a, va, size);
    ymm_get(c, b, vb, size);
    for (k = 0u; k < size; ++k) {
        out[k] = va[k] ^ vb[k];
    }
    ymm_set(c, d, out, size);
}

void live_vpxor_m(lift_ctx *c, uint32_t d, uint32_t a, uint32_t addr, uint32_t size) {
    uint8_t va[32], vb[32], out[32];
    uint32_t k;
    ymm_get(c, a, va, size);
    vmem_read(c, addr, vb, size);
    for (k = 0u; k < size; ++k) {
        out[k] = va[k] ^ vb[k];
    }
    ymm_set(c, d, out, size);
}

void live_vpcmpeq(lift_ctx *c, uint32_t d, uint32_t a, uint32_t b, uint32_t addr, int is_mem, uint32_t elem_bytes,
                  uint32_t size) {
    uint8_t va[32], vb[32], out[32];
    uint32_t k;
    ymm_get(c, a, va, size);
    if (is_mem) {
        vmem_read(c, addr, vb, size);
    } else {
        ymm_get(c, b, vb, size);
    }
    for (k = 0u; k < size; k += elem_bytes) {
        int eq = memcmp(va + k, vb + k, elem_bytes) == 0;
        memset(out + k, eq ? 0xff : 0x00, elem_bytes);
    }
    ymm_set(c, d, out, size);
}

uint32_t live_vpmovmskb(lift_ctx *c, uint32_t s, uint32_t size) {
    uint8_t vs[32];
    uint32_t k, mask = 0u;
    ymm_get(c, s, vs, size);
    for (k = 0u; k < size; ++k) {
        mask |= (uint32_t)(vs[k] >> 7) << k;
    }
    return mask;
}

void live_vzeroupper(lift_ctx *c) {
    (void)c;
    memset(live_ymm_hi, 0, sizeof live_ymm_hi);
}

void live_vpermq(lift_ctx *c, uint32_t d, uint32_t s, uint32_t addr, int is_mem, uint32_t imm) {
    uint64_t src[4], dst[4];
    uint32_t k;
    if (is_mem) {
        vmem_read(c, addr, (uint8_t *)src, 32u);
    } else {
        ymm_get(c, s, (uint8_t *)src, 32u);
    }
    for (k = 0u; k < 4u; ++k) {
        dst[k] = src[(imm >> (2u * k)) & 3u];
    }
    ymm_set(c, d, (const uint8_t *)dst, 32u);
}

void live_vpshufd(lift_ctx *c, uint32_t d, uint32_t s, uint32_t addr, int is_mem, uint32_t imm, uint32_t size) {
    uint32_t src[8], dst[8];
    uint32_t lane, k;
    if (is_mem) {
        vmem_read(c, addr, (uint8_t *)src, size);
    } else {
        ymm_get(c, s, (uint8_t *)src, size);
    }
    for (lane = 0u; lane < size / 16u; ++lane) {
        uint32_t base = lane * 4u;
        for (k = 0u; k < 4u; ++k) {
            dst[base + k] = src[base + ((imm >> (2u * k)) & 3u)];
        }
    }
    ymm_set(c, d, (const uint8_t *)dst, size);
}

void live_vmovdqu_store(lift_ctx *c, uint32_t addr, uint32_t s, uint32_t size) {
    uint8_t buf[32];
    ymm_get(c, s, buf, size);
    vmem_write(c, addr, buf, size);
}

void live_vmovdqu_load(lift_ctx *c, uint32_t d, uint32_t addr, uint32_t size) {
    uint8_t buf[32];
    vmem_read(c, addr, buf, size);
    ymm_set(c, d, buf, size);
}

void live_vmovdqu_rr(lift_ctx *c, uint32_t d, uint32_t s, uint32_t size) {
    uint8_t buf[32];
    ymm_get(c, s, buf, size);
    ymm_set(c, d, buf, size);
}

/* fnstenv [rcx]; ret  and  fldenv [rcx]; ret */
LIFT_THUNK(live_fnstenv) = {0xd9, 0x31, 0xc3};
LIFT_THUNK(live_fldenv) = {0xd9, 0x21, 0xc3};

void live_x87_fnstenv(lift_ctx *c, uint32_t addr) {
    uint8_t env[28];
    memset(env, 0, sizeof env);
    LIFT_TX(live_fnstenv)(env);
    memset(env + 0x0cu, 0, 6u);
    memset(env + 0x14u, 0, 8u);
    vmem_write(c, addr, env, 28u);
}

void live_x87_fldenv(lift_ctx *c, uint32_t addr) {
    uint8_t env[28];
    vmem_read(c, addr, env, 28u);
    LIFT_TX(live_fldenv)(env);
}

const live_core *live_core_get(void) {
    static live_core core;
    uint32_t i = 0u, j = 0u, k = 0u;
    lift_fn_entry *fns;
    lift_thunk_desc *thunks;
    if (core.fns != NULL) {
        return &core;
    }
    /* Both function tables ascend by entry; the host-fault handler needs every thunk in one table. */
    core.n_thunks = lift_batch_thunk_count + live_extra_thunk_count;
    fns = malloc((size_t)(lift_batch_fn_count + live_extra_fn_count + 1u) * sizeof *fns);
    thunks = malloc((size_t)(core.n_thunks + 1u) * sizeof *thunks);
    if (fns == NULL || thunks == NULL) {
        fprintf(stderr, "live_rt: out of memory\n");
        exit(3);
    }
    while (i < lift_batch_fn_count || j < live_extra_fn_count) {
        if (j == live_extra_fn_count || (i < lift_batch_fn_count && lift_batch_fns[i].entry < live_extra_fns[j].entry)) {
            fns[k++] = lift_batch_fns[i++];
        } else {
            /* An extra entry at an inventory address is that function's atomic form and replaces it. */
            if (i < lift_batch_fn_count && lift_batch_fns[i].entry == live_extra_fns[j].entry) {
                ++i;
                ++core.n_atomic;
            }
            fns[k++] = live_extra_fns[j++];
        }
    }
    core.n_fns = k;
    memcpy(thunks, lift_batch_thunks, (size_t)lift_batch_thunk_count * sizeof *thunks);
    memcpy(thunks + lift_batch_thunk_count, live_extra_thunks, (size_t)live_extra_thunk_count * sizeof *thunks);
    core.fns = fns;
    core.thunks = thunks;
    core.ranges = live_ranges;
    core.n_ranges = live_range_count;
    return &core;
}

void live_fp_enter(lift_ctx *c) {
    c->host_mxcsr = _mm_getcsr();
    _fxsave64(c->host_fx);
    memset(c->fx, 0, LM_FX_SIZE);
    lm_put16(c->fx + LM_FX_FCW, 0x027fu);
    lm_put32(c->fx + LM_FX_MXCSR, 0x1f80u);
    memset(c->xmm, 0, sizeof c->xmm);
    c->fx_valid = 0u;
    c->in_trial = 1u;
    _mm_setcsr(0x1f80u);
    x87_load(c->fx);
}

lift_ctx *live_ctx_create_worker(uint8_t **shared_pt) {
    lift_ctx *c = lift_ctx_create();
    VirtualFree(c->pt, 0u, MEM_RELEASE);
    c->pt = shared_pt;
    return c;
}

void live_ctx_destroy_worker(lift_ctx *c) {
    if (c == NULL) {
        return;
    }
    c->pt = NULL;
    lift_ctx_destroy(c);
}

/* ---- probes (scripts/lift/live_probes.py) ---------------------------------------------------------------------- */
static live_probe_fn live_probe_first;

void live_probe_hit(lift_ctx *c, uint32_t i) {
    if (_InterlockedIncrement64(&live_probe_hits[i]) == 1 && live_probe_first != NULL) {
        live_probe_first(c, i);
    }
}

uint32_t live_probe_set(live_probe_fn first_hit, const uint32_t **addrs, const volatile int64_t **hits) {
    live_probe_first = first_hit;
    *addrs = live_probe_addrs;
    *hits = live_probe_hits;
    return live_probe_count;
}
