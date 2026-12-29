// Shared WZM1 state and tightly packed 32-bit pixel operations. No display APIs.
#ifndef OSWIZ_MAC_RENDERER_H
#define OSWIZ_MAC_RENDERER_H
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { KEY = 1, PATCH, MOVE, CLOSE };
enum { MAX_WINDOWS = 4, MAX_WIDTH = 2048, MAX_HEIGHT = 1536, HEADER = 40 };
struct canvas {
    uint32_t id, revision;
    int width, height;
};
struct renderer {
    struct canvas surfaces[MAX_WINDOWS];
    uint32_t pid, seq;
};
struct record {
    struct canvas *s;
    uint32_t owner, id, op;
    int32_t x, y;
    int w, h, dx, dy, dw, dh;
};

static unsigned u16(const unsigned char *p) {
    return p[0] | (unsigned)p[1] << 8;
}

static uint32_t u32(const unsigned char *p) {
    return u16(p) | (uint32_t)u16(p + 2) << 16;
}

static int decode(struct renderer *v, const unsigned char *p, struct record *r) {
    uint32_t owner = u32(p + 4), id = u32(p + 8);
    if (memcmp(p, "WZM1", 4) || !owner || !id || (v->pid && v->pid != owner) ||
        v->seq == UINT32_MAX || u32(p + 12) != v->seq + 1) return -1;
    struct canvas *s = NULL;
    for (int i = 0; i < MAX_WINDOWS; ++i) {
        if (!v->surfaces[i].id || v->surfaces[i].id == id) {
            s = &v->surfaces[i];
            break;
        }
    }
    if (!s || (s->id && !s->width)) return -1; // Closed IDs stay reserved.
    *r = (struct record){
        .s = s, .owner = owner, .id = id, .op = u32(p + 36),
        .x = (int32_t)u32(p + 16), .y = (int32_t)u32(p + 20),
        .w = u16(p + 24), .h = u16(p + 26), .dx = u16(p + 28), .dy = u16(p + 30),
        .dw = u16(p + 32), .dh = u16(p + 34)
    };
    if (!s->id && r->op != KEY) return -1;
    if (r->op == CLOSE || r->op == MOVE) {
        if (r->dx || r->dy || r->dw || r->dh) return -1;
        if (r->op == CLOSE) return (r->x || r->y || r->w || r->h) ? -1 : 0;
    } else if (r->op == KEY || r->op == PATCH) {
        if (!r->dw || !r->dh || r->dx + r->dw > r->w || r->dy + r->dh > r->h)
            return -1;
        if (r->op == KEY && (r->dw != r->w || r->dh != r->h)) return -1;
    } else return -1;
    if (!r->w || !r->h || r->w > MAX_WIDTH || r->h > MAX_HEIGHT) return -1;
    if (r->op != KEY && (s->width != r->w || s->height != r->h)) return -1;
    return 0;
}

// Commit only after the entire decoded payload is available. The caller
// supplies a new tightly packed buffer for KEY and the existing one for PATCH.
static void render(struct renderer *v, const struct record *r,
                   unsigned char *dest, const unsigned char *pixels) {
    if (r->op == KEY) {
        memcpy(dest, pixels, (size_t)r->w * r->h * 4);
    } else if (r->op == PATCH) {
        for (int i = 0; i < r->dh; ++i)
            memcpy(dest + ((r->dy + i) * r->w + r->dx) * 4,
                   pixels + i * r->dw * 4, r->dw * 4);
    }
    v->pid = r->owner;
    *r->s = (struct canvas){r->id, ++v->seq, r->w, r->h};
}

static int receipt(const struct renderer *v, const struct record *r, char *out, size_t capacity) {
    int n = snprintf(out, capacity, "KWL_MAC_WINDOW pid=%u id=%u seq=%u op=%u x=%d y=%d width=%d height=%d",
                     v->pid, r->id, v->seq, r->op, r->x, r->y, r->w, r->h);
    return n < 0 || (size_t)n >= capacity ? -1 : 0;
}

// Called only for a negotiated button channel. Coordinates are window-local.
static int button_packet(const struct renderer *v, const struct canvas *s,
                         int x, int y, unsigned char packet[20]) {
    if (!s->revision || x < 0 || y < 0 || x >= s->width || y >= s->height) return -1;
    memcpy(packet, "WZB1", 4);
    uint32_t fields[] = {v->pid, s->id, s->revision, (uint32_t)x | (uint32_t)y << 16};
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 4; ++j)
            packet[4 + 4*i + j] = (unsigned char)(fields[i] >> (8*j));
    return 0;
}
#endif
