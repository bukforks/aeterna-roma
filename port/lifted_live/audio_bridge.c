/*
 * audio_bridge.c - DirectSound 8 for the game's Wwise sink, a 32-bit guest on a 64-bit host (audio_bridge.h).
 *
 * Which sink the game's Wwise takes (empire.retail.dll, addresses are original VAs):
 *
 *   CAkSink::Create 0x1165c6c0 (called from 0x1162bd59) tries, by the flags it is given, which follow the
 *   "audio_sink_type" variable (registered at 0x10005310: "0 = detect, 1 = XAudio2, 2 = DirectSound", 0 by
 *   default):
 *     1. flag 4: CAkSinkDummy only (vtable 0x118f85d0); 0x1162c5b0 asks for it to replace a sink.
 *     2. type 0 or 1: CAkSinkXAudio2 (ctor 0x1166c3d0, Init 0x1166c4d0 at vtable slot 18), unless it
 *        returns other than 1 (AK_Success):
 *          CoCreateInstance(CLSID_XAudio2 2.7, IID_IXAudio2)       0x1166c503 (skipped when the platform
 *                                                                  settings at 0x12124af8 hand one in, +0x3c)
 *          IXAudio2::Initialize(0, XAUDIO2_DEFAULT_PROCESSOR)      0x1166c519
 *          GetModuleHandleExA("XAudio2_7.dll")                     0x1166c540
 *          IXAudio2::CreateMasteringVoice                          0x1166c586
 *          IXAudio2::RegisterForCallbacks(sink + 0x28)             0x1166c59f  engine callback, guest code
 *          IXAudio2::GetDeviceDetails(0)                           0x1166c5b7  when no channel mask is given
 *          IXAudio2::CreateSourceVoice(float32, callback sink+0x2c) 0x1166c76f  voice callback, guest code
 *          IXAudio2SourceVoice::SetVolume(1.0)                     0x1166c787
 *     3. type 0 or 2: CAkSinkDirectSound (ctor 0x1166b830, vtable 0x118f8f3c, Init 0x1166bd50).
 *     4. neither: NULL, and the caller (0x1162bd64) has no sink.
 *   WASAPI is not one of them: the image holds no IID_IAudioClient or IID_IAudioRenderClient.
 *   CLSID_MMDeviceEnumerator is created once, at 0x116367c4 in the sound engine's start-up 0x116366f0, for
 *   device-change notification (an IMMNotificationClient of the guest's, vtable 0x118f6b44); its failure is
 *   skipped (0x116367cc). The runner still refuses that class.
 *
 * Why DirectSound. XAudio2 2.7 calls back into guest code (the engine and voice callbacks above) on
 * XAudio2's own thread, which is not a guest thread; and the 64-bit XAudio2_7.dll exists only where the
 * legacy DirectX runtime is installed. DirectSound 8 ships with every Windows, and its sink is polled: the
 * guest calls GetCurrentPosition, Lock and Unlock from its own threads and is never called back. The runner
 * keeps refusing XAudio2 (REGDB_E_CLASSNOTREG makes Init return 2 at 0x1166c557), so detection goes on to
 * DirectSound, as it does on a machine without XAudio2.
 *
 * What the DirectSound sink calls, and so what is bridged (every other slot has no row, and calling it
 * stops the run with its name):
 *
 *   CoCreateInstance(CLSID_DirectSound8, IID_IDirectSound8) -> 0x121253e0     0x1166bd78
 *   IDirectSound8   Initialize(NULL)                                         0x1166bd90
 *                   SetCooperativeLevel(platform settings +0x00, DSSCL_PRIORITY) 0x1166bdab
 *                   CreateSoundBuffer(primary: DSBCAPS_PRIMARYBUFFER)        0x1166be07
 *                   GetSpeakerConfig                                         0x1166be54  when no channel mask
 *                   CreateSoundBuffer(secondary, 16-bit PCM from 0x1166c200) 0x1166b991
 *                   Release                                                  0x1166c3a7
 *   IDirectSoundBuffer (primary, sink +0x28)  Stop 0x1166bed5, SetFormat 0x1166bf1e, Play(looping) 0x1166bf32
 *   IDirectSoundBuffer (secondary)  QueryInterface(IID_IDirectSoundBuffer8) 0x1166b9ab, Release 0x1166ba02
 *   IDirectSoundBuffer8 (sink +0x2c)  Lock 0x1166b9cd 0x1166bd17 0x1166c1ae, Unlock 0x1166b9f5 0x1166c2eb
 *                   0x1166c1f2, GetCurrentPosition 0x1166c006, Play 0x1166c319, Stop 0x1166c387,
 *                   Release 0x1166c390 0x1166ba17
 *   IUnknown's three slots have a row on every interface: the IDirectSound8 also goes to whoever calls the
 *   sink's slot 17 (0x1166bd30).
 *
 * Focus. The secondary buffer's flags are DSBCAPS_GETCURRENTPOSITION2, and DSBCAPS_GLOBALFOCUS when the
 * byte at 0x12124b30 is set (0x1166b8ed-0x1166b903). That byte is +0x38 of the 64-byte platform settings at
 * 0x12124af8 (copied in at 0x11608ebf), which 0x11636620 sets to 1 (0x1163668e); the recorded runs ask for
 * 0x00018000. CreateSoundBuffer passes the flags on as they are, so the host's buffer has
 * DSBCAPS_GLOBALFOCUS exactly when the game asks for it, and then goes on playing while the window does not
 * have the focus, as the original's DirectSound sink does with the same flags (test_audio_bridge.c checks
 * both cases).
 *
 * Structures. DSBUFFERDESC holds a pointer, so it is 36 bytes for the guest and 40 for the host and is
 * converted. WAVEFORMATEX(TENSIBLE) is byte-packed and holds none, and the DWORDs of GetCurrentPosition and
 * GetSpeakerConfig are DWORDs on both: the host reads and writes those in guest memory directly.
 *
 * Lock hands out pointers into the host's buffer, which lies above 4 GiB, so the guest is given a block of
 * guest memory holding a copy of the locked bytes, and Unlock copies what the guest wrote back to the host's
 * pointers before unlocking them. Unlock also counts the 16-bit samples that pass, which is how a run shows
 * that the sink renders something other than silence.
 */
