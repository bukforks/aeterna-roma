/*
 * test_audio_bridge.c - the DirectSound bridge against the host's real DirectSound 8, without the game.
 *
 * The test plays the 32-bit guest. Its guest memory is a block of the host's low 4 GiB used at its own
 * address. It calls a slot the way guest code does: read the vtable dword of the guest object, read the
 * slot, and enter the bridge function registered for that address with the dwords a 32-bit caller pushes
 * (a return address first). DSBUFFERDESC is written in its 32-bit layout as raw dwords. The calls are the
 * ones the game's DirectSound sink makes, in its order (audio_bridge.c lists them); then the test checks
 * that the bytes the guest wrote reached the host's buffer, that the bridge counted them, the cases that
 * must stop the run, and that every object and block is gone at the end. The samples it writes are -1, 0
 * and +1, which cannot be heard. On a machine without DirectSound or without an audio output device it says
 * NOT CHECKED and exits 0.
 *
 * scripts/lift/check_audio_bridge.py (the gate's audio step) builds it twice and runs both: linked with
 * audio_bridge.c, through audio_bridge_host_t; and with TEST_LIVE, standing in for live_main.c (its shim
 * row type, import_addr, g_lock, galloc, gfree and stop) and including audio_bridge.c the way live_main.c
 * does, so every bridge function is reached through its row of AUDIO_BRIDGE_SHIMS.
 */
#define COBJMACROS
#define CINTERFACE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>
#include <dsound.h>

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "audio_bridge.h"

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "user32.lib")

