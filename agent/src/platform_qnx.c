/*
 * Chronoscope agent - QNX OS 8.0 platform layer.
 *
 * QNX-specific technology used here:
 *
 *   - procfs + devctl():  /proc/<pid>/ctl with DCMD_PROC_TIDSTATUS walks every
 *     thread of a process and returns its kernel state (RUNNING, READY,
 *     SEND, REPLY, RECEIVE, MUTEX, ...), effective *and* real priority (so
 *     priority inheritance boosts are visible), last CPU, accumulated CPU
 *     time and - crucially - *what it is blocked on* (the server process for
 *     SEND/REPLY, the sync object for MUTEX/CONDVAR/SEM).
 *   - DCMD_PROC_THREADCTL + _NTO_TCTL_NAME: thread names from other processes.
 *   - Pulses + kernel timers: the latency probe is woken by a pulse from a
 *     CLOCK_MONOTONIC timer (SIGEV_PULSE_INIT, MsgReceivePulse) on a private
 *     channel, exactly how periodic real-time work is normally driven on QNX.
 *   - TIMER_TOLERANCE: asks the kernel for a tight expiry tolerance.
 *   - System page: CPU count and ClockCycles() rate (SYSPAGE_ENTRY(qtime)).
 *   - ClockPeriod(): the kernel tick, reported so the analyzer can relate
 *     latency to timer resolution.
 *   - TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT): latency spikes are written
 *     into the kernel event trace so they line up with tracelogger captures.
 *   - Per-CPU idle threads of procnto (pid 1, priority 0) give exact CPU load.
 *
 * Build with qcc from QNX SDP 8.0, e.g.  qcc -Vgcc_ntox86_64 ...
 * The agent needs to run as root (or hold PROCMGR_AID_XPROCESS_QUERY) to see
 * every process unsanitized.
 *
 * SPDX-License-Identifier: MIT
 */
#if !defined(__QNX__)
#error "platform_qnx.c is only built for QNX targets"
#endif

#include "cs_platform.h"

#include <devctl.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/neutrino.h>
#include <sys/procfs.h>
#include <sys/states.h>
#include <sys/syspage.h>
#include <sys/trace.h>
#include <sys/utsname.h>

#define CS_PULSE_CODE (_PULSE_CODE_MINAVAIL + 3)

/* ---------------------------------------------------------------- utils -- */

static void copy_name(char *dst, size_t n, const char *src)
{
    if (src == NULL) {
        dst[0] = '\0';
        return;
    }
    const char *slash = strrchr(src, '/');
    snprintf(dst, n, "%s", slash ? slash + 1 : src);
    /* exefile may end with a newline */
    size_t l = strlen(dst);
    while (l > 0 && (dst[l - 1] == '\n' || dst[l - 1] == '\r')) {
        dst[--l] = '\0';
    }
}

static const char *state_name(int s)
{
    switch (s) {
    case STATE_DEAD:        return "DEAD";
    case STATE_RUNNING:     return "RUNNING";
    case STATE_READY:       return "READY";
    case STATE_STOPPED:     return "STOPPED";
    case STATE_SEND:        return "SEND";
    case STATE_RECEIVE:     return "RECEIVE";
    case STATE_REPLY:       return "REPLY";
    /* STACK and WAITTHREAD exist before QNX 8.0 only. */
#ifdef STATE_STACK
    case STATE_STACK:       return "STACK";
#endif
#ifdef STATE_WAITTHREAD
    case STATE_WAITTHREAD:  return "WAITTHREAD";
#endif
    case STATE_WAITPAGE:    return "WAITPAGE";
    case STATE_SIGSUSPEND:  return "SIGSUSPEND";
    case STATE_SIGWAITINFO: return "SIGWAITINFO";
    case STATE_NANOSLEEP:   return "NANOSLEEP";
    case STATE_MUTEX:       return "MUTEX";
    case STATE_CONDVAR:     return "CONDVAR";
    case STATE_JOIN:        return "JOIN";
    case STATE_INTR:        return "INTR";
    case STATE_SEM:         return "SEM";
    /* States added in QNX 8.0 (sys/states.h). A muon mutex wait is a mutex wait, so it
     * is reported as MUTEX and the inversion detectors treat it the same way. */
#ifdef STATE_MUON_MUTEX
    case STATE_MUON_MUTEX:  return "MUTEX";
#endif
#ifdef STATE_MQ_SEND
    case STATE_MQ_SEND:     return "MQ_SEND";
#endif
#ifdef STATE_MQ_RECEIVE
    case STATE_MQ_RECEIVE:  return "MQ_RECEIVE";
#endif
#ifdef STATE_WAITCTX
    case STATE_WAITCTX:     return "WAITCTX";
#endif
#ifdef STATE_RWLOCK_READ
    case STATE_RWLOCK_READ: return "RWLOCK_READ";
#endif
#ifdef STATE_RWLOCK_WRITE
    case STATE_RWLOCK_WRITE: return "RWLOCK_WRITE";
#endif
#ifdef STATE_BARRIER
    case STATE_BARRIER:     return "BARRIER";
#endif
#ifdef STATE_PIPE
    case STATE_PIPE:        return "PIPE";
#endif
    default:                return "UNKNOWN";
    }
}

