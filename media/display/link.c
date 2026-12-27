// Linux guest half of the KernelWiz display link. Never run on the host.
#define _GNU_SOURCE
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xfixes.h>
#include <sys/io.h>
#include <sys/mman.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>

enum { W = 1152, H = 720, BYTES = W * H * 4, ID = 0x5740, FRAME = 0x5744, INPUT = 0x5748 };

static void key(Display *d, uint8_t byte) {
    static const KeySym special[] = { XK_Left, XK_Right, XK_Up, XK_Down,
        XK_Super_L, XK_Tab, XK_F1, XK_F2, XK_F3, XK_F4, XK_F4 };
    KeySym sym;
    if (byte >= 128 && byte <= 138) sym = special[byte - 128];
    else if (byte == 8) sym = XK_BackSpace;
    else if (byte == 9) sym = XK_Tab;
    else if (byte == 13) sym = XK_Return;
    else if (byte == 27) sym = XK_Escape;
    else if (byte == 127) sym = XK_Delete;
    else sym = byte;
    KeyCode code = XKeysymToKeycode(d, sym);
    if (!code) return;
    KeySym modifier = NoSymbol;
    if (byte == 133 || byte == 138) modifier = XK_Alt_L;
    else if ((byte >= 'A' && byte <= 'Z') || (byte && strchr("!@#$%^&*()_+{}:\"~|<>?", byte)))
        modifier = XK_Shift_L;
    if (modifier) XTestFakeKeyEvent(d, XKeysymToKeycode(d, modifier), True, 0);
    XTestFakeKeyEvent(d, code, True, 0);
    XTestFakeKeyEvent(d, code, False, 0);
    if (modifier) XTestFakeKeyEvent(d, XKeysymToKeycode(d, modifier), False, 0);
}

static int poll_input(Display *d) {
    static unsigned buttons;
    int changed = 0;
    for (int i = 0; i < 32; ++i) {
        uint32_t v = inl(INPUT);
        if (!v) break;
        changed = 1;
        if (v >> 31) {
            XTestFakeMotionEvent(d, 0, v & 4095, (v >> 12) & 4095, 0);
            unsigned next = (v >> 24) & 3;
            for (int b = 0; b < 2; ++b)
                if ((buttons ^ next) & (1u << b))
                    XTestFakeButtonEvent(d, b ? 3 : 1, (next >> b) & 1, 0);
            buttons = next;
        } else if (v >> 30) key(d, (uint8_t)v);
    }
    if (changed) XFlush(d);
    return changed;
}

static void cursor(Display *d, uint32_t *pixels) {
    XFixesCursorImage *img = XFixesGetCursorImage(d);
    if (!img) return;
    for (int y = 0; y < img->height; ++y) {
        int py = img->y - img->yhot + y;
        if (py < 0 || py >= H) continue;
        for (int x = 0; x < img->width; ++x) {
            int px = img->x - img->xhot + x;
            if (px < 0 || px >= W) continue;
            uint32_t rgba = img->pixels[y * img->width + x];
            if (rgba >> 24 >= 128) pixels[py * W + px] = rgba;
        }
    }
    XFree(img);
}

int main(void) {
    char cmd[2048];
    FILE *f = fopen("/proc/cmdline", "r");
    if (!f || !fgets(cmd, sizeof cmd, f) || !strstr(cmd, " oswiz.mode=desktop oswiz.link=1")) {
        fputs("KWL_LINK_DISABLED\n", stderr);
        return 1;
    }
    fclose(f);
    if (ioperm(ID, 12, 1) != 0 || inl(ID) != 0x4b575a31) {
        fputs("KWL_LINK_UNAVAILABLE\n", stderr);
        return 1;
    }
    Display *d = XOpenDisplay(NULL);
    int event, error, major, minor;
    if (!d || DisplayWidth(d, 0) != W || DisplayHeight(d, 0) != H ||
        !XTestQueryExtension(d, &event, &error, &major, &minor) ||
        !XFixesQueryExtension(d, &event, &error)) {
        fputs("KWL_LINK_X11_ERROR\n", stderr);
        return 1;
    }
    uint32_t *pixels = mmap(NULL, BYTES, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
    if (pixels == MAP_FAILED) return 1;
    fputs("KWL_LINK_READY\n", stderr);
    for (;;) {
        XImage *img = XGetImage(d, DefaultRootWindow(d), 0, 0, W, H, AllPlanes, ZPixmap);
        if (!img || img->bytes_per_line != W * 4 || img->bits_per_pixel != 32 ||
            img->byte_order != LSBFirst || img->red_mask != 0xff0000) {
            fputs("KWL_LINK_FORMAT_ERROR\n", stderr);
            return 1;
        }
        memcpy(pixels, img->data, BYTES);
        XDestroyImage(img);
        cursor(d, pixels);
        // Keep writes to the shared frame before the synchronous OUT.
        __asm__ volatile ("outl %0,%w1" : : "a" ((uint32_t)(uintptr_t)pixels), "d" (FRAME) : "memory");
        for (int i = 0; i < 12; ++i) {
            usleep(30000);
            if (poll_input(d)) break;
        }
    }
}
