// Analyse → Übersicht: Umfang (je Abschnitt oder aufsummiert, mit Vergleich), Trainingstage des Jahres, Fitness-Verlauf.
import { bars, dateTicks, fillTip, legend, niceScale, placeTip, plot, polyline, segmented, tile } from "./charts.js";
import { gotoDate } from "./calendar.js";
import { bindFitness, fitnessCard } from "./analysis-fitness.js";
import { fmtDate, fmtMin, fmtNum, fmtSpan } from "./format.js";
import { icon } from "./icons.js";
import { HEAT, SPORT_LABEL, sportVar } from "./labels.js";
import { openShare } from "./share.js";
import { openSheet } from "./sheet.js";

const ORDER = Object.keys(SPORT_LABEL);  // feste Reihenfolge = feste Farben
const METRICS = { seconds: ["Dauer", "Stunden", 3600], meters: ["Strecke", "Kilometer", 1000], tss: ["TSS", "TSS", 1] };
const PER = { day: "Tag", week: "Woche", month: "Monat", quarter: "Quartal" };
const km = (m) => `${fmtNum(m >= 100000 ? Math.round(m / 1000) : Math.round(m / 100) / 10)} km`;
const show = (metric, v) => (metric === "seconds" ? fmtMin(v) : metric === "meters" ? km(v) : `${Math.round(v)}`);
const change = (now, before) => { const p = Math.round((now / before - 1) * 100); return `${p > 0 ? "+" : p < 0 ? "−" : "±"}${Math.abs(p)} %`; };

let view = "abschnitt", metric = "seconds", compare = "none", colorBy = "sport";

export function overviewTab(root, ctx) {
  const { duration, consistency } = ctx.data;
  if (!consistency.sessions && !duration.total.count && !duration.previous.count) {
    const none = !ctx.data.sports.available.length;
    root.innerHTML = `<section class="card full empty-note"><b>${none ? "Noch gibt es keine Einheiten." : "In diesem Zeitraum gibt es keine Einheiten."}</b>
      <p>${none ? "Lade sie von deiner Uhr, als Datei hoch oder trag sie von Hand ein." : "Wähle oben einen längeren Zeitraum oder lade weitere Einheiten."}</p>
      <button data-click="btn-import" class="${none ? "primary" : ""}">Aktivitäten öffnen</button></section>`;
    return;
  }
  root.innerHTML = `<section class="card full" id="card-volume"></section><section class="card full" id="card-days"></section>${fitnessCard(ctx)}`;
  volume(root.querySelector("#card-volume"), ctx);
  days(root.querySelector("#card-days"), ctx);
  bindFitness(root, ctx);
}

// --- Umfang

