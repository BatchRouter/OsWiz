// Capture the composited root directly. xwd combines child visuals and can
// replace the transparent area above the taskbar with solid black.
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <stdio.h>

enum { WIDTH = 1152, HEIGHT = 720 };
static unsigned char rgb[HEIGHT][WIDTH][3];

int main(void) {
    Display *display = XOpenDisplay(NULL);
    if (!display) return 1;
    XImage *image = XGetImage(display, DefaultRootWindow(display), 0, 0,
                              WIDTH, HEIGHT, AllPlanes, ZPixmap);
    if (!image || image->red_mask != 0xff0000 || image->green_mask != 0xff00 ||
        image->blue_mask != 0xff) return 1;

    unsigned detail[2] = {0};
    unsigned char seen[2][256] = {{0}};
    for (int y = 0; y < HEIGHT; ++y) {
        for (int x = 0; x < WIDTH; ++x) {
            unsigned long pixel = XGetPixel(image, x, y);
            rgb[y][x][0] = pixel >> 16;
            rgb[y][x][1] = pixel >> 8;
            rgb[y][x][2] = pixel;
            // Sample the central wallpaper and bottom taskbar independently.
            if ((y >= 150 && y < 570) || y >= HEIGHT - 44) {
                int zone = y >= HEIGHT - 44;
                unsigned char blue = rgb[y][x][2];
                if (!seen[zone][blue]) ++detail[zone];
                seen[zone][blue] = 1;
            }
        }
    }
    XDestroyImage(image);
    XCloseDisplay(display);
    if (detail[0] < 16 || detail[1] < 16) return 2;
    printf("P6\n%d %d\n255\n", WIDTH, HEIGHT);
    return fwrite(rgb, sizeof rgb, 1, stdout) != 1 || fflush(stdout) != 0;
}
