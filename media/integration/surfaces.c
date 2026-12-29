// Native controls (WZF1), classic Notepad (WZN1), or up to four app clients (WZA1, WZL1/2/3).
#define _POSIX_C_SOURCE 200809L
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef OSWIZ_WIZ_HEADER
#include "wiz_header.h"
#endif

enum { WIDTH = 320, HEIGHT = 176, HEADER = 12, LABEL = 48, RECT = 8,
       MAX_WIDTH = 960, MAX_RESIZE_WIDTH = 1152, MAX_HEIGHT = 640, MAX_WINDOWS = 4, MAX_PENDING = 256 };
enum protocol { UNKNOWN, CONTROLS, NOTEPAD, APPS };
struct surface {
    Window window;
    XImage *image;
#ifdef OSWIZ_WIZ_HEADER
    struct wiz_header bar;
#endif
    int opening, mapped, closing, closed;
    int read_only, resizable, resizing, resize_needed;
    unsigned target_w, target_h;
    unsigned long resize_serial;
    uint32_t checksum;
};
static struct surface windows[MAX_WINDOWS];
static enum protocol mode;
static unsigned count, initialized, closed;
static int launcher = -1;
static int resize_launcher, about_launcher;
static struct sockaddr_un launch_addr = {.sun_family = AF_UNIX};
// A launch, patch, resize or close must match the oldest outstanding input, even when
// the user switches windows before a previous response arrives.
static struct request { unsigned id, op, a, b; } pending[MAX_PENDING];
static unsigned first, queued;
static Display *display;
static Window root;
static Atom protocols, delete_window;

static unsigned word(const unsigned char *p) {
    return p[0] | (unsigned)p[1] << 8;
}

static void paint(struct surface *s, int report, int x, int y, unsigned w, unsigned h) {
    if (!s->mapped) return;
    // An empty patch still completes an input request and reports its checksum.
    if (w && h) {
#ifdef OSWIZ_WIZ_HEADER
        wiz_paint(&s->bar, s->image, x, y, w, h);
#else
        XPutImage(display, s->window, DefaultGC(display, DefaultScreen(display)),
                  s->image, x, y, x, y, w, h);
#endif
    }
    if (report) {
        int root_x, root_y;
        Window child;
        int ox = 0, oy = 0, width = s->image->width, height = s->image->height;
#ifdef OSWIZ_WIZ_HEADER
        ox = s->bar.x;
        oy = s->bar.y;
        width = s->bar.w;
        height = s->bar.h;
#endif
        if (XTranslateCoordinates(display, s->window, root, ox, oy, &root_x, &root_y, &child))
            printf("KWL_SURFACE_FRAME id=%td x=%d y=%d width=%d height=%d checksum=%08x\n",
                   s - windows + 1, root_x, root_y, width, height, s->checksum);
    }
}

static XImage *new_image(int w, int h) {
    int screen = DefaultScreen(display);
    XImage *im = XCreateImage(display, DefaultVisual(display, screen),
                             DefaultDepth(display, screen), ZPixmap, 0, NULL,
                             w, h, 32, 0);
    if (!im || im->bits_per_pixel != 32 || im->byte_order != LSBFirst ||
        im->bytes_per_line != w * 4 || im->red_mask != 0xff0000 ||
        im->green_mask != 0xff00 || im->blue_mask != 0xff ||
        !(im->data = malloc((size_t)w * h * 4))) {
        if (im) XDestroyImage(im);
        return NULL;
    }
    return im;
}

