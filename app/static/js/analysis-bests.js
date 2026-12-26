// Analyse → Bestwerte: schnellste Zeiten und beste Leistung im Zeitraum und insgesamt, auf Wunsch erst nach einer Vorbelastung.
// Dazu die Leistungskurve und die Rekorde (längste Einheit, größte Woche …).
import { legend, niceScale, plot, polyline, dots, tile } from "./charts.js";
import { openActivity } from "./calendar.js";
import { liftText } from "./circuit.js";
import { state } from "./core.js";
import { escapeHtml, fmtDate, fmtDuration, fmtMin, fmtNum, fmtTime, secToPace, signed } from "./format.js";
import { icon } from "./icons.js";
import { SPORT_LABEL } from "./labels.js";
import { openSheet } from "./sheet.js";

const PACE = { run: [1000, "/km"], swim: [100, "/100 m"], row: [500, "/500 m"] };
const date = (iso) => fmtDate(iso, { day: "numeric", month: "numeric", year: "2-digit" });
const speed = (sport, seconds, meters) => (sport === "ride" ? `${fmtNum(Math.round((meters / seconds) * 36) / 10)} km/h`
  : `${secToPace((seconds / meters) * PACE[sport][0])} ${PACE[sport][1]}`);
export const preloadLabel = (kj) => (kj ? `nach ${fmtNum(kj).replace(/(\d)(\d{3})$/, "$1.$2")} kJ` : "Ohne Vorbelastung");

export function bestsTab(root, ctx) {
  const b = ctx.data.bests, order = ["run", "ride", "swim", "row"].filter((s) => b.ever[s]);
  const strength = ctx.data.sports.selected.includes("strength") ? liftsCard(ctx.data.lifts) : "";
  if (!order.length && strength) {
    root.innerHTML = strength;
    return;
  }
  if (!order.length) {
    root.innerHTML = `<section class="card full empty-note"><b>Noch keine Bestwerte.</b><p>Sie entstehen aus Schwimm-, Rad-, Lauf- und Rudereinheiten mit gemessener Strecke und aus erledigten Krafteinheiten mit eingetragenem Gewicht.</p>
      <button data-click="btn-import">Aktivitäten öffnen</button></section>`;
    return;
  }
  const weight = state.settings.weight, both = b.preload && ctx.filter.fresh;
  const time = (s, e, m) => (e ? cell(e, `${e.segment ? "" : "≈ "}${fmtTime(e.seconds)}`, speed(s, e.seconds, m)) : "–");
  const power = (_, e) => (e ? cell(e, `${e.watts} W`, weight ? `${fmtNum((e.watts / weight).toFixed(1))} W/kg` : "") : "–");
  const rows = (s, list, kind, show) => (b.period[s]?.[kind] || b.ever[s][kind]).map((r, i) => {
    const at = (part) => part?.[s]?.[kind]?.[i].best;
    return `<tr><th scope="row">${r.label}</th><td>${show(s, at(b.period), r.meters)}</td>${both ? `<td>${show(s, at(b.fresh), r.meters)}</td>` : ""}<td class="ever">${show(s, at(b.ever), r.meters)}</td></tr>`;
  }).join("");
  const table = (s, kind, first, show) => `<table class="an-table bests"><thead><tr><th>${first}</th><th>Im Zeitraum${b.preload ? `, ${preloadLabel(b.preload)}` : ""}</th>
    ${both ? "<th>Ohne Vorbelastung</th>" : ""}<th>Jemals${b.preload ? `, ${preloadLabel(b.preload)}` : ""}</th></tr></thead><tbody>${rows(s, b, kind, show)}</tbody></table>`;
  const card = (s) => `<section class="card"><h2 class="sport-${s} with-icon">${icon(s)}${SPORT_LABEL[s]}</h2>
      ${table(s, "distances", "Strecke", time)}${b.ever[s].power ? table(s, "power", "Dauer", power) : ""}</section>`;
  // Rad hat zwei Tabellen und bekommt eine eigene Spalte, die übrigen stehen daneben untereinander
  const columns = [order.filter((s) => s !== "ride"), order.filter((s) => s === "ride")].filter((c) => c.length);
  root.innerHTML = columns.map((c) => `<div class="stack${columns.length === 1 ? " full" : ""}">${c.map(card).join("")}</div>`).join("")
    + `<section class="card full" id="card-curve" hidden></section>${strength}${records(ctx)}
      <p class="muted small full">≈ heißt: aus Dauer und Strecke der ganzen Einheit umgerechnet, weil der Verlauf noch fehlt oder die Strecke etwas zu kurz
        gemessen ist. Die App lädt die Verläufe des letzten Jahres bei jedem Import ein Stück weiter.${b.preload ? " Vorbelastung heißt: Diese Arbeit war vor dem Abschnitt schon geleistet." : ""}</p>`;
  root.onclick = (e) => { const x = e.target.closest("[data-activity]"); if (x) openActivity(x.dataset.activity, x.dataset.date); };
  if (ctx.extra?.power_curve?.year.length && ctx.data.sports.selected.includes("ride")) curve(root.querySelector("#card-curve"), ctx.extra.power_curve);
}

