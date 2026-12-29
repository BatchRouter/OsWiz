// Only for the disposable, single-display Windows playback fixture.
#define WIN32_LEAN_AND_MEAN
#include "frames.h"
#include <dwmapi.h>
#include <string.h>

enum { W = 960, H = 540 };
static const RECT screen = {0, 0, W * 2, H * 2};
// Numeric failure stages only. Never report handles, window labels or input.
static int stage;
int vlc_stage(void) { return stage; }

static int owned(HWND w, DWORD pid) {
    DWORD actual = 0;
    return w && pid && GetWindowThreadProcessId(w, &actual) && actual == pid;
}

static int fullscreen(HWND w, DWORD pid) {
    POINT origin = {0, 0};
    RECT r;
    return owned(w, pid) && IsWindowVisible(w) && !IsIconic(w) &&
           GetClientRect(w, &r) && EqualRect(&r, &screen) &&
           ClientToScreen(w, &origin) && !origin.x && !origin.y;
}

struct view {
    DWORD pid;
    HWND root;
    int clear;
};

// EnumWindows visits top-level windows in Z order. Stop at VLC or the
// first visible overlap, including non-activating and transparent overlays.
static BOOL CALLBACK above(HWND w, LPARAM arg) {
    struct view *v = (struct view *)arg;
    if (w == v->root) {
        v->clear = 1;
        return FALSE;
    }
    RECT bounds, overlap;
    DWORD cloaked = 0;
    if (SUCCEEDED(DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked)
        return TRUE;
    return !IsWindowVisible(w) || IsIconic(w) ||
           (GetWindowRect(w, &bounds) && !IntersectRect(&overlap, &bounds, &screen));
}

static BOOL CALLBACK child(HWND w, LPARAM arg) {
    struct view *v = (struct view *)arg;
    if (IsWindowVisible(w) && !owned(w, v->pid))
        v->clear = 0;
    return v->clear;
}

static BOOL CALLBACK find_root(HWND w, LPARAM arg) {
    struct view *v = (struct view *)arg;
    if (!fullscreen(w, v->pid))
        return TRUE;
    v->root = w;
    return FALSE;
}

static HWND surface(DWORD pid, HWND root) {
    stage = 1;
    if (!root || !owned(root, pid))
        return NULL;
    stage = 2;
    if (!fullscreen(root, pid) ||
        GetSystemMetrics(SM_CXSCREEN) != W * 2 || GetSystemMetrics(SM_CYSCREEN) != H * 2)
        return NULL;
    struct view v = {pid, root, 0};
    stage = 3;
    EnumWindows(above, (LPARAM)&v);
    if (!v.clear)
        return NULL;
    EnumChildWindows(root, child, (LPARAM)&v);
    stage = 4;
    // Qt may exclude the video child from its own client DC.
    HWND w = WindowFromPoint((POINT){W, H});
    return v.clear && fullscreen(w, pid) && GetAncestor(w, GA_ROOT) == root ? w : NULL;
}

static int fixture(const unsigned char *pixels) {
    // clip.py has a black header with a moving white bar. During a torn
    // update a row may miss the bar entirely or show parts of two bars.
    for (int y = 3; y < 48; y += 5) {
        int white = 0;
        for (int x = 2; x < W; x += 4) {
            const unsigned char *p = pixels + 4 * (y * W + x);
            if (p[0] < 48 && p[1] < 48 && p[2] < 48)
                continue;
            if (y < 8 || y >= 40 || p[0] < 200 || p[1] < 200 || p[2] < 200 || ++white > 24)
                return 0;
        }
    }
    // Require all six testsrc2 bands, allowing the moving shapes to
    // obscure up to a quarter of the samples in each band.
    static const unsigned masks[] = {4, 2, 6, 1, 5, 3};
    for (int i = 0; i < 6; ++i) {
        int matches = 0, samples = 0;
        for (int y = 56; y < H; y += 16) {
            for (int x = 8; x < 160; x += 16) {
                const unsigned char *p = pixels + 4 * (y * W + i * 160 + x);
                int ok = 1;
                for (int c = 0; c < 3; ++c)
                    ok &= (masks[i] & (1u << c)) ? p[c] > 192 : p[c] < 64;
                matches += ok;
                ++samples;
            }
        }
        if (matches * 4 < samples * 3)
            return 0;
    }
    return 1;
}

int vlc_frame(DWORD pid, unsigned char *bgrx, HWND *target) {
    if (!pid || !bgrx || !target)
        return -1;
    *target = NULL;
    // A fullscreen VLC video may be topmost without keyboard focus. Never
    // change foreground focus. Prove the visible surface on each read.
    struct view v = {pid, NULL, 0};
    EnumWindows(find_root, (LPARAM)&v);
    HWND root = v.root;
    HWND video = surface(pid, root);
    if (!video)
        return 0;
    stage = 5;
    HDC src = GetDC(video);
    if (!src)
        return 0;
    int result = 0;
    RECT clip;
    stage = 6;
    if (GetClipBox(src, &clip) != SIMPLEREGION || !EqualRect(&clip, &screen))
        goto done;
    BITMAPINFO info = {0};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = W;
    info.bmiHeader.biHeight = -H;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;
    void *bits = NULL;
    HDC dst = CreateCompatibleDC(src);
    HBITMAP image = CreateDIBSection(src, &info, DIB_RGB_COLORS, &bits, NULL, 0);
    HGDIOBJ old = dst && image ? SelectObject(dst, image) : NULL;
    stage = 7;
    if (!old || !SetStretchBltMode(dst, COLORONCOLOR)) {
        result = -1;
    } else if (StretchBlt(dst, 0, 0, W, H, src, 0, 0, W * 2, H * 2, SRCCOPY) &&
               GdiFlush() && surface(pid, root) == video && (stage = 8, fixture(bits))) {
        memcpy(bgrx, bits, W * H * 4);
        *target = root;
        result = 1;
    }
    if (old)
        SelectObject(dst, old);
    if (dst)
        DeleteDC(dst);
    if (image)
        DeleteObject(image);
done:
    ReleaseDC(video, src);
    return result;
}

int vlc_toggle(DWORD pid, HWND target) {
    return surface(pid, target) &&
           PostMessageW(target, WM_KEYDOWN, VK_SPACE, 0x00390001) &&
           owned(target, pid) && PostMessageW(target, WM_KEYUP, VK_SPACE, 0xc0390001);
}
