// Analyse → Leistung: geschätzte Schwelle mit Bandbreite, Tipps und Prognose, Puls bei gleichem Tempo gegen die Vorperiode,
// Effizienz und die Kennzahlen von Garmin.
import { dots, legend, niceScale, plot, polyline, segmented, tile, timeline } from "./charts.js";
import { state } from "./core.js";
import { escapeHtml, fmtDate, fmtNum, fmtSpan, fmtTime, secToPace } from "./format.js";
import { icon } from "./icons.js";
import { SPORT_LABEL, sportVar } from "./labels.js";
import { openSheet } from "./sheet.js";

const NAMES = { run: ["Schwellenpace", "Pace und Puls"], row: ["Schwellenpace", "Pace und Puls"], ride: ["Schwellenleistung", "Leistung und Puls"] };
const UNIT = { run: "/km", row: "/500 m", ride: "W" };
const value = (sport, v) => (sport === "ride" ? `${Math.round(v)} W` : `${secToPace(v)} ${UNIT[sport]}`);
const axis = (sport) => (sport === "ride" ? (v) => String(v) : secToPace);
let efSport = "run";

export function performanceTab(root, ctx) {
  const list = ["run", "ride", "row"].filter((s) => ctx.data.performance[s]);
  root.innerHTML = list.map((s) => `<h2 class="an-section sport-${s}">${icon(s)}${SPORT_LABEL[s]}</h2>
      <section class="card" data-card="threshold" data-sport="${s}"></section><section class="card" data-card="pulse" data-sport="${s}"></section>`).join("")
    || `<section class="card full empty-note"><b>Für eine Schätzung deiner Schwelle fehlen noch Einheiten.</b>
      <p>Nötig sind 3 gleichmäßige Einheiten in 9 Wochen mit Puls und Tempo oder Watt, je mindestens 5 Minuten am Stück.
        Die Verläufe lädt die App nach und nach beim Import.</p></section>`;
  list.forEach((s) => {
    threshold(root.querySelector(`[data-card="threshold"][data-sport="${s}"]`), s, ctx.data.performance[s].threshold, ctx.data.window);
    // Prognosezeiten machen die linke Karte höher, das Pulsdiagramm daneben gleicht es aus
    pulse(root.querySelector(`[data-card="pulse"][data-sport="${s}"]`), s, ctx.data.performance[s].pulse, ctx.data.window, ctx.data.performance[s].threshold?.predictions ? 325 : 240);
  });
  if (!ctx.extra) return root.insertAdjacentHTML("beforeend", `<p class="an-wait muted full">Lade Effizienz und Kennzahlen …</p>`);
  if (ctx.extra.error) return root.insertAdjacentHTML("beforeend", `<section class="card full empty-note"><b>Effizienz und Kennzahlen fehlen gerade.</b><p>${escapeHtml(ctx.extra.error)}</p></section>`);
  const ef = Object.entries(ctx.extra.efficiency).filter(([s, e]) => e.points.length && ctx.data.sports.selected.includes(s)).map(([s]) => s);
  if (ef.length) {
    root.insertAdjacentHTML("beforeend", `<h2 class="an-section">Entwicklung</h2><section class="card full" id="card-ef"></section>`);
    efficiency(root.querySelector("#card-ef"), ctx, ef);
  }
  if (ctx.extra.garmin || state.connected?.garmin) {
    root.insertAdjacentHTML("beforeend", `<section class="card full" id="card-garmin"></section>`);
    garmin(root.querySelector("#card-garmin"), ctx);
  }
}

// --- Schwelle

const HELP = `<p>Jede gleichmäßige Einheit verrät, zu welcher Schwelle ihr Tempo (oder ihre Watt) und ihr Puls zusammenpassen. Je näher
    der Puls an deiner Laktatschwelle lag, desto mehr zählt die Einheit. Ältere Einheiten verlieren alle 3 Wochen die Hälfte ihres Gewichts.</p>
  <p>Das helle Band zeigt, wie sicher die Schätzung ist: Mit etwa 80 % Wahrscheinlichkeit liegt deine Schwelle darin.</p>
  <p>Die Schätzung ändert nichts an deinen Einstellungen. Einen gemessenen Wert trägst du unter Zonen ein.</p>`;