#ifndef COBJMACROS
#define COBJMACROS
#endif
#ifndef CINTERFACE
#define CINTERFACE
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <mmsystem.h>
#include <dsound.h>

#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "audio_bridge.h"

#pragma comment(lib, "dxguid.lib") /* IID_IDirectSound8, IID_IDirectSoundBuffer(8) */
#pragma comment(lib, "uuid.lib")   /* IID_IUnknown */

#ifdef AUDIO_BRIDGE_LIVE
static void ab_live_init(void);
#define AB_ENSURE() ab_live_init()
#else
#define AB_ENSURE() ((void)0)
#endif

/* ---- 1. interfaces ---------------------------------------------------------------------------- */

/* The slots that have a function: (interface, slot, method, stack dwords with this). */
#define AB_METHODS(M) \
    M(IDirectSound8, 0, QueryInterface, 3) \
    M(IDirectSound8, 1, AddRef, 1) \
    M(IDirectSound8, 2, Release, 1) \
    M(IDirectSound8, 3, CreateSoundBuffer, 4) \
    M(IDirectSound8, 6, SetCooperativeLevel, 3) \
    M(IDirectSound8, 8, GetSpeakerConfig, 2) \
    M(IDirectSound8, 10, Initialize, 2) \
    M(IDirectSoundBuffer, 0, QueryInterface, 3) \
    M(IDirectSoundBuffer, 1, AddRef, 1) \
    M(IDirectSoundBuffer, 2, Release, 1) \
    M(IDirectSoundBuffer, 12, Play, 4) \
    M(IDirectSoundBuffer, 14, SetFormat, 2) \
    M(IDirectSoundBuffer, 18, Stop, 1) \
    M(IDirectSoundBuffer8, 0, QueryInterface, 3) \
    M(IDirectSoundBuffer8, 1, AddRef, 1) \
    M(IDirectSoundBuffer8, 2, Release, 1) \
    M(IDirectSoundBuffer8, 4, GetCurrentPosition, 3) \
    M(IDirectSoundBuffer8, 11, Lock, 8) \
    M(IDirectSoundBuffer8, 12, Play, 4) \
    M(IDirectSoundBuffer8, 18, Stop, 1) \
    M(IDirectSoundBuffer8, 19, Unlock, 5)

/* The slot numbers are the SDK's (dsound.h). */
#define AB_SLOT_CHECK(I, slot, N, nargs) _Static_assert(offsetof(struct I##Vtbl, N) == (slot) * sizeof(void *), #I "::" #N);
AB_METHODS(AB_SLOT_CHECK)
_Static_assert(offsetof(struct IDirectSound8Vtbl, VerifyCertification) == 11u * sizeof(void *), "IDirectSound8 slots");
_Static_assert(offsetof(struct IDirectSoundBufferVtbl, Restore) == 20u * sizeof(void *), "IDirectSoundBuffer slots");
_Static_assert(offsetof(struct IDirectSoundBuffer8Vtbl, GetObjectInPath) == 23u * sizeof(void *), "IDirectSoundBuffer8 slots");

enum { AB_DS8, AB_DSB, AB_DSB8, AB_KINDS };
static const struct {
    const char *name;
    uint32_t n_slots;
    const IID *iid;
} ab_kind[AB_KINDS] = {
    {"IDirectSound8", 12u, &IID_IDirectSound8},
    {"IDirectSoundBuffer", 21u, &IID_IDirectSoundBuffer},
    {"IDirectSoundBuffer8", 24u, &IID_IDirectSoundBuffer8},
};

