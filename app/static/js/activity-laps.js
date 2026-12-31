// Abschnitte einer Aktivität im Aktivitätsdialog: Intervalle mit Zwischenzeit, Pace/Leistung, Puls und Ziel aus dem Plan.
// Spalten je Sport: Laufen Pace (GAP), Rad Watt, Rudern Split/500 m, Schwimmen Pace/100 m mit SWOLF. Spalte „Puls“:
// passt der Puls zur Watt-/Tempozone (ab 3 min)? Darüber der Ø Puls je Abschnitt als Säulen. Daten: GET /api/activities/{id}/laps.
import { barTips, legend, niceScale, plot } from "./charts.js";
import { api, meta, state } from "./core.js";
import { escapeHtml, fmtNum, fmtTime } from "./format.js";
import { sportVar, ZONE_COLORS } from "./labels.js";
import { zoneOf } from "./workout.js";

const KIND = {
  warmup: { run: "Einlaufen", ride: "Einfahren", swim: "Einschwimmen" },
  cooldown: { run: "Auslaufen", ride: "Ausfahren", swim: "Ausschwimmen" },
  recovery: { run: "Trabpause", ride: "Erholung", swim: "Pause", row: "Erholung" },
  interval: "Intervall", steady: "Konstant", rest: "Pause", extra: "Danach",
};
const SOURCE_NOTE = {
  steps: "Abschnitte aus dem Workout auf der Uhr",
  plan: "Nach den Schritten des Plans geschnitten (ab Start der Aufzeichnung)",
  splits: "Hier gibt es nur eine Runde, die Abschnitte sind aus dem Verlauf geschnitten",
  laps: "Runden wie aufgezeichnet",
};
let token = 0;

// --- Formate

const per = (sport) => ({ swim: 100, row: 500 }[sport] || 1000);
export function pace(speed, sport) {
  if (!speed) return "–";
  if (sport === "ride") return `${fmtNum((speed * 3.6).toFixed(1))} km/h`;
  const sec = Math.round(per(sport) / speed);
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}
export const paceUnit = (sport) => ({ swim: "/100 m", row: "/500 m", ride: "" }[sport] ?? "/km");
// Puls passt zur Watt-/Tempozone? ✓ oder „Z3 statt Z2“
const hrCheck = (s) => (!s.hr_check ? "" : s.hr_check.fits ? "✓"
  : `Z${s.hr_check.measured}${s.hr_check.measured !== s.hr_check.expected ? ` statt Z${s.hr_check.expected}` : ""}`);
const num = (v, unit = "") => (v ? `${Math.round(v)}${unit}` : "–");
const dist = (m) => (!m ? "–" : m >= 1000 ? `${fmtNum((m / 1000).toFixed(2))} km` : `${Math.round(m)} m`);

function targetText(t, sport) {
  if (!t) return "";
  if (t.type === "power") return `${Math.round(t.low)}–${Math.round(t.high)} W`;
  if (t.type === "hr") return `${Math.round(t.low)}–${Math.round(t.high)} bpm`;
  return `${pace(t.high, sport)}–${pace(t.low, sport)}${paceUnit(sport)}`;  // schneller (hohe Geschwindigkeit) zuerst
}

function nameOf(s, sport, i) {
  const k = KIND[s.kind];
  let text = typeof k === "object" ? k[sport] || k.run : k;
  if (s.to) text = `bis ${fmtNum(Math.round(s.to / 100) / 10)} km`;  // aus dem Verlauf geschnitten
  else if (!text) {  // Runden ohne Workout: Schwimmserie nach Strecke, sonst durchnummeriert
    text = sport === "swim" ? `${Math.round(s.distance)} m${s.stroke ? ` ${s.stroke}` : ""}` : `Runde ${i + 1}`;
  } else if (sport === "swim" && s.kind !== "rest" && s.distance) {
    text += ` ${Math.round(s.distance)} m`;
  }
  return text;
}
const label = (s, sport, i) => `${escapeHtml(nameOf(s, sport, i))}${s.rep ? ` <span class="muted">${s.rep}</span>` : ""}`;

// --- Tabelle: Spalten je Sport; die Spalte des Ziels (Pace, Watt oder Puls) wird grün/orange markiert

