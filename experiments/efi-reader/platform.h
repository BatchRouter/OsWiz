// Supplement OVMF's ACPI service on this otherwise table-less, one-vCPU board.
// The firmware owns the published copies, roots and pointer relocation.
#include "tables.h"
#include "gop.h"
enum { TABLE_COUNT = sizeof(acpi_offsets)/sizeof(acpi_offsets[0]) };
_Static_assert(TABLE_COUNT == 4 || TABLE_COUNT == 5, "unexpected ACPI layout");

typedef struct Acpi Acpi;
struct Acpi {
    Status (EFIAPI *install)(Acpi *, const void *, size_t, size_t *);
    Status (EFIAPI *remove)(Acpi *, size_t);
};
static const Guid acpi_id = {0xffe06bdd,0x6107,0x46a6,{0x7b,0xb2,0x5a,0x9c,0x7e,0xc5,0x27,0x5c}};
static const Guid rsdp_id = {0x8868e871,0xe4f1,0x11d3,{0xbc,0x22,0x00,0x80,0xc7,0x3c,0x88,0x81}};
typedef void (EFIAPI *Notify)(Handle, void *);
typedef Status (EFIAPI *CreateEvent)(uint32_t, size_t, Notify, void *, Handle *);
typedef Status (EFIAPI *CloseEvent)(Handle);
_Static_assert(offsetof(Boot, slots7_15[0]) == 80 && offsetof(Boot, slots7_15[4]) == 112, "EFI events");
_Static_assert(offsetof(System, tables) == 112, "EFI configuration table");

static const uint8_t *root(System *system) {
    if (system->count > 64) return NULL;
    for (size_t i = 0; i < system->count; i++) {
        const ConfigEntry *entry = &system->tables[i];
        const uint8_t *a = (const uint8_t *)&entry->id;
        const uint8_t *b = (const uint8_t *)&rsdp_id;
        size_t j = 0;
        while (j < 16 && a[j] == b[j]) j++;
        if (j == 16) return entry->table;
    }
    return NULL;
}

static uint64_t field(const uint8_t *p, size_t n) {
    uint64_t value = 0;
    for (size_t i = 0; i < n; ++i) value |= (uint64_t)p[i] << (8 * i);
    return value;
}

static int checksum(const uint8_t *p, size_t n) {
    uint8_t sum = 0;
    while (n--) sum += *p++;
    return !sum;
}

// Only the identity-mapped, 1 GiB RAM of the isolated board is valid.
static const uint8_t *check_table(uint64_t address, const char *name, size_t minimum) {
    if (address < 0x100000 || address > 0x40000000 - 4096) return NULL;
    const uint8_t *p = (const uint8_t *)(uintptr_t)address;
    size_t n = field(p + 4, 4);
    if (n < minimum || n > 4096) return NULL;
    for (size_t i = 0; i < 4; i++) if (p[i] != (uint8_t)name[i]) return NULL;
    if (p[0] == 'F' && p[1] == 'A' && p[2] == 'C' && p[3] == 'S') return p;
    return checksum(p, n) ? p : NULL;
}

static int verify_acpi(System *system) {
    const uint8_t *r = root(system);
    if (!r || field(r,8) != 0x2052545020445352ULL || r[15] < 2 ||
        field(r+20,4) != 36 || !checksum(r,20) || !checksum(r,36)) return 0;
    const uint8_t *xsdt = check_table(field(r+24,8), "XSDT", 52);
    if (!xsdt || field(xsdt+4,4) != 52 + (TABLE_COUNT == 5 ? 8 : 0)) return 0;
    if (TABLE_COUNT == 5) {
        const uint8_t *hpet = check_table(field(xsdt+52,8), "HPET", 56);
        if (!hpet || field(hpet+4,4) != 56 || field(hpet+36,4) != 0x8086a201 ||
            hpet[40] != 0 || field(hpet+44,8) != 0xfed00000) return 0;
    }
    const uint8_t *fadt = check_table(field(xsdt+36,8), "FACP", 148);
    if (!fadt || !check_table(field(xsdt+44,8), "APIC", 44)) return 0;
    uint64_t facs = field(fadt+132,8);
    if (!facs) facs = field(fadt+36,4);
    return check_table(facs, "FACS", 64) && check_table(field(fadt+140,8), "DSDT", 36);
}

// This notification does not call Boot Services or allocate memory.
static void EFIAPI leaving(Handle event, void *ctx) {
    (void)event;
    (void)ctx;
    text("EFI_EXIT_BOOT_SERVICES\n");
    __asm__ volatile ("outl %0,$0xf4" : : "a"(0x14));
}

static int run_board(Handle image, System *system, Handle volume) {
    Boot *bs = system->boot;
    Handle list[MAX_HANDLES], event = NULL;
    if (root(system) || handles(bs, &acpi_id, list) != 1) return 0;
    Acpi *service = protocol(bs, list[0], &acpi_id);
    if (!service) return 0;
    size_t keys[TABLE_COUNT], count = 0;
    int result = 0;
    CreateEvent create = (CreateEvent)bs->slots7_15[0];
    CloseEvent close = (CloseEvent)bs->slots7_15[4];
    while (count < TABLE_COUNT) {
        const uint8_t *data = acpi_data + acpi_offsets[count];
        Status rc = service->install(service, data, field(data + 4, 4), &keys[count]);
        if (rc) {
            text("EFI_ACPI_INSTALL_ERROR index="); decimal(count);
            text(" status=0x"); hex32(rc); put('\n');
            goto cleanup;
        }
        count++;
    }
    if (!verify_acpi(system)) {
        text("EFI_ACPI_INVALID\n");
        goto cleanup;
    }
    if (TABLE_COUNT == 5) text("EFI_ACPI_OK rsdp=2 xsdt=FACP,APIC,HPET linked=FACS,DSDT\n");
    else text("EFI_ACPI_OK rsdp=2 xsdt=FACP,APIC linked=FACS,DSDT\n");
    if (!install_graphics(bs) || !gop_fb) goto cleanup;
    __asm__ volatile ("outl %0,$0xe9" : : "a"((uint32_t)(uintptr_t)gop_fb) : "memory");
    if (create(0x201, 16, leaving, NULL, &event)) goto cleanup;
    result = load_verified(bs, image, volume);
cleanup:
    if (event && close(event)) result = 0;
    if (!uninstall_graphics(bs)) result = 0;
    while (count) if (service->remove(service, keys[--count])) result = 0;
    return result;
}