function threshold(card, sport, t, w) {
  const [title] = NAMES[sport];
  if (!t) {
    card.innerHTML = `<div class="card-head"><h3>${title}</h3></div><p class="muted">Noch zu wenig vergleichbare Einheiten. Nötig sind 3 gleichmäßige
      Einheiten in 9 Wochen, bei denen dein Puls mindestens in Zone 2 lag.</p>`;
    return;
  }
  const now = t.points.at(-1), first = t.points[0], diff = Math.round(now.value - first.value);
  const better = sport === "ride" ? diff > 0 : diff < 0;
  const trend = !diff || t.points.length < 2 ? "" : sport === "ride" ? `${Math.abs(diff)} W ${better ? "mehr" : "weniger"} als am ${fmtDate(first.date)}`
    : `${Math.abs(diff)} s ${better ? "schneller" : "langsamer"} als am ${fmtDate(first.date)}`;
  const n = t.tips.length;
  card.innerHTML = `<div class="card-head"><h3>${title}</h3>
      ${n ? `<button class="tips">${icon("tip")}${n} ${n === 1 ? "Tipp" : "Tipps"}</button>` : ""}
      <button class="icon help" title="Wie wird geschätzt?" aria-label="Wie wird geschätzt?">${icon("help")}</button></div>
    <p class="figure"><b>${sport === "ride" ? now.value : secToPace(now.value)}</b> ${UNIT[sport]}
      <span class="muted">zwischen ${axis(sport)(now.slow)} und ${axis(sport)(now.fast)}${trend ? `, ${trend}` : ""}</span></p>
    <div class="plot"></div>
    ${t.predictions ? `<h4>Prognostizierte Zeiten</h4><div class="tiles four">${t.predictions.map((p) => tile(p.label, fmtTime(p.seconds), `${secToPace(p.pace)} /km`)).join("")}</div>` : ""}`;
  timeline(card.querySelector(".plot"), {
    label: `${title} im Verlauf`, format: axis(sport), pace: sport !== "ride", start: w.start, end: w.end, height: t.predictions ? 220 : 270,
    band: t.points.map((p) => ({ date: p.date, lo: p.slow, hi: p.fast })),
    series: [{ name: `${UNIT[sport]} geschätzt`, color: sportVar(sport), cls: "line strong", points: t.points }],
    refs: t.setting ? [{ value: t.setting, label: `eingestellt ${axis(sport)(t.setting)}` }] : [],
  });
  card.querySelector(".help").onclick = () => openSheet("So entsteht die Schätzung", HELP);
  const tips = card.querySelector(".tips");
  if (tips) tips.onclick = () => openSheet("Tipps", `<ul class="tip-list">${t.tips.map((x) => `<li>${icon("tip")}<span><b>${escapeHtml(x.title)}</b>${escapeHtml(x.text)}</span></li>`).join("")}</ul>`);
}

// --- Puls bei gleichem Tempo

function pulse(card, sport, p, w, height) {
  const [, title] = NAMES[sport];
  if (!p) {
    card.innerHTML = `<div class="card-head"><h3>${title}</h3></div><p class="muted">Dafür fehlen im Zeitraum noch gleichmäßige Minuten in mindestens
      drei verschiedenen ${sport === "ride" ? "Wattbereichen" : "Tempi"}.</p>`;
    return;
  }
  const same = sport === "ride" ? "gleichen Watt" : "gleichem Tempo", d = p.delta == null ? null : Math.round(p.delta);
  const text = d == null ? "" : !d ? `Bei ${same} ist dein Puls so hoch wie in der Vorperiode.`
    : `Bei ${same} schlägt dein Herz im Schnitt ${Math.abs(d)}-mal pro Minute ${d < 0 ? "langsamer" : "schneller"} als in der Vorperiode.`;
  const color = sportVar(sport), all = [...p.current, ...p.previous], xs = all.map((q) => q.x), hr = all.map((q) => q.hr);
  const lo = Math.min(...xs), hi = Math.max(...xs), ride = sport === "ride";
  const scale = niceScale(lo, hi, card.clientWidth < 480 ? 4 : 6, !ride);
  const classes = [...new Set(xs)].sort((a, b) => (ride ? a - b : b - a));
  const at = (list, x) => list.find((q) => q.x === x);
  card.innerHTML = `<div class="card-head"><h3>${title}</h3></div>
    <p class="figure-text">${text}</p><p class="axis-title">Schläge pro Minute</p><div class="plot"></div>
    ${legend([[color, `Aktuell (${fmtSpan(w.start, w.end)})`, "line"], ...(p.previous.length ? [["var(--other)", `Vorperiode (${fmtSpan(p.previous_start, p.previous_end)})`, "line dashed"]] : [])])}`;
  plot(card.querySelector(".plot"), {
    height, label: `Puls je ${ride ? "Leistung" : "Pace"}`, x: ride ? [lo, hi] : [hi, lo],  // schnell rechts
    y: { ...niceScale(Math.min(...hr), Math.max(...hr)) }, xTicks: scale.ticks.filter((v) => v >= lo && v <= hi).sort((a, b) => (ride ? a - b : b - a)).map((v) => [v, ride ? `${v} W` : secToPace(v)]),
    content: (f) => polyline(p.previous.map((q) => [q.x, q.hr]), f, "line dashed", "var(--other)") + polyline(p.current.map((q) => [q.x, q.hr]), f, "line strong", color)
      + dots(p.current.map((q) => [q.x, q.hr]), f, color, 3),
    hover: {
      xs: classes, dots: (i) => [[at(p.current, classes[i])?.hr, color], [at(p.previous, classes[i])?.hr, "var(--other)"]],
      tip: (i) => ({ title: `bei ${value(sport, classes[i])}`, rows: [["current", "aktuell", color], ["previous", "Vorperiode", "var(--other)"]]
        .map(([k, name, c]) => [at(p[k], classes[i]), name, c]).filter(([q]) => q).map(([q, name, c]) => [`${Math.round(q.hr)} bpm`, `${name}, ${q.minutes} min`, c]) }),
    },
  });
}

