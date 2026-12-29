// WZM1 surfaces are read-only unless the local bridge negotiates WZB1.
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
#include <unistd.h>
#ifdef OSWIZ_WIZ_HEADER
#include "../wiz_header.h"
#endif

#include "renderer.h"
struct surface {
    Window window;
    XImage *image;
    int32_t x, y;
#ifdef OSWIZ_WIZ_HEADER
    struct wiz_header bar;
#endif
};
static struct renderer viewer;
static struct surface surfaces[MAX_WINDOWS];
static int buttons = -1;
static int efi_console;
static Display *display;
static int screen;
static Atom protocols, delete_window;

static void paint(struct surface *s, int x, int y, int w, int h) {
#ifdef OSWIZ_WIZ_HEADER
    wiz_paint(&s->bar, s->image, x, y, w, h);
#else
    XPutImage(display, s->window, DefaultGC(display, screen), s->image, x, y, x, y, w, h);
#endif
}

static int clamp_position(int32_t v, int limit) {
    if (v < 0 || limit < 0) return 0;
    return v > limit ? limit : v;
}

static void destroy_surface(struct surface *s) {
#ifdef OSWIZ_WIZ_HEADER
    wiz_destroy(&s->bar);
#endif
    if (s->window) XDestroyWindow(display, s->window);
    if (s->image) XDestroyImage(s->image);
    s->window = None;
    s->image = NULL;
}

static int apply(struct record *r, const unsigned char *pixels) {
    struct surface *s = &surfaces[r->s - viewer.surfaces];
    if (r->op == CLOSE) {
        render(&viewer, r, NULL, NULL);
        destroy_surface(s);
        return 0;
    }
    int width = r->w, height = r->h;
#ifdef OSWIZ_WIZ_HEADER
    width = wiz_width(width);
    height += WIZ_HEADER_HEIGHT;
#endif
    int x = clamp_position(r->x, DisplayWidth(display, screen) - width);
    int y = clamp_position(r->y, DisplayHeight(display, screen) - height);
    if (r->op == KEY) {
        XImage *im = XCreateImage(display, DefaultVisual(display, screen),
                                 DefaultDepth(display, screen), ZPixmap, 0, NULL,
                                 r->w, r->h, 32, 0);
        if (!im) return -1;
        if (im->byte_order != LSBFirst || im->bits_per_pixel != 32 ||
            im->red_mask != 0xff0000 || im->green_mask != 0xff00 ||
            im->blue_mask != 0xff || im->bytes_per_line != r->w * 4 ||
            !(im->data = malloc((size_t)im->bytes_per_line * r->h))) {
            XDestroyImage(im);
            return -1;
        }
        // Header layout may repaint immediately. Initialize the entire keyframe first.
        render(&viewer, r, (unsigned char *)im->data, pixels);
        if (s->image) XDestroyImage(s->image);
        s->image = im;
        int created = !s->window;
        if (created) {
            char title[80], instance[48];
            if (efi_console)
                strcpy(title, "Intel EFI · Read only");
            else
                snprintf(title, sizeof title, "Mac - PID %u - Window %u%s", viewer.pid, r->id,
                         buttons >= 0 ? " - Buttons enabled" : "");
            snprintf(instance, sizeof instance, "oswiz-%s-%u", efi_console ? "efi" : "mac", r->id);
            XClassHint cls = { instance, efi_console ? "OsWizEfiWindow" : "OsWizMacWindow" };
            s->window = XCreateSimpleWindow(display, RootWindow(display, screen),
                                            x, y, width, height, 0, 0, 0);
            XSetClassHint(display, s->window, &cls);
            XStoreName(display, s->window, title);
            XChangeProperty(display, s->window, XInternAtom(display, "_NET_WM_NAME", False),
                            XInternAtom(display, "UTF8_STRING", False), 8, PropModeReplace,
                            (const unsigned char *)title, (int)strlen(title));
            XSetWMProtocols(display, s->window, &delete_window, 1);
            long events = ExposureMask | (buttons >= 0 ? ButtonPressMask : 0);
#ifdef OSWIZ_WIZ_HEADER
            events |= WIZ_HEADER_EVENTS;
#endif
            XSelectInput(display, s->window, events);
#ifdef OSWIZ_WIZ_HEADER
            // Put the opt-in mode before the ID so a narrow title cannot hide it.
            if (!efi_console)
                snprintf(title, sizeof title, buttons >= 0 ? "Mac · Buttons %u" : "Mac window %u", r->id);
            if (wiz_init(&s->bar, display, s->window, title, s->image)) return -1;
#endif
        }
#ifdef OSWIZ_WIZ_HEADER
        if (!created) wiz_layout(&s->bar, s->image, width, height);
        XSizeHints hints = { .flags = USPosition | PMinSize, .x = x, .y = y,
                             .min_width = wiz_width(1), .min_height = WIZ_HEADER_HEIGHT + 1 };
#else
        XSizeHints hints = { .flags = USPosition | PMinSize | PMaxSize,
                             .x = x, .y = y, .min_width = r->w, .max_width = r->w,
                             .min_height = r->h, .max_height = r->h };
#endif
        XSetWMNormalHints(display, s->window, &hints);
        XMoveResizeWindow(display, s->window, x, y, width, height);
        if (created) XMapWindow(display, s->window);
    } else {
        render(&viewer, r, (unsigned char *)s->image->data, pixels);
        if (s->x != r->x || s->y != r->y) XMoveWindow(display, s->window, x, y);
    }
    s->x = r->x;
    s->y = r->y;
    if (r->op != MOVE) paint(s, r->dx, r->dy, r->dw, r->dh);
    return 0;
}

