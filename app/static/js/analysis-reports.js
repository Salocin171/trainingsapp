// Analyse → Umfang (Wochen, Monate, Jahre je Sport + Jahresvergleich) und Rekorde (Bestleistungen).
// Daten: /api/analysis → volume, year_compare, records (app/reports.py).
import { tile } from "./charts.js";
import { escapeHtml, fmtDate, fmtNum, fmtTime, secToPace } from "./format.js";
import { SPORT_LABEL } from "./labels.js";
import { crosshair, fillTip, niceScale, placeTip } from "./analysis-svg.js";

const SPORTS = ["swim", "ride", "run", "row", "strength", "mobility", "other"];  // feste Reihenfolge = feste Farben
const UNITS = [["week", "Wochen"], ["month", "Monate"], ["year", "Jahre"]];
const METRICS = [["seconds", "Zeit"], ["meters", "Strecke"], ["tss", "TSS"]];
const SCOPES = [["all", "Alle Zeit"], ["year", "Letzte 365 Tage"], ["season", "Dieses Jahr"]];
const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];

let unit = "week", metric = "seconds", compareKey = "all", scope = "all";
let data = null;

const hours = (s) => `${fmtNum(Math.round(s / 360) / 10)} h`;
const km = (m) => (m >= 100000 ? `${Math.round(m / 1000)} km` : `${fmtNum(Math.round(m / 100) / 10)} km`);
const fmtMetric = (m, v) => (m === "seconds" ? hours(v) : m === "meters" ? km(v) : `${Math.round(v)}`);
const sportVar = (s) => `var(--${s})`;
const segmented = (name, options, value) => `<div class="segmented" role="radiogroup">${options.map(([v, label]) =>
  `<label><input type="radio" name="${name}" value="${v}" ${v === value ? "checked" : ""}><span>${label}</span></label>`).join("")}</div>`;

// --- Umfang -------------------------------------------------------------------------------------------------------

export function volumeTab(d) {
  data = d;
  if (!d.volume.year.some((y) => y.total.count)) {
    return `<div class="empty-note"><b>Noch keine Einheiten.</b><p>Sobald Aktivitäten geladen, hochgeladen oder von Hand
      eingetragen sind, stehen hier Zeit, Strecke und TSS je Woche, Monat und Jahr.</p></div>`;
  }
  return `
    <div class="an-controls">
      ${segmented("vol-unit", UNITS, unit)}
      ${segmented("vol-metric", METRICS, metric)}
    </div>
    <div id="vol-legend" class="chart-legend"></div>
    <div class="vol-chart" id="vol-chart"></div>
    <details class="small an-details"><summary>Als Tabelle</summary><div id="vol-table" class="table-scroll"></div></details>
    <h3>Jahresvergleich</h3>
    <div class="an-controls" id="cmp-sports"></div>
    <div class="tiles" id="cmp-tiles"></div>
    <div class="chart-legend" id="cmp-legend"></div>
    <div class="vol-chart" id="cmp-chart"></div>
    <p class="muted small">Zeit und TSS zählen alle Einheiten, die Strecke nur Ausdauer mit gemessener Strecke.
      Von Hand als erledigt markierte Workouts zählen mit ihrer geplanten Dauer.</p>`;
}

export function bindVolumeTab(root) {
  if (!root.querySelector("#vol-chart")) return;
  root.querySelectorAll('input[name="vol-unit"]').forEach((i) => (i.onchange = () => { unit = i.value; drawVolume(root); }));
  root.querySelectorAll('input[name="vol-metric"]').forEach((i) => (i.onchange = () => {
    metric = i.value; drawVolume(root); drawCompare(root);
  }));
  drawVolume(root);
  drawCompare(root);
}