// --- Effizienz: Watt bzw. Tempo bei gleichem Puls

const median = (list) => { const a = [...list].sort((x, y) => x - y), m = a.length >> 1; return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2; };

function efficiency(card, ctx, sports) {
  if (!sports.includes(efSport)) efSport = sports[0];
  const e = ctx.extra.efficiency[efSport], w = ctx.data.window, run = efSport === "run";
  const shown = run ? (v) => 60000 / v : (v) => v, format = run ? secToPace : (v) => String(Math.round(v));  // Laufen: m/min → s/km
  const points = e.points.map((p) => ({ date: p.date, value: shown(p.at_ref), tip: `${run ? "/km" : "W"}, ${p.name}${p.note ? ` (${p.note})` : ""}` }));
  // gleitender Median über 28 Tage, nur wo mindestens 3 Einheiten im Fenster liegen, sonst Lücke
  const trend = [];
  let gap = false;
  for (const p of points) {
    const t = Date.parse(p.date), near = points.filter((q) => { const u = Date.parse(q.date); return u <= t && u > t - 28 * 864e5; });
    if (near.length < 3) { gap = true; continue; }
    trend.push({ date: p.date, value: median(near.map((q) => q.value)), gap, tip: `${run ? "/km" : "W"} im Schnitt der letzten 28 Tage` });
    gap = false;
  }
  const inside = (list) => list.filter((p) => p.date >= w.start && p.date <= w.end), excluded = inside(e.excluded || []).reverse();
  card.innerHTML = `<div class="card-head"><h3>Effizienz: ${run ? "Tempo" : "Watt"} bei ${e.ref_hr} Schlägen pro Minute</h3>
      ${sports.length > 1 ? segmented("ef-sport", sports.map((s) => [s, SPORT_LABEL[s]]), efSport, "Sportart") : ""}</div>
    <p class="figure-text">${e.trend == null ? `Für einen Trend fehlen Einheiten: ${e.n_recent} in den letzten 28 Tagen, ${e.n_before} davor, nötig sind je 3.`
      : `In den letzten 28 Tagen ${e.trend > 0 ? `${fmtNum(e.trend)} % mehr` : e.trend < 0 ? `${fmtNum(-e.trend)} % weniger` : "gleich viel"} ${run ? "Tempo" : "Watt"} bei gleichem Puls als davor.`}
      Steigt der Wert, wächst deine Grundlage.</p>
    <div class="plot"></div>
    ${legend([[sportVar(efSport), "einzelne Einheiten", "round"], ["var(--text)", "Median über 28 Tage", "line"]])}
    <details class="an-details"><summary>Welche Einheiten zählen?</summary><ul class="plain">
      <li>Jede Einheit wird auf deinen Referenzpuls umgerechnet, den Median deiner Einheiten. So misst der Wert die Form, nicht die Intensität.</li>
      ${run ? "<li>30 bis 90 min, draußen, kein Koppellauf.</li>"
        : `<li>45 min bis 3 h, ${e.np_range ? `${e.np_range[0]} bis ${e.np_range[1]} W` : "45 bis 80 % der FTP"} gewichtete Leistung, gleichmäßig gefahren.</li>`}
      <li>Höchstens 10 % in Zone 4 und 5, gleichmäßiger Puls, keine Intervalle, kein Wettkampf, nicht über 28 °C.</li></ul></details>
    ${excluded.length ? `<details class="an-details"><summary>Nicht gezählt (${excluded.length})</summary><div class="table-scroll"><table class="an-table">
      ${excluded.map((x) => `<tr><td>${fmtDate(x.date)}</td><td>${escapeHtml(x.name)}</td><td class="muted">${escapeHtml(x.reason)}</td></tr>`).join("")}</table></div></details>` : ""}`;
  timeline(card.querySelector(".plot"), {
    label: "Effizienz im Verlauf", format, pace: run, start: w.start, end: w.end, height: 240,
    series: [{ name: run ? "/km" : "W", color: sportVar(efSport), dots: 4, line: false, points: inside(points) }, { name: "Median", color: "var(--text)", points: inside(trend) }],
  });
  card.querySelectorAll('[name="ef-sport"]').forEach((r) => (r.onchange = () => { efSport = r.value; efficiency(card, ctx, sports); }));
}

