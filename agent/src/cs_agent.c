/*
 * chronoscope-agent - real-time scheduling telemetry for QNX OS 8.0.
 *
 * Runs on the target. Every --interval it emits, as NDJSON:
 *   - "lat"   all wake-up latency samples measured by the probe thread
 *   - "snap"  every thread's kernel state, priority (effective and real),
 *             CPU, CPU time and what it is blocked on, plus per-CPU idle time
 *   - "names" process/thread names, only when new or changed
 * The host app (chronoscope serve / analyze / check) turns this into thread
 * timelines, latency histograms and plain-language findings.
 *
 * See docs/PROTOCOL.md for the record format.
 *
 * SPDX-License-Identifier: MIT
 */
#include "cs_json.h"
#include "cs_platform.h"
#include "cs_probe.h"
#include "cs_transport.h"

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define CS_AGENT_VERSION "1.0.0"
#define CS_PROTOCOL_VERSION 1

static volatile sig_atomic_t g_stop = 0;

static void on_signal(int sig)
{
    (void)sig;
    g_stop = 1;
}

typedef struct options {
    int      use_stdout;
    int      port;
    const char *bind;
    uint64_t interval_ns;
    uint64_t period_ns;
    int      priority;
    uint64_t marker_ns;
    int      probe;
    double   duration_s;
    pid_t    pid;
    int      probe_cpu;
} options_t;

/* ------------------------------------------------------- name cache ------ */
/* Remembers the last name sent for each (pid, tid) so names are only
 * transmitted when first seen or when they change. tid 0 = process name. */

#define NAME_SLOTS 16384

typedef struct name_slot {
    int      used;
    pid_t    pid;
    int      tid;
    uint32_t hash;
} name_slot_t;

static name_slot_t g_names[NAME_SLOTS];

static uint32_t fnv1a(const char *s)
{
    uint32_t h = 2166136261u;
    for (; *s; s++) {
        h ^= (unsigned char)*s;
        h *= 16777619u;
    }
    return h;
}

/* Returns 1 if (pid, tid, name) differs from what was last sent. */
static int name_changed(pid_t pid, int tid, const char *name)
{
    uint32_t h = fnv1a(name);
    uint32_t idx = ((uint32_t)pid * 2654435761u ^ (uint32_t)tid * 40503u) % NAME_SLOTS;
    for (int probe = 0; probe < NAME_SLOTS; probe++) {
        name_slot_t *s = &g_names[(idx + (uint32_t)probe) % NAME_SLOTS];
        if (!s->used) {
            s->used = 1;
            s->pid = pid;
            s->tid = tid;
            s->hash = h;
            return 1;
        }
        if (s->pid == pid && s->tid == tid) {
            if (s->hash != h) {
                s->hash = h;
                return 1;
            }
            return 0;
        }
    }
    /* table full: start over so new threads are still named */
    memset(g_names, 0, sizeof(g_names));
    return 1;
}

/* ----------------------------------------------------- snapshot encode --- */

typedef struct snap_ctx {
    cs_json_t *th;      /* "th" array body                */
    cs_json_t *names;   /* "names" record being built     */
    int        nnames;
    int        nthreads;
    pid_t      last_pid;
} snap_ctx_t;

static void on_thread(const cs_thread_t *t, void *arg)
{
    snap_ctx_t *c = arg;

    if (t->pid != c->last_pid) {
        c->last_pid = t->pid;
        if (name_changed(t->pid, 0, t->pname)) {
            cs_json_arr_begin(c->names);
            cs_json_i64(c->names, t->pid);
            cs_json_i64(c->names, 0);
            cs_json_str(c->names, t->pname);
            cs_json_arr_end(c->names);
            c->nnames++;
        }
    }
    if (t->tname[0] && name_changed(t->pid, t->tid, t->tname)) {
        cs_json_arr_begin(c->names);
        cs_json_i64(c->names, t->pid);
        cs_json_i64(c->names, t->tid);
        cs_json_str(c->names, t->tname);
        cs_json_arr_end(c->names);
        c->nnames++;
    }

    /* [pid, tid, state, prio, real_prio, policy, cpu, sutime_ns,
     *  blk_kind, blk_pid, blk_obj]                                         */
    cs_json_arr_begin(c->th);
    cs_json_i64(c->th, t->pid);
    cs_json_i64(c->th, t->tid);
    cs_json_str(c->th, t->state);
    cs_json_i64(c->th, t->prio);
    cs_json_i64(c->th, t->rprio);
    cs_json_str(c->th, t->policy);
    cs_json_i64(c->th, t->last_cpu);
    cs_json_u64(c->th, t->sutime_ns);
    cs_json_i64(c->th, t->blk_kind);
    cs_json_i64(c->th, t->blk_pid);
    cs_json_u64(c->th, t->blk_obj);
    cs_json_arr_end(c->th);
    c->nthreads++;
}

