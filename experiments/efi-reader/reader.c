// Freestanding x64 UEFI lab application. No library, OS loader or host API.
#include <stddef.h>
#include <stdint.h>

#define EFIAPI __attribute__((ms_abi))
typedef uint64_t Status;
typedef void *Handle;
typedef struct { uint32_t a; uint16_t b, c; uint8_t d[8]; } Guid;
typedef struct File File;
typedef struct Fs Fs;

// Only the slots this program calls are typed. Numbering follows EFI_BOOT_SERVICES.
typedef struct {
    uint64_t header[3];
    void *slots0_4[5];
    Status (EFIAPI *allocate_pool)(uint32_t, size_t, void **);
    Status (EFIAPI *free_pool)(void *);
    void *slots7_15[9];
    Status (EFIAPI *handle_protocol)(Handle, const Guid *, void **);
    void *slots17_18[2];
    Status (EFIAPI *locate_handle)(uint32_t, const Guid *, void *, size_t *, Handle *);
    void *slots20_21[2];
    Status (EFIAPI *load)(uint8_t, Handle, void *, void *, size_t, Handle *);
    Status (EFIAPI *start)(Handle, size_t *, uint16_t **);
    void *exit_slot;
    Status (EFIAPI *unload)(Handle);
    void *slots26_39[14];
    Status (EFIAPI *calculate_crc32)(void *, size_t, uint32_t *);
} Boot;
typedef struct { uint64_t prefix[3]; Status (EFIAPI *time)(void *,void *); } Runtime;
typedef struct { Guid id; const uint8_t *table; } ConfigEntry;
typedef struct {
    uint64_t prefix[11]; Runtime *runtime; Boot *boot;
    size_t count; ConfigEntry *tables;
} System;
typedef struct { uint64_t prefix[3]; Handle device; void *file_path, *reserved; uint64_t options_size; void *options; void *base; uint64_t size; uint32_t code, data; } Loaded;
struct Fs {
    uint64_t revision;
    Status (EFIAPI *open_volume)(Fs *, File **);
};
struct File {
    uint64_t revision;
    Status (EFIAPI *open)(File *, File **, const uint16_t *, uint64_t, uint64_t);
    Status (EFIAPI *close)(File *);
    void *delete_slot;
    Status (EFIAPI *read)(File *, size_t *, void *);
    void *slots5_7[3];
    Status (EFIAPI *get_info)(File *, const Guid *, size_t *, void *);
};

_Static_assert(sizeof(void *) == 8 && sizeof(wchar_t) == 2, "x64 EFI with CHAR16");
_Static_assert(offsetof(Boot, calculate_crc32) == 344, "boot table layout");
_Static_assert(offsetof(File, get_info) == 64, "file protocol layout");

