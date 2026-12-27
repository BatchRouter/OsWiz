// One executable for a synthetic Windows control and a diskless KernelWiz guest.
typedef unsigned long DWORD;
typedef unsigned short WCHAR;
typedef void *HANDLE;
#define API __declspec(dllimport)
API HANDLE __stdcall GetStdHandle(DWORD);
API int __stdcall WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
API __declspec(noreturn) void __stdcall ExitProcess(unsigned);
API DWORD __stdcall GetFullPathNameW(const WCHAR *, DWORD, WCHAR *, WCHAR **);
API HANDLE __stdcall CreateFileW(const WCHAR *, DWORD, DWORD, void *, DWORD, DWORD, HANDLE);
API int __stdcall ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
API int __stdcall CloseHandle(HANDLE);

void start(void) {
    const WCHAR *relative = L".\\SteamLibrary\\steamapps\\common\\OsWiz Test\\cache\\..\\DATA.TXT";
    WCHAR full[260];
    DWORD n = GetFullPathNameW(relative, 260, full, 0);
    if (!n || n >= 260 || full[1] != ':' || full[2] != '\\' || full[n]) ExitProcess(1);
    HANDLE file = CreateFileW(full, 0x80000000, 1, 0, 3, 0x80, 0);
    if (file == (HANDLE)-1) ExitProcess(2);
    char data[64];
    DWORD first, rest, end, written;
    if (!ReadFile(file, data, 5, &first, 0) || first != 5 ||
        !ReadFile(file, data + first, 59, &rest, 0) || !rest || rest > 59 ||
        !ReadFile(file, data, 1, &end, 0) || end || !CloseHandle(file)) ExitProcess(3);
    if (!WriteFile(GetStdHandle((DWORD)-11), data, first + rest, &written, 0) ||
        written != first + rest) ExitProcess(4);
    ExitProcess(0);
}
