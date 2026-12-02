/*
 * test_live_input.c - the live runner's scripted keyboard and mouse (live_input.c), without the game.
 *
 * It feeds --input specs to the parser and takes the messages back the way the runner's PeekMessageW shim does,
 * checking each message's number, wParam, lParam and screen position, and the DirectInput keyboard and mouse
 * state, GetAsyncKeyState answer and on: triggers they leave. The expected key lParams are those 0x10102450 in
 * empire.retail.dll decodes (live_input.c). Key names whose virtual key a keyboard layout could change are not
 * used. Run by scripts/lift/gate.py (its input step), or by hand:
 *
 *     cl /nologo /W4 /WX /std:c17 test_live_input.c /Fe:test_live_input.exe
 */
#define _CRT_SECURE_NO_WARNINGS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "live_input.c"

#pragma comment(lib, "user32.lib")

static uint32_t g_checks, g_failed;
#define CHECK(cond) \
    do { \
        ++g_checks; \
        if (!(cond)) { \
            ++g_failed; \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        } \
    } while (0)

static inp_state g_s;
static const POINT ORIGIN = {1000, 200};
static const SIZE CLIENT = {2560, 1440};

static void reset(const char *spec) {
    char bad[256];
    const char *err;
    memset(&g_s, 0, sizeof g_s);
    err = inp_parse(&g_s, spec, bad, sizeof bad);
    if (err != NULL) {
        printf("FAIL: \"%s\" did not parse: %s (%s)\n", spec, err, bad);
        ++g_failed;
    }
}

/* Takes the next message due at frame cur off the script; 0 when there is none. */
static UINT take(uint64_t cur, MSG *m) {
    MSG peeked;
    if (!inp_next(&g_s, cur, 0u, 0u, 0, ORIGIN, CLIENT, &peeked)) return 0u;
    CHECK(inp_next(&g_s, cur, 0u, 0u, 1, ORIGIN, CLIENT, m));
    CHECK(memcmp(&peeked, m, sizeof peeked) == 0); /* PM_NOREMOVE gave the same message */
    return m->message;
}

static void test_parse(void) {
    static const struct { const char *spec, *err, *bad; } bad[] = {
        {"x:move:1,2", "an event starts with its frame", "x:move:1,2"},
        {"5move:1,2", "an event starts with its frame", "5move:1,2"},
        {"5:jump:1,2", "unknown event", "5:jump:1,2"},
        {"5:move:1", "wants X,Y or X,Y@WxH", "5:move:1"},
        {"5:click:1,2,3", "wants X,Y or X,Y@WxH", "5:click:1,2,3"},
        {"5:move:1,2@3840", "wants X,Y or X,Y@WxH", "5:move:1,2@3840"},
        {"5:move:1,2@0x2160", "wants X,Y or X,Y@WxH", "5:move:1,2@0x2160"},
        {"5:rclick:1,2@3840x2160x", "wants X,Y or X,Y@WxH", "5:rclick:1,2@3840x2160x"},
        {"0:move:1,1; 5:key:NOPE", "unknown key (a DIK_ name without DIK_, or 0x01 to 0xff)", "5:key:NOPE"},
        {"5:key:0x100", "unknown key (a DIK_ name without DIK_, or 0x01 to 0xff)", "5:key:0x100"},
        {"5:wheel:0", "wants a turn of -32768 to 32767, not 0", "5:wheel:0"},
        {"on:", "on: needs a text of 1 to 127 characters", "on:"},
    };
    char buf[256];
    char many[256 * 12 + 16] = "";
    size_t i;
    for (i = 0u; i < sizeof bad / sizeof bad[0]; ++i) {
        const char *err;
        memset(&g_s, 0, sizeof g_s);
        err = inp_parse(&g_s, bad[i].spec, buf, sizeof buf);
        CHECK(err != NULL && strcmp(err, bad[i].err) == 0);
        CHECK(strcmp(buf, bad[i].bad) == 0);
    }
    for (i = 0u; i < 257u; ++i) strcat(many, "0:move:1,1;");
    memset(&g_s, 0, sizeof g_s);
    CHECK(inp_parse(&g_s, many, buf, sizeof buf) != NULL && g_s.n == 256u);
    reset(" 1:move:1,2;;  2:keydown:space;3:keyup:0x39; ");
    CHECK(g_s.n == 3u && g_s.ev[1].code == DIK_SPACE && g_s.ev[2].code == DIK_SPACE && inp_active(&g_s));
    CHECK(inp_key_code("escape") == DIK_ESCAPE && inp_key_code("0x01") == 1 && inp_key_code("1") == DIK_1);
    CHECK(inp_key_code("0x") == -1 && inp_key_code("0x00") == -1 && inp_key_code("DIK_ESCAPE") == -1);
    memset(&g_s, 0, sizeof g_s);
    CHECK(!inp_active(&g_s));
}

