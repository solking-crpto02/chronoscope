<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" alt="Chronoscope" width="420">
  </picture>
</p>

<p align="center">
  <b>See why a real-time thread missed its deadline, while the system is running.</b><br>
  Live thread timelines, wake-up latency and plain-language findings for <b>QNX OS 8.0</b>.
</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-2f80ed"></a>
  <img alt="QNX OS 8.0" src="https://img.shields.io/badge/target-QNX%20OS%208.0-19c3a6">
  <img alt="No dependencies" src="https://img.shields.io/badge/host-Python%203.9%2B%2C%20no%20dependencies-555">
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="Chronoscope dashboard replaying the simulated showcase recording: health 10/100, latency spikes over budget, latency histogram and per-core CPU load" width="900"><br>
  <sub>The dashboard on the bundled <b>simulated</b> showcase recording.
  <a href="https://chronoscope-6pv.pages.dev">Try it in the browser</a>.</sub>
</p>

---

## Why Chronoscope

Robots, cars, medical devices and industrial controllers run on real-time operating
systems because a late answer is a wrong answer. When a control loop misses its
deadline, the cause is rarely in the loop itself. It is a low-priority thread holding a
lock, an interrupt-heavy driver above the loop's priority, a server channel that does not
inherit its client's priority, or a CPU that is simply full.

These problems are intermittent and invisible from inside the application. Today the
usual way to find them on QNX is to capture a kernel event trace and study it by hand in
the IDE's System Profiler. That is powerful, but it needs an instrumented kernel, an
expert, and a reproduction of the problem at the moment the trace is running.

**Chronoscope watches all the time instead.** A small agent on the target samples every
thread's state from the QNX process manager four times a second and runs a real-time
latency probe. The host app turns that stream into a live dashboard and, more
importantly, into findings a developer can act on:

> **Unbounded priority inversion blocks control-high.** control-high (priority 50) was
> waiting for a lock held by logger-low (priority 10), but logger-low could not run
> because planner-mid (priority 30) had the CPU.
> **How to fix it:** create the shared mutex with `PTHREAD_PRIO_INHERIT`…

The same analysis runs headless in CI, so a timing regression fails the build before it
reaches a vehicle or a patient.

## What it does

| | |
|---|---|
| **Live thread timeline** | Every thread's state (running, ready, blocked on a lock, waiting on a message reply, sleeping), with priority boosts highlighted. |
| **Wake-up latency** | A `SCHED_FIFO` probe thread measures how late a periodic task wakes up: median, 99th, 99.9th percentile, worst case, jitter and whole periods missed. |
| **Automatic findings** | Detects unbounded priority inversion, message-passing stalls on fixed-priority channels, priority boosting, latency budget violations with the thread that caused them, missed periods, starvation, CPU hogs and saturated cores. Each finding says what happened, shows the evidence and explains the fix in QNX terms. |
| **Health score** | One number and a verdict for the whole system, so a test engineer knows at a glance whether a build is safe. |
| **CI timing gate** | `chronoscope check run.ndjson --budget-us 250` exits non-zero and writes JUnit XML when timing requirements fail. |
| **Reports** | Export a self-contained HTML report, Markdown for a pull request, or JSON. |
| **Record and replay** | Record a field run to a file, open it later in the browser, or attach it to a bug report. |
| **Works without hardware** | A deterministic simulator of a QNX robot controller drives the whole UI for learning and demos. Simulated data is labelled as such everywhere it appears. |

The agent is under 2,000 lines of C with no dependencies. The host app is pure Python
3.9+ with no third-party packages and a hand-written web front end, so it installs
anywhere, including air-gapped labs.

## Quick start: no QNX hardware needed

```bash
git clone https://github.com/solking-crpto02/chronoscope.git chronoscope && cd chronoscope
make demo                 # same as: PYTHONPATH=host python3 -m chronoscope serve --demo showcase --open
```

Open <http://127.0.0.1:8750>. The **showcase** scenario simulates a robot controller that
runs cleanly, then suffers an interrupt storm above the control loop's priority and an
unbounded priority inversion. Use **Connect → Demo scenarios** to switch to the other
workloads, or **Open a recording** to load one of the files in `samples/`.

To install the `chronoscope` command instead of using `PYTHONPATH`:

```bash
python3 -m pip install ./host
chronoscope serve --demo showcase --open
```

## Run it on QNX OS 8.0

Tested configuration and build requirements:

| | |
|---|---|
| **QNX version** | QNX Software Development Platform (SDP) 8.0, QNX OS 8.0 |
| **Target** | QEMU x86_64 virtual machine made with `mkqnximage` (tested). The aarch64le build for Raspberry Pi 4 compiles but has not been run on a board. |
| **Toolchain** | `qcc` from SDP 8.0 (gcc 12.2, `-Vgcc_ntox86_64` or `-Vgcc_ntoaarch64le`), C11, links `-lsocket` |
| **Host** | Linux, macOS or Windows with Python 3.9+ (for the web app); Linux or Windows for the SDP |
| **Tested on** | QNX OS 8.0.0 x86_64 in QEMU with KVM, built with `mkqnximage` on Ubuntu under WSL 2 (Windows 11) |

