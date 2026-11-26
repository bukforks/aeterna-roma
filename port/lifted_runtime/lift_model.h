/*
 * lift_model.h - shared trial model for the lifted tier.
 *
 * Included by both sides of the differential test:
 *   - the reference debugger (32-bit), which runs the original function bytes
 *     on the host CPU inside an inert child process, and
 *   - the lifted runner (64-bit), which runs the generated C.
 *
 * Everything that decides a trial's inputs, the callee stubs and the digest
 * lives here so the two sides cannot drift apart. Pure integer C17, no
 * floating point, no host-width assumptions. See docs/lifted_tier.md.
 */
#ifndef ROME2_LIFT_MODEL_H
#define ROME2_LIFT_MODEL_H

#include <stdint.h>
#include <string.h>

#define LM_MODEL_VERSION 2u

/* Per-function model features: the hex mask of a job's M line (no line: 0). */
#define LM_F_YMM 1u     /* the body has VEX-encoded instructions: the upper halves of YMM0..7 are trial state */
#define LM_F_X87_ENV 2u /* the body stores an x87 environment image (FNSTENV, FNSAVE) */

/* ---- guest address space ------------------------------------------------ */

#define LM_PAGE 4096u
#define LM_IMAGE_BASE 0x10000000u   /* preferred base; image mapped unrelocated */
#define LM_ARENA_LO 0x20000000u     /* lazily filled read/write memory */
#define LM_ARENA_HI 0x60000000u     /* exclusive */
#define LM_PTR_LO 0x20000000u       /* shaped pointers land in [PTR_LO, PTR_LO + PTR_SPAN) */
#define LM_PTR_SPAN 0x30000000u
#define LM_STACK_TOP 0x5ff00000u    /* initial ESP; [ESP] holds LM_RET_SENTINEL */
#define LM_RET_SENTINEL 0x0000deadu /* never mapped: first 64 KiB of the address space */

typedef struct lm_env {
    uint32_t image_size; /* SizeOfImage rounded up to a page; 0 when no image is loaded */
    uint32_t fs_base;    /* page-aligned TEB address; 0 when the TEB page is not modelled */
} lm_env;

/* A page is model-valid when it is image, arena or the TEB page. Anything
 * else is a fault on both sides. */
static inline int lm_valid_page(const lm_env *env, uint32_t addr) {
    uint32_t page = addr & ~(LM_PAGE - 1u);
    if ((uint32_t)(page - LM_IMAGE_BASE) < env->image_size) {
        return 1;
    }
    if ((uint32_t)(page - LM_ARENA_LO) < (LM_ARENA_HI - LM_ARENA_LO)) {
        return 1;
    }
    return env->fs_base != 0u && page == env->fs_base;
}

/* First faulting byte of an access [addr, addr + len), len in 1..4096.
 * Returns 1 and stores the address the CPU reports (the first byte when its
 * page is invalid, otherwise the start of the next page) or returns 0. */
static inline int lm_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr) {
    uint32_t last = addr + (len - 1u);
    if (!lm_valid_page(env, addr)) {
        *fault_addr = addr;
        return 1;
    }
    if (((addr ^ last) & ~(LM_PAGE - 1u)) != 0u && !lm_valid_page(env, last)) {
        *fault_addr = last & ~(LM_PAGE - 1u);
        return 1;
    }
    return 0;
}

/* The same for the x87 environment and state images (FNSTENV, FLDENV, FNSAVE,
 * FRSTOR; len 28 or 108): the CPU checks the last byte of the image before it
 * starts on the first, so when only the far page is invalid the address it
 * reports is that of the last byte. */
static inline int lm_env_access_fault(const lm_env *env, uint32_t addr, uint32_t len, uint32_t *fault_addr) {
    uint32_t last = addr + (len - 1u);
    if (lm_valid_page(env, addr) && !lm_valid_page(env, last)) {
        *fault_addr = last;
        return 1;
    }
    return lm_access_fault(env, addr, len, fault_addr);
}

/* ---- deterministic inputs ----------------------------------------------- */

static inline uint32_t lm_mix32(uint32_t x) {
    x ^= x >> 16;
    x *= 0x85ebca6bu;
    x ^= x >> 13;
    x *= 0xc2b2ae35u;
    x ^= x >> 16;
    return x;
}

