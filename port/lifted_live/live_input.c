/*
 * live_input.c - the live runner's scripted keyboard and mouse (--input). live_main.c includes it;
 * test_live_input.c tests it without the game.
 *
 * WHERE empire.retail.dll READS THEM (disassembly):
 *   window messages  Its window procedure hands WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN and WM_SYSKEYUP to 0x10102450
 *                    (0x100ed7f7-0x100ed832), which finds the key from lParam's scan code and extended bit (bits
 *                    16-24; an extended 0x45 is NUMLOCK and a plain 0x45 PAUSE, 0x10102463-0x1010249e), not from
 *                    wParam. WM_KEYDOWN's wParam also goes, with GetAsyncKeyState(VK_CONTROL), to a handler
 *                    (0x100ed6b6). WM_CHAR goes to 0x100d6580. The mouse messages 0x200-0x20a go to 0x101038d0
 *                    (0x100ed8e8-0x100ed9f5): the position is lParam (client coordinates) over a width and height
 *                    the window object gives (its vtable +0xf4), the buttons and the shift and control keys are
 *                    wParam's MK_ bits, the wheel is wParam's high word.
 *   DirectInput 8    0x100f3ba0 makes a GUID_SysKeyboard device (c_dfDIKeyboard; DISCL_NONEXCLUSIVE |
 *                    DISCL_FOREGROUND | DISCL_NOWINKEY) and a GUID_SysMouse device (a 16-byte DIMOUSESTATE format;
 *                    DISCL_NONEXCLUSIVE | DISCL_FOREGROUND). 0x1010eda0 reads both with GetDeviceState: the 256
 *                    key bytes (0x80 = down; the previous read is kept for the edges) and the mouse's lX, lY, lZ
 *                    and buttons 0-2. No GetDeviceData. The key query 0x101023d0 reads the key bytes only while
 *                    GetForegroundWindow() is the game's window (the runner says it is while a script runs).
 *                    0x10115170 switches the mouse to DISCL_EXCLUSIVE and back (the runner keeps it
 *                    non-exclusive, IDirectInputDevice8W_SetCooperativeLevel).
 *   also             GetCursorPos (0x10101330) and GetAsyncKeyState (above).
 *   WM_CLOSE         Neither of the window procedure's switches has a case for it (0x10 indexes the byte table at
 *                    0x100edbe4 to the default 0x100ed70b, and the second switch, 0x100ed743-0x100ed752, takes only
 *                    WM_DESTROY, WM_PAINT and WM_SETCURSOR below 0x100): it goes to DefWindowProcW (0x100ed997),
 *                    which destroys the window; WM_DESTROY then calls PostQuitMessage(0) (0x100ed7ce). The F:close
 *                    event is that WM_CLOSE, from PeekMessageW like the other events.
 *
 * A scripted key or button reaches the game the way a real one does, through all of these at once: its message
 * comes out of PeekMessageW, and from the moment it does the DirectInput reads, GetCursorPos and GetAsyncKeyState
 * hold it. Scripted input adds to the real keyboard and mouse; it does not replace them.
 *
 * Not modelled: TranslateMessage makes WM_CHAR from the thread's own key state, which scripted keys do not change
 * (a scripted shift does not capitalise a scripted letter's WM_CHAR); DirectInput mouse motion is in pixels (a real
 * mouse reports its own units, which Windows' pointer speed then scales).
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#ifndef DIRECTINPUT_VERSION
#define DIRECTINPUT_VERSION 0x0800
#endif
#include <dinput.h>

#define INP_USAGE \
    "  --input \"EVENT;EVENT;...\"  scripted keyboard and mouse, in order. An EVENT is one of\n" \
    "      F:move:X,Y        the mouse moves to X,Y (or X,Y@WxH, below)\n" \
    "      F:down:X,Y        the left button goes down at X,Y (up: up; rdown, rup: the right button;\n" \
    "                        mdown, mup: the middle one)\n" \
    "      F:click:X,Y       moves at F and F+2, left button down at F+4 and up at F+8 (rclick: the right one)\n" \
    "      F:wheel:N         the wheel turns by N where the mouse is (120 a notch, away from you positive)\n" \
    "      F:key:K           key K goes down at F and up at F+4\n" \
    "      F:keydown:K       key K goes down and stays down (keyup: up); held SHIFT, CONTROL and MENU keys\n" \
    "                        count for the other events, as on a real keyboard\n" \
    "      F:close           a WM_CLOSE for the game's window (the game leaves it to DefWindowProcW, which\n" \
    "                        destroys the window: the game's own quit, PostQuitMessage on WM_DESTROY)\n" \
    "      on:TEXT           the events after it wait until a line the game logs (OutputDebugString) contains\n" \
    "                        TEXT; their F then counts from the frame that line came in (each on: waits for the\n" \
    "                        one before it)\n" \
    "    F is a number of presented frames (the event is due once F frames have been presented). X,Y are pixels\n" \
    "    of the game window's client area as live.exe sees it, 0,0 its top-left corner (the window's position on\n" \
    "    the screen is added when the message is made). X,Y@WxH gives them in a client area of W by H pixels,\n" \
    "    scaled to the real one then: Windows scales a live.exe that is not DPI aware, so a 3840x2160 window at\n" \
    "    150% is a 2560x1440 client area to it (each [input] line prints the size it had). K is a DirectInput\n" \
    "    key name without DIK_ (ESCAPE, SPACE, RETURN, A, 1, F1, LSHIFT, LCONTROL, LMENU, LEFT, NUMPADENTER,\n" \
    "    ...) or a DIK code (0x01). Each event reaches the game as its window message (from PeekMessageW) and in\n" \
    "    the DirectInput keyboard and mouse state, GetCursorPos and GetAsyncKeyState, which is how\n" \
    "    empire.retail.dll reads input. Example: the front end's Start Prologue button (its centre in a\n" \
    "    3840x2160 client area; 1920,2096, near its top edge, did not start the prologue), clicked 250 frames\n" \
    "    after the game has logged its first frame:\n" \
    "    --input \"on:TIME TO FIRST FRAME;250:click:1920,2118@3840x2160\"\n"

enum { INP_MOVE, INP_BUTTON, INP_WHEEL, INP_KEY, INP_CLOSE };
#define INP_EVENTS 256u
#define INP_TRIGGERS 32u
#define INP_TEXT 128u

typedef struct inp_event {
    uint64_t frame;   /* frames after its group started */
    uint32_t group;   /* 0: from the start; k: after the k-th on: */
    uint8_t kind;
    uint8_t code;     /* INP_BUTTON: 0 left, 1 right, 2 middle; INP_KEY: the DIK code */
    uint8_t down;
    int x, y, has_xy; /* client-area pixels */
    int ref_w, ref_h; /* X,Y@WxH: the client size X,Y are given in (0: the real one) */
    int wheel;
    int sent;
} inp_event;

