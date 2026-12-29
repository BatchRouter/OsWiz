#ifndef OSWIZ_FRAMES_H
#define OSWIZ_FRAMES_H
#include <windows.h>

int vlc_stage(void);

/* Dedicated DPI-aware guest only. Keep the launched process handle alive.
 * On success writes 960*540*4 top-down bytes and the VLC key recipient.
 * 1 copied, 0 skip, -1 fatal. Do not send the buffer on a skip or error. */
int vlc_frame(DWORD pid, unsigned char *bgrx, HWND *target);
/* 1 if both messages were queued, 0 otherwise. */
int vlc_toggle(DWORD pid, HWND target);
#endif