static inline uint32_t lm_hash2(uint32_t a, uint32_t b) {
    return lm_mix32((a * 0x9e3779b1u) ^ lm_mix32(b + 0x7f4a7c15u));
}

static inline uint32_t lm_shape_ptr(uint32_t h) {
    return LM_PTR_LO + (((h >> 3) % (LM_PTR_SPAN >> 4)) << 4); /* 16-byte aligned */
}

/* Value classes: 3/8 arena pointer, 1/8 zero, 1/8 small int, 1/8 tiny int,
 * 1/8 common float bit pattern, 1/8 unshaped. */
static inline uint32_t lm_shape(uint32_t h) {
    static const uint32_t floats[8] = {
        0x3f800000u, 0x3f000000u, 0x40000000u, 0xbf800000u,
        0x42c80000u, 0x3e800000u, 0x40400000u, 0x41200000u,
    };
    switch (h & 7u) {
    case 0u:
    case 1u:
    case 2u:
        return lm_shape_ptr(h);
    case 3u:
        return 0u;
    case 4u:
        return (h >> 3) & 0x3fu;
    case 5u:
        return (h >> 3) & 3u;
    case 6u:
        return floats[(h >> 3) & 7u];
    default:
        return lm_mix32(h ^ 0xa5a5a5a5u);
    }
}

/* Pristine dword at a 4-aligned arena address. */
static inline uint32_t lm_fill_dword(uint32_t seed, uint32_t addr) {
    if (addr == LM_STACK_TOP) {
        return LM_RET_SENTINEL;
    }
    return lm_shape(lm_hash2(seed, addr >> 2));
}

/* Pristine contents of the arena page at page_addr (little-endian dwords). */
static inline void lm_fill_page(uint32_t seed, uint32_t page_addr, uint8_t out[LM_PAGE]) {
    uint32_t i;
    for (i = 0u; i < LM_PAGE; i += 4u) {
        uint32_t v = lm_fill_dword(seed, page_addr + i);
        out[i] = (uint8_t)v;
        out[i + 1u] = (uint8_t)(v >> 8);
        out[i + 2u] = (uint8_t)(v >> 16);
        out[i + 3u] = (uint8_t)(v >> 24);
    }
}

/* General registers use the x86 encoding order. */
enum { LM_EAX, LM_ECX, LM_EDX, LM_EBX, LM_ESP, LM_EBP, LM_ESI, LM_EDI, LM_GPR_COUNT };

#define LM_EFLAGS_INIT 0x00000202u /* IF set, DF clear */
#define LM_EFLAGS_DF 0x00000400u

static inline void lm_init_gpr(uint32_t seed, uint32_t r[LM_GPR_COUNT]) {
    uint32_t i;
    for (i = 0u; i < LM_GPR_COUNT; ++i) {
        r[i] = lm_shape(lm_hash2(seed ^ 0x52454753u, i));
    }
    r[LM_ECX] = lm_shape_ptr(lm_hash2(seed ^ 0x52454753u, 0x100u)); /* this */
    r[LM_ESP] = LM_STACK_TOP;
}

/* FXSAVE image offsets (identical in 32-bit and 64-bit mode for these fields). */
#define LM_FX_SIZE 512u
#define LM_FX_FCW 0u
#define LM_FX_FSW 2u
#define LM_FX_FTW 4u /* abridged: bit i set when physical register i is not empty */
#define LM_FX_FOP 6u /* opcode of the last x87 instruction that raised an unmasked exception, 11 bits */
#define LM_FX_FIP 8u /* address of the last x87 instruction other than a control instruction */
#define LM_FX_FDP 16u /* operand address of the instruction FOP names */
#define LM_FX_MXCSR 24u
#define LM_FX_ST 32u   /* ST(i) at LM_FX_ST + 16 * i, 10 significant bytes, stack order */
#define LM_FX_XMM 160u /* XMM(i) at LM_FX_XMM + 16 * i; only XMM0..XMM7 are modelled */

#define LM_FCW_INIT 0x027fu /* MSVC 32-bit default: 53-bit precision, all masked */
#define LM_MXCSR_INIT 0x1f80u

static inline void lm_put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static inline void lm_put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static inline uint32_t lm_get16(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8);
}

static inline uint32_t lm_get32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Initial x87/SSE state: empty x87 stack, default control words, shaped
 * XMM0..7. The last-instruction fields (FOP, FIP, FDP and the two selectors)
 * start at zero. */
