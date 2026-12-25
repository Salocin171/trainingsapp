// Analyse → Intensität: Zeit locker/mittel/hart nach Puls, Leistung oder Pace, Zonen 1–5 und der Anteil harter Einheiten.
import { bars, legend, niceScale, segmented } from "./charts.js";
import { meta } from "./core.js";
import { fmtMin, fmtNum, fmtSpan } from "./format.js";
import { icon } from "./icons.js";
import { LEVELS, SPORT_LABEL, ZONE_COLORS } from "./labels.js";
import { openSheet } from "./sheet.js";

const BASIS = { hr: "Puls", power: "Leistung", pace: "Pace" };
const PER = { day: "Tag", week: "Woche", month: "Monat", quarter: "Quartal" };
const sum = (v) => v.easy + v.moderate + v.hard;
const pct = (part, total) => (total ? Math.round((part / total) * 100) : 0);
let basis = "hr", amount = "share";

// Balken locker/mittel/hart mit Anteilen darunter
const mix = (v) => `<div class="mix" role="img" aria-label="${LEVELS.map(([k, l]) => `${l} ${pct(v[k], sum(v))} %`).join(", ")}">${LEVELS.map(([k]) =>
  (v[k] ? `<span style="flex:${v[k]};background:var(--${k})"></span>` : "")).join("")}</div>`;

export function intensityTab(root, ctx) {
  const d = ctx.data.intensity, possible = Object.keys(BASIS).filter((k) => d[k]);
  if (!possible.length) {
    root.innerHTML = `<section class="card full empty-note"><b>Zur Intensität gibt es in diesem Zeitraum keine Daten.</b>
      <p>Ausgewertet werden Schwimm-, Rad-, Lauf- und Rudereinheiten mit Puls, Watt oder Tempo.</p></section>`;
    return;
  }
  if (!possible.includes(basis)) basis = possible[0];
  const v = d[basis], total = sum(v.total), [label, text] = meta.distributions[v.type] || ["", ""];
  const zoneSum = v.zones.reduce((a, b) => a + b, 0), hard = pct(d.hard, d.sessions);
  root.innerHTML = `
    <section class="card full" id="card-mix">
      <div class="card-head"><h2>Intensitätsverteilung</h2><button class="icon help" title="Wie wird gerechnet?" aria-label="Wie wird gerechnet?">${icon("help")}</button></div>
      <div class="an-controls">${segmented("mix-basis", possible.map((k) => [k, BASIS[k]]), basis, "Gemessen nach")}
        ${segmented("mix-amount", [["share", "%"], ["hours", "Stunden"]], amount, "Einheit")}</div>
      <div class="split">
        <div><p class="axis-title">${amount === "share" ? "Anteil der Zeit" : "Stunden"} je ${PER[ctx.data.window.unit]}</p><div class="plot"></div>
          ${legend(LEVELS.map(([k, l]) => [`var(--${k})`, l]))}</div>
        <div>
          <h3 class="type">${label}</h3><p class="muted">${text}</p>
          ${mix(v.total)}
          <table class="an-table levels"><tbody>${LEVELS.map(([k, l]) => `<tr><td><i style="background:var(--${k})"></i>${l}</td>
            <td><b>${pct(v.total[k], total)} %</b></td><td>${fmtMin(v.total[k])}</td></tr>`).join("")}</tbody></table>
          <h4>Nach Sportart</h4>
          ${Object.entries(v.sports).map(([s, x]) => `<div class="mix-row sport-${s}">${icon(s)}<span>${SPORT_LABEL[s]}<small>${meta.distributions[x.type]?.[0] || ""}</small></span>
            ${mix(x)}<b>${LEVELS.map(([k]) => pct(x[k], sum(x))).join(" / ")}</b></div>`).join("")}
        </div>
      </div>
    </section>
    <section class="card">
      <h2>Zonen nach ${BASIS[basis]}</h2>
      <div class="zones">${v.zones.map((z, i) => `<span>Zone ${i + 1}</span><div class="track"><i style="width:${zoneSum ? (z / Math.max(...v.zones)) * 100 : 0}%;background:${ZONE_COLORS[i]}"></i></div>
        <b>${pct(z, zoneSum)} %</b><span class="muted">${fmtMin(z)}</span>`).join("")}</div>
    </section>
    <section class="card">
      <h2>Harte Einheiten</h2>
      <p class="figure"><b>${d.hard}</b> von ${d.sessions} <span class="muted">${hard} %, Richtwert etwa 20 %</span></p>
      <div class="track target" title="Strich: Richtwert 20 %"><i style="width:${hard}%;background:var(--accent)"></i><s style="left:20%"></s></div>
      ${d.checked ? `<p class="muted">Bei ${d.mismatch} von ${d.checked} geprüften Einheiten passte der Puls nicht zu Watt oder Tempo.
        ${d.mismatch / d.checked > 0.3 ? "Bleibt das so, stimmt vermutlich eine Schwelle nicht: Prüfe sie unter Zonen." : ""}</p>` : ""}
    </section>`;
  const share = amount === "share";
  bars(root.querySelector(".plot"), {
    height: root.clientWidth > 900 ? 290 : 230, keys: LEVELS.map(([k]) => k), color: (k) => `var(--${k})`, label: "Intensität im Verlauf",
    y: share ? { min: 0, max: 100, ticks: [0, 25, 50, 75, 100], format: (x) => `${x} %` } : { ...niceScale(0, Math.max(...v.buckets.map(sum)) / 3600 || 1), format: fmtNum },
    rows: v.buckets.map((b) => ({
      label: b.label, values: Object.fromEntries(LEVELS.map(([k]) => [k, share ? (sum(b) ? (b[k] / sum(b)) * 100 : 0) : b[k] / 3600])),
      aria: `${b.label}: ${LEVELS.map(([k, l]) => `${l} ${pct(b[k], sum(b))} %`).join(", ")}`,
      tip: { title: `${b.label}, ${fmtSpan(b.start, b.end)}`, rows: sum(b) ? LEVELS.slice().reverse().map(([k, l]) => [`${pct(b[k], sum(b))} %`, `${l}, ${fmtMin(b[k])}`, `var(--${k})`]) : [],
        note: sum(b) ? "" : "keine Daten" },
    })),
  });
  root.querySelectorAll('[name="mix-basis"]').forEach((r) => (r.onchange = () => { basis = r.value; intensityTab(root, ctx); }));
  root.querySelectorAll('[name="mix-amount"]').forEach((r) => (r.onchange = () => { amount = r.value; intensityTab(root, ctx); }));
  root.querySelector(".help").onclick = () => openSheet("So wird gerechnet", `
    <p>Locker ist Zone 1 und 2, mittel Zone 3, hart Zone 4 und 5. Alle Zonen kommen aus einem Modell je Sportart: Zone 2 nach Watt oder Tempo
      ist auch Zone 2 nach Puls.</p>
    <ul class="tip-list plain">${Object.values(meta.distributions).map(([l, t]) => `<li><span><b>${l}</b>${t}</span></li>`).join("")}</ul>
    <p>Hart zählt eine Einheit, wenn sie so geplant und ausgeführt war, sonst nach der Messung. Der Zeitanteil fällt lockerer aus als der Anteil
      der Einheiten, weil Einfahren und Pausen mitzählen.</p>`);
}