static const Guid loaded_id = {0x5b1b31a1,0x9562,0x11d2,{0x8e,0x3f,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const Guid block_id  = {0x964e5b21,0x6459,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const Guid fs_id     = {0x964e5b22,0x6459,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const Guid info_id   = {0x09576e92,0x6d3f,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const uint16_t path[] = L"\\EFI\\BOOT\\BOOTX64.EFI";

static void put(char c) { __asm__ volatile ("outb %0,$0xe9" : : "a"(c)); }
static void text(const char *s) { while (*s) put(*s++); }
static void decimal(size_t n) {
    char digits[20];
    unsigned count = 0;
    do { digits[count++] = '0' + n % 10; n /= 10; } while (n);
    while (count) put(digits[--count]);
}
static void hex32(uint32_t n) {
    for (int shift = 28; shift >= 0; shift -= 4)
        put("0123456789abcdef"[(n >> shift) & 15]);
}

enum { BY_PROTOCOL = 2, LOADER_DATA = 2, MAX_HANDLES = 64, MAX_BYTES = 4 << 20 };
static size_t handles(Boot *bs, const Guid *guid, Handle *list) {
    size_t bytes = MAX_HANDLES * sizeof(Handle);
    if (bs->locate_handle(BY_PROTOCOL, guid, NULL, &bytes, list)
        || bytes % sizeof(Handle) || bytes > MAX_HANDLES * sizeof(Handle))
        return 0;
    return bytes / sizeof(Handle);
}

static void *protocol(Boot *bs, Handle handle, const Guid *id) {
    void *interface = NULL;
    return bs->handle_protocol(handle, id, &interface) ? NULL : interface;
}

typedef struct { size_t bytes; uint32_t crc; Handle volume; } Result;

#ifdef READER_LOAD
_Static_assert(offsetof(Boot, load) == 200 && offsetof(Boot, unload) == 224, "image services");
_Static_assert(offsetof(Loaded, base) == 64, "loaded image layout");
static const Guid device_path = {0x09576e91,0x6d3f,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};

// Use the filesystem handle selected by the independent file read above.
// Append a media file-path node to its existing firmware device path.
static int load_verified(Boot *bs, Handle parent, Handle volume) {
    const uint8_t *base = protocol(bs, volume, &device_path);
    uint8_t full[1024];
    if (!base) return 0;
    size_t n = 0;
    for (;;) {
        if (n > sizeof(full) - 8 - sizeof(path)) return 0;
        size_t len = base[n + 2] | ((size_t)base[n + 3] << 8);
        if (base[n] == 0x7f) {
            if (base[n + 1] != 0xff || len != 4) return 0;
            break;
        }
        if (len < 4 || len > sizeof(full) - n) return 0;
        for (size_t j = 0; j < len; j++, n++) full[n] = base[n];
    }
    full[n++] = 4;
    full[n++] = 4;
    full[n++] = sizeof(path) + 4;
    full[n++] = 0;
    for (size_t j = 0; j < sizeof(path); j++) full[n++] = ((const uint8_t *)path)[j];
    full[n++] = 0x7f;
    full[n++] = 0xff;
    full[n++] = 4;
    full[n] = 0;
    Handle child = NULL;
    Status rc = bs->load(0, parent, full, NULL, 0, &child);
    if (rc || !child) {
        text("EFI_LOAD_ERROR status=0x"); hex32(rc); put('\n');
        return 0;
    }
    Loaded *image = protocol(bs, child, &loaded_id);
    if (!image || image->device != volume || !image->base || !image->size
        || image->size > 16 * 1024 * 1024 || image->code != 1 || image->data != 2)
        return 0;
    text("EFI_IMAGE_LOADED bytes="); decimal(image->size); text(" type=application\n");
#ifdef READER_START
    text("EFI_CALL_START\n");
    rc = bs->start(child, NULL, NULL);
    text("EFI_RETURN status=0x"); hex32(rc >> 32); hex32(rc); put('\n');
    // EFI_TIMEOUT is a deliberate endpoint when nobody presses a key.
    // Send a distinct debug exit so it cannot pass a load-only test.
    return rc == ((1ULL << 63) | 18) ? 2 : 0;
#else
    if (bs->unload(child)) return 0;
    text("EFI_IMAGE_UNLOADED\n");
    return 1;
#endif
}
#endif
static int inspect_file(Boot *bs, File *file, Result *result) {
    // EFI_FILE_INFO starts with Size and FileSize. The fixed path fits this buffer.
    uint64_t info[64];
    size_t length = sizeof(info);
    if (file->get_info(file, &info_id, &length, info) || length < 80
        || length > sizeof(info) || !info[1] || info[1] > MAX_BYTES)
        return 0;
    void *data;
    if (bs->allocate_pool(LOADER_DATA, info[1], &data)) return 0;
    size_t bytes = info[1];
    int ok = !file->read(file, &bytes, data) && bytes == info[1]
        && !bs->calculate_crc32(data, bytes, &result->crc);
    result->bytes = bytes;
    bs->free_pool(data);
    return ok;
}

static int inspect(Boot *bs, Handle image, Result *result) {
    Handle blocks[MAX_HANDLES], filesystems[MAX_HANDLES];
    size_t nb = handles(bs, &block_id, blocks);
    size_t nf = handles(bs, &fs_id, filesystems);
    text("EFI_READER_HANDLES block="); decimal(nb);
    text(" fs="); decimal(nf); put('\n');
    Loaded *loaded = protocol(bs, image, &loaded_id);
    if (!loaded || !loaded->device || !nb || nf < 2) return 0;
    for (size_t i = 0; i < nf; ++i) {
        Handle h = filesystems[i];
        if (h == loaded->device) continue;  // Never count our own BOOTX64.EFI.
        size_t j = 0;
        while (j < nb && blocks[j] != h) ++j;
        if (j == nb) continue;
        Fs *fs = protocol(bs, h, &fs_id);
        File *root, *file;
        if (!fs || fs->open_volume(fs, &root)) continue;
        Status status = root->open(root, &file, path, 1, 0);  // EFI_FILE_MODE_READ
        root->close(root);
        if (status) continue;
        result->volume = h;
        int ok = inspect_file(bs, file, result);
        file->close(file);
        return ok;
    }
    return 0;
}

#ifdef READER_BOARD
#include "platform.h"
#endif

Status EFIAPI efi_main(Handle image, System *system) {
    Result result;
    text("EFI_READER_START\n");
#ifdef READER_LOAD
    uint32_t t[4] = {0};
    Status tr = system->runtime->time(t, NULL);
    text("EFI_TIME status=0x"); hex32(tr); text(" year="); decimal(t[0] & 0xffff); put(10);
    if (tr || t[0] != 0x010107ea) return (1ULL<<63) | 7;
#endif
    int ok = inspect(system->boot, image, &result);
    if (ok) {
        text("EFI_READER_OK bytes="); decimal(result.bytes);
        text(" crc32=0x"); hex32(result.crc); put('\n');
#ifdef READER_BOARD
        ok = run_board(image, system, result.volume);
#elif defined(READER_LOAD)
        ok = load_verified(system->boot, image, result.volume);
#endif
    } else {
        text("EFI_READER_MISSING\n");
    }
    __asm__ volatile ("outl %0,$0xf4" : : "a"(ok == 2 ? 0x12 : ok ? 0x10 : 0x11));
    return ok ? 0 : (1ULL << 63) | 14;  // EFI_NOT_FOUND
}
