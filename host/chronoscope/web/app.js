/* Chronoscope web app.
 *
 * Plain JavaScript, no build step and no third-party code. Polls /api/state
 * (the analysis of the current session) and draws everything on canvas.
 * Every string that came from the target (process and thread names) is
 * inserted as text, never as HTML.
 */
(() => {
  "use strict";

  // ------------------------------------------------------------ state
  const S = {
    info: null,
    data: null,
    lastKey: "",
    window: Number(localStorage.getItem("cs.window") || 120),
    budget: Number(localStorage.getItem("cs.budget") || 250),
    paused: false,
    showAll: false,
    highlight: null,          // {threads: Set(labels), t0, t1, title}
    selected: null,           // thread key
    sortKey: "cpu_pct",
    sortDir: -1,
    filter: "",
    timer: null,
    categories: {},
  };

  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;

  const CAT_ORDER = ["run", "ready", "lock", "ipc", "wait"];
  const CAT_LABEL = {
    run: "Running", ready: "Ready (waiting for a CPU)", lock: "Blocked on a lock",
    ipc: "Waiting on a message reply", wait: "Sleeping or idle",
  };
  const FLAG_LABEL = {
    "priority-inversion": "Priority inversion",
    "ipc-inversion": "Message-passing stall",
    "priority-boost": "Boosted",
    "starvation": "Starved",
    "cpu-hog": "CPU hog",
    "latency-budget": "Latency culprit",
    "missed-deadlines": "Latency culprit",
  };
  const SEV_LABEL = { critical: "Critical", warning: "Warning", info: "Info", ok: "OK" };
  const ICONS = {
    critical: '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1a7 7 0 1 1 0 14A7 7 0 0 1 8 1Zm-.8 3.5v5h1.6v-5H7.2Zm0 6.2v1.6h1.6v-1.6H7.2Z"/></svg>',
    warning: '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1.2 15.2 14H.8L8 1.2Zm-.8 4.4v4.3h1.6V5.6H7.2Zm0 5.5v1.6h1.6v-1.6H7.2Z"/></svg>',
    info: '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1a7 7 0 1 1 0 14A7 7 0 0 1 8 1Zm-.8 3v1.6h1.6V4H7.2Zm0 2.8V12h1.6V6.8H7.2Z"/></svg>',
    ok: '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1a7 7 0 1 1 0 14A7 7 0 0 1 8 1Zm3.1 4.2L7 9.3 4.9 7.2 3.8 8.3 7 11.5l5.2-5.2-1.1-1.1Z"/></svg>',
  };

  // ------------------------------------------------------------ helpers
  const css = (name) => getComputedStyle(root).getPropertyValue(name).trim();
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  function fmtNs(ns) {
    if (ns == null || !isFinite(ns)) return "–";
    if (ns < 1e3) return `${Math.round(ns)} ns`;
    if (ns < 1e6) return `${(ns / 1e3).toFixed(ns < 1e4 ? 1 : 0)} µs`;
    if (ns < 1e9) return `${(ns / 1e6).toFixed(ns < 1e7 ? 2 : 1)} ms`;
    return `${(ns / 1e9).toFixed(2)} s`;
  }
  function fmtNsParts(ns) {
    const s = fmtNs(ns); const i = s.lastIndexOf(" ");
    return i < 0 ? [s, ""] : [s.slice(0, i), s.slice(i + 1)];
  }
  const fmtInt = (n) => (n == null ? "–" : Number(n).toLocaleString("en-US"));
  const pct = (x, d = 0) => `${(x * 100).toFixed(d)}%`;
  function fmtT(t, span) {
    if (span > 150) { const m = Math.floor(t / 60), s = Math.floor(t % 60); return `${m}:${String(s).padStart(2, "0")}`; }
    return `${Number(t.toFixed(t % 1 ? 1 : 0))} s`;
  }
  // Inline code highlighting for advice text (already escaped input).
  function richText(s) {
    let h = esc(s);
    h = h.replace(/`([^`]+)`/g, "<code>$1</code>");
    h = h.replace(/(?<![\w>])((?:PTHREAD|SCHED|_NTO|TIMER|PROCMGR|CLOCK)_[A-Z0-9_]+)/g, "<code>$1</code>");
    h = h.replace(/(?<![\w>])([A-Za-z_][A-Za-z0-9_]*\((?:[^()<]|\.\.\.)*\))/g, "<code>$1</code>");
    return h;
  }
  function niceStep(span, target) {
    const raw = span / Math.max(1, target);
    const p = Math.pow(10, Math.floor(Math.log10(raw)));
    for (const m of [1, 2, 5, 10]) if (raw <= m * p) return m * p;
    return 10 * p;
  }
  const catOf = (state) => S.categories[state] || "wait";
  const catColor = (cat) => css(`--c-${cat}`);

  // Canvas with device-pixel-ratio scaling.
  function canvasFor(container, height) {
    const cv = container.querySelector("canvas");
    const w = Math.max(200, container.clientWidth);
    // The height attribute is the chart's CSS height. Setting cv.height below rewrites
    // that attribute in device pixels, so remember the original once; otherwise the chart
    // grows by devicePixelRatio on every render on HiDPI screens.
    if (!cv.dataset.h) cv.dataset.h = cv.getAttribute("height") || "240";
    const h = height || Number(cv.dataset.h) || 240;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    cv.style.height = `${h}px`;
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = `11px ${css("--font")}`;
    return { cv, ctx, w, h };
  }

  // ------------------------------------------------------------ tooltip
  const tip = $("tip");
  function showTip(x, y, html) {
    tip.innerHTML = html; tip.style.display = "block";
    const r = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + r.width > window.innerWidth - 8) left = x - r.width - 14;
    if (top + r.height > window.innerHeight - 8) top = y - r.height - 14;
    tip.style.left = `${Math.max(8, left)}px`; tip.style.top = `${Math.max(8, top)}px`;
  }
  const hideTip = () => { tip.style.display = "none"; };
  const tipRow = (label, value, color) =>
    `<div class="r"><span>${color ? `<i style="background:${color}"></i>` : ""}${esc(label)}</span><b class="num">${esc(value)}</b></div>`;

  // ------------------------------------------------------------ data
  function stateUrl() {
    const p = new URLSearchParams();
    if (S.window > 0) p.set("window", S.window);
    p.set("budget_us", S.budget);
    return `/api/state?${p}`;
  }
  function reportUrl(fmt) {
    const p = new URLSearchParams({ format: fmt, budget_us: S.budget });
    if (S.window > 0) p.set("window", S.window);
    return `/api/report?${p}`;
  }

  async function poll() {
    clearTimeout(S.timer);
    if (S.paused) return;
    let delay = 1000;
    try {
      const res = await fetch(stateUrl(), { cache: "no-store" });
      if (!res.ok) throw new Error(`server answered ${res.status}`);
      const d = await res.json();
      const key = `${d.meta && d.meta.version}|${S.window}|${S.budget}|${JSON.stringify(d.source)}`;
      if (key !== S.lastKey) { S.lastKey = key; S.data = d; render(); }
      const st = d.source && d.source.status;
      if (st && st !== "live" && st !== "connecting" && st !== "replaying") delay = 3000;
    } catch (e) {
      setSource({ status: "error", label: "Chronoscope server not reachable", message: String(e.message || e) });
      delay = 3000;
    }
    S.timer = setTimeout(poll, delay);
  }

  // ------------------------------------------------------------ render
  function render() {
    const d = S.data;
    if (!d) return;
    setSource(d.source || {});
    const has = d.meta && (d.meta.snapshots > 0 || (d.latency && d.latency.stats && d.latency.stats.count > 0));
    $("simBadge").classList.toggle("hidden", !(d.meta && d.meta.simulated));
    renderHealth(d, has);
    renderKpis(d, has);
    renderLatency();
    renderHistogram();
    renderCpu();
    renderFindings(d, has);
    renderTimeline();
    renderThreads();
    updateExports();
  }

  function setSource(src) {
    const dot = $("sourceDot");
    dot.className = "dot " + ({ live: "live", replaying: "live", connecting: "wait", error: "error" }[src.status] || "");
    $("sourceLabel").textContent = src.label || "No source";
    const pill = $("sourcePill");
    pill.title = `${src.label || ""}${src.status ? ` · ${src.status}` : ""}${src.message ? ` · ${src.message}` : ""}`;
    const b = $("banner");
    if (src.status === "error" || (src.status === "connecting" && src.message)) {
      b.className = "banner" + (src.status === "error" ? " error" : "");
      b.innerHTML = ICONS.warning;
      b.append(el("span", null, src.status === "connecting"
        ? `Waiting for the agent: ${src.message}. Chronoscope keeps retrying.`
        : `${src.label}: ${src.message || "error"}`));
    } else if (S.data && S.data.meta && S.data.meta.parse_errors > 0) {
      b.className = "banner"; b.innerHTML = ICONS.warning;
      b.append(el("span", null, `${S.data.meta.parse_errors} lines in this recording could not be read and were skipped.`));
    } else {
      b.className = "banner hidden";
    }
  }

  function renderHealth(d, has) {
    const h = d.health || {};
    const sev = !has ? "none" : h.critical > 0 ? "critical" : h.warning > 0 ? "warning" : "ok";
    const color = { critical: css("--critical"), warning: css("--warning"), ok: css("--good"), none: css("--axis") }[sev];
    const ring = $("ringValue");
    const C = 2 * Math.PI * 50;
    ring.style.stroke = color;
    ring.style.strokeDashoffset = has ? String(C * (1 - (h.score || 0) / 100)) : String(C);
    $("score").textContent = has ? h.score : "–";
    const v = $("verdict");
    v.innerHTML = "";
    if (has) { v.insertAdjacentHTML("beforeend", ICONS[sev]); v.firstChild.style.color = color; }
    v.append(el("span", null, has ? h.verdict : "Waiting for data…"));
    const counts = $("counts"); counts.innerHTML = "";
    if (has) {
      if (h.critical) counts.append(sevBadge("critical", `${h.critical} critical`));
      if (h.warning) counts.append(sevBadge("warning", `${h.warning} warning${h.warning > 1 ? "s" : ""}`));
      if (!h.critical && !h.warning) counts.append(sevBadge("ok", "No problems"));
    }
    const m = d.meta || {};
    const t = $("target"); t.innerHTML = "";
    const line = (k, v) => { const r = el("div"); r.append(el("span", null, k), el("span", null, v)); t.append(r); };
    if (has && m.os) line("Target", `${m.os} ${m.release || ""} · ${m.machine || ""} · ${m.ncpu || "?"} CPU${m.ncpu === 1 ? "" : "s"} · host ${m.host || "?"}`);
    const L = d.latency || {};
    if (L.enabled) line("Probe", `priority ${L.probe_priority}, every ${fmtNs(L.period_ns)}`);
    else if (has) line("Probe", "off (thread sampling only)");
    if (has) line("Window", `${(m.window_s || 0).toFixed(1)} s of ${(m.duration_s || 0).toFixed(1)} s · ${fmtInt(m.snapshots)} snapshots every ${fmtNs(m.interval_ns)}`);
    if (has && d.cpu && d.cpu.agent_cost_ns) line("Overhead", `${fmtNs(d.cpu.agent_cost_ns)} of agent CPU per snapshot`);
    $("windowNote").textContent = m.ended ? "recording complete" : "";
  }

  function sevBadge(sev, text) {
    const s = el("span", `sev ${sev}`);
    s.innerHTML = ICONS[sev]; s.append(el("span", null, text));
    return s;
  }

  function renderKpis(d, has) {
    const k = $("kpis"); k.innerHTML = "";
    const L = d.latency || {}; const st = L.stats || {};
    const budget = S.budget * 1000;
    const tile = (label, valueNs, detail, status, raw) => {
      const t = el("div", "kpi" + (status === "bad" ? " bad" : status === "warn" ? " warn" : ""));
      const kk = el("div", "k");
      if (status === "bad" || status === "warn") kk.insertAdjacentHTML("beforeend", ICONS[status === "bad" ? "critical" : "warning"].replace("<svg", '<svg class="status"'));
      kk.append(el("span", null, label));
      const v = el("div", "v");
      if (raw != null) v.append(document.createTextNode(raw));
      else { const [a, b] = fmtNsParts(valueNs); v.append(document.createTextNode(a)); v.append(el("small", null, b)); }
      t.append(kk, v, el("div", "d", detail));
      if (status === "bad" || status === "warn") t.title = status === "bad" ? "Over the latency budget" : "Close to the latency budget";
      k.append(t);
    };
    const lat = has && L.enabled && st.count > 0;
    const lvl = (ns) => (ns > budget ? "bad" : ns > budget / 2 ? "warn" : "");
    tile("99th percentile wake-up", st.p99, lat ? `median ${fmtNs(st.p50)} · budget ${fmtNs(budget)}` : "probe off", lat ? lvl(st.p99) : "", lat ? null : "–");
    tile("Worst wake-up", st.max, lat ? `99.9th percentile ${fmtNs(st.p999)}` : "probe off", lat ? lvl(st.max) : "", lat ? null : "–");
    tile("Over budget", null, lat ? `${pct(st.over_rate || 0, 3)} of ${fmtInt(st.count)} wake-ups` : "probe off",
      lat && st.over_budget > 0 ? "bad" : "", lat ? fmtInt(st.over_budget) : "–");
    tile("Missed periods", null, lat ? "deadlines skipped entirely" : "probe off",
      lat && st.missed > 0 ? "bad" : "", lat ? fmtInt(st.missed) : "–");
    tile("Jitter", st.jitter, lat ? "standard deviation of wake-ups" : "probe off", "", lat ? null : "–");
    const cpu = d.cpu || {};
    let busiest = -1, bv = 0;
    (cpu.avg || []).forEach((v, i) => { if (v > bv) { bv = v; busiest = i; } });
    tile("CPU load", null, busiest >= 0 ? `busiest: CPU ${busiest} at ${pct(bv)}` : "–",
      has && bv >= 0.9 ? "warn" : "", has ? pct(cpu.overall || 0) : "–");
    const th = d.threads || [];
    const alive = th.filter((r) => !r.idle);
    tile("Threads", null, has ? `in ${fmtInt((d.meta || {}).processes)} processes` : "–", "", has ? fmtInt(alive.length) : "–");
    const boosted = alive.filter((r) => r.boosted > 0).length;
    tile("Boosted threads", null, boosted ? "ran above their own priority (inheritance)" : "no priority inheritance seen", "", has ? fmtInt(boosted) : "–");
    $("kpiNote").textContent = lat ? `${fmtInt(st.count)} wake-ups measured` : "";
  }

  // ------------------------------------------------------------ latency chart
  let latGeom = null;
  function renderLatency() {
    const box = $("latChart");
    const { ctx, w, h } = canvasFor(box);
    const d = S.data; const L = (d && d.latency) || {};
    const series = L.series || [];
    const budget = S.budget * 1000;
    const leg = $("latLegend");
    leg.innerHTML = `<span><i style="background:${css("--s3")}"></i>Median</span><span><i style="background:${css("--s1")}"></i>99th percentile</span><span><i style="background:${css("--s2")}"></i>Worst</span><span><i class="dash"></i>Budget</span><span><i class="sq" style="background:${css("--critical")};border-radius:50%"></i>Over budget</span>`;
    simNote(box);
    latGeom = null;
    if (!L.enabled || series.length < 2) {
      drawEmpty(ctx, w, h, L.enabled === false ? "The latency probe is off on this target (agent started with --no-probe)." : "Waiting for latency samples…");
      return;
    }
    const pad = { l: 58, r: 14, t: 12, b: 26 };
    const t0 = series[0][0], t1 = series[series.length - 1][0];
    let vmax = budget;
    for (const s of series) vmax = Math.max(vmax, s[3]);
    const lo = 1e3, hi = Math.pow(10, Math.ceil(Math.log10(vmax * 1.6)));
    const X = (t) => pad.l + ((t - t0) / Math.max(1e-9, t1 - t0)) * (w - pad.l - pad.r);
    const Y = (v) => { const lv = Math.log10(Math.max(lo, v)); return pad.t + (1 - (lv - 3) / (Math.log10(hi) - 3)) * (h - pad.t - pad.b); };
    // grid + y labels
    ctx.strokeStyle = css("--grid"); ctx.fillStyle = css("--ink-3"); ctx.lineWidth = 1; ctx.textAlign = "right"; ctx.textBaseline = "middle";
    for (let v = lo; v <= hi; v *= 10) {
      const y = Math.round(Y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
      ctx.fillText(fmtNs(v).replace(".0 ", " "), pad.l - 8, y);
    }
    xAxis(ctx, X, t0, t1, h - pad.b, w, pad);
    // budget line
    const by = Y(budget);
    ctx.save(); ctx.setLineDash([5, 4]); ctx.strokeStyle = css("--ink-2"); ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(pad.l, by); ctx.lineTo(w - pad.r, by); ctx.stroke(); ctx.restore();
    ctx.fillStyle = css("--ink-2"); ctx.textAlign = "left"; ctx.textBaseline = "bottom";
    ctx.fillText(`budget ${fmtNs(budget)}`, pad.l + 6, by - 3);
    const line = (idx, color, width) => {
      ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineJoin = "round"; ctx.beginPath();
      let prev = null;
      for (const s of series) {
        const x = X(s[0]), y = Y(s[idx]);
        if (prev != null && s[0] - prev > 1.5 * (S.data.meta.interval_ns / 1e9) + 0.6) ctx.moveTo(x, y); else if (prev == null) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        prev = s[0];
      }
      ctx.stroke();
    };
    line(3, css("--s2"), 1.25);
    line(2, css("--s1"), 2);
    line(1, css("--s3"), 2);
    // over-budget markers
    ctx.fillStyle = css("--critical"); ctx.strokeStyle = css("--surface"); ctx.lineWidth = 2;
    for (const s of series) if (s[4] > 0) { ctx.beginPath(); ctx.arc(X(s[0]), Y(s[3]), 3.5, 0, 7); ctx.stroke(); ctx.fill(); }
    latGeom = { X, Y, series, pad, w, h, t0, t1 };
  }

  function xAxis(ctx, X, t0, t1, y, w, pad) {
    const span = t1 - t0;
    const step = niceStep(span, Math.max(3, Math.floor((w - pad.l - pad.r) / 90)));
    ctx.fillStyle = css("--ink-3"); ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.strokeStyle = css("--axis"); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(pad.l, Math.round(y) + 0.5); ctx.lineTo(w - pad.r, Math.round(y) + 0.5); ctx.stroke();
    for (let t = Math.ceil(t0 / step) * step; t <= t1 + 1e-9; t += step) {
      const x = X(t);
      ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, y); ctx.lineTo(Math.round(x) + 0.5, y + 4); ctx.stroke();
      ctx.fillText(fmtT(t, t1), x, y + 6);
    }
  }

  function drawEmpty(ctx, w, h, text) {
    ctx.fillStyle = css("--ink-3"); ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.font = `13px ${css("--font")}`; ctx.fillText(text, w / 2, h / 2);
  }

  function simNote(box) {
    let n = box.querySelector(".sim-note");
    const sim = S.data && S.data.meta && S.data.meta.simulated;
    if (sim && !n) { n = el("div", "sim-note", "SIMULATED DATA"); box.append(n); }
    if (!sim && n) n.remove();
  }

  $("latChart").addEventListener("mousemove", (e) => {
    if (!latGeom) return;
    const r = e.currentTarget.getBoundingClientRect(); const x = e.clientX - r.left;
    const { series, X } = latGeom;
    let best = null, bd = 1e9;
    for (const s of series) { const dd = Math.abs(X(s[0]) - x); if (dd < bd) { bd = dd; best = s; } }
    if (!best || bd > 30) return hideTip();
    drawCrosshair($("latChart"), X(best[0]), latGeom);
    showTip(e.clientX, e.clientY,
      `<div class="t">At ${esc(fmtT(best[0], latGeom.t1))}</div>` +
      tipRow("Median", fmtNs(best[1]), css("--s3")) + tipRow("99th percentile", fmtNs(best[2]), css("--s1")) +
      tipRow("Worst", fmtNs(best[3]), css("--s2")) + tipRow("Over budget", fmtInt(best[4]), best[4] ? css("--critical") : null));
  });
  $("latChart").addEventListener("mouseleave", () => { hideTip(); renderLatency(); });

  function drawCrosshair(box, x, g) {
    renderLatency();
    const cv = box.querySelector("canvas"); const ctx = cv.getContext("2d");
    ctx.strokeStyle = css("--ink-3"); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, g.pad.t); ctx.lineTo(Math.round(x) + 0.5, g.h - g.pad.b); ctx.stroke();
  }

  // ------------------------------------------------------------ histogram
  let histGeom = null;
  function renderHistogram() {
    const box = $("histChart");
    const { ctx, w, h } = canvasFor(box);
    const L = (S.data && S.data.latency) || {};
    let hist = L.histogram || [];
    const budgetUs = S.budget;
    $("histLegend").innerHTML = `<span><i class="sq" style="background:${css("--s1")}"></i>Within budget</span><span><i class="sq" style="background:${css("--critical")}"></i>Over budget</span>`;
    simNote(box);
    histGeom = null;
    if (!L.enabled || !hist.some((b) => b.count > 0)) { drawEmpty(ctx, w, h, "No latency samples yet"); return; }
    let first = hist.findIndex((b) => b.count > 0), last = hist.length - 1 - [...hist].reverse().findIndex((b) => b.count > 0);
    const bIdx = hist.findIndex((b) => b.hi_us > budgetUs);
    if (bIdx >= 0) last = Math.max(last, Math.min(hist.length - 1, bIdx + 1));
    first = Math.max(0, first - 1); last = Math.min(hist.length - 1, last + 1);
    hist = hist.slice(first, last + 1);
    const pad = { l: 44, r: 10, t: 12, b: 30 };
    const maxC = Math.max(...hist.map((b) => b.count));
    const top = Math.pow(10, Math.ceil(Math.log10(maxC + 1)));
    const Y = (c) => pad.t + (1 - Math.log10(c + 1) / Math.log10(top + 1)) * (h - pad.t - pad.b);
    const bw = (w - pad.l - pad.r) / hist.length;
    ctx.strokeStyle = css("--grid"); ctx.fillStyle = css("--ink-3"); ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.lineWidth = 1;
    for (let c = 1; c <= top; c *= 10) {
      const y = Math.round(Y(c)) + 0.5;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
      ctx.fillText(c >= 1e6 ? `${c / 1e6}M` : c >= 1e3 ? `${c / 1e3}k` : String(c), pad.l - 6, y);
    }
    const base = h - pad.b;
    hist.forEach((b, i) => {
      const x = pad.l + i * bw + 1, bwid = Math.max(2, bw - 2);
      if (b.count > 0) {
        const y = Y(b.count);
        ctx.fillStyle = b.lo_us >= budgetUs ? css("--critical") : css("--s1");
        roundTop(ctx, x, y, bwid, base - y, Math.min(4, bwid / 2));
      }
      ctx.fillStyle = css("--ink-3"); ctx.textAlign = "center"; ctx.textBaseline = "top";
      if (bw > 26 || i % 2 === 0) ctx.fillText(usLabel(b.lo_us), x + bwid / 2 - bw / 2 + 1, base + 6);
    });
    // budget marker
    const bi = hist.findIndex((b) => b.hi_us > budgetUs);
    if (bi >= 0) {
      const b = hist[bi];
      const frac = (budgetUs - b.lo_us) / Math.max(1e-9, b.hi_us - b.lo_us);
      const x = pad.l + (bi + frac) * bw;
      ctx.save(); ctx.setLineDash([5, 4]); ctx.strokeStyle = css("--ink-2"); ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, base); ctx.stroke(); ctx.restore();
    }
    ctx.strokeStyle = css("--axis"); ctx.beginPath(); ctx.moveTo(pad.l, base + 0.5); ctx.lineTo(w - pad.r, base + 0.5); ctx.stroke();
    histGeom = { hist, pad, bw };
  }
  function usLabel(us) { return us >= 1e6 ? `${us / 1e6}s` : us >= 1000 ? `${us / 1000}ms` : `${us}µs`; }
  function roundTop(ctx, x, y, w, h, r) {
    if (h <= 0) return;
    r = Math.min(r, h);
    ctx.beginPath(); ctx.moveTo(x, y + h); ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r); ctx.lineTo(x + w, y + h); ctx.closePath(); ctx.fill();
  }
  $("histChart").addEventListener("mousemove", (e) => {
    if (!histGeom) return;
    const r = e.currentTarget.getBoundingClientRect(); const i = Math.floor((e.clientX - r.left - histGeom.pad.l) / histGeom.bw);
    const b = histGeom.hist[i];
    if (!b) return hideTip();
    const total = (S.data.latency.stats.count || 1);
    showTip(e.clientX, e.clientY, `<div class="t">${esc(usLabel(b.lo_us))} to ${esc(usLabel(b.hi_us))}</div>` +
      tipRow("Wake-ups", fmtInt(b.count), b.lo_us >= S.budget ? css("--critical") : css("--s1")) + tipRow("Share", pct(b.count / total, 3)));
  });
  $("histChart").addEventListener("mouseleave", hideTip);

  // ------------------------------------------------------------ CPU chart
  let cpuGeom = null;
  function renderCpu() {
    const box = $("cpuChart");
    const { ctx, w, h } = canvasFor(box);
    const cpu = (S.data && S.data.cpu) || {};
    const series = cpu.series || [];
    const n = cpu.ncpu || 0;
    const many = n > 8;
    const colors = ["--s1", "--s2", "--s3", "--s4", "--s5", "--s6", "--s7", "--s8"].map(css);
    $("cpuSub").textContent = n ? `${n} CPU${n > 1 ? "s" : ""}${many ? ", average shown" : ""}` : "";
    $("cpuLegend").innerHTML = many ? `<span><i style="background:${colors[0]}"></i>Average</span>`
      : Array.from({ length: n }, (_, i) => `<span><i style="background:${colors[i]}"></i>CPU ${i}</span>`).join("");
    simNote(box);
    cpuGeom = null;
    if (series.length < 2) { drawEmpty(ctx, w, h, "Waiting for CPU samples…"); return; }
    const pad = { l: 44, r: 12, t: 12, b: 26 };
    const t0 = series[0][0], t1 = series[series.length - 1][0];
    const X = (t) => pad.l + ((t - t0) / Math.max(1e-9, t1 - t0)) * (w - pad.l - pad.r);
    const Y = (v) => pad.t + (1 - v) * (h - pad.t - pad.b);
    ctx.strokeStyle = css("--grid"); ctx.fillStyle = css("--ink-3"); ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.lineWidth = 1;
    for (let v = 0; v <= 1.0001; v += 0.25) {
      const y = Math.round(Y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
      ctx.fillText(`${v * 100}%`, pad.l - 6, y);
    }
    xAxis(ctx, X, t0, t1, h - pad.b, w, pad);
    const draw = (getter, color) => {
      ctx.strokeStyle = color; ctx.lineWidth = 1.75; ctx.lineJoin = "round"; ctx.beginPath();
      series.forEach((s, i) => { const x = X(s[0]), y = Y(Math.min(1, getter(s))); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.stroke();
    };
    if (many) draw((s) => s.slice(1).reduce((a, b) => a + b, 0) / n, colors[0]);
    else for (let c = n - 1; c >= 0; c--) draw((s) => s[1 + c], colors[c]);
    cpuGeom = { X, series, n, many, colors, t1 };
  }
  $("cpuChart").addEventListener("mousemove", (e) => {
    if (!cpuGeom) return;
    const r = e.currentTarget.getBoundingClientRect(); const x = e.clientX - r.left;
    let best = null, bd = 1e9;
    for (const s of cpuGeom.series) { const dd = Math.abs(cpuGeom.X(s[0]) - x); if (dd < bd) { bd = dd; best = s; } }
    if (!best || bd > 30) return hideTip();
    let html = `<div class="t">At ${esc(fmtT(best[0], cpuGeom.t1))}</div>`;
    if (cpuGeom.many) html += tipRow("Average", pct(best.slice(1).reduce((a, b) => a + b, 0) / cpuGeom.n));
    else for (let c = 0; c < cpuGeom.n; c++) html += tipRow(`CPU ${c}`, pct(best[1 + c]), cpuGeom.colors[c]);
    showTip(e.clientX, e.clientY, html);
  });
  $("cpuChart").addEventListener("mouseleave", hideTip);

  // ------------------------------------------------------------ findings
  function renderFindings(d, has) {
    const box = $("findings"); box.innerHTML = "";
    if (!has) { box.append(el("div", "empty", "Findings appear here a few seconds after data starts arriving.")); return; }
    for (const f of d.findings || []) {
      const c = el("article", `finding ${f.severity}`);
      const head = el("div", "finding-head");
      head.append(sevBadge(f.severity, SEV_LABEL[f.severity] || f.severity), el("h3", null, f.title));
      c.append(head);
      const p = el("p"); p.innerHTML = richText(f.summary); c.append(p);
      if (f.evidence && f.evidence.length) {
        const ul = el("ul"); for (const ev of f.evidence) { const li = el("li"); li.innerHTML = richText(ev); ul.append(li); } c.append(ul);
      }
      if (f.advice && f.advice.length) {
        const fix = el("div", "fix"); fix.append(el("b", null, f.severity === "ok" ? "Keep it that way" : "How to fix it"));
        const ul = el("ul"); for (const a of f.advice) { const li = el("li"); li.innerHTML = richText(a); ul.append(li); }
        fix.append(ul); c.append(fix);
      }
      if ((f.threads && f.threads.length) || f.t_start != null) {
        const chips = el("div", "chips");
        for (const t of f.threads || []) {
          const b = el("button", "chip", t); b.type = "button"; b.title = "Show this thread on the timeline";
          b.addEventListener("click", () => setHighlight({ threads: [t], t0: f.t_start, t1: f.t_end, title: f.title }));
          chips.append(b);
        }
        if (f.threads && f.threads.length) {
          const all = el("button", "link-btn", "Show on timeline →"); all.type = "button";
          all.addEventListener("click", () => setHighlight({ threads: f.threads, t0: f.t_start, t1: f.t_end, title: f.title }));
          chips.append(all);
        }
        c.append(chips);
      }
      box.append(c);
    }
  }

  function setHighlight(hl) {
    S.highlight = hl ? { threads: new Set(hl.threads || []), t0: hl.t0, t1: hl.t1, title: hl.title } : null;
    $("tlClear").classList.toggle("hidden", !S.highlight);
    renderTimeline();
    if (hl) $("hTl").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  $("tlClear").addEventListener("click", () => setHighlight(null));

  // ------------------------------------------------------------ timeline
  let tlGeom = null;
  const ROW = 22, LABEL_W = 236, AXIS_H = 24;
  function visibleLanes() {
    const tl = (S.data && S.data.timeline) || { lanes: [] };
    const hl = S.highlight ? S.highlight.threads : null;
    let lanes = tl.lanes.slice();
    if (!S.showAll) lanes = lanes.filter((l) => (l.flags && l.flags.length) || (hl && hl.has(l.label)) ||
      l.segments.some((s) => catOf(s[2]) !== "wait"));
    const flagged = (l) => (hl && hl.has(l.label) ? 0 : l.flags && l.flags.length ? 1 : 2);
    lanes.sort((a, b) => flagged(a) - flagged(b) || b.rprio - a.rprio || a.label.localeCompare(b.label));
    return { lanes, tl };
  }
  function renderTimeline() {
    const box = $("tlChart");
    const { lanes, tl } = visibleLanes();
    const h = Math.max(120, AXIS_H + lanes.length * ROW + 8);
    const { ctx, w } = canvasFor(box, h);
    $("tlLegend").innerHTML = CAT_ORDER.map((c) => `<span><i class="sq" style="background:${catColor(c)};${c === "wait" ? `outline:1px solid ${css("--axis")}` : ""}"></i>${esc(CAT_LABEL[c])}</span>`).join("") +
      `<span><i style="background:${css("--warning")};height:4px"></i>Boosted above its own priority</span>`;
    const total = (tl.lanes || []).length;
    $("tlSub").textContent = total ? `${lanes.length} of ${total} threads${S.showAll ? "" : " (hiding threads that only slept)"}` : "What every thread was doing, sampled from the kernel";
    tlGeom = null;
    if (!lanes.length || tl.t_end <= tl.t_start) { drawEmpty(ctx, w, h, "Waiting for thread snapshots…"); return; }
    const t0 = tl.t_start, t1 = tl.t_end;
    const pad = { l: LABEL_W, r: 12 };
    const X = (t) => pad.l + ((t - t0) / (t1 - t0)) * (w - pad.l - pad.r);
    // axis on top
    const span = t1 - t0;
    const step = niceStep(span, Math.max(3, Math.floor((w - pad.l - pad.r) / 90)));
    ctx.fillStyle = css("--ink-3"); ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.strokeStyle = css("--grid"); ctx.lineWidth = 1;
    for (let t = Math.ceil(t0 / step) * step; t <= t1 + 1e-9; t += step) {
      const x = Math.round(X(t)) + 0.5;
      ctx.fillText(fmtT(t, t1), x, AXIS_H / 2);
      ctx.beginPath(); ctx.moveTo(x, AXIS_H); ctx.lineTo(x, h); ctx.stroke();
    }
    const hl = S.highlight;
    if (hl && hl.t0 != null && hl.t1 != null) {
      const a = Math.max(pad.l, X(Math.max(t0, hl.t0))), b = Math.min(w - pad.r, X(Math.min(t1, hl.t1)));
      if (b > a) { ctx.fillStyle = css("--focus"); ctx.globalAlpha = 0.08; ctx.fillRect(a, AXIS_H, b - a, h - AXIS_H); ctx.globalAlpha = 1; }
    }
    const waitC = catColor("wait");
    lanes.forEach((lane, i) => {
      const y = AXIS_H + i * ROW;
      const isHl = hl && hl.threads.has(lane.label);
      const isSel = S.selected === lane.key;
      if (isHl || isSel) { ctx.fillStyle = css("--focus"); ctx.globalAlpha = isSel ? 0.16 : 0.1; ctx.fillRect(0, y, w, ROW); ctx.globalAlpha = 1; }
      // label
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.font = `${isHl ? 600 : 400} 12px ${css("--font")}`;
      ctx.fillStyle = css("--ink-3");
      const pr = `${lane.rprio}`;
      ctx.fillText(pr, 8, y + ROW / 2);
      ctx.fillStyle = css("--ink");
      ctx.fillText(clip(ctx, lane.label, pad.l - 46), 34, y + ROW / 2);
      if (lane.flags && lane.flags.length) { ctx.fillStyle = css("--critical"); ctx.beginPath(); ctx.arc(pad.l - 8, y + ROW / 2, 3.5, 0, 7); ctx.fill(); }
      // background (no data)
      ctx.fillStyle = css("--surface-2"); ctx.fillRect(pad.l, y + 4, w - pad.l - pad.r, ROW - 8);
      for (const s of lane.segments) {
        const xa = X(s[0]), xb = X(s[1]);
        const cat = catOf(s[2]);
        ctx.fillStyle = cat === "wait" ? waitC : catColor(cat);
        ctx.fillRect(xa, y + 4, Math.max(1, xb - xa - 0.5), ROW - 8);
        if (s[3] > s[4]) { ctx.fillStyle = css("--warning"); ctx.fillRect(xa, y + 2, Math.max(1, xb - xa - 0.5), 3); }
      }
      ctx.strokeStyle = css("--grid"); ctx.beginPath(); ctx.moveTo(0, y + ROW - 0.5); ctx.lineTo(w, y + ROW - 0.5); ctx.stroke();
    });
    ctx.font = `11px ${css("--font")}`;
    tlGeom = { lanes, X, t0, t1, pad, w };
  }
  function clip(ctx, text, max) {
    if (ctx.measureText(text).width <= max) return text;
    let s = text; while (s.length > 2 && ctx.measureText(s + "…").width > max) s = s.slice(0, -1);
    return s + "…";
  }
  function laneAt(e) {
    if (!tlGeom) return null;
    const r = $("tlChart").getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    const i = Math.floor((y - AXIS_H) / ROW);
    const lane = tlGeom.lanes[i];
    if (!lane || y < AXIS_H) return null;
    let seg = null;
    if (x >= tlGeom.pad.l) {
      const t = tlGeom.t0 + ((x - tlGeom.pad.l) / (tlGeom.w - tlGeom.pad.l - tlGeom.pad.r)) * (tlGeom.t1 - tlGeom.t0);
      seg = lane.segments.find((s) => t >= s[0] && t < s[1]) || null;
    }
    return { lane, seg };
  }
  $("tlChart").addEventListener("mousemove", (e) => {
    const hit = laneAt(e);
    if (!hit) return hideTip();
    const { lane, seg } = hit;
    let html = `<div class="t">${esc(lane.label)}</div>` + tipRow("Own priority", `${lane.rprio} ${lane.policy}`);
    if (seg) {
      const cat = catOf(seg[2]);
      html += tipRow("State", seg[2], catColor(cat)) + tipRow("From", `${fmtT(seg[0], tlGeom.t1)} to ${fmtT(seg[1], tlGeom.t1)}`);
      if (seg[3] !== seg[4]) html += tipRow("Running at", `priority ${seg[3]}${seg[3] > seg[4] ? " (boosted)" : ""}`, seg[3] > seg[4] ? css("--warning") : null);
    }
    if (lane.flags && lane.flags.length) html += tipRow("Involved in", lane.flags.map((f) => FLAG_LABEL[f] || f).join(", "), css("--critical"));
    showTip(e.clientX, e.clientY, html);
  });
  $("tlChart").addEventListener("mouseleave", hideTip);
  $("tlChart").addEventListener("click", (e) => {
    const hit = laneAt(e); if (!hit) return;
    selectThread(hit.lane.key, true);
  });
  $("tlFocus").addEventListener("click", () => { S.showAll = false; $("tlFocus").classList.add("on"); $("tlAll").classList.remove("on"); renderTimeline(); });
  $("tlAll").addEventListener("click", () => { S.showAll = true; $("tlAll").classList.add("on"); $("tlFocus").classList.remove("on"); renderTimeline(); });

  // ------------------------------------------------------------ thread table
  function rowsForTable() {
    const rows = ((S.data && S.data.threads) || []).filter((r) => !r.idle).map((r) => ({ ...r, label: `${r.proc} › ${r.name}` }));
    const q = S.filter.trim().toLowerCase();
    const out = q ? rows.filter((r) => r.label.toLowerCase().includes(q) || String(r.pid) === q) : rows;
    const k = S.sortKey, dir = S.sortDir;
    const val = (r) => (k === "mix" ? (r.states.run || 0) : k === "flags" ? (r.flags || []).length : r[k]);
    out.sort((a, b) => { const va = val(a), vb = val(b); return (va > vb ? 1 : va < vb ? -1 : 0) * dir || a.label.localeCompare(b.label); });
    return { out, total: rows.length };
  }
  function renderThreads() {
    const tb = $("thrTable").querySelector("tbody");
    const { out, total } = rowsForTable();
    $("thrSub").textContent = total ? `${out.length === total ? total : `${out.length} of ${total}`} threads` : "";
    tb.innerHTML = "";
    if (!out.length) { const tr = el("tr"); const td = el("td", "empty", total ? "No thread matches the filter" : "Waiting for thread snapshots…"); td.colSpan = 8; tr.append(td); tb.append(tr); return; }
    const frag = document.createDocumentFragment();
    for (const r of out) {
      const tr = el("tr"); tr.dataset.key = r.key; if (r.key === S.selected) tr.className = "sel";
      const name = el("td"); name.append(el("span", "muted", `${r.proc} › `), el("b", null, r.name)); name.title = `pid ${r.pid}, tid ${r.tid}`;
      const st = el("td"); const tag = el("span", "state-tag"); const i = el("i"); i.style.background = catColor(r.cat);
      if (r.cat === "wait") i.style.outline = `1px solid ${css("--axis")}`;
      tag.append(i, document.createTextNode(r.alive ? r.state : "exited")); st.append(tag);
      const pr = el("td", "r num");
      if (r.max_prio > r.rprio) { pr.append(document.createTextNode(`${r.rprio} `)); pr.append(el("span", "boost", `↑${r.max_prio}`)); pr.title = `Own priority ${r.rprio}, boosted up to ${r.max_prio}`; }
      else pr.textContent = r.rprio;
      const cpu = el("td", "r num", pct(r.cpu_pct || 0, 1));
      const last = el("td", "num", r.cpu >= 0 ? `CPU ${r.cpu}` : "–");
      const mix = el("td"); const bar = el("div", "mix");
      bar.title = CAT_ORDER.filter((c) => r.states[c]).map((c) => `${CAT_LABEL[c]} ${pct(r.states[c])}`).join(" · ");
      for (const c of CAT_ORDER) { if (c === "wait" || !r.states[c]) continue; const sp = el("span"); sp.style.width = `${r.states[c] * 100}%`; sp.style.background = catColor(c); bar.append(sp); }
      mix.append(bar);
      const notes = el("td");
      const labels = (r.flags || []).map((f) => FLAG_LABEL[f] || f);
      if (labels.length) notes.append(el("span", "flag", labels.join(", ")));
      else if (r.boosted > 0) notes.append(el("span", "boost", `Boosted ${pct(r.boosted)} of the time`));
      tr.append(name, st, pr, el("td", null, r.policy), cpu, last, mix, notes);
      tr.addEventListener("click", () => selectThread(r.key, false));
      frag.append(tr);
    }
    tb.append(frag);
  }
  function selectThread(key, scrollTable) {
    S.selected = S.selected === key ? null : key;
    renderThreads(); renderTimeline();
    if (scrollTable && S.selected) { const tr = $("thrTable").querySelector(`tr[data-key="${CSS.escape(key)}"]`); if (tr) tr.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  }
  $("thrTable").querySelector("thead").addEventListener("click", (e) => {
    const th = e.target.closest("th"); if (!th) return;
    const k = th.dataset.k;
    if (S.sortKey === k) S.sortDir *= -1; else { S.sortKey = k; S.sortDir = ["label", "state", "policy"].includes(k) ? 1 : -1; }
    for (const h of $("thrTable").querySelectorAll("th")) h.removeAttribute("aria-sort");
    th.setAttribute("aria-sort", S.sortDir > 0 ? "ascending" : "descending");
    renderThreads();
  });
  $("search").addEventListener("input", (e) => { S.filter = e.target.value; renderThreads(); });

  // ------------------------------------------------------------ exports
  function updateExports() {
    const m = (S.data && S.data.meta) || {};
    const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-");
    const base = `chronoscope-${(m.host || "target").replace(/[^\w.-]/g, "_")}-${stamp}`;
    const set = (id, href, name) => { const a = $(id); a.href = href; a.setAttribute("download", name); };
    set("expHtml", reportUrl("html"), `${base}.html`);
    set("expMd", reportUrl("md"), `${base}.md`);
    set("expJson", reportUrl("json"), `${base}.json`);
    set("expRec", "/api/recording", `${base}.ndjson`);
  }
  const menu = $("exportMenu");
  $("exportBtn").addEventListener("click", (e) => { e.stopPropagation(); const open = !menu.classList.contains("open"); menu.classList.toggle("open", open); $("exportBtn").setAttribute("aria-expanded", String(open)); });
  document.addEventListener("click", () => { menu.classList.remove("open"); $("exportBtn").setAttribute("aria-expanded", "false"); });

  // ------------------------------------------------------------ controls
  $("windowSel").value = String(S.window);
  if (!$("windowSel").value) { S.window = 120; $("windowSel").value = "120"; }
  $("budgetIn").value = String(S.budget);
  $("windowSel").addEventListener("change", (e) => { S.window = Number(e.target.value); localStorage.setItem("cs.window", S.window); refresh(); });
  $("budgetIn").addEventListener("change", (e) => {
    const v = Number(e.target.value);
    if (!(v >= 5 && v <= 1e6)) { e.target.value = S.budget; return; }
    S.budget = v; localStorage.setItem("cs.budget", v); refresh();
  });
  $("pauseBtn").addEventListener("click", () => {
    S.paused = !S.paused;
    $("pauseBtn").innerHTML = S.paused
      ? '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M4 2.5v11l9-5.5-9-5.5Z"/></svg>'
      : '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M4 3h3v10H4zM9 3h3v10H9z"/></svg>';
    $("pauseBtn").title = S.paused ? "Resume updates" : "Pause updates";
    $("pauseBtn").setAttribute("aria-label", $("pauseBtn").title);
    if (!S.paused) refresh();
  });
  function applyTheme(t) { root.dataset.theme = t; localStorage.setItem("cs.theme", t); if (S.data) render(); }
  $("themeBtn").addEventListener("click", () => applyTheme(root.dataset.theme === "dark" ? "light" : "dark"));
  applyTheme(localStorage.getItem("cs.theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));
  function refresh() { S.lastKey = ""; poll(); }

  let rz = null;
  window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => S.data && render(), 120); });

  // ------------------------------------------------------------ source dialog
  const dlg = $("srcDlg");
  const openDlg = (tab) => { selectTab(tab || "live"); dlg.showModal(); };
  $("sourceBtn").addEventListener("click", () => openDlg("live"));
  $("sourcePill").addEventListener("click", () => openDlg(S.data && S.data.source && S.data.source.kind === "demo" ? "demo" : "live"));
  $("dlgClose").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  function selectTab(name) {
    for (const b of dlg.querySelectorAll("[role=tab]")) { b.classList.toggle("on", b.dataset.tab === name); b.setAttribute("aria-selected", String(b.dataset.tab === name)); }
    for (const p of dlg.querySelectorAll("[data-pane]")) p.classList.toggle("hidden", p.dataset.pane !== name);
  }
  for (const b of dlg.querySelectorAll("[role=tab]")) b.addEventListener("click", () => selectTab(b.dataset.tab));

  async function postSource(body) {
    const res = await fetch("/api/source", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(j.error || `server answered ${res.status}`);
    S.highlight = null; S.selected = null; refresh();
    return j;
  }
  $("agGo").addEventListener("click", async () => {
    const host = $("agHost").value.trim(); const port = Number($("agPort").value || 7878);
    $("agErr").textContent = "";
    if (!host) { $("agErr").textContent = "Enter the target's IP address or host name."; return; }
    try { await postSource({ kind: "agent", host, port }); dlg.close(); } catch (e) { $("agErr").textContent = e.message; }
  });
  async function upload(file) {
    $("fileErr").textContent = "";
    if (file.size > 256 * 1024 * 1024) { $("fileErr").textContent = "That file is larger than 256 MB."; return; }
    const res = await fetch("/api/upload", { method: "POST", headers: { "X-Filename": file.name.replace(/[^\w.\- ]/g, "_").slice(0, 120) }, body: file });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) { $("fileErr").textContent = j.error || `Upload failed (${res.status})`; if (!dlg.open) openDlg("file"); return; }
    S.highlight = null; S.selected = null; if (dlg.open) dlg.close(); refresh();
  }
  $("fileIn").addEventListener("change", (e) => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ""; });
  const dz = $("dropzone");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); dz.classList.remove("over"); if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
  // whole-window drop
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => { if (dlg.open || (S.info && S.info.public) || !e.dataTransfer.types.includes("Files")) return; dragDepth++; $("dropOverlay").classList.add("on"); });
  window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("dropOverlay").classList.remove("on"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; $("dropOverlay").classList.remove("on"); if (!dlg.open && !(S.info && S.info.public) && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });

  function buildDialog() {
    const sc = (S.info && S.info.scenarios) || {};
    const box = $("scenarios"); box.innerHTML = "";
    const chips = $("sampleChips"); chips.innerHTML = "";
    for (const [name, desc] of Object.entries(sc)) {
      const b = el("button", "scenario"); b.type = "button";
      b.append(el("b", null, name), el("span", null, desc));
      b.addEventListener("click", async () => { try { await postSource({ kind: "demo", scenario: name }); dlg.close(); } catch (e) { alertInline(box, e.message); } });
      box.append(b);
      const c = el("button", "chip", name); c.type = "button"; c.title = desc;
      c.addEventListener("click", async () => { try { await postSource({ kind: "sample", scenario: name }); dlg.close(); } catch (e) { $("fileErr").textContent = e.message; } });
      chips.append(c);
    }
  }
  function alertInline(box, msg) { const e = el("div", "error-text", msg); box.after(e); setTimeout(() => e.remove(), 5000); }

  // keyboard: "/" focuses the filter, "p" pauses
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, select, textarea, dialog")) return;
    if (e.key === "/") { e.preventDefault(); $("search").focus(); }
    else if (e.key === "p") $("pauseBtn").click();
  });

  // ------------------------------------------------------------ start
  (async () => {
    try {
      const res = await fetch("/api/info", { cache: "no-store" });
      S.info = await res.json();
      S.categories = S.info.categories || {};
      $("ver").textContent = S.info.version || "";
      if (!localStorage.getItem("cs.budget") && S.info.budget_us) { S.budget = S.info.budget_us; $("budgetIn").value = S.budget; }
      buildDialog();
      if (S.info.public) {
        $("sourceBtn").classList.add("hidden");
        $("sourcePill").disabled = true;
        $("sourcePill").title = "Public demo: run Chronoscope locally to connect your own QNX target";
      }
    } catch (e) { /* poll() reports the error */ }
    poll();
  })();
})();