static int create_window(struct surface *s, int w, int h, const unsigned char *label) {
    unsigned id = (unsigned)(s - windows) + 1;
    char app_title[96], app_name[32], app_class[32];
    int x = id == 1 ? 196 : 636, y = 252;
    int edit = s == windows;
    XClassHint cls = { edit ? "oswiz-edit" : "oswiz-list",
                       edit ? "OsWizWinEdit" : "OsWizWinList" };
    const char *title = edit ? "Windows - Edit" : "Windows - List";
    if (mode == APPS) {
        snprintf(app_name, sizeof app_name, "oswiz-win-app-%u", id);
        snprintf(app_class, sizeof app_class, "OsWizWinApp%u", id);
        snprintf(app_title, sizeof app_title, "%.*s (Windows)", LABEL, (const char *)label);
        title = app_title;
        cls.res_name = app_name;
        cls.res_class = app_class;
        if (count > 2) {
            x = id % 2 ? 80 : 620;
            y = id <= 2 ? 80 : 376;
        }
        if (x + w > 1136) x = 1136 - w;
        if (y + h > 656) y = 656 - h;
    } else if (mode == NOTEPAD) {
        title = "Notepad (Windows VM) - Temporary";
        cls.res_name = "oswiz-notepad";
        cls.res_class = "OsWizWinNotepad";
    }
    int outer_w = w, outer_h = h;
#ifdef OSWIZ_WIZ_HEADER
    outer_w = wiz_width(w);
    outer_h += WIZ_HEADER_HEIGHT;
    if (x + outer_w > 1136) x = 1136 - outer_w;
    if (y + outer_h > 656) y = outer_h < 656 ? 656 - outer_h : 0;
    XSizeHints hints = { .flags = USPosition | PMinSize, .x = x, .y = y,
                         .min_width = wiz_width(1), .min_height = WIZ_HEADER_HEIGHT + 1 };
#else
    XSizeHints hints = { .flags = USPosition | PMinSize | PMaxSize,
                         .x = x, .y = y,
                         .min_width = w, .max_width = w,
                         .min_height = h, .max_height = h };
#endif
    if (s->resizable) {
        hints.min_height = outer_h;
#ifndef OSWIZ_WIZ_HEADER
        hints.max_width = MAX_RESIZE_WIDTH;
        hints.max_height = MAX_HEIGHT;
#endif
        s->target_w = w;
        s->target_h = h;
    }
    s->image = new_image(w, h);
    if (!s->image) return -1;
    s->window = XCreateSimpleWindow(display, root, hints.x, hints.y, outer_w, outer_h, 0, 0, 0);
    XSetWMNormalHints(display, s->window, &hints);
    XSetClassHint(display, s->window, &cls);
    XStoreName(display, s->window, title);
    XChangeProperty(display, s->window, XInternAtom(display, "_NET_WM_NAME", False),
                    XInternAtom(display, "UTF8_STRING", False), 8, PropModeReplace,
                    (const unsigned char *)title, (int)strlen(title));
    XSetWMProtocols(display, s->window, &delete_window, 1);
    long events = ExposureMask | StructureNotifyMask |
                  (mode == APPS ? KeyPressMask | ButtonPressMask : edit ? KeyPressMask : ButtonPressMask);
#ifdef OSWIZ_WIZ_HEADER
    events |= WIZ_HEADER_EVENTS;
    // Keep the full source and document description in the task switcher.
    // Use the short display name in the shared frame, even on a narrow editor.
    char caption[96];
    if (mode == APPS) {
        snprintf(caption, sizeof caption, "%.*s", LABEL, (const char *)label);
        char expected[48];
        snprintf(expected, sizeof expected, "Notepad - Temporary %u", id);
        if (!strcmp(caption, expected))
            snprintf(caption, sizeof caption, "Notepad %u", id);
        title = caption;
    } else if (mode == NOTEPAD) title = "Notepad";
    if (wiz_init(&s->bar, display, s->window, title, s->image)) return -1;
    // Native editor pixels stay 1:1. Fill any spare margin with the
    // editor's own paper colour instead of stretching its glyphs.
    if (mode == NOTEPAD || (mode == APPS && !strncmp(title, "Notepad", 7))) {
        const unsigned char *rgb = label + (mode == APPS ? LABEL : 0);
        XSetWindowBackground(display, s->window, rgb[0] | (rgb[1] << 8) | (rgb[2] << 16));
    }
#endif
    XSelectInput(display, s->window, events);
    XMapWindow(display, s->window);
    return 0;
}