const cell = (e, main, sub) => `<button class="best" data-activity="${escapeHtml(e.id)}" data-date="${e.date}" title="${escapeHtml(e.name)} öffnen"><b>${main}</b>
  <span>${sub ? `${sub}, ` : ""}${date(e.date)}</span></button>`;

// Kraft: Gewicht je Übung vom ersten Mal bis heute, unabhängig vom Zeitraum
function liftsCard(lifts) {
  if (!lifts?.length) return "";
  const at = (e) => `<b>${liftText(e).replaceAll(" ", "\u00a0")}</b> <span class="muted">${date(e.date)}</span>`;
  const row = (x) => {
    const first = x.entries[0], last = x.entries.at(-1), best = x.entries.reduce((a, e) => (e.weight > a.weight ? e : a));
    const change = last.weight - first.weight;
    return `<tr><th scope="row">${escapeHtml(x.name)}</th><td>${at(last)}</td><td>${fmtNum(x.next)} kg</td><td>${at(best)}</td><td>${at(first)}</td>
      <td>${x.entries.length > 1 ? `${signed(change, 1)} kg` : "–"}</td></tr>`;
  };
  return `<section class="card full"><h2 class="sport-strength with-icon">${icon("strength")}Kraft: deine Gewichte</h2>
    <div class="table-scroll"><table class="an-table"><thead><tr><th>Übung</th><th>Zuletzt</th><th>Nächstes Mal</th><th>Bestes</th><th>Erstes Mal</th><th>Veränderung</th></tr></thead>
      <tbody>${lifts.map(row).join("")}</tbody></table></div>
    <p class="muted small">Unabhängig vom Zeitraum oben. Mehr Gewicht schlägt die App vor, wenn zwei Einheiten hintereinander mit demselben Gewicht höchstens Anstrengung 7 hatten.</p></section>`;
}

function records(ctx) {
  const r = ctx.data.records, w = r.best_week, top = (list) => list?.[0], sports = ["swim", "ride", "run", "row"].filter((s) => r.sports[s]);
  if (!sports.length) return "";
  const km = (m) => `${fmtNum(Math.round(m / 100) / 10)} km`;
  const row = (s, label, e, text) => (e ? `<tr class="sport-${s}"><td>${icon(s)}${SPORT_LABEL[s]}</td><td>${label}</td><td>${cell(e, text, e.name.length > 40 ? escapeHtml(`${e.name.slice(0, 39)}…`) : escapeHtml(e.name))}</td></tr>` : "");
  return `<section class="card full"><h2>Rekorde im Zeitraum</h2><div class="tiles">
      ${tile("Höchste Fitness", r.peak_ctl ? Math.round(r.peak_ctl.ctl) : null, r.peak_ctl ? `am ${date(r.peak_ctl.date)}` : "")}
      ${tile("Größte Woche", top(w.hours) ? fmtMin(top(w.hours).seconds) : null, top(w.hours) ? `ab ${date(top(w.hours).date)}` : "")}
      ${tile("Meiste Belastung in einer Woche", top(w.tss) ? `${top(w.tss).tss} TSS` : null, top(w.tss) ? `ab ${date(top(w.tss).date)}` : "")}</div>
    <div class="table-scroll"><table class="an-table recs"><tbody>${sports.map((s) => { const x = r.sports[s]; return row(s, "Längste Einheit", top(x.longest), top(x.longest) && fmtMin(top(x.longest).seconds))
      + row(s, "Weiteste Strecke", top(x.farthest), top(x.farthest) && km(top(x.farthest).meters)) + row(s, "Höchste Belastung", top(x.max_tss), top(x.max_tss) && `${top(x.max_tss).tss} TSS`); }).join("")}</tbody></table></div></section>`;
}

