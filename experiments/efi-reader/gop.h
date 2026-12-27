#ifndef OSWIZ_READER_GOP_H
#define OSWIZ_READER_GOP_H
// Boot-services-only x64 GOP for the headless lab. UEFI 2.10 sections 7,
// 10 and 12.9. The backing store is guest RAM, not a hardware aperture.
// Unpublish before returning to firmware. No post-ExitBootServices ownership
// is implied by an EfiLoaderData allocation.
enum { GOP_W = 1024, GOP_H = 768, GOP_BYTES = GOP_W * GOP_H * 4,
       GOP_PAGES = GOP_BYTES / 4096 };
#define GOP_ERR(code) ((1ULL << 63) | (code))
#define GOP_INVALID GOP_ERR(2)
typedef struct { uint8_t blue, green, red, reserved; } GopPixel;
typedef struct {
    uint32_t version, width, height, format, mask[4], pixels_per_line;
} GopInfo;
typedef struct {
    uint32_t max_mode, mode;
    GopInfo *info;
    size_t info_size;
    uint64_t base;
    size_t bytes;
} GopMode;
typedef struct Gop Gop;
struct Gop {
    Status (EFIAPI *query)(Gop *, uint32_t, size_t *, GopInfo **);
    Status (EFIAPI *set)(Gop *, uint32_t);
    Status (EFIAPI *blt)(Gop *, GopPixel *, uint32_t, size_t, size_t,
                         size_t, size_t, size_t, size_t, size_t);
    GopMode *mode;
};
_Static_assert(sizeof(GopInfo) == 36 && sizeof(GopMode) == 40 &&
               sizeof(Gop) == 32 && sizeof(GopPixel) == 4, "x64 GOP ABI");
