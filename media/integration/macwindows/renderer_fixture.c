// Test adapter for one in-memory viewer. No X11, screen access or pixel output.
#include "renderer.h"
#include <stdlib.h>

static struct renderer viewer;
static unsigned char *images[MAX_WINDOWS];

void fixture_reset(void) {
    for (int i = 0; i < MAX_WINDOWS; ++i) {
        free(images[i]);
        images[i] = NULL;
    }
    viewer = (struct renderer){0};
}

int fixture_frame(const unsigned char *data, size_t size, char *marker, size_t capacity) {
    struct record r;
    if (size < HEADER || decode(&viewer, data, &r) ||
        size - HEADER != (size_t)r.dw * r.dh * 4) return -1;
    unsigned char **image = &images[r.s - viewer.surfaces];
    if (r.op == KEY || r.op == CLOSE) {
        unsigned char *next = r.op == KEY ? malloc((size_t)r.w * r.h * 4) : NULL;
        if (r.op == KEY && !next) return -1;
        free(*image);
        *image = next;
    }
    render(&viewer, &r, *image, data + HEADER);
    return receipt(&viewer, &r, marker, capacity);
}

int fixture_matches(uint32_t id, int width, int height, const unsigned char *expected, size_t size) {
    for (int i = 0; i < MAX_WINDOWS; ++i) {
        const struct canvas *s = &viewer.surfaces[i];
        if (!id || s->id != id) continue;
        if (width != s->width || height != s->height || size != (size_t)width * height * 4) return 0;
        if (!size) return images[i] == NULL;
        return images[i] && !memcmp(images[i], expected, size);
    }
    return 0;
}

int fixture_press(uint32_t id, int x, int y, unsigned char *packet) {
    for (int i = 0; i < MAX_WINDOWS; ++i) {
        const struct canvas *s = &viewer.surfaces[i];
        if (s->id == id) return button_packet(&viewer, s, x, y, packet);
    }
    return -1;
}
