// Shared X11 decoration and client viewport for the Windows and Mac viewers.
#ifndef OSWIZ_WIZ_HEADER_H
#define OSWIZ_WIZ_HEADER_H

#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

enum { WIZ_HEADER_HEIGHT = 52 };
#define WIZ_HEADER_EVENTS (ExposureMask | StructureNotifyMask | ButtonPressMask | \
                           ButtonReleaseMask | PointerMotionMask | LeaveWindowMask | \
                           FocusChangeMask | PropertyChangeMask)

extern int wiz_header_draw(uint32_t *, int, const char *, int, int, int, int, int);
extern int wiz_header_hit(int, int, int);

struct wiz_header {
    Display *d;
    Window window;
    Atom state, horz, vert, move;
    char title[128];
    XImage *header, *scaled;
    int width, height, x, y, w, h;
    int pending_width; // nonzero while a native editor redraw is in flight
    int focused, maximized, hover, pressed, px, py;
    Time click;
    int click_x, click_y, drag;
};

static inline int wiz_width(int w) { return w < 360 ? 360 : w; }

static inline void wiz_destroy(struct wiz_header *b) {
    if (b->header) XDestroyImage(b->header);
    if (b->scaled) XDestroyImage(b->scaled);
    *b = (struct wiz_header){0};
}

// Both viewers already require the default visual to be 32-bit LSBFirst BGRX.
static inline XImage *wiz_image(struct wiz_header *b, int w, int h) {
    int screen = DefaultScreen(b->d);
    XImage *im = XCreateImage(b->d, DefaultVisual(b->d, screen), DefaultDepth(b->d, screen),
                              ZPixmap, 0, NULL, w, h, 32, 0);
    if (!im || im->bytes_per_line != w * 4 ||
        !(im->data = calloc((size_t)w * h, 4))) {
        if (im) XDestroyImage(im);
        fprintf(stderr, "cannot allocate Wiz viewer image\n");
        exit(1);
    }
    return im;
}

static inline void wiz_blit(struct wiz_header *b, XImage *im, int ox, int oy,
                            int x, int y, int w, int h) {
    if (b->pending_width && im != b->header) {
        if (x + w > b->w) w = b->w - x;
        if (y + h > b->h) h = b->h - y;
    }
    if (w > 0 && h > 0)
        XPutImage(b->d, b->window, DefaultGC(b->d, DefaultScreen(b->d)),
                  im, x, y, ox + x, oy + y, w, h);
}

static inline void wiz_redraw(struct wiz_header *b) {
    if (wiz_header_draw((uint32_t *)b->header->data, b->width, b->title, b->focused,
                        b->maximized, b->px, b->py, b->pressed && b->pressed == b->hover) < 0) {
        fprintf(stderr, "cannot render Wiz header\n");
        exit(1);
    }
    wiz_blit(b, b->header, 0, 0, 0, 0, b->width, WIZ_HEADER_HEIGHT);
}

// Recompute the letterboxed viewport only on a real resize or new source image.
static inline void wiz_layout(struct wiz_header *b, XImage *im, int width, int height) {
    if (width < 1 || height < 1) return;
    // A bare X server need not enforce the WM size hints. Keep the renderer
    // within its supported range and let X clip an undersized window.
    width = wiz_width(width);
    if (height <= WIZ_HEADER_HEIGHT) height = WIZ_HEADER_HEIGHT + 1;
    if (width > 8192) width = 8192;
    if (height > 8192) height = 8192;
    int w = width, h = height - WIZ_HEADER_HEIGHT;
    b->width = width;
    b->height = height;
    if (w * im->height > h * im->width) w = h * im->width / im->height;
    else h = w * im->height / im->width;
    b->w = w > 0 ? w : 1;
    b->h = h > 0 ? h : 1;
    b->x = (width - b->w) / 2;
    b->y = WIZ_HEADER_HEIGHT + (height - WIZ_HEADER_HEIGHT - b->h) / 2;
    if (b->scaled) XDestroyImage(b->scaled);
    if (b->pending_width) {
        // Keep glyphs at 1:1, aligned to the requested editor origin. Expose
        // the paper background in newly uncovered space until Windows replies.
        b->x = width > b->pending_width ? (width - b->pending_width) / 2 : 0;
        b->y = WIZ_HEADER_HEIGHT;
        b->w = im->width < b->pending_width ? im->width : b->pending_width;
        b->h = im->height < height - b->y ? im->height : height - b->y;
        b->scaled = NULL;
    } else {
        b->scaled = (b->w == im->width && b->h == im->height) ? NULL : wiz_image(b, b->w, b->h);
    }
    XClearWindow(b->d, b->window);
    if (!b->header || b->header->width != width) {
        if (b->header) XDestroyImage(b->header);
        b->header = wiz_image(b, width, WIZ_HEADER_HEIGHT);
        b->hover = b->pressed = 0;
        b->px = b->py = -1;
        wiz_redraw(b);
    } else {
        wiz_blit(b, b->header, 0, 0, 0, 0, width, WIZ_HEADER_HEIGHT);
    }
}

