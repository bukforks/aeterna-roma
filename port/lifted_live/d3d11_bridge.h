/*
 * d3d11_bridge.h - Direct3D 11, DXGI, D3DCompiler and the game's four D3DX11
 * imports for a 32-bit guest on a 64-bit host.
 *
 * The guest is 32-bit code whose memory is identity-mapped in the low 4 GiB
 * of the host process: guest address A is host pointer (void *)(uintptr_t)A.
 * A host COM interface pointer is 8 bytes and its vtable holds 64-bit code,
 * so the guest cannot hold or call one. The bridge gives the guest an object
 * in guest memory instead (one dword, the address of a guest vtable) and
 * implements every vtable slot as a host function that converts the 32-bit
 * arguments, calls the real interface and converts the results back.
 *
 * The bridge uses nothing of the runner but the callbacks below.
 *
 * In live_main.c. live.exe is built from that one source, so the bridge is
 * included into it; d3d11_bridge.c then supplies the callbacks itself, from
 * the runner's galloc, gfree, stop, import_addr, guest_call and write_allowed:
 *
 *     #define D3D11_BRIDGE_LIVE
 *     #include "d3d11_bridge.c"         above g_shims
 *
 *     static const shim g_shims[] = {
 *         ...
 *         D3D11_BRIDGE_SHIMS            no comma after it
 *     };
 *
 * Nothing else changes, in live_main.c or in the build. Anywhere else, compile
 * d3d11_bridge.c as a source of its own and call d3d11_bridge_init.
 *
 * Calling convention. A bridge function receives the dwords the guest pushed,
 * a[0] first (for a method a[0] is the object), and returns the value for
 * EAX. The guest's functions are stdcall: the runner removes nargs dwords
 * after the call. A FLOAT argument arrives as its bit pattern.
 *
 * Object lifetime. A guest object stands for one host interface pointer, and
 * the same host pointer always gives the same guest object, so pointer
 * comparisons in the guest behave as they do natively. The bridge holds no
 * reference of its own: AddRef and Release go straight to the host object.
 * The guest object is freed when the host object is destroyed (the bridge is
 * told through a private-data interface the host object releases), or, for
 * the few objects without private data, when Release returns 0. Direct3D 11
 * keeps an object alive while the pipeline or a view uses it even at
 * reference count 0, and can hand it out again: the guest object stays valid
 * for exactly as long as the host pointer does.
 *
 * Threads. Every function here may be called from any guest thread, with or
 * without a lock of the runner's held. The callbacks are only called from
 * inside a bridge function the runner called, on that thread, never from a
 * thread Direct3D owns, and never while the bridge holds its own lock: they
 * may take any lock the runner has. No lock is held across call_guest either.
 *
 * Shader reflection. The game asks D3DReflect for D3DCompiler_42's
 * ID3D11ShaderReflection, which no SDK header describes any more. The object
 * the guest gets has the three methods the game calls on it (the constant
 * buffer at an index, that buffer's description, a resource binding's
 * description), answered by d3dcompiler_47; d3d11_bridge.c lists the call
 * sites they are taken from.
 *
 * D3DX11. The game imports four functions of d3dx11_42.dll. They are done by
 * the host's 64-bit d3dx11_42.dll (DirectX End-User Runtime, June 2010) on
 * the host objects behind the guest's; without that DLL they stop the run.
 *
 * Display mode. No guest call reaches DXGI as a request for full-screen, so
 * none can change the desktop's display mode: a full-screen swap chain is
 * created windowed, SetFullscreenState(TRUE) is answered
 * DXGI_ERROR_NOT_CURRENTLY_AVAILABLE, and Alt+Enter is off for every swap
 * chain's window (d3d11_bridge.c, above b11_swap_desc_in).
 *
 * Not bridged, and stopping the run when reached: the other slots of that
 * reflection interface, IDXGISurface, storing a guest IUnknown as private
 * data, software adapters, and a D3DX11 thread pump.
 *
 * Development aids, chosen by the environment (d3d11_bridge.c, section 6):
 * ROME2_D3D11_TRACE=<file> records every call the guest makes in a form two
 * runs can be compared by; ROME2_D3D11_DEBUG=1 (or =stop) creates devices
 * with Direct3D's debug layer and reports what it says about each call.
 */