static void test_click(void) {
    MSG m;
    uint8_t di[16] = {0};
    reset("10:click:100,50");
    CHECK(g_s.n == 4u);
    CHECK(take(9u, &m) == 0u);
    CHECK(take(10u, &m) == WM_MOUSEMOVE && m.wParam == 0u && m.lParam == 0x00320064 && m.pt.x == 1100 && m.pt.y == 250);
    CHECK(take(11u, &m) == 0u);
    CHECK(take(12u, &m) == WM_MOUSEMOVE);
    inp_di_mouse(&g_s, di, 16u); /* the jump from 0,0 */
    CHECK(((LONG *)di)[0] == 100 && ((LONG *)di)[1] == 50 && ((LONG *)di)[2] == 0 && di[12] == 0u);
    CHECK(take(14u, &m) == WM_LBUTTONDOWN && m.wParam == MK_LBUTTON && m.lParam == 0x00320064);
    memset(di, 0, sizeof di);
    inp_di_mouse(&g_s, di, 16u);
    CHECK(((LONG *)di)[0] == 0 && ((LONG *)di)[1] == 0 && di[12] == 0x80u && di[13] == 0u && di[14] == 0u);
    CHECK(inp_vk_down(&g_s, VK_LBUTTON) && !inp_vk_down(&g_s, VK_RBUTTON));
    CHECK(take(17u, &m) == 0u);
    CHECK(g_s.ev[0].ref_w == 0 && g_s.ev[0].ref_h == 0);
    CHECK(take(18u, &m) == WM_LBUTTONUP && m.wParam == 0u);
    CHECK(!inp_vk_down(&g_s, VK_LBUTTON) && g_s.x == 100 && g_s.y == 50);
    CHECK(take(1000u, &m) == 0u);
    /* a position given in a 3840x2160 client area, made in the 2560x1440 one this live.exe has (CLIENT) */
    reset("0:click:1920,147@3840x2160;9:move:-3,5@3840x2160;10:move:7,8");
    CHECK(g_s.ev[3].ref_w == 3840 && g_s.ev[3].ref_h == 2160);
    CHECK(take(0u, &m) == WM_MOUSEMOVE && m.lParam == ((98 << 16) | 1280) && m.pt.x == 2280 && m.pt.y == 298);
    CHECK(take(4u, &m) == WM_MOUSEMOVE && take(4u, &m) == WM_LBUTTONDOWN && m.lParam == ((98 << 16) | 1280));
    CHECK(take(8u, &m) == WM_LBUTTONUP && g_s.x == 1280 && g_s.y == 98);
    CHECK(take(9u, &m) == WM_MOUSEMOVE && m.lParam == (LPARAM)(int32_t)0x0003fffeu); /* -2,3: rounded */
    CHECK(take(10u, &m) == WM_MOUSEMOVE && m.lParam == 0x00080007);
}