static inline void lm_init_fx(uint32_t seed, uint8_t fx[LM_FX_SIZE]) {
    uint32_t i;
    memset(fx, 0, LM_FX_SIZE);
    lm_put16(fx + LM_FX_FCW, LM_FCW_INIT);
    lm_put32(fx + LM_FX_MXCSR, LM_MXCSR_INIT);
    for (i = 0u; i < 32u; ++i) {
        lm_put32(fx + LM_FX_XMM + 4u * i, lm_shape(lm_hash2(seed ^ 0x584d4d30u, i)));
    }
}

/* Upper halves of YMM0..7, 16 bytes each, register order. They are trial
 * state only for a function with LM_F_YMM: shaped at the start of a trial,
 * left alone by every stub, and hashed after each call and terminal record.
 * For any other function they are zero at the start of a trial and no
 * translated instruction can read or change them. */
#define LM_YMM_HI_SIZE 128u

static inline void lm_init_ymm_hi(uint32_t seed, uint8_t hi[LM_YMM_HI_SIZE]) {
    uint32_t i;
    for (i = 0u; i < 32u; ++i) {
        lm_put32(hi + 4u * i, lm_shape(lm_hash2(seed ^ 0x594d4d48u, i)));
    }
}

/* ---- x87 environment image ----------------------------------------------------
 * FNSTENV writes and FLDENV reads 28 bytes; FNSAVE and FRSTOR append the
 * eight registers in stack order, 10 bytes each (108 bytes):
 *
 *    +0 FCW   +4 FSW   +8 FTW (two bits per physical register)
 *   +12 FIP   +16 FCS (low word), FOP (high word)   +20 FDP   +24 FDS (low word)
 *
 * The upper words of the FCW, FSW, FTW and FDS dwords are stored as 0xffff
 * and ignored on load. FIP is the address of the last executed x87
 * instruction that is not a control instruction (its first prefix byte when
 * it has prefixes). The control instructions are FNSTCW, FLDCW, FNSTSW,
 * FNCLEX, FNINIT, FNSTENV, FLDENV, FNSAVE, FRSTOR, WAIT and the 8087/287
 * no-ops FENI, FDISI and FSETPM; MMX instructions and EMMS do not count
 * either. FOP and FDP change only when such an instruction leaves an unmasked
 * exception pending: FOP becomes the low three bits of its first opcode byte
 * and its ModRM byte, FDP the offset of its memory operand without a segment
 * base (unchanged when it has none). FCS and FDS are always stored as zero.
 * FNINIT and FNSAVE zero FIP, FOP and FDP; FLDENV and FRSTOR load them from
 * the image (FOP from its low 11 bits); callee stubs leave them alone.
 *
 * Processors differ here: older ones update FDP with every memory operand and
 * store the two selectors. The reference takes two images in its own process
 * and refuses a function with LM_F_X87_ENV on a machine that does not follow
 * the rules above. */
#define LM_ENV_SIZE 28u
#define LM_ENV_STATE_SIZE 108u
#define LM_ENV_FIP 12u
#define LM_ENV_FCS_FOP 16u
#define LM_ENV_FDP 20u
#define LM_ENV_FDS 24u

/* Writes the last-instruction fields of an environment image. */
static inline void lm_env_put_pointers(uint8_t *image, uint32_t fip, uint32_t fop, uint32_t fdp) {
    lm_put32(image + LM_ENV_FIP, fip);
    lm_put32(image + LM_ENV_FCS_FOP, (fop & 0x7ffu) << 16);
    lm_put32(image + LM_ENV_FDP, fdp);
    lm_put32(image + LM_ENV_FDS, 0xffff0000u);
}

/* ---- stubs ---------------------------------------------------------------
 * Callees and a few instructions are never executed; both sides replace them
 * with these deterministic effects. `n` is the zero-based index of the stub
 * event within the trial (calls and stubbed instructions share one counter). */

static inline void lm_stub_call_regs(uint32_t seed, uint32_t n, uint32_t *eax, uint32_t *ecx, uint32_t *edx) {
    *eax = lm_shape(lm_hash2(seed ^ 0x43414c4cu, 4u * n));
    *ecx = lm_shape(lm_hash2(seed ^ 0x43414c4cu, 4u * n + 1u));
    *edx = lm_shape(lm_hash2(seed ^ 0x43414c4cu, 4u * n + 2u));
}

