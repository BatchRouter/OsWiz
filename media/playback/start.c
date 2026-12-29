// Bootstrap for a separate, enrolled Audit Mode playback lab only.
// The supervisor locks and verifies both CDs before starting the guest.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string.h>

static int disc(const char *drive, const char *label) {
    char actual[32];
    return GetDriveTypeA(drive) == DRIVE_CDROM &&
           GetVolumeInformationA(drive, actual, sizeof(actual), NULL, NULL, NULL, NULL, 0) &&
           !strcmp(actual, label);
}

int main(int argc, char **argv) {
    char path[MAX_PATH];
    if (argc != 2 || strcmp(argv[1], "--guest-launcher") ||
        !GetModuleFileNameA(NULL, path, MAX_PATH) ||
        _stricmp(path, "D:\\OSWIZ.EXE") || !disc("D:\\", "OSWIZTOOLS"))
        return 2;
    for (int i = 0; i < 80 && !disc("E:\\", "OWVIDEO"); ++i)
        Sleep(250);
    if (!disc("E:\\", "OWVIDEO"))
        return 3;
    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    WCHAR command[] = L"E:\\OWVIDEO.EXE --guest-sample";
    startup.cb = sizeof(startup);
    if (!CreateProcessW(L"E:\\OWVIDEO.EXE", command, NULL, NULL, FALSE,
                        CREATE_NO_WINDOW, NULL, L"E:\\", &startup, &process))
        return 4;
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;
}
