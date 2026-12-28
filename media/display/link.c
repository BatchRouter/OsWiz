// Linux guest half of the KernelWiz display link. Never run on the host.
#define _GNU_SOURCE
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xfixes.h>
#include <X11/extensions/Xdamage.h>
#include <sys/io.h>
#include <sys/mman.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

enum { W = 1152, H = 720, BYTES = W * H * 4, ID = 0x5740, FRAME = 0x5744,
       INPUT = 0x5748, SHAPE = 0x574c, V1 = 0x4b575a31, V2 = 0x4b575a32, SIDE = 64 };

static void key(Display *d, uint8_t byte) {
    static const KeySym special[] = { XK_Left, XK_Right, XK_Up, XK_Down,
        XK_Super_L, XK_Tab, XK_F1, XK_F2, XK_F3, XK_F4, XK_F4,
        XK_F5, XK_F6, XK_F7, XK_F8, XK_F9, XK_F10, XK_F11, XK_F12 };
    KeySym sym;
    if (byte >= 128 && (unsigned)(byte - 128) < sizeof special / sizeof *special)
        sym = special[byte - 128];
    else if (byte >= 128) return;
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
    static int last_x = -1, last_y = -1;
    int changed = 0;
    for (int i = 0; i < 32; ++i) {
        uint32_t v = inl(INPUT);
        if (!v) break;
        changed = 1;
        if (v >> 31) {
            int x = v & 4095, y = (v >> 12) & 4095;
            // Button-only SYN_REPORTs carry coordinates too. Do not send
            // another motion through the X server ahead of each edge.
            if ((x != last_x || y != last_y) && XTestFakeMotionEvent(d, 0, x, y, 0)) {
                last_x = x;
                last_y = y;
            }
            unsigned next = (v >> 24) & 3;
            for (int b = 0; b < 2; ++b)
                if ((buttons ^ next) & (1u << b))
                    XTestFakeButtonEvent(d, b ? 3 : 1, (next >> b) & 1, 0);
            buttons = next;
        } else if (v >> 30) {
            key(d, (uint8_t)v);
            // Keyboard shortcuts can warp the pointer or change focus.
            last_x = last_y = -1;
        }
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

static void send_page(int port, const void *address) {
    // Both buffers are page-aligned MAP_32BIT mappings. The monitor consumes
    // the bytes synchronously before resuming the guest after this OUT.
    __asm__ volatile ("outl %0,%w1" : : "a" ((uint32_t)(uintptr_t)address), "d" (port) : "memory");
}

static int send_cursor(Display *d, uint32_t *packet) {
    XFixesCursorImage *img = XFixesGetCursorImage(d);
    if (!img) return 0;
    // Keep the hotspot inside the crop even for oversized custom cursors.
    unsigned w = img->width > SIDE ? SIDE : img->width;
    unsigned h = img->height > SIDE ? SIDE : img->height;
    if (!w || !h || img->xhot >= img->width || img->yhot >= img->height) {
        XFree(img);
        return 0;
    }
    unsigned x = img->xhot < w ? 0 : img->xhot + 1U - w;
    unsigned y = img->yhot < h ? 0 : img->yhot + 1U - h;
    packet[0] = w | (h << 8) | ((img->xhot - x) << 16) | ((img->yhot - y) << 24);
    for (unsigned j = 0; j < h; ++j)
        for (unsigned i = 0; i < w; ++i)
            packet[1 + j*w + i] = img->pixels[(size_t)(y+j)*img->width + x+i];
    XFree(img);
    send_page(SHAPE, packet);
    return 1;
}

static int capture(Display *d, uint32_t *pixels, int x, int y, int w, int h) {
    if (x < 0 || y < 0 || w <= 0 || h <= 0 || x > W-w || y > H-h) return 0;
    XImage *img = XGetImage(d, DefaultRootWindow(d), x, y, w, h, AllPlanes, ZPixmap);
    if (!img || img->bytes_per_line != w * 4 || img->bits_per_pixel != 32 ||
        img->byte_order != LSBFirst || img->red_mask != 0xff0000 ||
        img->green_mask != 0xff00 || img->blue_mask != 0xff) {
        if (img) XDestroyImage(img);
        return 0;
    }
    if (w == W) memcpy(pixels + y*W, img->data, (size_t)h*W*4);
    else for (int j = 0; j < h; ++j)
        memcpy(pixels + (y+j)*W+x, img->data + j*img->bytes_per_line, (size_t)w*4);
    XDestroyImage(img);
    return 1;
}

static int update(Display *d, uint32_t *pixels, Damage damage, XserverRegion region, int full) {
    if (!damage) return capture(d, pixels, 0, 0, W, H);
    // Subtract before reading so paints racing the read cause a new event.
    XDamageSubtract(d, damage, None, full ? None : region);
    if (full) return capture(d, pixels, 0, 0, W, H);
    int count = 0;
    XRectangle *rects = XFixesFetchRegion(d, region, &count);
    int ok = rects && count > 0 && count <= 12;
    for (int i = 0; ok && i < count; ++i) {
        XRectangle r = rects[i];
        ok = capture(d, pixels, r.x, r.y, r.width, r.height);
    }
    if (rects) XFree(rects);
    return ok || capture(d, pixels, 0, 0, W, H);
}

static uint64_t millis(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

int main(void) {
    char cmd[2048];
    FILE *f = fopen("/proc/cmdline", "r");
    if (!f || !fgets(cmd, sizeof cmd, f) || !strstr(cmd, " oswiz.mode=desktop oswiz.link=1")) {
        fputs("KWL_LINK_DISABLED\n", stderr);
        return 1;
    }
    fclose(f);
    if (ioperm(ID, 16, 1) != 0) return 1;
    uint32_t version = V2;
    __asm__ volatile ("inl %w1,%0" : "+a" (version) : "d" (ID));
    if (version != V1 && version != V2) {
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
    uint32_t *packet = mmap(NULL, (1+SIDE*SIDE)*4, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
    if (pixels == MAP_FAILED || packet == MAP_FAILED) return 1;
    int damage_event = -1;
    Damage damage = None;
    XserverRegion region = None;
    Window root = DefaultRootWindow(d);
    if (version == V2) {
        XFixesSelectCursorInput(d, root, XFixesDisplayCursorNotifyMask);
        if (XDamageQueryExtension(d, &damage_event, &error)) {
            damage = XDamageCreate(d, root, XDamageReportNonEmpty);
            region = XFixesCreateRegion(d, NULL, 0);
        }
    }
    fputs("KWL_LINK_READY\n", stderr);
    fprintf(stderr, "KWL_LINK version=%d damage=%d\n", version == V2 ? 2 : 1, damage != None);
    int dirty = 1, shape = version == V2;
    uint64_t next = 0, refresh = 0;
    for (;;) {
        if (poll_input(d) && !damage) dirty = 1;
        while (XPending(d)) {
            XEvent e;
            XNextEvent(d, &e);
            if (damage && e.type == damage_event + XDamageNotify) dirty = 1;
            if (version == V2 && e.type == event + XFixesCursorNotify) shape = 1;
        }
        uint64_t now = millis();
        if ((dirty && now >= next) || now >= refresh) {
            if (!update(d, pixels, damage, region, now >= refresh)) {
                fputs("KWL_LINK_FORMAT_ERROR\n", stderr);
                return 1;
            }
            if (version == V1) cursor(d, pixels);
            // Service edges queued during XGetImage before the synchronous
            // monitor copy. Damage tracks subsequent paints independently.
            if (damage) poll_input(d);
            send_page(FRAME, pixels);
            // A capture can itself take hundreds of milliseconds under TCG.
            // Always leave a gap for input and for the apps to make progress.
            uint64_t done = millis();
            if (now >= refresh) refresh = done + (damage ? 4000 : 125);
            dirty = 0;
            next = done + (damage ? 65 : 33);
        }
        if (shape) shape = !send_cursor(d, packet);
        usleep(8000);
    }
}