static uint32_t g_checks;
static char g_stop[512];
static int g_stops;
#define CHECK(cond) \
    do { \
        ++g_checks; \
        if (!(cond)) { \
            printf("FAIL %s:%d: %s\n%s\n", __FILE__, __LINE__, #cond, g_stop); \
            exit(1); \
        } \
    } while (0)
#define CHECK_HR(expr) \
    do { \
        uint32_t hr_ = (expr); \
        ++g_checks; \
        if ((int32_t)hr_ < 0) { \
            printf("FAIL %s:%d: %s returned %08x\n%s\n", __FILE__, __LINE__, #expr, hr_, g_stop); \
            exit(1); \
        } \
    } while (0)

/* ---- the runner's side -------------------------------------------------------------------------- */

#define GUEST_BASE 0x30000000u
#define GUEST_SIZE (16u << 20)
#define GP(a) ((void *)(uintptr_t)(uint32_t)(a))
#define FAKE_RET 0x1166beefu

typedef struct block {
    uint32_t addr, size;
    int by_bridge, live;
} block;
static block g_blocks[4096];
static uint32_t g_nblocks, g_top = GUEST_BASE;

static uint32_t rd32(uint32_t a) { return *(const uint32_t *)GP(a); }
static void wr32(uint32_t a, uint32_t v) { *(uint32_t *)GP(a) = v; }

/* Never reuses an address and poisons what is freed. */
static uint32_t guest_alloc(uint32_t size, int zero, int by_bridge) {
    uint32_t p = g_top;
    if (g_nblocks == sizeof g_blocks / sizeof g_blocks[0] || size > GUEST_BASE + GUEST_SIZE - g_top - 16u) {
        printf("FAIL: test guest memory exhausted\n");
        exit(1);
    }
    g_top += (size + 31u) & ~15u;
    memset(GP(p), zero ? 0 : 0xcd, size);
    g_blocks[g_nblocks].addr = p;
    g_blocks[g_nblocks].size = size;
    g_blocks[g_nblocks].by_bridge = by_bridge;
    g_blocks[g_nblocks].live = 1;
    ++g_nblocks;
    return p;
}
static uint32_t galloc(uint32_t size, int zero) { return guest_alloc(size, zero, 1); }
static void gfree(uint32_t p) {
    uint32_t i;
    for (i = 0u; i < g_nblocks && g_blocks[i].addr != p; ++i) {
    }
    if (i == g_nblocks || !g_blocks[i].live || !g_blocks[i].by_bridge) {
        printf("FAIL: the bridge freed %08x, which is not a live block of its own\n", p);
        exit(1);
    }
    memset(GP(p), 0xdd, g_blocks[i].size);
    g_blocks[i].live = 0;
}
static uint32_t live_bridge_blocks(void) {
    uint32_t i, n = 0u;
    for (i = 0u; i < g_nblocks; ++i) {
        n += g_blocks[i].by_bridge && g_blocks[i].live;
    }
    return n;
}
static uint32_t gput(const void *data, uint32_t size) {
    uint32_t p = guest_alloc(size, 0, 0);
    memcpy(GP(p), data, size);
    return p;
}

/* The address of each "<iface>#<slot>": one per name, and the function of its row (none for a slot
 * without one, which the runner would stop at). */
#define THUNK_BASE 0xf0000000u
typedef struct thunk {
    char name[64];
    audio_bridge_fn fn;
    uint32_t nargs;
} thunk;
static thunk g_thunks[128];
static uint32_t g_nthunks;

static uint32_t thunk_addr(const char *name, audio_bridge_fn fn, uint32_t nargs) {
    uint32_t i;
    for (i = 0u; i < g_nthunks && strcmp(g_thunks[i].name, name) != 0; ++i) {
    }
    if (i == g_nthunks) {
        CHECK(g_nthunks < sizeof g_thunks / sizeof g_thunks[0] && strlen(name) < sizeof g_thunks[i].name);
        strcpy(g_thunks[i].name, name);
        g_thunks[i].fn = fn;
        g_thunks[i].nargs = nargs;
        ++g_nthunks;
    }
    return THUNK_BASE + 16u * i;
}

static void stop(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_stop, sizeof g_stop, fmt, ap);
    va_end(ap);
    ++g_stops;
}

#ifdef TEST_LIVE
/* ---- as live_main.c: the names and types the bridge's glue uses there ----------------------------- */

#define SH_FREE 1u
typedef struct shim {
    const char *dll;
    const char *name;
    uint32_t nargs;
    audio_bridge_fn fn;
    uint32_t flags;
} shim;
static CRITICAL_SECTION g_lock;
static const shim *find_shim(const char *dll, const char *name);

/* The address of an import: live_main.c edits its import table here, under g_lock. A slot without a row
 * gets an address too, which stops the run when it is called. */
static uint32_t import_addr(const char *dll, const char *name, uint32_t iat) {
    const shim *sh = find_shim(dll, name);
    (void)iat;
    CHECK(g_lock.OwningThread == (HANDLE)(uintptr_t)GetCurrentThreadId());
    CHECK(strcmp(dll, "com") == 0 && (sh == NULL || sh->flags == SH_FREE));
    return thunk_addr(name, sh != NULL ? sh->fn : NULL, sh != NULL ? sh->nargs : 0u);
}

#define AUDIO_BRIDGE_LIVE
#include "audio_bridge.c"

static const shim g_shims[] = {
    AUDIO_BRIDGE_SHIMS
};
static const shim *find_shim(const char *dll, const char *name) {
    size_t i;
    for (i = 0u; i < sizeof g_shims / sizeof g_shims[0]; ++i) {
        if (_stricmp(g_shims[i].dll, dll) == 0 && strcmp(g_shims[i].name, name) == 0) {
            return &g_shims[i];
        }
    }
    return NULL;
}

#else
/* ---- as a host of its own, through audio_bridge_host_t -------------------------------------------- */

static uint32_t register_method(const char *iface, uint32_t slot) {
    char name[64];
    uint32_t k;
    snprintf(name, sizeof name, "%s#%u", iface, slot);
    for (k = 0u; k < audio_bridge_method_count; ++k) {
        if (strcmp(audio_bridge_methods[k].iface, iface) == 0 && audio_bridge_methods[k].slot == slot) {
            return thunk_addr(name, audio_bridge_methods[k].fn, audio_bridge_methods[k].nargs);
        }
    }
    return thunk_addr(name, NULL, 0u);
}

#endif

/* obj->slot(args...): n dwords after this. */
static uint32_t call(uint32_t obj, uint32_t slot, uint32_t n, ...) {
    uint32_t stack[16], addr, i;
    va_list ap;
    const thunk *t;
    addr = rd32(rd32(obj) + 4u * slot);
    i = (addr - THUNK_BASE) / 16u;
    CHECK(addr >= THUNK_BASE && i < g_nthunks);
    t = &g_thunks[i];
    if (t->fn == NULL) {
        printf("FAIL: the guest called %s, which has no row\n", t->name);
        exit(1);
    }
    CHECK(t->nargs == n + 1u && n + 2u <= sizeof stack / sizeof stack[0]);
    stack[0] = FAKE_RET;
    stack[1] = obj;
    va_start(ap, n);
    for (i = 0u; i < n; ++i) {
        stack[2u + i] = va_arg(ap, uint32_t);
    }
    va_end(ap);
    return t->fn(NULL, stack + 1);
}

/* ---- the guest's side --------------------------------------------------------------------------- */

enum { DS_RELEASE = 2, DS_CREATE = 3, DS_COOP = 6, DS_SPEAKERS = 8, DS_INIT = 10 };
enum { B_QI = 0, B_RELEASE = 2, B_POS = 4, B_LOCK = 11, B_PLAY = 12, B_FORMAT = 14, B_STOP = 18, B_UNLOCK = 19 };
#define BUF_BYTES 19200u /* 100 ms of 16-bit stereo at 48 kHz */

static uint32_t desc32(uint32_t flags, uint32_t bytes, uint32_t wfx) {
    uint32_t d[9] = {36u, flags, bytes, 0u, wfx, 0u, 0u, 0u, 0u};
    return gput(d, sizeof d);
}
static int16_t pattern(uint32_t i, int seed) { return (int16_t)((int)((i + (uint32_t)seed) % 3u) - 1); }

/* Locks [off, off + bytes), writes pattern(seed) into what the guest is given, unlocks, and checks the host's
 * buffer holds it. Returns the number of non-zero samples written. */
static uint64_t write_region(uint32_t dsb8, uint32_t off, uint32_t bytes, int seed, int wraps) {
    uint32_t out = gput("\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0", 16u), p1, n1, p2, n2, i, k;
    IDirectSoundBuffer8 *host = (IDirectSoundBuffer8 *)audio_bridge_host_object(dsb8);
    void *h1 = NULL;
    DWORD hn1 = 0u;
    uint64_t nonzero = 0u;
    CHECK_HR(call(dsb8, B_LOCK, 7u, off, bytes, out, out + 4u, out + 8u, out + 12u, 0u));
    p1 = rd32(out), n1 = rd32(out + 4u), p2 = rd32(out + 8u), n2 = rd32(out + 12u);
    CHECK(p1 >= GUEST_BASE && p1 < g_top && n1 + n2 == bytes);
    CHECK(wraps ? (p2 == p1 + n1 && n1 == BUF_BYTES - off && n2 == off + bytes - BUF_BYTES) : (p2 == 0u && n2 == 0u));
    for (i = 0u, k = 0u; i < n1 / 2u; ++i, ++k) {
        ((int16_t *)GP(p1))[i] = pattern(k, seed);
        nonzero += pattern(k, seed) != 0;
    }
    for (i = 0u; i < n2 / 2u; ++i, ++k) {
        ((int16_t *)GP(p2))[i] = pattern(k, seed);
        nonzero += pattern(k, seed) != 0;
    }
    CHECK_HR(call(dsb8, B_UNLOCK, 4u, p1, n1, p2, n2));
    /* What the host's buffer now holds, read past the bridge. */
    CHECK(host != NULL);
    CHECK_HR((uint32_t)IDirectSoundBuffer8_Lock(host, 0u, 0u, &h1, &hn1, NULL, NULL, DSBLOCK_ENTIREBUFFER));
    CHECK(hn1 == BUF_BYTES);
    for (k = 0u; k < bytes / 2u; ++k) {
        CHECK(((const int16_t *)h1)[((off / 2u) + k) % (BUF_BYTES / 2u)] == pattern(k, seed));
    }
    CHECK_HR((uint32_t)IDirectSoundBuffer8_Unlock(host, h1, 0u, NULL, 0u));
    return nonzero;
}

/* The host buffer's DSBCAPS_GETCURRENTPOSITION2 and DSBCAPS_GLOBALFOCUS. */
static uint32_t host_focus_flags(uint32_t guest) {
    DSBCAPS caps;
    IDirectSoundBuffer *host = (IDirectSoundBuffer *)audio_bridge_host_object(guest);
    CHECK(host != NULL);
    memset(&caps, 0, sizeof caps);
    caps.dwSize = sizeof caps;
    CHECK_HR((uint32_t)IDirectSoundBuffer_GetCaps(host, &caps));
    return caps.dwFlags & (DSBCAPS_GETCURRENTPOSITION2 | DSBCAPS_GLOBALFOCUS);
}

int main(void) {
#ifndef TEST_LIVE
    static const audio_bridge_host_t host = {galloc, gfree, register_method, stop};
#endif
    const WAVEFORMATEX fmt = {WAVE_FORMAT_PCM, 2u, 48000u, 48000u * 4u, 4u, 16u, 0u};
    IDirectSound8 *ds_host = NULL;
    uint32_t ds, prim, dsb, dsb8, wfx, out, hwnd, play1, play2, i;
    uint64_t nonzero = 0u;
    audio_bridge_stats_t s;
    HWND w;
    HRESULT hr;

    if (VirtualAlloc(GP(GUEST_BASE), GUEST_SIZE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) != GP(GUEST_BASE)) {
        printf("FAIL: no guest memory at %08x\n", GUEST_BASE);
        return 1;
    }
#ifdef TEST_LIVE
    /* Inside live_main.c the first call into the bridge initialises it. Every slot of its method table is a
     * free row of AUDIO_BRIDGE_SHIMS with the same function and argument count. */
    InitializeCriticalSection(&g_lock);
    CHECK(sizeof g_shims / sizeof g_shims[0] == audio_bridge_method_count);
    for (i = 0u; i < audio_bridge_method_count; ++i) {
        char name[64];
        const shim *sh;
        snprintf(name, sizeof name, "%s#%u", audio_bridge_methods[i].iface, audio_bridge_methods[i].slot);
        sh = find_shim("com", name);
        CHECK(sh != NULL && sh->nargs == audio_bridge_methods[i].nargs && sh->fn == audio_bridge_methods[i].fn);
        CHECK(sh->flags == SH_FREE);
    }
#else
    audio_bridge_init(&host);
#endif
    CHECK_HR((uint32_t)CoInitializeEx(NULL, COINIT_MULTITHREADED)); /* as the sound engine does, 0x11636731 */
    hr = CoCreateInstance(&CLSID_DirectSound8, NULL, CLSCTX_INPROC_SERVER, &IID_IDirectSound8, (void **)&ds_host);
    if (FAILED(hr)) {
        printf("test_audio_bridge: NOT CHECKED: no DirectSound 8 on this machine (CoCreateInstance returned %08lx)\n",
               (unsigned long)hr);
        CoUninitialize();
        return 0;
    }

    /* Only the three interfaces are wrapped; another leaves the reference with the caller. */
    CHECK(audio_bridge_wrap(ds_host, &IID_IDirectSound) == 0u);
    ds = audio_bridge_wrap(ds_host, &IID_IDirectSound8);
    CHECK(ds != 0u && audio_bridge_host_object(ds) == (void *)ds_host);
    CHECK(g_nthunks == 12u);

    /* CAkSinkDirectSound::Init, 0x1166bd50. A machine without an audio output device (a CI runner) ends here. */
    hr = (HRESULT)call(ds, DS_INIT, 1u, 0u);
    if (hr == DSERR_NODRIVER) {
        printf("test_audio_bridge: NOT CHECKED: no audio output device (IDirectSound8::Initialize returned %08lx); "
               "%u checks passed before it\n", (unsigned long)hr, g_checks);
        CHECK(call(ds, DS_RELEASE, 0u) == 0u);
        CoUninitialize();
        return 0;
    }
    CHECK_HR((uint32_t)hr);
    w = CreateWindowExA(0, "STATIC", "test_audio_bridge", WS_OVERLAPPEDWINDOW, 0, 0, 64, 64, NULL, NULL, NULL, NULL);
    CHECK(w != NULL);
    hwnd = (uint32_t)(uintptr_t)w;
    CHECK_HR(call(ds, DS_COOP, 2u, hwnd, DSSCL_PRIORITY));
    out = gput("\0\0\0\0\0\0\0\0", 8u);
    CHECK_HR(call(ds, DS_SPEAKERS, 1u, out));
    CHECK_HR(call(ds, DS_CREATE, 3u, desc32(DSBCAPS_PRIMARYBUFFER, 0u, 0u), out + 4u, 0u));
    prim = rd32(out + 4u);
    CHECK(prim != 0u && g_nthunks == 12u + 21u);
    wfx = gput(&fmt, sizeof fmt);
    CHECK_HR(call(prim, B_STOP, 0u));
    CHECK_HR(call(prim, B_FORMAT, 1u, wfx));
    CHECK_HR(call(prim, B_PLAY, 3u, 0u, 0u, DSBPLAY_LOOPING));

    /* 0x1166b8c0: the secondary buffer, as IDirectSoundBuffer8. Its flags are those of the recorded runs,
     * 0x00018000: DSBCAPS_GETCURRENTPOSITION2, and DSBCAPS_GLOBALFOCUS because the byte at 0x12124b30 is set
     * (0x1166b8f2). The host's buffer has the same two, so it plays on when the window loses focus. */
    CHECK_HR(call(ds, DS_CREATE, 3u, desc32(DSBCAPS_GETCURRENTPOSITION2 | DSBCAPS_GLOBALFOCUS, BUF_BYTES, wfx), out, 0u));
    dsb = rd32(out);
    CHECK(dsb != 0u && dsb != prim);
    CHECK(host_focus_flags(dsb) == (DSBCAPS_GETCURRENTPOSITION2 | DSBCAPS_GLOBALFOCUS));
    CHECK_HR(call(dsb, B_QI, 2u, gput(&IID_IDirectSoundBuffer8, sizeof(GUID)), out + 4u));
    dsb8 = rd32(out + 4u);
    CHECK(dsb8 != 0u && dsb8 != dsb && audio_bridge_host_object(dsb8) != NULL);
    CHECK(g_nthunks == 12u + 21u + 24u);
    CHECK(call(dsb, B_RELEASE, 0u) == 1u);
    CHECK(audio_bridge_host_object(dsb) == NULL);

    /* The first fill (0x1166b9cd: from the write cursor, the whole buffer), then PassData's lock of a region
     * (0x1166bd17), whole and wrapping around the end. */
    {
        uint32_t o = gput("\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0", 16u);
        CHECK_HR(call(dsb8, B_LOCK, 7u, 0u, BUF_BYTES, o, o + 4u, o + 8u, o + 12u, DSBLOCK_FROMWRITECURSOR));
        CHECK(rd32(o + 4u) + rd32(o + 12u) == BUF_BYTES);
        memset(GP(rd32(o)), 0, rd32(o + 4u));
        if (rd32(o + 8u) != 0u) {
            memset(GP(rd32(o + 8u)), 0, rd32(o + 12u));
        }
        CHECK_HR(call(dsb8, B_UNLOCK, 4u, rd32(o), rd32(o + 4u), rd32(o + 8u), rd32(o + 12u)));
    }
    nonzero += write_region(dsb8, 0u, BUF_BYTES, 0, 0);
    nonzero += write_region(dsb8, BUF_BYTES - 400u, 800u, 1, 1);
    audio_bridge_get_stats(&s);
    CHECK(s.locks == 3u && s.unlocks == 3u && s.bytes_written == 2u * BUF_BYTES + 800u);
    CHECK(s.samples == s.bytes_written / 2u && s.nonzero_samples == nonzero && s.peak == 1u && s.buffers == 2u);
    CHECK(s.n_lock_callers == 1u && s.lock_callers[0] == FAKE_RET);

    /* 0x1166c319 and 0x1166c006: it plays, and the play cursor moves. */
    CHECK_HR(call(dsb8, B_PLAY, 3u, 0u, 0u, DSBPLAY_LOOPING));
    Sleep(60u);
    CHECK_HR(call(dsb8, B_POS, 2u, out, out + 4u));
    play1 = rd32(out);
    Sleep(40u);
    CHECK_HR(call(dsb8, B_POS, 2u, out, 0u));
    play2 = rd32(out);
    CHECK(play1 != play2 && play1 < BUF_BYTES && play2 < BUF_BYTES);
    CHECK_HR(call(dsb8, B_STOP, 0u));

    /* What the bridge cannot do faithfully stops the run. */
    i = (uint32_t)g_stops;
    CHECK(call(dsb8, B_UNLOCK, 4u, wfx, 4u, 0u, 0u) == (uint32_t)DSERR_INVALIDPARAM);
    CHECK(g_stops == (int)i + 1 && strstr(g_stop, "not a region the bridge locked") != NULL);
    {
        uint32_t fake = gput("\0\0\0\0", 4u), args[2] = {FAKE_RET, 0u};
        wr32(fake, rd32(dsb8));
        args[1] = fake;
        CHECK(g_thunks[(rd32(rd32(dsb8) + 4u * B_STOP) - THUNK_BASE) / 16u].fn(NULL, args + 1) == (uint32_t)E_FAIL);
        CHECK(g_stops == (int)i + 2 && strstr(g_stop, "is not a bridged DirectSound object") != NULL);
    }
    i = (uint32_t)g_stops;
    CHECK(call(ds, DS_CREATE, 3u, desc32(0u, BUF_BYTES, wfx), out, dsb8) == (uint32_t)DSERR_INVALIDPARAM);
    CHECK(g_stops == (int)i + 1 && strstr(g_stop, "is not bridged") != NULL);
    {
        uint32_t d = desc32(0u, BUF_BYTES, wfx);
        wr32(d, 24u);
        CHECK(call(ds, DS_CREATE, 3u, d, out, 0u) == (uint32_t)DSERR_INVALIDPARAM);
        CHECK(g_stops == (int)i + 2 && strstr(g_stop, "DSBUFFERDESC of 24 bytes") != NULL);
    }

    /* With the byte at 0x12124b30 clear, 0x1166b8fc leaves DSBCAPS_GLOBALFOCUS out, and the host's buffer has
     * none either: the bridge passes the game's flags on as they are. */
    CHECK_HR(call(ds, DS_CREATE, 3u, desc32(DSBCAPS_GETCURRENTPOSITION2, BUF_BYTES, wfx), out, 0u));
    CHECK(host_focus_flags(rd32(out)) == DSBCAPS_GETCURRENTPOSITION2);
    CHECK(call(rd32(out), B_RELEASE, 0u) == 0u);

    /* 0x1166c387, 0x1166c390, 0x1166c3a7: the sink's destructor. Everything goes. */
    CHECK(call(dsb8, B_RELEASE, 0u) == 0u);
    CHECK(call(prim, B_RELEASE, 0u) == 0u);
    CHECK(call(ds, DS_RELEASE, 0u) == 0u);
    audio_bridge_get_stats(&s);
    CHECK(s.live_objects == 0u);
    CHECK(live_bridge_blocks() == 3u); /* the three vtables */
    DestroyWindow(w);
    CoUninitialize();
#ifdef TEST_LIVE
    printf("test_audio_bridge, included as in live_main.c (%u shim rows): %u checks passed\n",
           (unsigned)(sizeof g_shims / sizeof g_shims[0]), g_checks);
#else
    printf("test_audio_bridge, linked: %u checks passed\n", g_checks);
#endif
    return 0;
}
