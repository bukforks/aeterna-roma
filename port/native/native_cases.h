/*
 * native_cases.h - the file of recorded calls that live.exe --native-capture writes (port/native/live_native.c) and
 * the admission gate replays (scripts/lift/verify_native.py: test_native32.c against the original bytes,
 * test_native64.c against the lifted function).
 *
 * A record is one call at a stand-in's entry, taken before the stand-in or the lifted function runs: the guest
 * registers, flags, XMM0-7, MXCSR and x87 state, and the bytes of every guest range the function reads or writes
 * (its frame and arguments, and what they point to, as the header of its core names them: dxt1_strip.h,
 * grid_cells.h), with the places that hold pointers to those ranges, so that a harness that cannot map a range at
 * its own address can move all of them by one offset. Little-endian, every field 4-byte aligned:
 *
 *     native_cases_file
 *     records: native_case_head, n_ptrs native_case_ptr, then n_ranges times {native_case_range, len bytes, zero
 *              padding to a multiple of 4}; head.size counts the whole record
 *
 * A file cut short by the end of the run (a partial last record) is read up to its last whole record.
 */
#ifndef ROME2_NATIVE_CASES_H
#define ROME2_NATIVE_CASES_H

#include <stdint.h>

#define NATIVE_CASES_MAGIC 0x43454e41u /* "ANEC" */
#define NATIVE_CASE_MAGIC 0x45534143u  /* "CASE" */
#define NATIVE_CASES_VERSION 1u

typedef struct native_cases_file {
    uint32_t magic, version, head_size, reserved;
} native_cases_file;

typedef struct native_case_head {
    uint32_t magic, size; /* size: the record's bytes, this header included */
    uint32_t entry;       /* the function */
    uint32_t call;        /* its calls at the entry before this one, on every thread, from the run's start */
    uint32_t thread;      /* the host thread (Windows thread id) */
    uint32_t r[8];        /* EAX ECX EDX EBX ESP EBP ESI EDI */
    uint8_t flags[8];     /* CF PF AF ZF SF OF DF (0 or 1), then 0 */
    uint32_t mxcsr;
    uint32_t n_ptrs, n_ranges;
    uint32_t reserved;
    uint8_t xmm[8][16]; /* guest XMM0-7 */
    uint8_t fx[512];    /* fxsave image of the guest's x87 state (and MXCSR at +24); FOP, FIP, FDP, the XMM area and the
                           reserved bytes are zero (host addresses and host registers, not guest state) */
} native_case_head;

#define NATIVE_PTR_REG 0u /* where: a register, as an index into r[] */
#define NATIVE_PTR_MEM 1u /* where: the guest address of a dword inside a recorded range */

typedef struct native_case_ptr {
    uint32_t kind, where;
} native_case_ptr;

#define NATIVE_RANGE_IMAGE 1u /* addressed by the code as a constant (an image table): never moved */

typedef struct native_case_range {
    uint32_t addr, len, flags;
} native_case_range;

#endif /* ROME2_NATIVE_CASES_H */
