/* IoT Device DNA - live dashboard. Vanilla JS + Plotly; polls the FastAPI backend. All data shown is live
   from the API (no placeholders): /stats, /devices, /fleet/*, /events, /alerts, /attacks, /evaluation. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const C = { void: "#000000", carbon: "#111111", graphite: "#191919", iron: "#202020", slate: "#3a3a3a",
              pewter: "#505050", steel: "#606060", ash: "#7e7e7e", fog: "#b4b4b4", chalk: "#d9d9d9", paper: "#eeeeee", ember: "#da5c2c" };
  const FONT = getComputedStyle(document.body).fontFamily;
  const LVL = { Low: "[ ok ]", Medium: "[ ~ ]", High: "[ ! ]", Critical: "[ !! ]" };
  const RANK = { Low: 0, Medium: 1, High: 2, Critical: 3 };
  const CLASSES = [["TempHumidity", "TH"], ["SmartPlug", "SP"], ["IPCamera", "CAM"], ["SmartLock", "LK"], ["SmartBulb", "BL"], ["MotionSensor", "MS"]];
  const state = { devices: [], history: {}, selected: null, incStatus: "active", seenInc: new Set(), firstInc: true,
                  heatRange: 180, lastLevels: {}, period: 2000, kinds: [], seenEvents: new Set(), firstEvents: true,
                  timeline: [], tick: 0, fpCache: null, drawn: new Set() };

  // ------------------------------------------------------------------ helpers
  // Public deployments protect write actions with a demo key (kept for this browser session only).
  const KEY_STORE = "dnaDemoKey";
  const getKey = () => { try { return sessionStorage.getItem(KEY_STORE) || ""; } catch (_) { return ""; } };
  const setKey = (k) => { try { k ? sessionStorage.setItem(KEY_STORE, k) : sessionStorage.removeItem(KEY_STORE); } catch (_) { /* storage blocked */ } };
  function askKey(reason) {
    return new Promise((resolve) => {
      const dlg = $("#key-modal"), input = $("#key-input");
      $("#key-reason").textContent = reason || "This is a public read-only demo. Enter the demo key to use the controls.";
      input.value = "";
      const done = (val) => { dlg.removeEventListener("close", onClose); resolve(val); };
      const onClose = () => done(dlg.returnValue === "ok" && input.value ? input.value : "");
      dlg.addEventListener("close", onClose);
      dlg.showModal();
      input.focus();
    });
  }
  async function api(path, opts = {}, retried = false) {
    const headers = { "content-type": "application/json" };
    if (opts.method && opts.method !== "GET" && getKey()) headers["X-Demo-Key"] = getKey();
    const r = await fetch(path, { ...opts, headers });
    if (r.status === 401 && opts.method && opts.method !== "GET" && !retried) {
      setKey("");
      const k = await askKey(getKey() ? "That key was not accepted. Try again." : "");
      if (!k) throw new Error("demo key required");
      setKey(k);
      return api(path, opts, true);
    }
    if (!r.ok) {
      if (r.status === 401) setKey("");
      let msg = r.statusText;
      try { msg = (await r.json()).detail || msg; } catch (_) { /* not json */ }
      throw new Error(msg);
    }
    return r.json();
  }
  const fmt = (v, d = 0) => (v === null || v === undefined || Number.isNaN(+v)) ? "—" : Number(v).toFixed(d);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const simClock = (t) => t == null ? "—" : `D${Math.floor(t / 1440) + 1} ${String(Math.floor((t % 1440) / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
  const hhmm = (t) => t == null ? "—" : `${String(Math.floor((t % 1440) / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
  let toastTimer;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
  }
  function tween(el, to, dec = 0) {
    const from = parseFloat(el.dataset.v || "0");
    el.dataset.v = to;
    const out = (v) => (dec === 0 && Math.abs(v) >= 1000 ? Math.round(v).toLocaleString("en-US") : fmt(v, dec));
    if (REDUCED || from === to) { el.textContent = out(to); return; }
    const t0 = performance.now(), dur = 600;
    const step = (now) => {
      const p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = out(from + (to - from) * e);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  const ticker = (name, v) => { const el = $(`[data-ticker="${name}"]`); if (el) tween(el, v, +(el.dataset.dec || 0)); };

  /** Inline SVG line sparkline; draws in once on first render. */
  function sparkLine(el, vals, { max = null, ref = null, key } = {}) {
    if (!vals.length) { el.innerHTML = ""; return; }
    const w = 200, h = 32, n = vals.length, top = max ?? Math.max(1, ...vals);
    const pts = vals.map((v, i) => `${n === 1 ? w : (i / (n - 1)) * w},${(h - 1 - (Math.min(top, v) / top) * (h - 2)).toFixed(1)}`).join(" ");
    const first = !state.drawn.has(key);
    state.drawn.add(key);
    const refLine = ref != null ? `<line class="ref" x1="0" x2="${w}" y1="${h - 1 - (ref / top) * (h - 2)}" y2="${h - 1 - (ref / top) * (h - 2)}"/>` : "";
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${refLine}<polyline class="ln${first && !REDUCED ? " draw" : ""}" points="${pts}"/></svg>`;
  }
  /** Inline SVG column sparkline (counts); non-zero columns use the data accent. */
  function sparkBars(el, vals, { max = null } = {}) {
    if (!vals.length) { el.innerHTML = ""; return; }
    const w = 200, h = 32, n = vals.length, top = max ?? Math.max(1, ...vals), bw = w / n;
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${vals.map((v, i) => {
      const bh = v > 0 ? Math.max(3, (v / top) * h) : 1;
      return `<rect class="bar${v > 0 ? " hot" : ""}" x="${(i * bw + 0.4).toFixed(2)}" y="${(h - bh).toFixed(2)}" width="${Math.max(0.6, bw - 0.8).toFixed(2)}" height="${bh.toFixed(2)}"/>`;
    }).join("")}</svg>`;
  }

  const baseLayout = (extra = {}) => ({
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: FONT, size: 11, color: C.ash }, margin: { l: 44, r: 12, t: 8, b: 32 },
    xaxis: { gridcolor: C.iron, zeroline: false, linecolor: C.slate, tickcolor: C.slate },
    yaxis: { gridcolor: C.iron, zeroline: false, linecolor: C.slate, tickcolor: C.slate },
    hoverlabel: { bgcolor: C.graphite, bordercolor: C.slate, font: { family: FONT, color: C.paper, size: 12 } },
    showlegend: false, ...extra,
  });
  const PCFG = { displayModeBar: false, responsive: true };

  // ------------------------------------------------------------------ hero
  function typewriter() {
    const CUR = '<span class="cursor" aria-hidden="true"></span>';
    const lines = [["#typed-1", "Every device has a DNA."], ["#typed-2", "We watch for mutations."]];
    if (REDUCED) { $("#typed-1").textContent = lines[0][1]; $("#typed-2").innerHTML = esc(lines[1][1]) + CUR; return; }
    let li = 0, ci = 0;
    const tick = () => {
      const [sel, txt] = lines[li];
      ci++;
      $(sel).innerHTML = esc(txt.slice(0, ci)) + CUR;
      if (ci >= txt.length) {
        if (li + 1 >= lines.length) return;
        $(sel).textContent = txt; li++; ci = 0;
        $(lines[li][0]).innerHTML = CUR;
        setTimeout(tick, 220); return;
      }
      setTimeout(tick, 30 + Math.random() * 36);
    };
    $("#typed-1").innerHTML = CUR;
    setTimeout(tick, 250);
  }
  // Background texture (DESIGN.md "arrow decoration field"): scattered ">" glyphs with a travelling
  // brightness wave, sized to fill the panel and redrawn on resize.
  function arrowField() {
    const el = $("#arrow-field");
    const probe = document.createElement("span");
    probe.textContent = ">".repeat(20);
    probe.style.visibility = "hidden";
    el.appendChild(probe);
    const cw = probe.getBoundingClientRect().width / 20 || 7.2;
    probe.remove();
    const lh = parseFloat(getComputedStyle(el).lineHeight) || 18;
    let lastKey = "";
    const draw = () => {
      const cols = Math.max(8, Math.floor(el.clientWidth / cw));
      const rows = Math.max(6, Math.floor(el.clientHeight / lh));
      const key = `${cols}x${rows}`;
      if (key === lastKey || !el.clientWidth) return;
      lastKey = key;
      let html = "";
      for (let r = 0; r < rows; r++) {
        let line = "";
        for (let c = 0; c < cols; c++) {
          const on = ((c + r) % 4 === 0) || ((c * 3 + r * 5) % 11 === 0);
          line += on ? `<i style="animation-delay:${(-(c * 0.07) + r * 0.035).toFixed(2)}s">&gt;</i>` : " ";
        }
        html += `<span class="row">${line}</span>`;
      }
      el.innerHTML = html;
    };
    draw();
    if ("ResizeObserver" in window) new ResizeObserver(draw).observe(el);
    else addEventListener("resize", draw);
  }
  function reveal() {
    if (REDUCED || !("IntersectionObserver" in window)) { $$(".reveal").forEach((e) => e.classList.add("in")); return; }
    const io = new IntersectionObserver((ents) => ents.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }),
                                        { threshold: 0, rootMargin: "0px 0px 15% 0px" });   // start just before it scrolls in
    $$(".reveal").forEach((e) => io.observe(e));
    // following an in-page link should never land on a still-hidden section
    const showHash = () => { const t = location.hash && document.getElementById(location.hash.slice(1)); if (t && t.classList.contains("reveal")) t.classList.add("in"); };
    addEventListener("hashchange", showHash);
    showHash();
    // fallback for throttled/background tabs where observers may not fire: reveal on scroll position
    const check = () => $$(".reveal:not(.in)").forEach((e) => { if (e.getBoundingClientRect().top < innerHeight * 1.15) e.classList.add("in"); });
    addEventListener("scroll", check, { passive: true });
    setInterval(check, 1500);
  }
  function scrollSpy() {
    if (!("IntersectionObserver" in window)) return;
    const links = $$("[data-spy]");
    const io = new IntersectionObserver((ents) => {
      ents.forEach((e) => {
        if (e.isIntersecting) links.forEach((a) => a.setAttribute("aria-current", String(a.dataset.spy === e.target.id)));
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    links.forEach((a) => { const s = document.getElementById(a.dataset.spy); if (s) io.observe(s); });
  }

  // ------------------------------------------------------------------ stats / nav / KPIs
  async function loadStats() {
    const s = await api("/stats");
    const online = !!(s.sim && s.sim.simulator_online);
    $("#live-state").classList.toggle("on", online);
    $("#live-text").textContent = online ? "live" : "simulator offline";
    $("#sim-clock").textContent = s.sim && s.sim.clock ? s.sim.clock : "--:--";
    if (s.sim && s.sim.seconds_per_window) state.period = Math.max(1000, s.sim.seconds_per_window * 1000);
    ticker("incidents", s.active_incidents);
    ticker("maxrisk", s.fleet_max_risk);
    ticker("scored", s.scored);
    const byLvl = s.active_by_level || {};
    const elevated = (byLvl.High || 0) + (byLvl.Critical || 0);
    $("#kpi-inc-sub").textContent = s.active_incidents
      ? Object.entries(byLvl).sort((a, b) => RANK[b[0]] - RANK[a[0]]).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(" · ")
      : "all clear";
    $("#kpi-risk-sub").textContent = `mean ${fmt(s.fleet_mean_risk, 1)} · ${s.devices_at_risk} device${s.devices_at_risk === 1 ? "" : "s"} high or critical`;
    $("#kpi-scored-sub").textContent = `${s.alert_windows_last_hour} alert windows in the last sim-hour`;
    $("#kpi-inc").classList.toggle("alarm", elevated > 0);
    $("#kpi-risk").classList.toggle("alarm", s.fleet_max_risk >= 60);
    const navCnt = $("#nav-inc-count");
    navCnt.hidden = !s.active_incidents;
    navCnt.textContent = s.active_incidents;
    const resolved = Math.max(0, s.incidents_total - s.active_incidents);
    $("#cnt-active").textContent = s.active_incidents;
    $("#cnt-all").textContent = s.incidents_total;
    $("#cnt-resolved").textContent = resolved;
    const m = s.model || {};
    $("#hs-model").textContent = m.auc ? `AUC ${fmt(m.auc, 3)} · F1 ${fmt(m.f1_smoothed, 3)}` : "—";
    $("#hs-window").textContent = s.sim && s.sim.seconds_per_window ? `1 sim-min = ${s.sim.seconds_per_window} s` : "—";
    const atk = (s.active_attacks || []).map((a) => `${a.kind.toLowerCase()} on ${a.device_id} (${a.remaining} min left)`);
    $("#banner").classList.toggle("alarm", atk.length > 0);
    $("#banner-text").textContent = atk.length
      ? `> demo attack running: ${atk.join(" · ")}`
      : `> streaming ${s.devices} devices over MQTT · ensemble AUC ${fmt(m.auc, 3)} · F1 ${fmt(m.f1_smoothed, 3)} · ${m.episodes_detected}/${m.episodes} test episodes detected`;
    tabBadge(s.active_incidents, elevated);
    stamp("stats");
  }

  function renderMatrix(devs) {
    const el = $("#kpi-matrix");
    el.innerHTML = CLASSES.map(([t, p]) => {
      const ds = devs.filter((d) => d.device_type === t);
      return `<div class="col" title="${t}">${ds.map((d) => {
        const on = d.last_seen && Date.now() - Date.parse(d.last_seen) < 30000;
        const cls = !on ? "" : RANK[d.level] >= 2 ? "hot" : RANK[d.level] === 1 ? "warn" : "on";
        return `<span class="cell ${cls}" title="${esc(d.device_id)} · ${on ? d.level.toLowerCase() : "silent"}"></span>`;
      }).join("")}</div>`;
    }).join("");
  }

  // ------------------------------------------------------------------ log bars
  const NBARS = 90;
  function initBars() {
    $("#logbars").innerHTML = Array.from({ length: NBARS }, () => '<div class="bar"><div class="fill"></div><div class="pk"></div></div>').join("");
    const wrap = $(".bars-wrap"), tip = $("#bar-tip");
    $("#logbars").addEventListener("mousemove", (e) => {
      const b = e.target.closest(".bar");
      if (!b || !b.dataset.t) { tip.hidden = true; return; }
      tip.innerHTML = `<b>${esc(simClock(+b.dataset.t))}</b><br>${b.dataset.a} anomalous · ${b.dataset.al} alerting<br>peak risk ${b.dataset.r}`;
      tip.hidden = false;
      const wr = wrap.getBoundingClientRect(), br = b.getBoundingClientRect();
      const x = br.left - wr.left + br.width / 2;
      tip.style.left = `${Math.min(Math.max(0, x - tip.offsetWidth / 2), wr.width - tip.offsetWidth)}px`;
    });
    $("#logbars").addEventListener("mouseleave", () => { tip.hidden = true; });
  }
  let lastBarT = null;
  async function loadTimeline() {
    const rows = await api(`/fleet/timeline?minutes=${NBARS}`);
    const data = rows.slice(-NBARS);
    state.timeline = data;
    const bars = $$("#logbars .bar");
    const pad = NBARS - data.length;
    const H = $("#logbars").clientHeight || 180;
    bars.forEach((b, i) => {
      const d = data[i - pad];
      const fill = b.firstChild, pk = b.lastChild;
      if (!d) { fill.style.height = "2px"; b.classList.remove("hot"); pk.style.display = "none"; delete b.dataset.t; return; }
      const h = d.anomalous > 0 ? 4 + (Math.log2(1 + d.anomalous) / Math.log2(25)) * (H - 6) : 2;
      fill.style.height = `${Math.min(H, h)}px`;
      b.classList.toggle("hot", d.anomalous > 0);
      pk.style.display = "block";
      pk.style.bottom = `${Math.max(0, (d.max_risk / 100) * (H - 1))}px`;
      Object.assign(b.dataset, { t: d.sim_t, a: d.anomalous, al: d.alerts, r: fmt(d.max_risk, 1) });
    });
    if (data.length) {
      const newest = data[data.length - 1].sim_t;
      if (lastBarT !== null && newest !== lastBarT && !REDUCED) {
        const b = bars[bars.length - 1];
        b.classList.remove("new"); void b.offsetWidth; b.classList.add("new");
      }
      lastBarT = newest;
      $("#lb-start").textContent = simClock(data[0].sim_t);
      $("#lb-mid").textContent = data.length > 20 ? simClock(data[Math.floor(data.length / 2)].sim_t) : "";
      $("#lb-end").textContent = `${hhmm(newest)} · now`;
    }
    // KPI sparklines come from the same real timeline
    const recent = data.slice(-60);
    sparkBars($("#kpi-inc-viz"), recent.map((d) => d.alerts), { max: Math.max(4, ...recent.map((d) => d.alerts)) });
    sparkLine($("#kpi-risk-viz"), recent.map((d) => d.max_risk), { max: 100, ref: 60, key: "risk" });
    sparkBars($("#kpi-scored-viz"), recent.map((d) => d.anomalous), { max: Math.max(4, ...recent.map((d) => d.anomalous)) });
  }

  // ------------------------------------------------------------------ event tail
  async function loadEvents() {
    const evs = await api("/events?limit=40");
    const el = $("#event-tail");
    $("#tail-count").textContent = evs.length ? `${evs.length} recent` : "";
    if (!evs.length) { el.innerHTML = '<li class="tail-empty">&gt; waiting for events… inject an attack to see the detector react.</li>'; return; }
    el.innerHTML = evs.map((e) => {
      const key = `${e.kind}|${e.device_id}|${e.sim_t}|${e.incident_id ?? ""}`;
      const isNew = !state.firstEvents && !state.seenEvents.has(key);
      state.seenEvents.add(key);
      const sev = (e.kind === "incident" && RANK[e.level] >= 2) || (e.kind === "level" && e.direction === "up" && RANK[e.level] >= 2);
      const tag = { incident: "open", resolved: "done", ack: "ack", level: e.direction === "up" ? "rise" : "fall" }[e.kind];
      return `<li class="${sev ? "sev" : ""} ${isNew ? "enter" : ""}"><span class="t">${esc(hhmm(e.sim_t))} ${esc(tag)}</span>
        <span class="d"><button type="button" data-dev="${esc(e.device_id)}">${esc(e.device_id)}</button></span>
        <span class="m ${e.kind === "level" && e.direction === "down" ? "dim" : ""}" title="${esc(e.text)}">${esc(e.text)}</span></li>`;
    }).join("");
    state.firstEvents = false;
  }
  $("#event-tail").addEventListener("click", (e) => {
    const b = e.target.closest("[data-dev]");
    if (b) selectDevice(b.dataset.dev, true);
  });

  // ------------------------------------------------------------------ heatmap
  async function loadHeatmap() {
    const el = $("#heatmap");
    const h = await api(`/fleet/heatmap?minutes=${state.heatRange}&bucket=${state.heatRange > 720 ? 30 : 10}`);
    el.classList.remove("loading");
    if (!h.devices.length) { el.innerHTML = '<div class="chart-empty">&gt; waiting for scored windows…</div>'; return; }
    // thin separators between device classes
    const shapes = [];
    for (let i = 1; i < h.devices.length; i++) {
      if (h.devices[i].split("-")[0] !== h.devices[i - 1].split("-")[0]) {
        shapes.push({ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: i - 0.5, y1: i - 0.5, line: { color: C.void, width: 4 } });
      }
    }
    Plotly.react(el, [{
      type: "heatmap", z: h.z, x: h.buckets, y: h.devices, zmin: 0, zmax: 100, xgap: 2, ygap: 2,
      colorscale: [[0, C.carbon], [0.25, C.iron], [0.45, C.slate], [0.6, C.ash], [0.6001, C.ember], [1, C.ember]],
      colorbar: { thickness: 6, outlinewidth: 0, tickfont: { size: 10, color: C.ash }, tickvals: [0, 30, 60, 80, 100], len: 0.92, x: 1.01 },
      hovertemplate: "<b>%{y}</b> · %{x}<br>peak risk %{z:.1f}<br><span style='color:#7e7e7e'>click to open</span><extra></extra>",
    }], baseLayout({ shapes, margin: { l: 60, r: 36, t: 4, b: 56 },
      yaxis: { autorange: "reversed", gridcolor: "rgba(0,0,0,0)", tickfont: { size: 11, color: C.fog }, fixedrange: true },
      xaxis: { gridcolor: "rgba(0,0,0,0)", tickangle: -45, nticks: 16, tickfont: { size: 10 }, fixedrange: true } }), PCFG);
    if (!el.dataset.bound) {
      el.dataset.bound = "1";
      el.on("plotly_click", (ev) => { const p = ev.points && ev.points[0]; if (p) selectDevice(p.y, true); });
    }
  }

  // ------------------------------------------------------------------ devices
  function spark(vals) {
    if (!vals || vals.length < 2) return '<svg class="spark" aria-hidden="true"></svg>';
    const w = 100, h = 16, n = vals.length;
    const pts = vals.map((v, i) => `${(i / (n - 1)) * w},${(h - 1 - (Math.min(100, v) / 100) * (h - 2)).toFixed(1)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}"/></svg>`;
  }
  function buildGrid(devs) {
    $("#device-grid").innerHTML = CLASSES.map(([t, p]) => {
      const ds = devs.filter((d) => d.device_type === t);
      const crit = ds[0] ? ds[0].criticality : "";
      return `<div class="class-col" role="group" aria-label="${t}"><div class="class-head"><b>${t}</b><span>${p}-01…04 · crit ${crit}</span></div>
        ${ds.map((d) => `<button class="dev" data-id="${esc(d.device_id)}" aria-pressed="false"></button>`).join("")}</div>`;
    }).join("");
    $$(".dev").forEach((b) => b.addEventListener("click", () => {
      if (state.selected === b.dataset.id) closePanel(); else selectDevice(b.dataset.id);
    }));
    fillAttackSelect(devs);
  }
  async function loadDevices() {
    const devs = await api("/devices");
    state.devices = devs;
    if (!$(".dev[data-id]")) buildGrid(devs);   // replaces the first-paint skeletons
    let online = 0;
    devs.forEach((d) => {
      const hist = (state.history[d.device_id] ||= []);
      if (d.risk != null && hist[hist.length - 1]?.t !== d.sim_t) { hist.push({ t: d.sim_t, r: d.risk }); if (hist.length > 40) hist.shift(); }
      if (d.last_seen && Date.now() - Date.parse(d.last_seen) < 30000) online++;
      const b = $(`.dev[data-id="${CSS.escape(d.device_id)}"]`);
      if (!b) return;
      const prev = state.lastLevels[d.device_id];
      b.className = `dev lvl-${d.level}`;
      if (prev && RANK[d.level] > RANK[prev] && !REDUCED) { void b.offsetWidth; b.classList.add("flash"); }
      state.lastLevels[d.device_id] = d.level;
      b.setAttribute("aria-pressed", String(state.selected === d.device_id));
      b.setAttribute("aria-label", `${d.device_id}, ${d.location}, risk ${fmt(d.risk, 1)}, ${d.level}${d.open_incident ? ", open incident" : ""}`);
      b.innerHTML = `<span class="id"><span>${esc(d.device_id)}</span><span class="lvl">${LVL[d.level]}</span></span>
        <span class="loc">${esc(d.location)}${d.open_incident ? ` · #${d.open_incident}` : ""}</span>
        <span class="row2"><span class="risk">${fmt(d.risk, 1)}</span></span>
        ${spark(hist.map((x) => x.r))}`;
    });
    ticker("online", online);
    $("#kpi-online-sub").textContent = online ? `${devs.length - online} silent · 6 device classes` : "waiting for telemetry";
    renderMatrix(devs);
  }

  function closePanel() {
    state.selected = null;
    $("#device-panel").hidden = true;
    $$(".dev").forEach((b) => b.setAttribute("aria-pressed", "false"));
    resetRetrain();
    if (location.hash.startsWith("#device=")) history.replaceState(null, "", location.pathname + location.search);
  }
  async function selectDevice(id, scroll = false) {
    if (!state.devices.some((d) => d.device_id === id)) return;
    const changed = state.selected !== id;
    state.selected = id;
    if (location.hash !== `#device=${id}`) history.replaceState(null, "", `${location.pathname}${location.search}#device=${encodeURIComponent(id)}`);
    if (changed) { state.fpCache = null; resetRetrain(); }
    $("#device-panel").hidden = false;
    $$(".dev").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === id)));
    await loadDevicePanel();
    const panel = $("#device-panel");
    if (scroll || panel.getBoundingClientRect().top > innerHeight - 120) panel.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth", block: "start" });
  }
  async function loadDevicePanel() {
    const id = state.selected;
    if (!id) return;
    const needFp = !state.fpCache || state.fpCache.device_id !== id || state.tick % 5 === 0;
    const [risk, fp, wins] = await Promise.all([api(`/devices/${id}/risk?limit=120`), needFp ? api(`/devices/${id}/fingerprint`) : Promise.resolve(state.fpCache), api(`/devices/${id}/windows?limit=8`)]);
    if (state.selected !== id) return;
    state.fpCache = fp;
    const d = state.devices.find((x) => x.device_id === id) || {};
    $("#dp-tag").textContent = `${fp.device_type} · ${fp.location} · criticality ${fp.criticality} · baseline v${fp.model_version ?? "—"}`;
    $("#dp-title").textContent = id;
    const incLink = $("#dp-incident");
    incLink.hidden = !d.open_incident;
    if (d.open_incident) incLink.textContent = `open incident #${d.open_incident} →`;
    const last = risk[risk.length - 1] || {};
    const stats = [["risk", fmt(last.risk, 1)], ["level", last.level ? `${LVL[last.level]} ${last.level.toLowerCase()}` : "—"],
                   ["ensemble z / τ", `${fmt(last.ensemble_score, 1)} / ${fmt(last.threshold, 1)}`],
                   ["identity match", fp.identity_consistency == null ? "—" : `${fmt(fp.identity_consistency * 100, 0)}%`],
                   ["behaves like", last.predicted_type || "—"]];
    $("#dp-stats").innerHTML = stats.map(([k, v]) => `<div class="dp-stat"><span class="tag">${k}</span><b title="${esc(v)}">${esc(v)}</b></div>`).join("");

    const x = risk.map((r) => simClock(r.sim_t));
    const bands = [[0, 30], [30, 60], [60, 80], [80, 100]].map(([a, b], i) => ({ type: "rect", xref: "paper", x0: 0, x1: 1, y0: a, y1: b, fillcolor: [C.carbon, "#151515", C.iron, "#282828"][i], line: { width: 0 }, layer: "below" }));
    const bandLabels = [[15, "low"], [45, "medium"], [70, "high"], [90, "critical"]].map(([y, t]) => ({ xref: "paper", x: 1, y, text: t, showarrow: false, xanchor: "right", font: { size: 10, color: C.steel } }));
    Plotly.react("dp-risk", [
      { x, y: risk.map((r) => r.risk), type: "scatter", mode: "lines", line: { color: C.paper, width: 1.5, shape: "spline", smoothing: 0.4 }, hovertemplate: "%{x}<br>risk %{y:.1f}<extra></extra>" },
      { x: x.filter((_, i) => risk[i].alert), y: risk.filter((r) => r.alert).map((r) => r.risk), type: "scatter", mode: "markers", marker: { color: C.ember, size: 6, line: { color: C.carbon, width: 1 } }, hovertemplate: "%{x}<br>alert · risk %{y:.1f}<extra></extra>" },
    ], baseLayout({ shapes: bands, annotations: bandLabels, hovermode: "x unified", margin: { l: 36, r: 8, t: 8, b: 32 },
      yaxis: { range: [0, 100], gridcolor: "rgba(0,0,0,0)", tickvals: [0, 30, 60, 80, 100], linecolor: C.slate, fixedrange: true },
      xaxis: { nticks: innerWidth < 720 ? 3 : 6, tickangle: 0, gridcolor: "rgba(0,0,0,0)", linecolor: C.slate, fixedrange: true, showspikes: true, spikecolor: C.slate, spikethickness: 1, spikedash: "solid" } }), PCFG);

    const feats = fp.profile_features || [];
    const label = { msg_rate: "msgs/min", payload_mean: "payload B", iat_std: "jitter s", bytes_out: "bytes out", uniq_dst_ip: "dest IPs", syn_count: "SYNs", topic_count: "topics", out_in_ratio: "out/in" };
    const tr = (f, v) => (f === "bytes_out" ? Math.log10(1 + Math.max(0, v)) : Math.max(0, v));
    const cls = feats.map((f) => tr(f, fp.class_profile[f] ?? 0)), live = feats.map((f) => tr(f, fp.live_profile[f] ?? 0));
    const norm = feats.map((_, i) => Math.max(cls[i], live[i], 1e-6) * 1.15);
    const theta = [...feats.map((f) => label[f] || f), label[feats[0]] || feats[0]];
    const close = (a) => [...a, a[0]];
    Plotly.react("dp-radar", [
      { type: "scatterpolar", r: close(cls.map((v, i) => v / norm[i])), theta, line: { color: C.steel, width: 1, dash: "dot" }, fill: "none", name: "class baseline",
        customdata: close(feats.map((f) => fp.class_profile[f])), hovertemplate: "%{theta}: %{customdata:.3g}<extra>baseline</extra>" },
      { type: "scatterpolar", r: close(live.map((v, i) => v / norm[i])), theta, line: { color: C.ember, width: 1.5 }, fill: "toself", fillcolor: "rgba(218,92,44,0.10)", name: "live · last 60 min",
        customdata: close(feats.map((f) => fp.live_profile[f])), hovertemplate: "%{theta}: %{customdata:.3g}<extra>live</extra>" },
    ], baseLayout({ margin: innerWidth < 720 ? { l: 64, r: 64, t: 20, b: 24 } : { l: 40, r: 40, t: 16, b: 24 }, showlegend: true, legend: { orientation: "h", y: -0.08, x: 0.5, xanchor: "center", font: { size: 10 } },
      polar: { bgcolor: "rgba(0,0,0,0)", radialaxis: { visible: false, range: [0, 1] }, angularaxis: { gridcolor: C.iron, linecolor: C.slate, tickfont: { size: 10, color: C.fog } } } }), PCFG);

    const cols = ["sim_t", "msg_rate", "payload_mean", "iat_std", "bytes_out", "uniq_dst_ip", "syn_count", "failed_conn", "topic_count", "sensor_mean", "observed_msgs"];
    const head = { sim_t: "time", msg_rate: "msgs", payload_mean: "payload", iat_std: "jitter", bytes_out: "bytes out", uniq_dst_ip: "dst ip", syn_count: "syn", failed_conn: "failed", topic_count: "topics", sensor_mean: "sensor", observed_msgs: "seen" };
    const fmtCell = (c, v) => c === "sim_t" ? simClock(v) : c === "bytes_out" ? (v > 1e6 ? `${fmt(v / 1e6, 2)} MB` : v > 1e3 ? `${fmt(v / 1e3, 1)} kB` : `${fmt(v, 0)} B`) : fmt(v, Math.abs(v) < 10 && v % 1 ? 2 : 0);
    $("#dp-windows").innerHTML = `<thead><tr>${cols.map((c) => `<th>${head[c]}</th>`).join("")}</tr></thead><tbody>${wins.slice().reverse().map((w) => `<tr class="${w.truth_label !== "benign" ? "flag" : ""}" title="${w.truth_label !== "benign" ? esc("ground truth: " + w.truth_label) : ""}">${cols.map((c) => `<td>${fmtCell(c, w[c])}</td>`).join("")}</tr>`).join("")}</tbody>`;
  }
  $("#dp-incident").addEventListener("click", () => {
    state.incStatus = "active";
    $$("[data-status]").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.status === "active")));
    loadIncidents().catch(() => {});
  });

  // retrain: inline two-step confirmation (no native dialogs)
  function resetRetrain() {
    $("#dp-retrain-wrap").innerHTML = '<button class="btn btn-ghost btn-sm" id="dp-retrain">retrain baseline →</button>';
  }
  $("#dp-retrain-wrap").addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || !state.selected) return;
    if (b.id === "dp-retrain") {
      $("#dp-retrain-wrap").innerHTML = `<span class="q">re-learn ${esc(state.selected)} from recent benign windows?</span>
        <button class="btn btn-primary btn-sm" data-r="yes">retrain</button><button class="btn btn-ghost btn-sm" data-r="no">cancel</button>`;
      return;
    }
    if (b.dataset.r === "no") { resetRetrain(); return; }
    b.disabled = true;
    try {
      const r = await api("/models/retrain", { method: "POST", body: JSON.stringify({ device_id: state.selected, windows: 1440 }) });
      toast(`${state.selected} baseline → v${r.retrained[0].model_version} (${r.retrained[0].n_windows} windows)`);
      state.fpCache = null;
      loadDevicePanel().catch(() => {});
    } catch (err) { toast(`retrain refused: ${err.message}`); }
    resetRetrain();
  });

  // ------------------------------------------------------------------ incidents
  async function loadIncidents() {
    const list = await api(`/alerts?status=${state.incStatus}&limit=60`);
    const el = $("#incident-list");
    const empty = $("#incident-empty");
    empty.hidden = list.length > 0;
    $(".mono-sm", empty).textContent = state.incStatus === "active" ? "> no active incidents. all 24 devices match their dna." : "> nothing here yet.";
    $("#empty-attack").hidden = state.incStatus !== "active";
    const limit = state.showAllInc ? list.length : 9;
    const more = $("#incident-more");
    more.hidden = list.length <= 9;
    more.textContent = state.showAllInc ? "show fewer ↑" : `show all ${list.length} incidents →`;
    el.innerHTML = list.slice(0, limit).map((i) => {
      const isNew = !state.seenInc.has(i.id) && !state.firstInc;
      state.seenInc.add(i.id);
      const feats = (i.top_features || []).slice(0, 4).map((f) => `<span>${esc(f.feature)} <b>${f.z > 0 ? "+" : ""}${fmt(f.z, 1)}σ</b></span>`).join("");
      const dur = (i.last_sim_t - i.start_sim_t) + 1;
      const acts = i.status === "resolved"
        ? `<button class="btn btn-ghost btn-sm" data-act="reopen" data-id="${i.id}">reopen</button>`
        : `${i.status === "open" ? `<button class="btn btn-ghost btn-sm" data-act="ack" data-id="${i.id}">acknowledge</button>` : ""}<button class="btn btn-ghost btn-sm" data-act="close" data-id="${i.id}">close</button>`;
      return `<article class="inc sev-${i.level} status-${i.status} ${isNew ? "enter" : ""}" aria-label="Incident ${i.id}, ${esc(i.device_id)}, ${i.level}">
        <div class="inc-head"><div class="tag">#${i.id} · ${esc(i.status)}</div><span class="sev">${LVL[i.level]} ${fmt(i.peak_risk, 1)}</span></div>
        <h4>${esc(i.device_id)} · ${esc(i.suspected_cause)}</h4>
        <div class="meta">${simClock(i.start_sim_t)} · ${dur} min · ${i.window_count} alert windows · ${esc(i.device_type)} · ${esc(i.location)}<br>ground truth: ${esc(i.truth_label)}</div>
        <div class="feats">${feats}</div>
        <div class="quote">→ ${esc(i.recommendation)}${i.note ? `<br><span class="muted">note: ${esc(i.note)}</span>` : ""}</div>
        <div class="inc-foot"><button type="button" class="btn-link" data-view="${esc(i.device_id)}">view ${esc(i.device_id)} →</button><span class="acts">${acts}</span></div>
      </article>`;
    }).join("");
    state.firstInc = false;
  }
  $("#incident-more").addEventListener("click", () => {
    state.showAllInc = !state.showAllInc;
    loadIncidents().catch(() => {});
    if (!state.showAllInc) $("#incidents").scrollIntoView({ behavior: REDUCED ? "auto" : "smooth" });
  });
  $("#incident-list").addEventListener("click", async (e) => {
    const v = e.target.closest("[data-view]");
    if (v) { selectDevice(v.dataset.view, true); return; }
    const b = e.target.closest("button[data-act]");
    if (!b) return;
    b.disabled = true;
    try {
      await api(`/alerts/${b.dataset.id}/ack`, { method: "POST", body: JSON.stringify({ action: b.dataset.act }) });
      toast(`incident #${b.dataset.id} → ${b.dataset.act === "ack" ? "acknowledged" : b.dataset.act === "close" ? "closed" : "reopened"}`);
      await Promise.all([loadIncidents(), loadStats(), loadEvents()]);
    } catch (err) { toast(`error: ${err.message}`); b.disabled = false; }
  });

  // ------------------------------------------------------------------ attack modal
  const HINTS = {
    "Mirai scan": "Telnet scanning of hundreds of addresses with mostly failed connections.",
    "DDoS flood": "Thousands of SYNs per minute and a surge of outbound traffic.",
    "Data exfiltration": "A new destination and 150-400 kB/min of extra upstream data.",
    "MQTT flooding": "8-40x the normal message rate across many topics.",
    "False data injection": "Network traffic stays normal; only the reported values change.",
    "Stuck sensor": "The reading freezes with zero variance (a fault, not an attack).",
    "Intermittent link": "75% of minutes go silent, with reconnect bursts.",
    "Device spoofing": "A rogue node with different behaviour takes over this identity.",
  };
  function fillAttackSelect(devs) {
    $("#atk-device").innerHTML = CLASSES.map(([t]) => `<optgroup label="${t}">${devs.filter((d) => d.device_type === t).map((d) => `<option value="${esc(d.device_id)}">${esc(d.device_id)} · ${esc(d.location)}</option>`).join("")}</optgroup>`).join("");
  }
  async function refreshAttacks() {
    const a = await api("/attacks");
    if (!state.kinds.length) {
      state.kinds = a.kinds;
      $("#atk-kind").innerHTML = a.kinds.map((k) => `<option>${esc(k)}</option>`).join("");
      $("#atk-hint").textContent = HINTS[$("#atk-kind").value] || "";
    }
    const act = (a.attacks || []).filter((x) => x.remaining > 0);
    $("#active-attacks").innerHTML = act.length ? `<div class="tag">running / scheduled</div>${act.map((x) => `<div class="row"><span>${esc(x.kind)} → ${esc(x.device_id)} · ${x.remaining} min left</span><button type="button" class="btn btn-ghost btn-sm" data-stop="${esc(x.device_id)}">stop</button></div>`).join("")}` : "";
  }
  async function openAttack() {
    try { await refreshAttacks(); } catch (_) { /* reported on submit */ }
    if (state.selected) $("#atk-device").value = state.selected;
    $("#attack-modal").showModal();
  }
  ["#open-attack", "#hero-attack", "#empty-attack"].forEach((s) => $(s).addEventListener("click", openAttack));
  $("#atk-kind").addEventListener("change", () => { $("#atk-hint").textContent = HINTS[$("#atk-kind").value] || ""; });
  $("#atk-min").addEventListener("input", (e) => { $("#atk-min-out").textContent = e.target.value; });
  $("#attack-form").addEventListener("submit", async (e) => {
    if (e.submitter && e.submitter.value === "cancel") return;
    e.preventDefault();
    const body = { device_id: $("#atk-device").value, kind: $("#atk-kind").value, minutes: +$("#atk-min").value };
    const go = $("#atk-go");
    go.disabled = true;
    try {
      await api("/attacks", { method: "POST", body: JSON.stringify(body) });
      $("#attack-modal").close();
      toast(`> ${body.kind.toLowerCase()} injected on ${body.device_id} for ${body.minutes} sim-min`);
    } catch (err) { toast(`error: ${err.message}`); }
    go.disabled = false;
  });
  $("#active-attacks").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-stop]");
    if (!b) return;
    await api("/attacks/stop", { method: "POST", body: JSON.stringify({ device_id: b.dataset.stop }) });
    toast(`attack on ${b.dataset.stop} stopped`);
    setTimeout(refreshAttacks, 600);
  });

  // ------------------------------------------------------------------ evaluation (static results)
  async function loadEvaluation() {
    try {
      const [ev, roc] = await Promise.all([api("/evaluation"), api("/evaluation/roc")]);
      const best = "Ensemble (IF+AE+DNA)";
      const e = ev.anomaly[best];
      const det = ev.episodes.filter((x) => x.detected).length;
      const stats = [["auc", fmt(e.AUC, 3), "ensemble, test days"], ["f1 · 2-of-3", fmt(e.F1_s, 3), `raw ${fmt(e.F1, 3)}`],
                     ["precision", fmt(e.Precision_s, 3), "smoothed alerts"], ["recall", fmt(e.Recall_s, 3), "smoothed alerts"],
                     ["episodes", `${det}/${ev.episodes.length}`, "caught ≤ 2 min"],
                     ["false alarms", fmt(ev.false_alarms_per_device_day, 3), "/ device / day"],
                     ["class id", `${fmt(ev.fp_type_acc * 100, 1)}%`, `device ${fmt(ev.fp_dev_acc * 100, 1)}%`]];
      $("#eval-stats").innerHTML = stats.map(([k, v, s]) => `<div><span class="tag">${k}</span><b>${v}</b><span class="mono-sm">${s}</span></div>`).join("");
      const names = Object.keys(ev.anomaly);
      $("#eval-table").innerHTML = `<thead><tr><th>detector</th><th>AUC</th><th>FPR</th><th>precision</th><th>recall</th><th>F1</th></tr></thead><tbody>${names.map((n) => {
        const m = ev.anomaly[n];
        return `<tr class="${n === best ? "best tr-best" : ""}"><td>${esc(n)}</td><td>${fmt(m.AUC, 3)}</td><td>${fmt(m.FPR * 100, 2)}%</td><td>${fmt(m.Precision_s, 3)}</td><td>${fmt(m.Recall_s, 3)}</td><td>${fmt(m.F1_s, 3)}<span class="meter"><i style="width:${(m.F1_s * 100).toFixed(1)}%"></i></span></td></tr>`;
      }).join("")}</tbody>`;
      const grey = [C.pewter, C.steel, C.ash, C.fog, C.chalk];
      Plotly.newPlot("roc", names.map((n, i) => ({
        x: roc[n][0].map((v) => Math.max(v, 1e-5)), y: roc[n][1], type: "scatter", mode: "lines", name: `${n} · ${fmt(ev.anomaly[n].AUC, 3)}`,
        line: { color: n === best ? C.ember : grey[i % grey.length], width: n === best ? 2 : 1 },
        hovertemplate: `${n}<br>FPR %{x:.4f} · TPR %{y:.3f}<extra></extra>`,
      })), baseLayout({ showlegend: true, legend: { font: { size: 10 }, orientation: "h", x: 0, y: -0.3, bgcolor: "rgba(0,0,0,0)" },
        xaxis: { type: "log", title: { text: "false-positive rate", font: { size: 10 } }, gridcolor: C.iron, range: [-5, 0], fixedrange: true },
        yaxis: { title: { text: "true-positive rate", font: { size: 10 } }, gridcolor: C.iron, range: [0, 1.02], fixedrange: true }, margin: { l: 48, r: 8, t: 8, b: 110 } }), PCFG);
      const dets = ["Isolation Forest", "One-Class SVM", "LOF", "Autoencoder", "Device DNA (Mahalanobis)"];
      $("#episode-table").innerHTML = `<thead><tr><th>device</th><th class="l">scenario</th><th>duration</th><th>detected</th><th>latency</th><th>ensemble</th><th>IF</th><th>OC-SVM</th><th>LOF</th><th>AE</th><th>DNA</th></tr></thead><tbody>${ev.episodes.map((x) =>
        `<tr class="${x.detected ? "" : "flag"}"><td>${esc(x.device)}</td><td class="l">${esc(x.attack)}</td><td>${x.duration_min} min</td><td>${x.detected ? "yes" : "missed"}</td><td>${x.latency_min ? x.latency_min + " min" : "—"}</td><td>${fmt(x.window_recall * 100, 1)}%</td>${dets.map((k) => `<td class="${x[k] < 0.5 ? "dim" : ""}">${fmt(x[k] * 100, 0)}%</td>`).join("")}</tr>`).join("")}</tbody>`;
    } catch (err) {
      $("#eval-stats").innerHTML = `<div class="mono-sm">&gt; ${esc(err.message)}</div>`;
    }
  }

  // ------------------------------------------------------------------ controls & keyboard
  $$("[data-range]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-range]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    state.heatRange = +b.dataset.range;
    $("#heatmap").classList.add("loading");
    loadHeatmap().catch(() => {});
  }));
  $$("[data-status]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-status]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    state.incStatus = b.dataset.status; state.firstInc = true; loadIncidents().catch(() => {});
  }));
  $("#banner-close").addEventListener("click", () => { $("#banner").hidden = true; });
  $("#dp-close").addEventListener("click", closePanel);
  document.addEventListener("keydown", (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if ((t && t.closest("input, select, textarea, [contenteditable]")) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "a" && !anyModal()) { e.preventDefault(); openAttack(); }
    if (e.key === "/" && !anyModal()) { e.preventDefault(); openPalette(); }
    if (e.key === "Escape" && state.selected && !anyModal()) closePanel();
  });
  // ⌘K / Ctrl+K works even while typing
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#palette").open ? $("#palette").close() : openPalette(); }
  });
  const anyModal = () => $("#attack-modal").open || $("#palette").open || $("#key-modal").open;

  // ------------------------------------------------------------------ freshness ("updated 3s ago")
  const stamps = {};
  function stamp(key) { stamps[key] = Date.now(); }
  function ago(ms) { const s = Math.round(ms / 1000); return s < 2 ? "just now" : s < 60 ? `${s}s ago` : `${Math.round(s / 60)}m ago`; }
  setInterval(() => {
    $$("[data-fresh]").forEach((el) => {
      const t = stamps[el.dataset.fresh];
      el.textContent = t ? `updated ${ago(Date.now() - t)}` : "";
      el.classList.toggle("stale", !!t && Date.now() - t > state.period * 4);
    });
    const t = stamps.stats;
    $("#sb-updated").textContent = t ? `updated ${ago(Date.now() - t)}` : "—";
  }, 1000);

  // ------------------------------------------------------------------ status bar (measured, not decorative)
  async function loadHealth() {
    const t0 = performance.now();
    const h = await api("/health");
    const ms = Math.round(performance.now() - t0);
    const okDb = typeof h.database === "string" && !h.database.startsWith("error");
    const okBroker = h.broker === "connected";
    const okSim = !!h.simulator_online;
    const lag = h.scorer_lag_windows;
    const issues = [!okDb && "database", !okBroker && "broker", !okSim && "simulator", lag > 48 && "scorer behind"].filter(Boolean);
    const st = $("#sb-state");
    st.className = `sb-item ${issues.length ? "bad" : "ok"}`;
    st.innerHTML = `<span class="sb-dot">●</span> ${issues.length ? "degraded: " + issues.join(", ") : "all systems operational"}`;
    $("#sb-api").innerHTML = `api <b>${ms} ms</b>`;
    $("#sb-db").innerHTML = `db <b>${okDb ? esc(h.database.replace(/ on .*/, "").toLowerCase()) : "error"}</b>`;
    $("#sb-broker").innerHTML = `broker <b>${okBroker ? "connected" : "offline"}</b>`;
    $("#sb-lag").innerHTML = `scorer lag <b>${lag ?? "—"}</b>`;
    $("#sb-build").innerHTML = `v${esc(h.version || "?")} · build <b>${esc(h.build || "local")}</b> · model ${esc(h.model_trained || "—")}`;
    $("#hs-lag").textContent = lag == null ? "—" : `${lag} windows`;
  }

  // ------------------------------------------------------------------ tab title + favicon badge
  const ICON = (dot) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><rect width='16' height='16' fill='#000'/><path d='M3 3l8 5-8 5z' fill='${dot ? "#eeeeee" : "#da5c2c"}'/>${dot ? "<circle cx='12.5' cy='3.5' r='3.5' fill='#da5c2c'/>" : ""}</svg>`)}`;
  let lastBadge = null;
  function tabBadge(active, elevated) {
    const key = `${active}|${elevated > 0}`;
    if (key === lastBadge) return;
    lastBadge = key;
    document.title = active ? `(${active}) IoT Device DNA` : "IoT Device DNA";
    $('link[rel="icon"]').href = ICON(active > 0);
  }

  // ------------------------------------------------------------------ CSV export (data straight from the API)
  function downloadCSV(name, rows, cols) {
    const cell = (v) => { const s = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    toast(`exported ${rows.length} rows → ${name}`);
  }
  async function exportIncidents() {
    const rows = await api("/alerts?status=all&limit=1000");
    downloadCSV(`incidents-${new Date().toISOString().slice(0, 10)}.csv`, rows,
      ["id", "device_id", "device_type", "location", "status", "level", "peak_risk", "suspected_cause", "start_sim_t", "last_sim_t", "window_count", "start_ts", "end_ts", "truth_label", "recommendation", "note", "top_features"]);
  }
  async function exportWindows() {
    if (!state.selected) return;
    const rows = await api(`/devices/${state.selected}/windows?limit=1440`);
    const cols = rows.length ? Object.keys(rows[0]) : [];
    downloadCSV(`${state.selected}-windows.csv`, rows, cols);
  }
  $("#export-incidents").addEventListener("click", () => exportIncidents().catch((e) => toast(`export failed: ${e.message}`)));
  $("#dp-export").addEventListener("click", () => exportWindows().catch((e) => toast(`export failed: ${e.message}`)));

  // ------------------------------------------------------------------ command palette
  const SECTIONS = [["fleet", "fleet activity & heat-map"], ["devices", "device registry"], ["incidents", "incident log"], ["evaluation", "offline evaluation"]];
  function paletteItems() {
    const items = [];
    items.push({ grp: "actions", ic: "+", label: "inject an attack", sub: "a", run: openAttack });
    items.push({ grp: "actions", ic: "↓", label: "export incidents as csv", sub: "", run: () => exportIncidents().catch((e) => toast(e.message)) });
    if (state.selected) items.push({ grp: "actions", ic: "↓", label: `export ${state.selected} windows as csv`, sub: "", run: () => exportWindows().catch((e) => toast(e.message)) });
    items.push({ grp: "actions", ic: "!", label: "show active incidents", sub: "", run: () => setIncFilter("active") });
    items.push({ grp: "actions", ic: "✓", label: "show resolved incidents", sub: "", run: () => setIncFilter("resolved") });
    items.push({ grp: "actions", ic: "↗", label: "open rest api docs", sub: "/docs", run: () => window.open("/docs", "_blank", "noopener") });
    SECTIONS.forEach(([id, label]) => items.push({ grp: "go to", ic: "#", label, sub: `#${id}`, run: () => { const el = document.getElementById(id); el.classList.add("in"); el.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth" }); } }));
    [...state.devices].sort((a, b) => (b.risk ?? 0) - (a.risk ?? 0)).forEach((d) => items.push({
      grp: "devices", ic: RANK[d.level] >= 2 ? "!" : "·", label: `${d.device_id} · ${d.device_type}`,
      sub: `${d.location} · risk ${fmt(d.risk, 1)}`, key: `${d.device_id} ${d.device_type} ${d.location} ${d.level}`, run: () => selectDevice(d.device_id, true),
    }));
    return items;
  }
  function setIncFilter(s) {
    state.incStatus = s; state.firstInc = true;
    $$("[data-status]").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.status === s)));
    loadIncidents().catch(() => {});
    const el = $("#incidents"); el.classList.add("in"); el.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth" });
  }
  let palItems = [], palSel = 0;
  function renderPalette() {
    const q = $("#pal-q").value.trim().toLowerCase();
    const terms = q.split(/\s+/).filter(Boolean);
    const all = paletteItems();
    palItems = terms.length ? all.filter((it) => terms.every((t) => `${it.label} ${it.sub} ${it.key || ""}`.toLowerCase().includes(t))) : all;
    palSel = Math.min(palSel, Math.max(0, palItems.length - 1));
    const hl = (s) => { let out = esc(s); terms.forEach((t) => { out = out.replace(new RegExp(`(${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "ig"), "<mark>$1</mark>"); }); return out; };
    let grp = "", html = "";
    palItems.forEach((it, i) => {
      if (it.grp !== grp) { grp = it.grp; html += `<li class="grp" role="presentation">${grp}</li>`; }
      html += `<li class="it" role="option" id="pal-${i}" data-i="${i}" aria-selected="${i === palSel}"><span class="ic">${esc(it.ic)}</span><span>${hl(it.label)}</span><span class="sub">${esc(it.sub)}</span></li>`;
    });
    $("#pal-list").innerHTML = html || '<li class="none">&gt; no matches</li>';
    $("#pal-q").setAttribute("aria-activedescendant", palItems.length ? `pal-${palSel}` : "");
    const sel = $(`#pal-${palSel}`); if (sel) sel.scrollIntoView({ block: "nearest" });
  }
  function openPalette() {
    if ($("#attack-modal").open) return;
    $("#pal-q").value = ""; palSel = 0;
    renderPalette();
    $("#palette").showModal();
    $("#pal-q").focus();
  }
  function runPalette(i) {
    const it = palItems[i];
    if (!it) return;
    $("#palette").close();
    setTimeout(() => it.run(), 60);
  }
  $("#pal-q").addEventListener("input", () => { palSel = 0; renderPalette(); });
  $("#pal-q").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); palSel = Math.min(palItems.length - 1, palSel + 1); renderPalette(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(0, palSel - 1); renderPalette(); }
    else if (e.key === "Enter") { e.preventDefault(); runPalette(palSel); }
  });
  $("#pal-list").addEventListener("mousemove", (e) => { const li = e.target.closest(".it"); if (li && +li.dataset.i !== palSel) { palSel = +li.dataset.i; $$("#pal-list .it").forEach((x) => x.setAttribute("aria-selected", String(+x.dataset.i === palSel))); } });
  $("#pal-list").addEventListener("click", (e) => { const li = e.target.closest(".it"); if (li) runPalette(+li.dataset.i); });
  $("#palette").addEventListener("click", (e) => { if (e.target === $("#palette")) $("#palette").close(); });   // click on backdrop
  $("#open-palette").addEventListener("click", openPalette);
  if (!/Mac|iPhone|iPad/.test(navigator.platform)) $("#kbd-mod").textContent = "Ctrl K";

  // ------------------------------------------------------------------ skeletons for the first paint
  function skeletons() {
    $("#device-grid").innerHTML = CLASSES.map(([t, p]) => `<div class="class-col"><div class="class-head"><b>${t}</b><span>${p}-01…04</span></div>${'<div class="dev skel"></div>'.repeat(4)}</div>`).join("");
    $("#event-tail").innerHTML = Array.from({ length: 8 }, (_, i) => `<li class="skel-line" style="width:${60 + ((i * 37) % 35)}%"></li>`).join("");
    $("#heatmap").innerHTML = '<div class="chart-empty">&gt; loading heat-map…</div>';
  }

  // ------------------------------------------------------------------ deep link: #device=ID
  async function openFromHash() {
    const m = location.hash.match(/^#device=([\w-]+)/);
    if (m && state.devices.length && state.selected !== m[1]) await selectDevice(decodeURIComponent(m[1]), true);
  }
  addEventListener("hashchange", () => openFromHash().catch(() => {}));

  // ------------------------------------------------------------------ main loop (with connection banner + backoff)
  let failures = 0, retryTimer = null;
  async function loop() {
    clearTimeout(retryTimer);
    state.tick++;
    const jobs = [loadStats(), loadDevices(), loadTimeline(), loadIncidents(), loadEvents(), loadHealth()];
    if (state.tick % 5 === 1) jobs.push(loadHeatmap().then(() => stamp("heatmap")));
    if (state.selected) jobs.push(loadDevicePanel());
    if ($("#attack-modal").open) jobs.push(refreshAttacks());
    const res = await Promise.allSettled(jobs);
    const down = res.every((r) => r.status === "rejected");
    if (!down) {
      if (res[2].status === "fulfilled") stamp("timeline");
      if (res[3].status === "fulfilled") stamp("incidents");
      if (state.tick <= 2 || !state.deepLinked) { state.deepLinked = true; openFromHash().catch(() => {}); }
    }
    failures = down ? failures + 1 : 0;
    const conn = $("#conn");
    let wait = state.period;
    if (down) {
      wait = Math.min(30000, state.period * 2 ** Math.min(failures, 4));
      conn.hidden = false;
      $("#conn-text").textContent = `connection to the api lost · retrying in ${Math.round(wait / 1000)}s (attempt ${failures})`;
      $("#live-state").classList.remove("on"); $("#live-text").textContent = "api offline";
      const st = $("#sb-state"); st.className = "sb-item bad"; st.innerHTML = '<span class="sb-dot">●</span> api unreachable';
    } else if (!conn.hidden) {
      conn.hidden = true;
      toast("connection restored");
    }
    retryTimer = setTimeout(loop, wait);
  }
  $("#conn-retry").addEventListener("click", () => { $("#conn-text").textContent = "retrying…"; loop(); });

  // deployment info: show the read-only lock when the server protects write actions
  api("/config").then((c) => {
    if (!c.read_only) return;
    const b = $("#sb-lock");
    const paint = () => { b.textContent = getKey() ? "demo unlocked" : "read-only demo · unlock"; };
    b.hidden = false; paint();
    b.addEventListener("click", async () => {
      if (getKey()) { setKey(""); paint(); toast("demo controls locked"); return; }
      const k = await askKey(); if (k) { setKey(k); paint(); toast("key saved for this session; it is checked on your next action"); }
    });
  }).catch(() => {});

  skeletons();
  typewriter();
  arrowField();
  reveal();
  scrollSpy();
  initBars();
  loadEvaluation();
  loop();
})();