/* ------------------------------------------------------------- output ---- */

static int send_json(cs_transport_t *tr, cs_json_t *j)
{
    if (j->oom) {
        fprintf(stderr, "chronoscope-agent: out of memory encoding record\n");
        return -1;
    }
    cs_json_newline(j);
    return cs_transport_write(tr, j->buf, j->len);
}

static void send_hello(cs_transport_t *tr, const cs_sysinfo_t *si,
                       const options_t *o, const cs_probe_t *probe,
                       uint64_t t0)
{
    cs_json_t j;
    cs_json_init(&j);
    cs_json_obj_begin(&j);
    cs_json_kv_str(&j, "type", "hello");
    cs_json_kv_i64(&j, "v", CS_PROTOCOL_VERSION);
    cs_json_kv_str(&j, "agent", "chronoscope-agent");
    cs_json_kv_str(&j, "agent_version", CS_AGENT_VERSION);
    cs_json_kv_str(&j, "os", si->os);
    cs_json_kv_str(&j, "release", si->release);
    cs_json_kv_str(&j, "machine", si->machine);
    cs_json_kv_str(&j, "host", si->hostname);
    cs_json_kv_i64(&j, "ncpu", si->ncpu);
    cs_json_kv_u64(&j, "cycles_per_sec", si->cycles_per_sec);
    cs_json_kv_u64(&j, "tick_ns", si->tick_ns);
    cs_json_kv_u64(&j, "interval_ns", o->interval_ns);
    cs_json_kv_u64(&j, "t0_ns", t0);
    cs_json_key(&j, "probe");
    cs_json_obj_begin(&j);
    cs_json_key(&j, "enabled");
    cs_json_bool(&j, o->probe && probe->started_ok);
    cs_json_kv_u64(&j, "period_ns", o->period_ns);
    cs_json_kv_i64(&j, "priority", o->probe ? probe->actual_priority : 0);
    cs_json_kv_i64(&j, "requested_priority", o->priority);
    cs_json_kv_str(&j, "policy", "FIFO");
    cs_json_kv_u64(&j, "marker_ns", o->marker_ns);
    cs_json_kv_i64(&j, "cpu", o->probe_cpu);
    cs_json_obj_end(&j);
    cs_json_kv_i64(&j, "pid_filter", o->pid);
    cs_json_obj_end(&j);
    send_json(tr, &j);
    cs_json_free(&j);
}

static void sleep_until(uint64_t abs_ns)
{
    for (;;) {
        uint64_t now = cs_now_ns();
        if (now >= abs_ns || g_stop) {
            return;
        }
        uint64_t d = abs_ns - now;
        struct timespec ts = { (time_t)(d / 1000000000ull), (long)(d % 1000000000ull) };
        nanosleep(&ts, NULL);
    }
}

static void usage(FILE *f)
{
    fprintf(f,
        "chronoscope-agent " CS_AGENT_VERSION " - real-time scheduling telemetry for QNX OS 8.0\n"
        "\n"
        "Usage: chronoscope-agent [options]\n"
        "  -s, --stdout              write NDJSON to stdout (e.g. over ssh)\n"
        "  -p, --port N              listen for the analyzer on TCP port N (default 7878)\n"
        "  -b, --bind ADDR           bind address for TCP mode (default 0.0.0.0)\n"
        "  -i, --interval-ms N       snapshot interval (default 250)\n"
        "  -P, --period-us N         latency probe period (default 1000)\n"
        "  -r, --priority N          probe SCHED_FIFO priority (default 60)\n"
        "  -m, --marker-us N         insert a kernel trace event when latency > N us\n"
        "  -c, --probe-cpu N         pin the probe to CPU N (measure that CPU)\n"
        "  -n, --no-probe            only sample threads, do not run the latency probe\n"
        "  -d, --duration S          stop after S seconds (default: run until killed)\n"
        "  -t, --pid PID             only report threads of one process\n"
        "  -V, --version             print version and exit\n"
        "  -h, --help                this help\n");
}

/* Portable option parser (no getopt_long dependency): accepts both the
 * short and long spellings, values as the following argument or --opt=value. */
