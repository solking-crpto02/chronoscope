/*
 * rt-workload - reproducible real-time misbehaviour for Chronoscope demos,
 * tests and the codelab.
 *
 *   rt-workload inversion   unbounded priority inversion on a mutex that has
 *                           no priority protocol (PTHREAD_PRIO_NONE)
 *   rt-workload inherit     the same workload with PTHREAD_PRIO_INHERIT: the
 *                           kernel boosts the lock owner and the problem goes
 *   rt-workload msgpass     QNX message passing: a high-priority client sends
 *                           to a low-priority server; the kernel's priority
 *                           inheritance boosts the server while it works   (QNX)
 *   rt-workload msgpass --fixed-priority
 *                           server channel created with _NTO_CHF_FIXED_PRIORITY,
 *                           so nothing boosts it and the client stalls     (QNX)
 *   rt-workload hog         a priority-62 thread burns 5 ms of every 10 ms,
 *                           delaying everything below it (incl. the probe)
 *
 * All threads are pinned to one CPU (--cpu, default 0) so the effects show on
 * multi-core targets too. Run as root on QNX so SCHED_FIFO priorities apply.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifdef __QNX__
#include <sys/neutrino.h>
#endif

static volatile sig_atomic_t g_stop = 0;
static int g_cpu = 0;
static pthread_mutex_t g_lock;

static void on_signal(int s) { (void)s; g_stop = 1; }

static uint64_t now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static void sleep_ms(unsigned ms)
{
    struct timespec ts = { (time_t)(ms / 1000), (long)(ms % 1000) * 1000000L };
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR && !g_stop) {
    }
}

/* Burn CPU for ms milliseconds of wall time while runnable. */
static void spin_ms(unsigned ms)
{
    uint64_t end = now_ns() + (uint64_t)ms * 1000000ull;
    volatile uint64_t x = 0;
    while (now_ns() < end && !g_stop) {
        x++;
    }
}

static void pin_self(void)
{
#ifdef __QNX__
    /* Restrict this thread to a single CPU with a runmask. */
    if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)(1u << g_cpu)) == -1) {
        perror("ThreadCtl(_NTO_TCTL_RUNMASK)");
    }
#elif defined(__linux__)
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(g_cpu, &set);
    pthread_setaffinity_np(pthread_self(), sizeof(set), &set);
#endif
}

typedef struct worker {
    const char *name;
    int prio;
    void *(*fn)(void *);
    pthread_t th;
} worker_t;

static int start(worker_t *w)
{
    pthread_attr_t a;
    struct sched_param sp = { 0 };
    pthread_attr_init(&a);
    pthread_attr_setinheritsched(&a, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&a, SCHED_FIFO);
    sp.sched_priority = w->prio;
    pthread_attr_setschedparam(&a, &sp);
    int rc = pthread_create(&w->th, &a, w->fn, w);
    pthread_attr_destroy(&a);
    if (rc != 0) {
        fprintf(stderr, "rt-workload: cannot start %s at priority %d: %s "
                        "(run as root)\n", w->name, w->prio, strerror(rc));
        return -1;
    }
    pthread_setname_np(w->th, w->name);
    return 0;
}

/* ---------------------------------------------------------- mutex demo -- */

static void *low_logger(void *arg)
{
    (void)arg;
    pin_self();
    while (!g_stop) {
        pthread_mutex_lock(&g_lock);
        spin_ms(15);            /* "flush the log buffer" while holding it */
        pthread_mutex_unlock(&g_lock);
        sleep_ms(5);
    }
    return NULL;
}

static void *high_control(void *arg)
{
    (void)arg;
    pin_self();
    uint64_t worst = 0;
    unsigned n = 0;
    while (!g_stop) {
        uint64_t t0 = now_ns();
        pthread_mutex_lock(&g_lock); /* needs the shared state every cycle */
        uint64_t waited = now_ns() - t0;
        spin_ms(1);
        pthread_mutex_unlock(&g_lock);
        if (waited > worst) {
            worst = waited;
        }
        if (++n % 50 == 0) {
            printf("control: worst lock wait in last 50 cycles = %.1f ms\n",
                   (double)worst / 1e6);
            fflush(stdout);
            worst = 0;
        }
        sleep_ms(10);
    }
    return NULL;
}

static void *medium_hog(void *arg)
{
    (void)arg;
    pin_self();
    while (!g_stop) {
        spin_ms(200);           /* long compute burst, no lock needed */
        sleep_ms(300);
    }
    return NULL;
}

static int run_mutex(int protocol)
{
    pthread_mutexattr_t ma;
    pthread_mutexattr_init(&ma);
    pthread_mutexattr_setprotocol(&ma, protocol);
    pthread_mutex_init(&g_lock, &ma);
    pthread_mutexattr_destroy(&ma);

    worker_t w[] = {
        { "logger-low",    10, low_logger,   0 },
        { "control-high",  50, high_control, 0 },
        { "planner-mid",   30, medium_hog,   0 },
    };
    for (size_t i = 0; i < sizeof(w) / sizeof(w[0]); i++) {
        if (start(&w[i]) != 0) {
            return 1;
        }
        sleep_ms(20);
    }
    for (size_t i = 0; i < sizeof(w) / sizeof(w[0]); i++) {
        pthread_join(w[i].th, NULL);
    }
    return 0;
}

