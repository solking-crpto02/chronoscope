# Chronoscope wire protocol (version 1)

The agent writes newline-delimited JSON (NDJSON): one JSON object per line, UTF-8. The
same format is used on stdout (`--stdout`), over TCP (`--port`), and in recordings, so a
recording is simply a saved stream.

All times `t` are nanoseconds since the agent's start (`hello.t0_ns`, a `CLOCK_MONOTONIC`
reading). Every record has a `type`.

## `hello`: once per connection

```json
{"type":"hello","v":1,"agent":"chronoscope-agent","agent_version":"1.0.0",
 "os":"QNX","release":"8.0.0","machine":"x86_64","host":"qnx-target","ncpu":4,
 "cycles_per_sec":1000000000,"tick_ns":1000000,"interval_ns":250000000,"t0_ns":1961154159585,
 "probe":{"enabled":true,"period_ns":1000000,"priority":60,"requested_priority":60,
          "policy":"FIFO","marker_ns":0,"cpu":-1},
 "pid_filter":0}
```

- `probe.priority` is the priority the probe actually got. If it differs from
  `requested_priority` (or is 0), the agent could not use `SCHED_FIFO` and the analyzer
  says so.
- `probe.cpu` is `-1` when the probe is not pinned.
- A `hello` with a different `t0_ns` starts a new session.
- Recordings made by the simulator add `"simulated": true` and `"scenario"`. The UI labels
  such data as simulated everywhere.

## `lat`: latency samples since the previous record

```json
{"type":"lat","t":250123462,"missed":4,"dropped":0,"s":[59038,30655,51920,90271,46376]}
```

- `s`: wake-up latency of each probe period in nanoseconds (`wake time − deadline`),
  saturated at 4294967295.
- `missed`: periods that passed entirely while the probe was not running.
- `dropped`: samples lost because the ring buffer was full (should stay 0).

## `names`: process and thread names that are new or changed

```json
{"type":"names","t":250123462,"n":[[53260,0,"robot-ctl"],[53260,3,"control-high"]]}
```

Each entry is `[pid, tid, name]`; `tid` 0 names the process. Names are sent once per
connection and again only when they change.

## `snap`: one snapshot of every thread

```json
{"type":"snap","t":250123462,"cost_ns":307000,"nthreads":163,
 "idle":[8690000000,1946020000000],
 "th":[[53260,3,"MUTEX",50,50,"FIFO",0,42000000,1,53260,140737488355328]]}
```

- `cost_ns`: how long the agent took to collect this snapshot.
- `idle`: cumulative idle time per CPU in nanoseconds (from the kernel's idle threads).
- `th`: one array per thread, by index:

| # | Field | Meaning |
|---|---|---|
| 0 | `pid` | process id |
| 1 | `tid` | thread id |
| 2 | `state` | QNX thread state name: `RUNNING`, `READY`, `MUTEX`, `CONDVAR`, `SEM`, `SEND`, `REPLY`, `RECEIVE`, `NANOSLEEP`, `JOIN`, `INTR`, `SIGWAITINFO`, … |
| 3 | `prio` | current (effective) priority, including inheritance boosts |
| 4 | `rprio` | the thread's own (real) priority |
| 5 | `policy` | `FIFO`, `RR`, `SPORADIC` or `OTHER` |
| 6 | `cpu` | CPU the thread last ran on |
| 7 | `sutime_ns` | cumulative CPU time |
| 8 | `blk_kind` | what it is blocked on: 0 none, 1 sync object, 2 connection (SEND/REPLY), 3 channel (RECEIVE), 4 join |
| 9 | `blk_pid` | for kind 2: the server's pid; for kind 4: the joined tid |
| 10 | `blk_obj` | for kind 1: the sync object's address; for kinds 2 and 3: the channel id |

## `bye`: the agent is stopping

```json
{"type":"bye","t":750150478}
```

## Compatibility

Readers must ignore unknown record types and unknown fields. A new major protocol
version changes `v`.