/* DSBUFFERDESC as the 32-bit guest lays it out (dsound.h, DIRECTSOUND_VERSION 0x0900); DSBUFFERDESC1 is its
 * first 20 bytes. */
typedef struct g32_DSBUFFERDESC {
    uint32_t dwSize, dwFlags, dwBufferBytes, dwReserved;
    uint32_t lpwfxFormat;
    GUID guid3DAlgorithm;
} g32_DSBUFFERDESC;
_Static_assert(sizeof(g32_DSBUFFERDESC) == 36u, "DSBUFFERDESC, x86");
_Static_assert(offsetof(g32_DSBUFFERDESC, guid3DAlgorithm) == 20u, "DSBUFFERDESC1, x86");
#ifdef _M_IX86 /* scripts/lift/check_audio_bridge.py compiles this file for x86 too: the SDK's own 32-bit layout */
_Static_assert(sizeof(DSBUFFERDESC) == sizeof(g32_DSBUFFERDESC), "DSBUFFERDESC, x86 SDK");
_Static_assert(sizeof(DSBUFFERDESC1) == offsetof(g32_DSBUFFERDESC, guid3DAlgorithm), "DSBUFFERDESC1, x86 SDK");
_Static_assert(offsetof(DSBUFFERDESC, dwFlags) == offsetof(g32_DSBUFFERDESC, dwFlags), "DSBUFFERDESC.dwFlags, x86");
_Static_assert(offsetof(DSBUFFERDESC, dwBufferBytes) == offsetof(g32_DSBUFFERDESC, dwBufferBytes), "dwBufferBytes, x86");
_Static_assert(offsetof(DSBUFFERDESC, dwReserved) == offsetof(g32_DSBUFFERDESC, dwReserved), "dwReserved, x86");
_Static_assert(offsetof(DSBUFFERDESC, lpwfxFormat) == offsetof(g32_DSBUFFERDESC, lpwfxFormat), "lpwfxFormat, x86");
_Static_assert(offsetof(DSBUFFERDESC, guid3DAlgorithm) == offsetof(g32_DSBUFFERDESC, guid3DAlgorithm), "guid3DAlgorithm, x86");
#endif
_Static_assert(sizeof(WAVEFORMATEX) == 18u, "WAVEFORMATEX is byte-packed on both");
_Static_assert(sizeof(DWORD) == 4u && sizeof(LONG) == 4u, "DWORD");

/* ---- 2. guest objects ------------------------------------------------------------------------- */

#define AB_GP(x) ((void *)(uintptr_t)(uint32_t)(x))      /* guest address -> host pointer */
#define AB_P(x) ((x) != 0u ? AB_GP(x) : NULL)            /* a guest pointer argument, NULL stays NULL */
#define AB_HND(x) ((HWND)(intptr_t)(int32_t)(x))         /* a window handle: 32 significant bits, sign-extended */
#define AB_CALLER(a) ((a)[-1])                           /* the guest's return address */
#define AB_MAX_OBJECTS 64u
#define AB_MAX_LOCKS 4u

static void ab_wr32(uint32_t p, uint32_t v) { memcpy(AB_GP(p), &v, 4u); }

typedef struct ab_lockrec {
    uint32_t guest;  /* the guest's copy of the locked bytes, 0: free */
    DWORD n1, n2;
    void *h1, *h2;   /* the host's locked pointers */
} ab_lockrec;

/* A guest object is one dword of guest memory, the address of the guest vtable of its interface. It holds
 * the references the guest took through it; when the last is released it goes. */
typedef struct ab_object {
    IUnknown *host;  /* NULL: free entry */
    uint32_t guest, refs, kind;
    uint16_t bits;   /* sample width of the buffer's format, 0 when it has none (primary) */
    ab_lockrec locks[AB_MAX_LOCKS];
} ab_object;

static audio_bridge_host_t ab_host;
static CRITICAL_SECTION ab_lock;
static ab_object ab_obj[AB_MAX_OBJECTS];
static volatile LONG ab_vtbl[AB_KINDS]; /* guest vtables, 0: not made yet */
static audio_bridge_stats_t ab_stats;
static int ab_said_sound;

static void ab_note(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    fputs("audio: ", stdout);
    vprintf(fmt, ap);
    fputc('\n', stdout);
    fflush(stdout);
    va_end(ap);
}

void audio_bridge_init(const audio_bridge_host_t *host) {
    ab_host = *host;
    InitializeCriticalSection(&ab_lock);
}

static uint32_t ab_vtable(uint32_t kind) {
    uint32_t v = (uint32_t)ab_vtbl[kind], k;
    if (v != 0u) {
        return v;
    }
    v = ab_host.galloc(4u * ab_kind[kind].n_slots, 0);
    if (v == 0u) {
        return 0u;
    }
    for (k = 0u; k < ab_kind[kind].n_slots; ++k) {
        uint32_t slot = ab_host.register_method(ab_kind[kind].name, k);
        if (slot == 0u) {
            ab_host.stop("audio bridge: no guest address for %s#%u", ab_kind[kind].name, k);
            ab_host.gfree(v);
            return 0u;
        }
        ab_wr32(v + 4u * k, slot);
    }
    if (InterlockedCompareExchange(&ab_vtbl[kind], (LONG)v, 0) != 0) {
        ab_host.gfree(v);
        v = (uint32_t)ab_vtbl[kind];
    }
    return v;
}

