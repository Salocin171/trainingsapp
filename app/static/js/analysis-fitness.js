// Analyse → Übersicht → Fitness-Verlauf: Fitness (CTL), Ermüdung (ATL) und Form (TSB) im gewählten Zeitraum, auf Wunsch
// fortgeschrieben bis zum Wettkampf (wie das Performance Management Chart von TrainingPeaks).
// Daten: /api/insights → fitness (app/reports.fitness_chart).
import { crosshair, dateTicks, legend, niceScale, segmented, tile } from "./charts.js";
import { escapeHtml, fmtDate, fmtNum } from "./format.js";

const RISK = { low: ["unkritisch", "risk-low"], medium: ["zügig", "risk-medium"], high: ["zu steil", "risk-high"] };
const L = 44, R = 14;
let ahead = true;  // Prognose bis zum Wettkampf zeigen
let fitness = null, span = null;

// Vorzeichen immer zeigen (Form, Rampe); digits = Nachkommastellen
const signed = (v, digits = 0) => {
  const r = Math.round(v * 10 ** digits) / 10 ** digits;
  return `${r > 0 ? "+" : r < 0 ? "−" : "±"}${fmtNum(Math.abs(r))}`;
};
const long = (iso) => fmtDate(iso, { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });

export function fitnessCard(ctx) {
  fitness = ctx.data.fitness;
  span = ctx.data.window;
  const f = fitness, c = f.current;
  if (!f.series.some((p) => p.ctl > 0)) return "";
  const next = f.races.find((r) => r.forecast), risk = RISK[f.ramp_risk], running = span.end === f.today && f.series.at(-1).forecast;
  const tiles = [
    tile("Fitness heute", Math.round(c.ctl), f.peak ? `Höchstwert ${Math.round(f.peak.ctl)} am ${fmtDate(f.peak.date)}` : ""),
    tile("Ermüdung heute", Math.round(c.atl)),
    tile("Form heute", signed(c.tsb), escapeHtml(c.form)),
    tile("Anstieg pro Woche", f.ramp == null ? null : signed(f.ramp, 1), risk ? `<span class="${risk[1]}">${risk[0]}</span>` : ""),
    ...(next ? [tile(`Form am ${fmtDate(next.date)}`, signed(next.tsb), `${escapeHtml(next.name)}, Fitness ${Math.round(next.ctl)}`)] : []),
  ];
  const last = f.series.at(-1).date;
  const note = !running || !ahead ? "" : f.planned_until
    ? `Gestrichelt: Prognose aus den geplanten Workouts bis ${long(f.planned_until)}${last > f.planned_until ? ", danach aus den Stunden der Saisonplanung" : ""}.`
    : "Gestrichelt: Prognose aus den Stunden der Saisonplanung.";
  return `<section class="card full" id="card-fitness">
    <div class="card-head"><h2>Fitness-Verlauf</h2></div>
    <div class="tiles">${tiles.join("")}</div>
    <div class="an-controls">${running ? segmented("fit-ahead", [["1", "Mit Prognose"], ["", "Bis heute"]], ahead ? "1" : "", "Prognose") : ""}
      ${legend([["var(--ctl)", "Fitness (CTL)", "line"], ["var(--atl)", "Ermüdung (ATL)", "line"], ["var(--tsb)", "Form (TSB)", "line"]])}</div>
    <div class="plot" id="pmc"></div>
    <p class="muted small">${note} Fitness = gewichteter Schnitt des TSS über etwa 6 Wochen, Ermüdung über etwa 1 Woche, Form = Fitness minus
      Ermüdung vom Vortag. Die farbigen Bereiche richten sich nach deiner Fitness; für einen Wettkampf sind etwa +5 bis +40 % üblich.</p>
    ${f.races.length ? raceTable(f.races) : ""}</section>`;
}