/* 80-bit value a floating-point-returning callee stub leaves in ST(0). */
static inline const uint8_t *lm_stub_call_st0(uint32_t seed, uint32_t n) {
    static const uint8_t values[8][10] = {
        {0, 0, 0, 0, 0, 0, 0, 0x80, 0xff, 0x3f}, /* 1.0 */
        {0, 0, 0, 0, 0, 0, 0, 0x80, 0xfe, 0x3f}, /* 0.5 */
        {0, 0, 0, 0, 0, 0, 0, 0x80, 0x00, 0x40}, /* 2.0 */
        {0, 0, 0, 0, 0, 0, 0, 0x00, 0x00, 0x00}, /* 0.0 */
        {0, 0, 0, 0, 0, 0, 0, 0x80, 0xff, 0xbf}, /* -1.0 */
        {0, 0, 0, 0, 0, 0, 0, 0xc8, 0x05, 0x40}, /* 100.0 */
        {0, 0, 0, 0, 0, 0, 0, 0x80, 0xfd, 0x3f}, /* 0.25 */
        {0, 0, 0, 0, 0, 0, 0, 0xc0, 0x00, 0x40}, /* 3.0 */
    };
    return values[lm_hash2(seed ^ 0x43414c4cu, 4u * n + 3u) & 7u];
}

/* Raw x87 push on an FXSAVE image: no overflow semantics, the slot is
 * overwritten. Both sides apply exactly this edit for a float-returning stub. */
static inline void lm_fx_push(uint8_t fx[LM_FX_SIZE], const uint8_t value[10]) {
    uint32_t fsw = lm_get16(fx + LM_FX_FSW);
    uint32_t top = ((fsw >> 11) - 1u) & 7u;
    int i;
    for (i = 7; i > 0; --i) {
        memcpy(fx + LM_FX_ST + 16u * (uint32_t)i, fx + LM_FX_ST + 16u * (uint32_t)(i - 1), 10u);
    }
    memcpy(fx + LM_FX_ST, value, 10u);
    lm_put16(fx + LM_FX_FSW, (fsw & ~0x3800u) | (top << 11));
    fx[LM_FX_FTW] = (uint8_t)(fx[LM_FX_FTW] | (1u << top));
}

/* Stubbed instructions. CPUID and RDTSC are replaced because their results
 * depend on the core and the clock. INT n, SYSCALL and SYSENTER end the trial. */
enum { LM_INSN_CPUID = 1, LM_INSN_RDTSC = 2, LM_INSN_TRAP = 3, LM_INSN_XGETBV = 4, LM_INSN_RDTSCP = 5 };

static inline void lm_stub_insn_regs(uint32_t seed, uint32_t n, uint32_t out[4] /* eax, ebx, ecx, edx */) {
    out[0] = lm_mix32(lm_hash2(seed ^ 0x494e534eu, 4u * n));
    out[1] = lm_mix32(lm_hash2(seed ^ 0x494e534eu, 4u * n + 1u));
    out[2] = lm_mix32(lm_hash2(seed ^ 0x494e534eu, 4u * n + 2u));
    out[3] = lm_mix32(lm_hash2(seed ^ 0x494e534eu, 4u * n + 3u));
}

/* ---- trial outcome -------------------------------------------------------- */

/* Terminal kinds that take part in the digest. */
enum {
    LM_T_LEAVE = 1, /* control left the body; target == LM_RET_SENTINEL is a clean return */
    LM_T_FAULT = 2, /* access to a page that is not model-valid, or #GP (addr 0xffffffff) */
    LM_T_EXC = 3,   /* CPU exception, see LM_X_* */
    LM_T_STEP = 4,  /* step budget reached (step mode only) */
};

/* Outcomes that exclude a trial from comparison. */
enum {
    LM_S_OK = 0,
    LM_S_TIMEOUT = 1,     /* reference: wall-clock limit */
    LM_S_FOREIGN = 2,     /* lifted: touched an address the reference child has mapped for itself */
    LM_S_BUDGET = 3,      /* lifted: safety instruction budget exhausted */
    LM_S_UNSUPPORTED = 4, /* lifted: reached an instruction the lifter did not translate, or the
                             trial changed bytes of the function's own body */
    LM_S_HARNESS = 5,     /* reference: harness failure (child died, setup failed) */
};