static void press(struct surface *s, const XButtonEvent *event) {
    if (buttons < 0 || event->send_event || event->button != Button1) return;
    unsigned char packet[20];
    if (button_packet(&viewer, &viewer.surfaces[s - surfaces], event->x, event->y, packet)) return;
    if (send(buttons, packet, sizeof packet, MSG_DONTWAIT | MSG_NOSIGNAL) != sizeof packet) {
        shutdown(buttons, SHUT_WR);
        buttons = -1;
    }
}

static void dispatch(void) {
    while (XPending(display)) {
        XEvent e;
        XNextEvent(display, &e);
        for (int i = 0; i < MAX_WINDOWS; ++i) {
            struct surface *s = &surfaces[i];
            if (!s->window || e.xany.window != s->window) continue;
#ifdef OSWIZ_WIZ_HEADER
            if (wiz_event(&s->bar, s->image, &e)) continue;
#endif
            if (e.type == Expose && !e.xexpose.count)
                paint(s, 0, 0, s->image->width, s->image->height);
            if (e.type == ButtonPress) press(s, &e.xbutton);
            // A local close only hides this viewer window.
            if (e.type == ClientMessage && e.xclient.message_type == protocols &&
                e.xclient.format == 32 && (Atom)e.xclient.data.l[0] == delete_window)
                XUnmapWindow(display, s->window);
        }
    }
}

static int run(int fd) {
    struct pollfd fds[] = {{fd, POLLIN, 0}, {ConnectionNumber(display), POLLIN, 0}};
    static unsigned char payload[MAX_WIDTH * MAX_HEIGHT * 4];
    unsigned char header[HEADER];
    struct record r = {0};
    unsigned char *buf = header;
    size_t have = 0, need = HEADER;
    for (;;) {
        dispatch();
        if (poll(fds, 2, -1) < 0) {
            if (errno == EINTR) continue;
            return 1;
        }
        if (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL)) return 1;
        if (!fds[0].revents) continue;
        ssize_t n = read(fd, buf + have, need - have);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) return 1;
        if (!n) return (buf == header && !have && viewer.seq) ? 0 : 1;
        have += (size_t)n;
        if (have < need) continue;
        if (buf == header) {
            if (!viewer.seq && fd != STDIN_FILENO && !memcmp(header, "WZB1", 4)) {
                buttons = fd;
                memcpy(header, "WZM1", 4);
            } else if (!viewer.seq && fd != STDIN_FILENO && !memcmp(header, "WZE1", 4)) {
                // The local optical preview uses the same pixels with a distinct
                // read-only header. It never negotiates a return channel.
                efi_console = 1;
                memcpy(header, "WZM1", 4);
            }
            if (decode(&viewer, header, &r)) return 1;
            if (efi_console && (r.id != 1 || (r.op != KEY && r.op != PATCH))) return 1;
            need = (size_t)r.dw * r.dh * 4;
            have = 0;
            buf = payload;
            if (need) continue;
        }
        if (apply(&r, payload)) return 1;
        XFlush(display);
        char marker[160];
        if (receipt(&viewer, &r, marker, sizeof marker)) return 1;
        puts(marker);
        buf = header;
        need = HEADER;
        have = 0;
    }
}

int main(int argc, char **argv) {
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (argc != 2 || !argv[1][0] || strlen(argv[1]) >= sizeof addr.sun_path) {
        fprintf(stderr, "usage: %s SOCKET_PATH|-\n", argv[0]);
        return 2;
    }
    int fd = STDIN_FILENO;
    if (strcmp(argv[1], "-")) {
        strcpy(addr.sun_path, argv[1]);
        fd = socket(AF_UNIX, SOCK_STREAM, 0);
        if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof addr)) {
            perror("WZM1 socket");
            return 1;
        }
    }
    display = XOpenDisplay(NULL);
    if (!display) { fprintf(stderr, "cannot open X display\n"); return 1; }
    screen = DefaultScreen(display);
    protocols = XInternAtom(display, "WM_PROTOCOLS", False);
    delete_window = XInternAtom(display, "WM_DELETE_WINDOW", False);
    setvbuf(stdout, NULL, _IOLBF, 0);
    int status = run(fd);
    if (status) fprintf(stderr, "WZM1 invalid or interrupted stream after record %u\n", viewer.seq);
    for (int i = 0; i < MAX_WINDOWS; ++i)
        if (surfaces[i].image) destroy_surface(&surfaces[i]);
    XCloseDisplay(display);
    close(fd);
    return status;
}