function raceTable(races) {
  return `<details class="an-details"><summary>Form an deinen Wettkämpfen</summary><div class="table-scroll"><table class="an-table">
      <thead><tr><th>Datum</th><th>Wettkampf</th><th>Fitness</th><th>Form</th><th></th></tr></thead>
      <tbody>${races.slice().reverse().map((r) => `<tr>
        <td>${fmtDate(r.date, { day: "2-digit", month: "2-digit", year: "2-digit" })}</td>
        <td><span class="prio prio-${r.priority}">${r.priority}</span> ${escapeHtml(r.name)}${r.forecast ? ' <span class="badge">Prognose</span>' : ""}</td>
        <td>${Math.round(r.ctl)}</td><td>${signed(r.tsb)}</td><td class="muted">${escapeHtml(r.form)}</td></tr>`).join("")}</tbody>
    </table></div></details>`;
}

export function bindFitness(root, ctx) {
  const card = root.querySelector("#card-fitness");
  if (!card) return;
  card.querySelectorAll('[name="fit-ahead"]').forEach((i) => (i.onchange = () => {
    ahead = Boolean(i.value);
    card.outerHTML = fitnessCard(ctx);
    bindFitness(root, ctx);
  }));
  draw(card);
}

const visible = () => fitness.series.filter((p) => p.date >= span.start && (p.date <= span.end || (ahead && span.end === fitness.today)));

function draw(root) {
  const pts = visible();
  const box = root.querySelector("#pmc");
  if (!pts.length) return (box.innerHTML = '<p class="muted">In diesem Zeitraum gibt es noch keine Werte.</p>');
  const W = Math.max(240, box.clientWidth);
  const narrow = W < 560;
  const n = pts.length;
  const flags = fitness.races.some((r) => r.date >= pts[0].date && r.date <= pts.at(-1).date);  // Platz für Wettkampfnamen nur, wenn welche zu sehen sind
  const H1 = narrow ? 190 : 240, H2 = narrow ? 120 : 140, GAP = 14, T = flags ? 34 : 12, B = 22;
  const sx = (i) => L + (n > 1 ? (i / (n - 1)) * (W - L - R) : (W - L - R) / 2);
  const todayIdx = pts.findIndex((p) => p.date === fitness.today);

  // oben: Fitness und Ermüdung (eine Skala)
  const top = niceScale(0, Math.max(10, ...pts.map((p) => Math.max(p.ctl, p.atl))), 4);
  const sy1 = (v) => T + (1 - (v - top.min) / (top.max - top.min)) * (H1 - T - B);
  // unten: Form mit Bereichen in % der Fitness des Tages (immer -35…+45 % sichtbar, damit die Bereiche lesbar bleiben)
  const tsbs = pts.map((p) => p.tsb), share = pts.map((p) => Math.max(p.ctl, fitness.zones_min_ctl) / 100);
  const bottom = niceScale(Math.min(-35 * Math.max(...share), ...tsbs), Math.max(45 * Math.max(...share), ...tsbs), 6);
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
  for (const [i, label] of dateTicks(pts.map((p) => p.date))) {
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
    dots: (i) => [[sy1(pts[i].ctl), "var(--ctl)"], [sy1(pts[i].atl), "var(--atl)"], [sy2(pts[i].tsb), "var(--tsb)"]],
    tip: (i) => {
      const p = pts[i];
      const race = fitness.races.find((r) => r.date === p.date);
      return {
        title: `${long(p.date)}${p.forecast ? " · Prognose" : ""}`,
        rows: [[Math.round(p.ctl), "Fitness (CTL)", "var(--ctl)"], [Math.round(p.atl), "Ermüdung (ATL)", "var(--atl)"],
          [signed(p.tsb), "Form (TSB)", "var(--tsb)"],
          [Math.round(p.tss), p.forecast ? "TSS geplant" : p.planned ? "TSS inkl. geplant" : "TSS des Tages"]],
        note: race ? `${race.priority}-Wettkampf: ${race.name}` : "",
      };
    },
  });
}
