# Demo video script (target length 2:45, hard limit 3:00)

Rules to keep in mind: the video must show the project **running on a QNX OS 8.0 target**
(the QEMU image counts), be under 3 minutes, be uploaded to YouTube (unlisted is fine
unless the rules say otherwise), and contain **no copyrighted music and no third-party
logos or trademarks**. Record your own voice, or use no music at all. Close unrelated
windows and hide browser bookmarks, other tabs and desktop icons before recording.

Setup before you press record:

- QEMU target booted with `mkqnximage`, agent and `rt-workload` copied to `/tmp`.
- Terminal A: `ssh root@$TARGET` (for the target commands).
- Terminal B: on the host, ready to run `chronoscope serve --agent $TARGET:7878`.
- Browser zoom at 110 to 125% so text is readable on a phone.
- Dark theme in the dashboard.

| Time | On screen | Narration (say it in your own words) |
|---|---|---|
| 0:00–0:15 | The Chronoscope logo, then the dashboard on the showcase demo. | "On a real-time system, a late answer is a wrong answer. When a control loop misses its deadline, the cause is usually somewhere else in the system, and it's invisible from inside your code. This is Chronoscope." |
| 0:15–0:35 | Terminal A on the QNX target: `uname -a` (shows QNX 8.0), then `/tmp/chronoscope-agent --port 7878`. | "Chronoscope has a small agent that runs on QNX OS 8.0. Here it's on a QEMU target. It reads every thread's scheduling state from the QNX process manager and runs a real-time probe that measures how late a periodic thread wakes up." |
| 0:35–0:50 | Terminal B: `chronoscope serve --agent $TARGET:7878`. Browser: dashboard connected, green dot, target line "QNX 8.0.0", health 100. | "On my laptop, the dashboard connects to it live. The system is healthy: wake-ups are within a few microseconds and the budget is 250." |
| 0:50–1:30 | Terminal A: `/tmp/rt-workload inversion --cpu 0`. Dashboard: health drops, the critical finding appears. Click "Show on timeline". Point at control-high (pink), logger-low (orange), planner-mid (blue). | "Now I start a program with a classic bug. Within seconds Chronoscope reports an unbounded priority inversion. It names the three threads: the high-priority control thread is blocked on a lock held by a low-priority logger, which can't run because a medium-priority planner has the CPU. And it tells me the fix: use priority inheritance." |
| 1:30–1:55 | Ctrl+C, then `/tmp/rt-workload inherit --cpu 0`. Dashboard: the finding clears; the yellow boost stripe on logger-low. | "Here's the same program with the mutex set to PTHREAD_PRIO_INHERIT. The inversion is gone, and you can see QNX boosting the logger to priority 50 while it holds the lock. That yellow stripe is the kernel's priority inheritance at work." |
| 1:55–2:15 | `/tmp/rt-workload hog --cpu 0`. Latency chart jumps; "latency budget" and "missed periods" findings name the priority-62 thread. | "A thread above the control loop's priority eats half the CPU. Latency jumps to milliseconds, periods are missed, and Chronoscope names the thread responsible and how to contain it, with a lower priority, sporadic scheduling or a runmask." |
| 2:15–2:35 | Terminal B: `chronoscope check bad.ndjson --budget-us 250` showing FAIL and exit code 1, then a good recording showing PASS. Quick look at the HTML report. | "The same analysis runs in CI. Record a run during your hardware-in-the-loop test, and chronoscope check fails the build when timing requirements break, with a JUnit report and a shareable HTML report." |
| 2:35–2:50 | Dashboard overview, then the README's System Profiler comparison or the codelab page. | "Chronoscope is always on, needs no IDE, and explains problems in QNX's own terms. It complements System Profiler: every spike is also marked in the kernel trace. It's open source under MIT, with a codelab to get started. Thanks for watching." |

Tips:

- Rehearse once with a timer. If you run long, shorten the hog section first.
- If the inversion takes a few seconds to appear, keep talking over the timeline; do not
  cut, so judges can see it is live.
- Keep the simulated badge out of the live-target part, so it is clear the data is real.
