# How Chronoscope uses QNX OS 8.0

Chronoscope is built on QNX's own interfaces rather than on a portability layer. This page
lists every QNX-specific mechanism it uses, the exact file and function that uses it, and
why. All QNX code lives in two files: `agent/src/platform_qnx.c` (the agent) and
`examples/rt-workload/rt_workload.c` (the fault generator). Everything else in the agent
is portable C so it can also be unit-tested on Linux in CI.

## 1. Reading every thread's scheduling state from the process manager

| QNX interface | Where | Why |
|---|---|---|
| `/proc/<pid>/ctl` opened read-only, falling back to `/proc/<pid>/as` | `open_ctl()` in `platform_qnx.c` | The QNX 8.0 documentation directs `devctl()` process queries to `ctl`. Root is needed to see other users' processes. |
| `devctl(fd, DCMD_PROC_TIDSTATUS, &procfs_status, …)` | `walk_process()` | Returns one thread's `debug_thread_t`: `state`, `priority`, `real_priority`, `policy`, `last_cpu`, `sutime` and the `blocked` union. The call returns the thread with the requested tid or the next higher one, so the loop sets `tid` past the returned thread and stops at `ESRCH`. |
| `debug_thread_t.blocked` union | `walk_process()` | Tells Chronoscope *what* a blocked thread waits for: `connect.pid` and `connect.chid` for `STATE_SEND` and `STATE_REPLY` (which server a client is waiting on), `sync.sync` for `STATE_MUTEX`, `STATE_CONDVAR` and `STATE_SEM` (which lock), `channel.chid` for `STATE_RECEIVE`, `join.tid` for `STATE_JOIN`. This is what makes priority-inversion and message-passing findings possible. State names follow QNX 8.0's `<sys/states.h>`: `STATE_STACK` and `STATE_WAITTHREAD` are gone, and a `STATE_MUON_MUTEX` wait is reported as `MUTEX`. |
| `priority` versus `real_priority` | `walk_process()`, then `analysis.py` | QNX raises `priority` above `real_priority` when priority inheritance boosts a thread (mutex owner or message-passing server). Chronoscope shows these boosts on the timeline and uses them to tell a bounded inversion (inheritance working) from an unbounded one. |
| `devctl(fd, DCMD_PROC_THREADCTL, …)` with `_NTO_TCTL_NAME` and a negative `new_name_len` | `thread_name()` | Reads the name of a thread in another process, so the UI says `control-high` instead of `tid 3`. |
| `/proc/<pid>/exefile` | `process_name()` | Executable path of each process. |
| `procnto` idle threads (pid 1, one per CPU: `idle_cpu_N` at priority 1 on QNX 8.0, priority 0 on older releases) | `cs_plat_cpu_idle()` | Per-CPU idle time from the kernel's own idle threads, which gives exact per-core load without extra instrumentation. The threads are found once by name, then read directly each snapshot. |
| `procnto` tick threads (`clock_cpu_N`, `ipi_cpu_N`, priority 254-255) | `analysis.py` | They run for microseconds on every clock tick, so they are present in every latency spike. The culprit search ignores them and ranks the other threads by CPU used during spikes. |

## 2. System facts from the system page and the clock

| QNX interface | Where | Why |
|---|---|---|
| `_syspage_ptr->num_cpu` | `cs_plat_init()` | Number of CPUs for the per-core load chart and the idle-thread mapping. |
| `SYSPAGE_ENTRY(qtime)->cycles_per_sec` | `cs_plat_init()` | Clock-cycle rate, reported to the host. |
| `ClockPeriod(CLOCK_REALTIME, NULL, &cp, 0)` | `cs_plat_init()` | The kernel tick. The analyzer compares latency spikes to the tick and warns when timers are being rounded to it. |

## 3. A real-time latency probe built from QNX primitives

The probe answers the question a control engineer actually has: *if my periodic thread
ran at this priority on this CPU, how late would it wake up?*

