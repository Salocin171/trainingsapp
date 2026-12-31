// Analyse-Seite: ein Filter (Zeitraum, Auflösung, Sportarten, Vorbelastung) gilt für alle Bereiche. Die Bereiche zeichnen
// analysis-overview.js, -performance.js, -intensity.js, -bests.js, -body.js und raceday.js.
// Daten: /api/insights je Filter; /api/analysis (Effizienz, Leistungskurve, Garmin-Kennzahlen) einmal im Hintergrund.
import { $, api, onDataChanged, state, toast, withBusy } from "./core.js";
import { bestsTab, preloadLabel, preloadSheet } from "./analysis-bests.js";
import { bodySheet, bodyTab } from "./analysis-body.js";
import { intensityTab } from "./analysis-intensity.js";
import { overviewTab } from "./analysis-overview.js";
import { performanceTab } from "./analysis-performance.js";
import { segmented } from "./charts.js";
import { escapeHtml, fmtDate, fmtSpan, todayIso } from "./format.js";
import { icon } from "./icons.js";
import { SPORT_LABEL } from "./labels.js";
import { onPage } from "./nav.js";
import { raceTab } from "./raceday.js";
import { openSheet } from "./sheet.js";

const TABS = {
  uebersicht: ["Übersicht", overviewTab], leistung: ["Leistung", performanceTab], intensitaet: ["Intensität", intensityTab],
  bestwerte: ["Bestwerte", bestsTab], koerper: ["Körper", bodyTab], renntag: ["Renntag", raceTab],
};
const PERIODS = { "1w": "Letzte Woche", "4w": "Letzte 4 Wochen", "3m": "Letzte 3 Monate", "6m": "Letzte 6 Monate", year: "Dieses Jahr", "12m": "Letzte 12 Monate" };
const UNITS = { day: "Tag", week: "Woche", month: "Monat", quarter: "Quartal" };
// hidden: ausgeblendete Körperwerte; fresh: Bestwerte mit Vorbelastung neben denen ohne
const DEFAULT = { period: "3m", first: "", last: "", unit: "week", sports: [], preload: 0, fresh: false, hidden: [] };

const body = $("#an-body");
let filter = null;   // null = beim nächsten Öffnen aus den Einstellungen
let year = null;     // Jahr der Trainingstage, null = das des Zeitraums
let data = null;     // Antwort von /api/insights
let extra = null;    // Antwort von /api/analysis, {error} wenn sie nicht zu laden war
let tab = "uebersicht";
let stale = true;    // Daten haben sich geändert, seit zuletzt geladen wurde
let request = 0, extraRequest = 0;

const saved = () => ({ ...DEFAULT, ...state.settings.analysis_filter });
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Was die Bereiche brauchen: Daten, Filter und Wege, beides zu ändern
const context = () => ({
  data, filter, extra, set, refreshGarmin: () => loadExtra("?refresh=1"),
  setYear: (y) => { year = y; load(); },
});

function set(changes) {
  filter = { ...filter, ...changes };
  load();
}

async function load() {
  const mine = ++request;
  renderHead();
  body.setAttribute("aria-busy", "true");
  if (!data) body.innerHTML = `<p class="an-wait muted">Lade deine Einheiten …</p>`;
  const { period, first, last, unit, sports, preload } = filter;
  const query = new URLSearchParams({ period, first, last, unit, sports: sports.join(","), preload, ...(year ? { year } : {}) });
  try {
    const [answer] = await Promise.all([api(`/api/insights?${query}`), state.ready]);  // Hinweise hängen an den Verbindungen
    if (mine !== request) return;
    data = answer;
    stale = false;
    render();
  } catch (e) {
    if (mine !== request) return;
    stale = true;  // beim nächsten Reiter neu laden statt die alten Daten unter dem neuen Filter zu zeigen
    body.innerHTML = `<div class="card empty-note"><b>Die Auswertung ließ sich nicht laden.</b><p>${escapeHtml(e.message)}</p>
      <button id="btn-an-retry">Mit dem Standardfilter neu laden</button></div>`;
    $("#btn-an-retry").onclick = () => { year = null; set(DEFAULT); };
  }
  body.removeAttribute("aria-busy");
}

// Eigene Daten sofort, mit den zuletzt geladenen Garmin-Kennzahlen; veraltete kommen mit einem zweiten Abruf (dauert Sekunden)
async function loadExtra(query = "?refresh=0") {
  const mine = ++extraRequest;
  const answer = await api(`/api/analysis${query}`).catch((e) => ({ error: e.message }));
  if (mine !== extraRequest) return;
  extra = answer;
  if (data && ["leistung", "bestwerte"].includes(tab) && document.body.dataset.page === "analyse") render();
  if (extra.garmin_due) loadExtra("");
}

