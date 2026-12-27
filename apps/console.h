// Small buffer shared by the standalone guest programs. All three reports
// fit in one write and treat an incomplete write as a failed run.
typedef struct {
    char bytes[768];
    unsigned length;
} Report;

static void put(Report *report, char c) {
    if (report->length < sizeof(report->bytes))
        report->bytes[report->length++] = c;
}

static void text(Report *report, const char *s) {
    while (*s)
        put(report, *s++);
}

static void number(Report *report, unsigned n, unsigned width) {
    char digits[10];
    unsigned count = 0;
    do {
        digits[count++] = '0' + n % 10;
        n /= 10;
    } while (n);
    while (width > count) {
        put(report, ' ');
        --width;
    }
    while (count)
        put(report, digits[--count]);
}

#if defined(__linux__) || defined(__APPLE__)
#if defined(__APPLE__)
#define WRITE_NR 0x02000004
#define EXIT_NR  0x02000001
#else
#define WRITE_NR 1
#define EXIT_NR  60
#endif

__attribute__((noreturn)) static void print_and_exit(const Report *report) {
    long written;
#if defined(__APPLE__)
    // Darwin returns errno with the carry flag set on error.
    unsigned char failed;
    __asm__ volatile("syscall" : "=a"(written), "=@ccc"(failed)
                     : "a"(WRITE_NR), "D"(1), "S"(report->bytes), "d"(report->length)
                     : "rcx", "r11", "memory");
#else
    // The Linux x86-64 ABI reports errors as negative return values.
    __asm__ volatile("syscall" : "=a"(written)
                     : "a"(WRITE_NR), "D"(1), "S"(report->bytes), "d"(report->length)
                     : "rcx", "r11", "cc", "memory");
    int failed = written < 0;
#endif
    int status = failed || written != report->length;
    __asm__ volatile("syscall" : : "a"(EXIT_NR), "D"(status) : "rcx", "r11", "cc", "memory");
    __builtin_unreachable();
}
#endif
