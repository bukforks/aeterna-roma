/*
 * audio_bridge.h - DirectSound 8 for the 32-bit game's Wwise sink, on a 64-bit host.
 *
 * The guest is 32-bit code whose memory is identity-mapped in the low 4 GiB of the host process (guest
 * address A is host pointer (void *)(uintptr_t)A). A host COM interface pointer is 8 bytes and its vtable
 * holds 64-bit code, so the guest is given an object in guest memory instead, one dword: the address of
 * a guest vtable. Every vtable slot the guest calls is a host function that converts the 32-bit
 * arguments, calls the real interface and converts the results back.
 * See audio_bridge.c for which sink the game's Wwise picks, and why this one is bridged.
 *
 * In live_main.c (live.exe is built from that one source):
 *
 *     #define AUDIO_BRIDGE_LIVE
 *     #include "audio_bridge.c"         above g_shims; uses stop, galloc, gfree, import_addr, g_lock
 *
 *     static const shim g_shims[] = {
 *         ...
 *         AUDIO_BRIDGE_SHIMS            no comma after it
 *     };
 *
 * and CoCreateInstance hands the host object of a class com_wrap has no bridge for to audio_bridge_wrap.
 */
#ifndef ROME2_AUDIO_BRIDGE_H
#define ROME2_AUDIO_BRIDGE_H

#include <stdint.h>

struct lift_ctx;
/* A vtable slot: a[0] is this, a[1..] the dwords the guest pushed after it; the result goes to EAX. a[-1]
 * is the guest's return address. */
typedef uint32_t (*audio_bridge_fn)(struct lift_ctx *c, const uint32_t *a);

typedef struct audio_bridge_host {
    /* Guest heap. galloc returns a guest address, 0 when memory is exhausted. */
    uint32_t (*galloc)(uint32_t size, int zero);
    void (*gfree)(uint32_t p);
    /* The guest address the guest calls for slot of interface iface (named "<iface>#<slot>"), 0 when there is
     * none. Asked once per slot of every interface when the interface is first wrapped; two threads may ask at
     * once and must be given the same address. A slot without a row in audio_bridge_methods is asked for too. */
    uint32_t (*register_method)(const char *iface, uint32_t slot);
    /* Ends the run with a message: something the bridge cannot do faithfully. May return. */
    void (*stop)(const char *fmt, ...);
} audio_bridge_host_t;

/* Call once, before any other function; the struct is copied. Included into live_main.c the bridge calls it
 * itself, at the first call into it. */
void audio_bridge_init(const audio_bridge_host_t *host);

/* The guest object for a host interface pointer of interface iid (a GUID): IDirectSound8, IDirectSoundBuffer
 * or IDirectSoundBuffer8. Takes over one reference, which becomes the guest's. 0 when iid has no bridge, or
 * the bridge's table or guest memory is exhausted (the reference is then still the caller's). */
uint32_t audio_bridge_wrap(void *host_iface, const void *iid);
/* The host interface pointer behind a guest object, NULL when guest is not one. */
void *audio_bridge_host_object(uint32_t guest);

/* The slots that have a function: name of the interface, slot, stack dwords with this. */
typedef struct audio_bridge_method {
    const char *iface;
    uint32_t slot;
    uint32_t nargs;
    audio_bridge_fn fn;
} audio_bridge_method_t;
extern const audio_bridge_method_t audio_bridge_methods[];
extern const uint32_t audio_bridge_method_count;

/* What went through the bridge: evidence that the guest's sink renders, and of what. */
typedef struct audio_bridge_stats {
    uint64_t locks, unlocks;
    uint64_t bytes_written;   /* bytes Unlock copied into host buffers */
    uint64_t samples;         /* 16-bit samples among them (buffers whose format is 16 bits wide) */
    uint64_t nonzero_samples; /* of those, the ones that are not 0 */
    uint32_t peak;            /* largest |sample| */
    uint32_t buffers;         /* CreateSoundBuffer calls that succeeded */
    uint32_t live_objects;
    uint32_t lock_callers[8], n_lock_callers; /* distinct guest return addresses of Lock */
} audio_bridge_stats_t;
void audio_bridge_get_stats(audio_bridge_stats_t *out);

#endif /* ROME2_AUDIO_BRIDGE_H */