// Karten zeichnen sich neu: der Tastaturfokus bleibt auf demselben Bedienelement
const refocus = (name) => name && document.querySelector(`[name="${name}"]:checked, select[name="${name}"]`)?.focus({ preventScroll: true });

function render() {
  const focused = body.contains(document.activeElement) && document.activeElement.name;
  const page = $("#page-analyse"), top = page.scrollTop;
  renderHead();
  body.className = `an-body tab-${tab}`;
  body.replaceChildren();
  TABS[tab][1](body, context());
  page.scrollTop = top;  // leer war die Seite kurz zu niedrig dafür
  refocus(focused);
}

// --- Kopf: Reiter und Filter

const periodLabel = () => PERIODS[filter.period] || (data ? fmtSpan(data.window.start, data.window.end) : "Zeitraum");
const sportsLabel = () => {
  const { available = [], selected = [] } = data?.sports || {};
  const chosen = filter.sports.length ? selected : available;
  return chosen.length === 1 ? SPORT_LABEL[chosen[0]] : `${chosen.length}/${available.length} Sportarten`;
};

function renderHead() {
  const triathlon = (state.settings.main_sport || "triathlon") === "triathlon";  // Renntag rechnet Schwimmen, Rad und Laufen
  if (tab === "renntag" && !triathlon) tab = "uebersicht";
  $("#an-tabs").innerHTML = Object.entries(TABS).filter(([key]) => key !== "renntag" || triathlon)
    .map(([key, [label]]) => `<a href="#analyse/${key}" ${key === tab ? 'aria-current="page"' : ""}>${label}</a>`).join("");
  $("#an-tabs [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  const chip = (key, symbol, label) => `<button data-chip="${key}">${icon(symbol)}${label}${icon("down")}</button>`;
  $("#an-chips").innerHTML = tab === "renntag" ? "" : [
    chip("period", "calendar", periodLabel()),
    ["uebersicht", "intensitaet", "koerper"].includes(tab) ? chip("unit", "unit", UNITS[data?.window.unit || filter.unit]) : "",
    tab === "koerper" ? (data && Object.keys(data.body).length ? chip("body", "sliders", "Anpassen") : "")
      : data && !data.sports.available.length ? "" : chip("sports", "sports", sportsLabel()),
    tab === "bestwerte" ? chip("preload", "sliders", preloadLabel(filter.preload)) : "",
  ].join("");
  $("#an-save").hidden = same(filter, saved());
}

const option = (value, label, checked, symbol = "calendar", note = "", disabled = false) =>
  `<button type="button" class="option" data-value="${value}" ${checked ? 'aria-pressed="true"' : 'aria-pressed="false"'} ${disabled ? "disabled" : ""}>
    ${icon(symbol)}<span>${label}${note ? `<small>${note}</small>` : ""}</span>${checked ? icon("check") : ""}</button>`;

let mode = "relativ";
function periodSheet() {
  const months = [];
  const { start, end } = data?.window || { start: todayIso(), end: todayIso() };
  const now = new Date(), oldest = Math.min(start.slice(0, 4), ...(data?.consistency.years || []));
  for (let d = new Date(now.getFullYear(), now.getMonth(), 1); d.getFullYear() >= oldest; d.setMonth(d.getMonth() - 1)) {
    const iso = d.toLocaleDateString("sv-SE").slice(0, 7);
    months.push([iso, fmtDate(`${iso}-01`, { month: "long", year: "numeric" })]);
  }
  const list = (name, value) => `<select name="${name}">${months.map(([v, l]) => `<option value="${v}" ${v === value ? "selected" : ""}>${l}</option>`).join("")}</select>`;
  const panels = {
    relativ: `<div class="options">${Object.entries(PERIODS).map(([k, l]) => option(k, l, filter.period === k)).join("")}</div>`,
    monate: `<div class="row range"><label>Von ${list("first", start.slice(0, 7))}</label><label>Bis ${list("last", end.slice(0, 7))}</label></div>
      <button type="button" class="primary apply">Anwenden</button>`,
    tage: `<div class="row range"><label>Von <input type="date" name="first" value="${start}" max="${todayIso()}"></label>
      <label>Bis <input type="date" name="last" value="${end}" max="${todayIso()}"></label></div><button type="button" class="primary apply">Anwenden</button>`,
  };
  openSheet("Zeitraum", `${segmented("period-mode", [["relativ", "Relativ"], ["monate", "Monate"], ["tage", "Tage"]], mode, "Art des Zeitraums")}
    ${panels[mode]}<p class="hint">Höchstens 2 Jahre auf einmal.</p>`, (root, close) => {
    root.querySelectorAll('[name="period-mode"]').forEach((r) => (r.onchange = () => { mode = r.value; periodSheet(); }));
    root.querySelectorAll(".option").forEach((b) => (b.onclick = () => { close(); year = null; set({ period: b.dataset.value, first: "", last: "" }); }));
    const apply = root.querySelector(".apply");
    if (apply) apply.onclick = () => {
      const [first, last] = ["first", "last"].map((n) => root.querySelector(`[name="${n}"]`).value);
      if (!first || !last) return toast("Bitte beide Daten angeben.");
      if (first > last) return toast("Der Zeitraum endet, bevor er beginnt.");
      const until = new Date(last);
      if (mode === "monate") until.setUTCMonth(until.getUTCMonth() + 1, 0);  // der letzte Monat zählt ganz
      if (Math.min(until, Date.now()) - new Date(first) >= 731 * 864e5) return toast("Höchstens 2 Jahre auf einmal.");
      close();
      year = null;
      set({ period: "", first, last });
    };
  });
}

function unitSheet() {
  const possible = data?.window.units || Object.keys(UNITS);
  openSheet("Auflösung", `<div class="options">${Object.entries(UNITS).map(([k, l]) =>
    option(k, l, (data?.window.unit || filter.unit) === k, "unit", possible.includes(k) ? "" : "nur bis 100 Tage", !possible.includes(k))).join("")}</div>`,
  (root, close) => root.querySelectorAll(".option").forEach((b) => (b.onclick = () => { close(); set({ unit: b.dataset.value }); })));
}

function sportsSheet() {
  const { available } = data.sports, on = new Set(filter.sports.length ? data.sports.selected : available);
  openSheet("Sportarten", `<div class="options">${available.map((s) => `<label class="option sport-${s}"><input type="checkbox" value="${s}" ${on.has(s) ? "checked" : ""}>
      ${icon(s)}<span>${SPORT_LABEL[s]}</span></label>`).join("")}</div>
    <div class="row-between"><button type="button" class="all">Alle</button><button type="button" class="primary apply">Anwenden</button></div>`, (root, close) => {
    const boxes = [...root.querySelectorAll("input")];
    root.querySelector(".all").onclick = () => boxes.forEach((b) => (b.checked = true));
    root.querySelector(".apply").onclick = () => {
      const chosen = boxes.filter((b) => b.checked).map((b) => b.value);
      if (!chosen.length) return toast("Mindestens eine Sportart auswählen.");
      close();
      set({ sports: chosen.length === available.length ? [] : chosen });
    };
  });
}

export function bindAnalysis() {
  onPage("analyse", (part, changed) => {
    tab = part in TABS ? part : "uebersicht";
    filter ??= saved();
    if (stale || !data) load();
    else render();
    if (!extra) loadExtra();
    if (!changed) { $("#page-analyse").scrollTo(0, 0); scrollTo(0, 0); }  // schmal scrollt das Fenster statt der Seite
  });
  onDataChanged(() => {
    stale = true;
    extra = null;
    request++, extraRequest++;  // noch laufende Antworten sind überholt
    if (document.body.dataset.page === "analyse") { load(); loadExtra(); }
  });
  const sheets = { period: periodSheet, unit: unitSheet, sports: sportsSheet, preload: () => preloadSheet(context()), body: () => bodySheet(context()) };
  $("#an-chips").onclick = (e) => data && sheets[e.target.closest("[data-chip]")?.dataset.chip]?.();
  $("#btn-filter-reset").onclick = () => { year = null; set(saved()); };
  $("#btn-filter-save").onclick = withBusy($("#btn-filter-save"), async () => {
    state.settings = await api("/api/settings", { method: "PUT", body: { analysis_filter: filter } });
    renderHead();
    toast("Filter gespeichert");
  });

  document.addEventListener("change", ({ target }) => target.isConnected || refocus(target.name));

  // Breite geändert (Fenster, Drehen): Diagramme sind in Pixeln gezeichnet, also neu zeichnen
  let width = 0, timer;
  new ResizeObserver(([entry]) => {
    const now = Math.round(entry.contentRect.width);
    if (!now || now === width) return;
    const first = !width;
    width = now;
    clearTimeout(timer);
    if (!first && data && !stale && tab !== "renntag") timer = setTimeout(render, 120);
  }).observe(body);
  const page = $("#page-analyse"), top = $("#btn-top");
  const scrolled = () => (top.hidden = Math.max(page.scrollTop, scrollY) < 500);
  page.addEventListener("scroll", scrolled, { passive: true });
  addEventListener("scroll", scrolled, { passive: true });
  top.onclick = () => {
    const behavior = matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
    [page, window].forEach((el) => el.scrollTo({ top: 0, behavior }));
  };
}
