// Opt-in VLC viewer. Only playback commands cross the local socket.
#define _POSIX_C_SOURCE 200809L
#include "../integration/wiz_header.h"
#include <X11/XKBlib.h>
#include <X11/keysym.h>
#include <errno.h>
#include <inttypes.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

enum { WIDTH = 960, HEIGHT = 540, PIXELS = WIDTH * HEIGHT * 4 };
#ifdef OW_VIDEO_MAC
static const char title[] = "VLC media player (macOS)";

// The diskless Xvfb lab has no window manager or resizes. Read back the
// actual X drawable after each paint, independently of protocol parsing.
static int observe(struct wiz_header *bar, unsigned char seen[WIDTH]) {
    XImage *row = XGetImage(bar->d, bar->window, 0, WIZ_HEADER_HEIGHT + 24,
                            WIDTH, 1, AllPlanes, ZPixmap);
    if (!row) return -1;
    int start = -1, count = 0, valid = 1;
    for (int i = 0; i < WIDTH; ++i) {
        unsigned long c = XGetPixel(row, i, 0);
        unsigned long r = c >> 16 & 255, g = c >> 8 & 255, b = c & 255;
        if (r >= 200 && g >= 200 && b >= 200) {
            if (start < 0) start = i;
            if (i != start + count) valid = 0;
            ++count;
        } else if (r >= 48 || g >= 48 || b >= 48) valid = 0;
    }
    XDestroyImage(row);
    if (!valid || count != 48 || start < 0) return -1;
    int fresh = !seen[start];
    seen[start] = 1;
    return fresh;
}
#else
static const char title[] = "VLC media player (Windows)";
#endif

struct viewer {
    struct wiz_header bar;
    XImage *image;
    Atom protocols, close;
    int pause, space_down;
    int64_t closing;
};

static int64_t millis(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(1);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static void open_window(struct viewer *v) {
    Display *d = v->bar.d;
    int sx = (DisplayWidth(d, DefaultScreen(d)) - WIDTH) / 2;
    int sy = (DisplayHeight(d, DefaultScreen(d)) - HEIGHT - WIZ_HEADER_HEIGHT) / 2;
    Window w = XCreateSimpleWindow(d, DefaultRootWindow(d), sx > 0 ? sx : 0, sy > 0 ? sy : 0,
                                   WIDTH, HEIGHT + WIZ_HEADER_HEIGHT, 0, 0, 0);
#ifdef OW_VIDEO_MAC
    XClassHint cls = {"oswiz-mac-vlc", "OsWizMacVLC"};
#else
    XClassHint cls = {"oswiz-win-vlc", "OsWizWinVLC"};
#endif
    XSizeHints hints = {.flags = PMinSize, .min_width = 360,
                        .min_height = WIZ_HEADER_HEIGHT + 1};
#ifndef OW_VIDEO_MAC
    hints.flags |= PPosition;
    hints.x = sx > 0 ? sx : 0;
    hints.y = sy > 0 ? sy : 0;
#endif
    XStoreName(d, w, title);
    XSetClassHint(d, w, &cls);
    XSetWMNormalHints(d, w, &hints);
    v->protocols = XInternAtom(d, "WM_PROTOCOLS", False);
    v->close = XInternAtom(d, "WM_DELETE_WINDOW", False);
    XSetWMProtocols(d, w, &v->close, 1);
    XkbSetDetectableAutoRepeat(d, True, NULL);
    XSelectInput(d, w, WIZ_HEADER_EVENTS | KeyPressMask | KeyReleaseMask);
    wiz_init(&v->bar, d, w, title, v->image);
    XMapWindow(d, w);
}

static void events(struct viewer *v) {
    Display *d = v->bar.d;
    while (XPending(d)) {
        XEvent e;
        XNextEvent(d, &e);
        if (e.xany.window != v->bar.window || wiz_event(&v->bar, v->image, &e))
            continue;
        if (e.type == ClientMessage && e.xclient.message_type == v->protocols &&
            e.xclient.format == 32 && (Atom)e.xclient.data.l[0] == v->close) {
            if (!v->closing) v->closing = millis() + 2000;
        } else if (e.type == ButtonPress) {
            // wiz_event consumes header, letterbox and non-left clicks.
            v->pause = 1;
        } else if ((e.type == KeyPress || e.type == KeyRelease) &&
                   XLookupKeysym(&e.xkey, 0) == XK_space) {
            if (e.type == KeyPress && !v->space_down) v->pause = 1;
            v->space_down = e.type == KeyPress;
        } else if (e.type == FocusOut) {
            v->space_down = 0;
        }
    }
    XFlush(d);
}

// Keep servicing the window even when a frame is split across many reads.
static int receive(struct viewer *v, int fd, unsigned char *dst, size_t left) {
    struct pollfd fds[] = {{fd, POLLIN, 0}, {ConnectionNumber(v->bar.d), POLLIN, 0}};
    while (left) {
        if (v->bar.window) events(v);
        int timeout = v->closing ? (int)(v->closing - millis()) : 120000;
        if (timeout <= 0) return -1;
        int n = poll(fds, v->bar.window ? 2 : 1, timeout);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0 || (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL))) return -1;
        if (!fds[0].revents) continue;
        ssize_t got = recv(fd, dst, left, MSG_DONTWAIT);
        if (got < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (got <= 0) return -1;
        dst += got;
        left -= (size_t)got;
    }
    return 0;
}

