/*
 * Chronoscope agent - Linux platform layer (development and CI only).
 *
 * QNX OS 8.0 is the product target (see platform_qnx.c). This file lets the
 * whole agent build and run on a Linux workstation so the probe, protocol and
 * transport can be tested without QNX hardware. Thread states are mapped to
 * the closest QNX names; Linux cannot tell RUNNING from READY or say what a
 * sleeping thread waits on, so the QNX build is far richer.
 *
 * SPDX-License-Identifier: MIT
 */
#if !defined(__linux__)
#error "platform_linux.c is only built for Linux hosts"
#endif
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "cs_platform.h"

#include <dirent.h>
#include <errno.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/utsname.h>

static long g_clk_tck = 100;

int cs_plat_init(cs_sysinfo_t *si)
{
    struct utsname u;
    memset(si, 0, sizeof(*si));
    if (uname(&u) == 0) {
        snprintf(si->os, sizeof(si->os), "%s", u.sysname);
        snprintf(si->release, sizeof(si->release), "%s", u.release);
        snprintf(si->machine, sizeof(si->machine), "%s", u.machine);
        snprintf(si->hostname, sizeof(si->hostname), "%s", u.nodename);
    }
    si->ncpu = (int)sysconf(_SC_NPROCESSORS_ONLN);
    si->cycles_per_sec = 1000000000ull; /* nanosecond clock */
    si->tick_ns = 0;                     /* high-resolution timers */
    long t = sysconf(_SC_CLK_TCK);
    if (t > 0) {
        g_clk_tck = t;
    }
    return 0;
}

uint64_t cs_now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

int cs_plat_max_prio(void)
{
    return sched_get_priority_max(SCHED_FIFO);
}

int cs_plat_pin_self(int cpu)
{
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    return sched_setaffinity(0, sizeof(set), &set);
}

static int read_small(const char *path, char *buf, size_t n)
{
    FILE *f = fopen(path, "re");
    if (f == NULL) {
        return -1;
    }
    size_t r = fread(buf, 1, n - 1, f);
    fclose(f);
    buf[r] = '\0';
    while (r > 0 && (buf[r - 1] == '\n' || buf[r - 1] == ' ')) {
        buf[--r] = '\0';
    }
    return 0;
}

static const char *map_state(char c)
{
    switch (c) {
    case 'R': return "RUNNING";
    case 'S': return "NANOSLEEP"; /* interruptible sleep */
    case 'D': return "WAITPAGE";  /* uninterruptible (I/O) */
    case 'T':
    case 't': return "STOPPED";
    case 'Z':
    case 'X': return "DEAD";
    default:  return "UNKNOWN";
    }
}

static const char *map_policy(int p)
{
    switch (p) {
    case SCHED_FIFO: return "FIFO";
    case SCHED_RR:   return "RR";
    default:         return "OTHER";
    }
}

/* Parse /proc/<pid>/task/<tid>/stat. Field numbers follow proc(5). */
static int parse_stat(const char *path, cs_thread_t *t)
{
    char buf[1024];
    if (read_small(path, buf, sizeof(buf)) != 0) {
        return -1;
    }
    char *lp = strchr(buf, '(');
    char *rp = strrchr(buf, ')');
    if (lp == NULL || rp == NULL || rp < lp) {
        return -1;
    }
    size_t nl = (size_t)(rp - lp - 1);
    if (nl >= sizeof(t->tname)) {
        nl = sizeof(t->tname) - 1;
    }
    memcpy(t->tname, lp + 1, nl);
    t->tname[nl] = '\0';

    /* tokens after ") ": field 3 (state) is index 0 */
    char *save = NULL;
    char *tok = strtok_r(rp + 2, " ", &save);
    long long fields[64];
    char state = '?';
    int i = 0;
    while (tok && i < 64) {
        if (i == 0) {
            state = tok[0];
            fields[i] = 0;
        } else {
            fields[i] = atoll(tok);
        }
        i++;
        tok = strtok_r(NULL, " ", &save);
    }
    if (i < 39) {
        return -1;
    }
    /* field N -> index N-3 */
    long long utime = fields[14 - 3];
    long long stime = fields[15 - 3];
    long long kprio = fields[18 - 3];   /* -1-rt_prio for RT tasks (boosted) */
    long long processor = fields[39 - 3];
    long long rt_prio = i > 40 - 3 ? fields[40 - 3] : 0;
    long long policy = i > 41 - 3 ? fields[41 - 3] : 0;

    t->state = map_state(state);
    t->rprio = (int)rt_prio;
    t->prio = kprio < 0 ? (int)(-kprio - 1) : (int)rt_prio;
    t->policy = map_policy((int)policy);
    t->last_cpu = (int)processor;
    t->sutime_ns = (uint64_t)(utime + stime) * (1000000000ull / (uint64_t)g_clk_tck);
    return 0;
}

