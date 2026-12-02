/*
 * live_rt.c - the lifted runtime with real control transfers. See live.h.
 *
 * lift_rt.c is compiled unchanged; only the two entry points that stand in
 * for the outside world during a trial are replaced:
 *
 *   lift_leave      a trial records a call event and applies a stub; here the
 *                   transfer is real and goes back to the dispatch loop. The
 *                   generated functions of lifted.dll leave by return instead
 *                   (live_only.h); this serves the native stand-ins and the
 *                   atomic forms they hand calls to, shims and guest_call.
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
static int live_env_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr);

/* lift_rt.c keeps the context its host-fault handler serves in one static, `g_ctx`. Each guest thread has its
 * own context, so here the name stands for a per-thread slot: its declaration in lift_rt.c then declares the
 * accessor below, and every use reads or writes the calling thread's slot. */
#define g_ctx (*live_ctx_slot())
#define lm_access_fault live_access_fault
#define lm_env_access_fault live_env_access_fault
#define lift_leave lift_leave_trial
#define lift_stub_insn lift_stub_insn_trial
#include "../lifted_runtime/lift_rt.c"
#undef g_ctx
#undef lm_access_fault
#undef lm_env_access_fault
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

/* lm_env_access_fault's rule for an x87 environment or state image (lift_mptr_env: FNSTENV, FLDENV, FNSAVE,
 * FRSTOR), the image's last byte checked first, on the runner's pages. */
static int live_env_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr) {
    const lift_ctx *c = (const lift_ctx *)((const char *)env - offsetof(lift_ctx, env));
    uint32_t last = addr + (len - 1u);
    if (c->pt[addr >> 12] != NULL && c->pt[last >> 12] == NULL) {
        *fault_addr = last;
        return 1;
    }
    return live_access_fault(env, addr, len, fault_addr);
}

#include "live.h"

#include <intrin.h>

/* fnstcw word ptr [rcx]; ret */
LIFT_THUNK(live_fnstcw) = {0xd9, 0x39, 0xc3};

/* live_jump(jb, value): setjmp returns value where it saved jb, as longjmp makes it with a zero Frame (no
 * unwinding), without longjmp's LDMXCSR, FNCLEX and FLDCW: the MXCSR, the x87 control word and the x87 status
 * word (exception flags, condition codes, TOP) stay the guest's. The CRT's math exits read the precision flag
 * right after a transfer (fnstsw at 0x116b328c, after the jmp from 0x116a0c88, 0x116a0d98 and 0x116b8348).
 * The binaries are not /CETCOMPAT: there is no shadow stack to unwind. */
_Static_assert(offsetof(_JUMP_BUFFER, Rbx) == 0x08 && offsetof(_JUMP_BUFFER, Rsp) == 0x10 &&
                   offsetof(_JUMP_BUFFER, Rbp) == 0x18 && offsetof(_JUMP_BUFFER, Rsi) == 0x20 &&
                   offsetof(_JUMP_BUFFER, Rdi) == 0x28 && offsetof(_JUMP_BUFFER, R12) == 0x30 &&
                   offsetof(_JUMP_BUFFER, R15) == 0x48 && offsetof(_JUMP_BUFFER, Rip) == 0x50 &&
                   offsetof(_JUMP_BUFFER, Xmm6) == 0x60 && offsetof(_JUMP_BUFFER, Xmm15) == 0xf0,
               "live_jump reads _JUMP_BUFFER at these offsets");
LIFT_THUNK(live_jump) = {
    0x89, 0xd0,                                           /* mov eax, edx */
    0x48, 0x8b, 0x59, 0x08,                               /* mov rbx, [rcx+08h] */
    0x48, 0x8b, 0x69, 0x18,                               /* mov rbp, [rcx+18h] */
    0x48, 0x8b, 0x71, 0x20,                               /* mov rsi, [rcx+20h] */
    0x48, 0x8b, 0x79, 0x28,                               /* mov rdi, [rcx+28h] */
    0x4c, 0x8b, 0x61, 0x30,                               /* mov r12, [rcx+30h] */
    0x4c, 0x8b, 0x69, 0x38,                               /* mov r13, [rcx+38h] */
    0x4c, 0x8b, 0x71, 0x40,                               /* mov r14, [rcx+40h] */
    0x4c, 0x8b, 0x79, 0x48,                               /* mov r15, [rcx+48h] */
    0xf3, 0x0f, 0x6f, 0x71, 0x60,                         /* movdqu xmm6, [rcx+60h] */
    0xf3, 0x0f, 0x6f, 0x79, 0x70,                         /* movdqu xmm7, [rcx+70h] */
    0xf3, 0x44, 0x0f, 0x6f, 0x81, 0x80, 0x00, 0x00, 0x00, /* movdqu xmm8, [rcx+80h] */
    0xf3, 0x44, 0x0f, 0x6f, 0x89, 0x90, 0x00, 0x00, 0x00, /* movdqu xmm9, [rcx+90h] */
    0xf3, 0x44, 0x0f, 0x6f, 0x91, 0xa0, 0x00, 0x00, 0x00, /* movdqu xmm10, [rcx+0a0h] */
    0xf3, 0x44, 0x0f, 0x6f, 0x99, 0xb0, 0x00, 0x00, 0x00, /* movdqu xmm11, [rcx+0b0h] */
    0xf3, 0x44, 0x0f, 0x6f, 0xa1, 0xc0, 0x00, 0x00, 0x00, /* movdqu xmm12, [rcx+0c0h] */
    0xf3, 0x44, 0x0f, 0x6f, 0xa9, 0xd0, 0x00, 0x00, 0x00, /* movdqu xmm13, [rcx+0d0h] */
    0xf3, 0x44, 0x0f, 0x6f, 0xb1, 0xe0, 0x00, 0x00, 0x00, /* movdqu xmm14, [rcx+0e0h] */
    0xf3, 0x44, 0x0f, 0x6f, 0xb9, 0xf0, 0x00, 0x00, 0x00, /* movdqu xmm15, [rcx+0f0h] */
    0x48, 0x8b, 0x51, 0x50,                               /* mov rdx, [rcx+50h] */
    0x48, 0x8b, 0x61, 0x10,                               /* mov rsp, [rcx+10h] */
    0xff, 0xe2,                                           /* jmp rdx */
};
typedef void (*live_jump_fn)(void *jb, int value);

void lift_leave(lift_ctx *c) {
    /* The MXCSR and x87 control word stay live through live_jump. The buffer gets them too, for a
     * LIVE_JMP_STOP longjmp from this level, which reloads them. */
    _JUMP_BUFFER *jb = (_JUMP_BUFFER *)c->jb;
    jb->MxCsr = _mm_getcsr();
    LIFT_TX(live_fnstcw)(&jb->FpCsr);
    ((live_jump_fn)(void *)live_jump)(c->jb, LIVE_JMP_TRANSFER);
    __assume(0);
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
