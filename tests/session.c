#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile int shared = 17;

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "restarted")) {
        return shared == 17 && write(atoi(argv[2]), "ok", 2) == 2 ? 23 : 8;
    }
    char path[256];
    ssize_t n = readlink("/proc/self/exe", path, sizeof(path));
    if (n <= 0 || (size_t)n == sizeof(path)) return 1;
    path[n] = 0;
    for (int i = 0; i < 5; i++) {
        int p[2], pair[2], status;
        char fd[16], data[8];
        if (pipe(p) || socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) return 2;
        snprintf(fd, sizeof(fd), "%d", p[1]);
        pid_t child = fork();
        if (child < 0) return 3;
        if (child == 0) {
            shared = 42;
            close(p[0]);
            close(pair[0]);
            if (write(p[1], "a", 1) != 1) _exit(4);
            char *args[] = {path, "restarted", fd, NULL};
            char *env[] = {"LANG=C", NULL};
            execve(path, args, env);
            _exit(5);
        }
        close(p[1]);
        close(pair[1]);
        if (read(pair[0], data, 1) != 0 || shared != 17) return 6;
        if (waitpid(child, &status, 0) != child || !WIFEXITED(status) || WEXITSTATUS(status) != 23) return 7;
        if (read(p[0], data, 3) != 3 || memcmp(data, "aok", 3) || read(p[0], data, 1)) return 9;
        close(p[0]);
        close(pair[0]);
    }
    return write(1, "SESSION_PASS\n", 13) == 13 ? 0 : 10;
}