enum { LM_X_DIV = 1, LM_X_BKPT = 2, LM_X_ILL = 3, LM_X_PRIV = 4, LM_X_FP = 5, LM_X_TRAP = 6, LM_X_OTHER = 7 };

/* Windows exception code -> LM_X_* (0 for access violation / single step,
 * which the caller handles itself). */
static inline uint32_t lm_exc_class(uint32_t code) {
    switch (code) {
    case 0xc0000094u: /* integer divide by zero */
    case 0xc0000095u: /* integer overflow (quotient too large) */
        return LM_X_DIV;
    case 0x80000003u:
    case 0x4000001fu: /* WOW64 breakpoint */
        return LM_X_BKPT;
    case 0xc000001du:
        return LM_X_ILL;
    case 0xc0000096u:
        return LM_X_PRIV;
    case 0xc000008du:
    case 0xc000008eu:
    case 0xc000008fu:
    case 0xc0000090u:
    case 0xc0000091u:
    case 0xc0000092u:
    case 0xc0000093u:
    case 0xc00002b4u:
    case 0xc00002b5u:
        return LM_X_FP;
    case 0xc0000005u:
    case 0x80000004u:
    case 0x4000001eu: /* WOW64 single step */
        return 0u;
    default:
        return LM_X_OTHER;
    }
}

/* ---- digest ---------------------------------------------------------------- */

typedef struct lm_hash {
    uint64_t h;
} lm_hash;

static inline void lm_hash_init(lm_hash *s) {
    s->h = 0xcbf29ce484222325ull;
}

static inline void lm_hash_bytes(lm_hash *s, const uint8_t *p, uint32_t n) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        s->h = (s->h ^ p[i]) * 0x100000001b3ull;
    }
}

static inline void lm_hash_u32(lm_hash *s, uint32_t v) {
    uint8_t b[4];
    lm_put32(b, v);
    lm_hash_bytes(s, b, 4u);
}

/* x87 control/status/tag, ST(0..7), MXCSR and XMM0..7. Last-instruction
 * pointers and reserved bytes are left out: a function can only observe the
 * pointers by storing an environment image, which the memory record covers. */
static inline void lm_hash_fx(lm_hash *s, const uint8_t fx[LM_FX_SIZE]) {
    uint32_t i;
    lm_hash_bytes(s, fx + LM_FX_FCW, 2u);
    lm_hash_bytes(s, fx + LM_FX_FSW, 2u);
    lm_hash_bytes(s, fx + LM_FX_FTW, 1u);
    for (i = 0u; i < 8u; ++i) {
        lm_hash_bytes(s, fx + LM_FX_ST + 16u * i, 10u);
    }
    lm_hash_bytes(s, fx + LM_FX_MXCSR, 4u);
    lm_hash_bytes(s, fx + LM_FX_XMM, 128u);
}

/* Machine state common to every record: the eight general registers, the
 * direction flag and the x87/SSE state. Arithmetic flags are left out; they
 * are dead at calls and returns under every convention the image uses. */
static inline void lm_hash_state(lm_hash *s, const uint32_t r[LM_GPR_COUNT], uint32_t eflags,
                                 const uint8_t fx[LM_FX_SIZE]) {
    uint32_t i;
    for (i = 0u; i < LM_GPR_COUNT; ++i) {
        lm_hash_u32(s, r[i]);
    }
    lm_hash_u32(s, (eflags & LM_EFLAGS_DF) != 0u);
    lm_hash_fx(s, fx);
}

/* Follows every call and terminal record of a function with LM_F_YMM. */
static inline void lm_hash_ymm_hi(lm_hash *s, const uint8_t hi[LM_YMM_HI_SIZE]) {
    lm_hash_u32(s, 0x59u);
    lm_hash_bytes(s, hi, LM_YMM_HI_SIZE);
}

#define LM_CALL_STACK_WORDS 8u
#define LM_PEEK_INVALID 0xffffffffu /* recorded for a stack word on a page that is not model-valid */

/* Call event. `r[LM_ESP]` is ESP after the return address was pushed, `site`
 * is that return address, `stack[i]` is the dword at ESP + 4 + 4 * i (reading
 * it materialises the page like any other access; LM_PEEK_INVALID when the
 * dword is not entirely on model-valid pages). */
