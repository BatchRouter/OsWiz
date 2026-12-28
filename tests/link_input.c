// Host-only trace test. Compile with -O2 -ffunction-sections -Wl,--gc-sections.
// The guest entry point is discarded. No port access or X server is required.
#define _GNU_SOURCE
#include <assert.h>
#include <sys/io.h>
#include <stdint.h>

static uint32_t events[40];
static unsigned consumed;
#define inl(port) (assert((port) == INPUT), events[consumed++])
#define main guest_main
#include "../media/display/link.c"
#undef main

static char trace[64];
static unsigned count;

int XTestFakeMotionEvent(Display *d, int screen, int x, int y, unsigned long delay) {
    assert(!d && !screen && !delay && (x == 50 || x == 51) && y == 22);
    trace[count++] = x == 50 ? 'M' : 'D';
    return 1;
}

int XTestFakeButtonEvent(Display *d, unsigned button, Bool down, unsigned long delay) {
    assert(!d && !delay && (button == 1 || button == 3));
    trace[count++] = button == 1 ? (down ? 'L' : 'l') : (down ? 'R' : 'r');
    return 1;
}

KeyCode XKeysymToKeycode(Display *d, KeySym sym) {
    assert(!d && sym == 'a');
    return 'a';
}

int XTestFakeKeyEvent(Display *d, unsigned code, Bool down, unsigned long delay) {
    assert(!d && !delay && code == 'a');
    trace[count++] = down ? 'K' : 'k';
    return 1;
}

int XFlush(Display *d) {
    assert(!d);
    trace[count++] = '|';
    return 1;
}

int main(void) {
    const uint32_t p = 0x80000000u | (22 << 12) | 50, left = 1 << 24, right = 2 << 24;
    for (int i = 0; i < 31; ++i) events[i] = p;
    events[31] = p | left;
    events[32] = (p + 1) | left;
    events[33] = (p + 1) | left | right;
    events[34] = (p + 1) | right;
    events[35] = 0x40000000u | 'a';
    events[36] = p + 1;
    events[37] = (p + 1) | left;
    events[38] = p + 1;
    assert(poll_input(NULL) && consumed == 32);
    assert(poll_input(NULL) && consumed == 40);
    assert(!strcmp(trace, "ML|DRlKkDrLl|"));
}