static int valid_label(const unsigned char *label) {
    if (!label[0]) return 0;
    int ended = 0;
    for (unsigned i = 0; i < LABEL; ++i) {
        if (!label[i]) ended = 1;
        else if (ended || label[i] < 32 || label[i] > 126) return 0;
    }
    return 1;
}

static int start_launcher(void) {
    const char *dir = getenv("XDG_RUNTIME_DIR");
    struct stat st;
    if (!dir || dir[0] != '/' || lstat(dir, &st) || !S_ISDIR(st.st_mode) ||
        st.st_uid != geteuid() || (st.st_mode & 07777) != 0700) return -1;
    int len = snprintf(launch_addr.sun_path, sizeof launch_addr.sun_path,
                       "%s/%s", dir, about_launcher ? "oswiz-launch3.sock" : "oswiz-launch.sock");
    if (len < 0 || (size_t)len >= sizeof launch_addr.sun_path) return -1;
    int sock = socket(AF_UNIX, SOCK_DGRAM, 0);
    if (sock < 0) return -1;
    // Never unlink an existing endpoint belonging to another viewer.
    mode_t previous = umask(0177);
    int status = bind(sock, (struct sockaddr *)&launch_addr, sizeof launch_addr);
    umask(previous);
    if (status) { close(sock); return -1; }
    launcher = sock;
    if (chmod(launch_addr.sun_path, 0600)) return -1;
    mode = APPS;
    count = MAX_WINDOWS;
    puts("KWL_LAUNCHER_READY");
    return 0;
}

