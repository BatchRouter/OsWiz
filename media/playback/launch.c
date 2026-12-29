// Entrypoint inside the dedicated player root. Keep the Qt video window
// interactive and keep the offline test video and all program files read-only.
#define _GNU_SOURCE
#include <grp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "--sample") || access("/OsWiz-1080p60.mp4", R_OK))
        return 2;
    if (geteuid() == 0 && (setgroups(0, NULL) || setgid(65534) || setuid(65534)))
        return 3;
    if (getuid() != 65534 || geteuid() != 65534 ||
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || chdir("/home/wiz"))
        return 4;
    char *env[] = {"HOME=/home/wiz", "USER=wiz", "LOGNAME=wiz", "LANG=C",
                   "DISPLAY=:71", "XDG_RUNTIME_DIR=/home/wiz/run", "QT_QPA_PLATFORM=xcb",
                   "OSWIZ_VLC_RESULT=/tmp/stats", "PATH=/usr/bin", NULL};
    char *args[] = {"/usr/bin/vlc", "--ignore-config", "--no-plugins-cache",
                    "--no-qt-privacy-ask", "--stats", "--extraintf=luaintf",
                    "--lua-intf=owprobe", "--no-play-and-exit", "--no-play-and-pause",
                    "--no-loop", "--no-repeat", "--no-audio", "--no-video-title-show",
                    "--no-metadata-network-access", "--avcodec-hw=none", "--codec=avcodec",
                    "--vout=xcb_x11", "--file-logging", "--logfile=/tmp/player.log",
                    "-vvv", "/OsWiz-1080p60.mp4", NULL};
    execve(args[0], args, env);
    perror("vlc");
    return 5;
}