/* -------------------------------------------------------------- hog ----- */

static void *hog_fn(void *arg)
{
    (void)arg;
    pin_self();
    while (!g_stop) {
        spin_ms(5);
        sleep_ms(5);
    }
    return NULL;
}

static int run_hog(void)
{
    worker_t w = { "isr-storm-sim", 62, hog_fn, 0 };
    if (start(&w) != 0) {
        return 1;
    }
    pthread_join(w.th, NULL);
    return 0;
}

/* ---------------------------------------------------------- msgpass ----- */
#ifdef __QNX__
static int g_chid = -1;

static void *server_fn(void *arg)
{
    (void)arg;
    pin_self();
    char msg[64];
    while (!g_stop) {
        int rcvid = MsgReceive(g_chid, msg, sizeof(msg), NULL);
        if (rcvid > 0) {
            spin_ms(8);         /* service the request */
            MsgReply(rcvid, 0, "ok", 3);
        } else if (rcvid == -1 && errno != EINTR) {
            break;
        }
    }
    return NULL;
}

static void *client_fn(void *arg)
{
    (void)arg;
    pin_self();
    int coid = ConnectAttach(0, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        perror("ConnectAttach");
        return NULL;
    }
    char reply[8];
    uint64_t worst = 0;
    unsigned n = 0;
    while (!g_stop) {
        uint64_t t0 = now_ns();
        MsgSend(coid, "req", 4, reply, sizeof(reply));
        uint64_t rt = now_ns() - t0;
        if (rt > worst) {
            worst = rt;
        }
        if (++n % 50 == 0) {
            printf("client: worst round trip in last 50 requests = %.1f ms\n",
                   (double)worst / 1e6);
            fflush(stdout);
            worst = 0;
        }
        sleep_ms(20);
    }
    ConnectDetach(coid);
    return NULL;
}

static int run_msgpass(int fixed)
{
    unsigned flags = fixed ? _NTO_CHF_FIXED_PRIORITY : 0;
    g_chid = ChannelCreate(flags);
    if (g_chid == -1) {
        perror("ChannelCreate");
        return 1;
    }
    worker_t w[] = {
        { "sensor-server",  10, server_fn,  0 },
        { "brake-client",   50, client_fn,  0 },
        { "planner-mid",    30, medium_hog, 0 },
    };
    for (size_t i = 0; i < sizeof(w) / sizeof(w[0]); i++) {
        if (start(&w[i]) != 0) {
            return 1;
        }
        sleep_ms(20);
    }
    for (size_t i = 0; i < sizeof(w) / sizeof(w[0]); i++) {
        pthread_join(w[i].th, NULL);
    }
    return 0;
}
#endif

static void usage(void)
{
    fprintf(stderr,
        "usage: rt-workload <inversion|inherit|msgpass|hog> [--fixed-priority] "
        "[--cpu N] [--duration S]\n");
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        usage();
        return 2;
    }
    const char *mode = argv[1];
    if (strcmp(mode, "-h") == 0 || strcmp(mode, "--help") == 0) {
        usage();
        fprintf(stderr,
            "  inversion  control-high, planner-mid and logger-low share a PTHREAD_PRIO_NONE mutex\n"
            "  inherit    same threads, mutex uses PTHREAD_PRIO_INHERIT\n"
            "  msgpass    brake-client sends to sensor-server (add --fixed-priority for\n"
            "             _NTO_CHF_FIXED_PRIORITY on the server channel)\n"
            "  hog        a priority-62 thread burns 5 ms of every 10 ms\n");
        return 0;
    }
    if (strcmp(mode, "inversion") && strcmp(mode, "inherit") && strcmp(mode, "msgpass") &&
        strcmp(mode, "hog")) {
        usage();
        return 2;
    }
    int fixed = 0;
    double duration = 0;
    for (int i = 2; i < argc; i++) {
        if (strcmp(argv[i], "--fixed-priority") == 0) {
            fixed = 1;
        } else if (strcmp(argv[i], "--cpu") == 0 && i + 1 < argc) {
            g_cpu = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--duration") == 0 && i + 1 < argc) {
            duration = atof(argv[++i]);
        } else {
            usage();
            return 2;
        }
    }
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    if (duration > 0) {
        signal(SIGALRM, on_signal);
        alarm((unsigned)(duration + 0.999));
    }
    printf("rt-workload %s (pid %d) pinned to CPU %d - Ctrl+C to stop\n",
           mode, (int)getpid(), g_cpu);
    fflush(stdout);

    if (strcmp(mode, "inversion") == 0) {
        return run_mutex(PTHREAD_PRIO_NONE);
    } else if (strcmp(mode, "inherit") == 0) {
        return run_mutex(PTHREAD_PRIO_INHERIT);
    } else if (strcmp(mode, "hog") == 0) {
        return run_hog();
    } else if (strcmp(mode, "msgpass") == 0) {
#ifdef __QNX__
        return run_msgpass(fixed);
#else
        (void)fixed;
        fprintf(stderr, "rt-workload: msgpass needs QNX message passing\n");
        return 2;
#endif
    }
    usage();
    return 2;
}