static const char *policy_name(int p)
{
    switch (p) {
    case SCHED_FIFO:     return "FIFO";
    case SCHED_RR:       return "RR";
#ifdef SCHED_SPORADIC
    case SCHED_SPORADIC: return "SPORADIC";
#endif
    default:             return "OTHER";
    }
}

/* Open the devctl() control file of a process. QNX 8.0 documents
 * /proc/<pid>/ctl; /proc/<pid>/as is kept as a fallback for older images. */
static int open_ctl(pid_t pid)
{
    char path[64];
    snprintf(path, sizeof(path), "/proc/%d/ctl", (int)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        snprintf(path, sizeof(path), "/proc/%d/as", (int)pid);
        fd = open(path, O_RDONLY | O_CLOEXEC);
    }
    return fd;
}

static void process_name(pid_t pid, char *out, size_t n)
{
    char path[64];
    char buf[PATH_MAX];
    out[0] = '\0';
    snprintf(path, sizeof(path), "/proc/%d/exefile", (int)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        ssize_t r = read(fd, buf, sizeof(buf) - 1);
        close(fd);
        if (r > 0) {
            buf[r] = '\0';
            copy_name(out, n, buf);
        }
    }
    if (out[0] == '\0') {
        snprintf(out, n, pid == 1 ? "procnto" : "pid-%d", (int)pid);
    }
}

static void thread_name(int fd, int tid, char *out, size_t n)
{
    procfs_threadctl tctl;
    out[0] = '\0';
    memset(&tctl, 0, sizeof(tctl));
    tctl.tid = tid;
    tctl.cmd = _NTO_TCTL_NAME;
    struct _thread_name *tn = (struct _thread_name *)(&tctl.data);
    tn->name_buf_len = (int)(sizeof(tctl.data) - sizeof(*tn));
    tn->new_name_len = -1; /* < 0: read the current name */
    if (devctl(fd, DCMD_PROC_THREADCTL, &tctl, sizeof(tctl), NULL) == EOK) {
        tn->name_buf[tn->name_buf_len - 1] = '\0';
        snprintf(out, n, "%s", tn->name_buf);
    }
}

/* ---------------------------------------------------------------- init --- */

int cs_plat_init(cs_sysinfo_t *si)
{
    struct utsname u;
    memset(si, 0, sizeof(*si));
    if (uname(&u) == 0) {
        snprintf(si->os, sizeof(si->os), "%s", u.sysname);
        snprintf(si->release, sizeof(si->release), "%s", u.release);
        snprintf(si->machine, sizeof(si->machine), "%s", u.machine);
        snprintf(si->hostname, sizeof(si->hostname), "%s", u.nodename);
    } else {
        snprintf(si->os, sizeof(si->os), "QNX");
    }
    si->ncpu = _syspage_ptr->num_cpu;
    si->cycles_per_sec = SYSPAGE_ENTRY(qtime)->cycles_per_sec;

    struct _clockperiod cp;
    if (ClockPeriod(CLOCK_REALTIME, NULL, &cp, 0) == 0) {
        si->tick_ns = cp.nsec;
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
    if (cpu < 0 || cpu >= 32) {
        return -1;
    }
    /* Runmask: the calling thread may only run on the CPUs whose bit is set. */
    return ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)(1u << cpu)) == -1 ? -1 : 0;
}