/* Takes over one reference to host. 0 when there is no room, and the reference is still the caller's. */
static uint32_t ab_wrap_kind(IUnknown *host, uint32_t kind, uint16_t bits) {
    uint32_t vt = ab_vtable(kind), i, slot = AB_MAX_OBJECTS, guest = 0u;
    if (vt == 0u) {
        return 0u;
    }
    EnterCriticalSection(&ab_lock);
    for (i = 0u; i < AB_MAX_OBJECTS; ++i) {
        if (ab_obj[i].host == host && ab_obj[i].kind == kind) {
            ++ab_obj[i].refs;
            guest = ab_obj[i].guest;
            break;
        }
        if (ab_obj[i].host == NULL && slot == AB_MAX_OBJECTS) {
            slot = i;
        }
    }
    if (guest == 0u && slot < AB_MAX_OBJECTS && (guest = ab_host.galloc(4u, 0)) != 0u) {
        ab_wr32(guest, vt);
        memset(&ab_obj[slot], 0, sizeof ab_obj[slot]);
        ab_obj[slot].host = host;
        ab_obj[slot].guest = guest;
        ab_obj[slot].refs = 1u;
        ab_obj[slot].kind = kind;
        ab_obj[slot].bits = bits;
        ++ab_stats.live_objects;
    }
    LeaveCriticalSection(&ab_lock);
    if (guest == 0u && slot == AB_MAX_OBJECTS) {
        ab_host.stop("audio bridge: more than %u DirectSound objects at once", AB_MAX_OBJECTS);
    }
    return guest;
}

static uint32_t ab_kind_of(const IID *iid) {
    uint32_t k;
    for (k = 0u; k < AB_KINDS; ++k) {
        if (IsEqualGUID(iid, ab_kind[k].iid)) {
            return k;
        }
    }
    return AB_KINDS;
}

uint32_t audio_bridge_wrap(void *host_iface, const void *iid) {
    uint32_t kind;
    AB_ENSURE();
    kind = ab_kind_of((const IID *)iid);
    return host_iface != NULL && kind < AB_KINDS ? ab_wrap_kind((IUnknown *)host_iface, kind, 0u) : 0u;
}

static ab_object *ab_find(uint32_t guest) {
    uint32_t i;
    ab_object *o = NULL;
    EnterCriticalSection(&ab_lock);
    for (i = 0u; i < AB_MAX_OBJECTS && o == NULL; ++i) {
        if (ab_obj[i].host != NULL && ab_obj[i].guest == guest && guest != 0u) {
            o = &ab_obj[i];
        }
    }
    LeaveCriticalSection(&ab_lock);
    return o;
}

void *audio_bridge_host_object(uint32_t guest) {
    ab_object *o;
    AB_ENSURE();
    o = ab_find(guest);
    return o != NULL ? (void *)o->host : NULL;
}

void audio_bridge_get_stats(audio_bridge_stats_t *out) {
    AB_ENSURE();
    EnterCriticalSection(&ab_lock);
    *out = ab_stats;
    LeaveCriticalSection(&ab_lock);
}

/* this (a[0]) of a slot of the interface kinds in mask. */
static ab_object *ab_this(const uint32_t *a, uint32_t mask, const char *method) {
    ab_object *o = ab_find(a[0]);
    if (o == NULL || ((1u << o->kind) & mask) == 0u) {
        ab_host.stop("%s: %08x is not a bridged DirectSound object of this interface (called from %08x)", method, a[0],
                     AB_CALLER(a));
        return NULL;
    }
    return o;
}
#define AB_ANY ((1u << AB_DS8) | (1u << AB_DSB) | (1u << AB_DSB8))
#define AB_BUF ((1u << AB_DSB) | (1u << AB_DSB8))

static void ab_guid_text(const GUID *g, char out[40]) {
    snprintf(out, 40, "{%08lx-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x}", (unsigned long)g->Data1, g->Data2, g->Data3,
             g->Data4[0], g->Data4[1], g->Data4[2], g->Data4[3], g->Data4[4], g->Data4[5], g->Data4[6], g->Data4[7]);
}

static void ab_format_text(const WAVEFORMATEX *f, char *out, size_t n) {
    if (f == NULL) {
        snprintf(out, n, "no format");
    } else {
        snprintf(out, n, "format %04x, %u channels, %lu Hz, %u bits, block %u", f->wFormatTag, f->nChannels,
                 (unsigned long)f->nSamplesPerSec, f->wBitsPerSample, f->nBlockAlign);
    }
}

/* ---- 3. IUnknown ------------------------------------------------------------------------------ */

