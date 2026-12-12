"""Chronoscope - real-time scheduling insight for QNX OS 8.0.

The host side of Chronoscope: ingests the NDJSON telemetry stream produced by
``chronoscope-agent`` running on a QNX 8.0 target (or a recording of it),
analyzes it, and presents thread timelines, latency statistics and
plain-language findings in a web UI, reports and CI checks.
"""

__version__ = "1.0.0"
PROTOCOL_VERSION = 1