Two real recordings from that target are in `samples/`: `qemu-inversion.ndjson` (60 s of
`rt-workload inversion`) and `qemu-hog.ndjson` (30 s of `rt-workload hog`). Open them with
`chronoscope serve --replay samples/qemu-inversion.ndjson` or analyze them with
`chronoscope analyze`. A virtual machine nested in WSL 2 wakes up about 0.2 ms late at
the median and has occasional stalls of many milliseconds when the host deschedules it,
so even an idle VM exceeds the default 250 µs budget; Chronoscope reports those spikes
without a culprit thread and points to the VM. On real hardware use the default budget.

### 1. Install QNX SDP 8.0

Create a myQNX account on the QNX website and request the free non-commercial licence,
install **QNX Software Center**, and install **QNX SDP 8.0** with it. Then load the
environment in every shell you build from:

```bash
source ~/qnx800/qnxsdp-env.sh       # Windows: qnxsdp-env.bat
```

### 2. Build the agent and the example workload

```bash
make qnx                    # x86_64 for the QEMU target
make qnx ARCH=aarch64le     # Raspberry Pi 4
```

Outputs: `agent/build/qnx-<arch>/chronoscope-agent` and
`examples/rt-workload/build/qnx-<arch>/rt-workload`.

### 3. Start a QNX 8.0 virtual machine

```bash
mkdir -p ~/qnxvm && cd ~/qnxvm
mkqnximage --type=qemu --arch=x86_64 --build --run   # builds the image and boots it
mkqnximage --getip                                   # in another shell, same folder: the target's IP
```

The default image has `root` with password `root`, and `sshd` running.

### 4. Copy and start the agent

```bash
TARGET=$(cd ~/qnxvm && mkqnximage --getip)
scp agent/build/qnx-x86_64/chronoscope-agent examples/rt-workload/build/qnx-x86_64/rt-workload root@$TARGET:/tmp/
ssh root@$TARGET /tmp/chronoscope-agent --port 7878
```

The agent needs root to read other processes' threads from `/proc` and to run its probe
at `SCHED_FIFO` priority. It only reads; it changes nothing on the target.

### 5. Open the dashboard

```bash
chronoscope serve --agent $TARGET:7878 --open
# or, with no open port, stream over ssh:
chronoscope serve --ssh root@$TARGET --agent-path /tmp/chronoscope-agent --open
```

### 6. Make something go wrong

```bash
ssh root@$TARGET /tmp/rt-workload inversion --cpu 0    # unbounded priority inversion
ssh root@$TARGET /tmp/rt-workload inherit   --cpu 0    # the fix: PTHREAD_PRIO_INHERIT
ssh root@$TARGET /tmp/rt-workload msgpass --fixed-priority --cpu 0
ssh root@$TARGET /tmp/rt-workload hog       --cpu 0    # priority-62 CPU hog
```

Within a few seconds the matching finding appears in the dashboard. The
[codelab](docs/CODELAB.md) walks through each one and its fix.

## Agent options

```text
chronoscope-agent [options]
  -s, --stdout              write NDJSON to stdout (e.g. over ssh)
  -p, --port N              listen for the analyzer on TCP port N (default 7878)
  -b, --bind ADDR           bind address for TCP mode (default 0.0.0.0)
  -i, --interval-ms N       snapshot interval (default 250)
  -P, --period-us N         latency probe period (default 1000)
  -r, --priority N          probe SCHED_FIFO priority (default 60)
  -m, --marker-us N         insert a kernel trace event when latency > N us
  -c, --probe-cpu N         pin the probe to CPU N (measure that CPU)
  -n, --no-probe            only sample threads, do not run the latency probe
  -d, --duration S          stop after S seconds (default: run until killed)
  -t, --pid PID             only report threads of one process
```

Set the probe's priority to the priority of the control loop you care about: the probe
then experiences exactly the interference that loop would.

## Use it in CI

Record a run on the target during your integration test, then gate on it:

```bash
chronoscope record --agent $TARGET:7878 --duration 60 -o run.ndjson
chronoscope check run.ndjson --budget-us 250 --max-missed 0 --fail-on critical --junit timing.xml
```

`check` exits `0` when every requirement holds, `1` when one fails and `2` when the file
holds no telemetry. `--p99-us`, `--max-over-rate` and `--fail-on warning` tighten the gate.
See `.forgejo/workflows/ci.yml` (Codeberg) or `.github/workflows/ci.yml` (GitHub Actions)
for a working example.

## Host a public demo

The dashboard can be put online with simulated data so judges and colleagues can try it
without installing anything. `--public` makes it read-only: visitors cannot switch the
source, connect to another host or upload files.

