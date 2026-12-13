# Codelab: find and fix a priority inversion on QNX OS 8.0

**Duration:** about 45 minutes (15 minutes if you skip the QNX target and use the simulator).
**You will learn:** what priority inversion, priority inheritance and message-passing
inheritance look like on a running QNX 8.0 system, how to measure wake-up latency, and how
to stop a timing regression in CI.

## What you'll build

You will run a small real-time program that misbehaves on purpose, watch Chronoscope
diagnose it, fix the code, and prove the fix with numbers.

## What you'll need

- A computer with Python 3.9 or later and a web browser.
- For the QNX part: QNX SDP 8.0 installed (free non-commercial licence from your myQNX
  account) and either a QEMU target made with `mkqnximage` or a Raspberry Pi 4 running QNX
  OS 8.0.
- This repository.

```bash
git clone https://github.com/solking-crpto02/chronoscope.git chronoscope && cd chronoscope
```

---

## Step 1. Learn the dashboard on simulated data (5 minutes)

```bash
make demo
```

Your browser opens <http://127.0.0.1:8750>. The yellow **Simulated data** badge tells you
this is the built-in simulator, which models a robot controller on a 4-core QNX target.

Look at four places:

1. **System health** gives one score and a verdict. It drops as problems appear.
2. **Wake-up latency over time** shows how late a priority-60 periodic thread woke up.
   The dashed line is your budget (250 µs by default; change it at the top right).
3. **Findings** explains each problem, shows the evidence and says how to fix it.
4. **Thread timeline** shows what every thread was doing. Blue is running, orange is
   ready but waiting for a CPU, pink is blocked on a lock, violet is waiting for a
   message reply, and grey is sleeping. A yellow stripe means the thread is running
   above its own priority because QNX boosted it.

Wait about 30 seconds. The showcase runs cleanly at first, then a priority-62 interrupt
storm arrives and a priority inversion starts. Click **Show on timeline** under the
inversion finding: the three threads involved move to the top of the timeline and the
time range is shaded.

> **Checkpoint:** you can find `control-high` stuck in pink (blocked on a lock) while
> `logger-low` is orange (ready) and `planner-mid` is blue (running).

## Step 2. Understand what you just saw (3 minutes)

- `control-high` (priority 50) needs a mutex.
- `logger-low` (priority 10) holds that mutex.
- `planner-mid` (priority 30) is busy and outranks `logger-low`, so `logger-low` never
  gets the CPU to finish and release the lock.
- Result: the priority-50 thread waits for a priority-30 thread that has nothing to do
  with it. This is **unbounded priority inversion**, the classic real-time bug.

QNX prevents this by default: its mutexes use **priority inheritance**, which temporarily
raises the lock holder to the priority of the highest waiter. The inversion only happens
when code opts out with `PTHREAD_PRIO_NONE`.

## Step 3. Build for QNX (5 minutes)

```bash
source ~/qnx800/qnxsdp-env.sh
make qnx                      # or: make qnx ARCH=aarch64le for a Raspberry Pi 4
```

You now have `agent/build/qnx-x86_64/chronoscope-agent` and
`examples/rt-workload/build/qnx-x86_64/rt-workload`.

## Step 4. Boot a QNX 8.0 target (10 minutes the first time)

```bash
mkdir -p ~/qnxvm && cd ~/qnxvm
mkqnximage --type=qemu --arch=x86_64 --build --run
```

In a second terminal, in the same folder:

```bash
export TARGET=$(mkqnximage --getip)
cd -   # back to the repository
scp agent/build/qnx-x86_64/chronoscope-agent examples/rt-workload/build/qnx-x86_64/rt-workload root@$TARGET:/tmp/
```

The password for `root` on a default `mkqnximage` image is `root`.

## Step 5. Connect Chronoscope to the target (2 minutes)

```bash
ssh root@$TARGET /tmp/chronoscope-agent --port 7878 &
PYTHONPATH=host python3 -m chronoscope serve --agent $TARGET:7878 --open
```

The source pill at the top now shows your target with a green dot, the simulated badge
is gone, and the target line shows `QNX 8.0.0`. On an idle target the verdict should be
healthy.

> If your image has more than one CPU, add `--probe-cpu 0` to the agent so the probe
> measures the same core the workload uses in the next step.

## Step 6. Cause an unbounded priority inversion (5 minutes)

```bash
ssh root@$TARGET /tmp/rt-workload inversion --cpu 0
```

Within a few seconds:

- A **Critical** finding, *Unbounded priority inversion blocks control-high*, appears.
- The thread table marks the three `rt-workload` threads.
- The health score drops.