static inline int wiz_init(struct wiz_header *b, Display *d, Window window,
                           const char *title, XImage *im) {
    *b = (struct wiz_header){ .d = d, .window = window };
    snprintf(b->title, sizeof b->title, "%s", title);
    // MWM_HINTS_DECORATIONS only. The WM still owns focus, movement and stacking.
    Atom motif = XInternAtom(d, "_MOTIF_WM_HINTS", False);
    unsigned long hints[] = {2, 0, 0, 0, 0};
    XChangeProperty(d, window, motif, motif, 32, PropModeReplace, (unsigned char *)hints, 5);
    b->state = XInternAtom(d, "_NET_WM_STATE", False);
    b->horz = XInternAtom(d, "_NET_WM_STATE_MAXIMIZED_HORZ", False);
    b->vert = XInternAtom(d, "_NET_WM_STATE_MAXIMIZED_VERT", False);
    b->move = XInternAtom(d, "_NET_WM_MOVERESIZE", False);
    wiz_layout(b, im, wiz_width(im->width), im->height + WIZ_HEADER_HEIGHT);
    // Reuse the exact 32px app mark from DesignWiz in ShellWiz's taskbar.
    // Both wire formats carry titles and pixels, but no separate icon.
    unsigned long icon[2 + 32 * 32] = {32, 32};
    for (int y = 0; y < 32; y++)
        for (int x = 0; x < 32; x++)
            icon[2 + 32*y + x] = XGetPixel(b->header, x + 16, y + 10) | 0xff000000UL;
    XChangeProperty(d, window, XInternAtom(d, "_NET_WM_ICON", False), XA_CARDINAL, 32,
                    PropModeReplace, (unsigned char *)icon, 2 + 32 * 32);
    XSetWindowBackground(d, window, XGetPixel(b->header, 4, 4));
    return 0;
}

// A changed source interval [a,b) covers [ceil(a*scale),ceil(b*scale)).
// Use the same nearest-neighbor sampling rule for painting and pointer input.
static inline void wiz_paint(struct wiz_header *b, XImage *im, int x, int y, int w, int h) {
    if (!b->scaled) {
        wiz_blit(b, im, b->x, b->y, x, y, w, h);
        return;
    }
    int x0 = (x * b->w + im->width - 1) / im->width;
    int y0 = (y * b->h + im->height - 1) / im->height;
    int x1 = ((x+w) * b->w + im->width - 1) / im->width;
    int y1 = ((y+h) * b->h + im->height - 1) / im->height;
    if (x1 <= x0 || y1 <= y0) return;
    int columns[8192];
    for (int i = x0; i < x1; ++i) columns[i] = i * im->width / b->w;
    for (int j = y0; j < y1; ++j) {
        uint32_t *src = (uint32_t *)im->data + (j * im->height / b->h) * im->width;
        uint32_t *dst = (uint32_t *)b->scaled->data + j * b->w;
        for (int i = x0; i < x1; ++i) dst[i] = src[columns[i]];
    }
    wiz_blit(b, b->scaled, b->x, b->y, x0, y0, x1 - x0, y1 - y0);
}

static inline void wiz_expose(struct wiz_header *b, XImage *im, int ox, int oy, XExposeEvent *e) {
    int x = e->x - ox, y = e->y - oy;
    int right = x + e->width, bottom = y + e->height;
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    if (right > im->width) right = im->width;
    if (bottom > im->height) bottom = im->height;
    wiz_blit(b, im, ox, oy, x, y, right - x, bottom - y);
}

static inline void wiz_wm(struct wiz_header *b, Atom atom, long a, long c, long d, long e, long f) {
    XEvent msg = {.xclient = {.type = ClientMessage, .window = b->window, .message_type = atom,
                              .format = 32, .data.l = {a, c, d, e, f}}};
    XSendEvent(b->d, DefaultRootWindow(b->d), False,
               SubstructureRedirectMask | SubstructureNotifyMask, &msg);
}

static inline void wiz_maximize(struct wiz_header *b) {
    wiz_wm(b, b->state, b->maximized ? 0 : 1, b->horz, b->vert, 1, 0);
}

static inline void wiz_state(struct wiz_header *b) {
    Atom type;
    int format, horz = 0, vert = 0;
    unsigned long count, after;
    unsigned char *data = NULL;
    if (XGetWindowProperty(b->d, b->window, b->state, 0, 64, False, XA_ATOM,
                           &type, &format, &count, &after, &data) != Success) return;
    if (type == XA_ATOM && format == 32) {
        for (unsigned long i = 0; i < count; ++i) {
            horz |= ((Atom *)data)[i] == b->horz;
            vert |= ((Atom *)data)[i] == b->vert;
        }
    }
    if (data) XFree(data);
    if (b->maximized != (horz && vert)) {
        b->maximized = horz && vert;
        wiz_redraw(b);
    }
}

