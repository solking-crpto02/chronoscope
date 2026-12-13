# Devpost submission text

Copy each section into the matching Devpost field.

**Project name:** Chronoscope

**Category:** Developer Tooling & Host Tools

**Tagline (short description):**
See why a real-time thread missed its deadline, while your QNX 8.0 system is running.

**Links:**
- Code: https://github.com/solking-crpto02/chronoscope (mirror: https://codeberg.org/nwabu001/chronoscope)
- Demo video: https://youtu.be/EX2mS8ETKl0
- Codelab: https://github.com/solking-crpto02/chronoscope/blob/main/docs/CODELAB.md
- Try it in the browser (simulated data): https://chronoscope-6pv.pages.dev

---

## Inspiration

On a real-time system, a late answer is a wrong answer. A robot arm, a braking controller
or an infusion pump can be correct in every line of code and still fail because a thread
woke up 3 ms late. The cause is almost never in the late thread. It is a low-priority
logger holding a lock, a driver running above the control loop, a server channel that
stopped inheriting its client's priority, or a core that is simply full.

These faults are intermittent, they disappear under a debugger, and they are invisible
from inside the application. We wanted the equivalent of a heart monitor for a QNX
system: always on, cheap, and able to say in plain words what is wrong and how to fix it.

## What it does

Chronoscope has two parts.

**`chronoscope-agent`** runs on the QNX OS 8.0 target. Four times a second it reads every
thread's scheduling state from the QNX process manager (`/proc` and `devctl()`): state,
current and own priority, policy, CPU, CPU time, and exactly what a blocked thread is
waiting for (which mutex, which server process, which channel). In parallel, a
`SCHED_FIFO` probe thread wakes on a 1 ms pulse timer and measures how late it woke up,
which is exactly what a control loop at that priority would experience.

**The Chronoscope app** turns that stream into:

- a live **thread timeline** showing running, ready, lock-blocked, message-blocked and
  sleeping threads, with priority-inheritance boosts highlighted;
- **wake-up latency** over time and as a distribution, against a budget you set, with
  missed periods counted;
- **findings in plain language**: unbounded priority inversion, message-passing stalls on
  fixed-priority channels, priority boosting, latency budget violations with the thread
  that caused them, missed periods, starvation, CPU hogs and saturated cores. Each finding
  shows its evidence and the fix in QNX terms (for example `PTHREAD_PRIO_INHERIT`,
  `_NTO_CHF_FIXED_PRIORITY`, `SCHED_SPORADIC`, runmasks);
- a **health score** and verdict for the whole system;
- **reports** (self-contained HTML, Markdown for pull requests, JSON);
- a **CI gate**: `chronoscope check run.ndjson --budget-us 250` exits non-zero and writes
  JUnit XML when timing requirements fail, so a timing regression fails the build.

A deterministic simulator of a QNX robot controller drives the full UI without hardware,
for learning and demos; simulated data is labelled as such everywhere it appears. The
`rt-workload` example reproduces each fault on a real target on demand.

## How we built it

- **Agent:** C11, no dependencies, built with `qcc` from QNX SDP 8.0 and run on QNX OS 8.0.0
  x86_64 in QEMU (`mkqnximage`); it also builds for aarch64le (Raspberry Pi 4), not yet
  run on a board. QNX features used:
  `DCMD_PROC_TIDSTATUS` and the `debug_thread_t` blocked union, `DCMD_PROC_THREADCTL` with
  `_NTO_TCTL_NAME`, `/proc/<pid>/exefile`, `procnto` idle threads for per-core load, the
  system page, `ClockPeriod()`, `timer_create()` with `SIGEV_PULSE` and `TIMER_ABSTIME` on a
  private channel received with `MsgReceivePulse()`, `TIMER_TOLERANCE`,
  `ThreadCtl(_NTO_TCTL_RUNMASK)`, and `TraceEvent()` user events so every latency spike is
  also marked in a kernel trace. `docs/HOW_IT_USES_QNX.md` lists each one with the file and
  function that uses it.
- **Analysis engine:** Python standard library only. Each detector encodes how the QNX
  microkernel schedules: for example, a high-priority thread in `STATE_MUTEX` while the
  lower-priority owner is `READY` and a middle-priority thread runs is an unbounded
  inversion, because QNX mutexes inherit priority by default; a client in `STATE_REPLY`
  whose server sits `READY` at a lower priority points to `_NTO_CHF_FIXED_PRIORITY`.
