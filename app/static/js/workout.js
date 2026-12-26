// Workout-Berechnungen und -Grafiken (gleiche Formeln wie app/workouts.py, für die Live-Vorschau).
import { meta, state } from "./core.js";
import { fmtMin, fmtNum, paceToSec, secToPace } from "./format.js";
import { TARGET_SHORT, ZONE_COLORS } from "./labels.js";
import { bikeSpeed } from "./raceday.js";

// Stabi, Dehnen: TSS pauschal pro Stunde, keine Intensität und kein Profil
export const isFlat = (sport) => sport in meta.flat_tss_per_hour;

export const stepTarget = (s, workoutTarget) => (s.target in TARGET_SHORT ? s.target : workoutTarget);

// Watt gibt es nur auf dem Rad: ältere Lauf- und Ruder-Workouts mit Wattziel gelten als Tempo-% (wie workouts.step_target)
const sportTarget = (s, w) => (stepTarget(s, w.target) === "power" && w.sport !== "ride" ? "pace" : stepTarget(s, w.target));

export function* flatten(steps) {
  for (const s of steps) {
    if (s.kind === "repeat") for (let i = 0; i < s.count; i++) yield* flatten(s.steps);
    else yield s;
  }
}

// --- Zonenmodell je Sportart (app/zones.py, über /api/meta): Zonen, Umrechnung Watt/Tempo ↔ Puls, Intensität

const model = (sport, target) => meta.zone_model[sport in meta.zone_model && !(sport === "swim" && target === "hr") ? sport : "run"];
const lows = (m, key) => m.zones.slice(1).map((z) => z[key]);  // Untergrenzen Z2–Z5

// stückweise linear durch die Zonengrenzen (wie zones._interp)
function interp(x, xs, ys) {
  const i = Math.max(0, Math.min(xs.length - 2, xs.filter((v) => x >= v).length - 1));
  return ys[i] + ((x - xs[i]) * (ys[i + 1] - ys[i])) / (xs[i + 1] - xs[i]);
}

// Ziel-% im Maß des Modells: Puls über die Pulsspalte, Rudertempo als Leistung (~ Tempo³)
function signal(sport, pct, target) {
  const m = model(sport, target);
  if (target === "hr") return interp(pct, lows(m, "hr_from"), lows(m, "from"));
  if (sport === "row" && target !== "power") return 100 * (pct / 100) ** 3;
  return pct;
}

// Zone 1–5 eines Ziels
export const zoneOf = (sport, pct, target) => 1 + lows(model(sport, target), "from").filter((b) => signal(sport, pct, target) >= b).length;

// Ziel-% beim Wechsel des Zieltyps (z. B. Watt → Puls); null = keine Umrechnung (Schwimmen hat keine Pulsspalte)
export function convertPct(sport, pct, from, to) {
  if (from === to || !pct) return pct;
  if (sport === "swim" && [from, to].includes("hr")) return null;
  const value = signal(sport, pct, from), m = model(sport, "hr");
  if (to === "hr") return interp(value, lows(m, "from"), lows(m, "hr_from"));
  return sport === "row" && to !== "power" ? 100 * (value / 100) ** (1 / 3) : value;
}

// Geplante Abschnitte „so hart wie möglich“ (0 % im Intervall eines FTP-Tests) – wie zones.all_out_pct
const allOutPct = (seconds) => (seconds <= 60 ? 133 : seconds <= 180 ? 120 : seconds <= 720 ? 110 : seconds <= 1200 ? 105 : 100);