function columns(sport) {
  const hr = [["Ø HF", (s) => num(s.hr), "hr"], ["max", (s) => num(s.max_hr)], ["Puls passt?", (s) => hrCheck(s) || "–", "check"]];
  if (sport === "ride") {
    return [["Zeit", (s) => fmtTime(s.duration)], ["Ø Watt", (s) => num(s.power, " W"), "power"],
      ["NP", (s) => num(s.np)], ...hr, ["Kadenz", (s) => num(s.cadence)], ["Tempo", (s) => (s.speed ? pace(s.speed, "ride") : "–")], ["Höhe", (s) => num(s.elevation_gain, " m")]];
  }
  if (sport === "swim") {
    return [["Zeit", (s) => fmtTime(s.duration)], ["Strecke", (s) => dist(s.distance)],
      [`Pace${paceUnit(sport)}`, (s) => pace(s.speed, sport), "pace"], ...hr.slice(0, 1),
      ["SWOLF", (s) => num(s.swolf)], ["Züge", (s) => num(s.strokes)]];
  }
  // Laufen: steigungsbereinigt (GAP), wie die Bewertung des Ziels
  return [["Zeit", (s) => fmtTime(s.duration)], ["Strecke", (s) => dist(s.distance)],
    [`Pace${paceUnit(sport)}`, (s) => pace(s.gap || s.speed, sport), "pace"], ...hr, ["Ø Watt", (s) => num(s.power, " W"), "power"],
    ["Kadenz", (s) => num(s.cadence)], ["Höhe", (s) => num(s.elevation_gain, " m")]];
}

function table(rows, sport, { total = null, targets = false } = {}) {
  const cols = columns(sport).filter(([, fn]) => rows.some((r) => fn(r) !== "–"));  // leere Spalten weglassen
  const hasTarget = targets && rows.some((r) => r.target);
  const cell = (s, [, fn, key]) => {
    const mark = key === "check" ? (s.hr_check ? (s.hr_check.fits ? "ok" : "off") : "")
      : key && s.target?.type === key && s.in_target != null ? (s.in_target ? "ok" : "off") : "";
    return `<td class="${mark}">${fn(s)}</td>`;
  };
  return `<div class="laps-scroll"><table class="laps-table">
    <tr><th></th>${cols.map(([h]) => `<th>${h}</th>`).join("")}${hasTarget ? "<th>Ziel</th>" : ""}</tr>
    ${rows.map((s, i) => `<tr class="k-${s.kind || "lap"}"><td>${label(s, sport, i)}</td>${cols.map((c) => cell(s, c)).join("")}
      ${hasTarget ? `<td class="muted">${targetText(s.target, sport)}</td>` : ""}</tr>`).join("")}
    ${total ? `<tr class="total"><td>Gesamt</td>${cols.map(([, fn]) => `<td>${fn(total)}</td>`).join("")}${hasTarget ? "<td></td>" : ""}</tr>` : ""}
  </table></div>`;
}

// Kurzfassung je Intervall-Gruppe, z. B. „5 × 4:00 · Ø 1,02 km · Ø 3:55/km · Ø HF 183 · 5/5 im Ziel“
function summary(g, sport) {
  // Schwimmen: Serien nach Strecke; Laufen: Dauer plus Ø Strecke; Rad: Dauer
  const size = sport === "swim" && g.avg_distance ? dist(g.avg_distance) : fmtTime(g.avg_duration);
  const parts = [
    sport === "run" && g.avg_distance ? `Ø ${dist(g.avg_distance)}` : "",
    `Ø ${sport === "ride" ? num(g.power, " W") : `${pace(g.gap || g.speed, sport)}${paceUnit(sport)}`}`,
    g.hr ? `Ø HF ${Math.round(g.hr)}${g.max_hr ? ` (max ${Math.round(g.max_hr)})` : ""}` : "",
  ].filter(Boolean).map((t) => `<span>${t}</span>`).join("");
  const target = g.rated ? `<span class="${g.in_target === g.rated ? "ok" : "off"}">${g.in_target}/${g.rated} im Ziel</span>
    <span class="muted">(${targetText(g.target, sport)})</span>` : "";
  return `<div class="lap-sum"><b>${g.count} × ${size}</b>${parts}${target}</div>`;
}

