/*
 * live_only.h - forced (/FI, build_live.LIVE_ONLY_CFLAGS) into every core object of the live build, the generated
 * C of lifted.dll, and into nothing else: not live_rt.c, live_main.c or port/native/, and not the trial tier's or
 * live_verify.py's builds, which test the same generated text with lift_leave as a function.
 *
 * lift_rt.h comes first (fast_inc's for a hot shard, which is first in its /I path; port/lifted_runtime/'s for the
 * others), so its prototype of lift_leave is read before the macro below.
 *
 * A lifted function leaves by returning to run() (live_main.c), which goes on at c->eip, instead of calling
 * lift_leave (live_rt.c), which jumps back to run()'s setjmp through live_jump. Every generated function leaves at
 * one place, "leave: lift_leave(c); goto dispatch;" (lifter.py), which becomes "return; goto dispatch;". The guest
 * state is the same either way: live_jump keeps the MXCSR and the x87 control and status words as the guest left
 * them, and so does a return. A caller of a lifted function other than run() (a native stand-in's hand-back in
 * port/native/live_native.c, test_native64.c's driver) therefore sees it return. Code outside the core objects
 * still leaves through lift_leave.
 */
#ifndef ROME2_LIVE_ONLY_H
#define ROME2_LIVE_ONLY_H

#include "lift_rt.h"

#define lift_leave(c) return

#endif
