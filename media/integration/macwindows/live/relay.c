// Guest-only X11 harness. A virtio port is a character device, while the
// unmodified viewer uses send() for its button replies on a Unix socket.
#define _GNU_SOURCE
#include <X11/Xlib.h>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

static void check(int ok, const char *stage) {
    if (!ok) {
        fprintf(stderr, "OW_X11_ERROR %s\n", stage);
        exit(1);
    }
}

static pid_t child(void) {
    pid_t pid = fork();
    check(pid >= 0, "fork");
    return pid;
}

static void reap(pid_t pid, const char *name) {
    int status;
    check(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && !WEXITSTATUS(status), name);
}

static void forward(int port, int viewer) {
    // At most one button may leave the guest. The app relay and the owned
    // Swift panel independently verify the window, revision and coordinates.
    unsigned char buf[16384];
    size_t sent = 0;
    struct pollfd peers[] = {{port, POLLIN, 0}, {viewer, POLLIN, 0}};
    for (;;) {
        check(poll(peers, 2, 30000) > 0, "transport timeout");
        for (int i = 0; i < 2; ++i) {
            if (!peers[i].revents) continue;
            ssize_t n = read(peers[i].fd, buf, sizeof buf);
            if (!i && !n) {
                check(sent == 20, "button size");
                return;
            }
            check(n > 0, "stream");
            if (i) {
                sent += (size_t)n;
                check(sent <= 20, "unexpected input");
            }
            for (ssize_t off = 0; off < n;) {
                ssize_t count = write(peers[1-i].fd, buf + off, (size_t)(n-off));
                check(count > 0, "write");
                off += count;
            }
        }
    }
}

int main(void) {
    check(getppid() == 1 && geteuid() == 0, "boot");
    alarm(75);
    int port = open("/dev/vport0p1", O_RDWR | O_CLOEXEC);
    check(port >= 0, "port");
    check(!setgroups(0, NULL) && !setgid(65534) && !setuid(65534), "privileges");
    pid_t x = child();
    if (!x) {
        execl("/usr/bin/Xvfb", "Xvfb", ":91", "-noreset", "-nolisten", "tcp",
              "-screen", "0", "1920x1080x24", "-ac", (char *)NULL);
        _exit(1);
    }
    Display *display = NULL;
    for (int i = 0; i < 300 && !(display = XOpenDisplay(":91")); i++) usleep(50000);
    check(display != NULL, "Xvfb");
    XCloseDisplay(display);
    struct sockaddr_un addr = {.sun_family = AF_UNIX, .sun_path = "/run/test/viewer"};
    int server = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0), line[2];
    check(server >= 0 && !bind(server, (struct sockaddr *)&addr, sizeof addr) &&
          !listen(server, 1) && !pipe2(line, O_CLOEXEC), "endpoint");
    pid_t observer = child();
    if (!observer) {
        check(dup2(line[0], STDIN_FILENO) >= 0, "observer pipe");
        execl("/bin/observe", "observe", "--owned-panels", (char *)NULL);
        _exit(1);
    }
    pid_t app = child();
    if (!app) {
        check(dup2(line[1], STDOUT_FILENO) >= 0, "viewer pipe");
        execl("/bin/mac-viewer", "mac-viewer", addr.sun_path, (char *)NULL);
        _exit(1);
    }
    close(line[0]);
    close(line[1]);
    int viewer = accept(server, NULL, NULL);
    check(viewer >= 0, "viewer");
    close(server);
    puts("OW_X11_READY");
    fflush(stdout);
    forward(port, viewer);
    close(viewer);
    close(port);
    reap(app, "viewer exit");
    reap(observer, "observer exit");
    kill(x, SIGTERM);
    return 0;
}