typedef struct inp_state {
    inp_event ev[INP_EVENTS];
    uint32_t n;
    char trigger[INP_TRIGGERS][INP_TEXT];
    uint32_t ntrig;
    volatile LONG fired;                /* on: entries whose line has come */
    uint64_t start[INP_TRIGGERS + 1u];  /* the frame each group started at */
    int x, y;                           /* where the script put the mouse */
    uint8_t buttons;                    /* bit 0 left, 1 right, 2 middle */
    uint8_t keys[256];                  /* by DIK code: 0x80 held */
    LONG dx, dy, dz;                    /* motion and wheel no DirectInput read has taken yet */
} inp_state;

#define INP_KEY_NAME(k) {#k, DIK_##k}
static const struct { const char *name; uint8_t dik; } inp_key_names[] = {
    INP_KEY_NAME(ESCAPE), INP_KEY_NAME(1), INP_KEY_NAME(2), INP_KEY_NAME(3), INP_KEY_NAME(4), INP_KEY_NAME(5),
    INP_KEY_NAME(6), INP_KEY_NAME(7), INP_KEY_NAME(8), INP_KEY_NAME(9), INP_KEY_NAME(0), INP_KEY_NAME(MINUS),
    INP_KEY_NAME(EQUALS), INP_KEY_NAME(BACK), INP_KEY_NAME(TAB), INP_KEY_NAME(Q), INP_KEY_NAME(W), INP_KEY_NAME(E),
    INP_KEY_NAME(R), INP_KEY_NAME(T), INP_KEY_NAME(Y), INP_KEY_NAME(U), INP_KEY_NAME(I), INP_KEY_NAME(O),
    INP_KEY_NAME(P), INP_KEY_NAME(LBRACKET), INP_KEY_NAME(RBRACKET), INP_KEY_NAME(RETURN), INP_KEY_NAME(LCONTROL),
    INP_KEY_NAME(A), INP_KEY_NAME(S), INP_KEY_NAME(D), INP_KEY_NAME(F), INP_KEY_NAME(G), INP_KEY_NAME(H),
    INP_KEY_NAME(J), INP_KEY_NAME(K), INP_KEY_NAME(L), INP_KEY_NAME(SEMICOLON), INP_KEY_NAME(APOSTROPHE),
    INP_KEY_NAME(GRAVE), INP_KEY_NAME(LSHIFT), INP_KEY_NAME(BACKSLASH), INP_KEY_NAME(Z), INP_KEY_NAME(X),
    INP_KEY_NAME(C), INP_KEY_NAME(V), INP_KEY_NAME(B), INP_KEY_NAME(N), INP_KEY_NAME(M), INP_KEY_NAME(COMMA),
    INP_KEY_NAME(PERIOD), INP_KEY_NAME(SLASH), INP_KEY_NAME(RSHIFT), INP_KEY_NAME(MULTIPLY), INP_KEY_NAME(LMENU),
    INP_KEY_NAME(SPACE), INP_KEY_NAME(CAPITAL), INP_KEY_NAME(F1), INP_KEY_NAME(F2), INP_KEY_NAME(F3),
    INP_KEY_NAME(F4), INP_KEY_NAME(F5), INP_KEY_NAME(F6), INP_KEY_NAME(F7), INP_KEY_NAME(F8), INP_KEY_NAME(F9),
    INP_KEY_NAME(F10), INP_KEY_NAME(NUMLOCK), INP_KEY_NAME(SCROLL), INP_KEY_NAME(NUMPAD7), INP_KEY_NAME(NUMPAD8),
    INP_KEY_NAME(NUMPAD9), INP_KEY_NAME(SUBTRACT), INP_KEY_NAME(NUMPAD4), INP_KEY_NAME(NUMPAD5),
    INP_KEY_NAME(NUMPAD6), INP_KEY_NAME(ADD), INP_KEY_NAME(NUMPAD1), INP_KEY_NAME(NUMPAD2), INP_KEY_NAME(NUMPAD3),
    INP_KEY_NAME(NUMPAD0), INP_KEY_NAME(DECIMAL), INP_KEY_NAME(F11), INP_KEY_NAME(F12),
    INP_KEY_NAME(NUMPADENTER), INP_KEY_NAME(RCONTROL), INP_KEY_NAME(DIVIDE), INP_KEY_NAME(SYSRQ),
    INP_KEY_NAME(RMENU), INP_KEY_NAME(PAUSE), INP_KEY_NAME(HOME), INP_KEY_NAME(UP), INP_KEY_NAME(PRIOR),
    INP_KEY_NAME(LEFT), INP_KEY_NAME(RIGHT), INP_KEY_NAME(END), INP_KEY_NAME(DOWN), INP_KEY_NAME(NEXT),
    INP_KEY_NAME(INSERT), INP_KEY_NAME(DELETE), INP_KEY_NAME(LWIN), INP_KEY_NAME(RWIN), INP_KEY_NAME(APPS),
};