static uint32_t ab_m_QueryInterface(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_ANY, "QueryInterface");
    void *out = NULL;
    uint32_t kind, guest;
    HRESULT hr;
    char iid[40];
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    if (a[1] == 0u || a[2] == 0u) { /* the guest never does (0x1166b9a2); the host would read through NULL */
        ab_host.stop("%s::QueryInterface with a NULL pointer (called from %08x)", ab_kind[o->kind].name, AB_CALLER(a));
        return (uint32_t)E_POINTER;
    }
    ab_wr32(a[2], 0u);
    hr = IUnknown_QueryInterface(o->host, (REFIID)AB_GP(a[1]), &out);
    if (FAILED(hr)) {
        return (uint32_t)hr;
    }
    kind = IsEqualGUID((const IID *)AB_GP(a[1]), &IID_IUnknown) ? o->kind : ab_kind_of((const IID *)AB_GP(a[1]));
    guest = kind < AB_KINDS ? ab_wrap_kind((IUnknown *)out, kind, o->bits) : 0u;
    if (guest == 0u) {
        IUnknown_Release((IUnknown *)out);
        ab_guid_text((const GUID *)AB_GP(a[1]), iid);
        ab_host.stop("QueryInterface(%s) on %s succeeded on the host: this interface needs a bridge", iid,
                     ab_kind[o->kind].name);
        return (uint32_t)E_NOINTERFACE;
    }
    ab_wr32(a[2], guest);
    return (uint32_t)hr;
}

static uint32_t ab_m_AddRef(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_ANY, "AddRef");
    ULONG r;
    (void)c;
    if (o == NULL) {
        return 0u;
    }
    r = IUnknown_AddRef(o->host);
    EnterCriticalSection(&ab_lock);
    ++o->refs;
    LeaveCriticalSection(&ab_lock);
    return r;
}

static uint32_t ab_m_Release(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_ANY, "Release");
    uint32_t gone = 0u, stale[AB_MAX_LOCKS], n_stale = 0u, i;
    ULONG r;
    (void)c;
    if (o == NULL) {
        return 0u;
    }
    r = IUnknown_Release(o->host);
    EnterCriticalSection(&ab_lock);
    if (--o->refs == 0u) {
        gone = o->guest;
        for (i = 0u; i < AB_MAX_LOCKS; ++i) {
            if (o->locks[i].guest != 0u) {
                stale[n_stale++] = o->locks[i].guest;
            }
        }
        memset(o, 0, sizeof *o);
        --ab_stats.live_objects;
    }
    LeaveCriticalSection(&ab_lock);
    for (i = 0u; i < n_stale; ++i) {
        ab_host.gfree(stale[i]);
    }
    if (gone != 0u) {
        ab_host.gfree(gone);
    }
    return r;
}

/* ---- 4. IDirectSound8 ------------------------------------------------------------------------- */

static uint32_t ab_m_CreateSoundBuffer(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, 1u << AB_DS8, "IDirectSound8::CreateSoundBuffer");
    const g32_DSBUFFERDESC *g;
    DSBUFFERDESC d;
    IDirectSoundBuffer *buf = NULL;
    uint32_t guest;
    HRESULT hr;
    char fmt[128];
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    /* The guest passes a description, an out pointer and no aggregation (0x1166bdbe, 0x1166b979); the host
     * cannot take a guest object as pUnkOuter. */
    if (a[1] == 0u || a[2] == 0u || a[3] != 0u) {
        ab_host.stop("IDirectSound8::CreateSoundBuffer(%08x, %08x, %08x) is not bridged (called from %08x)", a[1], a[2],
                     a[3], AB_CALLER(a));
        return (uint32_t)DSERR_INVALIDPARAM;
    }
    g = (const g32_DSBUFFERDESC *)AB_GP(a[1]);
    memset(&d, 0, sizeof d);
    if (g->dwSize == sizeof(g32_DSBUFFERDESC)) {
        d.dwSize = sizeof(DSBUFFERDESC);
        d.guid3DAlgorithm = g->guid3DAlgorithm;
    } else if (g->dwSize == offsetof(g32_DSBUFFERDESC, guid3DAlgorithm)) {
        d.dwSize = sizeof(DSBUFFERDESC1); /* its fields are the first of DSBUFFERDESC's, at the same offsets */
    } else {
        ab_host.stop("IDirectSound8::CreateSoundBuffer: DSBUFFERDESC of %u bytes (called from %08x)", g->dwSize, AB_CALLER(a));
        return (uint32_t)DSERR_INVALIDPARAM;
    }
    d.dwFlags = g->dwFlags;
    d.dwBufferBytes = g->dwBufferBytes;
    d.dwReserved = g->dwReserved;
    d.lpwfxFormat = (LPWAVEFORMATEX)AB_P(g->lpwfxFormat);
    ab_wr32(a[2], 0u);
    hr = IDirectSound8_CreateSoundBuffer((IDirectSound8 *)o->host, &d, &buf, NULL);
    ab_format_text(d.lpwfxFormat, fmt, sizeof fmt);
    if (FAILED(hr)) {
        ab_note("IDirectSound8::CreateSoundBuffer(flags %08lx, %lu bytes, %s) failed: %08lx (called from %08x)",
                (unsigned long)d.dwFlags, (unsigned long)d.dwBufferBytes, fmt, (unsigned long)hr, AB_CALLER(a));
        return (uint32_t)hr;
    }
    guest = ab_wrap_kind((IUnknown *)buf, AB_DSB, d.lpwfxFormat != NULL ? d.lpwfxFormat->wBitsPerSample : 0u);
    if (guest == 0u) {
        IDirectSoundBuffer_Release(buf);
        return (uint32_t)DSERR_OUTOFMEMORY;
    }
    ab_wr32(a[2], guest);
    EnterCriticalSection(&ab_lock);
    ++ab_stats.buffers;
    LeaveCriticalSection(&ab_lock);
    ab_note("IDirectSound8::CreateSoundBuffer(flags %08lx, %lu bytes, %s) = %08lx -> %08x (called from %08x)",
            (unsigned long)d.dwFlags, (unsigned long)d.dwBufferBytes, fmt, (unsigned long)hr, guest, AB_CALLER(a));
    return (uint32_t)hr;
}