static inline int wiz_hover(struct wiz_header *b, int x, int y) {
    int old = b->hover;
    b->px = x;
    b->py = y;
    b->hover = x >= 0 && x < b->width && y >= 0 && y < WIZ_HEADER_HEIGHT
        ? wiz_header_hit(b->width, x, y) : 0;
    return old != b->hover;
}

// Return 1 when handled locally. Transform client presses in place and use the
// viewer's regular WM_DELETE_WINDOW policy for a successful close-button click.
static inline int wiz_event(struct wiz_header *b, XImage *im, XEvent *e) {
    switch (e->type) {
    case MapNotify:
        wiz_blit(b, b->header, 0, 0, 0, 0, b->width, WIZ_HEADER_HEIGHT);
        return 0;
    case Expose:
        wiz_expose(b, b->header, 0, 0, &e->xexpose);
        wiz_expose(b, b->scaled ? b->scaled : im, b->x, b->y, &e->xexpose);
        return 1;
    case ConfigureNotify:
        if (e->xconfigure.width != b->width || e->xconfigure.height != b->height) {
            wiz_layout(b, im, e->xconfigure.width, e->xconfigure.height);
            wiz_paint(b, im, 0, 0, im->width, im->height);
        }
        return 0;
    case PropertyNotify:
        if (e->xproperty.atom == b->state) wiz_state(b);
        return 1;
    case FocusIn:
    case FocusOut:
        if (e->xfocus.mode == NotifyNormal && b->focused != (e->type == FocusIn)) {
            b->focused = e->type == FocusIn;
            wiz_redraw(b);
        }
        return 1;
    case LeaveNotify:
        if (wiz_hover(b, -1, -1)) wiz_redraw(b);
        return 1;
    case MotionNotify: {
        XMotionEvent *m = &e->xmotion;
        if (b->drag && (m->state & Button1Mask) &&
            (abs(m->x_root - b->click_x) > 3 || abs(m->y_root - b->click_y) > 3)) {
            b->drag = 0;
            b->click = 0;
            XUngrabPointer(b->d, m->time);
            // The WM needs the original grab point. Starting at the first
            // motion discards the distance travelled before the threshold,
            // especially when the VM coalesces fast pointer movements.
            wiz_wm(b, b->move, b->click_x, b->click_y, 8, Button1, 1);
        } else if (wiz_hover(b, m->x, m->y)) wiz_redraw(b);
        return 1;
    }
    case ButtonPress: {
        XButtonEvent *p = &e->xbutton;
        if (p->button != Button1) return 1;
        b->drag = 0;
        if (p->y >= 0 && p->y < WIZ_HEADER_HEIGHT && p->x >= 0 && p->x < b->width) {
            wiz_hover(b, p->x, p->y);
            b->pressed = b->hover;
            if (b->pressed) {
                b->click = 0;
                wiz_redraw(b);
            } else if (b->click && (uint32_t)(p->time - b->click) <= 400 &&
                       abs(p->x_root - b->click_x) <= 4 && abs(p->y_root - b->click_y) <= 4) {
                b->click = 0;
                wiz_maximize(b);
            } else {
                b->drag = 1;
                b->click = p->time;
                b->click_x = p->x_root;
                b->click_y = p->y_root;
            }
            return 1;
        }
        b->click = 0;
        int x = p->x - b->x, y = p->y - b->y;
        if (x < 0 || y < 0 || x >= b->w || y >= b->h) return 1;
        p->x = x * im->width / b->w;
        p->y = y * im->height / b->h;
        return 0;
    }
    case ButtonRelease: {
        if (e->xbutton.button != Button1) return 1;
        b->drag = 0;
        int action = b->pressed;
        b->pressed = 0;
        if (wiz_hover(b, e->xbutton.x, e->xbutton.y) || action) wiz_redraw(b);
        if (!action || action != b->hover) return 1;
        if (action == 1) XIconifyWindow(b->d, b->window, DefaultScreen(b->d));
        if (action == 2) wiz_maximize(b);
        if (action == 3) {
            *e = (XEvent){.xclient = {.type = ClientMessage, .window = b->window,
                .display = b->d, .message_type = XInternAtom(b->d, "WM_PROTOCOLS", False),
                .format = 32, .data.l = {(long)XInternAtom(b->d, "WM_DELETE_WINDOW", False)}}};
            return 0;
        }
        return 1;
    }
    default:
        return 0;
    }
}
#endif
