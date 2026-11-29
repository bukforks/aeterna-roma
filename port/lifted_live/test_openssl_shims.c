/*
 * test_openssl_shims.c - openssl_shims.c included the way live_main.c includes it (through shim_modules.h),
 * with stand-ins for the runner's shim row type and SH_FREE. It prints every row as the runner holds it,
 * tab-separated: DLL, import name, stack dwords, flags, the EAX its function leaves, and the export name the
 * row is written for. scripts/lift/check_openssl_shims.py builds and runs it, and checks the rows against the
 * game's own files.
 */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

struct lift_ctx;
#define SH_FREE 1u
typedef struct shim {
    const char *dll;
    const char *name;
    uint32_t nargs;
    uint32_t (*fn)(struct lift_ctx *c, const uint32_t *a);
    uint32_t flags;
} shim;

#include "openssl_shims.c"

static const shim g_shims[] = {
    OPENSSL_SHIMS
};
#define OSSL_EXPORT(dll, ordinal, name, answer) #name,
static const char *const g_exports[] = {OPENSSL_ROWS(OSSL_EXPORT)};

int main(void) {
    static const uint32_t stack[4] = {0x10f2d2a6u, 0u, 0u, 0u}; /* a return address, then the arguments */
    size_t i;
    _Static_assert(sizeof g_shims / sizeof g_shims[0] == sizeof g_exports / sizeof g_exports[0], "one name per row");
    for (i = 0u; i < sizeof g_shims / sizeof g_shims[0]; ++i) {
        printf("%s\t%s\t%u\t%u\t%u\t%s\n", g_shims[i].dll, g_shims[i].name, g_shims[i].nargs, g_shims[i].flags,
               g_shims[i].fn(NULL, stack + 1), g_exports[i]);
    }
    return 0;
}