static uint32_t ab_m_SetCooperativeLevel(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, 1u << AB_DS8, "IDirectSound8::SetCooperativeLevel");
    HRESULT hr;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    hr = IDirectSound8_SetCooperativeLevel((IDirectSound8 *)o->host, AB_HND(a[1]), a[2]);
    ab_note("IDirectSound8::SetCooperativeLevel(window %08x, %u) = %08lx (called from %08x)", a[1], a[2],
            (unsigned long)hr, AB_CALLER(a));
    return (uint32_t)hr;
}

static uint32_t ab_m_GetSpeakerConfig(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, 1u << AB_DS8, "IDirectSound8::GetSpeakerConfig");
    HRESULT hr;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    hr = IDirectSound8_GetSpeakerConfig((IDirectSound8 *)o->host, (LPDWORD)AB_P(a[1]));
    ab_note("IDirectSound8::GetSpeakerConfig = %08lx, %08x (called from %08x)", (unsigned long)hr,
            SUCCEEDED(hr) && a[1] != 0u ? *(const uint32_t *)AB_GP(a[1]) : 0u, AB_CALLER(a));
    return (uint32_t)hr;
}

static uint32_t ab_m_Initialize(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, 1u << AB_DS8, "IDirectSound8::Initialize");
    HRESULT hr;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    hr = IDirectSound8_Initialize((IDirectSound8 *)o->host, (LPCGUID)AB_P(a[1]));
    ab_note("IDirectSound8::Initialize(%s) = %08lx (called from %08x)", a[1] != 0u ? "device" : "default device",
            (unsigned long)hr, AB_CALLER(a));
    return (uint32_t)hr;
}

/* ---- 5. IDirectSoundBuffer, IDirectSoundBuffer8 ------------------------------------------------ */

#define AB_BUFFER(o) ((IDirectSoundBuffer *)(o)->host) /* IDirectSoundBuffer8 begins with IDirectSoundBuffer's slots */

static uint32_t ab_m_GetCurrentPosition(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::GetCurrentPosition");
    (void)c;
    return o != NULL ? (uint32_t)IDirectSoundBuffer_GetCurrentPosition(AB_BUFFER(o), (LPDWORD)AB_P(a[1]), (LPDWORD)AB_P(a[2]))
                     : (uint32_t)E_FAIL;
}

static uint32_t ab_m_Play(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::Play");
    HRESULT hr;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    hr = IDirectSoundBuffer_Play(AB_BUFFER(o), a[1], a[2], a[3]);
    ab_note("%s::Play(%u, %u, %u) = %08lx on %08x (called from %08x)", ab_kind[o->kind].name, a[1], a[2], a[3],
            (unsigned long)hr, a[0], AB_CALLER(a));
    return (uint32_t)hr;
}

static uint32_t ab_m_SetFormat(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::SetFormat");
    HRESULT hr;
    char fmt[128];
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    hr = IDirectSoundBuffer_SetFormat(AB_BUFFER(o), (LPCWAVEFORMATEX)AB_P(a[1]));
    ab_format_text((const WAVEFORMATEX *)AB_P(a[1]), fmt, sizeof fmt);
    ab_note("IDirectSoundBuffer::SetFormat(%s) = %08lx (called from %08x)", fmt, (unsigned long)hr, AB_CALLER(a));
    return (uint32_t)hr;
}

static uint32_t ab_m_Stop(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::Stop");
    (void)c;
    return o != NULL ? (uint32_t)IDirectSoundBuffer_Stop(AB_BUFFER(o)) : (uint32_t)E_FAIL;
}

