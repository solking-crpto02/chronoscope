# Changelog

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