// Leistungskurve: beste Durchschnittsleistung je Dauer (Achse logarithmisch, sonst drängen sich die kurzen Dauern)
function curve(card, pc) {
  card.hidden = false;
  const sets = [["Letzte 365 Tage", "var(--other)", pc.year], ["Letzte 90 Tage", "var(--ride)", pc.recent]].filter(([, , list]) => list.length);
  const all = sets.flatMap(([, , list]) => list), durations = [...new Set(all.map((p) => p.duration))].sort((a, b) => a - b), log = Math.log;
  card.innerHTML = `<h2>Leistungskurve Rad</h2>
    <div class="tiles">${pc.ftp ? tile("FTP eingestellt", `${pc.ftp} W`) : ""}${pc.estimates.map((e) => tile(e.method, `${e.watts} W`, pc.ftp ? `${signed(e.watts - pc.ftp)} W zur Einstellung` : "")).join("")}</div>
    <p class="axis-title">Watt</p><div class="plot"></div>${legend(sets.slice().reverse().map(([name, color]) => [color, name, "line"]))}
    <p class="muted small">Unabhängig vom Zeitraum oben. Die Schätzungen nutzen die letzten 90 Tage und fallen ohne echte Maximaltests eher zu niedrig aus.</p>`;
  plot(card.querySelector(".plot"), {
    height: 250, label: "Beste Leistung je Dauer", x: [log(durations[0]), log(durations.at(-1))], y: niceScale(0, Math.max(...all.map((p) => p.watts))),
    xTicks: [1, 5, 30, 60, 300, 1200, 3600, 7200, 18000].filter((d) => d >= durations[0] && d <= durations.at(-1)).map((d) => [log(d), fmtDuration(d)]),
    content: (f) => (pc.ftp ? `<line class="ref" x1="${f.sx(log(durations[0]))}" x2="${f.sx(log(durations.at(-1)))}" y1="${f.sy(pc.ftp)}" y2="${f.sy(pc.ftp)}"/>
      <text class="ref-label" x="${f.sx(log(durations.at(-1)))}" y="${f.sy(pc.ftp) - 5}" text-anchor="end">FTP ${pc.ftp} W</text>` : "")
      + sets.map(([, color, list], i) => { const pts = list.map((p) => [log(p.duration), p.watts]); return polyline(pts, f, i ? "line strong" : "line", color) + dots(pts, f, color, 3.5); }).join(""),
    hover: {
      xs: durations.map(log), dots: (i) => sets.map(([, color, list]) => [list.find((p) => p.duration === durations[i])?.watts, color]),
      tip: (i) => ({ title: fmtDuration(durations[i]), rows: sets.slice().reverse().map(([name, color, list]) => [list.find((p) => p.duration === durations[i]), name, color])
        .filter(([p]) => p).map(([p, name, color]) => [`${p.watts} W`, `${name}, ${date(p.date)}`, color]) }),
    },
  });
}

export function preloadSheet(ctx) {
  const draw = (kj, fresh) => openSheet("Vorbelastung", `<p class="hint">Sieh, was du nach dieser Vorbelastung noch leistest.</p>
    <div class="options">${ctx.data.bests.preloads.map((v) => `<button type="button" class="option" data-value="${v}" aria-pressed="${v === kj}">${icon(v ? "flame" : "close")}
      <span>${v ? `${v.toLocaleString("de-DE")} kJ` : "Ohne Vorbelastung"}</span>${v === kj ? icon("check") : ""}</button>`).join("")}</div>
    <label class="switch"><input type="checkbox" ${fresh && kj ? "checked" : ""} ${kj ? "" : "disabled"}><span>Auch ohne Vorbelastung zeigen
      <small>${kj ? "Beide Werte nebeneinander" : "Wähle zuerst eine Vorbelastung"}</small></span></label>
    <button type="button" class="primary apply">Fertig</button>`, (root, close) => {
    root.querySelectorAll(".option").forEach((x) => (x.onclick = () => draw(Number(x.dataset.value), fresh)));
    root.querySelector(".switch input").onchange = (e) => { fresh = e.target.checked; };
    root.querySelector(".apply").onclick = () => { close(); ctx.set({ preload: kj, fresh: Boolean(kj && fresh) }); };
  });
  draw(ctx.filter.preload, ctx.filter.fresh);
}