static int command(int fd, const char *word) {
    for (size_t sent = 0; sent < 4;) {
        ssize_t n = send(fd, word + sent, 4 - sent, MSG_NOSIGNAL | MSG_DONTWAIT);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

static uint32_t le16(const unsigned char *p) {
    return p[0] | ((uint32_t)p[1] << 8);
}

static int unpack(struct viewer *v, int fd, unsigned char *back) {
    unsigned char buf[16384];
    if (receive(v, fd, buf, 4)) return 1;
    uint32_t left = le16(buf) | (le16(buf + 2) << 16);
    if (left > PIXELS || left % 4) return 1;
    size_t dst = 0;
    while (left) {
        size_t n = left < sizeof buf ? left : sizeof buf;
        if (receive(v, fd, buf, n)) return 1;
        left -= n;
        for (size_t i = 0; i < n; i += 4) {
            size_t count = 1u + buf[i + 3];
            if (count > (PIXELS - dst) / 4) return 1;
            buf[i + 3] = 0;
            for (; count; --count, dst += 4) memcpy(back + dst, buf + i, 4);
        }
    }
    return dst != PIXELS;
}

static int play(struct viewer *v, int fd, unsigned char **back) {
    uint32_t frames = 0;
#ifdef OW_VIDEO_MAC
    int positions = 0;
    unsigned char seen[WIDTH] = {0};
#endif
    if (command(fd, "PLAY")) return 1;
    for (;;) {
        unsigned char h[12];
        if (receive(v, fd, h, sizeof h)) return 1;
        uint32_t seq = le16(h + 4) | (le16(h + 6) << 16);
        uint32_t width = le16(h + 8), height = le16(h + 10);
        if (!seq || seq != frames + 1 || seq > 10001) return 1;
        if (!memcmp(h, "WZVE", 4) && !width && !height) break;
        if (seq > 10000) return 1;
        if (width != WIDTH || height != HEIGHT) return 1;
        if (!memcmp(h, "WZVR", 4)) {
            if (unpack(v, fd, *back)) return 1;
        } else if (memcmp(h, "WZV1", 4) || receive(v, fd, *back, PIXELS)) return 1;

        // Expose must never blit a partially received frame.
        unsigned char *old = (unsigned char *)v->image->data;
        v->image->data = (char *)*back;
        *back = old;
        if (!frames) open_window(v);
        wiz_paint(&v->bar, v->image, 0, 0, WIDTH, HEIGHT);
        events(v);
        frames = seq;
#ifdef OW_VIDEO_MAC
        int fresh = observe(&v->bar, seen);
        if (fresh < 0) return 1;
        positions += fresh;
        v->pause = 0;
#endif
        if (frames == 1) puts("OW_VIDEO_SURFACE_FIRST");
        if (!(frames % 30)) printf("OW_VIDEO_SURFACE_FRAME frames=%" PRIu32 "\n", frames);
        if (command(fd, v->closing ? "STOP" : v->pause ? "PAUS" : "NEXT")) return 1;
        if (v->closing) break;
        v->pause = 0;
    }
    if (!frames) return 1;
    printf("OW_VIDEO_SURFACE_END frames=%" PRIu32 "\n", frames);
#ifdef OW_VIDEO_MAC
    if (positions < 2) return 1;
    printf("OW_VIDEO_VERIFIED positions=%d\n", positions);
#endif
    return 0;
}

int main(int argc, char **argv) {
    (void)argv;
    if (argc != 1) return 2;
    setvbuf(stdout, NULL, _IOLBF, 0);
    Display *d = XOpenDisplay(NULL);
    if (!d) return 1;
    struct viewer v = {.bar.d = d};
    XImage *im = v.image = wiz_image(&v.bar, WIDTH, HEIGHT);
    unsigned char *back = malloc(PIXELS);
#ifdef OW_VIDEO_SURFACE_TEST
    struct sockaddr_un addr = {.sun_family = AF_UNIX, .sun_path = "./video.sock"};
#else
    struct sockaddr_un addr = {.sun_family = AF_UNIX, .sun_path = "/run/wiz/video.sock"};
#endif
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    int result = 1;
    if (back && im->bits_per_pixel == 32 && im->byte_order == LSBFirst &&
        im->red_mask == 0xff0000 && im->green_mask == 0xff00 && im->blue_mask == 0xff &&
        fd >= 0 && !connect(fd, (struct sockaddr *)&addr, sizeof addr))
        result = play(&v, fd, &back);
    if (result) fputs("OW_VIDEO_SURFACE_ERROR\n", stderr);
    if (fd >= 0) close(fd);
    free(back);
    XDestroyImage(im);
    wiz_destroy(&v.bar);
    XCloseDisplay(d);
    return result;
}