#ifndef ROME2_D3D11_BRIDGE_H
#define ROME2_D3D11_BRIDGE_H

#include <stdint.h>

/* The runner's CPU state of the calling guest thread. The bridge never looks inside: it hands the pointer
 * it was called with to call_guest. With this parameter a bridge function has the type of a live_main.c
 * shim. A caller without such a state passes NULL. */
struct lift_ctx;
typedef uint32_t (*d3d11_bridge_fn)(struct lift_ctx *c, const uint32_t *a);

typedef struct d3d11_bridge_host {
    /* Guest heap. galloc returns a guest address, 0 when memory is exhausted. Where that memory is reserved
     * with MEM_WRITE_WATCH (live_main.c's heap), Unmap of a large dynamic buffer mapped WRITE_NO_OVERWRITE
     * copies back only the pages written; elsewhere it copies the whole shadow (d3d11_bridge.c, Map). */
    uint32_t (*galloc)(uint32_t size, int zero);
    void (*gfree)(uint32_t p);
    /* Makes fn callable by the guest as a stdcall function of nargs dwords and returns its guest address, 0
     * when it cannot. Called for each (interface that declares the method, vtable slot) when the interface is
     * first used; two threads doing that at once both call, and must be given the same address. */
    uint32_t (*register_method)(const char *iface_name, uint32_t method_idx, uint32_t nargs, d3d11_bridge_fn fn);
    /* Ends the run with a message: something the bridge cannot do faithfully. May return. */
    void (*stop)(const char *fmt, ...);
    /* Optional: calls the guest stdcall function at entry and returns its EAX. Only D3DCompile with an
     * ID3DInclude the guest implements needs it; without it that call stops the run. */
    uint32_t (*call_guest)(struct lift_ctx *c, uint32_t entry, uint32_t nargs, const uint32_t *args);
    /* Optional: makes v the calling guest thread's x87 st(0), where a 32-bit caller takes a FLOAT result from.
     * Only ID3D11DeviceContext::GetResourceMinLOD needs it; without it that call stops the run. */
    void (*return_float)(struct lift_ctx *c, float v);
    /* Optional: may the guest write this file of the host's? Nonzero allows it. Only
     * D3DX11SaveTextureToFileA asks; without it that call stops the run. */
    int (*may_write)(const char *path);
} d3d11_bridge_host_t;

/* Call once, before any other function. The struct is copied. Included into live_main.c the bridge calls
 * this itself, at the first call into it. */
void d3d11_bridge_init(const d3d11_bridge_host_t *host);

/* The entry points the guest imports or finds with GetProcAddress. */
typedef struct d3d11_bridge_export {
    const char *dll;  /* the DLL the 32-bit game names */
    const char *name;
    uint32_t nargs;
    d3d11_bridge_fn fn;
} d3d11_bridge_export_t;
extern const d3d11_bridge_export_t d3d11_bridge_exports[];
extern const uint32_t d3d11_bridge_export_count;

