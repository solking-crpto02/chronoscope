/*
 * Chronoscope agent - wake-up latency probe.
 *
 * A dedicated SCHED_FIFO thread asks the kernel to wake it at exact absolute
 * deadlines (period_ns apart). Each time it runs it measures how late it was:
 *
 *      latency = time_thread_ran - deadline
 *
 * This is the scheduling latency any periodic real-time task on the same
 * system would experience at that priority: timer resolution + interrupt
 * handling + time spent behind higher-priority work.
 *
 * On QNX the deadline is delivered as a *pulse* from a kernel timer
 * (timer_create + SIGEV_PULSE_INIT + MsgReceivePulse) - the idiomatic QNX
 * way to drive periodic real-time work. See platform_qnx.c.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef CS_PROBE_H
#define CS_PROBE_H

#include <pthread.h>
#include <stddef.h>
#include <stdint.h>

/* Lock-protected ring of latency samples (ns, saturated to UINT32_MAX). */
typedef struct cs_lat_ring {
    pthread_mutex_t lock;     /* PTHREAD_PRIO_INHERIT: shared with a lower
                                 priority reader, so no priority inversion */
    uint32_t       *data;
    size_t          cap;
    size_t          head;     /* next write index  */
    size_t          count;    /* valid samples     */
    uint64_t        dropped;  /* overwritten before being drained */
    uint64_t        missed;   /* whole periods skipped (overruns) */
} cs_lat_ring_t;

int    cs_lat_ring_init(cs_lat_ring_t *r, size_t cap);
void   cs_lat_ring_destroy(cs_lat_ring_t *r);
void   cs_lat_ring_push(cs_lat_ring_t *r, uint64_t latency_ns, uint64_t missed);
/* Move up to max samples (oldest first) to out. Returns number copied and
 * the overrun / drop counters accumulated since the previous drain. */
size_t cs_lat_ring_drain(cs_lat_ring_t *r, uint32_t *out, size_t max,
                         uint64_t *missed, uint64_t *dropped);

typedef struct cs_probe_cfg {
    uint64_t period_ns;     /* deadline spacing, e.g. 1 ms                  */
    int      priority;      /* SCHED_FIFO priority of the probe thread      */
    uint64_t marker_ns;     /* >0: insert a kernel trace marker when a
                               sample exceeds this latency                  */
    int      cpu;           /* >=0: pin the probe to this CPU (runmask)     */
} cs_probe_cfg_t;

typedef struct cs_probe {
    cs_probe_cfg_t   cfg;
    cs_lat_ring_t    ring;
    pthread_t        thread;
    volatile int     running;
    volatile int     started_ok;
    int              actual_priority;
} cs_probe_t;

/*
 * Compute the next deadline after a wake-up at now_ns for a deadline at
 * deadline_ns. Returns the next deadline and stores how many whole periods
 * were skipped in *missed. Pure function (unit tested).
 */
uint64_t cs_probe_next_deadline(uint64_t deadline_ns, uint64_t now_ns,
                                uint64_t period_ns, uint64_t *missed);

int  cs_probe_start(cs_probe_t *p, const cs_probe_cfg_t *cfg);
void cs_probe_stop(cs_probe_t *p);

#endif /* CS_PROBE_H */