static void test_mouse(void) {
    MSG m;
    uint8_t di[20] = {0};
    reset("0:move:10,20;1:rdown:12,18;2:move:30,40;3:rup:30,40;4:mdown:30,40;5:wheel:-120;6:mup:30,40;7:rclick:5,6");
    CHECK(take(0u, &m) == WM_MOUSEMOVE);
    CHECK(take(1u, &m) == WM_RBUTTONDOWN && m.wParam == MK_RBUTTON && m.lParam == 0x0012000c);
    CHECK(take(2u, &m) == WM_MOUSEMOVE && m.wParam == MK_RBUTTON); /* a drag: the held button is in wParam */
    ((LONG *)di)[0] = 3; /* the real mouse moved too */
    di[12] = 0x80u;
    inp_di_mouse(&g_s, di, 20u);
    CHECK(((LONG *)di)[0] == 33 && ((LONG *)di)[1] == 40 && di[12] == 0x80u && di[13] == 0x80u && di[14] == 0u);
    CHECK(take(3u, &m) == WM_RBUTTONUP && m.wParam == 0u);
    CHECK(take(4u, &m) == WM_MBUTTONDOWN && m.wParam == MK_MBUTTON);
    CHECK(take(5u, &m) == WM_MOUSEWHEEL && m.wParam == (((WPARAM)0xff88u << 16) | MK_MBUTTON)
          && m.lParam == ((240 << 16) | 1030) && m.pt.x == 1030 && m.pt.y == 240); /* lParam: the screen */
    memset(di, 0, sizeof di);
    inp_di_mouse(&g_s, di, 16u);
    CHECK(((LONG *)di)[0] == 0 && ((LONG *)di)[2] == -120 && di[14] == 0x80u);
    CHECK(take(6u, &m) == WM_MBUTTONUP && m.wParam == 0u);
    CHECK(take(7u, &m) == WM_MOUSEMOVE && take(9u, &m) == WM_MOUSEMOVE);
    CHECK(take(11u, &m) == WM_RBUTTONDOWN && m.lParam == 0x00060005 && take(15u, &m) == WM_RBUTTONUP);
    memset(di, 0, sizeof di);
    inp_di_mouse(&g_s, di, 8u); /* too small for a mouse state: left alone */
    CHECK(((LONG *)di)[0] == 0);
}

static void test_keys(void) {
    static const struct { const char *name; WPARAM vk; uint32_t lp; } keys[] = {
        {"ESCAPE", VK_ESCAPE, 0x00010001u}, {"SPACE", VK_SPACE, 0x00390001u}, {"RETURN", VK_RETURN, 0x001c0001u},
        {"UP", VK_UP, 0x01480001u}, {"NUMPADENTER", VK_RETURN, 0x011c0001u}, {"NUMLOCK", VK_NUMLOCK, 0x01450001u},
        {"PAUSE", VK_PAUSE, 0x00450001u}, {"F1", VK_F1, 0x003b0001u}, {"LSHIFT", VK_SHIFT, 0x002a0001u},
        {"RSHIFT", VK_SHIFT, 0x00360001u}, {"RCONTROL", VK_CONTROL, 0x011d0001u}, {"0x01", VK_ESCAPE, 0x00010001u},
    };
    char spec[64];
    uint8_t di[256];
    MSG m;
    size_t i;
    for (i = 0u; i < sizeof keys / sizeof keys[0]; ++i) {
        int d = inp_key_code(keys[i].name);
        snprintf(spec, sizeof spec, "3:key:%s", keys[i].name);
        reset(spec);
        CHECK(take(2u, &m) == 0u);
        CHECK(take(3u, &m) == WM_KEYDOWN && m.wParam == keys[i].vk && (uint32_t)m.lParam == keys[i].lp);
        memset(di, 0, sizeof di);
        inp_di_keyboard(&g_s, di);
        CHECK(d > 0 && di[d] == 0x80u);
        CHECK(take(6u, &m) == 0u);
        CHECK(take(7u, &m) == WM_KEYUP && m.wParam == keys[i].vk && (uint32_t)m.lParam == (keys[i].lp | 0xc0000000u));
        memset(di, 0, sizeof di);
        inp_di_keyboard(&g_s, di);
        CHECK(di[d] == 0u);
    }
    /* the real keyboard's keys stay */
    reset("0:keydown:ESCAPE");
    CHECK(take(0u, &m) == WM_KEYDOWN);
    memset(di, 0, sizeof di);
    di[DIK_F] = 0x80u;
    inp_di_keyboard(&g_s, di);
    CHECK(di[DIK_F] == 0x80u && di[DIK_ESCAPE] == 0x80u && di[DIK_SPACE] == 0u);
    /* a key already down repeats: lParam bit 30 */
    reset("0:keydown:SPACE;1:keydown:SPACE;2:keyup:SPACE");
    CHECK(take(0u, &m) == WM_KEYDOWN && (uint32_t)m.lParam == 0x00390001u);
    CHECK(take(1u, &m) == WM_KEYDOWN && (uint32_t)m.lParam == 0x40390001u);
    CHECK(take(2u, &m) == WM_KEYUP && (uint32_t)m.lParam == 0xc0390001u);
}

