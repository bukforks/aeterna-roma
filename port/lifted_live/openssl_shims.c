/*
 * openssl_shims.c - the game's OpenSSL imports, answered without OpenSSL: a shim module (shim_modules.h).
 *
 * empire.retail.dll imports 71 functions of LIBEAY32.dll and 41 of SSLEAY32.dll, every one by ordinal, and
 * calls them cdecl: the caller removes the arguments (0x10f2d2a6 pops the one of ERR_remove_state), so every
 * row has 0 stack dwords. The names below are those of the ordinals in the export tables of the
 * libeay32.dll and ssleay32.dll the game installs. scripts/lift/check_openssl_shims.py checks them against
 * those export tables, the rows as test_openssl_shims.c compiles them, and that the exit path below calls no
 * OpenSSL import without a row.
 *
 * The callers are libcurl's OpenSSL code (0x10f2d260-0x10f2fef0, its MD5 at 0x10f3dc40 and NTLM at
 * 0x10f42a90-0x10f42c80) and 0x10f95930, which base64-encodes through BIO. The runner has no network
 * (getaddrinfo answers WSAHOST_NOT_FOUND), so a libcurl transfer ends at name resolution, before any TLS,
 * and OpenSSL is never set up. A row is a call that is made all the same; its answer is success with
 * nothing to do (nothing registered, nothing freed, no error queued), or a NULL the caller tests for. Every
 * other ordinal has no row: a call to it stops the run with its name ("import without a shim:
 * LIBEAY32.dll!#n"). That includes 0x10f95930's BIO calls (#57, #78, #95, #87, #3823, #109, #52, #67),
 * whose result the game uses.
 *
 * Start-up, curl_ossl_init 0x10f2d380 (from curl_ssl_init 0x10f162a0, once: the flag at 0x11fb596c).
 * Recorded menu runs call each of the three once. Answered here, they register nothing.
 *     SSLEAY32 #74   SSL_load_error_strings            0x10f2d380
 *     SSLEAY32 #183  SSL_library_init                  0x10f2d385   1, success: only then (0x10f2d38c) does
 *     LIBEAY32 #3212 OPENSSL_add_all_algorithms_noconf 0x10f2d38f   run, and curl_ossl_init return 1
 *
 * Exit, curl_ossl_cleanup 0x10f2d290: from curl_ssl_cleanup 0x10f15cb0 while the flag at 0x11fb596c is set,
 * from curl_global_cleanup 0x10f10990 when its count at 0x11fb5948 drops to 0, from 0x100d61eb in 0x100d5f80,
 * which the destructor 0x100e18c0 calls. A run stopped at the first of the four ("LIBEAY32.dll!#298" from
 * 0x10f2d295, the return address of the call at 0x10f2d290). They free what start-up registered, and start-up
 * registered nothing; each returns nothing.
 *     LIBEAY32 #298  EVP_cleanup                       0x10f2d290
 *     LIBEAY32 #2604 CRYPTO_cleanup_all_ex_data        0x10f2d295
 *     LIBEAY32 #224  ERR_free_strings                  0x10f2d29a
 *     LIBEAY32 #254  ERR_remove_state(0)               0x10f2d2a1
 * Before them, 0x100d5f80 runs a transfer and closes it. The transfer reaches more OpenSSL only on a
 * connection (TLS set-up 0x10f2ed90; request authentication 0x10f2b110, with its NTLM 0x10f41a60 and MD5
 * 0x10f3dc40). The close calls SSL_shutdown, SSL_free and SSL_CTX_free only for an SSL object and a context
 * it holds (curl_ossl_close 0x10f2d2b0: 0x10f2d2c5, 0x10f2d2ec), and SSL_SESSION_free only for a cached
 * session (curl_ssl_close_all 0x10f15ce0: 0x10f15d1c).
 *
 * Rows that were in live_main.c's table before this module, for calls a transfer that never connects does
 * not make:
 *     SSLEAY32 #12   SSL_CTX_new        0x10f2ee30   NULL, tested at 0x10f2ee3b; the caller returns 27
 *     SSLEAY32 #75   SSL_new            0x10f2dbf2 0x10f2f11b   NULL, tested at 0x10f2dbfc and 0x10f2f126
 *     SSLEAY32 #8    SSL_CTX_free       0x10f2d2f1 0x10f2ee27
 *     SSLEAY32 #48   SSL_free           0x10f2d2da 0x10f2d5f5 0x10f2dc41 0x10f2f110
 *     SSLEAY32 #31   SSL_SESSION_free   0x10f2d4f0 0x10f2ebb0
 *     LIBEAY32 #222  ERR_clear_error    0x10f2d590 0x10f2ea9a 0x10f2f335
 *     LIBEAY32 #227  ERR_get_error      0x10f2d60e 0x10f2ec62 0x10f2f1bf 0x10f2f208 0x10f2f3bf   0: no error queued
 *     LIBEAY32 #248  ERR_peek_error     0x10f2ee40   0: no error queued
 *
 * Included into live_main.c through shim_modules.h, it uses the runner's SH_FREE and the shape of its shim
 * rows, {dll, name, nargs, fn, flags}; the rows are free: they touch no state.
 */

/* (DLL, ordinal, export name, answer) */
#define OPENSSL_ROWS(R) \
    R(SSLEAY32, 74, SSL_load_error_strings, none) \
    R(SSLEAY32, 183, SSL_library_init, one) \
    R(LIBEAY32, 3212, OPENSSL_add_all_algorithms_noconf, none) \
    R(LIBEAY32, 298, EVP_cleanup, none) \
    R(LIBEAY32, 2604, CRYPTO_cleanup_all_ex_data, none) \
    R(LIBEAY32, 224, ERR_free_strings, none) \
    R(LIBEAY32, 254, ERR_remove_state, none) \
    R(SSLEAY32, 12, SSL_CTX_new, zero) \
    R(SSLEAY32, 75, SSL_new, zero) \
    R(SSLEAY32, 8, SSL_CTX_free, none) \
    R(SSLEAY32, 48, SSL_free, none) \
    R(SSLEAY32, 31, SSL_SESSION_free, none) \
    R(LIBEAY32, 222, ERR_clear_error, none) \
    R(LIBEAY32, 227, ERR_get_error, zero) \
    R(LIBEAY32, 248, ERR_peek_error, zero)

/* none: the function returns nothing (EAX is left 0). zero: 0 or NULL. one: 1. */
static uint32_t ossl_none(struct lift_ctx *c, const uint32_t *a) { (void)c; (void)a; return 0u; }
static uint32_t ossl_zero(struct lift_ctx *c, const uint32_t *a) { (void)c; (void)a; return 0u; }
static uint32_t ossl_one(struct lift_ctx *c, const uint32_t *a) { (void)c; (void)a; return 1u; }

#define OSSL_ROW(dll, ordinal, name, answer) {#dll ".dll", "#" #ordinal, 0u, ossl_##answer, SH_FREE},
#define OPENSSL_SHIMS OPENSSL_ROWS(OSSL_ROW)