static inline void lm_hash_call(lm_hash *s, uint32_t target, uint32_t site, const uint32_t r[LM_GPR_COUNT],
                                uint32_t eflags, const uint8_t fx[LM_FX_SIZE],
                                const uint32_t stack[LM_CALL_STACK_WORDS]) {
    uint32_t i;
    lm_hash_u32(s, 0x43u);
    lm_hash_u32(s, target);
    lm_hash_u32(s, site);
    lm_hash_state(s, r, eflags, fx);
    for (i = 0u; i < LM_CALL_STACK_WORDS; ++i) {
        lm_hash_u32(s, stack[i]);
    }
}

/* Stubbed-instruction event (CPUID, RDTSC, ...): kind and the instruction address. */
static inline void lm_hash_insn(lm_hash *s, uint32_t kind, uint32_t eip) {
    lm_hash_u32(s, 0x49u);
    lm_hash_u32(s, kind);
    lm_hash_u32(s, eip);
}

/* Terminal record.
 *   LM_T_LEAVE: a = target, b = 0; r[LM_ESP] is ESP after the transfer (after RET popped).
 *   LM_T_FAULT: a = address of the faulting instruction, b = faulting data address.
 *   LM_T_EXC:   a = address of the faulting instruction, b = LM_X_* class.
 *   LM_T_STEP:  a = address of the next instruction, b = 0.
 * For FAULT and EXC the state is the state before the faulting instruction. */
static inline void lm_hash_terminal(lm_hash *s, uint32_t kind, uint32_t a, uint32_t b,
                                    const uint32_t r[LM_GPR_COUNT], uint32_t eflags,
                                    const uint8_t fx[LM_FX_SIZE]) {
    lm_hash_u32(s, 0x54u);
    lm_hash_u32(s, kind);
    lm_hash_u32(s, a);
    lm_hash_u32(s, b);
    lm_hash_state(s, r, eflags, fx);
}

/* Memory record: after the terminal record, call lm_hash_mem_begin, then
 * lm_hash_mem_byte for every byte that differs from its pristine value, in
 * ascending address order, then lm_hash_mem_end with the number of bytes. */
static inline void lm_hash_mem_begin(lm_hash *s) {
    lm_hash_u32(s, 0x4du);
}

static inline void lm_hash_mem_byte(lm_hash *s, uint32_t addr, uint8_t value) {
    lm_hash_u32(s, addr);
    lm_hash_bytes(s, &value, 1u);
}

static inline void lm_hash_mem_end(lm_hash *s, uint32_t count) {
    lm_hash_u32(s, 0x45u);
    lm_hash_u32(s, count);
}

/* ---- per-trial input overrides ---------------------------------------------
 * A trial is a seed and an optional list of overrides. An override replaces
 * one input the seed would decide: an initial register, flag or x87/SSE
 * value, an initial memory dword, or what one stub leaves behind. Overrides
 * are inputs only: the trial runs and is compared like any other. They apply
 * in list order, so where two overrides name the same input the later one
 * wins. A trial without overrides is exactly the trial of its seed. */

#define LM_OVR_MAX 1024u /* overrides in one trial */

enum {
    LM_OVR_REG = 1,   /* a = general register (LM_EAX..LM_EDI); v = its initial value */
    LM_OVR_MEM = 2,   /* a = address; v = the dword there before the trial (little-endian, any
                         alignment; see lm_ovr_mem_valid) */
    LM_OVR_CALL = 3,  /* a = stub event index n; b = LM_OVC_*; what the call stub leaves when
                         event n is a call event */
    LM_OVR_INSN = 4,  /* a = stub event index n; b = 0..3 for EAX, EBX, ECX, EDX of
                         lm_stub_insn_regs when event n is a stubbed instruction */
    LM_OVR_XMM = 5,   /* a = dword index 0..31 into XMM0..XMM7; v = its initial value */
    LM_OVR_ST = 6,    /* a = x87 register 0..7 (ST(a) at entry, TOP = 0); b = LM_OVP_*; the
                         register is not empty at entry and that part of it is v */
    LM_OVR_FLAGS = 7, /* v = initial EFLAGS; only the bits of LM_EFLAGS_OVR are taken */
};

/* LM_OVR_CALL parts: the three registers, then the 80-bit value a
 * floating-point stub pushes (parts not named keep lm_stub_call_st0's). */
