// Analyse → Fitness: Verlauf von Fitness (CTL), Ermüdung (ATL) und Form (TSB) über die ganze Historie,
// fortgeschrieben mit den geplanten Workouts bis zum Wettkampf (wie das Performance Management Chart von TrainingPeaks).
// Daten: /api/analysis → fitness (app/reports.fitness_chart).
import { tile } from "./charts.js";
import { escapeHtml, fmtDate, fmtNum } from "./format.js";
import { crosshair, monthTicks, niceScale } from "./analysis-svg.js";

const RANGES = [["90", "3 Monate"], ["182", "6 Monate"], ["365", "1 Jahr"], ["all", "Alles"]];
const RISK = { low: ["unkritisch", "risk-low"], medium: ["zügig", "risk-medium"], high: ["zu steil", "risk-high"] };
const L = 40, R = 12;
let range = "182";
let fitness = null;

// Vorzeichen immer zeigen (Form, Rampe); digits = Nachkommastellen
const signed = (v, digits = 0) => {
  const r = Math.round(v * 10 ** digits) / 10 ** digits;
  return `${r > 0 ? "+" : r < 0 ? "−" : "±"}${fmtNum(Math.abs(r))}`;
};
const long = (iso) => fmtDate(iso, { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });

export function fitnessTab(d) {
  fitness = d.fitness;
  const f = fitness, c = f.current;
  if (!f.series.some((p) => p.ctl > 0)) {
    return `<div class="empty-note"><b>Noch keine Belastung erfasst.</b>
      <p>Der Verlauf entsteht aus dem TSS deiner Einheiten. Lade Aktivitäten (Knopf <i>Aktivitäten</i> oben) oder trag
      eine Einheit von Hand ein – nach zwei, drei Wochen wird die Kurve aussagekräftig.</p></div>`;
  }
  const next = f.races.find((r) => r.forecast);
  const risk = RISK[f.ramp_risk];
  const tiles = [
    tile("Fitness (CTL)", Math.round(c.ctl), f.peak ? `Höchstwert ${Math.round(f.peak.ctl)} am ${fmtDate(f.peak.date)}` : ""),
    tile("Ermüdung (ATL)", Math.round(c.atl)),
    tile("Form (TSB)", signed(c.tsb), `${escapeHtml(c.form)} · ${signed(c.form_pct)} % der Fitness`),
    tile("Rampe", f.ramp == null ? null : `${signed(f.ramp, 1)} / Woche`,
      risk ? `<span class="${risk[1]}">${risk[0]}</span> · Fitness-Änderung in 7 Tagen` : ""),
  ];
  if (next) {
    tiles.push(tile(`Form am ${escapeHtml(next.name)}`, signed(next.tsb),
      `${fmtDate(next.date)} · ${escapeHtml(next.form)} · Fitness ${Math.round(next.ctl)}`));
  }
  const plannedNote = f.planned_until
    ? `Gestrichelt: Prognose aus den geplanten Workouts (zusammen ${Math.round(f.planned_tss)} TSS) bis ${long(f.planned_until)}.`
      + (f.series.at(-1).date > f.planned_until ? " Danach rechnet sie mit Ruhetagen." : "")
    : f.series.at(-1).forecast ? "Gestrichelt: ohne geplante Workouts rechnet die Prognose bis zum Wettkampf mit Ruhetagen." : "";
  return `
    <div class="tiles">${tiles.join("")}</div>
    <div class="an-controls">
      <div class="segmented" role="radiogroup" aria-label="Zeitraum">${RANGES.map(([v, label]) =>
        `<label><input type="radio" name="fit-range" value="${v}" ${v === range ? "checked" : ""}><span>${label}</span></label>`).join("")}</div>
      <div class="chart-legend">
        <span><i style="background:var(--ctl)"></i>Fitness (CTL)</span>
        <span><i style="background:var(--atl)"></i>Ermüdung (ATL)</span>
        <span><i style="background:var(--tsb-line)"></i>Form (TSB)</span>
      </div>
    </div>
    <div class="pmc" id="pmc"></div>
    <p class="muted small">${plannedNote} Fitness = gewichteter Schnitt des TSS über ca. 6 Wochen, Ermüdung über ca. 1 Woche,
      Form = Fitness − Ermüdung vom Vortag. Die farbigen Bereiche
      richten sich nach deiner Fitness (Form in % der CTL, mindestens CTL ${f.zones_min_ctl}); für einen Wettkampf sind etwa
      +5 bis +40 % üblich.</p>
    ${f.races.length ? raceTable(f.races) : ""}`;
}

