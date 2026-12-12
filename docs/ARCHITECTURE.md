# Architecture

Chronoscope has two halves joined by a simple line-based protocol
([PROTOCOL.md](PROTOCOL.md)).

```mermaid
flowchart LR
  subgraph T["QNX OS 8.0 target: chronoscope-agent (C)"]
    SM["sampler thread<br/>/proc devctl walk"] --> TR["transport<br/>stdout or TCP 7878"]
    PR["probe thread, SCHED_FIFO<br/>timer pulse + MsgReceivePulse"] --> RB["latency ring<br/>PRIO_INHERIT mutex"] --> TR
  end
  TR -- NDJSON --> SRC
  subgraph H["Developer machine or CI: chronoscope (Python)"]
    SRC["sources.py<br/>agent, ssh, stdin, file, simulator"] --> SES["session.py"] --> AN["analysis.py"]
    AN --> SRV["server.py + web app"]
    AN --> REP["report.py: HTML, Markdown, JSON"]
    AN --> CLI["cli.py check: exit code + JUnit"]
  end
```

## Agent (`agent/`)

| File | Role |
|---|---|
| `cs_agent.c` | Options, main loop, record encoding. Takes a snapshot every `--interval-ms`, drains latency samples, sends names only when they change. Discards data while no client is connected. |
| `platform_qnx.c` | Everything QNX-specific: procfs thread walk, thread names, CPU idle time, pulse timer, runmask, trace markers. See [HOW_IT_USES_QNX.md](HOW_IT_USES_QNX.md). |
| `platform_linux.c` | The same interface on Linux, used only to test the agent and the protocol in CI. |
| `cs_probe.c` | The latency probe thread and its lock-protected ring buffer. |
| `cs_transport.c` | stdout or a single-client TCP listener (newest client wins). |
| `cs_json.c` | A small streaming JSON writer with escaping. |

Design rules: no heap allocation in the probe loop; the probe never blocks on the
network; the sampler runs at normal priority so it cannot disturb what it measures; the
agent only reads system state.

## Host (`host/chronoscope/`)

| Module | Role |
|---|---|
| `session.py` | Parses records into a thread-safe `Session`: latency batches, snapshots, names. Tolerates bad lines and counts them. |
| `analysis.py` | Turns a session (or its last N seconds) into the dashboard model: latency statistics and histogram, per-CPU load, thread rows, timeline lanes, and findings with severity, evidence and advice. |
| `simulator.py` | A deterministic 1 ms-tick model of the QNX scheduler (fixed priorities, mutexes with and without inheritance, channels with client-priority inheritance, `_NTO_CHF_FIXED_PRIORITY`) plus a latency probe model. It drives demos, tests and the bundled samples. |
| `sources.py` | Background readers: TCP agent (with reconnect), a command such as `ssh … --stdout`, stdin, live simulator, recording replay. Optionally tees everything to a recording file. |
| `server.py` | Small HTTP server (standard library) serving the API and the static web app with a strict Content-Security-Policy. |
| `report.py` | Text, Markdown, self-contained HTML and JUnit output. |
| `cli.py` | `serve`, `record`, `analyze`, `check`, `simulate`. |
| `web/` | The dashboard: plain HTML, CSS and JavaScript, canvas charts, light and dark themes, no third-party code. |

### Findings pipeline

`analyze()` builds an `_Analyzer` over the chosen window and runs each detector in turn:
latency budget (with culprit correlation), missed periods, probe health, priority
inversion, message-passing stalls, priority boosts, starvation, CPU hogs and saturation.
Each detector produces a `Finding(id, severity, title, summary, evidence, advice,
threads, t_start, t_end)` and flags the threads involved so the UI can highlight them.
The health score starts at 100 and loses 30 per critical and 10 per warning finding
(capped), so the verdict is predictable and explainable.

## Testing

- `agent/tests/test_agent.c`: JSON writer, ring buffer, deadline arithmetic, platform layer, a live probe run.
- `agent/tests/smoke.sh`: runs the agent and validates its output stream.
- `host/tests/`: session parsing, one test per detector against the scenario built to trigger it, CLI exit codes and JUnit, HTML escaping of hostile thread names, HTTP API and path traversal, and a run of the web app against a fake DOM for every scenario.