enum { LM_OVC_EAX = 0, LM_OVC_ECX = 1, LM_OVC_EDX = 2, LM_OVC_ST0_LO = 3, LM_OVC_ST0_HI = 4, LM_OVC_ST0_EXP = 5 };
/* Parts of an 80-bit x87 value: significand bits 31..0 and 63..32, then sign and exponent (16 bits). */
enum { LM_OVP_LO = 0, LM_OVP_HI = 1, LM_OVP_EXP = 2 };

#define LM_EFLAGS_OVR 0x00000cd5u /* CF PF AF ZF SF DF OF */

typedef struct lm_override {
    uint32_t kind; /* LM_OVR_* */
    uint32_t a, b; /* which input; b is 0 where the kind has no second index */
    uint32_t v;    /* value */
} lm_override;

/* Job-file letter of a kind ('r', 'm', 'c', 'i', 'x', 's', 'f'), and back; 0 when unknown. */
static inline uint32_t lm_ovr_kind(int letter) {
    static const char letters[] = "?rmcixsf";
    uint32_t k;
    for (k = LM_OVR_REG; k <= LM_OVR_FLAGS; ++k) {
        if (letters[k] == letter) {
            return k;
        }
    }
    return 0u;
}

static inline int lm_ovr_letter(uint32_t kind) {
    return kind >= LM_OVR_REG && kind <= LM_OVR_FLAGS ? "?rmcixsf"[kind] : 0;
}

/* Index ranges of one override. A job file with an override that fails this is malformed. */
static inline int lm_ovr_wellformed(const lm_override *o) {
    switch (o->kind) {
    case LM_OVR_REG:
        return o->a < LM_GPR_COUNT && o->b == 0u;
    case LM_OVR_MEM:
        return o->b == 0u;
    case LM_OVR_CALL:
        return o->b <= LM_OVC_ST0_EXP && (o->b != LM_OVC_ST0_EXP || o->v <= 0xffffu);
    case LM_OVR_INSN:
        return o->b <= 3u;
    case LM_OVR_XMM:
        return o->a < 32u && o->b == 0u;
    case LM_OVR_ST:
        return o->a < 8u && o->b <= LM_OVP_EXP && (o->b != LM_OVP_EXP || o->v <= 0xffffu);
    case LM_OVR_FLAGS:
        return o->a == 0u && o->b == 0u;
    default:
        return 0;
    }
}

/* A memory override may only name bytes of arena and image pages. Each side
 * also refuses one that touches a page holding part of the body of the
 * function under test (the reference shows those pages through its exec
 * view). A trial with an override that is refused is not run: its status is
 * LM_S_HARNESS on both sides. */
static inline int lm_ovr_mem_valid(const lm_env *env, uint32_t addr) {
    uint32_t i;
    for (i = 0u; i < 4u; i += 3u) {
        uint32_t page = (addr + i) & ~(LM_PAGE - 1u);
        if ((uint32_t)(page - LM_IMAGE_BASE) >= env->image_size &&
            (uint32_t)(page - LM_ARENA_LO) >= (LM_ARENA_HI - LM_ARENA_LO)) {
            return 0;
        }
    }
    return 1;
}

static inline void lm_hash_ovr_list(lm_hash *s, const lm_override *o, uint32_t n) {
    uint32_t i;
    lm_hash_u32(s, n);
    for (i = 0u; i < n; ++i) {
        lm_hash_u32(s, o[i].kind);
        lm_hash_u32(s, o[i].a);
        lm_hash_u32(s, o[i].b);
        lm_hash_u32(s, o[i].v);
    }
}

/* Identity of an override list: with the seed it names the trial in result,
 * coverage and trace lines. Only printed for a list that is not empty. */
static inline uint64_t lm_ovr_id(const lm_override *o, uint32_t n) {
    lm_hash s;
    lm_hash_init(&s);
    lm_hash_ovr_list(&s, o, n);
    return s.h;
}

/* First record of the digest of a trial that has overrides (a trial without
 * them has no such record, so its digest is the one of its seed alone): the
 * list as given, then the initial machine state after lm_ovr_init_gpr,
 * lm_ovr_init_eflags and lm_ovr_init_fx were applied to it. */
static inline void lm_hash_overrides(lm_hash *s, const lm_override *o, uint32_t n, const uint32_t r[LM_GPR_COUNT],
                                     uint32_t eflags, const uint8_t fx[LM_FX_SIZE]) {
    lm_hash_u32(s, 0x4fu);
    lm_hash_ovr_list(s, o, n);
    lm_hash_state(s, r, eflags, fx);
}

