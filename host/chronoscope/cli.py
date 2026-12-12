"""``chronoscope`` command line.

    chronoscope serve       web app (live agent, ssh, stdin, recording or demo)
    chronoscope record      save an agent stream to an NDJSON recording
    chronoscope analyze     print findings for a recording (text/md/html/json)
    chronoscope check       CI gate: non-zero exit if timing requirements fail
    chronoscope simulate    generate a simulated recording
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from typing import List, Optional

from . import __version__
from .analysis import analyze, fmt_ns
from .report import to_html, to_junit, to_markdown, to_text
from .session import Session, load_file
from .simulator import SCENARIOS, generate


def _parse_hostport(v: str, default_port: int = 7878):
    if ":" in v:
        h, p = v.rsplit(":", 1)
        return h, int(p)
    return v, default_port


def _window(v: Optional[float]) -> Optional[int]:
    return int(v * 1e9) if v else None


def cmd_serve(a: argparse.Namespace) -> int:
    from .server import App, serve
    if a.public and (a.agent or a.ssh or a.stdin):
        print("chronoscope: --public only serves --demo or --replay", file=sys.stderr)
        return 2
    app = App(budget_us=a.budget_us, record=a.record, public=a.public)
    if a.agent:
        h, p = _parse_hostport(a.agent)
        app.agent(h, p)
    elif a.ssh:
        extra = f" --probe-cpu {a.probe_cpu}" if a.probe_cpu is not None else ""
        app.command(f"ssh -o BatchMode=yes {a.ssh} {a.agent_path} --stdout{extra}")
    elif a.stdin:
        app.stdin()
    elif a.replay:
        with open(a.replay, encoding="utf-8", errors="replace") as f:
            app.replay(f.read(), f"file: {a.replay}", realtime=a.realtime)
    else:
        app.demo(a.demo, a.speed)
    serve(app, a.host, a.port, a.open)
    return 0


def cmd_record(a: argparse.Namespace) -> int:
    out = open(a.output, "w", encoding="utf-8") if a.output != "-" else sys.stdout
    deadline = time.monotonic() + a.duration if a.duration else None
    n = 0
    try:
        if a.agent:
            h, p = _parse_hostport(a.agent)
            with socket.create_connection((h, p), timeout=10) as sock:
                sock.settimeout(1.0)
                buf = b""
                while deadline is None or time.monotonic() < deadline:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    for ln in lines:
                        out.write(ln.decode("utf-8", "replace") + "\n")
                        n += 1
        else:
            for line in sys.stdin:
                out.write(line)
                n += 1
                if deadline and time.monotonic() >= deadline:
                    break
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"chronoscope: cannot record: {e}", file=sys.stderr)
        return 1
    finally:
        if out is not sys.stdout:
            out.close()
    print(f"chronoscope: recorded {n} records to {a.output}", file=sys.stderr)
    return 0


def _load(path: str) -> Session:
    if path == "-":
        s = Session()
        s.source_label = "stdin"
        s.feed_lines(sys.stdin)
        return s
    return load_file(path)


def cmd_analyze(a: argparse.Namespace) -> int:
    s = _load(a.file)
    if not s.snaps and not s.batches:
        print("chronoscope: no telemetry records found", file=sys.stderr)
        return 2
    r = analyze(s, int(a.budget_us * 1000), _window(a.window))
    if a.format == "json":
        text = json.dumps(r, indent=1)
    elif a.format == "md":
        text = to_markdown(r)
    elif a.format == "html":
        text = to_html(r)
    else:
        text = to_text(r)
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"chronoscope: wrote {a.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    s = _load(a.file)
    if not s.snaps and not s.batches:
        print("chronoscope check: FAIL - no telemetry records found")
        return 2
    r = analyze(s, int(a.budget_us * 1000), _window(a.window))
    st = r["latency"]["stats"]
    failures: List[str] = []
    lines: List[str] = []

    def gate(ok: bool, text: str, key: Optional[str] = None) -> None:
        lines.append(f"  {'PASS' if ok else 'FAIL'}  {text}")
        if not ok and key:
            failures.append(key)

    if st["count"]:
        if a.p99_us is not None:
            gate(st["p99"] <= a.p99_us * 1000,
                 f"p99 latency {fmt_ns(st['p99'])} <= {a.p99_us:g} µs", "latency-budget")
        gate(st["max"] <= a.budget_us * 1000 or st["over_rate"] <= a.max_over_rate,
             f"samples over {a.budget_us:g} µs budget: {st['over_rate'] * 100:.3f}% "
             f"(allowed {a.max_over_rate * 100:.3f}%)", "latency-budget")
        gate(st["missed"] <= a.max_missed,
             f"missed periods {st['missed']} <= {a.max_missed}", "missed-deadlines")
    levels = {"critical": 0, "warning": 1, "info": 2}
    limit = levels[a.fail_on]
    for f in r["findings"]:
        sev = f["severity"]
        if sev in levels and levels[sev] <= limit and f["id"] not in ("latency-budget",
                                                                      "missed-deadlines"):
            gate(False, f"{sev}: {f['title']}", f["id"])
    ok = not failures
    print(f"chronoscope check: {'PASS' if ok else 'FAIL'} — {r['health']['verdict']} "
          f"(health {r['health']['score']}/100, {r['meta']['window_s']:.1f} s analyzed)")
    print("\n".join(lines))
    if a.junit:
        with open(a.junit, "w", encoding="utf-8") as fh:
            fh.write(to_junit(r, failures))
    return 0 if ok else 1


def cmd_simulate(a: argparse.Namespace) -> int:
    lines = generate(a.scenario, a.duration, a.seed)
    if a.output == "-":
        sys.stdout.write("\n".join(lines) + "\n")
    else:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"chronoscope: wrote {len(lines)} records ({a.duration:g} s, scenario "
              f"{a.scenario}, SIMULATED) to {a.output}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="chronoscope",
        description="Real-time scheduling insight for QNX OS 8.0: thread timelines, "
                    "wake-up latency and plain-language findings.")
    p.add_argument("--version", action="version", version=f"chronoscope {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="run the web app")
    src = sp.add_mutually_exclusive_group()
    src.add_argument("--agent", metavar="HOST[:PORT]", help="connect to chronoscope-agent over TCP")
    src.add_argument("--ssh", metavar="USER@HOST", help="start the agent over ssh and stream it")
    src.add_argument("--stdin", action="store_true", help="read NDJSON from stdin")
    src.add_argument("--replay", metavar="FILE", help="open a recording")
    src.add_argument("--demo", default="showcase", choices=sorted(SCENARIOS),
                     help="built-in simulated demo (default: showcase)")
    sp.add_argument("--agent-path", default="chronoscope-agent",
                    help="agent path on the target for --ssh (default: chronoscope-agent)")
    sp.add_argument("--probe-cpu", type=int, help="with --ssh: pin the probe to this CPU")
    sp.add_argument("--realtime", action="store_true", help="with --replay: play at recorded pace")
    sp.add_argument("--speed", type=float, default=1.0, help="demo speed multiplier")
    sp.add_argument("--record", metavar="FILE", help="also append everything received to FILE")
    sp.add_argument("--budget-us", type=float, default=250, help="latency budget (default 250)")
    sp.add_argument("--host", default="127.0.0.1", help="listen address (default 127.0.0.1)")
    sp.add_argument("--port", type=int, default=8750, help="listen port (default 8750)")
    sp.add_argument("--open", action="store_true", help="open a browser")
    sp.add_argument("--public", action="store_true",
                    help="read-only public demo: visitors cannot change the source or upload")
    sp.set_defaults(fn=cmd_serve)

    rp = sub.add_parser("record", help="save the agent stream to a file")
    rp.add_argument("--agent", metavar="HOST[:PORT]", help="agent address (default: read stdin)")
    rp.add_argument("-o", "--output", required=True, help="output .ndjson file, or -")
    rp.add_argument("-d", "--duration", type=float, help="stop after N seconds")
    rp.set_defaults(fn=cmd_record)

    ap = sub.add_parser("analyze", help="analyze a recording")
    ap.add_argument("file", help="recording (.ndjson) or - for stdin")
    ap.add_argument("--budget-us", type=float, default=250)
    ap.add_argument("--window", type=float, help="only the last N seconds")
    ap.add_argument("-f", "--format", choices=("text", "md", "html", "json"), default="text")
    ap.add_argument("-o", "--output", help="write to file instead of stdout")
    ap.set_defaults(fn=cmd_analyze)

    cp = sub.add_parser("check", help="CI gate: exit 1 if timing requirements fail")
    cp.add_argument("file", help="recording (.ndjson) or - for stdin")
    cp.add_argument("--budget-us", type=float, default=250, help="latency budget per wake-up")
    cp.add_argument("--p99-us", type=float, help="maximum allowed 99th percentile")
    cp.add_argument("--max-over-rate", type=float, default=0.0,
                    help="allowed fraction of samples over budget (default 0)")
    cp.add_argument("--max-missed", type=int, default=0, help="allowed missed periods")
    cp.add_argument("--fail-on", choices=("critical", "warning", "info"), default="critical",
                    help="fail on findings of this severity or worse (default critical)")
    cp.add_argument("--window", type=float, help="only the last N seconds")
    cp.add_argument("--junit", metavar="FILE", help="write a JUnit XML report")
    cp.set_defaults(fn=cmd_check)

    mp = sub.add_parser("simulate", help="generate a simulated recording")
    mp.add_argument("scenario", choices=sorted(SCENARIOS))
    mp.add_argument("-o", "--output", default="-")
    mp.add_argument("-d", "--duration", type=float, default=60)
    mp.add_argument("--seed", type=int, default=7)
    mp.set_defaults(fn=cmd_simulate)
    return p


def _utf8_console() -> None:
    """Windows consoles default to a legacy code page that cannot print the report's
    symbols (µs, ✖); switch text streams to UTF-8 so analyze and check never crash."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: Optional[List[str]] = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
