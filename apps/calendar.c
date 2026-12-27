#include "console.h"

// Count the days since Monday, January 1 of year 1 in the proleptic
// Gregorian calendar. Compute both the first weekday and length of each month.
__attribute__((noreturn)) void start(void) {
    Report report;
    report.length = 0;
    unsigned year = 2027;
    unsigned prior = year - 1;
    unsigned first = (prior + prior / 4 - prior / 100 + prior / 400) % 7;
    const char *months = "JanFebMarAprMayJunJulAugSepOctNovDec";
    const char *weekdays = "MonTueWedThuFriSatSun";
    text(&report, "Calendar for ");
    number(&report, year, 0);
    text(&report, "\n\nMonth   First day   Days\n");
    for (unsigned month = 1; month <= 12; ++month) {
        unsigned days = 30 + ((month + month / 8) % 2);
        if (month == 2)
            days = 28 + (year % 4 == 0 && (year % 100 != 0 || year % 400 == 0));
        for (unsigned i = 0; i < 3; ++i)
            put(&report, months[3 * (month - 1) + i]);
        text(&report, "     ");
        for (unsigned i = 0; i < 3; ++i)
            put(&report, weekdays[3 * first + i]);
        number(&report, days, 12);
        put(&report, '\n');
        first = (first + days) % 7;
    }
    print_and_exit(&report);
}