static int inp_active(const inp_state *s) { return s->n != 0u; }

/* A DIK code from a key name (DIK_ left off) or a hex code; -1 for neither. */
static int inp_key_code(const char *name) {
    size_t i;
    if (name[0] == '0' && (name[1] == 'x' || name[1] == 'X') && name[2] != '\0') {
        char *end;
        unsigned long v = strtoul(name + 2, &end, 16);
        return *end == '\0' && v >= 1u && v <= 0xffu ? (int)v : -1;
    }
    for (i = 0u; i < sizeof inp_key_names / sizeof inp_key_names[0]; ++i) {
        if (_stricmp(name, inp_key_names[i].name) == 0) return inp_key_names[i].dik;
    }
    return -1;
}

/* Scan code and extended bit of DIK code d as a key message's lParam carries them (0x10102450 decodes them back),
 * and its virtual key as wParam carries it: shift, control and alt without their side, as Windows sends them. */
static void inp_key_codes(uint8_t d, uint32_t *scan, uint32_t *ext, UINT *vk_side, UINT *vk) {
    *scan = d & 0x7fu;
    *ext = (d & 0x80u) != 0u;
    if (d == DIK_NUMLOCK) *ext = 1u;      /* 0x10102463: an extended 0x45 is NUMLOCK */
    else if (d == DIK_PAUSE) *ext = 0u;   /* 0x1010247a: a plain 0x45 is PAUSE */
    *vk_side = d == DIK_NUMLOCK ? VK_NUMLOCK : d == DIK_PAUSE ? VK_PAUSE
             : MapVirtualKeyW(*scan | (*ext ? 0xe000u : 0u), MAPVK_VSC_TO_VK_EX);
    switch (*vk_side) {
    case VK_LSHIFT: case VK_RSHIFT: *vk = VK_SHIFT; break;
    case VK_LCONTROL: case VK_RCONTROL: *vk = VK_CONTROL; break;
    case VK_LMENU: case VK_RMENU: *vk = VK_MENU; break;
    default: *vk = *vk_side; break;
    }
}

