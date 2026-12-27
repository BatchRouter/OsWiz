#include "console.h"

// Linux supplies a 16-byte aligned stack to _start, with no return address.
__attribute__((noreturn, force_align_arg_pointer)) void _start(void) {
    Report report;
    report.length = 0;
    text(&report, "Prime numbers through 100\n\n");
    unsigned count = 0;
    unsigned sum = 0;
    for (unsigned n = 2; n <= 100; ++n) {
        unsigned divisor = 2;
        while (divisor * divisor <= n && n % divisor)
            ++divisor;
        if (divisor * divisor <= n)
            continue;
        sum += n;
        number(&report, n, 4);
        if (++count % 5 == 0)
            put(&report, '\n');
    }
    text(&report, "\nCount: ");
    number(&report, count, 0);
    text(&report, "   Sum: ");
    number(&report, sum, 0);
    put(&report, '\n');
    print_and_exit(&report);
}
