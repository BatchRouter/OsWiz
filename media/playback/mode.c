// Optional lab-only, session-only request. No registry update or custom mode.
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
    if (argc != 2 || strcmp(argv[1], "--temporary-1080p") ||
        !disc("D:\\", "OSWIZTOOLS") || !disc("E:\\", "OWVLC"))
        return 2;
    DEVMODEW mode = {0};
    mode.dmSize = sizeof(mode);
    if (!EnumDisplaySettingsW(NULL, ENUM_CURRENT_SETTINGS, &mode))
        return 3;
    if (mode.dmPelsWidth == 1920 && mode.dmPelsHeight == 1080)
        return 0;
    mode.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT;
    mode.dmPelsWidth = 1920;
    mode.dmPelsHeight = 1080;
    if (ChangeDisplaySettingsW(&mode, CDS_TEST) != DISP_CHANGE_SUCCESSFUL ||
        ChangeDisplaySettingsW(&mode, 0) != DISP_CHANGE_SUCCESSFUL)
        return 4;
    return !(EnumDisplaySettingsW(NULL, ENUM_CURRENT_SETTINGS, &mode) &&
             mode.dmPelsWidth == 1920 && mode.dmPelsHeight == 1080);
}