// Keep incomplete frames separate so Expose repaints the last good image.
// Read exactly one bounded header, optional descriptor or pixel body per poll.
static int receive_frame(int fd) {
    static unsigned char frame[HEADER + LABEL + MAX_RESIZE_WIDTH * MAX_HEIGHT * 4];
    static size_t have, need = HEADER;
    ssize_t n = recv(fd, frame + have, need - have, 0);
    if (n < 0 && errno == EINTR) return 0;
    if (n <= 0) return -1;
    have += (size_t)n;
    if (have < need) return 0;
    unsigned id = word(frame + 4), w = word(frame + 6), h = word(frame + 8);
    unsigned flags = word(frame + 10), op = flags >> 8;
    // GuestWiz sends this only after a requested Windows shutdown. A raw
    // disconnect, truncated frame or missing reply remains a stream error.
    if (!memcmp(frame, "WZE1", 4)) {
        if (launcher < 0 || have != HEADER || queued || id || w || h || flags) return -1;
        puts("KWL_LAUNCHER_ENDED");
        return 1;
    }
    if (!memcmp(frame, "WZL1", 4) || !memcmp(frame, "WZL2", 4) || !memcmp(frame, "WZL3", 4)) {
        unsigned resize = frame[3] != '1', about = frame[3] == '3';
        if (mode || id || w != (about ? 7u : 3u) || h != resize || flags) return -1;
        resize_launcher = resize;
        about_launcher = about;
        have = 0;
        return start_launcher();
    }
    enum protocol kind = !memcmp(frame, "WZF1", 4) ? CONTROLS :
                         !memcmp(frame, "WZN1", 4) ? NOTEPAD :
                         !memcmp(frame, "WZA1", 4) ? APPS : UNKNOWN;
    unsigned total = kind == APPS ? flags & 255 : kind == NOTEPAD ? 1 : 2;
    if (!kind || (mode && (mode != kind || count != total)) ||
        total < 1 || total > MAX_WINDOWS || id < 1 || id > total ||
        (kind != APPS && flags)) return -1;
    mode = kind;
    count = total;
    struct surface *s = &windows[id - 1];
    if (s->closed) return -1;
    unsigned x = 0, y = 0, pw = w, ph = h, offset = HEADER;
    if (kind == APPS) {
        if (op == 1 || op == 4) {
            if (launcher >= 0) {
                if (!queued || pending[first].id != id || pending[first].op != 4 ||
                    !s->opening || s->image) return -1;
            } else if (op != 1 || id != initialized + 1) return -1;
            if (op == 4) {
                if (w || h) return -1;
                s->opening = 0;
                printf("KWL_LAUNCH_FAILED id=%u\n", id);
                goto complete;
            }
            if (!w || !h || w > MAX_WIDTH || h > MAX_HEIGHT) return -1;
            if (s->resizable && (w != WIDTH || h != HEIGHT)) return -1;
            offset += LABEL;
            if (have == HEADER) { need = offset; return 0; }
            if (!valid_label(frame + HEADER)) return -1;
        } else if (op == 5 || op == 6) {
            if (!s->resizable || !s->resizing || !s->image || !queued ||
                pending[first].id != id || pending[first].op != 5) return -1;
            if (op == 6) {
                if (w != (unsigned)s->image->width || h != (unsigned)s->image->height) return -1;
                s->resizing = 0;
                if (s->target_w == pending[first].a && s->target_h == pending[first].b)
                    s->resize_needed = 0;
#ifdef OSWIZ_WIZ_HEADER
                if (!s->resize_needed && s->bar.pending_width) {
                    s->bar.pending_width = 0;
                    wiz_layout(&s->bar, s->image, s->bar.width, s->bar.height);
                    paint(s, 0, 0, 0, w, h);
                    s->resize_serial = NextRequest(display) - 1;
                }
#endif
                printf("KWL_SURFACE_RESIZE_REFUSED id=%u width=%u height=%u\n", id, w, h);
                goto complete;
            }
            if (w != pending[first].a || h != pending[first].b ||
                w < WIDTH || h < HEIGHT || w > MAX_RESIZE_WIDTH || h > MAX_HEIGHT) return -1;
        } else {
            if ((launcher < 0 && initialized != count) || !s->image || !queued || pending[first].id != id ||
                pending[first].op == 5 ||
                op != (pending[first].op == 3 ? 3u : 2u)) return -1;
            if (op == 3) {
                if (w || h) return -1;
            } else {
                if (w != (unsigned)s->image->width || h != (unsigned)s->image->height) return -1;
                offset += RECT;
                if (have == HEADER) { need = offset; return 0; }
                x = word(frame + HEADER);
                y = word(frame + HEADER + 2);
                pw = word(frame + HEADER + 4);
                ph = word(frame + HEADER + 6);
                if (x + pw > w || y + ph > h ||
                    ((!pw || !ph) && (x || y || pw || ph))) return -1;
            }
        }
    } else if ((w || h) && (w != WIDTH || h != HEIGHT)) return -1;

    if (!w && !h) {
        if (!s->closing) return -1;
        XDestroyWindow(display, s->window);
        XSync(display, False);
#ifdef OSWIZ_WIZ_HEADER
        wiz_destroy(&s->bar);
#endif
        XDestroyImage(s->image);
        *s = (struct surface){0};
        if (launcher < 0) {
            s->closed = 1;
            ++closed;
        }
        printf("KWL_SURFACE_CLOSED id=%u\n", id);
    } else {
        need = offset + (size_t)pw * ph * 4;
        if (have < need) return 0;
        if (!s->image) {
            if (create_window(s, (int)w, (int)h, frame + HEADER)) return -1;
            s->opening = 0;
            if (launcher < 0) ++initialized;
        } else if (op == 5) {
            XImage *next = new_image(w, h);
            if (!next) return -1;
            XDestroyImage(s->image);
            s->image = next;
            s->resizing = 0;
#ifdef OSWIZ_WIZ_HEADER
            // Recompute the viewport in the existing X window. Never request
            // another X resize in response to a provider acknowledgement.
            s->bar.pending_width = (w != s->target_w || h != s->target_h) ? (int)s->target_w : 0;
            wiz_layout(&s->bar, next, s->bar.width, s->bar.height);
#endif
        }
        for (unsigned row = 0; row < ph; ++row)
            memcpy(s->image->data + ((y + row) * w + x) * 4,
                   frame + offset + row * pw * 4, pw * 4);
        if (pw) {
            const unsigned char *pixels = (const unsigned char *)s->image->data;
            s->checksum = 2166136261u;
            for (size_t i = 0; i < (size_t)w * h * 4; ++i)
                s->checksum = (s->checksum ^ pixels[i]) * 16777619u;
        }
        paint(s, 1, x, y, pw, ph);
        if (op == 5) {
            // Button presses can already be queued on the X connection when
            // the last pixel arrives. Reject presses predating this repaint.
            s->resize_serial = NextRequest(display) - 1;
            printf("KWL_SURFACE_RESIZED id=%u width=%u height=%u\n", id, w, h);
        }
    }
complete:
    if (kind == APPS && (op != 1 || launcher >= 0)) {
        first = (first + 1) % MAX_PENDING;
        --queued;
    }
    have = 0;
    need = HEADER;
    return 0;
}