// --- Kennzahlen von Garmin

function garmin(card, ctx) {
  const { garmin: g, garmin_error: error, garmin_at: at, garmin_due: due } = ctx.extra, s = state.settings;
  const head = `<div class="card-head"><h3>Kennzahlen von Garmin</h3><button class="icon" data-act="refresh" title="Neu laden" aria-label="Garmin-Kennzahlen neu laden">${icon("refresh")}</button></div>`;
  if (!g) card.innerHTML = `${head}<p class="muted">${due ? "Lade Kennzahlen von Garmin …" : `Gerade nicht zu laden${error ? `: ${escapeHtml(error)}` : "."}`}</p>`;
  else {
    const st = g.training_status, pred = g.race_predictions || {};
    const races = [["5K", "5 km"], ["10K", "10 km"], ["HalfMarathon", "Halbmarathon"], ["Marathon", "Marathon"]].filter(([k]) => pred[k]);
    const chart = (id, title, note = "") => `<div><h4>${title}</h4>${note ? `<p class="muted small">${note}</p>` : ""}<div class="plot" data-plot="${id}"></div></div>`;
    const vo2 = g.vo2max_series || [];
    card.innerHTML = `${head}<div class="tiles">
        ${st ? tile("Trainingsstatus", escapeHtml(st.label), `akut ${st.acute_load}, chronisch ${st.chronic_load}`) : ""}
        ${g.vo2max?.run ? tile("VO2max Laufen", fmtNum(g.vo2max.run.toFixed(1))) : ""}${g.vo2max?.ride ? tile("VO2max Rad", fmtNum(g.vo2max.ride.toFixed(1))) : ""}
        ${g.endurance?.current ? tile("Endurance Score", g.endurance.current) : ""}
        ${g.heat_acclimation != null ? tile("Hitzeanpassung", `${g.heat_acclimation} %`) : ""}
        ${g.css ? tile("CSS Schwimmen", `${secToPace(g.css.css)} <small>/100 m</small>`, `vom ${fmtDate(g.css.at.slice(0, 10))}${s.css ? `, eingestellt ${secToPace(s.css)}` : ""}`) : ""}
        ${races.map(([k, label]) => tile(`Prognose ${label}`, fmtTime(pred[k]))).join("")}</div>
      <details class="an-details"><summary>Verläufe</summary><div class="plots">
        ${chart("vo2", "VO2max")}${g.endurance?.series?.length ? chart("endurance", "Endurance Score") : ""}
        ${g.ftp_series?.length ? chart("ftp", "FTP Rad", "aus Tests, automatischer Erkennung und Änderungen") : ""}</div></details>
      <p class="muted small">Stand ${at ? new Date(at).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "unbekannt"}, wird ${due ? "gerade aktualisiert" : "6 Stunden zwischengespeichert"}.</p>`;
    const draw = () => {
      const box = (id) => card.querySelector(`[data-plot="${id}"]`);
      timeline(box("vo2"), { label: "VO2max im Verlauf", height: 180, format: (v) => fmtNum(Math.round(v * 10) / 10), series: ["run", "ride"].map((k) => ({
        name: SPORT_LABEL[k], color: sportVar(k), points: vo2.filter((p) => p[k]).map((p) => ({ date: p.date, value: p[k] })) })) });
      if (box("endurance")) timeline(box("endurance"), { label: "Endurance Score im Verlauf", height: 180, series: [{ name: "Endurance Score", color: "var(--accent)", dots: 3.5, points: g.endurance.series }] });
      if (box("ftp")) timeline(box("ftp"), { label: "FTP im Verlauf", height: 180, refs: s.ftp ? [{ value: s.ftp, label: `eingestellt ${s.ftp} W` }] : [],
        series: [{ name: "Watt", color: sportVar("ride"), dots: 3.5, line: false, points: g.ftp_series }] });
    };
    card.querySelector("details").ontoggle = (ev) => ev.target.open && draw();  // erst zeichnen, wenn die Breite bekannt ist
  }
  card.querySelector('[data-act="refresh"]').onclick = (e) => { e.currentTarget.disabled = true; ctx.refreshGarmin(); };
}