static uint32_t ab_m_Lock(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::Lock");
    void *h1 = NULL, *h2 = NULL;
    DWORD n1 = 0u, n2 = 0u;
    uint32_t stage, i, k;
    HRESULT hr;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    if (a[3] == 0u || a[4] == 0u) { /* the guest always asks for the first part (0x1166b9c3, 0x1166bd0c, 0x1166c1aa) */
        ab_host.stop("IDirectSoundBuffer::Lock without ppvAudioPtr1 or pdwAudioBytes1 (called from %08x)", AB_CALLER(a));
        return (uint32_t)DSERR_INVALIDPARAM;
    }
    hr = IDirectSoundBuffer_Lock(AB_BUFFER(o), a[1], a[2], &h1, &n1, a[5] != 0u ? &h2 : NULL, a[6] != 0u ? &n2 : NULL, a[7]);
    if (FAILED(hr)) {
        return (uint32_t)hr;
    }
    if (h1 == NULL) {
        n1 = 0u;
    }
    if (h2 == NULL) {
        n2 = 0u;
    }
    stage = ab_host.galloc(n1 + n2 != 0u ? n1 + n2 : 1u, 0);
    if (stage == 0u) {
        IDirectSoundBuffer_Unlock(AB_BUFFER(o), h1, 0u, h2, 0u);
        ab_host.stop("IDirectSoundBuffer::Lock: no guest memory for %lu bytes", (unsigned long)(n1 + n2));
        return (uint32_t)DSERR_OUTOFMEMORY;
    }
    memcpy(AB_GP(stage), h1, n1);
    if (n2 != 0u) {
        memcpy(AB_GP(stage + n1), h2, n2);
    }
    EnterCriticalSection(&ab_lock);
    for (i = 0u; i < AB_MAX_LOCKS && o->locks[i].guest != 0u; ++i) {
    }
    if (i < AB_MAX_LOCKS) {
        o->locks[i].guest = stage;
        o->locks[i].n1 = n1;
        o->locks[i].n2 = n2;
        o->locks[i].h1 = h1;
        o->locks[i].h2 = h2;
        ++ab_stats.locks;
        for (k = 0u; k < ab_stats.n_lock_callers && ab_stats.lock_callers[k] != AB_CALLER(a); ++k) {
        }
        if (k == ab_stats.n_lock_callers && k < sizeof ab_stats.lock_callers / sizeof ab_stats.lock_callers[0]) {
            ab_stats.lock_callers[ab_stats.n_lock_callers++] = AB_CALLER(a);
        }
    }
    LeaveCriticalSection(&ab_lock);
    if (i == AB_MAX_LOCKS) {
        IDirectSoundBuffer_Unlock(AB_BUFFER(o), h1, 0u, h2, 0u);
        ab_host.gfree(stage);
        ab_host.stop("IDirectSoundBuffer::Lock: more than %u regions locked at once", AB_MAX_LOCKS);
        return (uint32_t)DSERR_GENERIC;
    }
    ab_wr32(a[3], stage);
    ab_wr32(a[4], n1);
    if (a[5] != 0u) {
        ab_wr32(a[5], h2 != NULL ? stage + n1 : 0u);
    }
    if (a[6] != 0u) {
        ab_wr32(a[6], n2);
    }
    return (uint32_t)hr;
}

static void ab_count16(const uint8_t *p, uint32_t n, uint64_t *samples, uint64_t *nonzero, uint32_t *peak) {
    uint32_t i;
    for (i = 0u; i + 1u < n; i += 2u) {
        int16_t s;
        memcpy(&s, p + i, 2u);
        ++*samples;
        if (s != 0) {
            uint32_t m = (uint32_t)(s < 0 ? -(int32_t)s : s);
            ++*nonzero;
            if (m > *peak) {
                *peak = m;
            }
        }
    }
}