// Ø Puls je Abschnitt als Säulen: Breite = Dauer, Farbe = Pulszone (Schwimmen hat keine). Ohne Puls bleibt eine Lücke.
function hrChart(box, segments, sport) {
  const lthr = sport !== "swim" && (state.settings.effective || state.settings)[meta.lthr_keys[sport]];
  let total = 0;
  const rows = segments.map((s, i) => {
    const start = total, name = nameOf(s, sport, i), zone = lthr && s.hr && zoneOf(sport, (100 * s.hr) / lthr, "hr");
    total += s.duration || 0;
    // falls der Name nicht unter die Säule passt: „1/5“, „10 km“, die Nummer der Runde oder „Ein.“, Pausen ohne Text
    const short = ["recovery", "rest"].includes(s.kind) ? "" : s.rep || name.match(/[\d,]+( k?m)?/)?.[0] || `${name.slice(0, 3)}.`;
    return { ...s, start, end: total, short, zone, name: s.rep ? `${name} ${s.rep}` : name, color: zone ? ZONE_COLORS[zone - 1] : sportVar(sport) };
  }).filter((s) => s.hr);
  if (rows.length < 2) return;
  const hr = rows.map((s) => s.hr), zones = [...new Set(rows.map((s) => s.zone))].filter(Boolean).sort();
  box.innerHTML = `<p class="axis-title">Ø Puls je Abschnitt (bpm)</p><div class="plot"></div>
    ${zones.length ? legend(zones.map((z) => [ZONE_COLORS[z - 1], `Zone ${z}`])) : ""}`;
  const area = box.querySelector(".plot");
  let free = 0;
  plot(area, {
    height: 210, label: "Ø Puls je Abschnitt", x: [0, total],
    y: niceScale(Math.min(100, Math.min(...hr) - 10), Math.max(160, ...hr)),  // mindestens 100–160, sonst wirken 3 bpm riesig
    xTicks: rows.flatMap((s) => {
      const mid = (s.start + s.end) / 2, cls = s.kind === "interval" ? "now" : "";
      return [[mid, escapeHtml(s.name), cls, s.end - s.start], ...(s.short ? [[mid, escapeHtml(s.short), cls]] : [])];
    }),
    content: ({ sx, sy, top, bottom }) => rows.map((s, i) => {
      const x = sx(s.start), slot = sx(s.end) - x, w = Math.max(1, slot - Math.min(2, slot / 4)), y = sy(s.hr), mid = x + w / 2;
      // Zahl (22 px breit), wo Platz ist und keine höhere Säule in sie hineinragt (Intervalle auf dem Handy)
      const value = mid - 11 >= free && rows.every((o) => o.hr <= s.hr || sx(o.end) < mid - 11 || sx(o.start) > mid + 11);
      if (value) free = mid + 11;
      return `<g class="bar hr-bar" style="--c:${s.color}" data-i="${i}" tabindex="${i ? -1 : 0}" role="img"
          aria-label="${escapeHtml(s.name)}, ${fmtTime(s.duration)}, Ø Puls ${Math.round(s.hr)} bpm">
        <rect class="fill" x="${x}" y="${y}" width="${w}" height="${bottom - y}"/><rect class="level" x="${x}" y="${y}" width="${w}" height="3"/>
        ${value ? `<text class="ref-label" x="${mid}" y="${y - 5}" text-anchor="middle">${Math.round(s.hr)}</text>` : ""}
        <rect class="hit" x="${x}" y="${top}" width="${slot}" height="${bottom - top}"/></g>`;
    }).join(""),
  });
  barTips(area, rows.map((s) => ({
    title: `${s.name} · ${fmtTime(s.duration)}`,
    rows: [[`${Math.round(s.hr)} bpm`, `Ø Puls${s.zone ? `, Zone ${s.zone}` : ""}`, s.color], ...(s.max_hr ? [[`${Math.round(s.max_hr)} bpm`, "max"]] : [])],
  })));
}

export async function showActivityLaps(box, activityId) {
  const mine = ++token;
  if (!activityId) return void (box.innerHTML = "");
  box.innerHTML = `<p class="muted small">Abschnitte werden geladen …</p>`;
  let res;
  try {
    res = await api(`/api/activities/${encodeURIComponent(activityId)}/laps`);
  } catch (e) {
    if (mine === token) box.innerHTML = `<p class="muted small">Abschnitte nicht verfügbar: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (mine !== token) return;
  if (res.source === "none" || !res.segments?.length) {
    box.innerHTML = res.message ? `<p class="muted small">${escapeHtml(res.message)}</p>` : "";
    return;
  }
  const sport = res.sport;
  const plan = res.workout ? ` · Plan: ${escapeHtml(res.workout.name)}` : "";
  box.innerHTML = `<h3>Abschnitte</h3>
    ${res.intervals.map((g) => summary(g, sport)).join("")}
    <div class="laps-hr"></div>
    ${table(res.segments, sport, { total: res.total, targets: true })}
    <p class="muted small">${SOURCE_NOTE[res.source]}${plan}</p>
    ${res.laps.length ? `<details class="small"><summary class="muted">Alle Runden (${res.laps.length})</summary>
      ${table(res.laps, sport)}</details>` : ""}`;
  const hr = box.querySelector(".laps-hr");
  new ResizeObserver(() => hrChart(hr, res.segments, sport)).observe(hr);  // gezeichnet wird in Pixeln, auch nach dem Drehen
}