static void test_modifiers(void) {
    MSG m;
    reset("0:keydown:LSHIFT;0:keydown:RCONTROL;1:move:5,5;2:down:5,5;3:keyup:LSHIFT;4:up:5,5;5:keyup:RCONTROL");
    CHECK(take(0u, &m) == WM_KEYDOWN && m.wParam == VK_SHIFT);
    CHECK(take(0u, &m) == WM_KEYDOWN && m.wParam == VK_CONTROL);
    CHECK(inp_vk_down(&g_s, VK_SHIFT) && inp_vk_down(&g_s, VK_LSHIFT) && !inp_vk_down(&g_s, VK_RSHIFT));
    CHECK(inp_vk_down(&g_s, VK_CONTROL) && inp_vk_down(&g_s, VK_RCONTROL) && !inp_vk_down(&g_s, VK_LCONTROL));
    CHECK(!inp_vk_down(&g_s, VK_MENU) && !inp_vk_down(&g_s, VK_ESCAPE));
    CHECK(take(1u, &m) == WM_MOUSEMOVE && m.wParam == (MK_SHIFT | MK_CONTROL));
    CHECK(take(2u, &m) == WM_LBUTTONDOWN && m.wParam == (MK_LBUTTON | MK_SHIFT | MK_CONTROL));
    CHECK(take(3u, &m) == WM_KEYUP && m.wParam == VK_SHIFT && !inp_vk_down(&g_s, VK_SHIFT));
    CHECK(take(4u, &m) == WM_LBUTTONUP && m.wParam == MK_CONTROL);
    CHECK(take(5u, &m) == WM_KEYUP && !inp_vk_down(&g_s, VK_CONTROL));
    /* alt: system key messages, lParam bit 29 while it is held */
    reset("0:keydown:LMENU;1:key:F;9:keyup:LMENU");
    CHECK(take(0u, &m) == WM_SYSKEYDOWN && m.wParam == VK_MENU && (uint32_t)m.lParam == 0x20380001u);
    CHECK(inp_vk_down(&g_s, VK_MENU) && inp_vk_down(&g_s, VK_LMENU));
    CHECK(take(1u, &m) == WM_SYSKEYDOWN && (uint32_t)m.lParam == 0x20210001u);
    CHECK(take(5u, &m) == WM_SYSKEYUP && (uint32_t)m.lParam == 0xe0210001u);
    CHECK(take(9u, &m) == WM_SYSKEYUP && m.wParam == VK_MENU && (uint32_t)m.lParam == 0xc0380001u);
}

static void test_filter(void) {
    MSG m;
    reset("0:move:1,1;0:key:SPACE");
    CHECK(inp_next(&g_s, 0u, WM_KEYFIRST, WM_KEYLAST, 1, ORIGIN, CLIENT, &m) && m.message == WM_KEYDOWN);
    CHECK(!inp_next(&g_s, 0u, WM_KEYFIRST, WM_KEYLAST, 1, ORIGIN, CLIENT, &m));
    CHECK(take(0u, &m) == WM_MOUSEMOVE);
    CHECK(!inp_next(&g_s, 4u, WM_MOUSEFIRST, WM_MOUSELAST, 1, ORIGIN, CLIENT, &m));
    CHECK(take(4u, &m) == WM_KEYUP);
}

