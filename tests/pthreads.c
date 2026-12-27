// Exercise real glibc thread creation, per-thread TLS, FP state, joins and waits.
#define _GNU_SOURCE
#include <errno.h>
#include <linux/futex.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <xmmintrin.h>

static _Thread_local uintptr_t mine;
static pthread_barrier_t barrier;
static pid_t tids[4];
static int word;

static void *worker(void *arg) {
    uintptr_t id = (uintptr_t)arg;
    mine = id;
    tids[id - 1] = gettid();
    _MM_SET_ROUNDING_MODE(id & 1 ? _MM_ROUND_DOWN : _MM_ROUND_UP);
    pthread_barrier_wait(&barrier);
    for (unsigned i = 0; i < 16; ++i) {
        if (sched_yield() || mine != id || gettid() != tids[id - 1] ||
            _MM_GET_ROUNDING_MODE() != (id & 1 ? _MM_ROUND_DOWN : _MM_ROUND_UP))
            return NULL;
    }
    const struct timespec delay = {0, 1000000};
    if (nanosleep(&delay, NULL))
        return NULL;
    return arg;
}

int main(void) {
    pthread_t workers[4];
    pthread_attr_t attr;
    if (pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 256 * 1024) ||
        pthread_barrier_init(&barrier, NULL, 4))
        return 1;
    for (unsigned round = 0; round < 14; ++round) {
        for (uintptr_t i = 0; i < 4; ++i)
            if (pthread_create(&workers[i], &attr, worker, (void *)(i + 1)))
                return 2;
        for (uintptr_t i = 0; i < 4; ++i) {
            void *result = NULL;
            if (pthread_join(workers[i], &result) || (uintptr_t)result != i + 1 ||
                tids[i] == gettid() || mine != 0)
                return 3;
            for (uintptr_t j = 0; j < i; ++j)
                if (tids[j] == tids[i])
                    return 4;
        }
    }
    const struct timespec timeout = {0, 5000000};
    if (syscall(SYS_futex, &word, FUTEX_WAIT_PRIVATE, 1, &timeout, NULL, 0) != -1 ||
        errno != EAGAIN)
        return 5;
    if (syscall(SYS_futex, &word, FUTEX_WAIT_PRIVATE, 0, &timeout, NULL, 0) != -1 ||
        errno != ETIMEDOUT)
        return 6;
    if (syscall(SYS_futex, (char *)&word + 1, FUTEX_WAIT_PRIVATE, 0, &timeout, NULL, 0) != -1 ||
        errno != EINVAL)
        return 7;
    pthread_attr_destroy(&attr);
    pthread_barrier_destroy(&barrier);
    puts("PTHREADS_PASS 56 workers, TLS, FP, barriers, joins, sleep, futex");
    return 0;
}