static int send_request(int fd, unsigned id, unsigned op, unsigned a, unsigned b) {
    if (mode == APPS) {
        if (queued == MAX_PENDING) return -1;
        pending[(first + queued++) % MAX_PENDING] = (struct request){ id, op, a, b };
    }
    unsigned char msg[8] = { id, 0, op, 0, a, a >> 8, b, b >> 8 };
    for (size_t sent = 0; sent < sizeof msg;) {
        ssize_t n = send(fd, msg + sent, sizeof msg - sent, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

static int handle_launch(int fd) {
    unsigned char msg[2];
    ssize_t n = recv(launcher, msg, sizeof msg, 0);
    if (n < 0) return errno == EINTR ? 0 : -1;
    if (n != 1 || msg[0] < '1' || msg[0] > (about_launcher ? '3' : '2') || queued == MAX_PENDING) return 0;
    for (unsigned i = 0; i < MAX_WINDOWS; ++i) {
        struct surface *s = &windows[i];
        if (s->opening || s->image) continue;
        s->opening = 1;
        s->read_only = msg[0] == '3';
        s->resizable = resize_launcher && msg[0] == '1';
        return send_request(fd, i + 1, 4, msg[0] - '0', 0);
    }
    return 0;
}

static void configure_editor(struct surface *s, int w, int h) {
#ifdef OSWIZ_WIZ_HEADER
    h -= WIZ_HEADER_HEIGHT;
    // The initial narrow editor has a 20px margin on either side.
    if (w == wiz_width(WIDTH) && h == HEIGHT) w = WIDTH;
#endif
    unsigned width = w < WIDTH ? WIDTH : w > MAX_RESIZE_WIDTH ? MAX_RESIZE_WIDTH : w;
    unsigned height = h < HEIGHT ? HEIGHT : h > MAX_HEIGHT ? MAX_HEIGHT : h;
    if (s->target_w == width && s->target_h == height) return;
    s->target_w = width;
    s->target_h = height;
#ifdef OSWIZ_WIZ_HEADER
    s->bar.pending_width = (width != (unsigned)s->image->width ||
                            height != (unsigned)s->image->height) ? (int)width : 0;
#endif
    s->resize_needed = 1;
}

// Drain the X event burst first. While the provider renders a frame, keep
// only the newest target per editor, including a restore to the old size.
static int send_resizes(int fd) {
    for (unsigned i = 0; i < count && queued < MAX_PENDING; ++i) {
        struct surface *s = &windows[i];
        if (!s->resize_needed || s->resizing || s->closing) continue;
        s->resize_needed = 0;
        if (s->target_w == (unsigned)s->image->width &&
            s->target_h == (unsigned)s->image->height) continue;
        s->resizing = 1;
        if (send_request(fd, i + 1, 5, s->target_w, s->target_h)) return -1;
    }
    return 0;
}

static int handle_event(int fd, XEvent *event) {
    unsigned id = 1;
    while (id <= count && windows[id - 1].window != event->xany.window) ++id;
    if (id > count || !event->xany.window) return 0;
    struct surface *s = &windows[id - 1];
    if (s->closed) return 0;
    if (s->resizable && event->type == ConfigureNotify)
        configure_editor(s, event->xconfigure.width, event->xconfigure.height);
#ifdef OSWIZ_WIZ_HEADER
    if (wiz_event(&s->bar, s->image, event)) return 0;
    if (event->type == ConfigureNotify) {
        paint(s, 1, 0, 0, 0, 0);
        return 0;
    }
#endif
    unsigned op, a = 0, b = 0;
    if (event->type == MapNotify || event->type == ConfigureNotify) {
        if (event->type == MapNotify) s->mapped = 1;
        paint(s, 1, 0, 0, s->image->width, s->image->height);
        return 0;
    }
    if (event->type == UnmapNotify) s->mapped = 0;
    if (event->type == Expose && !event->xexpose.count)
        paint(s, 0, 0, 0, s->image->width, s->image->height);
    if (s->closing) return 0;
    if (event->type == ClientMessage && event->xclient.message_type == protocols &&
        event->xclient.format == 32 && (Atom)event->xclient.data.l[0] == delete_window) {
        s->closing = 1;
        op = 3;
    } else if (s->read_only) {
        // Local window management and close still work for About Windows.
        return 0;
    } else if ((mode == APPS || id == 1) && event->type == KeyPress) {
        char key[8];
        if (XLookupString(&event->xkey, key, sizeof key, NULL, NULL) != 1) return 0;
        a = (unsigned char)key[0];
        if (a != 8 && a != 13 && (a < 32 || a > 126)) return 0;
        op = 1;
    } else if ((mode == APPS || id == 2) && event->type == ButtonPress && event->xbutton.button == Button1) {
        if (s->resizing || s->resize_needed || event->xbutton.serial < s->resize_serial) return 0;
        a = event->xbutton.x;
        b = event->xbutton.y;
        if (a >= (unsigned)s->image->width || b >= (unsigned)s->image->height) return 0;
        op = 2;
    } else return 0;
    return send_request(fd, id, op, a, b);
}

static int run(int fd) {
    struct pollfd fds[] = {{fd, POLLIN, 0}, {ConnectionNumber(display), POLLIN, 0},
                           {-1, POLLIN, 0}};
    while (launcher >= 0 || !count || closed < count) {
        while (queued < MAX_PENDING && XPending(display)) {
            XEvent event;
            XNextEvent(display, &event);
            if (handle_event(fd, &event)) return 1;
        }
        if (resize_launcher && send_resizes(fd)) return 1;
        // Stop consuming X input when the reply queue fills. Poll the
        // provider for replies and discard excess launcher requests.
        fds[1].events = queued == MAX_PENDING ? 0 : POLLIN;
        fds[2].fd = launcher;
        if (poll(fds, 3, -1) < 0) {
            if (errno == EINTR) continue;
            return 1;
        }
        if (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL)) return 1;
        if (fds[2].revents & (POLLERR | POLLHUP | POLLNVAL)) return 1;
        if ((fds[2].revents & POLLIN) && handle_launch(fd)) return 1;
        if (fds[0].revents) {
            int result = receive_frame(fd);
            if (result) return result < 0;
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (argc != 2 || !argv[1][0] || strlen(argv[1]) >= sizeof addr.sun_path) {
        fprintf(stderr, "usage: %s SOCKET_PATH\n", argv[0]);
        return 2;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    strcpy(addr.sun_path, argv[1]);
    display = XOpenDisplay(NULL);
    if (!display) { fprintf(stderr, "cannot open X display\n"); return 1; }
    root = DefaultRootWindow(display);
    protocols = XInternAtom(display, "WM_PROTOCOLS", False);
    delete_window = XInternAtom(display, "WM_DELETE_WINDOW", False);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof addr)) {
        perror("surface socket");
        return 1;
    }
    int status = run(fd);
    if (status) fprintf(stderr, "KWL_SURFACE_ERROR invalid or interrupted stream\n");
    if (launcher >= 0) {
        unlink(launch_addr.sun_path);
        close(launcher);
    }
    close(fd);
    for (int i = 0; i < MAX_WINDOWS; ++i) {
#ifdef OSWIZ_WIZ_HEADER
        wiz_destroy(&windows[i].bar);
#endif
        if (windows[i].image) XDestroyImage(windows[i].image);
    }
    XCloseDisplay(display);
    return status;
}