function raceTable(races) {
  return `<h3>Wettkämpfe</h3>
    <div class="table-scroll"><table class="an-table">
      <thead><tr><th>Datum</th><th>Wettkampf</th><th>Fitness</th><th>Form</th><th></th></tr></thead>
      <tbody>${races.slice().reverse().map((r) => `<tr>
        <td>${fmtDate(r.date, { day: "2-digit", month: "2-digit", year: "2-digit" })}</td>
        <td><span class="prio prio-${r.priority}">${r.priority}</span> ${escapeHtml(r.name)}${r.forecast ? ' <span class="badge">Prognose</span>' : ""}</td>
        <td>${Math.round(r.ctl)}</td><td>${signed(r.tsb)}</td><td class="muted">${escapeHtml(r.form)}</td></tr>`).join("")}</tbody>
    </table></div>`;
}

export function bindFitnessTab(root) {
  if (!root.querySelector("#pmc")) return;
  root.querySelectorAll('input[name="fit-range"]').forEach((i) => (i.onchange = () => { range = i.value; draw(root); }));
  draw(root);
}

function visible() {
  const s = fitness.series;
  if (range === "all") return s;
  const from = new Date(fitness.today);
  from.setDate(from.getDate() - Number(range));
  const iso = from.toLocaleDateString("sv-SE");
  return s.filter((p) => p.date >= iso);
}

