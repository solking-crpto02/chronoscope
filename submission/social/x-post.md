# X thread (3 posts)

Image for post 1: `x-post.png` (1600x900). Alt text: Chronoscope dashboard connected live to a QNX OS 8.0 target, showing wake-up latency charts and an "Unbounded priority inversion" finding.

## Post 1

On a real-time system, a late answer is a wrong answer. When a control loop misses its deadline, the cause is almost never in that thread.

For the @QNX_News Global Hackathon I built Chronoscope to find it, live, on QNX OS 8.0. 🧵 1/3

Demo: https://youtu.be/EX2mS8ETKl0

## Post 2

Image: `x-post-2.png` (1600x900). Alt text: A Chronoscope finding from a live QNX OS 8.0 target: unbounded priority inversion, naming the blocked thread, the lock holder and the interfering thread, with how to fix it.

A tiny C agent on the target reads every thread's state from the QNX kernel and measures wake-up latency with a 1 ms probe.

The dashboard explains what went wrong: priority inversion, CPU hogs, IPC stalls, missed periods. It names the culprit thread and the exact fix. 2/3

## Post 3

It guards your pipeline too: chronoscope check fails the build when timing regresses and writes JUnit and HTML reports.

Tested live on QNX OS 8.0. Open source (MIT), with a codelab.

Try it: https://chronoscope-6pv.pages.dev
Code: https://github.com/solking-crpto02/chronoscope

#QNX #RTOS 3/3
