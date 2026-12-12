/*
 * Chronoscope agent - platform abstraction layer.
 *
 * The agent's logic (probe statistics, protocol encoding, transport) is
 * platform-neutral. Everything that touches the operating system lives behind
 * this interface:
 *
 *   platform_qnx.c    QNX OS 8.0 implementation (the real target): procfs
 *                     devctl(), pulses + timers, ClockPeriod(), TraceEvent().
 *   platform_linux.c  Development/CI build so the agent logic can be compiled
 *                     and exercised on a Linux host without QNX hardware.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef CS_PLATFORM_H
#define CS_PLATFORM_H

#include <stdint.h>
#include <stddef.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CS_NAME_MAX 48

/* Static facts about the system, sent once in the "hello" record. */
typedef struct cs_sysinfo {
    char     os[72];            /* "QNX" / "Linux"                          */
    char     release[72];       /* uname release, e.g. "8.0.0"              */
    char     machine[72];       /* "x86_64", "aarch64le", ...               */
    char     hostname[72];
    int      ncpu;
    uint64_t cycles_per_sec;    /* QNX: SYSPAGE qtime->cycles_per_sec        */
    uint64_t tick_ns;           /* QNX: ClockPeriod(); Linux: 0 (tickless)   */
} cs_sysinfo_t;

/* Why a thread is blocked, for the analyzer's dependency rules. */
enum cs_block_kind {
    CS_BLK_NONE = 0,
    CS_BLK_SYNC,     /* MUTEX / CONDVAR / SEM: blk_obj = sync object address */
    CS_BLK_CONNECT,  /* SEND / REPLY: blk_pid = server process                */
    CS_BLK_CHANNEL,  /* RECEIVE: blk_obj = channel id                        */
    CS_BLK_JOIN      /* JOIN: blk_obj = tid being joined                      */
};

/* One thread as seen by a single snapshot. */
typedef struct cs_thread {
    pid_t       pid;
    int         tid;
    char        pname[CS_NAME_MAX];   /* process name (basename)              */
    char        tname[CS_NAME_MAX];   /* thread name, may be empty            */
    const char *state;                /* "RUNNING", "READY", "MUTEX", ...     */
    int         prio;                 /* effective priority (may be boosted)  */
    int         rprio;                /* real (base) priority                 */
    const char *policy;               /* "FIFO", "RR", "OTHER", "SPORADIC"    */
    int         last_cpu;
    uint64_t    sutime_ns;            /* total CPU time consumed              */
    int         blk_kind;             /* enum cs_block_kind                   */
    long        blk_pid;
    uint64_t    blk_obj;
} cs_thread_t;

typedef void (*cs_thread_cb)(const cs_thread_t *t, void *ctx);

/* Fill static system information. Returns 0 on success. */
int cs_plat_init(cs_sysinfo_t *si);

/* Monotonic clock in nanoseconds (same base as the probe timer). */
uint64_t cs_now_ns(void);

/*
 * Walk every thread of every process visible to the agent and invoke cb.
 * pid_filter: if > 0 only that process is reported.
 * Returns the number of threads reported, or -1 on error.
 */
int cs_plat_snapshot(cs_thread_cb cb, void *ctx, pid_t pid_filter);

/*
 * Cumulative idle time per CPU in nanoseconds. Writes up to max entries and
 * returns how many were written (0 if unavailable).
 */
int cs_plat_cpu_idle(uint64_t *idle_ns, int max);

/* ---- latency probe timer --------------------------------------------- */

typedef struct cs_ptimer cs_ptimer_t;

/* Create the probe's timer. Must be called from the probe thread. */
cs_ptimer_t *cs_ptimer_create(void);

/* Block until the absolute monotonic time abs_ns has passed. 0 on success. */
int cs_ptimer_wait_until(cs_ptimer_t *t, uint64_t abs_ns);

void cs_ptimer_destroy(cs_ptimer_t *t);

/* Mark an event in the OS kernel trace (QNX: TraceEvent user string event). */
void cs_trace_marker(int code, const char *msg);

/* Highest SCHED_FIFO priority available on this OS. */
int cs_plat_max_prio(void);

/* Restrict the calling thread to one CPU (QNX: _NTO_TCTL_RUNMASK). */
int cs_plat_pin_self(int cpu);

#ifdef __cplusplus
}
#endif
#endif /* CS_PLATFORM_H */