export function workoutStats(w) {
  let duration = 0, tss = 0;
  const n = w.sport === "swim" ? 3 : 2;  // Schwimmen IF³ (TrainingPeaks), sonst IF² – wie app/workouts.py
  for (const s of flatten(w.steps || [])) {
    duration += s.duration;
    let pct = (Number(s.low) + Number(s.high)) / 2, target = sportTarget(s, w);
    if (!pct && s.kind === "interval" && w.sport !== "swim") [pct, target] = [allOutPct(s.duration), "power"];
    tss += (s.duration / 3600) * (Math.max(0, signal(w.sport, pct, target)) / 100) ** n * 100;
  }
  if (isFlat(w.sport)) {  // erledigte Kraft zählt nach der Anstrengung – wie zones.flat_tss
    const effort = w.sport === "strength" && w.status === "done" && w.rpe != null ? Math.max(1, Math.min(10, w.rpe)) / meta.strength_rpe : 1;
    tss = (duration / 3600) * meta.flat_tss_per_hour[w.sport] * effort;
  }
  const IF = duration ? (tss / ((duration / 3600) * 100)) ** (1 / n) : 0;
  return { duration, tss: Math.round(tss), IF: IF.toFixed(2) };
}

const PACE = { swim: ["css", 100, "/100 m"], row: ["row_pace", 500, "/500 m"] }, RUN_PACE = ["threshold_pace", 1000, "/km"];

// Prozent ↔ echter Wert des Ziels für die Eingabe → {unit, estimated, maxPct, format(%) → Text, parse(Text) → %}; null ohne Schwelle
export function targetScale(sport, target) {
  const eff = state.settings.effective || state.settings, pace = target === "pace";
  const [key, , unit] = target === "power" ? ["ftp", 0, "W"] : target === "hr" ? [meta.lthr_keys?.[sport] || "lthr_run", 0, "bpm"] : PACE[sport] || RUN_PACE;
  const base = eff[key];
  if (!base) return null;
  return {
    unit, estimated: (eff.estimated || []).includes(key), maxPct: target === "hr" && eff.max_hr ? (eff.max_hr / base) * 100 : Infinity,
    format: (pct) => (pace ? secToPace(base / (pct / 100)) : String(Math.round((base * pct) / 100))),  // mehr % = schneller
    parse: (text) => {
      const v = pace ? paceToSec(text) : Number(text.replace(",", "."));
      return v > 0 ? Math.round((pace ? base / v : v / base) * 1000) / 10 : null;
    },
  };
}

// Erwartetes Tempo eines Schritts in m/s, um zwischen Strecke und Zeit zu rechnen – wie zones.step_speed
const DEFAULT_SPEED = { ride: 7.8, run: 2.8, swim: 0.9, row: 3.7 };
export function stepSpeed(s, sport, workoutTarget) {
  const eff = state.settings.effective || state.settings, ride = sport === "ride", [key, meters] = PACE[sport] || RUN_PACE;
  const base = ride ? eff.ftp : eff[key] && meters / eff[key], endu = meta.zone_model[sport].goals.endu;
  if (!base) return DEFAULT_SPEED[sport];
  const pct = (Number(s.low) + Number(s.high)) / 2;
  const own = pct && convertPct(sport, pct, sportTarget(s, { sport, target: workoutTarget }), ride ? "power" : "pace");
  const effort = base * (own || (s.kind === "interval" ? 100 : (endu.low + endu.high) / 2)) / 100;
  return ride ? bikeSpeed(effort, 0.30, 0.004, (state.settings.weight || 70) + 9) : effort;
}

// „1000 m“, „10 km“ (Rad schon ab 1 km); Schwimmen immer in Metern
export const inKm = (meters, sport) => sport !== "swim" && meters >= (sport === "ride" ? 1000 : 2000);
export const fmtMeters = (meters, sport) => (inKm(meters, sport) ? `${fmtNum(Math.round(meters / 10) / 100)} km` : `${Math.round(meters)} m`);