static int parse_args(int argc, char **argv, options_t *o)
{
    memset(o, 0, sizeof(*o));
    o->port = 7878;
    o->interval_ns = 250ull * 1000000ull;
    o->period_ns = 1000ull * 1000ull;
    o->priority = 60;
    o->probe = 1;
    o->probe_cpu = -1;

    for (int i = 1; i < argc; i++) {
        char *arg = argv[i];
        char *val = NULL;
        char *eq = strncmp(arg, "--", 2) == 0 ? strchr(arg, '=') : NULL;
        char name[32];
        if (eq) {
            size_t n = (size_t)(eq - arg);
            if (n >= sizeof(name)) {
                n = sizeof(name) - 1;
            }
            memcpy(name, arg, n);
            name[n] = '\0';
            val = eq + 1;
            arg = name;
        }
#define IS(s, l) (strcmp(arg, s) == 0 || strcmp(arg, l) == 0)
#define NEED_VAL() do { \
            if (val == NULL) { \
                if (i + 1 >= argc) { \
                    fprintf(stderr, "chronoscope-agent: %s needs a value\n", arg); \
                    return -1; \
                } \
                val = argv[++i]; \
            } \
        } while (0)
        if (IS("-s", "--stdout")) {
            o->use_stdout = 1;
        } else if (IS("-p", "--port")) {
            NEED_VAL(); o->port = atoi(val);
        } else if (IS("-b", "--bind")) {
            NEED_VAL(); o->bind = val;
        } else if (IS("-i", "--interval-ms")) {
            NEED_VAL(); o->interval_ns = (uint64_t)atol(val) * 1000000ull;
        } else if (IS("-P", "--period-us")) {
            NEED_VAL(); o->period_ns = (uint64_t)atol(val) * 1000ull;
        } else if (IS("-r", "--priority")) {
            NEED_VAL(); o->priority = atoi(val);
        } else if (IS("-m", "--marker-us")) {
            NEED_VAL(); o->marker_ns = (uint64_t)atol(val) * 1000ull;
        } else if (IS("-c", "--probe-cpu")) {
            NEED_VAL(); o->probe_cpu = atoi(val);
        } else if (IS("-n", "--no-probe")) {
            o->probe = 0;
        } else if (IS("-d", "--duration")) {
            NEED_VAL(); o->duration_s = atof(val);
        } else if (IS("-t", "--pid")) {
            NEED_VAL(); o->pid = (pid_t)atoi(val);
        } else if (IS("-V", "--version")) {
            printf("chronoscope-agent %s (protocol %d)\n", CS_AGENT_VERSION,
                   CS_PROTOCOL_VERSION);
            exit(0);
        } else if (IS("-h", "--help")) {
            usage(stdout);
            exit(0);
        } else {
            fprintf(stderr, "chronoscope-agent: unknown option '%s'\n", argv[i]);
            usage(stderr);
            return -1;
        }
#undef IS
#undef NEED_VAL
    }
    if (o->interval_ns < 20ull * 1000000ull || o->interval_ns > 10ull * 1000000000ull) {
        fprintf(stderr, "chronoscope-agent: --interval-ms must be 20..10000\n");
        return -1;
    }
    if (o->period_ns < 50ull * 1000ull || o->period_ns > 1000000000ull) {
        fprintf(stderr, "chronoscope-agent: --period-us must be 50..1000000\n");
        return -1;
    }
    if (o->port <= 0 || o->port > 65535) {
        fprintf(stderr, "chronoscope-agent: invalid --port\n");
        return -1;
    }
    if (o->priority < 1 || o->priority > 255) {
        fprintf(stderr, "chronoscope-agent: --priority must be 1..255\n");
        return -1;
    }
    return 0;
}

