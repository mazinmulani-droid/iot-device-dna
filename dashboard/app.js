/* IoT Device DNA - live dashboard. Vanilla JS + Plotly; polls the FastAPI backend. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const C = { void: "#000000", carbon: "#111111", graphite: "#191919", iron: "#202020", slate: "#3a3a3a",
              pewter: "#505050", steel: "#606060", ash: "#7e7e7e", fog: "#b4b4b4", paper: "#eeeeee", ember: "#da5c2c" };
  const FONT = getComputedStyle(document.body).fontFamily;
  const LVL = { Low: "[ ok ]", Medium: "[ ~ ]", High: "[ ! ]", Critical: "[ !! ]" };
  const LVL_RANK = { Low: 0, Medium: 1, High: 2, Critical: 3 };
  const state = { devices: [], history: {}, selected: null, incStatus: "active", seenInc: new Set(), firstInc: true,
                  heatRange: 180, lastLevels: {}, period: 2000, kinds: [], online: false };

  // ------------------------------------------------------------------ helpers
  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "content-type": "application/json" }, ...opts });
    if (!r.ok) {
      let msg = r.statusText;
      try { msg = (await r.json()).detail || msg; } catch (_) { /* not json */ }
      throw new Error(msg);
    }
    return r.json();
  }
  const fmt = (v, d = 0) => (v === null || v === undefined || Number.isNaN(v)) ? "—" : Number(v).toFixed(d);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const simClock = (t) => t == null ? "—" : `D${Math.floor(t / 1440) + 1} ${String(Math.floor((t % 1440) / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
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
    if (REDUCED || from === to) { el.textContent = fmt(to, dec); return; }
    const t0 = performance.now(), dur = 600;
    const step = (now) => {
      const p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmt(from + (to - from) * e, dec);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  const ticker = (name, v) => { const el = $(`[data-ticker="${name}"]`); if (el) tween(el, v, +(el.dataset.dec || 0)); };

  const baseLayout = (extra = {}) => ({
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: FONT, size: 11, color: C.ash }, margin: { l: 44, r: 12, t: 8, b: 32 },
    xaxis: { gridcolor: C.iron, zeroline: false, linecolor: C.slate, tickcolor: C.slate },
    yaxis: { gridcolor: C.iron, zeroline: false, linecolor: C.slate, tickcolor: C.slate },
    hoverlabel: { bgcolor: C.graphite, bordercolor: C.slate, font: { family: FONT, color: C.paper, size: 12 } },
    showlegend: false, ...extra,
  });
  const PCFG = { displayModeBar: false, responsive: true };

  // ------------------------------------------------------------------ hero motion
  function typewriter() {
    const lines = [["#typed-1", "Every device has a DNA."], ["#typed-2", "We watch for mutations."]];
    if (REDUCED) { lines.forEach(([s, t]) => { $(s).textContent = t; }); return; }
    let li = 0, ci = 0;
    const tick = () => {
      const [sel, txt] = lines[li];
      $(sel).textContent = txt.slice(0, ++ci);
      if (ci >= txt.length) { li++; ci = 0; if (li >= lines.length) return; setTimeout(tick, 260); return; }
      setTimeout(tick, 34 + Math.random() * 40);
    };
    setTimeout(tick, 300);
  }
  // Background texture: nested right-pointing chevrons built from ">" glyphs, sized to fill the panel.
  // A brighter wave travels left -> right along each chevron ("streaming data").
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
      if (key === lastKey) return;
      lastKey = key;
      const mid = (rows - 1) / 2, period = 6, step = 2.4 / period;
      let html = "";
      for (let r = 0; r < rows; r++) {
        const off = Math.round(Math.abs(r - mid));      // chevron: rows further from the middle lag behind
        let line = "";
        for (let c = 0; c < cols; c++) {
          const ph = (((c + off) % period) + period) % period;
          if (ph === 0 || ph === 1) {                    // two-glyph stroke per chevron
            const delay = (-((c + off) % (period * 4)) * step).toFixed(2);
            line += `<i class="${ph ? "b" : ""}" style="animation-delay:${delay}s">&gt;</i>`;
          } else {
            line += " ";
          }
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
    const io = new IntersectionObserver((ents) => ents.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }), { threshold: 0.06 });
    $$(".reveal").forEach((e) => io.observe(e));
  }

  // ------------------------------------------------------------------ stats / nav
  async function loadStats() {
    const s = await api("/stats");
    const online = !!(s.sim && s.sim.simulator_online);
    state.online = online;
    $("#live-state").classList.toggle("on", online);
    $("#live-text").textContent = online ? "live" : "simulator offline";
    $("#sim-clock").textContent = s.sim && s.sim.clock ? s.sim.clock : "--:--";
    if (s.sim && s.sim.seconds_per_window) state.period = Math.max(1000, s.sim.seconds_per_window * 1000);
    ticker("incidents", s.active_incidents);
    ticker("maxrisk", s.fleet_max_risk);
    ticker("scored", s.scored);
    const byLvl = s.active_by_level || {};
    $("#kpi-inc-sub").textContent = s.active_incidents ? Object.entries(byLvl).sort((a, b) => LVL_RANK[b[0]] - LVL_RANK[a[0]]).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(" · ") : "all clear";
    $("#kpi-risk-sub").textContent = `mean ${fmt(s.fleet_mean_risk, 1)} · ${s.devices_at_risk} device(s) high or critical`;
    $("#kpi-scored-sub").textContent = `${s.alert_windows_last_hour} alert windows in the last sim-hour`;
    $$(".kpi")[1].classList.toggle("alarm", (byLvl.High || 0) + (byLvl.Critical || 0) > 0);
    $$(".kpi")[2].classList.toggle("alarm", s.fleet_max_risk >= 60);
    const m = s.model || {};
    const atk = (s.active_attacks || []).map((a) => `${a.kind.toLowerCase()} on ${a.device_id} (${a.remaining} min left)`);
    $("#banner-text").textContent = atk.length
      ? `> demo attack running: ${atk.join(" · ")}`
      : `> streaming ${s.devices} devices over MQTT · ensemble AUC ${fmt(m.auc, 3)} · F1 ${fmt(m.f1_smoothed, 3)} · ${m.episodes_detected}/${m.episodes} test episodes detected`;
  }

  // ------------------------------------------------------------------ log bars
  const NBARS = 90;
  function initBars() {
    const el = $("#logbars");
    el.innerHTML = Array.from({ length: NBARS }, () => '<div class="bar"><div class="fill"></div><div class="pk"></div></div>').join("");
  }
  let lastBarT = null;
  async function loadTimeline() {
    const rows = await api(`/fleet/timeline?minutes=${NBARS}`);
    const data = rows.slice(-NBARS);
    const bars = $$("#logbars .bar");
    const pad = NBARS - data.length;
    const H = $("#logbars").clientHeight || 120;
    bars.forEach((b, i) => {
      const d = data[i - pad];
      const fill = b.firstChild, pk = b.lastChild;
      if (!d) { fill.style.height = "4px"; b.classList.remove("hot"); pk.style.display = "none"; return; }
      const h = 4 + (Math.log2(1 + d.anomalous) / Math.log2(25)) * (H - 8);
      fill.style.height = `${Math.min(H, h)}px`;
      b.classList.toggle("hot", d.anomalous > 0);
      pk.style.display = "block";
      pk.style.bottom = `${Math.max(0, (d.max_risk / 100) * (H - 1))}px`;
      b.title = `${simClock(d.sim_t)} · ${d.anomalous} anomalous · ${d.alerts} alerting · peak risk ${fmt(d.max_risk, 1)}`;
    });
    if (data.length) {
      const newest = data[data.length - 1].sim_t;
      if (lastBarT !== null && newest !== lastBarT && !REDUCED) {
        const b = bars[bars.length - 1];
        b.classList.remove("new"); void b.offsetWidth; b.classList.add("new");
      }
      lastBarT = newest;
      $("#lb-start").textContent = simClock(data[0].sim_t);
      $("#lb-end").textContent = `${simClock(newest)} · now`;
    }
  }

  // ------------------------------------------------------------------ heatmap
  async function loadHeatmap() {
    const h = await api(`/fleet/heatmap?minutes=${state.heatRange}&bucket=${state.heatRange > 720 ? 30 : 10}`);
    const el = $("#heatmap");
    if (!h.devices.length) { el.innerHTML = '<div class="mono-sm" style="padding:24px">&gt; waiting for scored windows…</div>'; return; }
    Plotly.react(el, [{
      type: "heatmap", z: h.z, x: h.buckets, y: h.devices, zmin: 0, zmax: 100, xgap: 2, ygap: 2,
      colorscale: [[0, C.carbon], [0.25, C.iron], [0.45, C.slate], [0.6, C.ash], [0.62, C.ember], [1, C.ember]],
      colorbar: { thickness: 8, outlinewidth: 0, tickfont: { size: 10, color: C.ash }, tickvals: [0, 30, 60, 80, 100], len: 0.9 },
      hovertemplate: "%{y} · %{x}<br>peak risk %{z:.1f}<extra></extra>",
    }], baseLayout({ margin: { l: 64, r: 8, t: 4, b: 56 }, yaxis: { autorange: "reversed", gridcolor: "rgba(0,0,0,0)", tickfont: { size: 11, color: C.fog } },
      xaxis: { gridcolor: "rgba(0,0,0,0)", tickangle: -45, nticks: 18, tickfont: { size: 10 } } }), PCFG);
  }

  // ------------------------------------------------------------------ devices
  function spark(vals) {
    if (!vals || vals.length < 2) return "";
    const w = 100, h = 18, n = vals.length;
    const pts = vals.map((v, i) => `${(i / (n - 1)) * w},${h - 1 - (Math.min(100, v) / 100) * (h - 2)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}"/></svg>`;
  }
  async function loadDevices() {
    const devs = await api("/devices");
    state.devices = devs;
    const grid = $("#device-grid");
    if (!grid.children.length) {
      grid.innerHTML = devs.map((d) => `<button class="dev" data-id="${esc(d.device_id)}" aria-pressed="false"></button>`).join("");
      $$(".dev", grid).forEach((b) => b.addEventListener("click", () => selectDevice(b.dataset.id)));
      fillAttackSelect(devs);
    }
    let online = 0;
    devs.forEach((d) => {
      const hist = (state.history[d.device_id] ||= []);
      if (d.risk != null && hist[hist.length - 1]?.t !== d.sim_t) { hist.push({ t: d.sim_t, r: d.risk }); if (hist.length > 40) hist.shift(); }
      if (d.last_seen && Date.now() - Date.parse(d.last_seen) < 30000) online++;
      const b = $(`.dev[data-id="${CSS.escape(d.device_id)}"]`);
      if (!b) return;
      const prev = state.lastLevels[d.device_id];
      b.className = `dev lvl-${d.level}`;
      if (prev && LVL_RANK[d.level] > LVL_RANK[prev] && !REDUCED) { void b.offsetWidth; b.classList.add("flash"); }
      state.lastLevels[d.device_id] = d.level;
      b.setAttribute("aria-pressed", String(state.selected === d.device_id));
      b.setAttribute("aria-label", `${d.device_id}, ${d.device_type}, risk ${fmt(d.risk, 1)}, ${d.level}`);
      b.innerHTML = `<span class="id"><span>${esc(d.device_id)}</span><span class="lvl">${LVL[d.level]}</span></span>
        <span class="type">${esc(d.device_type)} · ${esc(d.location)}</span>
        <span class="risk" style="display:block">${fmt(d.risk, 1)}</span>
        ${spark(hist.map((x) => x.r))}`;
    });
    ticker("online", online);
    $("#kpi-online-sub").textContent = online ? `${devs.length - online} silent · 6 device classes` : "waiting for telemetry";
  }

  async function selectDevice(id) {
    state.selected = id;
    $("#device-panel").hidden = false;
    $$(".dev").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === id)));
    await loadDevicePanel(true);
    if (!REDUCED) $("#device-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  async function loadDevicePanel(first = false) {
    const id = state.selected;
    if (!id) return;
    const [risk, fp, wins] = await Promise.all([api(`/devices/${id}/risk?limit=120`), first || !state.fpCache || state.fpCache.device_id !== id ? api(`/devices/${id}/fingerprint`) : Promise.resolve(state.fpCache), api(`/devices/${id}/windows?limit=8`)]);
    state.fpCache = fp;
    if (!first && state.tick % 5 === 0) state.fpCache = null;
    const d = state.devices.find((x) => x.device_id === id) || {};
    $("#dp-tag").textContent = `${fp.device_type} · ${fp.location} · criticality ${fp.criticality} · baseline v${fp.model_version ?? "—"}`;
    $("#dp-title").textContent = `${id} ${d.open_incident ? "· incident #" + d.open_incident : ""}`;
    const last = risk[risk.length - 1] || {};
    const stats = [["risk", fmt(last.risk, 1)], ["level", last.level ? `${LVL[last.level]} ${last.level.toLowerCase()}` : "—"],
                   ["ensemble z / τ", `${fmt(last.ensemble_score, 1)} / ${fmt(last.threshold, 1)}`],
                   ["identity match", fp.identity_consistency == null ? "—" : `${fmt(fp.identity_consistency * 100, 0)}%`],
                   ["behaves like", last.predicted_type || "—"]];
    $("#dp-stats").innerHTML = stats.map(([k, v]) => `<div class="dp-stat"><span class="tag">${k}</span><b>${esc(v)}</b></div>`).join("");

    const x = risk.map((r) => simClock(r.sim_t));
    const bands = [[0, 30], [30, 60], [60, 80], [80, 100]].map(([a, b], i) => ({ type: "rect", xref: "paper", x0: 0, x1: 1, y0: a, y1: b, fillcolor: [C.carbon, C.iron, "#262626", "#2e2e2e"][i], line: { width: 0 }, layer: "below" }));
    Plotly.react("dp-risk", [
      { x, y: risk.map((r) => r.risk), type: "scatter", mode: "lines", line: { color: C.paper, width: 1.5, shape: "spline", smoothing: 0.4 }, hovertemplate: "%{x}<br>risk %{y:.1f}<extra></extra>" },
      { x: x.filter((_, i) => risk[i].alert), y: risk.filter((r) => r.alert).map((r) => r.risk), type: "scatter", mode: "markers", marker: { color: C.ember, size: 5 }, hovertemplate: "%{x}<br>alert · risk %{y:.1f}<extra></extra>" },
    ], baseLayout({ shapes: bands, yaxis: { range: [0, 100], gridcolor: "rgba(0,0,0,0)", tickvals: [0, 30, 60, 80, 100], linecolor: C.slate }, xaxis: { nticks: 6, gridcolor: "rgba(0,0,0,0)", linecolor: C.slate } }), PCFG);

    const feats = fp.profile_features || [];
    const label = { msg_rate: "msgs/min", payload_mean: "payload B", iat_std: "jitter s", bytes_out: "bytes out", uniq_dst_ip: "dest IPs", syn_count: "SYNs", topic_count: "topics", out_in_ratio: "out/in" };
    const tr = (f, v) => (f === "bytes_out" ? Math.log10(1 + Math.max(0, v)) : Math.max(0, v));
    const cls = feats.map((f) => tr(f, fp.class_profile[f] ?? 0)), live = feats.map((f) => tr(f, fp.live_profile[f] ?? 0));
    const norm = feats.map((_, i) => Math.max(cls[i], live[i], 1e-6) * 1.15);
    const theta = [...feats.map((f) => label[f] || f), label[feats[0]] || feats[0]];
    const close = (a) => [...a, a[0]];
    Plotly.react("dp-radar", [
      { type: "scatterpolar", r: close(cls.map((v, i) => v / norm[i])), theta, line: { color: C.steel, width: 1, dash: "dot" }, fill: "none", name: "class baseline", hoverinfo: "skip" },
      { type: "scatterpolar", r: close(live.map((v, i) => v / norm[i])), theta, line: { color: C.ember, width: 1.5 }, fill: "toself", fillcolor: "rgba(218,92,44,0.10)", name: "live (last 60 min)",
        customdata: close(feats.map((f) => fp.live_profile[f])), hovertemplate: "%{theta}: %{customdata:.3g}<extra>live</extra>" },
    ], baseLayout({ margin: { l: 36, r: 36, t: 16, b: 16 }, showlegend: true, legend: { orientation: "h", y: -0.05, font: { size: 10 } },
      polar: { bgcolor: "rgba(0,0,0,0)", radialaxis: { visible: false, range: [0, 1] }, angularaxis: { gridcolor: C.iron, linecolor: C.slate, tickfont: { size: 10, color: C.fog } } } }), PCFG);

    const cols = ["sim_t", "msg_rate", "payload_mean", "iat_std", "bytes_out", "uniq_dst_ip", "syn_count", "failed_conn", "topic_count", "sensor_mean", "observed_msgs"];
    const head = { sim_t: "time", msg_rate: "msgs", payload_mean: "payload", iat_std: "jitter", bytes_out: "bytes out", uniq_dst_ip: "dst ip", syn_count: "syn", failed_conn: "failed", topic_count: "topics", sensor_mean: "sensor", observed_msgs: "seen" };
    const fmtCell = (c, v) => c === "sim_t" ? simClock(v) : c === "bytes_out" ? (v > 1e6 ? `${fmt(v / 1e6, 2)} MB` : `${fmt(v, 0)} B`) : fmt(v, Math.abs(v) < 10 && v % 1 ? 2 : 0);
    $("#dp-windows").innerHTML = `<thead><tr>${cols.map((c) => `<th>${head[c]}</th>`).join("")}</tr></thead><tbody>${wins.slice().reverse().map((w) => `<tr class="${w.truth_label !== "benign" ? "flag" : ""}">${cols.map((c) => `<td>${fmtCell(c, w[c])}</td>`).join("")}</tr>`).join("")}</tbody>`;
  }

  // ------------------------------------------------------------------ incidents
  async function loadIncidents() {
    const list = await api(`/alerts?status=${state.incStatus}&limit=60`);
    const el = $("#incident-list");
    $("#incident-empty").style.display = list.length ? "none" : "block";
    $("#incident-empty").textContent = state.incStatus === "active" ? "> no active incidents. all devices match their dna." : "> nothing here yet.";
    el.innerHTML = list.map((i) => {
      const isNew = !state.seenInc.has(i.id) && !state.firstInc;
      state.seenInc.add(i.id);
      const feats = (i.top_features || []).map((f) => `<span>${esc(f.feature)} <b>${f.z > 0 ? "+" : ""}${fmt(f.z, 1)}σ</b></span>`).join("");
      const dur = (i.last_sim_t - i.start_sim_t) + 1;
      const acts = i.status === "resolved"
        ? `<button class="btn btn-ghost btn-sm" data-act="reopen" data-id="${i.id}">reopen</button>`
        : `${i.status === "open" ? `<button class="btn btn-ghost btn-sm" data-act="ack" data-id="${i.id}">acknowledge</button>` : ""}<button class="btn btn-ghost btn-sm" data-act="close" data-id="${i.id}">close</button>`;
      return `<article class="inc sev-${i.level} status-${i.status} ${isNew ? "enter" : ""}">
        <div class="inc-head"><div class="tag">#${i.id} · ${esc(i.status)} · ${simClock(i.start_sim_t)} · ${dur} min</div><span class="sev">${LVL[i.level]} ${fmt(i.peak_risk, 1)}</span></div>
        <h4>${esc(i.device_id)} · ${esc(i.suspected_cause)}</h4>
        <div class="meta">${esc(i.device_type)} · ${esc(i.location)} · ${i.window_count} alert windows</div>
        <div class="feats">${feats}</div>
        <div class="quote">→ ${esc(i.recommendation)}${i.note ? `<br><span class="muted">note: ${esc(i.note)}</span>` : ""}</div>
        <div class="inc-foot"><span class="mono-sm">ground truth: ${esc(i.truth_label)}</span><span class="acts">${acts}</span></div>
      </article>`;
    }).join("");
    state.firstInc = false;
  }
  $("#incident-list").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b) return;
    b.disabled = true;
    try {
      await api(`/alerts/${b.dataset.id}/ack`, { method: "POST", body: JSON.stringify({ action: b.dataset.act }) });
      toast(`incident #${b.dataset.id} → ${b.dataset.act === "ack" ? "acknowledged" : b.dataset.act === "close" ? "closed" : "reopened"}`);
      await Promise.all([loadIncidents(), loadStats()]);
    } catch (err) { toast(`error: ${err.message}`); b.disabled = false; }
  });

  // ------------------------------------------------------------------ attack modal
  function fillAttackSelect(devs) {
    $("#atk-device").innerHTML = devs.map((d) => `<option value="${esc(d.device_id)}">${esc(d.device_id)} · ${esc(d.device_type)}</option>`).join("");
  }
  async function refreshAttacks() {
    const a = await api("/attacks");
    if (!state.kinds.length) {
      state.kinds = a.kinds;
      $("#atk-kind").innerHTML = a.kinds.map((k) => `<option>${esc(k)}</option>`).join("");
    }
    const act = (a.attacks || []).filter((x) => x.remaining > 0);
    $("#active-attacks").innerHTML = act.length ? `<div class="tag">running / scheduled</div>${act.map((x) => `<div class="row"><span>${esc(x.kind)} → ${esc(x.device_id)} · ${x.remaining} min left</span><button type="button" class="btn btn-ghost btn-sm" data-stop="${esc(x.device_id)}">stop</button></div>`).join("")}` : "";
  }
  $("#open-attack").addEventListener("click", async () => {
    try { await refreshAttacks(); } catch (_) { /* shown on submit */ }
    if (state.selected) $("#atk-device").value = state.selected;
    $("#attack-modal").showModal();
  });
  $("#atk-kind").addEventListener("change", () => {
    const hints = { "Device spoofing": "A rogue node with smart-plug behaviour takes over this identity.", "False data injection": "Network traffic stays normal; only reported values change.", "Stuck sensor": "The reading freezes with zero variance (a fault, not an attack)." };
    $("#atk-hint").textContent = hints[$("#atk-kind").value] || "The rogue behaviour starts on the next simulated minute.";
  });
  $("#attack-form").addEventListener("submit", async (e) => {
    if (e.submitter && e.submitter.value === "cancel") return;
    e.preventDefault();
    const body = { device_id: $("#atk-device").value, kind: $("#atk-kind").value, minutes: +$("#atk-min").value };
    try {
      await api("/attacks", { method: "POST", body: JSON.stringify(body) });
      $("#attack-modal").close();
      toast(`> ${body.kind.toLowerCase()} injected on ${body.device_id} for ${body.minutes} sim-min`);
    } catch (err) { toast(`error: ${err.message}`); }
  });
  $("#active-attacks").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-stop]");
    if (!b) return;
    await api("/attacks/stop", { method: "POST", body: JSON.stringify({ device_id: b.dataset.stop }) });
    toast(`attack on ${b.dataset.stop} stopped`);
    setTimeout(refreshAttacks, 600);
  });

  // ------------------------------------------------------------------ device panel actions
  $("#dp-close").addEventListener("click", () => { state.selected = null; $("#device-panel").hidden = true; $$(".dev").forEach((b) => b.setAttribute("aria-pressed", "false")); });
  $("#dp-retrain").addEventListener("click", async () => {
    const id = state.selected;
    if (!id || !confirm(`Re-learn the behavioural baseline of ${id} from its recent benign windows?\nUse this after an approved firmware update.`)) return;
    try {
      const r = await api("/models/retrain", { method: "POST", body: JSON.stringify({ device_id: id, windows: 1440 }) });
      toast(`${id} baseline → v${r.retrained[0].model_version} (${r.retrained[0].n_windows} windows)`);
      state.fpCache = null;
    } catch (err) { toast(`retrain refused: ${err.message}`); }
  });

  // ------------------------------------------------------------------ evaluation (static)
  async function loadEvaluation() {
    try {
      const [ev, roc] = await Promise.all([api("/evaluation"), api("/evaluation/roc")]);
      const names = Object.keys(ev.anomaly);
      const best = "Ensemble (IF+AE+DNA)";
      $("#eval-table").innerHTML = `<thead><tr><th>detector</th><th>AUC</th><th>FPR</th><th>precision</th><th>recall</th><th>F1</th></tr></thead><tbody>${names.map((n) => {
        const m = ev.anomaly[n];
        return `<tr class="${n === best ? "best" : ""}"><td>${esc(n)}</td><td>${fmt(m.AUC, 3)}</td><td>${fmt(m.FPR * 100, 2)}%</td><td>${fmt(m.Precision_s, 3)}</td><td>${fmt(m.Recall_s, 3)}</td><td>${fmt(m.F1_s, 3)}</td></tr>`;
      }).join("")}</tbody>`;
      const grey = [C.pewter, C.steel, C.ash, C.fog, C.chalk];
      Plotly.newPlot("roc", names.map((n, i) => ({
        x: roc[n][0].map((v) => Math.max(v, 1e-5)), y: roc[n][1], type: "scatter", mode: "lines", name: n,
        line: { color: n === best ? C.ember : grey[i % grey.length], width: n === best ? 2 : 1 },
        hovertemplate: `${n}<br>FPR %{x:.4f} · TPR %{y:.3f}<extra></extra>`,
      })), baseLayout({ showlegend: true, legend: { font: { size: 10 }, orientation: "h", x: 0, y: -0.28, bgcolor: "rgba(0,0,0,0)" },
        xaxis: { type: "log", title: { text: "false-positive rate", font: { size: 10 } }, gridcolor: C.iron, range: [-5, 0] },
        yaxis: { title: { text: "true-positive rate", font: { size: 10 } }, gridcolor: C.iron, range: [0, 1.02] }, margin: { l: 48, r: 8, t: 8, b: 96 } }), PCFG);
      $("#episode-table").innerHTML = `<thead><tr><th>device</th><th>scenario</th><th>duration</th><th>detected</th><th>latency</th><th>window recall</th><th>IF</th><th>OC-SVM</th><th>LOF</th><th>AE</th><th>DNA</th></tr></thead><tbody>${ev.episodes.map((e) =>
        `<tr class="${e.detected ? "" : "flag"}"><td>${esc(e.device)}</td><td>${esc(e.attack)}</td><td>${e.duration_min} min</td><td>${e.detected ? "yes" : "missed"}</td><td>${e.latency_min ?? "—"}${e.latency_min ? " min" : ""}</td><td>${fmt(e.window_recall * 100, 1)}%</td>${["Isolation Forest", "One-Class SVM", "LOF", "Autoencoder", "Device DNA (Mahalanobis)"].map((k) => `<td class="${e[k] < 0.5 ? "dim" : ""}">${fmt(e[k] * 100, 0)}%</td>`).join("")}</tr>`).join("")}</tbody>`;
    } catch (err) {
      $("#eval-table").innerHTML = `<tbody><tr><td>&gt; ${esc(err.message)}</td></tr></tbody>`;
    }
  }

  // ------------------------------------------------------------------ segmented controls
  $$("[data-range]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-range]").forEach((x) => x.setAttribute("aria-selected", String(x === b)));
    state.heatRange = +b.dataset.range; loadHeatmap().catch(() => {});
  }));
  $$("[data-status]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-status]").forEach((x) => x.setAttribute("aria-selected", String(x === b)));
    state.incStatus = b.dataset.status; state.firstInc = true; loadIncidents().catch(() => {});
  }));
  $("#banner-close").addEventListener("click", () => { $("#banner").hidden = true; });

  // ------------------------------------------------------------------ main loop
  state.tick = 0;
  async function loop() {
    state.tick++;
    const jobs = [loadStats(), loadDevices(), loadTimeline(), loadIncidents()];
    if (state.tick % 5 === 1) jobs.push(loadHeatmap());
    if (state.selected) jobs.push(loadDevicePanel());
    if ($("#attack-modal").open) jobs.push(refreshAttacks());
    const res = await Promise.allSettled(jobs);
    const failed = res.filter((r) => r.status === "rejected");
    if (failed.length === res.length) { $("#live-state").classList.remove("on"); $("#live-text").textContent = "api offline"; }
    setTimeout(loop, state.period);
  }

  typewriter();
  arrowField();
  reveal();
  initBars();
  loadEvaluation();
  loop();
})();