static const char *inp_add(inp_state *s, uint32_t group, uint64_t frame, int kind, int code, int down, int x, int y,
                           int has_xy, int wheel, const int *ref) {
    inp_event *e;
    if (s->n >= INP_EVENTS) return "more than 256 events";
    e = &s->ev[s->n++];
    memset(e, 0, sizeof *e);
    e->frame = frame;
    e->group = group;
    e->kind = (uint8_t)kind;
    e->code = (uint8_t)code;
    e->down = (uint8_t)down;
    e->x = x;
    e->y = y;
    e->has_xy = has_xy;
    e->wheel = wheel;
    if (ref != NULL) {
        e->ref_w = ref[0];
        e->ref_h = ref[1];
    }
    return NULL;
}

/* "X,Y" or "X,Y@WxH" (ref gets W and H, else 0 and 0). 1 if arg is one. */
static int inp_pos(const char *arg, int *x, int *y, int *ref) {
    char extra;
    ref[0] = ref[1] = 0;
    if (sscanf(arg, "%d,%d%c", x, y, &extra) == 2) return 1;
    return sscanf(arg, "%d,%d@%dx%d%c", x, y, &ref[0], &ref[1], &extra) == 4 && ref[0] > 0 && ref[1] > 0;
}

/* v given in a client size of ref pixels, in one of real pixels (rounded to the nearest). */
static int inp_scale(int v, int ref, LONG real) {
    int64_t n = (int64_t)v * real;
    if (ref <= 0 || real <= 0) return v;
    return (int)(n >= 0 ? (n + ref / 2) / ref : -((-n + ref / 2) / ref));
}