int main(int argc, char **argv)
{
    options_t o;
    if (parse_args(argc, argv, &o) != 0) {
        return 2;
    }

    signal(SIGPIPE, SIG_IGN);
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);

    cs_sysinfo_t si;
    cs_plat_init(&si);

    cs_transport_t tr;
    if (o.use_stdout) {
        cs_transport_open_stdout(&tr);
    } else if (cs_transport_open_tcp(&tr, o.bind, o.port) != 0) {
        fprintf(stderr, "chronoscope-agent: cannot listen on port %d: %s\n",
                o.port, strerror(errno));
        return 1;
    } else {
        fprintf(stderr, "chronoscope-agent %s on %s %s (%s), %d CPU(s): listening on port %d\n",
                CS_AGENT_VERSION, si.os, si.release, si.machine, si.ncpu, o.port);
    }

    cs_probe_t probe;
    memset(&probe, 0, sizeof(probe));
    if (o.probe) {
        cs_probe_cfg_t pc = { o.period_ns, o.priority, o.marker_ns, o.probe_cpu };
        if (cs_probe_start(&probe, &pc) != 0) {
            fprintf(stderr, "chronoscope-agent: cannot start latency probe: %s\n",
                    strerror(errno));
            o.probe = 0;
        } else {
            /* give the probe a moment to create its timer */
            struct timespec ts = { 0, 20 * 1000000L };
            nanosleep(&ts, NULL);
            if (!probe.started_ok) {
                fprintf(stderr, "chronoscope-agent: probe failed to start\n");
            }
        }
    }

    uint64_t t0 = cs_now_ns();
    if (cs_transport_connected(&tr)) {
        send_hello(&tr, &si, &o, &probe, t0);
    }

    size_t lat_cap = 1u << 16;
    uint32_t *lat = malloc(lat_cap * sizeof(uint32_t));
    int ncpu_slots = si.ncpu > 0 && si.ncpu < 1024 ? si.ncpu : 64;
    uint64_t *idle = calloc((size_t)ncpu_slots, sizeof(uint64_t));
    if (lat == NULL || idle == NULL) {
        fprintf(stderr, "chronoscope-agent: out of memory\n");
        return 1;
    }

    cs_json_t rec, th, names;
    cs_json_init(&rec);
    cs_json_init(&th);
    cs_json_init(&names);

    uint64_t next = t0 + o.interval_ns;
    while (!g_stop) {
        sleep_until(next);
        next += o.interval_ns;
        uint64_t now = cs_now_ns();
        if (o.duration_s > 0 && (double)(now - t0) / 1e9 >= o.duration_s) {
            break;
        }

        if (cs_transport_poll(&tr)) {
            memset(g_names, 0, sizeof(g_names)); /* resend names */
            send_hello(&tr, &si, &o, &probe, t0);
        }

        uint64_t missed = 0, dropped = 0;
        size_t nlat = 0;
        if (o.probe) {
            nlat = cs_lat_ring_drain(&probe.ring, lat, lat_cap, &missed, &dropped);
        }
        if (!cs_transport_connected(&tr)) {
            continue; /* nobody listening: discard */
        }

        uint64_t t_rel = now - t0;

        /* --- latency batch -------------------------------------------- */
        if (o.probe) {
            cs_json_reset(&rec);
            cs_json_obj_begin(&rec);
            cs_json_kv_str(&rec, "type", "lat");
            cs_json_kv_u64(&rec, "t", t_rel);
            cs_json_kv_u64(&rec, "missed", missed);
            cs_json_kv_u64(&rec, "dropped", dropped);
            cs_json_key(&rec, "s");
            cs_json_arr_begin(&rec);
            for (size_t i = 0; i < nlat; i++) {
                cs_json_u64(&rec, lat[i]);
            }
            cs_json_arr_end(&rec);
            cs_json_obj_end(&rec);
            if (send_json(&tr, &rec) != 0) {
                continue;
            }
        }

        /* --- thread snapshot ------------------------------------------ */
        uint64_t s0 = cs_now_ns();
        cs_json_reset(&th);
        cs_json_reset(&names);
        cs_json_arr_begin(&th);
        cs_json_arr_begin(&names);
        snap_ctx_t ctx = { &th, &names, 0, 0, -1 };
        cs_plat_snapshot(on_thread, &ctx, o.pid);
        int nidle = cs_plat_cpu_idle(idle, ncpu_slots);
        cs_json_arr_end(&th);
        cs_json_arr_end(&names);
        uint64_t cost = cs_now_ns() - s0;

        if (ctx.nnames > 0 && !names.oom) {
            cs_json_reset(&rec);
            cs_json_obj_begin(&rec);
            cs_json_kv_str(&rec, "type", "names");
            cs_json_kv_u64(&rec, "t", t_rel);
            cs_json_key(&rec, "n");
            cs_json_raw(&rec, names.buf, names.len);
            cs_json_obj_end(&rec);
            if (send_json(&tr, &rec) != 0) {
                continue;
            }
        }

        cs_json_reset(&rec);
        cs_json_obj_begin(&rec);
        cs_json_kv_str(&rec, "type", "snap");
        cs_json_kv_u64(&rec, "t", t_rel);
        cs_json_kv_u64(&rec, "cost_ns", cost);
        cs_json_kv_i64(&rec, "nthreads", ctx.nthreads);
        cs_json_key(&rec, "idle");
        cs_json_arr_begin(&rec);
        for (int i = 0; i < nidle; i++) {
            cs_json_u64(&rec, idle[i]);
        }
        cs_json_arr_end(&rec);
        cs_json_key(&rec, "th");
        if (th.oom) {
            cs_json_null(&rec);
        } else {
            cs_json_raw(&rec, th.buf, th.len);
        }
        cs_json_obj_end(&rec);
        send_json(&tr, &rec);
    }

    if (cs_transport_connected(&tr)) {
        cs_json_reset(&rec);
        cs_json_obj_begin(&rec);
        cs_json_kv_str(&rec, "type", "bye");
        cs_json_kv_u64(&rec, "t", cs_now_ns() - t0);
        cs_json_obj_end(&rec);
        send_json(&tr, &rec);
    }

    if (o.probe) {
        cs_probe_stop(&probe);
    }
    cs_json_free(&rec);
    cs_json_free(&th);
    cs_json_free(&names);
    free(lat);
    free(idle);
    cs_transport_close(&tr);
    return 0;
}