static int walk_process(pid_t pid, cs_thread_cb cb, void *ctx)
{
    char path[128];
    char pname[CS_NAME_MAX];
    snprintf(path, sizeof(path), "/proc/%d/comm", (int)pid);
    if (read_small(path, pname, sizeof(pname)) != 0) {
        return 0;
    }
    snprintf(path, sizeof(path), "/proc/%d/task", (int)pid);
    DIR *d = opendir(path);
    if (d == NULL) {
        return 0;
    }
    int count = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        char *end;
        long tid = strtol(de->d_name, &end, 10);
        if (*end != '\0' || tid <= 0) {
            continue;
        }
        cs_thread_t t;
        memset(&t, 0, sizeof(t));
        t.pid = pid;
        t.tid = (int)tid;
        snprintf(t.pname, sizeof(t.pname), "%s", pname);
        snprintf(path, sizeof(path), "/proc/%d/task/%ld/stat", (int)pid, tid);
        if (parse_stat(path, &t) == 0) {
            cb(&t, ctx);
            count++;
        }
    }
    closedir(d);
    return count;
}

int cs_plat_snapshot(cs_thread_cb cb, void *ctx, pid_t pid_filter)
{
    if (pid_filter > 0) {
        return walk_process(pid_filter, cb, ctx);
    }
    DIR *d = opendir("/proc");
    if (d == NULL) {
        return -1;
    }
    int total = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        char *end;
        long pid = strtol(de->d_name, &end, 10);
        if (*end != '\0' || pid <= 0) {
            continue;
        }
        total += walk_process((pid_t)pid, cb, ctx);
    }
    closedir(d);
    return total;
}

int cs_plat_cpu_idle(uint64_t *idle_ns, int max)
{
    FILE *f = fopen("/proc/stat", "re");
    if (f == NULL) {
        return 0;
    }
    char line[512];
    int n = 0;
    while (n < max && fgets(line, sizeof(line), f)) {
        int cpu;
        unsigned long long user, nice, sys, idle, iowait;
        if (sscanf(line, "cpu%d %llu %llu %llu %llu %llu", &cpu, &user, &nice,
                   &sys, &idle, &iowait) == 6) {
            idle_ns[n++] = (idle + iowait) * (1000000000ull / (uint64_t)g_clk_tck);
        }
    }
    fclose(f);
    return n;
}

struct cs_ptimer {
    int unused;
};

cs_ptimer_t *cs_ptimer_create(void)
{
    return calloc(1, sizeof(cs_ptimer_t));
}

int cs_ptimer_wait_until(cs_ptimer_t *t, uint64_t abs_ns)
{
    (void)t;
    struct timespec ts;
    ts.tv_sec = (time_t)(abs_ns / 1000000000ull);
    ts.tv_nsec = (long)(abs_ns % 1000000000ull);
    int rc;
    do {
        rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);
    } while (rc == EINTR);
    return rc == 0 ? 0 : -1;
}

void cs_ptimer_destroy(cs_ptimer_t *t)
{
    free(t);
}

void cs_trace_marker(int code, const char *msg)
{
    (void)code;
    (void)msg; /* no kernel trace equivalent wired up on Linux */
}