function drawVolume(root) {
  const periods = data.volume[unit];
  const used = SPORTS.filter((s) => periods.some((p) => p.sports[s]?.[metric]));
  const per = { week: "Woche", month: "Monat", year: "Jahr" }[unit];
  root.querySelector("#vol-legend").innerHTML = `<b class="unit-note">${{ seconds: "Stunden", meters: "Kilometer", tss: "TSS" }[metric]} je ${per}</b>`
    + used.map((s) => `<span><i class="box" style="background:${sportVar(s)}"></i>${SPORT_LABEL[s]}</span>`).join("");
  const box = root.querySelector("#vol-chart");
  const W = Math.max(300, box.clientWidth);  // 1:1 in Pixeln
  const H = W < 560 ? 200 : 240, L = 40, R = 8, T = 14, B = 24;
  const n = periods.length;
  const div = metric === "seconds" ? 3600 : metric === "meters" ? 1000 : 1;  // Achse in h bzw. km
  const scale = niceScale(0, Math.max(1, ...periods.map((p) => (p.total[metric] || 0) / div)), 4);
  const sy = (v) => T + (1 - v / div / scale.max) * (H - T - B);
  const slot = (W - L - R) / n, bw = Math.min(44, slot * 0.62);
  let out = "";
  for (const v of scale.ticks) {
    out += `<line class="grid" x1="${L}" x2="${W - R}" y1="${sy(v * div)}" y2="${sy(v * div)}"/>
      <text class="tick" x="${L - 6}" y="${sy(v * div) + 4}" text-anchor="end">${fmtNum(v)}</text>`;
  }
  const every = Math.ceil(n / Math.max(4, Math.floor((W - L) / 52)));  // Beschriftung nur, wo Platz ist
  periods.forEach((p, i) => {
    const x = L + slot * i + (slot - bw) / 2;
    let y = sy(0);
    let segs = "";
    const parts = used.filter((s) => p.sports[s]?.[metric]);
    parts.forEach((s, k) => {
      const h = sy(0) - sy(p.sports[s][metric]);
      const gap = k < parts.length - 1 && h > 3 ? 2 : 0;  // 2 px Abstand zwischen Segmenten
      y -= h;
      segs += `<rect x="${x}" y="${y}" width="${bw}" height="${Math.max(0, h - gap)}" rx="${k === parts.length - 1 ? 3 : 0}" fill="${sportVar(s)}"/>`;
    });
    out += `<g class="bar${p.current ? " current" : ""}" data-i="${i}" tabindex="0">${segs}
      <rect class="hit" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}"/></g>`;
    if (i % every === 0 || p.current) out += `<text class="tick${p.current ? " now" : ""}" x="${x + bw / 2}" y="${H - 7}" text-anchor="middle">${p.label}</text>`;
  });
  box.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Umfang je Zeitraum">${out}</svg><div class="chart-tip" hidden></div>`;
  const tip = box.querySelector(".chart-tip"), svg = box.querySelector("svg");
  const show = (g) => {
    const p = periods[Number(g.dataset.i)];
    fillTip(tip, {
      title: `${p.label}${p.current ? " (läuft)" : ""} · ${fmtDate(p.start)}–${fmtDate(p.end)}`,
      rows: [...used.filter((s) => p.sports[s]?.[metric]).reverse().map((s) => [fmtMetric(metric, p.sports[s][metric]), SPORT_LABEL[s], sportVar(s)]),
        [fmtMetric(metric, p.total[metric]), `gesamt · ${p.total.count} Einheiten`]],
    });
    const r = g.getBoundingClientRect(), b = box.getBoundingClientRect();
    placeTip(box, tip, r.left - b.left + r.width / 2, r.top - b.top + r.height / 3);
  };
  svg.querySelectorAll("g.bar").forEach((g) => {
    g.addEventListener("pointerenter", () => show(g));
    g.addEventListener("focus", () => show(g));
  });
  svg.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && (tip.hidden = true));
  svg.addEventListener("focusout", () => (tip.hidden = true));

  const cols = SPORTS.filter((s) => periods.some((p) => p.sports[s]?.count));
  root.querySelector("#vol-table").innerHTML = `<table class="an-table">
    <thead><tr><th>Zeitraum</th><th>Gesamt</th>${cols.map((s) => `<th>${SPORT_LABEL[s]}</th>`).join("")}</tr></thead>
    <tbody>${periods.slice().reverse().map((p) => `<tr><td>${p.label}</td><td><b>${fmtMetric(metric, p.total[metric])}</b></td>
      ${cols.map((s) => `<td>${p.sports[s] ? fmtMetric(metric, p.sports[s][metric]) : "–"}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function drawCompare(root) {
  const c = data.year_compare;
  if (!c.cumulative[compareKey]) compareKey = "all";
  const sports = SPORTS.filter((s) => c.sports.includes(s) && (metric !== "meters" || ["swim", "ride", "run", "row"].includes(s)));
  if (!sports.includes(compareKey)) compareKey = "all";
  const holder = root.querySelector("#cmp-sports");
  holder.innerHTML = sports.length > 1 ? segmented("cmp-key", [["all", "Alle"], ...sports.map((s) => [s, SPORT_LABEL[s]])], compareKey) : "";
  holder.querySelectorAll("input").forEach((i) => (i.onchange = () => { compareKey = i.value; drawCompare(root); }));

  const [ly, y] = c.years;
  const [before, now] = c.to_date[compareKey][metric];
  const full = c.full_last_year[compareKey][metric];
  const diff = before ? Math.round((now / before - 1) * 100) : null;
  const today = new Date();
  const sameDay = `${today.getDate()}. ${MONTHS[today.getMonth()]}`;
  root.querySelector("#cmp-tiles").innerHTML = [
    tile(`${y} bis heute`, fmtMetric(metric, now)),
    tile(`${ly} bis ${sameDay}`, fmtMetric(metric, before)),
    tile("Unterschied", diff == null ? null : `${diff > 0 ? "+" : diff < 0 ? "−" : "±"}${Math.abs(diff)} %`,
      before ? `${now >= before ? "mehr" : "weniger"} als im Vorjahr zur selben Zeit` : "im Vorjahr nichts bis zu diesem Tag"),
    tile(`${ly} gesamt`, fmtMetric(metric, full)),
  ].join("");
  root.querySelector("#cmp-legend").innerHTML = `<span><i style="background:var(--muted)"></i>${ly}</span>
    <span><i style="background:var(--accent)"></i>${y}</span>`;

  const [lastList, thisList] = c.cumulative[compareKey][metric];
  const box = root.querySelector("#cmp-chart");
  const W = Math.max(300, box.clientWidth);
  const H = W < 560 ? 190 : 230, L = 40, R = 12, T = 14, B = 24, days = 366;
  const div = metric === "seconds" ? 3600 : metric === "meters" ? 1000 : 1;
  const scale = niceScale(0, Math.max(1, (lastList.at(-1) || 0) / div, (thisList.at(-1) || 0) / div), 4);
  const sx = (i) => L + (i / (days - 1)) * (W - L - R);
  const sy = (v) => T + (1 - v / div / scale.max) * (H - T - B);
  const poly = (list, cls) => `<polyline class="${cls}" points="${list.map((v, i) => `${sx(i).toFixed(1)},${sy(v).toFixed(1)}`).join(" ")}"/>`;
  let out = "";
  for (const v of scale.ticks) out += `<line class="grid" x1="${L}" x2="${W - R}" y1="${sy(v * div)}" y2="${sy(v * div)}"/><text class="tick" x="${L - 6}" y="${sy(v * div) + 4}" text-anchor="end">${fmtNum(v)}</text>`;
  MONTHS.forEach((m, k) => {
    if (W < 560 && k % 2) return;  // schmal: jeden zweiten Monat
    const doy = Math.round((Date.UTC(y, k, 1) - Date.UTC(y, 0, 1)) / 864e5);
    out += `<text class="tick" x="${sx(doy + 14)}" y="${H - 7}" text-anchor="middle">${m}</text>`;
  });
  out += poly(lastList, "l-last") + poly(thisList, "l-this");
  box.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Jahresvergleich kumuliert">${out}<g class="hover"></g></svg><div class="chart-tip" hidden></div>`;
  crosshair(box, {
    width: W, height: H, count: Math.max(lastList.length, thisList.length), xAt: sx, top: T, bottom: H - B,
    dots: (i) => [lastList[i] != null && [sy(lastList[i]), "var(--muted)"], thisList[i] != null && [sy(thisList[i]), "var(--accent)"]].filter(Boolean),
    tip: (i) => {
      const day = new Date(Date.UTC(y, 0, 1 + i));
      return {
        title: `bis ${day.getUTCDate()}. ${MONTHS[day.getUTCMonth()]}`,
        rows: [thisList[i] != null && [fmtMetric(metric, thisList[i]), String(y), "var(--accent)"],
          lastList[i] != null && [fmtMetric(metric, lastList[i]), String(ly), "var(--muted)"]].filter(Boolean),
      };
    },
  });
}

// --- Rekorde ------------------------------------------------------------------------------------------------------

// Tempo passend zur Sportart
function pace(sport, seconds, meters) {
  if (sport === "ride") return `${fmtNum(Math.round((meters / seconds) * 36) / 10)} km/h`;
  const per = { run: 1000, swim: 100, row: 500 }[sport];
  return `${secToPace((seconds / meters) * per)} /${per === 1000 ? "km" : `${per} m`}`;
}

export function recordsTab(d) {
  data = d;
  return `<div class="an-controls">${segmented("rec-scope", SCOPES, scope)}</div><div id="rec-body"></div>`;
}

export function bindRecordsTab(root) {
  const body = root.querySelector("#rec-body");
  if (!body) return;
  root.querySelectorAll('input[name="rec-scope"]').forEach((i) => (i.onchange = () => { scope = i.value; body.innerHTML = recordsBody(data.records[scope]); }));
  body.innerHTML = recordsBody(data.records[scope]);
}

const when = (e) => `${fmtDate(e.date, { day: "2-digit", month: "2-digit", year: "2-digit" })}${e.name ? ` · ${escapeHtml(e.name)}` : ""}`;

function recordsBody(r) {
  const sports = SPORTS.filter((s) => r.sports[s]);
  if (!sports.length) {
    return `<div class="empty-note"><b>Keine Ausdauereinheiten in diesem Zeitraum.</b>
      <p>Rekorde entstehen aus Dauer, Strecke und TSS deiner Schwimm-, Rad-, Lauf- und Rudereinheiten.</p></div>`;
  }
  const bw = r.best_week, top = (list) => list?.[0];
  let html = `<div class="tiles">
    ${tile("Höchste Fitness (CTL)", r.peak_ctl ? Math.round(r.peak_ctl.ctl) : null, r.peak_ctl ? fmtDate(r.peak_ctl.date, { day: "2-digit", month: "2-digit", year: "numeric" }) : "")}
    ${tile("Größte Woche", top(bw.hours) ? hours(top(bw.hours).seconds) : null, top(bw.hours) ? `ab ${fmtDate(top(bw.hours).date, { day: "2-digit", month: "2-digit", year: "2-digit" })}` : "")}
    ${tile("Meiste TSS in einer Woche", top(bw.tss)?.tss, top(bw.tss) ? `ab ${fmtDate(top(bw.tss).date, { day: "2-digit", month: "2-digit", year: "2-digit" })}` : "")}
  </div>`;
  for (const s of sports) {
    const x = r.sports[s];
    html += `<section class="rec-sport" style="--sport:${sportVar(s)}">
      <h3><i class="dot" style="background:var(--sport)"></i>${SPORT_LABEL[s]}</h3>
      <div class="tiles">
        ${tile("Längste Einheit", top(x.longest) ? fmtTime(top(x.longest).seconds) : null, top(x.longest) ? when(top(x.longest)) : "")}
        ${tile("Weiteste Strecke", top(x.farthest) ? km(top(x.farthest).meters) : null, top(x.farthest) ? when(top(x.farthest)) : "")}
        ${tile("Höchster TSS", top(x.max_tss)?.tss, top(x.max_tss) ? when(top(x.max_tss)) : "")}
      </div>`;
    if (x.best_distances.length) {
      html += `<div class="table-scroll"><table class="an-table rec-table">
        <thead><tr><th>Strecke</th><th>Zeit</th><th>Tempo</th><th>Einheit</th></tr></thead><tbody>
        ${x.best_distances.map((b) => b.entries.map((e, k) => `<tr class="${k ? "minor" : ""}">
          <td>${k ? "" : b.label}</td><td><b>${fmtTime(e.seconds)}</b></td><td>${pace(s, e.seconds, b.meters)}</td>
          <td>${when(e)}${e.race ? ' <span class="badge">Wettkampf</span>' : ""}
            ${e.meters_done !== b.meters ? `<span class="muted">(${km(e.meters_done)})</span>` : ""}</td></tr>`).join("")).join("")}
        </tbody></table></div>`;
    }
    if (x.power?.length) {
      html += `<div class="table-scroll"><table class="an-table rec-table">
        <thead><tr><th>Dauer</th><th>Leistung</th><th></th><th>Einheit</th></tr></thead><tbody>
        ${x.power.map((p) => p.entries.map((e, k) => `<tr class="${k ? "minor" : ""}"><td>${k ? "" : p.label}</td>
          <td><b>${e.watts} W</b></td><td></td><td>${when(e)}</td></tr>`).join("")).join("")}
        </tbody></table></div>`;
    }
    html += "</section>";
  }
  return `${html}<p class="muted small">Zeiten über Standardstrecken: Einheiten, die bis zu 10 % länger waren, mit ihrem
    Ø-Tempo auf die Strecke umgerechnet – ohne Sekundendaten gibt es keine echten Teilstrecken. Leistung je Dauer nur
    aus Garmin-Radeinheiten. Je Wert die besten drei.</p>`;
}