Here is the code that causes it, in `examples/rt-workload/rt_workload.c`:

```c
pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_NONE);   /* inversion mode */
```

Stop the workload with Ctrl+C.

## Step 7. Fix it with priority inheritance (5 minutes)

```bash
ssh root@$TARGET /tmp/rt-workload inherit --cpu 0
```

The only difference is:

```c
pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
```

Now:

- The critical finding is gone.
- On the timeline, `logger-low` gets a **yellow stripe** while it holds the lock: QNX
  boosted it to priority 50, so `planner-mid` can no longer delay it.
- Chronoscope reports this as a *priority boost* finding. It is a warning only if the
  boost happens constantly, which would mean a slow critical section on the hot path.

> **Checkpoint:** you have seen the bug, the fix, and the kernel's mechanism (the boost)
> that makes the fix work.

## Step 8. The same problem with QNX message passing (5 minutes)

QNX servers inherit the priority of the client that sends to them. Run:

```bash
ssh root@$TARGET /tmp/rt-workload msgpass --cpu 0
```

`sensor-server` (priority 10) is boosted while it serves `brake-client` (priority 50),
so the client's requests are not delayed by medium-priority work. Now turn the
inheritance off:

```bash
ssh root@$TARGET /tmp/rt-workload msgpass --fixed-priority --cpu 0
```

The server channel is created with `_NTO_CHF_FIXED_PRIORITY`. Chronoscope raises a
**message-passing stall**: the client waits in `REPLY` state while its server sits ready
at priority 10. The advice tells you to remove the flag or give the server its own
priority.

## Step 9. Find a latency thief (5 minutes)

```bash
ssh root@$TARGET /tmp/rt-workload hog --cpu 0
```

A priority-62 thread runs 5 ms out of every 10 ms. The latency chart jumps to
milliseconds, missed periods appear, and the *latency budget* finding names the thread
that was running above the probe during the spikes, with two fixes: lower its priority
or bound its CPU use with `SCHED_SPORADIC`, or keep it off the control loop's core with
a runmask (for example `on -C 1 …` or `ThreadCtl(_NTO_TCTL_RUNMASK)`).

## Step 10. Stop the regression in CI (5 minutes)

Record a minute of the inversion and the fix:

```bash
ssh root@$TARGET /tmp/rt-workload inversion --cpu 0 --duration 70 &
PYTHONPATH=host python3 -m chronoscope record --agent $TARGET:7878 --duration 60 -o bad.ndjson
ssh root@$TARGET /tmp/rt-workload inherit --cpu 0 --duration 70 &
PYTHONPATH=host python3 -m chronoscope record --agent $TARGET:7878 --duration 60 -o good.ndjson
```

Stop `serve` first if it is still connected; the agent talks to one client at a time.

Gate on them:

```bash
PYTHONPATH=host python3 -m chronoscope check bad.ndjson  --budget-us 250 --junit timing.xml; echo "exit $?"
PYTHONPATH=host python3 -m chronoscope check good.ndjson --budget-us 250; echo "exit $?"
```

The first exits with `1` and lists the failure; the second exits with `0`. Add the
`check` line to your pipeline after your hardware-in-the-loop test and a timing
regression fails the build. `timing.xml` is JUnit, so most CI systems show it as a
failed test with the finding as the message.

No target handy? The same commands work on the bundled recordings:

```bash
PYTHONPATH=host python3 -m chronoscope check samples/inversion.ndjson
```

## Step 11. Share what you found (2 minutes)

Use **Export → HTML report** in the dashboard, or:

```bash
PYTHONPATH=host python3 -m chronoscope analyze bad.ndjson -f html -o report.html
```

The report is a single file with no external resources, ready to attach to a ticket.

---

## Summary

You saw three QNX scheduling behaviours on a live system:

| Situation | What Chronoscope showed | Fix |
|---|---|---|
| Mutex with `PTHREAD_PRIO_NONE` | Critical: unbounded priority inversion | Use `PTHREAD_PRIO_INHERIT` (the QNX default) or a priority ceiling |
| Server channel with `_NTO_CHF_FIXED_PRIORITY` | Critical: message-passing stall | Let the server inherit client priority |
| High-priority CPU hog | Critical: latency budget and missed periods, culprit named | Lower or budget it (`SCHED_SPORADIC`), or isolate it with a runmask |

## Where to go next

- Point the agent at your own system and set `--priority` to your control loop's priority.
- Add `--marker-us 200` to the agent and capture a kernel trace: every spike is marked in
  System Profiler.
- Read [How Chronoscope uses QNX](HOW_IT_USES_QNX.md) to see how each finding is derived
  from the kernel's thread state.