/* Adds the events of spec (the --input format, INP_USAGE) to s. NULL, or what is wrong; bad gets the entry. */
static const char *inp_parse(inp_state *s, const char *spec, char *bad, size_t badcap) {
    char *buf = _strdup(spec), *tok, *ctx = NULL;
    const char *err = NULL;
    uint32_t group = s->ntrig;
    if (buf == NULL) return "out of memory";
    for (tok = strtok_s(buf, ";", &ctx); tok != NULL && err == NULL; tok = strtok_s(NULL, ";", &ctx)) {
        static const struct { const char *op; int kind, code, down; } mouse_ops[] = {
            {"move", INP_MOVE, 0, 0}, {"down", INP_BUTTON, 0, 1}, {"up", INP_BUTTON, 0, 0},
            {"rdown", INP_BUTTON, 1, 1}, {"rup", INP_BUTTON, 1, 0}, {"mdown", INP_BUTTON, 2, 1},
            {"mup", INP_BUTTON, 2, 0},
        };
        char *op, *arg, *end, extra;
        unsigned long long frame;
        int x = 0, y = 0, n = 0, i, done = 0, ref[2] = {0, 0};
        while (*tok == ' ') ++tok;
        if (*tok == '\0') continue;
        snprintf(bad, badcap, "%s", tok);
        if (strncmp(tok, "on:", 3u) == 0) {
            if (tok[3] == '\0' || strlen(tok + 3) >= INP_TEXT) { err = "on: needs a text of 1 to 127 characters"; break; }
            if (s->ntrig >= INP_TRIGGERS) { err = "more than 32 on: entries"; break; }
            snprintf(s->trigger[s->ntrig++], INP_TEXT, "%s", tok + 3);
            group = s->ntrig;
            continue;
        }
        if (*tok < '0' || *tok > '9') { err = "an event starts with its frame"; break; }
        frame = strtoull(tok, &end, 10);
        if (*end != ':') { err = "an event starts with its frame"; break; }
        op = end + 1;
        arg = strchr(op, ':');
        if (arg != NULL) *arg++ = '\0';
        else arg = "";
        for (i = 0; i < (int)(sizeof mouse_ops / sizeof mouse_ops[0]); ++i) {
            if (strcmp(op, mouse_ops[i].op) == 0) {
                if (!inp_pos(arg, &x, &y, ref)) { err = "wants X,Y or X,Y@WxH"; break; }
                err = inp_add(s, group, frame, mouse_ops[i].kind, mouse_ops[i].code, mouse_ops[i].down, x, y, 1, 0, ref);
                done = 1;
                break;
            }
        }
        if (done || err != NULL) continue;
        if (strcmp(op, "click") == 0 || strcmp(op, "rclick") == 0) {
            int b = op[0] == 'r' ? 1 : 0;
            if (!inp_pos(arg, &x, &y, ref)) { err = "wants X,Y or X,Y@WxH"; break; }
            if ((err = inp_add(s, group, frame, INP_MOVE, 0, 0, x, y, 1, 0, ref)) == NULL
                && (err = inp_add(s, group, frame + 2u, INP_MOVE, 0, 0, x, y, 1, 0, ref)) == NULL
                && (err = inp_add(s, group, frame + 4u, INP_BUTTON, b, 1, x, y, 1, 0, ref)) == NULL) {
                err = inp_add(s, group, frame + 8u, INP_BUTTON, b, 0, x, y, 1, 0, ref);
            }
        } else if (strcmp(op, "wheel") == 0) {
            if (sscanf(arg, "%d%c", &n, &extra) != 1 || n == 0 || n < -32768 || n > 32767) {
                err = "wants a turn of -32768 to 32767, not 0";
                break;
            }
            err = inp_add(s, group, frame, INP_WHEEL, 0, 0, 0, 0, 0, n, NULL);
        } else if (strcmp(op, "close") == 0) {
            if (*arg != '\0') { err = "close takes no argument"; break; }
            err = inp_add(s, group, frame, INP_CLOSE, 0, 0, 0, 0, 0, 0, NULL);
        } else if (strcmp(op, "key") == 0 || strcmp(op, "keydown") == 0 || strcmp(op, "keyup") == 0) {
            int d = inp_key_code(arg);
            if (d < 0) { err = "unknown key (a DIK_ name without DIK_, or 0x01 to 0xff)"; break; }
            if (strcmp(op, "keyup") == 0) {
                err = inp_add(s, group, frame, INP_KEY, d, 0, 0, 0, 0, 0, NULL);
            } else if ((err = inp_add(s, group, frame, INP_KEY, d, 1, 0, 0, 0, 0, NULL)) == NULL && op[3] == '\0') {
                err = inp_add(s, group, frame + 4u, INP_KEY, d, 0, 0, 0, 0, 0, NULL);
            }
        } else {
            err = "unknown event";
        }
    }
    free(buf);
    return err;
}

/* Shift, control and alt as held when the key event e (NULL: none) has been applied. */
static void inp_mods(const inp_state *s, const inp_event *e, int *shift, int *ctrl, int *alt) {
    uint8_t k[256];
    memcpy(k, s->keys, sizeof k);
    if (e != NULL && e->kind == INP_KEY) k[e->code] = e->down ? 0x80u : 0u;
    *shift = ((k[DIK_LSHIFT] | k[DIK_RSHIFT]) & 0x80u) != 0u;
    *ctrl = ((k[DIK_LCONTROL] | k[DIK_RCONTROL]) & 0x80u) != 0u;
    *alt = ((k[DIK_LMENU] | k[DIK_RMENU]) & 0x80u) != 0u;
}

