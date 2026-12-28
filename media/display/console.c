// Linux guest half of one private, non-routable virtio console stream.
#define _GNU_SOURCE
#include <sys/io.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/stat.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>

struct page { uint32_t len; unsigned char data[4092]; };
static void submit(struct page *p, uint16_t port) {
    __asm__ volatile ("outl %0,%w1" : : "a" ((uint32_t)(uintptr_t)p), "d" (port) : "memory");
}

static int serve(const char *name, uint16_t base) {
    if (ioperm(0x5740, 4, 1) != 0 || inl(0x5740) != 0x4b575a31 ||
        ioperm(base, 12, 1) != 0) return 1;
    unsigned profile = inl(base);
    if (profile != 1 && profile != 2) return 1;
    struct page *p = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                          MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
    if (p == MAP_FAILED) return 1;
    umask(0077);
    int server = socket(AF_UNIX, SOCK_STREAM, 0);
    struct sockaddr_un addr = {.sun_family=AF_UNIX};
    snprintf(addr.sun_path, sizeof addr.sun_path, "/run/wiz/%s.sock", name);
    if (server < 0 || bind(server, (struct sockaddr *)&addr, sizeof addr) || listen(server,1)) return 1;
    printf("KWL_CONSOLE_LISTEN %s\n", name);
    fflush(stdout);
    int client = accept(server, NULL, NULL);
    close(server);
    unlink(addr.sun_path);
    if (client < 0) return 1;
    fprintf(stderr, "KWL_CONSOLE_OPEN %s\n", name);
    int seen = 0;
    for (;;) {
        int work = 0;
        for (int i = 0; i < 32; ++i) {
            p->len = 0;
            submit(p, base + 4);
            if (!p->len) break;
            if (p->len > sizeof p->data) return 1;
            for (size_t j = 0; j < p->len;) {
                ssize_t n = send(client, p->data+j, p->len-j, MSG_NOSIGNAL);
                if (n <= 0) return 1;
                j += (size_t)n;
            }
            if (!seen) { fprintf(stderr, "KWL_CONSOLE_RX %s\n", name); seen = 1; }
            work = 1;
        }
        ssize_t n = recv(client, p->data, sizeof p->data, MSG_DONTWAIT);
        if (!n) return 0;
        if (n > 0) {
            int retries = 0;
            do {
                p->len = (uint32_t)n;
                submit(p, base + 8);
                if (p->len) break;
                if (++retries > 500) return 1;
                usleep(1000);
            } while (1);
            work = 1;
        } else if (errno != EAGAIN && errno != EINTR) return 1;
        if (!work) usleep(10000);
    }
}

int main(int argc, char **argv) {
    char cmd[2048];
    FILE *f = fopen("/proc/cmdline", "r");
    if (!f || !fgets(cmd, sizeof cmd, f) || !strstr(cmd, " oswiz.mode=desktop oswiz.link=1")) return 1;
    fclose(f);
    if (argc == 3 && !strcmp(argv[1], "--apps")) {
        uint16_t base = !strcmp(argv[2], "windows") ? 0x5750 :
                        !strcmp(argv[2], "macos") ? 0x5760 :
                        !strcmp(argv[2], "surfaces") ? 0x5770 : 0;
        return !base || ioperm(base, 4, 1) || inl(base) != 2;
    }
    if (argc != 1) return 2;
    // Separate processes isolate stalls in one viewer from the other.
    if (fork() == 0) return serve("macos", 0x5760);
    if (fork() == 0) return serve("surfaces", 0x5770);
    return serve("windows", 0x5750);
}