/* ------------------------------------------------------------ snapshot --- */

static int walk_process(pid_t pid, cs_thread_cb cb, void *ctx)
{
    int fd = open_ctl(pid);
    if (fd < 0) {
        return 0; /* process exited or not permitted: skip */
    }

    cs_thread_t t;
    char pname[CS_NAME_MAX];
    process_name(pid, pname, sizeof(pname));

    int count = 0;
    procfs_status st;
    memset(&st, 0, sizeof(st));
    /* DCMD_PROC_TIDSTATUS returns the thread with the given tid, or the next
     * higher one if it no longer exists; ESRCH ends the walk. */
    for (st.tid = 1; devctl(fd, DCMD_PROC_TIDSTATUS, &st, sizeof(st), NULL) == EOK;
         st.tid++) {
        memset(&t, 0, sizeof(t));
        t.pid = pid;
        t.tid = (int)st.tid;
        snprintf(t.pname, sizeof(t.pname), "%s", pname);
        thread_name(fd, t.tid, t.tname, sizeof(t.tname));
        t.state = state_name(st.state);
        t.prio = st.priority;
        t.rprio = st.real_priority;
        t.policy = policy_name(st.policy);
        t.last_cpu = st.last_cpu;
        t.sutime_ns = st.sutime;

        switch (st.state) {
        case STATE_SEND:
        case STATE_REPLY:
            t.blk_kind = CS_BLK_CONNECT;
            t.blk_pid = (long)st.blocked.connect.pid;
            t.blk_obj = (uint64_t)st.blocked.connect.chid;
            break;
        case STATE_MUTEX:
        case STATE_CONDVAR:
        case STATE_SEM:
            t.blk_kind = CS_BLK_SYNC;
            t.blk_obj = (uint64_t)st.blocked.sync.sync;
            break;
        case STATE_RECEIVE:
            t.blk_kind = CS_BLK_CHANNEL;
            t.blk_obj = (uint64_t)st.blocked.channel.chid;
            break;
        case STATE_JOIN:
            t.blk_kind = CS_BLK_JOIN;
            t.blk_obj = (uint64_t)st.blocked.join.tid;
            break;
        default:
            t.blk_kind = CS_BLK_NONE;
        }
        cb(&t, ctx);
        count++;
    }
    close(fd);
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

/* procnto (pid 1) owns one idle thread per CPU. Their accumulated CPU time is exactly
 * each CPU's idle time. On QNX 8.0 they are named idle_cpu_<N> and run at priority 1;
 * older releases run them at priority 0, so priority 0 is kept as a fallback. The name
 * gives the CPU number, so the array is ordered by CPU whatever the thread ids are. */
#define CS_IDLE_MAX 64
static int idle_tid[CS_IDLE_MAX];  /* tid of procnto's idle thread for each CPU */
static int idle_ncpu = -1;         /* -1: not discovered yet */

/* Find the idle threads once: names are read with an extra devctl() per thread, and
 * procnto's idle threads never change while the system runs. */
static void discover_idle(int fd)
{
    int prio0_tid[CS_IDLE_MAX];   /* pre-8.0 idle threads: priority 0, unnamed */
    int by_prio = 0;
    procfs_status st;
    char name[64];
    idle_ncpu = 0;
    memset(&st, 0, sizeof(st));
    for (st.tid = 1;
         devctl(fd, DCMD_PROC_TIDSTATUS, &st, sizeof(st), NULL) == EOK;
         st.tid++) {
        thread_name(fd, st.tid, name, sizeof(name));
        if (strncmp(name, "idle_cpu_", 9) == 0) {
            int cpu = atoi(name + 9);
            if (cpu >= 0 && cpu < CS_IDLE_MAX) {
                idle_tid[cpu] = st.tid;
                if (cpu + 1 > idle_ncpu) {
                    idle_ncpu = cpu + 1;
                }
            }
        } else if (st.real_priority == 0 && by_prio < CS_IDLE_MAX) {
            prio0_tid[by_prio++] = st.tid;
        }
    }
    if (idle_ncpu == 0) {
        memcpy(idle_tid, prio0_tid, sizeof(int) * (size_t)by_prio);
        idle_ncpu = by_prio;
    }
}

int cs_plat_cpu_idle(uint64_t *idle_ns, int max)
{
    int fd = open_ctl(1);
    if (fd < 0) {
        return 0;
    }
    if (idle_ncpu < 0) {
        discover_idle(fd);
    }
    int n = idle_ncpu < max ? idle_ncpu : max;
    procfs_status st;
    for (int cpu = 0; cpu < n; cpu++) {
        memset(&st, 0, sizeof(st));
        st.tid = idle_tid[cpu];
        if (idle_tid[cpu] <= 0 ||
            devctl(fd, DCMD_PROC_TIDSTATUS, &st, sizeof(st), NULL) != EOK ||
            st.tid != idle_tid[cpu]) {
            close(fd);
            return 0;
        }
        idle_ns[cpu] = st.sutime;
    }
    close(fd);
    return n;
}

/* --------------------------------------------------------- probe timer --- */

struct cs_ptimer {
    int     chid;
    int     coid;
    timer_t timer;
};

cs_ptimer_t *cs_ptimer_create(void)
{
    cs_ptimer_t *t = calloc(1, sizeof(*t));
    if (t == NULL) {
        return NULL;
    }
    int flags = 0;
#ifdef _NTO_CHF_PRIVATE
    flags |= _NTO_CHF_PRIVATE; /* nobody else can connect to our channel */
#endif
    t->chid = ChannelCreate(flags);
    if (t->chid == -1) {
        free(t);
        return NULL;
    }
    t->coid = ConnectAttach(0, 0, t->chid, _NTO_SIDE_CHANNEL, 0);
    if (t->coid == -1) {
        ChannelDestroy(t->chid);
        free(t);
        return NULL;
    }

    struct sigevent ev;
    /* SIGEV_PULSE_PRIO_INHERIT: the pulse is delivered at the receiving
     * thread's own (SCHED_FIFO) priority. */
    SIGEV_PULSE_INIT(&ev, t->coid, SIGEV_PULSE_PRIO_INHERIT, CS_PULSE_CODE, 0);
    if (timer_create(CLOCK_MONOTONIC, &ev, &t->timer) == -1) {
        ConnectDetach(t->coid);
        ChannelDestroy(t->chid);
        free(t);
        return NULL;
    }

    /* Ask for the tightest expiry tolerance the kernel allows. Setting a
     * tolerance below the clock period needs PROCMGR_AID_HIGH_RESOLUTION_TIMER
     * (root has it); failure is harmless, the default is used. */
    struct itimerspec tol;
    memset(&tol, 0, sizeof(tol));
    tol.it_value.tv_nsec = 1000;
    (void)timer_settime(t->timer, TIMER_TOLERANCE, &tol, NULL);
    return t;
}

int cs_ptimer_wait_until(cs_ptimer_t *t, uint64_t abs_ns)
{
    struct itimerspec its;
    memset(&its, 0, sizeof(its));
    its.it_value.tv_sec = (time_t)(abs_ns / 1000000000ull);
    its.it_value.tv_nsec = (long)(abs_ns % 1000000000ull);
    /* One-shot absolute timer: re-armed for every deadline so a late wake-up
     * never leaves stale pulses queued behind it. */
    if (timer_settime(t->timer, TIMER_ABSTIME, &its, NULL) == -1) {
        return -1;
    }
    struct _pulse pulse;
    for (;;) {
        if (MsgReceivePulse(t->chid, &pulse, sizeof(pulse), NULL) == -1) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        if (pulse.code == CS_PULSE_CODE) {
            return 0;
        }
    }
}

void cs_ptimer_destroy(cs_ptimer_t *t)
{
    if (t == NULL) {
        return;
    }
    timer_delete(t->timer);
    ConnectDetach(t->coid);
    ChannelDestroy(t->chid);
    free(t);
}

void cs_trace_marker(int code, const char *msg)
{
    /* Ignored by the kernel unless a tracelogger session is capturing. */
    (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, code, msg);
}