/* A line of the game's log came at frame cur: when it holds the next on: text, the events after that on: count from
 * cur. 1 if it did. */
static int inp_log(inp_state *s, const char *text, uint64_t cur) {
    uint32_t k = (uint32_t)s->fired;
    if (k >= s->ntrig || strstr(text, s->trigger[k]) == NULL) return 0;
    s->start[k + 1u] = cur;
    s->fired = (LONG)(k + 1u);
    return 1;
}

/* live.exe --stop-after SPEC[+SECONDS] (live_main.c): the run ends SECONDS (default 0, at most 86400) after the first
 * execution of a probe address (SPEC: 8 hex digits) or the first line of the game's log that holds TEXT (SPEC:
 * log:TEXT, 1 to 127 characters). SECONDS follows the last '+' when only digits follow it, so a TEXT that itself ends
 * in + and digits needs an explicit +SECONDS after it. NULL, or what is wrong. */
#define INP_STOP_USAGE \
    "  --stop-after SPEC[+S]  end the run cleanly S seconds (default 0) after SPEC: a probe address (8 hex digits,\n" \
    "                        one built into lifted.dll) is first executed, or (log:TEXT) the game first logs a line\n" \
    "                        holding TEXT. Example: --stop-after \"log:TIME TO FIRST FRAME+15\"\n"

typedef struct inp_stop_after {
    int is_log;          /* log:TEXT; otherwise a guest address */
    uint32_t addr;
    char text[INP_TEXT];
    uint32_t seconds;
} inp_stop_after;

static const char *inp_parse_stop_after(const char *spec, inp_stop_after *out) {
    const char *plus = strrchr(spec, '+');
    size_t n = strlen(spec);
    memset(out, 0, sizeof *out);
    if (plus != NULL && plus[1] != '\0' && strspn(plus + 1, "0123456789") == strlen(plus + 1)) {
        if (strlen(plus + 1) > 5u || strtoul(plus + 1, NULL, 10) > 86400ul) return "SECONDS: at most 86400";
        out->seconds = (uint32_t)strtoul(plus + 1, NULL, 10);
        n = (size_t)(plus - spec);
    }
    if (n >= 4u && strncmp(spec, "log:", 4u) == 0) {
        if (n == 4u || n - 4u >= INP_TEXT) return "log:TEXT needs a text of 1 to 127 characters";
        out->is_log = 1;
        memcpy(out->text, spec + 4, n - 4u);
        out->text[n - 4u] = '\0';
        return NULL;
    }
    if (n != 8u || strspn(spec, "0123456789abcdefABCDEF") < 8u) return "SPEC is a guest address (8 hex digits) or log:TEXT";
    out->addr = (uint32_t)strtoul(spec, NULL, 16); /* stops at the '+' */
    return NULL;
}

/* The line of a game log text that holds match (a pointer into text), into out (cut to cap - 1 characters). One
 * OutputDebugString text can hold several lines: the game's first-frame banner is a row of asterisks, the
 * "TIME TO FIRST FRAME" line and another row, after two newlines. */
static void inp_line_of(const char *text, const char *match, char *out, size_t cap) {
    const char *start = match;
    size_t n;
    while (start > text && start[-1] != '\n' && start[-1] != '\r') --start;
    n = (size_t)(match - start) + strcspn(match, "\r\n");
    if (n >= cap) n = cap - 1u;
    memcpy(out, start, n);
    out[n] = '\0';
}

/* The next scripted message due once cur frames have been presented, with its message in [wmin, wmax] (both 0:
 * any), as PeekMessageW gives it (hwnd and time left to the caller); origin is where the client area's top-left
 * corner is on the screen, client its size (what X,Y@WxH is scaled to). With remove it leaves the script, and the position, buttons, keys and motion it leaves
 * are what the DirectInput reads, GetCursorPos and GetAsyncKeyState report from then on. 0 if none is due. */