/* Initial general registers: after lm_init_gpr. */
static inline void lm_ovr_init_gpr(const lm_override *o, uint32_t n, uint32_t r[LM_GPR_COUNT]) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_REG) {
            r[o[i].a] = o[i].v;
        }
    }
}

/* Initial EFLAGS: pass LM_EFLAGS_INIT. */
static inline uint32_t lm_ovr_init_eflags(const lm_override *o, uint32_t n, uint32_t eflags) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_FLAGS) {
            eflags = (eflags & ~LM_EFLAGS_OVR) | (o[i].v & LM_EFLAGS_OVR);
        }
    }
    return eflags;
}

static inline void lm_ovr_put_x87(uint8_t value[10], uint32_t part, uint32_t v) {
    if (part == LM_OVP_LO) {
        lm_put32(value, v);
    } else if (part == LM_OVP_HI) {
        lm_put32(value + 4u, v);
    } else {
        lm_put16(value + 8u, v);
    }
}

/* Initial x87/SSE state: after lm_init_fx. The x87 stack top is 0 at entry,
 * so ST(a) is physical register a and tag bit a marks it as in use. */
static inline void lm_ovr_init_fx(const lm_override *o, uint32_t n, uint8_t fx[LM_FX_SIZE]) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_XMM) {
            lm_put32(fx + LM_FX_XMM + 4u * o[i].a, o[i].v);
        } else if (o[i].kind == LM_OVR_ST) {
            lm_ovr_put_x87(fx + LM_FX_ST + 16u * o[i].a, o[i].b, o[i].v);
            fx[LM_FX_FTW] = (uint8_t)(fx[LM_FX_FTW] | (1u << o[i].a));
        }
    }
}

/* Pristine contents of the page at page_addr: after lm_fill_page or the image
 * bytes were put into `page`. Both sides call this whenever they produce a
 * page's pristine contents, so an override takes effect when its page
 * materialises and its bytes are not differences in the memory record.
 * Returns nonzero when the page holds a byte of an override. */
static inline int lm_ovr_page(const lm_override *o, uint32_t n, uint32_t page_addr, uint8_t page[LM_PAGE]) {
    uint32_t i, k;
    int hit = 0;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind != LM_OVR_MEM) {
            continue;
        }
        for (k = 0u; k < 4u; ++k) {
            uint32_t off = o[i].a + k - page_addr;
            if (off < LM_PAGE) {
                page[off] = (uint8_t)(o[i].v >> (8u * k));
                hit = 1;
            }
        }
    }
    return hit;
}

/* Call stub of event stub_n: after lm_stub_call_regs. */
static inline void lm_ovr_call_regs(const lm_override *o, uint32_t n, uint32_t stub_n, uint32_t *eax, uint32_t *ecx,
                                    uint32_t *edx) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_CALL && o[i].a == stub_n) {
            if (o[i].b == LM_OVC_EAX) {
                *eax = o[i].v;
            } else if (o[i].b == LM_OVC_ECX) {
                *ecx = o[i].v;
            } else if (o[i].b == LM_OVC_EDX) {
                *edx = o[i].v;
            }
        }
    }
}

/* Value a floating-point call stub pushes for event stub_n: lm_stub_call_st0
 * with the overridden parts replaced. */
static inline void lm_ovr_call_st0(const lm_override *o, uint32_t n, uint32_t seed, uint32_t stub_n,
                                   uint8_t value[10]) {
    uint32_t i;
    memcpy(value, lm_stub_call_st0(seed, stub_n), 10u);
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_CALL && o[i].a == stub_n && o[i].b >= LM_OVC_ST0_LO) {
            lm_ovr_put_x87(value, o[i].b - LM_OVC_ST0_LO, o[i].v);
        }
    }
}

/* Stubbed instruction of event stub_n: after lm_stub_insn_regs. */
static inline void lm_ovr_insn_regs(const lm_override *o, uint32_t n, uint32_t stub_n, uint32_t out[4]) {
    uint32_t i;
    for (i = 0u; i < n; ++i) {
        if (o[i].kind == LM_OVR_INSN && o[i].a == stub_n) {
            out[o[i].b] = o[i].v;
        }
    }
}

#endif /* ROME2_LIFT_MODEL_H */
