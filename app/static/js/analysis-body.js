// Analyse → Körper: Gewicht, Ruhepuls, HRV, Schlaf und Trainingsbereitschaft als Kachel und Verlauf mit Durchschnittslinie.
import { dots, niceScale, plot, polyline, tile } from "./charts.js";
import { $, state } from "./core.js";
import { fmtMin, fmtNum, fmtSpan } from "./format.js";
import { icon } from "./icons.js";
import { openSheet } from "./sheet.js";

const clock = (sec) => fmtMin(sec).replace(/ h$/, "");
const VALUES = {
  weight: ["Gewicht", (v) => fmtNum(Math.round(v * 10) / 10), "kg"], resting_hr: ["Ruhepuls", (v) => fmtNum(Math.round(v)), "bpm"], hrv: ["HRV", (v) => fmtNum(Math.round(v)), "ms"],
  sleep: ["Schlaf", clock, "h"], readiness: ["Trainingsbereitschaft", (v) => fmtNum(Math.round(v)), "Punkte"],
};

export function bodyTab(root, ctx) {
  const b = ctx.data.body, keys = Object.keys(VALUES).filter((k) => b[k] && !ctx.filter.hidden.includes(k));
  if (!Object.keys(b).length) {
    const connected = state.connected?.garmin || state.connected?.intervals;
    root.innerHTML = `<section class="card full empty-note"><b>In diesem Zeitraum gibt es keine Körperwerte.</b>
      <p>Gewicht, Ruhepuls, HRV und Schlaf kommen von Garmin oder intervals.icu. ${connected ? "Die App lädt sie bei jedem Import ein Stück weiter zurück, bis zu einem Jahr."
        : "Verbinde eins davon, dann füllt sich diese Seite von selbst."}</p>${connected ? "" : `<button id="btn-body-connect">Uhr &amp; Geräte öffnen</button>`}</section>`;
    const button = root.querySelector("#btn-body-connect");
    if (button) button.onclick = () => { $("#btn-settings").click(); $('#settings [data-section="devices"]').click(); };
    return;
  }
  const change = (k) => {
    const [, format, unit] = VALUES[k], { average: now, previous: before } = b[k];
    if (before == null) return b[k].days === 1 ? "an einem Tag gemessen" : `an ${b[k].days} Tagen gemessen`;
    const diff = now - before, text = format(Math.abs(diff));
    return /^0( min)?$/.test(text) ? "wie in der Vorperiode" : `${text} ${unit === "h" && text.includes("min") ? "" : unit} ${diff > 0 ? "mehr" : "weniger"} als in der Vorperiode`;
  };
  root.innerHTML = keys.length ? `<div class="tiles full body-tiles">${keys.map((k) => tile(`${icon(k)}${VALUES[k][0]}`, `${VALUES[k][1](b[k].average)} <small>${VALUES[k][2]}</small>`, change(k))).join("")}</div>
    ${keys.map((k) => `<section class="card"><div class="card-head"><h2>${VALUES[k][0]}</h2></div><p class="axis-title">${VALUES[k][2] === "h" ? "Stunden" : VALUES[k][2]}</p><div class="plot" data-plot="${k}"></div></section>`).join("")}`
    : `<section class="card full empty-note"><b>Alle Werte sind ausgeblendet.</b><p>Unter Anpassen kannst du sie wieder einblenden.</p></section>`;
  keys.forEach((k) => draw(root.querySelector(`[data-plot="${k}"]`), k, b[k]));
}

function draw(box, key, d) {
  const [name, format, unit] = VALUES[key], points = d.points.map((p, i) => [i, p.value]).filter(([, v]) => v != null), values = points.map(([, v]) => v);
  const div = key === "sleep" ? 3600 : 1, lo = Math.min(...values, d.average) / div, hi = Math.max(...values, d.average) / div;
  const y = niceScale(lo, hi), axis = key === "sleep" ? (v) => clock(v * 3600) : fmtNum;
  // Abschnitte ohne Messung unterbrechen die Linie
  const parts = points.reduce((acc, p) => { if (!acc.length || p[0] - acc.at(-1).at(-1)[0] > 1) acc.push([]); acc.at(-1).push([p[0], p[1] / div]); return acc; }, []);
  plot(box, {
    height: 210, label: `${name} im Verlauf`, x: [-0.4, d.points.length - 0.6], y: { ...y, format: axis }, xTicks: d.points.map((p, i) => [i, p.label]),
    content: (f) => `<line class="ref" x1="${f.sx(-0.4)}" x2="${f.sx(d.points.length - 0.6)}" y1="${f.sy(d.average / div)}" y2="${f.sy(d.average / div)}"/>`
      + parts.map((q) => polyline(q, f, "line strong", "var(--accent)") + dots(q, f, "var(--accent)", 4)).join("")
      + `<text class="ref-label" x="${f.sx(d.points.length - 0.6)}" y="${f.sy(d.average / div) - 6}" text-anchor="end">Ø ${format(d.average)} ${unit}</text>`,
    hover: {
      xs: points.map(([i]) => i), dots: (i) => [[points[i][1] / div, "var(--accent)"]],
      tip: (i) => { const p = d.points[points[i][0]]; return { title: `${p.label}, ${fmtSpan(p.start, p.end)}`, rows: [[`${format(p.value)} ${unit}`, p.days === 1 ? "ein Tag" : `Schnitt aus ${p.days} Tagen`, "var(--accent)"]] }; },
    },
  });
}

export function bodySheet(ctx) {
  const known = Object.keys(VALUES).filter((k) => ctx.data.body[k]);
  openSheet("Anpassen", `<p class="hint">Diese Werte zeigt die Seite.</p><div class="options">${known.map((k) => `<label class="option"><input type="checkbox" value="${k}" ${ctx.filter.hidden.includes(k) ? "" : "checked"}>
    ${icon(k)}<span>${VALUES[k][0]}</span></label>`).join("")}</div><button type="button" class="primary apply">Fertig</button>`, (root, close) => {
    root.querySelector(".apply").onclick = () => { close(); ctx.set({ hidden: [...root.querySelectorAll("input")].filter((i) => !i.checked).map((i) => i.value) }); };
  });
}