/* F:close: a WM_CLOSE with wParam and lParam 0 at the mouse's position; it moves nothing and holds nothing. */
static void test_close(void) {
    MSG m;
    char buf[256];
    uint8_t di[16] = {0};
    reset("0:move:10,20;on:TIME TO FIRST FRAME;100:close");
    CHECK(g_s.n == 2u && g_s.ev[1].kind == INP_CLOSE && g_s.ev[1].group == 1u);
    CHECK(take(0u, &m) == WM_MOUSEMOVE);
    CHECK(take(5000u, &m) == 0u); /* waits for its line */
    CHECK(inp_log(&g_s, "***  TIME TO FIRST FRAME: 146seconds", 28u));
    CHECK(take(127u, &m) == 0u);
    CHECK(take(128u, &m) == WM_CLOSE && m.wParam == 0u && m.lParam == 0 && m.pt.x == 1010 && m.pt.y == 220);
    CHECK(g_s.x == 10 && g_s.y == 20 && g_s.buttons == 0u && !inp_vk_down(&g_s, VK_LBUTTON));
    inp_di_mouse(&g_s, di, 16u);
    CHECK(((LONG *)di)[0] == 10 && ((LONG *)di)[1] == 20 && di[12] == 0u); /* the move's motion only */
    CHECK(take(1000u, &m) == 0u);
    reset("3:close");
    CHECK(!inp_next(&g_s, 3u, WM_KEYFIRST, WM_KEYLAST, 1, ORIGIN, CLIENT, &m)); /* a filter that leaves it out */
    CHECK(take(3u, &m) == WM_CLOSE);
    memset(&g_s, 0, sizeof g_s);
    CHECK(strcmp(inp_parse(&g_s, "3:close:1,2", buf, sizeof buf), "close takes no argument") == 0);
    CHECK(strstr(INP_USAGE, "F:close") != NULL);
}

static void test_triggers(void) {
    MSG m;
    /* lines of the game's log from a recorded run */
    static const char vfs[] = "PRE_DB_APP_INIT: Done Finished VFS load_release (33173ms delta, 33208ms total, 0MB "
                              "allocated total, 0 bytes delta allocated, total UniStrings:0)";
    static const char loading[] = "WS_LOADING_SCREEN_IMP::pf_on_create()";
    reset("5:key:SPACE;on:VFS load_release;3:key:ESCAPE;on:LOADING_SCREEN;0:move:1,1");
    CHECK(g_s.n == 5u && g_s.ntrig == 2u);
    CHECK(take(5u, &m) == WM_KEYDOWN && take(100u, &m) == WM_KEYUP);
    CHECK(take(10000u, &m) == 0u);                /* ESCAPE waits for its line */
    CHECK(!inp_log(&g_s, loading, 150u));         /* the second on: waits for the first */
    CHECK(!inp_log(&g_s, "PRE_DB_APP_INIT: section timings initialised", 150u));
    CHECK(inp_log(&g_s, vfs, 200u) && g_s.fired == 1);
    CHECK(take(202u, &m) == 0u);
    CHECK(take(203u, &m) == WM_KEYDOWN && m.wParam == VK_ESCAPE);
    CHECK(take(10000u, &m) == WM_KEYUP && take(10000u, &m) == 0u);
    CHECK(inp_log(&g_s, loading, 300u) && !inp_log(&g_s, loading, 301u) && g_s.fired == 2);
    CHECK(take(300u, &m) == WM_MOUSEMOVE);
}

/* inp_bring_to_front says what Windows did, whatever it did: whether this test may take the foreground depends on
 * how it was started (see live_input.c), so the check is that the answer agrees with GetForegroundWindow and the
 * window that holds the foreground. The window is never shown, so the test puts nothing on the screen. */
static void test_front(void) {
    inp_front f;
    char text[512], cls[64] = "";
    HWND fg, w = CreateWindowExA(0, "STATIC", "test_live_input", WS_POPUP, 0, 0, 1, 1, NULL, NULL, NULL, NULL);
    CHECK(w != NULL);
    if (w == NULL) return;
    inp_bring_to_front(w, &f);
    fg = GetForegroundWindow();
    CHECK(f.front == (fg == w));
    CHECK(!f.was_front);
    if (fg != NULL && fg != w) GetClassNameA(fg, cls, (int)sizeof cls);
    CHECK(strcmp(f.cls, cls) == 0);
    inp_front_text(&f, text, sizeof text);
    CHECK(strstr(text, f.front ? "has the foreground" : fg != NULL ? "Windows refused" : "no window") != NULL);
    CHECK(f.front || fg == NULL || strstr(text, cls) != NULL);
    printf("test_live_input: front: %s\n", text);
    if (f.front) {
        inp_bring_to_front(w, &f); /* now it is: no second attempt */
        CHECK(f.was_front && f.front);
    }
    DestroyWindow(w);
}