| QNX interface | Where | Why |
|---|---|---|
| `ChannelCreate(_NTO_CHF_PRIVATE)` and `ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0)` | `cs_ptimer_create()` | A private channel and side-channel connection to receive timer pulses. |
| `SIGEV_PULSE_INIT(…, SIGEV_PULSE_PRIO_INHERIT, …)` and `timer_create(CLOCK_MONOTONIC, …)` | `cs_ptimer_create()` | The timer fires a pulse; with `SIGEV_PULSE_PRIO_INHERIT` the pulse is delivered at the receiving thread's own priority, so the measurement reflects that priority. |
| `timer_settime(…, TIMER_TOLERANCE, …)` | `cs_ptimer_create()` | Sets a 1 µs tolerance so the timer is not deliberately coalesced. Errors are ignored because a finer tolerance than the clock period needs `PROCMGR_AID_HIGH_RESOLUTION_TIMER`. |
| `timer_settime(…, TIMER_ABSTIME, …)` re-armed for every deadline, then `MsgReceivePulse()` | `cs_ptimer_wait_until()` | Absolute deadlines on a fixed grid, so latency is `wake time − deadline` and drift never accumulates. Deadlines that pass entirely are counted as missed periods (`cs_probe_next_deadline()` in `cs_probe.c`). |
| `pthread_attr_setschedpolicy(SCHED_FIFO)` and the requested priority | `cs_probe_start()` in `cs_probe.c` | The probe runs at the priority of the loop being protected (default 60). If the agent is not allowed to use `SCHED_FIFO`, it says so in the `hello` record and the UI raises a "probe did not run at real-time priority" warning instead of showing misleading numbers. |
| `pthread_mutexattr_setprotocol(PTHREAD_PRIO_INHERIT)` | `cs_lat_ring_init()` in `cs_probe.c` | The ring buffer shared by the probe and the sender is protected by an inheriting mutex, so the agent itself can never cause the inversion it is looking for. |
| `ThreadCtl(_NTO_TCTL_RUNMASK, 1 << cpu)` | `cs_plat_pin_self()`, used by `--probe-cpu` | Pins the probe to the CPU the control loop uses, so it sees that core's interference. |
| `pthread_setname_np(…, "cs-probe")` | `cs_probe_start()` | The probe shows up by name in the agent's own data and is excluded from blame. |

## 4. Bridging to QNX's own tracing

| QNX interface | Where | Why |
|---|---|---|
| `TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, code, msg)` | `cs_trace_marker()`, called from `probe_main()` when latency exceeds `--marker-us` | Every spike also lands in the kernel event trace as a user string event, so a capture taken with `tracelogger` and opened in the IDE's System Profiler can be searched straight to the moment Chronoscope flagged. |

## 5. Networking

| QNX interface | Where | Why |
|---|---|---|
| BSD sockets from `io-sock`, linked with `-lsocket` | `cs_transport.c` | One TCP client at a time, non-blocking `accept()` via `poll()`, `TCP_NODELAY`. With `--stdout` the agent needs no network at all and runs over `ssh`. |

## 6. Reproducing QNX timing faults on purpose (`rt-workload`)

`examples/rt-workload/rt_workload.c` exists so a developer can see each finding on a real
target and learn the fix:

| Mode | QNX mechanism | Function |
|---|---|---|
| `inversion` | Three `SCHED_FIFO` threads (priorities 10, 30, 50) sharing a mutex created with `PTHREAD_PRIO_NONE` | `run_mutex()`, `low_logger()`, `medium_hog()`, `high_control()` |
| `inherit` | The same threads with `PTHREAD_PRIO_INHERIT`; the timeline shows the logger boosted to 50 | `run_mutex()` |
| `msgpass` | `ChannelCreate`, `MsgSend`, `MsgReceive`, `MsgReply` between a priority-50 client and a priority-10 server; QNX runs the server at the client's priority | `run_msgpass()`, `server_fn()`, `client_fn()` |
| `msgpass --fixed-priority` | The server channel is created with `_NTO_CHF_FIXED_PRIORITY`, which disables that inheritance and stalls the client | `run_msgpass()` |
| `hog` | A priority-62 thread runs 5 ms of every 10 ms, above the probe | `run_hog()`, `hog_fn()` |
| `--cpu N` | `ThreadCtl(_NTO_TCTL_RUNMASK)` to put everything on one core so the effects are deterministic | `pin_self()` |

## 7. QNX scheduling knowledge in the analysis engine

The host-side rules in `host/chronoscope/analysis.py` encode how the QNX microkernel
schedules, which is what turns raw states into advice:

- `detect_inversion()`: a high-priority thread in `STATE_MUTEX` or `STATE_SEM`, a lower-priority thread in the same process `READY` (preempted while it holds the lock), and a middle-priority thread taking the CPU. QNX mutexes inherit by default, so this pattern means someone opted out with `PTHREAD_PRIO_NONE`, which is exactly what the advice says.
- `detect_ipc_inversion()`: a client in `STATE_SEND` or `STATE_REPLY` whose server (from `blocked.connect.pid`) is `READY` at a lower priority, matched to the server thread that last received on that channel. In QNX the server normally inherits the client's priority, so a stall points at `_NTO_CHF_FIXED_PRIORITY` or a server thread pool that is too small.
- `detect_boosts()`: `priority > real_priority` means inheritance is working. The finding separates mutex boosts from message-passing boosts and only warns when boosting is constant, which suggests a lock or server on the critical path.
- `_latency_culprits()`: for each latency spike, which threads above the probe's priority were consuming CPU in that interval, using `sutime` deltas.

All of this is covered by tests that replay simulated QNX workloads
(`host/tests/test_analysis.py`) so each rule is checked against the exact situation it
was written for.