static int inp_next(inp_state *s, uint64_t cur, UINT wmin, UINT wmax, int remove, POINT origin, SIZE client,
                    MSG *out) {
    uint32_t i, fired = (uint32_t)s->fired;
    for (i = 0u; i < s->n; ++i) {
        inp_event *e = &s->ev[i];
        int x, y, shift, ctrl, alt;
        uint8_t buttons = s->buttons;
        UINT msg;
        WPARAM wp = 0u;
        LPARAM lp;
        if (e->sent) continue;
        if (e->group > fired) break; /* events are in script order: none after it is due either */
        if (cur < s->start[e->group] + e->frame) continue;
        x = e->has_xy ? inp_scale(e->x, e->ref_w, client.cx) : s->x;
        y = e->has_xy ? inp_scale(e->y, e->ref_h, client.cy) : s->y;
        inp_mods(s, e, &shift, &ctrl, &alt);
        lp = (LPARAM)(int32_t)(((uint32_t)(uint16_t)y << 16) | (uint16_t)x);
        if (e->kind == INP_CLOSE) {
            msg = WM_CLOSE;
            lp = 0;
        } else if (e->kind == INP_KEY) {
            uint32_t scan, ext;
            UINT vk_side, vk;
            inp_key_codes(e->code, &scan, &ext, &vk_side, &vk);
            msg = alt || vk == VK_MENU || vk == VK_F10 ? (e->down ? WM_SYSKEYDOWN : WM_SYSKEYUP)
                                                       : (e->down ? WM_KEYDOWN : WM_KEYUP);
            wp = vk;
            lp = (LPARAM)(int32_t)(1u | scan << 16 | ext << 24 | (alt ? 1u << 29 : 0u)
                                   | (e->down ? ((s->keys[e->code] & 0x80u) != 0u) << 30 : 3u << 30));
        } else {
            if (e->kind == INP_BUTTON) {
                static const UINT downs[3] = {WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN};
                static const UINT ups[3] = {WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP};
                buttons = e->down ? (uint8_t)(buttons | 1u << e->code) : (uint8_t)(buttons & ~(1u << e->code));
                msg = e->down ? downs[e->code] : ups[e->code];
            } else {
                msg = e->kind == INP_MOVE ? WM_MOUSEMOVE : WM_MOUSEWHEEL;
            }
            wp = (buttons & 1u ? MK_LBUTTON : 0u) | (buttons & 2u ? MK_RBUTTON : 0u) | (buttons & 4u ? MK_MBUTTON : 0u)
                 | (shift ? MK_SHIFT : 0u) | (ctrl ? MK_CONTROL : 0u);
            if (e->kind == INP_WHEEL) {
                /* WM_MOUSEWHEEL's lParam is a screen position, unlike the other mouse messages' */
                wp |= (WPARAM)(uint16_t)(int16_t)e->wheel << 16;
                lp = (LPARAM)(int32_t)(((uint32_t)(uint16_t)(origin.y + y) << 16) | (uint16_t)(origin.x + x));
            }
        }
        if ((wmin != 0u || wmax != 0u) && (msg < wmin || msg > wmax)) continue;
        memset(out, 0, sizeof *out);
        out->message = msg;
        out->wParam = wp;
        out->lParam = lp;
        out->pt.x = origin.x + x;
        out->pt.y = origin.y + y;
        if (remove) {
            e->sent = 1;
            if (e->kind == INP_KEY) {
                s->keys[e->code] = e->down ? 0x80u : 0u;
            } else if (e->kind != INP_CLOSE) {
                s->dx += x - s->x;
                s->dy += y - s->y;
                s->dz += e->wheel;
                s->x = x;
                s->y = y;
                s->buttons = buttons;
            }
        }
        return 1;
    }
    return 0;
}

/* What the script adds to a DirectInput keyboard read (c_dfDIKeyboard: 256 key bytes). */
static void inp_di_keyboard(const inp_state *s, uint8_t *state) {
    uint32_t i;
    for (i = 0u; i < 256u; ++i) state[i] |= s->keys[i];
}

/* What the script adds to a DirectInput mouse read of size bytes (DIMOUSESTATE 16, DIMOUSESTATE2 20): its motion and
 * wheel since the last read, which this one takes, and buttons 0-2. */
static void inp_di_mouse(inp_state *s, uint8_t *state, uint32_t size) {
    LONG v[3];
    uint32_t b;
    if (size < 16u) return;
    memcpy(v, state, sizeof v);
    v[0] += s->dx;
    v[1] += s->dy;
    v[2] += s->dz;
    memcpy(state, v, sizeof v);
    s->dx = s->dy = s->dz = 0;
    for (b = 0u; b < 3u; ++b) {
        if (s->buttons & 1u << b) state[12u + b] |= 0x80u;
    }
}