/* live.exe --stop-after SPEC[+SECONDS] (inp_parse_stop_after). */
static void test_stop_after(void) {
    static const char *bad[] = {"", "1018583", "1018583f0", "0x1018583f", "1018583g", "1018583f+", "1018583f+86401",
                                "1018583f+123456", "log:", "log:+15", "lo:TEXT+1", "+15"};
    inp_stop_after s;
    uint32_t i;
    CHECK(inp_parse_stop_after("1018583f+10", &s) == NULL && !s.is_log && s.addr == 0x1018583fu && s.seconds == 10u);
    CHECK(inp_parse_stop_after("1018583F", &s) == NULL && !s.is_log && s.addr == 0x1018583fu && s.seconds == 0u);
    CHECK(inp_parse_stop_after("100edd70+86400", &s) == NULL && s.addr == 0x100edd70u && s.seconds == 86400u);
    CHECK(inp_parse_stop_after("log:TIME TO FIRST FRAME+15", &s) == NULL && s.is_log
          && strcmp(s.text, "TIME TO FIRST FRAME") == 0 && s.seconds == 15u && s.addr == 0u);
    CHECK(inp_parse_stop_after("log:TIME TO FIRST FRAME", &s) == NULL && s.is_log
          && strcmp(s.text, "TIME TO FIRST FRAME") == 0 && s.seconds == 0u);
    CHECK(inp_parse_stop_after("log:a+b", &s) == NULL && strcmp(s.text, "a+b") == 0 && s.seconds == 0u);
    CHECK(inp_parse_stop_after("log:x+1+2", &s) == NULL && strcmp(s.text, "x+1") == 0 && s.seconds == 2u);
    CHECK(inp_parse_stop_after("log:+", &s) == NULL && strcmp(s.text, "+") == 0);
    for (i = 0u; i < sizeof bad / sizeof bad[0]; ++i) {
        const char *err = inp_parse_stop_after(bad[i], &s);
        CHECK(err != NULL);
        if (err == NULL) printf("  \"%s\" parsed\n", bad[i]);
    }
    CHECK(strstr(INP_STOP_USAGE, "--stop-after SPEC[+S]") != NULL);
}

/* inp_line_of: the line of a (multi-line) log text that holds the match. */
static void test_line_of(void) {
    static const char banner[] = "\n\n*******************************************\n***  TIME TO FIRST FRAME: 146seconds\n"
                                 "*******************************************\n";
    static const char one[] = "Done Finished VFS load_release", crlf[] = "a\r\nbXc\r\n", longer[] = "0123456789X";
    char line[64];
    inp_line_of(banner, strstr(banner, "TIME TO FIRST FRAME"), line, sizeof line);
    CHECK(strcmp(line, "***  TIME TO FIRST FRAME: 146seconds") == 0);
    inp_line_of(one, strstr(one, "VFS"), line, sizeof line);
    CHECK(strcmp(line, "Done Finished VFS load_release") == 0);
    inp_line_of(crlf, strstr(crlf, "X"), line, sizeof line);
    CHECK(strcmp(line, "bXc") == 0);
    inp_line_of(longer, strstr(longer, "X"), line, 6u);
    CHECK(strcmp(line, "01234") == 0);
}

int main(void) {
    test_front();
    test_stop_after();
    test_line_of();
    test_parse();
    test_click();
    test_mouse();
    test_keys();
    test_modifiers();
    test_filter();
    test_triggers();
    test_close();
    CHECK(strstr(INP_USAGE, "on:TEXT") != NULL && strstr(INP_USAGE, "client area") != NULL);
    if (g_failed != 0u) {
        printf("test_live_input: %u of %u checks FAILED\n", g_failed, g_checks);
        return 1;
    }
    printf("test_live_input: %u checks passed\n", g_checks);
    return 0;
}