static uint32_t ab_m_Unlock(struct lift_ctx *c, const uint32_t *a) {
    ab_object *o = ab_this(a, AB_BUF, "IDirectSoundBuffer::Unlock");
    ab_lockrec r = {0u, 0u, 0u, NULL, NULL};
    uint32_t i, w1, w2, peak = 0u;
    uint64_t samples = 0u, nonzero = 0u;
    HRESULT hr;
    int first_sound = 0;
    (void)c;
    if (o == NULL) {
        return (uint32_t)E_FAIL;
    }
    EnterCriticalSection(&ab_lock);
    for (i = 0u; i < AB_MAX_LOCKS && (a[1] == 0u || o->locks[i].guest != a[1]); ++i) {
    }
    if (i < AB_MAX_LOCKS) {
        r = o->locks[i];
        memset(&o->locks[i], 0, sizeof o->locks[i]);
    }
    LeaveCriticalSection(&ab_lock);
    if (i == AB_MAX_LOCKS) {
        ab_host.stop("IDirectSoundBuffer::Unlock(%08x): not a region the bridge locked (called from %08x)", a[1], AB_CALLER(a));
        return (uint32_t)DSERR_INVALIDPARAM;
    }
    /* The second pointer is the one Lock gave, or none. */
    if (a[3] != 0u && (r.h2 == NULL || a[3] != r.guest + r.n1)) {
        ab_host.stop("IDirectSoundBuffer::Unlock: second pointer %08x is not the one Lock gave (called from %08x)", a[3],
                     AB_CALLER(a));
        return (uint32_t)DSERR_INVALIDPARAM;
    }
    w1 = a[2] < r.n1 ? a[2] : r.n1;
    w2 = a[3] != 0u ? (a[4] < r.n2 ? a[4] : r.n2) : 0u;
    memcpy(r.h1, AB_GP(r.guest), w1);
    if (w2 != 0u) {
        memcpy(r.h2, AB_GP(r.guest + r.n1), w2);
    }
    hr = IDirectSoundBuffer_Unlock(AB_BUFFER(o), r.h1, a[2], a[3] != 0u ? r.h2 : NULL, a[4]);
    if (o->bits == 16u) {
        ab_count16((const uint8_t *)AB_GP(r.guest), w1, &samples, &nonzero, &peak);
        ab_count16((const uint8_t *)AB_GP(r.guest + r.n1), w2, &samples, &nonzero, &peak);
    }
    ab_host.gfree(r.guest);
    EnterCriticalSection(&ab_lock);
    ++ab_stats.unlocks;
    ab_stats.bytes_written += (uint64_t)w1 + w2;
    ab_stats.samples += samples;
    ab_stats.nonzero_samples += nonzero;
    if (peak > ab_stats.peak) {
        ab_stats.peak = peak;
    }
    if (nonzero != 0u && !ab_said_sound) {
        ab_said_sound = first_sound = 1;
    }
    LeaveCriticalSection(&ab_lock);
    if (first_sound) {
        ab_note("first Unlock with sound: %u bytes, %llu of %llu samples non-zero, peak %u (called from %08x)", w1 + w2,
                (unsigned long long)nonzero, (unsigned long long)samples, peak, AB_CALLER(a));
    }
    return (uint32_t)hr;
}

/* ---- 6. the method table ---------------------------------------------------------------------- */

#define AB_ENTRY(I, slot, N, nargs) {#I, slot, nargs, ab_m_##N},
const audio_bridge_method_t audio_bridge_methods[] = {AB_METHODS(AB_ENTRY)};
const uint32_t audio_bridge_method_count = sizeof audio_bridge_methods / sizeof audio_bridge_methods[0];

/* ---- 7. inside live_main.c -------------------------------------------------------------------- */
#ifdef AUDIO_BRIDGE_LIVE

/* The address of a vtable slot is the address of its import record; the function and the argument count
 * come from the row of AUDIO_BRIDGE_SHIMS with the same name, and a slot without a row stops the run when it
 * is called. g_lock guards the runner's import table, and a free shim does not hold it. */
static uint32_t ab_live_register(const char *iface, uint32_t slot) {
    char name[96];
    uint32_t va;
    snprintf(name, sizeof name, "%s#%u", iface, slot);
    EnterCriticalSection(&g_lock);
    va = import_addr("com", name, 0u);
    LeaveCriticalSection(&g_lock);
    return va;
}

static void ab_live_report(void) {
    audio_bridge_stats_t s;
    uint32_t i;
    audio_bridge_get_stats(&s);
    if (s.buffers == 0u && s.live_objects == 0u) {
        return;
    }
    printf("audio: DirectSound: %u buffers created, %u objects alive; Lock %llu, Unlock %llu; %llu bytes written, "
           "%llu of %llu 16-bit samples non-zero, peak %u; Lock called from",
           s.buffers, s.live_objects, (unsigned long long)s.locks, (unsigned long long)s.unlocks,
           (unsigned long long)s.bytes_written, (unsigned long long)s.nonzero_samples, (unsigned long long)s.samples, s.peak);
    for (i = 0u; i < s.n_lock_callers; ++i) {
        printf(" %08x", s.lock_callers[i]);
    }
    printf("\n");
    fflush(stdout);
}

static BOOL CALLBACK ab_live_once(PINIT_ONCE once, PVOID param, PVOID *context) {
    static const audio_bridge_host_t host = {galloc, gfree, ab_live_register, stop};
    (void)once;
    (void)param;
    (void)context;
    audio_bridge_init(&host);
    atexit(ab_live_report);
    return TRUE;
}

static void ab_live_init(void) {
    static INIT_ONCE once = INIT_ONCE_STATIC_INIT;
    InitOnceExecuteOnce(&once, ab_live_once, NULL, NULL);
}

/* The rows are free: the bridge has its own lock, and the guest's audio thread calls Lock and Unlock. */
#define AB_ROW(I, slot, N, nargs) {"com", #I "#" #slot, nargs, ab_m_##N, SH_FREE},
#define AUDIO_BRIDGE_SHIMS AB_METHODS(AB_ROW)

#endif /* AUDIO_BRIDGE_LIVE */