/* Whether the script holds virtual key vk: a mouse button, or a key that is vk (VK_SHIFT, VK_CONTROL and VK_MENU
 * for either side's key). */
static int inp_vk_down(const inp_state *s, int vk) {
    uint32_t d;
    if (vk == VK_LBUTTON || vk == VK_RBUTTON || vk == VK_MBUTTON) {
        return (s->buttons & (vk == VK_LBUTTON ? 1u : vk == VK_RBUTTON ? 2u : 4u)) != 0u;
    }
    for (d = 1u; d < 256u; ++d) {
        if (s->keys[d] & 0x80u) {
            uint32_t scan, ext;
            UINT vk_side, vk_any;
            inp_key_codes((uint8_t)d, &scan, &ext, &vk_side, &vk_any);
            if ((UINT)vk == vk_side || (UINT)vk == vk_any) return 1;
        }
    }
    return 0;
}

/* THE WINDOW IN FRONT. The game asks for the foreground itself: right after it shows its window (ShowWindow(SW_SHOW),
 * 0x100e9f7c) it calls 0x10115080, which is SetFocus and BringWindowToTop of the window (0x10115086, 0x1011508f); it
 * imports no SetForegroundWindow. Windows lets a program take the foreground only on the conditions
 * SetForegroundWindow's documentation lists: among them, that it was started by the foreground program or given the
 * right by it (AllowSetForegroundWindow), that it had the last input, or that no window has the foreground. A
 * program started from a console that is not the foreground window has none of them, so the game's window stays
 * behind the foreground one, is not activated, and the game is sent no WM_ACTIVATEAPP or WM_ACTIVATE.
 * inp_bring_to_front asks once more, with SetForegroundWindow, when the window is not the foreground one, and says
 * what Windows did. It changes nothing Windows would not allow: a refused call leaves the foreground where it was. */
typedef struct inp_front {
    int was_front; /* the window was the foreground one before */
    int front;     /* it is after the attempt */
    char cls[64];  /* else the class of the window that is ("" when no window is) */
    char exe[64];  /* and the file name of that window's program ("" when it cannot be asked) */
} inp_front;

static void inp_bring_to_front(HWND hwnd, inp_front *f) {
    HWND fg = GetForegroundWindow();
    memset(f, 0, sizeof *f);
    f->was_front = fg == hwnd;
    if (!f->was_front) {
        SetForegroundWindow(hwnd);
        fg = GetForegroundWindow();
    }
    f->front = fg == hwnd;
    if (!f->front && fg != NULL) {
        DWORD pid = 0u, n = MAX_PATH;
        char path[MAX_PATH];
        HANDLE p;
        GetClassNameA(fg, f->cls, (int)sizeof f->cls);
        GetWindowThreadProcessId(fg, &pid);
        p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (p != NULL) {
            if (QueryFullProcessImageNameA(p, 0u, path, &n)) {
                const char *base = strrchr(path, '\\');
                snprintf(f->exe, sizeof f->exe, "%s", base != NULL ? base + 1 : path);
            }
            CloseHandle(p);
        }
    }
}

/* The runner's line for it (after "window: "). */
static void inp_front_text(const inp_front *f, char *out, size_t cap) {
    if (f->was_front) {
        snprintf(out, cap, "the game's window has the foreground");
    } else if (f->front) {
        snprintf(out, cap, "the game's window has the foreground (given by SetForegroundWindow after the game's own "
                           "BringWindowToTop)");
    } else if (f->cls[0] == '\0') {
        snprintf(out, cap, "no window has the foreground and Windows did not give it to the game's window either");
    } else {
        snprintf(out, cap, "the foreground stays with a window of class \"%s\"%s%s: Windows refused the game's window "
                           "the foreground (SetForegroundWindow), so it is not active; this live.exe may not take the "
                           "foreground (it was not started from the foreground window, or its launcher did not pass "
                           "it the right)",
                 f->cls, f->exe[0] != '\0' ? " of " : "", f->exe);
    }
}
