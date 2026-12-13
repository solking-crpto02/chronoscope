# Changelog

## Verified on QNX OS 8.0 (2026-12-13)

- Built with QNX SDP 8.0 and run on QNX OS 8.0.0 (QEMU x86_64). `state_name()` follows the
  QNX 8.0 thread states (no `STACK`/`WAITTHREAD`; `MUON_MUTEX` reported as `MUTEX`).
- Per-CPU load on QNX 8.0: idle threads are found by their `idle_cpu_N` names (they run
  at priority 1, not 0), and are hidden from the thread lists.
- Latency culprit search ranks threads by CPU used during spikes and ignores procnto's
  `clock_cpu_N`/`ipi_cpu_N` tick threads, which were wrongly blamed on the real target.
- Real recordings `samples/qemu-inversion.ndjson` and `samples/qemu-hog.ndjson`, with
  regression tests.
- `chronoscope analyze` and `check` print UTF-8 on Windows consoles.
- Forgejo Actions CI on Codeberg.

## 1.0.0 (2026-12)

First release, for the QNX Global Hackathon.

- `chronoscope-agent` for QNX OS 8.0 (x86_64 and aarch64le): thread state sampling through
  `/proc` and `devctl()`, a `SCHED_FIFO` wake-up latency probe on a pulse timer, optional
  runmask pinning and kernel trace markers, TCP or stdout transport.
- Host app: live dashboard, analysis engine with nine kinds of findings and a health score,
  HTML/Markdown/JSON reports, record and replay, `check` CI gate with JUnit output,
  read-only public demo mode.
- Deterministic QNX workload simulator with seven scenarios and bundled recordings.
- `rt-workload` example that reproduces priority inversion, priority inheritance,
  message-passing inheritance and its fixed-priority failure, and a CPU hog.
- Codelab, QNX usage notes, architecture and protocol documentation.