function draw(root) {
  const pts = visible();
  const box = root.querySelector("#pmc");
  const W = Math.max(300, box.clientWidth);  // 1:1 in Pixeln, damit die Schrift auf jedem Bildschirm gleich groß ist
  const narrow = W < 560;
  const n = pts.length;
  const flags = fitness.races.some((r) => r.date >= pts[0].date);  // Platz für Wettkampfnamen nur, wenn welche zu sehen sind
  const H1 = narrow ? 190 : 240, H2 = narrow ? 120 : 140, GAP = 14, T = flags ? 34 : 12, B = 22;
  const sx = (i) => L + (n > 1 ? (i / (n - 1)) * (W - L - R) : (W - L - R) / 2);
  const todayIdx = pts.findIndex((p) => p.date === fitness.today);

  // oben: Fitness und Ermüdung (eine Skala)
  const top = niceScale(0, Math.max(10, ...pts.map((p) => Math.max(p.ctl, p.atl))), 4);
  const sy1 = (v) => T + (1 - (v - top.min) / (top.max - top.min)) * (H1 - T - B);
  // unten: Form mit Bereichen in % der Fitness des Tages (immer -35…+45 % sichtbar, damit die Bereiche lesbar bleiben)
  const tsbs = pts.map((p) => p.tsb), share = pts.map((p) => Math.max(p.ctl, fitness.zones_min_ctl) / 100);
  const bottom = niceScale(Math.min(-35 * Math.max(...share), ...tsbs), Math.max(45 * Math.max(...share), ...tsbs), 4);
  const y2 = H1 + GAP;
  const sy2 = (v) => y2 + 6 + (1 - (v - bottom.min) / (bottom.max - bottom.min)) * (H2 - 6 - B);

  const line = (key, sy, from, to) => pts.slice(from, to).map((p, i) => `${sx(from + i).toFixed(1)},${sy(p[key]).toFixed(1)}`).join(" ");
  const split = todayIdx >= 0 ? todayIdx + 1 : n;  // bis heute durchgezogen, danach gestrichelt
  const path = (key, sy, cls) => `<polyline class="${cls}" points="${line(key, sy, 0, split)}"/>`
    + (split < n ? `<polyline class="${cls} forecast" points="${line(key, sy, Math.max(0, split - 1), n)}"/>` : "");

  let out = "";
  if (split < n) out += `<rect class="pmc-future" x="${sx(split - 1)}" y="${T}" width="${sx(n - 1) - sx(split - 1)}" height="${y2 + H2 - B - T}"/>`;
  for (const v of top.ticks) out += `<line class="grid" x1="${L}" x2="${W - R}" y1="${sy1(v)}" y2="${sy1(v)}"/><text class="tick" x="${L - 6}" y="${sy1(v) + 4}" text-anchor="end">${v}</text>`;
  // Form-Bereiche als Bänder
  const zones = fitness.zones;
  // Höhe einer Bereichsgrenze (in %) am Tag i; ein einzelner Tag wird über die ganze Breite gezeichnet
  const edge = (pct, i) => sy2(Math.max(bottom.min, Math.min(bottom.max, pct * share[i])));
  const band = n > 1 ? pts.map((_, i) => [sx(i), i]) : [[L, 0], [W - R, 0]];
  zones.forEach((z, k) => {
    const yHi = (i) => (k === 0 ? sy2(bottom.max) : edge(zones[k - 1].min, i)), yLo = (i) => (z.min == null ? sy2(bottom.min) : edge(z.min, i));
    const points = [...band.map(([x, i]) => [x, yHi(i)]), ...[...band].reverse().map(([x, i]) => [x, yLo(i)])];
    out += `<polygon class="zone zone-${z.key}" points="${points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")}"><title>${z.label}</title></polygon>`;
    if (yLo(n - 1) - yHi(n - 1) >= 11) out += `<text class="zone-label" x="${W - R - 4}" y="${(yHi(n - 1) + yLo(n - 1)) / 2 + 3.5}" text-anchor="end">${z.short}</text>`;
  });
  out += `<line class="zero" x1="${L}" x2="${W - R}" y1="${sy2(0)}" y2="${sy2(0)}"/>`;
  for (const v of bottom.ticks) out += `<text class="tick" x="${L - 6}" y="${sy2(v) + 4}" text-anchor="end">${v > 0 ? "+" : ""}${v}</text>`;
  // x-Achse unten
  for (const [i, label] of monthTicks(pts.map((p) => p.date))) {
    out += `<text class="tick" x="${sx(i)}" y="${y2 + H2 - 6}" text-anchor="middle">${label}</text>`;
  }
  // Wettkämpfe und heute
  // Namen in zwei Zeilen, damit nahe Wettkämpfe nicht übereinander stehen (Breite grob geschätzt)
  const rows = [-Infinity, -Infinity];
  for (const r of fitness.races) {
    const i = pts.findIndex((p) => p.date === r.date);
    if (i < 0) continue;
    const name = r.name.length > 26 ? `${r.name.slice(0, 25)}…` : r.name;
    const w = name.length * 6.2, x = sx(i);
    const anchor = x + w / 2 > W - R ? "end" : x - w / 2 < L ? "start" : "middle";
    const from = anchor === "end" ? x - w : anchor === "start" ? x : x - w / 2;
    const row = from > rows[0] + 8 ? 0 : 1;
    rows[row] = from + w;
    out += `<line class="race-line prio-${r.priority}" x1="${x}" x2="${x}" y1="${T - 18 + row * 14}" y2="${y2 + H2 - B}"/>
      <text class="race-flag prio-${r.priority}" x="${x}" y="${T - 22 + row * 14}" text-anchor="${anchor}">${escapeHtml(name)}<title>${escapeHtml(r.name)}</title></text>`;
  }
  if (todayIdx >= 0 && split < n) {
    out += `<line class="today" x1="${sx(todayIdx)}" x2="${sx(todayIdx)}" y1="${T}" y2="${y2 + H2 - B}"/>
      <text class="tick" x="${sx(todayIdx) - 4}" y="${H1 - B - 4}" text-anchor="end">heute</text>`;
  }
  out += path("ctl", sy1, "l-ctl") + path("atl", sy1, "l-atl") + path("tsb", sy2, "l-tsb");
  const H = y2 + H2;
  box.innerHTML = `<svg class="chart pmc-svg" viewBox="0 0 ${W} ${H}" role="img"
      aria-label="Fitness, Ermüdung und Form im Verlauf">${out}<g class="hover"></g></svg><div class="chart-tip" hidden></div>`;

  crosshair(box, {
    width: W, height: H, count: n, xAt: sx, top: T, bottom: y2 + H2 - B,
    dots: (i) => [[sy1(pts[i].ctl), "var(--ctl)"], [sy1(pts[i].atl), "var(--atl)"], [sy2(pts[i].tsb), "var(--tsb-line)"]],
    tip: (i) => {
      const p = pts[i];
      const race = fitness.races.find((r) => r.date === p.date);
      return {
        title: `${long(p.date)}${p.forecast ? " · Prognose" : ""}`,
        rows: [[Math.round(p.ctl), "Fitness (CTL)", "var(--ctl)"], [Math.round(p.atl), "Ermüdung (ATL)", "var(--atl)"],
          [signed(p.tsb), "Form (TSB)", "var(--tsb-line)"],
          [Math.round(p.tss), p.forecast ? "TSS geplant" : p.planned ? "TSS inkl. geplant" : "TSS des Tages"]],
        note: race ? `${race.priority}-Wettkampf: ${race.name}` : "",
      };
    },
  });
}
