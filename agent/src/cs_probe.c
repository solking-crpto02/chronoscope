/*
 * Chronoscope agent - wake-up latency probe.
 * SPDX-License-Identifier: MIT
 */
#include "cs_probe.h"
#include "cs_platform.h"

#include <errno.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int cs_lat_ring_init(cs_lat_ring_t *r, size_t cap)
{
    memset(r, 0, sizeof(*r));
    r->data = calloc(cap, sizeof(uint32_t));
    if (r->data == NULL) {
        return -1;
    }
    r->cap = cap;

    pthread_mutexattr_t ma;
    pthread_mutexattr_init(&ma);
    /* The real-time probe and the ordinary-priority sampler share this lock.
     * Priority inheritance guarantees the probe is never stuck behind a
     * preempted sampler (the very inversion Chronoscope detects in others). */
    pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
    int rc = pthread_mutex_init(&r->lock, &ma);
    pthread_mutexattr_destroy(&ma);
    if (rc != 0) {
        free(r->data);
        r->data = NULL;
        return -1;
    }
    return 0;
}

void cs_lat_ring_destroy(cs_lat_ring_t *r)
{
    if (r->data) {
        pthread_mutex_destroy(&r->lock);
        free(r->data);
    }
    memset(r, 0, sizeof(*r));
}

void cs_lat_ring_push(cs_lat_ring_t *r, uint64_t latency_ns, uint64_t missed)
{
    uint32_t v = latency_ns > UINT32_MAX ? UINT32_MAX : (uint32_t)latency_ns;
    pthread_mutex_lock(&r->lock);
    r->data[r->head] = v;
    r->head = (r->head + 1) % r->cap;
    if (r->count < r->cap) {
        r->count++;
    } else {
        r->dropped++;
    }
    r->missed += missed;
    pthread_mutex_unlock(&r->lock);
}

size_t cs_lat_ring_drain(cs_lat_ring_t *r, uint32_t *out, size_t max,
                         uint64_t *missed, uint64_t *dropped)
{
    pthread_mutex_lock(&r->lock);
    size_t n = r->count < max ? r->count : max;
    size_t start = (r->head + r->cap - r->count) % r->cap;
    for (size_t i = 0; i < n; i++) {
        out[i] = r->data[(start + i) % r->cap];
    }
    r->count -= n;
    if (missed) {
        *missed = r->missed;
    }
    if (dropped) {
        *dropped = r->dropped;
    }
    r->missed = 0;
    r->dropped = 0;
    pthread_mutex_unlock(&r->lock);
    return n;
}

uint64_t cs_probe_next_deadline(uint64_t deadline_ns, uint64_t now_ns,
                                uint64_t period_ns, uint64_t *missed)
{
    uint64_t skipped = 0;
    if (period_ns > 0 && now_ns > deadline_ns) {
        /* Every full period we overslept is a deadline nobody serviced. */
        skipped = (now_ns - deadline_ns) / period_ns;
    }
    if (missed) {
        *missed = skipped;
    }
    return deadline_ns + period_ns * (skipped + 1);
}

static void *probe_main(void *arg)
{
    cs_probe_t *p = arg;
    if (p->cfg.cpu >= 0 && cs_plat_pin_self(p->cfg.cpu) != 0) {
        fprintf(stderr, "chronoscope-agent: cannot pin probe to CPU %d\n",
                p->cfg.cpu);
    }
    cs_ptimer_t *timer = cs_ptimer_create();
    if (timer == NULL) {
        fprintf(stderr, "chronoscope-agent: probe timer unavailable: %s\n",
                strerror(errno));
        p->running = 0;
        return NULL;
    }
    p->started_ok = 1;

    char msg[96];
    uint64_t deadline = cs_now_ns() + p->cfg.period_ns;
    while (p->running) {
        if (cs_ptimer_wait_until(timer, deadline) != 0) {
            continue; /* interrupted: retry the same deadline */
        }
        uint64_t now = cs_now_ns();
        uint64_t lat = now > deadline ? now - deadline : 0;
        uint64_t missed = 0;
        uint64_t next = cs_probe_next_deadline(deadline, now,
                                               p->cfg.period_ns, &missed);
        cs_lat_ring_push(&p->ring, lat, missed);

        if (p->cfg.marker_ns > 0 && lat > p->cfg.marker_ns) {
            /* Leave a breadcrumb in the kernel event trace so the spike can
             * be found in a System Profiler / traceprinter capture. */
            snprintf(msg, sizeof(msg), "chronoscope: wake-up %llu us late",
                     (unsigned long long)(lat / 1000));
            cs_trace_marker(42, msg);
        }
        deadline = next;
    }
    cs_ptimer_destroy(timer);
    return NULL;
}

int cs_probe_start(cs_probe_t *p, const cs_probe_cfg_t *cfg)
{
    memset(p, 0, sizeof(*p));
    p->cfg = *cfg;
    /* 2^16 samples = 65 s of history at 1 kHz between drains. */
    if (cs_lat_ring_init(&p->ring, 1u << 16) != 0) {
        return -1;
    }

    pthread_attr_t attr;
    struct sched_param sp;
    pthread_attr_init(&attr);
    pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
    int maxp = cs_plat_max_prio();
    int prio = cfg->priority > maxp ? maxp : cfg->priority;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = prio;
    pthread_attr_setschedparam(&attr, &sp);

    p->running = 1;
    int rc = pthread_create(&p->thread, &attr, probe_main, p);
    if (rc == EPERM) {
        /* Not privileged (e.g. Linux without CAP_SYS_NICE): still measure,
         * but at the default policy. The hello record reports the real
         * priority so the analyzer can warn the user. */
        pthread_attr_setinheritsched(&attr, PTHREAD_INHERIT_SCHED);
        rc = pthread_create(&p->thread, &attr, probe_main, p);
        prio = 0;
    }
    pthread_attr_destroy(&attr);
    if (rc != 0) {
        p->running = 0;
        cs_lat_ring_destroy(&p->ring);
        errno = rc;
        return -1;
    }
#if defined(__QNX__) || defined(__linux__)
    pthread_setname_np(p->thread, "cs-probe");
#endif
    p->actual_priority = prio;
    return 0;
}

void cs_probe_stop(cs_probe_t *p)
{
    if (p->running) {
        p->running = 0;
        pthread_join(p->thread, NULL);
    }
    cs_lat_ring_destroy(&p->ring);
}