uint32_t d3d11_bridge_CreateDXGIFactory(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_CreateDXGIFactory1(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3D11CreateDevice(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3D11CreateDeviceAndSwapChain(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DCompile(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DReflect(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DDisassemble(struct lift_ctx *c, const uint32_t *a);
/* d3dx11_42.dll, done by the host's 64-bit d3dx11_42.dll. */
uint32_t d3d11_bridge_D3DX11FilterTexture(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DX11LoadTextureFromTexture(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DX11SaveTextureToFileA(struct lift_ctx *c, const uint32_t *a);
uint32_t d3d11_bridge_D3DX11CompileFromFileW(struct lift_ctx *c, const uint32_t *a);

/* For other shims that take or return Direct3D objects (D3DX11, for one).
 * host_object: the host interface pointer behind a guest object, NULL when guest is not one.
 * wrap: the guest object for a host interface pointer of the interface iid (a GUID); takes over one
 * reference, which becomes the guest's. 0 when the interface has no bridge or guest memory is exhausted. */
void *d3d11_bridge_host_object(uint32_t guest);
uint32_t d3d11_bridge_wrap(void *host_iface, const void *iid);

/* Number of guest objects alive, and of resources currently mapped. */
uint32_t d3d11_bridge_live_objects(void);
uint32_t d3d11_bridge_live_maps(void);

/* Requests the bridge did not pass to DXGI because they could set a display mode: a full-screen swap chain
 * (created windowed instead), SetFullscreenState(TRUE), ResizeTarget on a swap chain that is not windowed. Each is
 * also a "[display]" line on stdout (d3d11_bridge.c, above b11_swap_desc_in). */
uint32_t d3d11_bridge_display_refusals(void);

/* Guest heap held by Map's shadow blocks, in the sizes the bridge asked galloc for: the mirrors of dynamic resources
 * (one each, for the resource's lifetime) and the shadows of the other maps until their Unmap; now and at most. */
typedef struct d3d11_bridge_shadows {
    uint32_t mirrors;
    uint64_t mirror_bytes, mirror_peak, map_bytes, map_peak;
} d3d11_bridge_shadows_t;
void d3d11_bridge_shadows(d3d11_bridge_shadows_t *out);

/* What ID3D11DeviceContext::Map and Unmap copied between the guest's shadows and the host's mappings since the
 * start, as pairs of (copies, bytes): [0..1] Map filling a shadow from the host mapping, [2..3] Unmap copying a
 * whole shadow back, [4..5] Unmap copying back only the pages written since the last one (d3d11_bridge.c, above
 * B11_WATCH_MIN). live.exe's report gives them for the --import-times window. */
#define D3D11_BRIDGE_COPY_STATS 6u
void d3d11_bridge_copy_stats(uint64_t out[D3D11_BRIDGE_COPY_STATS]);

/* Where ID3D11DeviceContext::Unmap's time went since the start, in QueryPerformanceCounter ticks on all threads:
 * [0] GetWriteWatch listing and resetting the pages a WRITE_NO_OVERWRITE Unmap copies (for a guarded mirror, also
 * closing its idle regions: d3d11_bridge_guard_stats [3]), [1] the copies back to the host mapping, [2] the host's
 * Unmap. live.exe's report gives them for the --import-times window. */
#define D3D11_BRIDGE_UNMAP_TIMES 3u
void d3d11_bridge_unmap_times(uint64_t out[D3D11_BRIDGE_UNMAP_TIMES]);

/* Guarded regions of the large mirrors (d3d11_bridge.c, above B11_GUARD_MIN) since the start: [0] regions opened by
 * a write fault, [1] regions closed, [2] import calls whose arguments opened regions, [3] QueryPerformanceCounter
 * ticks closing regions (made read-only and listed once more), [4] ticks in the fault handler, [5] bytes of open
 * regions the WRITE_NO_OVERWRITE Unmaps of guarded mirrors listed. live.exe's report gives them for the
 * --import-times window. */
#define D3D11_BRIDGE_GUARD_STATS 6u
void d3d11_bridge_guard_stats(uint64_t out[D3D11_BRIDGE_GUARD_STATS]);

/* The host's part in guarding: before every import call, with the n argument dwords the guest pushed for it. A
 * region of a guarded shadow is read-only, and a kernel write into it would fail where the guest's would succeed;
 * an argument that points into a guarded shadow opens it from there to its end first. A host without guarded
 * mirrors (memory without MEM_WRITE_WATCH) need not call it. */
void d3d11_bridge_before_import(const uint32_t *args, uint32_t n);

/* Checked Unmaps (live.exe --d3d11-check-unmaps 1; off by default): after the host's Unmap of a dynamic buffer
 * the bridge keeps a shadow of for its lifetime (a WRITE_DISCARD or WRITE_NO_OVERWRITE map of it), the buffer
 * is copied to a staging buffer, read back and compared byte for byte with that shadow, which is what the guest
 * holds as the buffer's contents. Each comparison waits for the GPU. The first 16 Unmaps whose bytes differ are
 * also "[d3d11 check]" lines on stdout. Call before the first Map. d3d11_bridge_check_stats: [0] Unmaps compared,
 * [1] bytes compared, [2] Unmaps whose bytes differed, [3] bytes that differed, [4] Unmaps of such shadows not
 * compared (on a deferred context, or of a texture). */
void d3d11_bridge_check_unmaps(int on);
#define D3D11_BRIDGE_CHECK_STATS 5u
void d3d11_bridge_check_stats(uint64_t out[D3D11_BRIDGE_CHECK_STATS]);

#endif /* ROME2_D3D11_BRIDGE_H */