static const Guid gop_guid = {0x9042a9de,0x23dc,0x4a38,{0x96,0xfb,0x7a,0xde,0xd0,0x80,0x51,0x6a}};
static const Guid gop_path_guid = {0x09576e91,0x6d3f,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
// One hardware vendor node with a private GUID, then End Entire.
static const struct { uint8_t vendor[4]; Guid id; uint8_t end[4]; } gop_path = {
    {1,4,20,0}, {0x20932036,0x3d43,0x4f31,{0xb7,0xb1,0x36,0x11,0x52,0xc4,0x38,0x97}},
    {0x7f,0xff,4,0}
};
_Static_assert(sizeof(gop_path) == 24, "device path size");

static GopInfo gop_info = {0, GOP_W, GOP_H, 1, {0,0,0,0}, GOP_W}; // BGRX
static GopMode gop_mode;
static Gop gop;
static Handle gop_handle;
static Boot *gop_bs;
static GopPixel *gop_fb;

static Status EFIAPI gop_query(Gop *self, uint32_t number, size_t *bytes, GopInfo **info) {
    if (self != &gop || !gop_fb || number || !bytes || !info) return GOP_INVALID;
    void *copy = NULL;
    Status rc = gop_bs->allocate_pool(LOADER_DATA, sizeof(gop_info), &copy);
    if (rc) return rc;
    *(GopInfo *)copy = gop_info;
    *info = copy;
    *bytes = sizeof(gop_info);
    return 0;
}

static Status EFIAPI gop_set(Gop *self, uint32_t number) {
    if (self != &gop || !gop_fb) return GOP_INVALID;
    if (number) return GOP_ERR(3); // EFI_UNSUPPORTED
    for (size_t i = 0; i < GOP_W * GOP_H; ++i) gop_fb[i] = (GopPixel){0,0,0,0};
    return 0;
}

static int gop_rect(size_t x, size_t y, size_t w, size_t h) {
    return x <= GOP_W - w && y <= GOP_H - h;
}

// Caller supplies its own buffer capacity per EFI_GRAPHICS_OUTPUT_PROTOCOL.
// Check stride, arithmetic and disjointness before touching either rectangle.
static int gop_buffer(GopPixel *buf, size_t x, size_t y, size_t w, size_t h, size_t *stride) {
    if (!*stride) {
        if (x || y) return 0;
        *stride = w * 4;
    }
    if (x > SIZE_MAX / 4 - w || (x + w) * 4 > *stride) return 0;
    size_t last, end;
    uintptr_t base = (uintptr_t)buf;
    if (__builtin_add_overflow(y, h - 1, &last) ||
        __builtin_mul_overflow(last, *stride, &end) ||
        __builtin_add_overflow(end, (x + w) * 4, &end) ||
        __builtin_add_overflow(base, end, &end)) return 0;
    return end <= (uintptr_t)gop_fb || base >= (uintptr_t)gop_fb + GOP_BYTES;
}

static Status EFIAPI gop_blt(Gop *self, GopPixel *buf, uint32_t op,
                              size_t sx, size_t sy, size_t dx, size_t dy,
                              size_t w, size_t h, size_t stride) {
    enum { FILL, TO_BUFFER, TO_VIDEO, VIDEO_COPY };
    if (self != &gop || !gop_fb || op > VIDEO_COPY || !w || !h || w > GOP_W || h > GOP_H)
        return GOP_INVALID;
    if ((op != VIDEO_COPY && !buf) ||
        ((op == TO_BUFFER || op == VIDEO_COPY) && !gop_rect(sx, sy, w, h)) ||
        (op != TO_BUFFER && !gop_rect(dx, dy, w, h)) ||
        (op == TO_BUFFER && !gop_buffer(buf, dx, dy, w, h, &stride)) ||
        (op == TO_VIDEO && !gop_buffer(buf, sx, sy, w, h, &stride)))
        return GOP_INVALID;

    GopPixel color = {0,0,0,0};
    if (op == FILL) color = *buf;
    // Reverse the linear traversal for overlapping down/right moves.
    int reverse = op == VIDEO_COPY && (dy > sy || (dy == sy && dx > sx));
    for (size_t i = 0; i < h; ++i) {
        size_t y = reverse ? h - 1 - i : i;
        GopPixel *src = NULL, *dst;
        if (op == TO_VIDEO)
            src = (GopPixel *)((uint8_t *)buf + (sy + y) * stride + sx * 4);
        else if (op != FILL)
            src = gop_fb + (sy + y) * GOP_W + sx;
        if (op == TO_BUFFER)
            dst = (GopPixel *)((uint8_t *)buf + (dy + y) * stride + dx * 4);
        else
            dst = gop_fb + (dy + y) * GOP_W + dx;
        for (size_t j = 0; j < w; ++j) {
            size_t x = reverse ? w - 1 - j : j;
            dst[x] = src ? src[x] : color;
        }
    }
    return 0;
}

// EFI_BOOT_SERVICES slots 2, 3, 37, 38 and 39 in reader.c's abbreviated table.
typedef Status (EFIAPI *GopAlloc)(uint32_t, uint32_t, size_t, uint64_t *);
typedef Status (EFIAPI *GopFree)(uint64_t, size_t);
typedef Status (EFIAPI *GopLocate)(const Guid *, void *, void **);
typedef Status (EFIAPI *GopInstall)(Handle *, ...);
typedef Status (EFIAPI *GopUninstall)(Handle, ...);
_Static_assert(offsetof(Boot, slots0_4[2]) == 40 && offsetof(Boot, slots26_39[11]) == 320,
               "x64 Boot Services slots");

static int uninstall_graphics(Boot *bs) {
    if (!gop_fb) return 1;
    if (gop_handle) {
        GopUninstall remove = (GopUninstall)bs->slots26_39[13];
        if (remove(gop_handle, &gop_path_guid, &gop_path, &gop_guid, &gop, NULL)) return 0;
        gop_handle = NULL;
    }
    GopFree release = (GopFree)bs->slots0_4[3];
    if (release((uintptr_t)gop_fb, GOP_PAGES)) return 0;
    gop_fb = NULL;
    gop_bs = NULL;
    return 1;
}

static int install_graphics(Boot *bs) {
    GopLocate locate = (GopLocate)bs->slots26_39[11];
    GopInstall publish = (GopInstall)bs->slots26_39[12];
    GopAlloc allocate = (GopAlloc)bs->slots0_4[2];
    void *existing = NULL;
    Status rc = locate(&gop_guid, NULL, &existing);
    if (!rc) return existing != NULL;
    if (rc != GOP_ERR(14) || gop_fb) return 0; // EFI_NOT_FOUND only
    uint64_t addr = UINT32_MAX;
    rc = allocate(1, LOADER_DATA, GOP_PAGES, &addr); // AllocateMaxAddress
    if (rc || !addr) return 0;
    gop_bs = bs;
    gop_fb = (GopPixel *)(uintptr_t)addr;
    gop_mode = (GopMode){1, 0, &gop_info, sizeof(gop_info), addr, GOP_BYTES};
    gop = (Gop){gop_query, gop_set, gop_blt, &gop_mode};
    gop_set(&gop, 0);
    Handle handle = NULL;
    rc = publish(&handle, &gop_path_guid, &gop_path, &gop_guid, &gop, NULL);
    if (rc) {
        uninstall_graphics(bs);
        return 0;
    }
    gop_handle = handle;
    if (protocol(bs, handle, &gop_guid) != &gop ||
        protocol(bs, handle, &gop_path_guid) != &gop_path) {
        uninstall_graphics(bs);
        return 0;
    }
    text("EFI_GOP_FB base=0x"); hex32(addr >> 32); hex32(addr);
    text(" bytes=3145728 width=1024 height=768 stride=4096\n");
    return 1;
}
#endif