function volume(card, ctx) {
  const d = ctx.data.duration, { unit, previous, end } = ctx.data.window;
  const [, axis, div] = METRICS[metric];
  const used = ORDER.filter((s) => d.sports[s]?.[metric]);
  const total = d.total[metric], years = d.running.filter((r) => r.key === "1" || r.key === "2");
  const against = compare === "years" ? years[0]?.[metric].at(-1) : d.previous[metric];
  const against_name = compare === "years" ? `${end.slice(0, 4) - 1}` : "Vorperiode";
  const perUnit = d.units >= 1 ? total / d.units : null;
  card.innerHTML = `
    <div class="card-head"><h2>Umfang</h2>
      <button class="icon" data-act="compare" aria-pressed="${compare !== "none"}" title="Vergleichen" aria-label="Vergleichen">${icon("compare")}</button>
      <button class="icon" data-act="share" title="Als Bild teilen" aria-label="Umfang als Bild teilen">${icon("share")}</button></div>
    <div class="an-controls">${segmented("vol-view", [["abschnitt", "Zeitraum"], ["summe", "Kumulativ"]], view, "Darstellung")}
      ${segmented("vol-metric", Object.entries(METRICS).map(([k, [label]]) => [k, label]), metric, "Messgröße")}</div>
    <div class="split">
      <div><p class="axis-title">${axis} ${view === "summe" ? "aufsummiert" : `je ${PER[unit]}`}</p><div class="plot"></div><div class="keys"></div></div>
      <div>
        <div class="tiles two">
          ${tile("Gesamt", show(metric, total), against ? `${change(total, against)} zu ${against_name} (${show(metric, against)})` : "")}
          ${tile(`Ø pro ${PER[unit]}`, perUnit == null ? null : show(metric, perUnit), `${d.total.count} Einheiten`)}
        </div>
        <table class="an-table sports"><thead><tr><th>Sportart</th><th>Gesamt</th><th>Anteil</th><th>Ø pro ${PER[unit]}</th></tr></thead><tbody>
          ${used.map((s) => `<tr class="sport-${s}"><td>${icon(s)}${SPORT_LABEL[s]}</td><td><b>${show(metric, d.sports[s][metric])}</b></td>
            <td>${Math.round((d.sports[s][metric] / total) * 100)} %</td><td>${perUnit == null ? "–" : show(metric, d.sports[s][metric] / d.units)}</td></tr>`).join("")}</tbody></table>
      </div>
    </div>
    <details class="an-details"><summary>Als Tabelle</summary><div class="table-scroll"><table class="an-table">
      <thead><tr><th>Zeitraum</th><th>Gesamt</th>${used.map((s) => `<th>${SPORT_LABEL[s]}</th>`).join("")}</tr></thead>
      <tbody>${d.buckets.slice().reverse().map((b) => `<tr><td>${b.label} <span class="muted">${fmtSpan(b.start, b.end)}</span></td><td><b>${show(metric, b.total[metric])}</b></td>
        ${used.map((s) => `<td>${b.sports[s]?.[metric] ? show(metric, b.sports[s][metric]) : "–"}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>`;

  const box = card.querySelector(".plot"), keys = card.querySelector(".keys");
  if (view === "abschnitt") {
    const marks = compare === "previous";
    const top = Math.max(...d.buckets.map((b) => Math.max(b.total[metric], marks ? b.previous[metric] : 0))) / div;
    const today = ctx.data.fitness.today;
    bars(box, {
      height: card.clientWidth > 900 ? 290 : 230, keys: used, color: sportVar, y: { ...niceScale(0, top || 1), format: fmtNum }, label: `Umfang je ${PER[unit]}`,
      rows: d.buckets.map((b) => ({
        label: b.label, now: b.start <= today && today <= b.end && unit !== "day",
        values: Object.fromEntries(used.map((s) => [s, (b.sports[s]?.[metric] || 0) / div])),
        mark: marks ? b.previous[metric] / div : null, aria: `${b.label}: ${show(metric, b.total[metric])}`,
        tip: {
          title: `${b.label}, ${fmtSpan(b.start, b.end)}`,
          rows: [...used.filter((s) => b.sports[s]?.[metric]).reverse().map((s) => [show(metric, b.sports[s][metric]), SPORT_LABEL[s], sportVar(s)]),
            [show(metric, b.total[metric]), `gesamt, ${b.total.count} Einheiten`], ...(marks ? [[show(metric, b.previous[metric]), "Vorperiode"]] : [])],
        },
      })),
    });
    keys.innerHTML = legend([...used.map((s) => [sportVar(s), SPORT_LABEL[s]]),
      ...(marks ? [["var(--text)", `Vorperiode (${fmtSpan(previous.start, previous.end)})`, "line"]] : [])]);
  } else cumulative(box, keys, ctx, div);

  card.querySelectorAll('[name="vol-view"]').forEach((r) => (r.onchange = () => {
    view = r.value;
    if (view === "abschnitt" && compare === "years") compare = "none";  // je Abschnitt gibt es nur die Vorperiode
    volume(card, ctx);
  }));
  card.querySelectorAll('[name="vol-metric"]').forEach((r) => (r.onchange = () => { metric = r.value; volume(card, ctx); }));
  card.querySelector('[data-act="compare"]').onclick = () => compareSheet(card, ctx, years);
  card.querySelector('[data-act="share"]').onclick = () => openShare("umfang", ctx, { metric });
}

function compareSheet(card, ctx, years) {
  const { previous, end } = ctx.data.window, y = Number(end.slice(0, 4));
  const options = [["none", "Kein Vergleich", ""], ["previous", "Vorperiode", fmtSpan(previous.start, previous.end)],
    ...(years.length ? [["years", "Vorjahre", `${years.map((r) => y - Number(r.key)).join(" und ")}, aufsummiert`]] : [])];
  openSheet("Vergleichen", `<div class="options">${options.map(([key, label, note]) => `<button type="button" class="option" data-value="${key}" aria-pressed="${key === compare}">
    ${icon("compare")}<span>${label}${note ? `<small>${note}</small>` : ""}</span>${key === compare ? icon("check") : ""}</button>`).join("")}</div>`,
  (root, close) => root.querySelectorAll(".option").forEach((b) => (b.onclick = () => {
    close();
    compare = b.dataset.value;
    if (compare === "years") view = "summe";
    volume(card, ctx);
  })));
}

// Aufsummiert über den Zeitraum: aktueller Verlauf durchgezogen, Vergleich gestrichelt
function cumulative(box, keys, ctx, div) {
  const { running } = ctx.data.duration, { start, end } = ctx.data.window, y = Number(end.slice(0, 4));
  const wanted = { none: [], previous: ["previous"], years: ["2", "1"] }[compare];
  const lines = [...wanted, "current"].map((key) => running.find((r) => r.key === key)).filter(Boolean).map((r) => ({
    ...r, color: { current: "var(--accent)", previous: "var(--other)", 1: "var(--other)", 2: "var(--z1)" }[r.key],
    name: r.key === "current" ? (compare === "years" ? String(y) : "Aktuell") : r.key === "previous" ? "Vorperiode" : String(y - Number(r.key)),
  }));
  const n = lines.at(-1)[metric].length;
  const dates = Array.from({ length: n }, (_, i) => new Date(Date.parse(start) + i * 864e5).toISOString().slice(0, 10));
  plot(box, {
    height: box.closest(".card").clientWidth > 900 ? 290 : 230, x: [0, Math.max(1, n - 1)], y: { ...niceScale(0, Math.max(...lines.map((l) => l[metric].at(-1) || 0)) / div || 1), format: fmtNum },
    xTicks: dateTicks(dates), label: "Umfang aufsummiert",
    content: (f) => lines.map((l) => polyline(l[metric].map((v, i) => [i, v / div]), f, l.key === "current" ? "line strong" : "line dashed", l.color)).join(""),
    hover: {
      xs: dates.map((_, i) => i), dots: (i) => lines.map((l) => [l[metric][i] == null ? null : l[metric][i] / div, l.color]),
      tip: (i) => ({ title: `Tag ${i + 1}, bis ${fmtDate(dates[i], { day: "numeric", month: "long" })}`,
        rows: lines.slice().reverse().filter((l) => l[metric][i] != null).map((l) => [show(metric, l[metric][i]), l.name, l.color]) }),
    },
  });
  keys.innerHTML = lines.length > 1 ? legend(lines.slice().reverse().map((l) => [l.color, `${l.name}${l.key === "previous" ? ` (${fmtSpan(l.start, l.end)})` : ""}`, l.key === "current" ? "line" : "line dashed"])) : "";
}

// --- Trainingstage

const sum = (day) => Object.values(day).reduce((a, b) => a + b, 0);

// Farbe eines Tages: je Sportart ein Streifen (längste zuerst) oder ein Ton nach Dauer
function dayFill(day) {
  if (colorBy === "duration") return `var(--heat-${HEAT.findIndex(([max]) => sum(day) <= max) + 1})`;
  const parts = Object.entries(day).sort(([, a], [, b]) => b - a).slice(0, 3).map(([s]) => sportVar(s));
  if (parts.length === 1) return parts[0];
  return `linear-gradient(${parts.map((c, i) => `${c} ${(100 * i) / parts.length}% ${(100 * (i + 1)) / parts.length}%`).join(",")})`;
}

function days(card, ctx) {
  const c = ctx.data.consistency, w = ctx.data.window, y = c.of_year, p = c.of_period;
  const used = ORDER.filter((s) => Object.values(c.days).some((d) => d[s]));
  const both = (a, b, unit) => [`${fmtNum(a)}${unit}`, `im Zeitraum ${fmtNum(b)}${unit}`];
  const plural = (n, one, many) => ` ${n === 1 ? one : many}`;
  card.innerHTML = `
    <div class="card-head"><h2>Trainingstage</h2>
      <label class="year">Jahr <select name="year">${c.years.map((v) => `<option ${v === c.year ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <button class="icon" data-act="share" title="Als Bild teilen" aria-label="Trainingstage als Bild teilen">${icon("share")}</button></div>
    <div class="an-controls">${segmented("days-color", [["sport", "Nach Sportart"], ["duration", "Nach Dauer"]], colorBy, "Farbe der Tage")}</div>
    <div class="tiles">
      ${tile("Aktive Tage", `${y.active} <small>von ${y.days}</small>`, `im Zeitraum ${p.active} von ${p.days}`)}
      ${tile("Trainingstage pro Woche", ...both(y.per_week, p.per_week, ""))}
      ${tile("Längste Pause", `${y.longest_pause}${plural(y.longest_pause, "Tag", "Tage")}`, `im Zeitraum ${p.longest_pause}${plural(p.longest_pause, "Tag", "Tage")}`)}
      ${tile("Längste Serie", `${y.longest_streak}${plural(y.longest_streak, "Woche", "Wochen")}`, `im Zeitraum ${p.longest_streak}, je mit mindestens einer Einheit`)}
    </div>
    <div class="heat" tabindex="0" role="img" aria-label="${c.year}: ${y.active} Tage mit Training, Pfeiltasten wählen einen Tag"><div class="chart-tip" hidden></div></div>
    ${legend([...(colorBy === "sport" ? used.map((s) => [sportVar(s), SPORT_LABEL[s]]) : HEAT.map(([, label], i) => [`var(--heat-${i + 1})`, label])), ["var(--rest)", "Ruhetag"]])}
    <p class="muted small">Kräftig: der gewählte Zeitraum ${fmtSpan(w.start, w.end)}. Ein Klick auf einen Tag öffnet ihn im Kalender.</p>`;
  heatmap(card.querySelector(".heat"), ctx);
  card.querySelector('[name="year"]').onchange = (e) => ctx.setYear(Number(e.target.value));
  card.querySelectorAll('[name="days-color"]').forEach((r) => (r.onchange = () => { colorBy = r.value; days(card, ctx); }));
  card.querySelector('[data-act="share"]').onclick = () => openShare("tage", ctx, { sports: colorBy === "sport" });
}

const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];

// Ein Feld je Tag, Spalten = Wochen. Schmale Fläche: zwei Halbjahre untereinander, damit die Felder groß genug bleiben
function heatmap(box, ctx) {
  const c = ctx.data.consistency, { start, end } = ctx.data.window, today = ctx.data.fitness.today;
  const first = new Date(Date.UTC(c.year, 0, 1)), iso = (t) => new Date(t).toISOString().slice(0, 10);
  const all = Array.from({ length: (Date.UTC(c.year + 1, 0, 1) - first) / 864e5 }, (_, i) => iso(first.getTime() + i * 864e5));
  const halves = box.clientWidth < 640 ? [all.filter((d) => d < `${c.year}-07`), all.filter((d) => d >= `${c.year}-07`)] : [all];
  const cell = (d) => {
    const day = c.days[d], cls = d > today ? "future" : d < start || d > end ? "out" : "";
    return `<i data-day="${d}" class="${cls}" ${day ? `style="background:${dayFill(day)}"` : ""}></i>`;
  };
  box.insertAdjacentHTML("afterbegin", halves.map((list) => {
    const offset = (new Date(list[0]).getUTCDay() + 6) % 7, weeks = Math.ceil((offset + list.length) / 7);
    const labels = list.map((d, i) => [d, i]).filter(([d]) => d.endsWith("-01")).map(([d, i]) =>
      `<span style="grid-column:${Math.floor((offset + i) / 7) + 2}">${MONTHS[Number(d.slice(5, 7)) - 1]}</span>`).join("");
    return `<div class="heat-grid" style="--weeks:${weeks}"><div class="heat-months">${labels}</div>
      <div class="heat-days">${["Mo", "", "Mi", "", "Fr", "", ""].map((t) => `<b>${t}</b>`).join("")}${offset ? `<s style="grid-row:span ${offset}"></s>` : ""}${list.map(cell).join("")}</div></div>`;
  }).join(""));

  const tip = box.querySelector(".chart-tip");
  let current = null, tapped = null, finger = false;
  const pick = (d) => {
    box.querySelector(".on")?.classList.remove("on");
    current = d;
    const el = d && box.querySelector(`[data-day="${d}"]`);
    if (!el) return (tip.hidden = true);
    el.classList.add("on");
    const day = c.days[d];
    fillTip(tip, { title: fmtDate(d, { weekday: "long", day: "numeric", month: "long" }),
      rows: day ? Object.entries(day).sort(([, a], [, b]) => b - a).map(([s, sec]) => [fmtMin(sec), SPORT_LABEL[s], sportVar(s)]) : [],
      note: [day || d > today ? "" : "Ruhetag", finger ? "Noch einmal tippen öffnet den Tag" : ""].filter(Boolean).join(". ") });
    const r = el.getBoundingClientRect(), b = box.getBoundingClientRect();
    placeTip(box, tip, r.left - b.left + r.width / 2, r.top - b.top);
  };
  const open = (d) => { location.hash = "#kalender"; setTimeout(() => gotoDate(d)); };
  box.onpointerover = (e) => { finger = e.pointerType === "touch"; if (e.target.dataset.day) pick(e.target.dataset.day); };
  box.onpointerleave = (e) => e.pointerType === "mouse" && pick(null);
  box.onblur = () => pick(null);
  box.onclick = (e) => {  // Finger: erster Tipp zeigt den Tag, der zweite öffnet ihn
    const d = e.target.dataset.day;
    if (d && (!finger || tapped === d)) open(d);
    tapped = d;
  };
  box.onkeydown = (e) => {
    if (e.key === "Enter" && current) return open(current);
    const step = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = iso(Date.parse(current || (c.year === Number(today.slice(0, 4)) ? today : end)) + (current ? step * 864e5 : 0));
    if (next.startsWith(String(c.year))) pick(next);
  };
}
