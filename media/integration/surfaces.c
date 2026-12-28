// Two Win32 controls (WZF1) or one classic Notepad client (WZN1).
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

enum { WIDTH = 320, HEIGHT = 176, PIXELS = WIDTH * HEIGHT * 4, HEADER = 12 };
struct surface {
    Window window;
    XImage *image;
    int mapped, closing, closed;
    uint32_t checksum;
};
static struct surface windows[2];
static int mode; // 0 until the first header, 1 for controls, 2 for Notepad
static Display *display;
static Window root;
static Atom protocols, delete_window;

static unsigned word(const unsigned char *p) {
    return p[0] | (unsigned)p[1] << 8;
}

static void paint(struct surface *s, int report) {
    if (!s->mapped) return;
    XPutImage(display, s->window, DefaultGC(display, DefaultScreen(display)),
              s->image, 0, 0, 0, 0, WIDTH, HEIGHT);
    if (report) {
        int x, y;
        Window child;
        if (XTranslateCoordinates(display, s->window, root, 0, 0, &x, &y, &child))
            printf("KWL_SURFACE_FRAME id=%td x=%d y=%d width=%d height=%d checksum=%08x\n",
                   s - windows + 1, x, y, WIDTH, HEIGHT, s->checksum);
    }
}

static int create_window(struct surface *s) {
    int screen = DefaultScreen(display);
    int edit = s == windows;
    XClassHint cls = { edit ? "oswiz-edit" : "oswiz-list",
                       edit ? "OsWizWinEdit" : "OsWizWinList" };
    if (mode == 2) {
        cls.res_name = "oswiz-notepad";
        cls.res_class = "OsWizWinNotepad";
    }
    XSizeHints hints = { .flags = USPosition | PMinSize | PMaxSize,
                         .x = edit ? 196 : 636, .y = 252,
                         .min_width = WIDTH, .max_width = WIDTH,
                         .min_height = HEIGHT, .max_height = HEIGHT };
    s->image = XCreateImage(display, DefaultVisual(display, screen),
                            DefaultDepth(display, screen), ZPixmap, 0, NULL,
                            WIDTH, HEIGHT, 32, 0);
    if (!s->image || s->image->bits_per_pixel != 32 || s->image->byte_order != LSBFirst ||
        s->image->bytes_per_line != WIDTH * 4 || s->image->red_mask != 0xff0000 ||
        s->image->green_mask != 0xff00 || s->image->blue_mask != 0xff) return -1;
    s->image->data = malloc(PIXELS);
    if (!s->image->data) return -1;
    s->window = XCreateSimpleWindow(display, root, hints.x, hints.y, WIDTH, HEIGHT, 0, 0, 0);
    XSetWMNormalHints(display, s->window, &hints);
    XSetClassHint(display, s->window, &cls);
    const char *title = mode == 2 ? "Notepad (Windows VM) - Temporary" : edit ? "Windows - Edit" : "Windows - List";
    XStoreName(display, s->window, title);
    XChangeProperty(display, s->window, XInternAtom(display, "_NET_WM_NAME", False),
                    XInternAtom(display, "UTF8_STRING", False), 8, PropModeReplace,
                    (const unsigned char *)title, (int)strlen(title));
    XSetWMProtocols(display, s->window, &delete_window, 1);
    XSelectInput(display, s->window, ExposureMask | StructureNotifyMask |
                 (edit ? KeyPressMask : ButtonPressMask));
    XMapWindow(display, s->window);
    return 0;
}

// Keep incomplete frames separate so an Expose can always repaint the last good image.
static int receive_frame(int fd) {
    static unsigned char frame[HEADER + PIXELS];
    static size_t have, need = HEADER;
    ssize_t n = recv(fd, frame + have, need - have, 0);
    if (n < 0 && errno == EINTR) return 0;
    if (n <= 0) return -1;
    have += (size_t)n;
    if (have < need) return 0;
    unsigned id = word(frame + 4), w = word(frame + 6), h = word(frame + 8);
    int kind = !memcmp(frame, "WZF1", 4) ? 1 : !memcmp(frame, "WZN1", 4) ? 2 : 0;
    if (!kind || (mode && mode != kind) || id < 1 || id > (kind == 2 ? 1u : 2u) ||
        word(frame + 10)) return -1;
    mode = kind;
    if (mode == 2) windows[1].closed = 1;
    struct surface *s = &windows[id - 1];
    if (s->closed) return -1;
    if (!w && !h) {
        if (!s->closing) return -1;
        XDestroyWindow(display, s->window);
        XSync(display, False);
        s->closed = 1;
        printf("KWL_SURFACE_CLOSED id=%u\n", id);
    } else {
        if (w != WIDTH || h != HEIGHT) return -1;
        if (have == HEADER) {
            need = sizeof frame;
            return 0;
        }
        if (!s->image && create_window(s)) return -1;
        memcpy(s->image->data, frame + HEADER, PIXELS);
        s->checksum = 2166136261u;
        for (size_t i = HEADER; i < have; ++i)
            s->checksum = (s->checksum ^ frame[i]) * 16777619u;
        paint(s, 1);
    }
    have = 0;
    need = HEADER;
    return 0;
}

static int handle_event(int fd, XEvent *event) {
    unsigned id = event->xany.window == windows[0].window ? 1 : 2;
    struct surface *s = &windows[id - 1];
    if (s->closed || event->xany.window != s->window) return 0;
    unsigned op, a = 0, b = 0;
    if (event->type == MapNotify || event->type == ConfigureNotify) {
        if (event->type == MapNotify) s->mapped = 1;
        paint(s, 1);
        return 0;
    }
    if (event->type == UnmapNotify) s->mapped = 0;
    if (event->type == Expose && !event->xexpose.count) paint(s, 0);
    if (s->closing) return 0;
    if (event->type == ClientMessage && event->xclient.message_type == protocols &&
        event->xclient.format == 32 && (Atom)event->xclient.data.l[0] == delete_window) {
        s->closing = 1;
        op = 3;
    } else if (id == 1 && event->type == KeyPress) {
        char key[8];
        if (XLookupString(&event->xkey, key, sizeof key, NULL, NULL) != 1) return 0;
        a = (unsigned char)key[0];
        if (a != 8 && a != 13 && (a < 32 || a > 126)) return 0;
        op = 1;
    } else if (id == 2 && event->type == ButtonPress && event->xbutton.button == Button1) {
        a = event->xbutton.x;
        b = event->xbutton.y;
        if (a >= WIDTH || b >= HEIGHT) return 0;
        op = 2;
    } else return 0;
    unsigned char msg[8] = { id, 0, op, 0, a, a >> 8, b, b >> 8 };
    for (size_t sent = 0; sent < sizeof msg;) {
        ssize_t n = send(fd, msg + sent, sizeof msg - sent, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

static int run(int fd) {
    struct pollfd fds[] = {{fd, POLLIN, 0}, {ConnectionNumber(display), POLLIN, 0}};
    while (!windows[0].closed || !windows[1].closed) {
        while (XPending(display)) {
            XEvent event;
            XNextEvent(display, &event);
            if (handle_event(fd, &event)) return 1;
        }
        if (poll(fds, 2, -1) < 0) {
            if (errno == EINTR) continue;
            return 1;
        }
        if (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL)) return 1;
        if (fds[0].revents && receive_frame(fd)) return 1;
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
    close(fd);
    for (int i = 0; i < 2; ++i)
        if (windows[i].image) XDestroyImage(windows[i].image);
    XCloseDisplay(display);
    return status;
}