- **Simulator:** a 1 ms-tick model of QNX fixed-priority scheduling with mutexes (with and
  without inheritance), channels with client-priority inheritance, and the latency probe.
  It generates every demo and every test case, so each detector is tested against the
  exact situation it was written for.
- **Web app:** plain HTML, CSS and canvas JavaScript, light and dark themes, served by a
  tiny local server with a strict Content-Security-Policy. No frameworks, no CDN, so it
  runs in air-gapped labs.
- **Quality:** 32 agent tests (the agent also builds on Linux so CI can test it) and 42
  host tests covering every detector, real recordings from a QNX 8.0 target, the CLI
  exit codes, HTML escaping of hostile thread names, the HTTP API and the web app itself;
  CI on every push (GitHub Actions, mirrored on Codeberg's Forgejo Actions).

## Build and run on QNX 8.0

- **QNX version:** QNX SDP 8.0, QNX OS 8.0.0.
- **Target:** QEMU x86_64 virtual machine made with `mkqnximage` (tested, with KVM, on
  Ubuntu under WSL 2). The aarch64le build for Raspberry Pi 4 compiles but was not run on
  a board.
- **Toolchain:** `qcc` from SDP 8.0 (gcc 12.2, `-Vgcc_ntox86_64`), C11, `-lsocket`.
- **Steps:** `source ~/qnx800/qnxsdp-env.sh && make qnx`, copy `chronoscope-agent` and
  `rt-workload` to the target, run `chronoscope-agent --port 7878` there, then
  `chronoscope serve --agent <target>:7878` on the host. The README has the full guide,
  and `samples/qemu-*.ndjson` are real recordings from the target.

## How it differs from QNX System Profiler

System Profiler in the Momentics IDE is the right tool for deep, event-by-event analysis
of a kernel trace. Chronoscope is built for a different moment:

- **Always on, not a capture window.** It runs continuously at low cost, so it is already
  watching when the intermittent fault happens.
- **Answers, not raw events.** It names the problem, the threads involved, the evidence
  and the fix, and summarises the system in one health score.
- **No IDE needed.** One static binary on the target and a browser, or nothing but a
  recording file.
- **Built for pipelines.** `chronoscope check` turns timing requirements into a pass or
  fail with JUnit output.

The two work together: with `--marker-us`, Chronoscope drops a user event into the kernel
trace at every spike, so an engineer can jump straight to it in System Profiler.

## Challenges we ran into

- Telling a *bounded* inversion (inheritance working, short boost) from an *unbounded*
  one from sampled states alone. The answer was to look at the triangle of threads
  together (blocked waiter, preempted owner, interfering middle thread) and at
  `priority` versus `real_priority`.
- Measuring latency without disturbing it: the probe never touches the network, uses an
  inheriting mutex for its ring buffer, and absolute deadlines so missed periods are
  counted rather than hidden.
- The real target taught us something the simulator could not: QNX's per-CPU kernel tick
  threads (`clock_cpu_N`, `ipi_cpu_N`, priority 254) run in every latency spike, so a
  naive "who was running" search blamed the kernel. Ranking threads by CPU used during
  spikes, and ignoring the tick threads, made the culprit finding name the real offender.
- Making the demo honest: the simulator had to reproduce real QNX behaviour closely
  enough that the same detectors fire on it as on a target, and the UI labels it clearly.

## Accomplishments that we're proud of

- A finding a developer can act on in seconds, written in QNX's own vocabulary.
- One file, `platform_qnx.c`, holds every QNX-specific line, and the rest of the agent is
  tested in CI.
- A codelab that takes a newcomer from "what is priority inversion" to a CI timing gate.

## What we learned

How much of a QNX system's real-time behaviour is visible through `/proc` alone, how
priority inheritance works across both mutexes and message passing, and how to turn
scheduling theory into checks a CI pipeline can run.

## What's next for Chronoscope

- Import `tracelogger` kernel traces for event-level detail inside the same UI.
- Per-thread latency probes attached to existing threads.
- Multi-target fleet view for test benches.
- Packaging the agent for QNX Software Center.

## Built with

C, QNX SDP 8.0 (`qcc`), QNX OS 8.0, QEMU (`mkqnximage`), Python, JavaScript, HTML, CSS,
Forgejo Actions (Codeberg).

## AI assistance

Most of the code, tests, documentation and the demo video were produced with an AI coding
assistant (Claude), working on my machine under my direction. I installed QNX SDP 8.0 with
my own licence; the agent was built with it and every result shown was checked on a real
QNX OS 8.0 target (QEMU), plus the automated test suite and CI. The video narration is a
synthetic voice.
