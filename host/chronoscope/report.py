"""Text, Markdown, HTML and JUnit renderings of an analysis result."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import List
from xml.sax.saxutils import escape as xml_escape

from . import __version__
from .analysis import fmt_ns

SEV_LABEL = {"critical": "CRITICAL", "warning": "WARNING", "info": "INFO", "ok": "OK"}
SEV_ICON = {"critical": "✖", "warning": "▲", "info": "●", "ok": "✔"}


def _target(r: dict) -> str:
    m = r["meta"]
    t = f"{m['os']} {m['release']} {m['machine']}, {m['ncpu']} CPU(s)"
    if m.get("host"):
        t += f", host {m['host']}"
    if m.get("simulated"):
        t += f" — SIMULATED data (scenario: {m.get('scenario')})"
    return t


def to_text(r: dict) -> str:
    m, h, st = r["meta"], r["health"], r["latency"]["stats"]
    out: List[str] = []
    out.append(f"Chronoscope {__version__} — {h['verdict']} (health {h['score']}/100)")
    out.append(f"Target: {_target(r)}")
    out.append(f"Window: {m['window_s']:.1f} s, {m['snapshots']} snapshots, "
               f"{m['threads']} threads in {m['processes']} processes")
    if st["count"]:
        out.append(f"Latency: p50 {fmt_ns(st['p50'])}  p99 {fmt_ns(st['p99'])}  "
                   f"p99.9 {fmt_ns(st['p999'])}  max {fmt_ns(st['max'])}  "
                   f"jitter {fmt_ns(st['jitter'])}  over budget {st['over_budget']:,} "
                   f"({st['over_rate'] * 100:.3f}%)  missed periods {st['missed']:,}  "
                   f"[budget {fmt_ns(st['budget'])}, {st['count']:,} samples]")
    cpu = r["cpu"]
    if cpu["avg"]:
        out.append("CPU load: " + "  ".join(f"cpu{i} {v * 100:.0f}%"
                                             for i, v in enumerate(cpu["avg"])))
    out.append("")
    for f in r["findings"]:
        out.append(f"{SEV_ICON[f['severity']]} [{SEV_LABEL[f['severity']]}] {f['title']}")
        out.append(f"    {f['summary']}")
        for e in f["evidence"]:
            out.append(f"    · {e}")
        for a in f["advice"]:
            out.append(f"    → {a}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_markdown(r: dict) -> str:
    m, h, st = r["meta"], r["health"], r["latency"]["stats"]
    o: List[str] = []
    o.append("# Chronoscope timing report")
    o.append("")
    o.append(f"**{h['verdict']}** — health score **{h['score']}/100** "
             f"({h['critical']} critical, {h['warning']} warnings)")
    o.append("")
    o.append(f"- **Target:** {_target(r)}")
    o.append(f"- **Window:** {m['window_s']:.1f} s, {m['snapshots']} snapshots, "
             f"{m['threads']} threads in {m['processes']} processes")
    o.append(f"- **Generated:** {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} by Chronoscope "
             f"{__version__}")
    o.append("")
    if st["count"]:
        o.append("## Wake-up latency")
        o.append("")
        o.append("| p50 | p99 | p99.9 | max | jitter | over budget | missed periods | budget |")
        o.append("|---|---|---|---|---|---|---|---|")
        o.append(f"| {fmt_ns(st['p50'])} | {fmt_ns(st['p99'])} | {fmt_ns(st['p999'])} | "
                 f"{fmt_ns(st['max'])} | {fmt_ns(st['jitter'])} | {st['over_budget']:,} "
                 f"({st['over_rate'] * 100:.3f}%) | {st['missed']:,} | {fmt_ns(st['budget'])} |")
        o.append("")
    o.append("## Findings")
    o.append("")
    for f in r["findings"]:
        o.append(f"### {SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]}: {f['title']}")
        o.append("")
        o.append(f["summary"])
        o.append("")
        for e in f["evidence"]:
            o.append(f"- {e}")
        if f["advice"]:
            o.append("")
            o.append("**How to fix**")
            o.append("")
            for a in f["advice"]:
                o.append(f"1. {a}")
        o.append("")
    o.append("## Busiest threads")
    o.append("")
    o.append("| Thread | Priority (base → max) | Policy | CPU | Last state |")
    o.append("|---|---|---|---|---|")
    rows = sorted((t for t in r["threads"] if not t["idle"]), key=lambda t: -t["cpu_pct"])[:15]
    for t in rows:
        name = f"{t['proc']} › {t['name'] or 'tid ' + str(t['tid'])}"
        o.append(f"| {name} | {t['rprio']} → {t['max_prio']} | {t['policy']} | "
                 f"{t['cpu_pct'] * 100:.1f}% | {t['state']} |")
    o.append("")
    return "\n".join(o)


_CSS = """
:root{--bg:#0b0b0b;--panel:#191919;--ink:#efefef;--muted:#9c9c9c;--line:#303030;
--crit:#dc3c3d;--warn:#fbb315;--info:#338ced;--ok:#0aac23}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:920px;margin:0 auto;padding:40px 24px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 12px}
.muted{color:var(--muted)}.card{background:var(--panel);border:1px solid var(--line);
border-radius:12px;padding:16px 18px;margin:12px 0}
.sev{display:inline-block;font-size:12px;font-weight:600;letter-spacing:.04em;padding:2px 8px;
border-radius:999px;margin-right:8px}
.critical{background:rgba(220,60,61,.18);color:#ff8a8a}.warning{background:rgba(251,179,21,.16);
color:#fbb315}.info{background:rgba(51,140,237,.16);color:#7fb6f5}.ok{background:rgba(10,172,35,.16);
color:#53c556}table{border-collapse:collapse;width:100%;font-size:14px}
td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.kpi b{display:block;font-size:22px}footer{margin-top:40px;font-size:13px}
"""


def to_html(r: dict) -> str:
    m, h, st = r["meta"], r["health"], r["latency"]["stats"]
    e = html.escape
    parts = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>Chronoscope report</title><style>{_CSS}</style></head><body><main>",
             f"<h1>Chronoscope timing report</h1>",
             f"<p class='muted'>{e(_target(r))}<br>Window {m['window_s']:.1f} s · "
             f"{m['snapshots']} snapshots · {m['threads']} threads · generated "
             f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}</p>",
             f"<div class='card'><span class='sev {'critical' if h['critical'] else 'warning' if h['warning'] else 'ok'}'>"
             f"{h['score']}/100</span><b>{e(h['verdict'])}</b></div>"]
    if st["count"]:
        parts.append("<h2>Wake-up latency</h2><div class='kpis'>")
        for label, v in (("p99", fmt_ns(st["p99"])), ("max", fmt_ns(st["max"])),
                         ("jitter", fmt_ns(st["jitter"])),
                         ("over budget", f"{st['over_budget']:,}")):
            parts.append(f"<div class='card kpi'><span class='muted'>{label}</span><b>{e(v)}</b></div>")
        parts.append("</div>")
        parts.append(_hist_svg(r["latency"]["histogram"], st["budget"]))
    parts.append("<h2>Findings</h2>")
    for f in r["findings"]:
        parts.append(f"<div class='card'><span class='sev {f['severity']}'>"
                     f"{SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]}</span>"
                     f"<b>{e(f['title'])}</b><p>{e(f['summary'])}</p>")
        if f["evidence"]:
            parts.append("<ul>" + "".join(f"<li class='muted'>{e(x)}</li>" for x in f["evidence"]) + "</ul>")
        if f["advice"]:
            parts.append("<p><b>How to fix</b></p><ol>" +
                         "".join(f"<li>{e(x)}</li>" for x in f["advice"]) + "</ol>")
        parts.append("</div>")
    parts.append("<h2>Busiest threads</h2><table><tr><th>Thread</th><th>Priority</th>"
                 "<th>Policy</th><th>CPU</th><th>State</th></tr>")
    rows = sorted((t for t in r["threads"] if not t["idle"]), key=lambda t: -t["cpu_pct"])[:15]
    for t in rows:
        name = f"{t['proc']} › {t['name'] or 'tid ' + str(t['tid'])}"
        parts.append(f"<tr><td>{e(name)}</td><td>{t['rprio']} → {t['max_prio']}</td>"
                     f"<td>{e(t['policy'])}</td><td>{t['cpu_pct'] * 100:.1f}%</td>"
                     f"<td>{e(t['state'])}</td></tr>")
    parts.append("</table><footer class='muted'>Chronoscope " + __version__ +
                 " · real-time scheduling insight for QNX OS 8.0</footer></main></body></html>")
    return "".join(parts)


def _hist_svg(hist: list, budget_ns: int) -> str:
    w, hgt, pad = 860, 180, 28
    n = len(hist)
    mx = max((b["count"] for b in hist), default=0) or 1
    bw = (w - 2 * pad) / n
    out = [f"<svg viewBox='0 0 {w} {hgt + 40}' width='100%' role='img' "
           f"aria-label='Latency histogram'>"]
    for i, b in enumerate(hist):
        if not b["count"]:
            continue
        import math
        bh = max(2.0, (math.log10(b["count"] + 1) / math.log10(mx + 1)) * hgt)
        x = pad + i * bw
        over = b["lo_us"] * 1000 >= budget_ns
        color = "#dc3c3d" if over else "#338ced"
        out.append(f"<rect x='{x + 1:.1f}' y='{hgt - bh:.1f}' width='{bw - 2:.1f}' "
                   f"height='{bh:.1f}' rx='3' fill='{color}'><title>{b['lo_us']}–"
                   f"{b['hi_us'] or '∞'} µs: {b['count']:,}</title></rect>")
    for i, b in enumerate(hist):
        if i % 2 == 0:
            lbl = f"{b['lo_us'] / 1000:g}ms" if b["lo_us"] >= 1000 else f"{b['lo_us']}µs"
            out.append(f"<text x='{pad + i * bw:.1f}' y='{hgt + 18}' fill='#9c9c9c' "
                       f"font-size='11'>{lbl}</text>")
    out.append("</svg><p class='muted'>Samples per latency bucket (log count scale); "
               "red buckets are at or above the budget.</p>")
    return "".join(out)


def to_junit(r: dict, failures: List[str]) -> str:
    cases = []
    for f in r["findings"]:
        name = xml_escape(f"{f['id']}: {f['title']}")
        if f["title"] in failures or f["id"] in failures:
            msg = xml_escape(f["summary"])
            cases.append(f'<testcase classname="chronoscope" name="{name}">'
                         f'<failure message="{msg}">{xml_escape(json.dumps(f, ensure_ascii=False))}'
                         f'</failure></testcase>')
        else:
            cases.append(f'<testcase classname="chronoscope" name="{name}"/>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<testsuite name="chronoscope-timing" tests="{len(cases)}" '
            f'failures="{len(failures)}">' + "".join(cases) + "</testsuite>\n")