// Zielbereich eines Schritts in Watt / bpm / Pace, z. B. „210–230 W“ – wie zones.absolute_target: fehlt die Schwelle,
// über das Zonenmodell nach Puls („≈“), fehlt auch die LTHR, nach Gefühl; Puls endet am Maximalpuls
export function absoluteRange(s, sport, workoutTarget) {
  let target = sportTarget(s, { sport, target: workoutTarget });
  let lo = Number(s.low), hi = Number(s.high);
  if (["strength", "mobility"].includes(sport) || !(lo || hi)) return "";
  const eff = state.settings.effective || state.settings;
  const lthrKey = meta.lthr_keys?.[sport] || "lthr_run";
  const [paceKey, , paceUnit] = PACE[sport] || RUN_PACE;
  let key = target === "power" ? "ftp" : target === "hr" ? lthrKey : paceKey;
  let approx = false;
  if (!eff[key] && target !== "hr" && sport !== "swim") {
    [lo, hi] = [convertPct(sport, lo, target, "hr"), convertPct(sport, hi, target, "hr")];
    [target, key, approx] = ["hr", lthrKey, true];
  }
  const base = eff[key];
  if (!base) return "Schwelle unbekannt – nach Gefühl";
  approx ||= (eff.estimated || []).includes(key);
  const value = (pct) => (target === "power" ? Math.round((base * pct) / 100)
    : target === "hr" ? Math.round(Math.min((base * pct) / 100, eff.max_hr || Infinity))
      : secToPace(base / (pct / 100)));  // mehr % = schneller
  const unit = target === "power" ? "W" : target === "hr" ? "bpm" : paceUnit;
  const a = value(lo), b = value(hi);
  return `${approx ? "≈ " : ""}${a === b ? a : `${a}–${b}`} ${unit}`;
}

// Intensitätsprofil als SVG (Kalenderkarte, Editor, Details); Farbe = Zone des Ziels in der Sportart
export function drawProfile(svg, steps, sport = "ride", workoutTarget = "power") {
  const all = [...flatten(steps)];
  const total = all.reduce((a, s) => a + s.duration, 0) || 1;
  const W = 600, H = 90, max = 140;
  let x = 0, out = "";
  for (const s of all) {
    const w = (s.duration / total) * W;
    const h1 = (Math.min(s.low, max) / max) * H, h2 = (Math.min(s.high, max) / max) * H;
    const color = ZONE_COLORS[zoneOf(sport, (Number(s.low) + Number(s.high)) / 2, sportTarget(s, { sport, target: workoutTarget })) - 1];
    if (s.kind === "warmup" || s.kind === "cooldown") {
      // Einwärmen/Ausfahren: Rampe von → bis
      const [a, b] = s.kind === "warmup" ? [h1, h2] : [h2, h1];
      out += `<polygon points="${x},${H} ${x},${H - a} ${x + w},${H - b} ${x + w},${H}"
               fill="${color}" stroke="var(--panel)" stroke-width="0.5"/>`;
    } else {
      // Intervall/Konstant: Zielbereich – voll bis zur Untergrenze, heller Streifen bis zur Obergrenze
      const lo = Math.min(h1, h2), hi = Math.max(h1, h2);
      out += `<rect x="${x}" y="${H - lo}" width="${w}" height="${lo}" fill="${color}" stroke="var(--panel)" stroke-width="0.5"/>`;
      if (hi > lo) out += `<rect x="${x}" y="${H - hi}" width="${w}" height="${hi - lo}" fill="${color}" opacity="0.4"/>`;
    }
    x += w;
  }
  const ftpLine = H - (100 / max) * H;
  out += `<line x1="0" x2="${W}" y1="${ftpLine}" y2="${ftpLine}" stroke="var(--muted)" stroke-dasharray="4 4" stroke-width="0.7"/>`;
  svg.innerHTML = out;
}

// Gestapelter Balken: Zeit in Pulszone 1–5
export function zoneBar(zones) {
  const total = zones.reduce((a, b) => a + b, 0) || 1;
  return `<div class="zonebar">${zones.map((z, i) => z ? `<span style="flex:${z};background:${ZONE_COLORS[i]}"
    title="Zone ${i + 1}: ${fmtMin(z)} (${Math.round((z / total) * 100)} %)">${z / total > 0.08 ? `Z${i + 1}` : ""}</span>` : "").join("")}</div>`;
}

// Efficiency Factor: NP bzw. steigungsbereinigtes Tempo (m/min) pro Herzschlag – wie app/analysis.py
export function efficiency(a) {
  const m = a.metrics || {};
  if (!m.avg_hr) return null;
  if (a.sport === "ride" && m.np) return m.np / m.avg_hr;
  if (a.sport === "run" && (m.gap || m.speed)) return ((m.gap || m.speed) * 60) / m.avg_hr;
  return null;
}