```bash
docker build -t chronoscope-demo .
docker run --rm -p 8750:8750 chronoscope-demo
```

Any container host that sets `$PORT` works with the same image. Without Docker:
`chronoscope serve --demo showcase --public --host 0.0.0.0 --port 8750`.

A static snapshot of the simulated showcase recording is online at
<https://chronoscope-6pv.pages.dev>. `sh tools/build-static-demo.sh dist/pages` builds it for
any static host (it is fixed: changing the budget or window does not re-run the analysis).

## Command reference

```text
chronoscope serve     [--demo NAME | --agent HOST:PORT | --ssh USER@HOST | --replay FILE | --stdin]
                      [--budget-us 250] [--record FILE] [--host 127.0.0.1] [--port 8750] [--open] [--public]
chronoscope record    [--agent HOST:PORT] -o FILE [--duration S]
chronoscope analyze   FILE [--budget-us N] [--window S] [-f text|md|html|json] [-o FILE]
chronoscope check     FILE [--budget-us N] [--p99-us N] [--max-missed N] [--fail-on LEVEL] [--junit FILE]
chronoscope simulate  SCENARIO [-d SECONDS] [-o FILE]
```

## How it works

```mermaid
flowchart LR
  subgraph Target["QNX OS 8.0 target"]
    P["/proc/&lt;pid&gt;/ctl<br/>DCMD_PROC_TIDSTATUS"] --> A
    Q["SCHED_FIFO probe<br/>timer + pulse"] --> A
    A["chronoscope-agent<br/>(C, no dependencies)"]
  end
  A -- "NDJSON over TCP or ssh" --> S
  subgraph Host["Developer machine or CI"]
    S["Session + analysis engine<br/>(Python, stdlib only)"] --> W["Web dashboard"]
    S --> R["Reports: HTML, Markdown, JSON"]
    S --> C["chronoscope check<br/>exit code + JUnit"]
  end
```

- [How Chronoscope uses QNX](docs/HOW_IT_USES_QNX.md): every QNX API, the file and function that calls it, and why.
- [Architecture](docs/ARCHITECTURE.md) and [wire protocol](docs/PROTOCOL.md).
- [Codelab: find and fix a priority inversion on QNX 8.0](docs/CODELAB.md).

## How it differs from System Profiler

QNX's System Profiler (in the Momentics IDE) is the right tool for deep, event-by-event
analysis of a kernel trace. Chronoscope is built for a different moment:

| | System Profiler | Chronoscope |
|---|---|---|
| When it runs | A capture window you start on purpose | Continuously, with its own overhead shown on screen |
| What it needs | Instrumented kernel, trace capture, the IDE | One static binary on the target and a browser |
| What you get | Every kernel event, to explore by hand | Findings in plain language with the fix, plus a health score |
| Where it fits | Expert root-cause work at a desk | Development, test benches, CI gates and field recordings |

They work together: start the agent with `--marker-us 200` and every latency spike also
drops a user event into the kernel trace, so you can jump straight to it in System
Profiler.

## Limits worth knowing

- Thread states are sampled (default every 250 ms). A short inversion between two samples
  can be missed; the latency probe still catches its effect. Lower `--interval-ms` for
  finer detail at a little more cost.
- The probe measures latency at its own priority on the CPU it runs on. Pin it with
  `--probe-cpu` to the core your control loop uses.
- Inside QEMU, the host can deschedule the virtual CPU, which shows up as latency spikes
  with no thread to blame. Chronoscope says so in the finding. Use a real board for final
  numbers.

## Project layout

```text
agent/                 QNX 8.0 agent in C (platform_qnx.c is the QNX-specific part)
examples/rt-workload/  small QNX program that reproduces each timing fault on demand
host/chronoscope/      analysis engine, simulator, CLI, web server and web app
host/tests/            host tests (unit, CLI, server, web smoke test)
samples/               simulated recordings, plus two real QNX 8.0 recordings (qemu-*)
docs/                  codelab, QNX usage, architecture and protocol
brand/                 logo files
submission/            hackathon description, video script and checklist
```

## Development

```bash
make test        # agent unit + smoke tests (Linux build) and all host tests
make demo        # run the dashboard on simulated data
make samples     # regenerate samples/
```

The agent also builds for Linux (`make -C agent linux`) so the tests and the protocol can
be exercised in CI without QNX; the QNX build uses `platform_qnx.c` instead.

## Security and privacy

- The web app listens on `127.0.0.1` by default. Use `--host 0.0.0.0` only on a trusted
  network.
- The agent is read-only, sends only scheduling data, and talks to one client at a time.
  Bind it to a private interface with `--bind` or use `--stdout` over ssh.
- Nothing is sent anywhere else. The app makes no outside network requests and loads no
  third-party code.

## Licence

MIT, see [LICENSE](LICENSE).

QNX is a trademark of BlackBerry Limited. Chronoscope is an independent project and is
not affiliated with or endorsed by BlackBerry or QNX.
