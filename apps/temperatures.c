#include "console.h"

typedef unsigned long DWORD;
typedef void *HANDLE;
__declspec(dllimport) HANDLE __stdcall GetStdHandle(DWORD kind);
__declspec(dllimport) int __stdcall WriteFile(HANDLE handle, const void *bytes,
                                             DWORD length, DWORD *written, void *overlapped);
__declspec(dllimport, noreturn) void __stdcall ExitProcess(unsigned code);

void start(void) {
    Report report;
    report.length = 0;
    text(&report, "Temperature converter\n\n Celsius   Fahrenheit\n");
    for (unsigned c = 0; c <= 100; c += 5) {
        number(&report, c, 6);
        number(&report, c * 9 / 5 + 32, 12);
        put(&report, '\n');
    }
    HANDLE output = GetStdHandle((DWORD)-11);
    DWORD written = 0;
    int ok = WriteFile(output, report.bytes, report.length, &written, 0);
    ExitProcess(ok && written == report.length ? 0 : 1);
}
