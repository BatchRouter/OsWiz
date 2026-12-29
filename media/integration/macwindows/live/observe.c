// Test-only receipt gate for the unadorned viewer on a private guest Xvfb.
#define _POSIX_C_SOURCE 200809L
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/XTest.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static Display *d;
static Window panels[2];

static _Noreturn void fail(const char *reason) {
    fprintf(stderr, "OSWIZ_X11_OBSERVER=failed %s\n", reason);
    exit(1);
}

static int xerror(Display *display, XErrorEvent *event) {
    (void)display;
    (void)event;
    fail("X request");
}

static int ioerror(Display *display) {
    (void)display;
    fail("X connection");
}

enum { BLUE, GREEN, RED };

static int swatch(Window w, int channel) {
    static const int points[][2] = {{40,30}, {80,48}, {120,66}, {8,8}, {152,88}};
    static unsigned long sibling[5];
    XImage *image = XGetImage(d, w, 0, 0, 160, 96, AllPlanes, ZPixmap);
    if (!image) return 0;
    int ok = 1;
    for (int i = 0; i < 5; ++i) {
        unsigned long p = XGetPixel(image, points[i][0], points[i][1]);
        int rgb[] = {p & 255, (p >> 8) & 255, (p >> 16) & 255};
        for (int c = 0; c < 3; ++c) {
            if (i >= 3) ok &= rgb[c] <= 40;
            else if (c == channel) ok &= rgb[c] >= 100;
            else ok &= rgb[channel] - rgb[c] >= 60;
        }
        if (channel == GREEN) {
            if (panels[1]) ok &= sibling[i] == p;
            else sibling[i] = p;
        }
    }
    XDestroyImage(image);
    return ok;
}

static int matches(Window w, int index, int channel) {
    static const char *titles[] = {"Mac - PID 71 - Window 11 - Buttons enabled",
                                   "Mac - PID 71 - Window 12 - Buttons enabled"};
    XWindowAttributes a;
    if ((panels[index] && panels[index] != w) || !XGetWindowAttributes(d, w, &a) ||
        a.map_state != IsViewable || a.x != index * 184 || a.y || a.border_width ||
        a.width != 160 || a.height != 96 || !(a.all_event_masks & ButtonPressMask))
        return 0;
    char *title = NULL;
    XClassHint cls = {0};
    int ok = XFetchName(d, w, &title) && title && !strcmp(title, titles[index]) &&
             XGetClassHint(d, w, &cls) && cls.res_name && cls.res_class &&
             !strcmp(cls.res_name, index ? "oswiz-mac-12" : "oswiz-mac-11") &&
             !strcmp(cls.res_class, "OsWizMacWindow");
    XFree(title);
    XFree(cls.res_name);
    XFree(cls.res_class);
    return ok && swatch(w, channel);
}

static void click(void) {
    Window root, child;
    int rx, ry, x, y;
    unsigned mask;
    if (!XTestFakeMotionEvent(d, 0, 80, 48, 0) ||
        !XQueryPointer(d, DefaultRootWindow(d), &root, &child, &rx, &ry, &x, &y, &mask) ||
        child != panels[0] ||
        !XQueryPointer(d, panels[0], &root, &child, &rx, &ry, &x, &y, &mask) ||
        child != None || x != 80 || y != 48 || mask)
        fail("pointer target");
    if (!XTestFakeButtonEvent(d, Button1, True, 0) ||
        !XTestFakeButtonEvent(d, Button1, False, 0))
        fail("button");
    XSync(d, False);
}

static int inspect(int seq) {
    Window root, parent, *children = NULL;
    unsigned count;
    if (!XQueryTree(d, DefaultRootWindow(d), &root, &parent, &children, &count))
        fail("window tree");
    // The viewer maps 11 first and never restacks either panel.
    unsigned left = seq <= 3, right = seq >= 2 && seq <= 4;
    int ok = count == left + right &&
             (!left || matches(children[0], 0, seq == 3 ? BLUE : RED)) &&
             (!right || matches(children[left], 1, GREEN));
    if (ok) {
        if (left) panels[0] = children[0];
        if (right) panels[1] = children[left];
        if (seq == 2) click();
    }
    XFree(children);
    return ok;
}

int main(int argc, char **argv) {
    const char *display = getenv("DISPLAY"), *mode = getenv("OSWIZ_X11_TEST");
    if (argc != 2 || strcmp(argv[1], "--owned-panels") ||
        !display || strcmp(display, ":91") || !mode || strcmp(mode, "owned-panels"))
        fail("invocation");
    XSetErrorHandler(xerror);
    XSetIOErrorHandler(ioerror);
    d = XOpenDisplay(":91");
    int event, error, major, minor;
    if (!d || ScreenCount(d) != 1 || DisplayWidth(d, 0) != 1920 ||
        DisplayHeight(d, 0) != 1080 || DefaultDepth(d, 0) != 24 ||
        !XTestQueryExtension(d, &event, &error, &major, &minor))
        fail("test display");
    static const char *expected[] = {
        "KWL_MAC_WINDOW pid=71 id=11 seq=1 op=1 x=0 y=0 width=160 height=96\n",
        "KWL_MAC_WINDOW pid=71 id=12 seq=2 op=1 x=184 y=0 width=160 height=96\n",
        "KWL_MAC_WINDOW pid=71 id=11 seq=3 op=2 x=0 y=0 width=160 height=96\n",
        "KWL_MAC_WINDOW pid=71 id=11 seq=4 op=4 x=0 y=0 width=0 height=0\n",
        "KWL_MAC_WINDOW pid=71 id=12 seq=5 op=4 x=0 y=0 width=0 height=0\n"
    };
    for (int i = 0; i < 5; ++i) {
        char line[160];
        if (!fgets(line, sizeof line, stdin) || strcmp(line, expected[i])) fail("receipt");
        for (int attempt = 0; ; ++attempt) {
            // XFlush in the viewer can precede server processing. Keep the
            // verified tree stable through the click, release it between polls.
            XGrabServer(d);
            int ok = inspect(i + 1);
            XUngrabServer(d);
            XSync(d, False);
            if (ok) break;
            if (attempt == 199) fail("panel state");
            nanosleep(&(struct timespec){.tv_nsec = 10000000}, NULL);
        }
        if (fputs(line, stdout) == EOF || fflush(stdout)) fail("output");
    }
    if (getchar() != EOF || ferror(stdin)) fail("trailing data");
    XCloseDisplay(d);
    return 0;
}
