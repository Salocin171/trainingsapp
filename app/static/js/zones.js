// Zonenrechner: Wettkampf- und Testzeiten → Schwellen, wahrscheinliche Zone 2 und alle Zonen (Modelle: app/zones.py).
// Jede Eingabe rechnet sofort neu; die Eingaben merkt sich der Server (Einstellung zone_inputs).
import { $, api, dataChanged, meta, onDataChanged, state, toast } from "./core.js";
import { escapeHtml, fmtDate, fmtNum, secToPace } from "./format.js";
import { onPage } from "./nav.js";

const page = $("#page-zonen");
const DIST = {  // feste Strecken je Sport; weitere frei eingeben
  run: [[5000, "5 km"], [10000, "10 km"], [21097.5, "Halbmarathon"], [42195, "Marathon"]],
  swim: [[400, "400 m"], [200, "200 m"]],
  row: [[2000, "2000 m"]],
};
const UNIT = { run: "/km", swim: "/100 m", row: "/500 m" };
const CUSTOM_UNIT = { run: "km", swim: "m", row: "m" };  // Eingabe der freien Strecke
const APPLY = { run: "threshold_pace", ride: "ftp", swim: "css", row: "row_pace" };
const HR_KEYS = ["max_hr", "lthr_run", "lthr_ride", "lthr_row"];
const HR_LABEL = { max_hr: "Max", lthr_run: "LTHR Laufen", lthr_ride: "LTHR Rad", lthr_row: "LTHR Rudern" };
const SPORT_NAME = { run: "Laufen", ride: "Rad", row: "Rudern" };
const SOURCES = {
  run: [["Daniels' Running Formula (VDOT, Trainingstempi)", "https://us.humankinetics.com/products/daniels-running-formula-4th-edition"],
    ["Riegel 1981, Athletic Records and Human Endurance (American Scientist)", "https://www.jstor.org/stable/27850427"],
    ["Joe Friel: Quick Guide to Setting Zones (TrainingPeaks)", "https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/"]],
  ride: [["Andrew Coggan: Power Training Levels (TrainingPeaks)", "https://www.trainingpeaks.com/learn/articles/power-training-levels/"],
    ["Rampentest: 75 % der besten Minute (TrainerRoad)", "https://support.trainerroad.com/hc/en-us/articles/360006903031-Ramp-Test-FAQs"]],
  swim: [["Swim Smooth: The CSS Test Explained", "https://swimsmooth.com/free-resources/2019/02/the-css-test-explained.html"],
    ["Tyler Coquelin: How to Best Calculate Swim Zones (TrainingPeaks)", "https://www.trainingpeaks.com/learn/articles/how-to-best-calculate-swim-zones-in-trainingpeaks/"]],
  row: [["Paul's Law (Concept2-Forum)", "https://c2forum.com/viewtopic.php?p=100995"]],
  hr: [["Andrew Coggan: Power Training Levels – Pulsspalte Rad (TrainingPeaks)", "https://www.trainingpeaks.com/learn/articles/power-training-levels/"],
    ["Joe Friel: Quick Guide to Setting Zones – Laufen (TrainingPeaks)", "https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/"],
    ["Garmin: Standard-Pulszonen in % des Maximalpulses", "https://www8.garmin.com/manuals/webhelp/forerunner945/EN-US/GUID-6CC225C9-01C6-4B58-A40D-6B1A80091092-1111.html"]],
  vo2: [["Daniels' Running Formula (VDOT)", "https://us.humankinetics.com/products/daniels-running-formula-4th-edition"],
    ["Cooper-Test (Cooper 1968)", "https://en.wikipedia.org/wiki/Cooper_test"],
    ["Uth et al. 2004: Heart Rate Ratio Method (Eur J Appl Physiol)", "https://link.springer.com/doi/10.1007/s00421-003-0988-y"],
    ["Uth 2005: Faktor für Frauen (Int J Sports Med)", "https://pubmed.ncbi.nlm.nih.gov/16237622/"],
    ["Kokkinos et al. 2018: FRIEND-Gleichung fürs Radergometer", "https://indigo.uic.edu/articles/journal_contribution/A_New_Generalized_Cycle_Ergometry_Equation_for_Predicting_Maximal_Oxygen_Uptake_The_Fitness_Registry_and_the_Importance_of_Exercise_National_Database_FRIEND_/10755203/1"],
    ["Jurov et al. 2023: Welche Gleichung passt für Radsportler? (Frontiers in Physiology)", "https://pmc.ncbi.nlm.nih.gov/articles/PMC9939680/"],
    ["Sitko et al.: 5-min-Test sagt VO2max voraus (IJSPP)", "https://lida.sport-iat.de/ta/Record/4073413?lng=en"],
    ["Kreuzvalidierung des 5-min-Tests (2024)", "https://read.qxmd.com/read/38569579/is-the-5-minute-time-trial-cycling-test-a-valid-predictor-of-maximal-oxygen-uptake-an-external-cross-validation-study"],
    ["Concept2: VO2max-Rechner (Hagerman)", "https://www.concept2.com/training/vo2max-calculator"]],
};
const METHOD = {
  run: "Aus jeder Zeit wird der VDOT nach Daniels berechnet. Mit zwei oder mehr Strecken passt die App eine persönliche "
    + "Ausdauerkurve an (Riegel, Exponent aus deinen Zeiten) und liest das Tempo ab, das du 60 Minuten halten kannst – das "
    + "Schwellentempo. Zone 2 kommt aus dem Zonenmodell der App (72–88 % der Schwellengeschwindigkeit) – dieselbe Zone 2 "
    + "wie in den Vorlagen, bei den Pulszonen und in der Analyse. Daniels-Easy (59–74 % VDOT) und Friel-Zone 2 (114–129 % "
    + "des Schwellentempos) stehen zum Vergleich daneben.",
  ride: "FTP-Schätzungen: 95 % des 20-min-Tests, 75 % der besten Minute im Rampentest, Critical Power aus zwei Ausbelastungen "
    + "und – falls vorhanden – deine Leistungskurve. Bei mehreren gilt der Median. Zone 2 = Coggans Grundlage (56–75 % FTP); "
    + "die Grundlage-Einheiten der App liegen bei 65–75 %.",
  swim: "CSS = kritische Geschwindigkeit: (Strecke 1 − Strecke 2) / (Zeit 1 − Zeit 2), bei mehr Strecken per Regression. "
    + "Zonen nach Coquelin in % der CSS-Geschwindigkeit: Grundlage 92–94 %, Tempo 95–98 %, Schwelle 99–106 %. Schwimmen "
    + "wertet die App nach Tempo, nicht nach Puls – am Handgelenk ist der Puls im Wasser zu ungenau.",
  row: "Paul's Law: Der Split pro 500 m steigt je Verdopplung der Strecke um etwa 5 s. Mit zwei Strecken nimmt die App deinen "
    + "persönlichen Anstieg. Schwelle = Split, den du 60 Minuten halten kannst.",
  vo2: "Jede Methode schätzt die VO2max auf eigene Weise; jede hat einen typischen Schätzfehler (6–8 %, als Strich ums "
    + "Ergebnis). Die App sucht die Stelle, an der sich die meisten dieser Bereiche überlappen – die Methoden, die dort "
    + "zusammenkommen, ergeben den Vorschlag (Mittelwert), Ausreißer zählen nicht mit. VO2max hängt von der Sportart ab: "
    + "Gemessen wird sie dort am höchsten, wo du die meiste Muskelmasse geübt einsetzt – deshalb getrennt für Laufen, Rad "
    + "und Rudern. Für Schwimmen gibt es keine verbreitete, geprüfte Formel aus Feldtests.",
  hr: "Die Pulszonen kommen aus demselben Zonenmodell wie Watt und Tempo – Zone 2 nach Watt ist Zone 2 nach Puls. Rad und "
    + "Rudern: Coggans Pulsspalte (Z2 69–83 % LTHR), Laufen: Friel (Z3–Z5 ab 90/95/100 % LTHR), Z2 ab 82 % passend zur "
    + "Grundlage nach Tempo. Ohne LTHR die Garmin-Standardzonen in % des Maximalpulses (Z2 60–70 %) – deutlich ungenauer, "
    + "weil der Maximalpuls wenig über die Schwelle verrät.",
};

let rows = {};      // Eingabezeilen je Sport: [{meters, time, preset, label}]
let ride = {};      // Rad-Eingaben
let hr = {};        // Puls-Eingaben
let vo2 = {};       // VO2max-Eingaben (Gewicht, Ruhepuls, Cooper-Test, 5-min-Leistung, Geschlecht)
let sources = {};   // eigene Daten vom Server
let result = {};    // letzte Berechnung
let timer = null;

// --- Zeiten: "mm:ss" oder "h:mm:ss" ↔ Sekunden

export function parseTime(text) {
  const parts = String(text || "").trim().replace(",", ".").split(":").map(Number);
  if (!parts.length || parts.some((n) => Number.isNaN(n) || n < 0) || parts.length > 3) return null;
  const sec = parts.reduce((acc, n) => acc * 60 + n, 0);
  return sec > 0 ? sec : null;
}

export function fmtClock(sec) {
  const s = Math.round(sec), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

// --- Eingaben

function initRows(inputs) {
  for (const sport of ["run", "swim", "row"]) {
    const saved = inputs[sport]?.results || [];
    rows[sport] = DIST[sport].map(([meters, label]) => {
      const hit = saved.find((r) => Math.abs(r.meters - meters) < 1);
      return { meters, label, preset: true, time: hit ? fmtClock(hit.seconds) : "", off: Boolean(hit?.off) };
    });
    for (const r of saved.filter((r) => !DIST[sport].some(([m]) => Math.abs(r.meters - m) < 1))) {
      rows[sport].push({ meters: r.meters, label: r.label || "", preset: false, time: fmtClock(r.seconds), off: Boolean(r.off) });
    }
    rows[sport].push({ meters: null, label: "", preset: false, time: "" });  // immer eine freie Zeile
  }
  ride = { use_own: true, ...(inputs.ride || {}) };
  const s = state.settings;
  hr = { ...Object.fromEntries(HR_KEYS.map((k) => [k, s[k] ?? ""])), ...(inputs.hr || {}) };
  vo2 = { ...(inputs.vo2 || {}) };
  if (!vo2.weight && s.weight) vo2.weight = s.weight;
}

// Grenzen wie im Server (schemas.py): halb eingetippte Werte (z. B. „4“ auf dem Weg zu 48) nicht schicken
const hrRange = (key) => meta.threshold_limits[key];
const VO2_RANGE = { weight: [25, 250], rest_hr: [25, 120], cooper_m: [500, 6000], p5: [1, 3000] };
const within = (v, [lo, hi]) => {
  const n = Number(String(v ?? "").replace(",", "."));
  return v === "" || v == null || Number.isNaN(n) || n < lo || n > hi ? null : n;
};

function collect() {
  const results = (sport) => rows[sport]
    .map((r) => ({ meters: r.meters, seconds: parseTime(r.time), label: r.label, off: Boolean(r.off) }))
    .filter((r) => r.meters > 0 && r.seconds);  // ohne Strecke oder Zeit zählt eine Zeile nicht
  const num = (v) => (v === "" || v == null || Number.isNaN(Number(v)) || Number(v) <= 0 ? null : Number(v));
  return {
    run: { results: results("run") }, swim: { results: results("swim") }, row: { results: results("row") },
    ride: Object.fromEntries(Object.entries(ride).map(([k, v]) => [k, k === "use_own" ? Boolean(v) : num(v)])),
    hr: Object.fromEntries(HR_KEYS.map((k) => [k, within(hr[k], hrRange(k))])),
    vo2: {
      sex: vo2.sex || null, row_experienced: vo2.row_experienced ?? null,
      ...Object.fromEntries(Object.entries(VO2_RANGE).map(([k, range]) => [k, within(vo2[k], range)])),
    },
  };
}

function rowsHtml(sport) {
  const own = sport === "run" ? ownRunChips() : sport === "swim" && sources.garmin_css
    ? `<p class="hint">Garmin misst deine CSS mit ${secToPace(sources.garmin_css)} /100 m – zum Vergleich.</p>` : "";
  return `<div class="zc-rows">${rows[sport].map((r, i) => {
    const name = r.preset ? r.label : `${r.meters ? fmtNum(sport === "run" ? r.meters / 1000 : r.meters) : "?"} ${CUSTOM_UNIT[sport]}`;
    return `<div class="zc-row${r.off ? " off" : ""}${r.time && !r.meters ? " incomplete" : ""}">
      <input type="checkbox" class="zc-use" data-sport="${sport}" data-i="${i}" data-field="use" ${r.off ? "" : "checked"}
        title="Mitrechnen" aria-label="${escapeHtml(name)} mitrechnen">
      ${r.preset ? `<span class="grow">${escapeHtml(r.label)}</span>`
        : `<span class="zc-dist grow"><input type="number" min="0" step="any" data-sport="${sport}" data-i="${i}" data-field="meters"
            value="${r.meters ? String(sport === "run" ? r.meters / 1000 : r.meters) : ""}" placeholder="Strecke"
            aria-label="Strecke in ${CUSTOM_UNIT[sport]}"> ${CUSTOM_UNIT[sport]}</span>`}
      <input data-sport="${sport}" data-i="${i}" data-field="time" value="${escapeHtml(r.time)}" inputmode="numeric"
        placeholder="${sport === "run" && r.meters > 15000 ? "h:mm:ss" : "mm:ss"}" aria-label="Zeit ${escapeHtml(name)}">
    </div>`;
  }).join("")}</div>
  <p class="hint warn zc-incomplete">Eine Zeit ohne Strecke zählt nicht – trag die Strecke ein.</p>
  <p class="hint">Haken weg = Ergebnis bleibt gemerkt, rechnet aber nicht mit (z. B. ein Rennen mit Einbruch).</p>${own}`;
}

function ownRunChips() {
  const chips = [];
  for (const r of (sources.races || []).filter((x) => x.sport === "run").slice(0, 6)) {
    chips.push(`<button type="button" class="zc-chip" data-own-run="${r.meters}:${r.seconds}"
      title="${escapeHtml(r.name)}">${fmtDate(r.date, { day: "2-digit", month: "2-digit", year: "2-digit" })} · ${fmtNum((r.meters / 1000).toFixed(1))} km in ${fmtClock(r.seconds)}</button>`);
  }
  const p = sources.garmin_predictions || {};
  const garmin = Object.keys(p).length
    ? `<button type="button" class="zc-chip" id="zc-garmin-pred">Garmin-Prognose einsetzen</button>` : "";
  if (!chips.length && !garmin) return "";
  return `<div class="zc-own"><span class="field-label">Aus deinen Daten</span><div class="zc-chips">${chips.join("")}${garmin}</div>
    ${garmin ? `<p class="hint">Die Garmin-Prognose ist selbst eine Schätzung (aus VO2max und Training) – echte Wettkampfzeiten sind besser.</p>` : ""}</div>`;
}

const FTP_TESTS = {  // Vorlage → Auswahltext, Ablauf und die Felder für das Ergebnis
  ftp_20: { label: "20 min", text: "5 min hart, 10 min locker, dann 20 min Vollgas. FTP = 95 % davon.", fields: [["p20", "20 min, Ø Leistung"]] },
  ftp_ramp: { label: "Rampe", text: "Jede Minute mehr Watt bis zum Abbruch. FTP = 75 % der besten Minute.", fields: [["ramp", "Beste Minute"]] },
  ftp_cp: { label: "3 + 12", text: "3 min Vollgas, 30 min locker, 12 min Vollgas (Critical Power).", fields: [["cp_short", "3 min, Ø Leistung"], ["cp_long", "12 min, Ø Leistung"]] },
  ftp_12: { label: "1 + 12", text: "1 min Sprint, 20 min sehr locker, 12 min Vollgas. FTP = 12 min − 5 % der Sprint-Minute.", fields: [["p1", "Sprint 1 min, Ø"], ["p12", "12 min, Ø Leistung"]] },
};
let ftpTest = "";   // gewählter Test im Bereich Rad
let testDate = "";  // Datum für „Als Training eintragen“
const tomorrow = () => { const d = new Date(); d.setDate(d.getDate() + 1); return d.toLocaleDateString("sv-SE"); };

function rideHtml() {
  const f = (key, label) => `<label class="zc-row"><span>${label}</span>
    <span class="zc-unit"><input type="number" min="0" data-ride="${key}" value="${ride[key] ?? ""}"> W</span></label>`;
  ftpTest ||= Object.keys(FTP_TESTS).find((k) => FTP_TESTS[k].fields.some(([key]) => ride[key])) || "ftp_20";
  const test = FTP_TESTS[ftpTest], own = sources.ride_estimates || [];
  const pick = Object.entries(FTP_TESTS).map(([k, v]) =>
    `<label><input type="radio" name="zc-test" data-test value="${k}" ${k === ftpTest ? "checked" : ""}><span>${v.label}</span></label>`).join("");
  return `<div class="zc-rows">${f("ftp", "Bekannte FTP")}</div>
    <span class="field-label">FTP-Test</span>
    <div class="segmented" role="radiogroup" aria-label="FTP-Test">${pick}</div>
    <p class="hint">${test.text}</p>
    <div class="zc-rows">${test.fields.map(([key, label]) => f(key, label)).join("")}</div>
    <div class="zc-plan"><input type="date" data-test-date value="${testDate || tomorrow()}" aria-label="Datum für den Test">
      <button type="button" class="small" data-ftp-test="${ftpTest}">Test eintragen</button></div>
    ${own.length ? `<label class="inline"><input type="checkbox" data-ride="use_own" ${ride.use_own ? "checked" : ""}>
      Meine Leistungskurve einbeziehen (${own.length} Schätzung${own.length === 1 ? "" : "en"} aus 90 Tagen)</label>` : ""}`;
}

async function planFtpTest(kind) {
  const date = page.querySelector("[data-test-date]").value;
  if (!date) return toast("Erst ein Datum wählen.");
  const t = await api(`/api/templates/${kind}?sport=ride`);
  const workout = Object.fromEntries(["sport", "name", "description", "target", "template", "steps"].map((k) => [k, t[k]]));
  const res = await api("/api/workouts", { method: "POST", body: { ...workout, date, status: "planned" } });
  const errors = Object.values(res.errors || {});
  toast(`${t.name} am ${fmtDate(date)} eingetragen${errors.length ? ` – Senden fehlgeschlagen: ${errors.join(", ")}` : ""}`, errors.length ? 8000 : 3500);
  dataChanged();
}

// Nach dem Import: erkannten FTP-Test zeigen und fragen, ob die neue FTP gelten soll
export async function checkFtpTest() {
  const test = await api("/api/ftp-test");
  if (!test) return;
  const box = $("#ftp-dialog");
  const origin = state.settings.threshold_meta?.ftp?.source || "standard";
  const before = !test.current ? "bisher unbekannt" : meta.threshold_unconfirmed.includes(origin)
    ? `bisher ${test.current} W (${meta.threshold_sources[origin]}, nicht gemessen)` : `bisher ${test.current} W`;
  $("#ftp-text").textContent = `${test.test} am ${fmtDate(test.date)} („${test.name}“): FTP ${test.ftp} W – ${before}.`;
  box.returnValue = "";
  box.showModal();
  box.addEventListener("close", async () => {
    if (!["accept", "keep"].includes(box.returnValue)) return;  // Escape: beim nächsten Mal wieder fragen
    try {
      state.settings = await api(`/api/ftp-test/${encodeURIComponent(test.activity_id)}`, { method: "POST", body: { accept: box.returnValue === "accept" } });
      if (box.returnValue === "accept") { toast(`FTP ist jetzt ${test.ftp} W`); dataChanged(); }
    } catch (e) { toast(e.message, 6000); }
  }, { once: true });
}

function hrHtml() {
  const f = (key, label) => `<label class="zc-row"><span>${label}</span>
    <span class="zc-unit"><input type="number" min="0" data-hr="${key}" value="${hr[key] ?? ""}"> bpm</span></label>`;
  return `<div class="zc-rows">${f("max_hr", "Maximalpuls")}${f("lthr_run", "LTHR Laufen")}${f("lthr_ride", "LTHR Rad")}${f("lthr_row", "LTHR Rudern")}</div>
    <p class="hint">Vorausgefüllt aus den Einstellungen. LTHR = Ø Puls der letzten 20 min eines 30-min-Tests in der Sportart.</p>`;
}

function vo2Html() {
  const f = (key, label, unit, attrs = "", hint = "") => `<label class="zc-row"><span>${label}${hint}</span>
    <span class="zc-unit"><input type="number" min="0" step="any" ${attrs} value="${(key in hr && attrs.includes("data-hr") ? hr[key] : vo2[key]) ?? ""}"><i class="zc-u">${unit}</i></span></label>`;
  const own = sources.vo2 || {};
  const sex = (v, label) => `<label><input type="radio" name="zc-sex" data-vo2="sex" value="${v}" ${vo2.sex === v ? "checked" : ""}><span>${label}</span></label>`;
  const trained = (v, label) => `<label><input type="radio" name="zc-row-trained" data-vo2="row_experienced" value="${v}" ${vo2.row_experienced === v ? "checked" : ""}><span>${label}</span></label>`;
  return `<div class="zc-rows">
      ${f("weight", "Gewicht", "kg", 'data-vo2="weight"')}
      ${f("rest_hr", "Ruhepuls", "bpm", 'data-vo2="rest_hr"')}
      ${f("max_hr", "Maximalpuls", "bpm", 'data-hr="max_hr"')}
    </div>
    <p class="hint">Ruhepuls morgens im Liegen messen, Maximalpuls am besten aus einem harten Test – nicht aus „220 − Alter“.</p>
    <span class="field-label">Tests</span>
    <div class="zc-rows">
      ${f("cooper_m", "Cooper-Test (12 min)", "m", 'data-vo2="cooper_m"')}
      ${f("p5", "Rad: 5 min Vollgas, Ø", "W", `data-vo2="p5" placeholder="${own.p5 ? Math.round(own.p5) : ""}"`)}
    </div>
    ${own.p5 && !vo2.p5 ? `<p class="hint">Leer = deine besten 5 min der letzten 90 Tage (${Math.round(own.p5)} W).</p>` : ""}
    <span class="field-label">Für Ruder-Formel und Puls-Methode</span>
    <div class="segmented" role="radiogroup" aria-label="Geschlecht">${sex("m", "Mann")}${sex("f", "Frau")}</div>
    <span class="field-label">Seit Jahren mindestens 4-mal pro Woche Rudern?</span>
    <div class="segmented" role="radiogroup" aria-label="Seit Jahren mindestens 4-mal pro Woche Rudern?">${trained(true, "Ja")}${trained(false, "Nein")}</div>
    <p class="hint">Außerdem genutzt: Laufzeiten, Rampentest (Rad) und 2000 m (Rudern) aus den anderen Bereichen${Object.keys(own.garmin || {}).length ? " sowie die VO2max deiner Garmin-Uhr" : ""}.</p>`;
}

function renderInputs() {
  for (const el of page.querySelectorAll("[data-zc]")) {
    const sport = el.dataset.zc;
    el.innerHTML = sport === "ride" ? rideHtml() : sport === "hr" ? hrHtml() : sport === "vo2" ? vo2Html() : rowsHtml(sport);
  }
}

// --- Ergebnisse

const LEVEL = { high: "gut belegt", medium: "brauchbar", low: "unsicher", none: "" };

// Bereichsdiagramm: je Modell ein Balken, dahinter das Band der wahrscheinlichen Zone 2.
// Tempo: schneller = weiter rechts (kleinere Sekunden), Watt: mehr = weiter rechts.
function rangeChart(models, band, fmt, pace) {
  const values = models.flatMap((m) => [m.lo, m.hi]).concat([band.lo, band.hi]);
  let min = Math.min(...values), max = Math.max(...values);
  const pad = (max - min) * 0.08 || 5;
  min -= pad; max += pad;
  const x = (v) => (pace ? (max - v) / (max - min) : (v - min) / (max - min)) * 100;
  const left = (a, b) => Math.min(x(a), x(b)), width = (a, b) => Math.abs(x(a) - x(b));
  return `<div class="zc-chart" role="img" aria-label="Zone 2 je Modell">
    <div class="zc-band" style="--l:${left(band.lo, band.hi) / 100};--w:${width(band.lo, band.hi) / 100}"></div>
    ${models.map((m) => `<div class="zc-bar-row">
      <span class="zc-bar-label">${escapeHtml(m.name)}<small>${escapeHtml(m.detail)}</small></span>
      <span class="zc-track"><i style="left:${left(m.lo, m.hi)}%;width:${width(m.lo, m.hi)}%"
        title="${escapeHtml(m.name)}: ${fmt(pace ? m.hi : m.lo)}–${fmt(pace ? m.lo : m.hi)}"></i></span>
    </div>`).join("")}
    <div class="zc-axis"><span>${pace ? "langsamer" : "weniger"}</span><span>${pace ? "schneller" : "mehr"}</span></div>
  </div>`;
}

function hero(label, value, unit, sub = "") {
  return `<div class="zc-hero"><span class="field-label">${label}</span><b>${value}<small> ${unit}</small></b>${sub ? `<span class="muted small">${sub}</span>` : ""}</div>`;
}

function hrLine(sport) {
  const z = result.hr?.zone2?.[sport];
  if (!z) return "Mit Maximalpuls oder LTHR (Bereich Puls) gibt es Zone 2 auch als Puls.";
  const lthr = hr[meta.lthr_keys[sport]];
  const basis = z.method.startsWith("Zonenmodell") ? ` bei LTHR ${lthr}` : ` bei Max-Puls ${hr.max_hr}`;
  return `Puls ${z.low}–${z.high} bpm · ${escapeHtml(z.method)}${basis} (Bereich Puls)`;
}

function applyRow(sport, value, text, current, currentText) {
  const same = current != null && Math.round(current) === Math.round(value);
  return `<div class="zc-apply">
    <div><span class="field-label">${sport === "ride" ? "FTP" : sport === "swim" ? "CSS" : "Schwellentempo (≈ 60 min)"}</span>
      <b>${text}</b><span class="muted small">${current ? `eingestellt: ${currentText}` : "noch nicht eingestellt"}</span></div>
    <button type="button" class="small ${same ? "" : "primary"}" data-apply="${sport}" data-value="${value}" ${same ? "disabled" : ""}>
      ${same ? "Ist eingestellt" : "Übernehmen"}</button>
  </div>`;
}

function details(sport, inner = "") {
  return `${inner}<details class="zc-more"><summary>So wird gerechnet</summary><p>${METHOD[sport]}</p>
    <ul>${SOURCES[sport].map(([t, u]) => `<li><a href="${u}" target="_blank" rel="noopener">${escapeHtml(t)}</a></li>`).join("")}</ul></details>`;
}

function confidence(c) {
  return c && c.level !== "none" ? `<p class="zc-conf ${c.level}"><b>${LEVEL[c.level]}</b> ${escapeHtml(c.text)}</p>` : "";
}

const empty = (text) => `<div class="zc-empty"><p>${text}</p></div>`;

// Zeiten außerhalb der Formeln (unter 3,5 min, über 5 h) nennen statt still weglassen
const droppedHint = (r) => (r?.dropped?.length ? `<p class="hint">Nicht mitgerechnet: ${r.dropped.map((d) =>
  `${fmtNum(d.meters / 1000)} km in ${fmtClock(d.seconds)} (${escapeHtml(d.reason)})`).join(", ")} – außerhalb der Daniels-Formeln.</p>` : "");

function renderRun(r) {
  if (!r || !r.vdot) return empty("Trag mindestens eine Zeit ein – zum Beispiel deinen letzten 10-km-Lauf.") + droppedHint(r);
  const pace = (s) => `${secToPace(s)}`;
  const models = r.models.map((m) => ({ name: m.name, detail: m.detail, lo: m.fast, hi: m.slow }));
  const KM = { "5k": 5, "10k": 10, half: 21.0975, marathon: 42.195 };
  const pred = Object.entries(r.predictions).map(([k, s]) => {
    const own = r.results.find((x) => Math.abs(x.meters - KM[k] * 1000) < KM[k] * 10);
    return `<tr><td>${{ "5k": "5 km", "10k": "10 km", half: "Halbmarathon", marathon: "Marathon" }[k]}</td><td>${fmtClock(s)}</td>
      <td>${pace(s / KM[k])} /km</td><td>${own ? fmtClock(own.seconds) : ""}</td></tr>`;
  }).join("");
  const daniels = Object.values(r.daniels).map((p) => `<tr><td>${escapeHtml(p.label)}</td><td colspan="3">${pace(p.fast)}–${pace(p.slow)} /km</td></tr>`).join("");
  const friel = r.friel.map((z) => `<tr><td>${z.zone}</td><td colspan="3">${z.slow && z.fast ? `${pace(z.fast)}–${pace(z.slow)}` : z.fast ? `langsamer als ${pace(z.fast)}` : `schneller als ${pace(z.slow)}`} /km</td></tr>`).join("");
  return hero("Zone 2 (Zonenmodell)", `${pace(r.zone2.fast)}–${pace(r.zone2.slow)}`, "/km", hrLine("run"))
    + rangeChart(models, { lo: r.zone2.fast, hi: r.zone2.slow }, pace, true)
    + applyRow("run", r.threshold_pace, `${pace(r.threshold_pace)} /km`, r.current, `${pace(r.current || 0)} /km`)
    + confidence(r.confidence)
    + droppedHint(r) + (r.note ? `<p class="hint">${escapeHtml(r.note)}</p>` : "")
    + (r.riegel ? `<p class="hint">Ausdauerprofil: Exponent ${fmtNum(r.riegel.exponent)} (üblich ${fmtNum(r.riegel.usual)}) – ${escapeHtml(r.riegel.text)}.</p>` : "")
    + details("run", `<details class="zc-more"><summary>VDOT ${fmtNum(r.vdot)}: Prognosen und Trainingstempi</summary>
        <p class="muted small">Grundlage: ${escapeHtml(r.basis)}</p>
        <table class="zc-table"><tr><th>Prognose</th><th>Zeit</th><th>Tempo</th><th>Deine Zeit</th></tr>${pred}
          <tr><th colspan="4">Daniels</th></tr>${daniels}<tr><th colspan="4">Friel (Tempo-Zonen)</th></tr>${friel}</table>
        <p class="hint">Eine Kurve durch alle Ergebnisse: Streuen sie stark, weichen die Prognosen – besonders für kurze
          Strecken – von deinen echten Zeiten ab. Die Schwelle (≈ 60 min) liegt in der Mitte und ist am verlässlichsten.</p></details>`);
}

function renderRide(r) {
  if (!r) return empty("Trag einen Wert ein – deine FTP, einen 20-min-Test oder einen Rampentest.");
  const w = (v) => `${Math.round(v)}`;
  const models = r.models.map((m) => ({ name: m.name, detail: m.detail, lo: m.low, hi: m.high }));
  const cands = r.candidates.map((c) => `<li>${escapeHtml(c.method)}: <b>${c.watts} W</b></li>`).join("");
  const zones = r.zones.map((z) => `<tr><td>${escapeHtml(z.zone)}</td><td>${z.high == null ? `über ${z.low}` : z.low ? `${z.low}–${z.high}` : `bis ${z.high}`} W</td></tr>`).join("");
  return hero("Zone 2 (Zonenmodell)", `${r.zone2.low}–${r.zone2.high}`, "W", hrLine("ride"))
    + rangeChart(models, { lo: r.zone2.low, hi: r.zone2.high }, w, false)
    + applyRow("ride", r.ftp, `${r.ftp} W`, r.current, `${r.current} W`)
    + confidence(r.confidence)
    + (r.zones[1].low < r.zone2.low ? `<p class="hint">Coggan zählt schon ab 56 % FTP (${r.zones[1].low} W) als Grundlage –
        lockere lange Ausfahrten zwischen ${r.zones[1].low} und ${r.zone2.low} W sind auch Grundlage.</p>` : "")
    + `<ul class="zc-cands">${cands}</ul>`
    + details("ride", `<details class="zc-more"><summary>Alle Zonen nach Coggan</summary><table class="zc-table">${zones}</table></details>`);
}

function renderPaceSport(sport, r, empty_text, label) {
  if (!r) return empty(empty_text);
  const value = sport === "swim" ? r.css : r.threshold_pace;
  const range = (z) => (z.slow == null ? `schneller als ${secToPace(z.fast)}` : z.fast == null ? `langsamer als ${secToPace(z.slow)}`
    : `${secToPace(z.fast)}–${secToPace(z.slow)}`);
  const zones = r.zones.map((z) => `<tr><td>${z.zone}</td><td>${range(z)} ${UNIT[sport]}</td></tr>`).join("");
  return hero("Zone 2 (Zonenmodell)", `${secToPace(r.zone2.fast)}–${secToPace(r.zone2.slow)}`, UNIT[sport], escapeHtml(r.zone2.method))
    + applyRow(sport, value, `${secToPace(value)} ${UNIT[sport]}`, r.current, `${secToPace(r.current || 0)} ${UNIT[sport]}`)
    + confidence(r.confidence)
    + `<p class="hint">${escapeHtml(r.basis)}${label ? ` · ${label}` : ""}</p>`
    + (r.long?.length ? `<p class="hint">Nur zum Vergleich, nicht in der CSS: ${r.long.map((l) => `${fmtNum(l.meters)} m in
        ${fmtClock(l.seconds)} = ${secToPace(l.pace)} /100 m`).join(", ")}. Die CSS entspricht etwa 30 min Vollgas – über
        lange Strecken ist man normal langsamer.</p>` : "")
    + details(sport, `<details class="zc-more" open><summary>Zonen (Zonenmodell der App)</summary><table class="zc-table">${zones}</table></details>`);
}

function renderHr(r) {
  if (!r) return empty("Trag deinen Maximalpuls oder deine LTHR ein.");
  const table = (list) => `<table class="zc-table">${list.map((z) => `<tr><td>${z.zone}</td><td>${z.low == null ? `bis ${z.high}` : z.high == null ? `ab ${z.low}` : `${z.low}–${z.high}`} bpm</td></tr>`).join("")}</table>`;
  const z2 = Object.entries(r.zone2).map(([sport, z]) => `<li><b>${SPORT_NAME[sport]}: ${z.low}–${z.high} bpm</b> <span class="muted small">${escapeHtml(z.method)}</span></li>`).join("");
  const s = state.settings;
  const changed = HR_KEYS.filter((k) => hr[k] && Number(hr[k]) !== s[k]);
  const own = ["run", "ride", "row"].filter((k) => r[k]);
  return `<div class="zc-hero"><span class="field-label">Zone 2 als Puls</span><ul class="zc-hr-list">${z2}</ul></div>
    ${changed.length ? `<div class="zc-apply"><div><span class="field-label">Pulswerte</span><b>${changed.map((k) => `${HR_LABEL[k]} ${hr[k]}`).join(" · ")}</b></div>
      <button type="button" class="small primary" data-apply="hr">Übernehmen</button></div>` : ""}
    <div class="zc-hr-tables">
      ${own.map((k) => `<div><span class="field-label">${SPORT_NAME[k]} (% LTHR, wie die Watt-/Tempozonen)</span>${table(r[k])}</div>`).join("")}
      ${r.max && !own.length ? `<div><span class="field-label">% Maximalpuls (Garmin-Standard)</span>${table(r.max)}</div>` : ""}
    </div>
    ${r.max && own.length ? `<details class="zc-more"><summary>Generische Zonen nach % Maximalpuls – nicht verwenden</summary>
      <p class="hint warn">Das 50/60/70/80/90-%-Schema passt nicht zu deinen LTHR-Zonen (Z2 hier ${r.max[1].low}–${r.max[1].high}
        bpm). Wer nach beiden Tabellen trainiert, trainiert in ganz verschiedenen Bereichen – nimm die LTHR-Zonen.</p>
      ${table(r.max)}</details>` : ""}` + details("hr");
}

// Punktdiagramm: je Methode Wert ± Schätzfehler; grünes Band = Bereich, in dem die übereinstimmenden Methoden liegen,
// senkrechter Strich = Vorschlag. Methoden außerhalb sind grau (Ausreißer).
function vo2Chart(estimates, r) {
  const values = estimates.flatMap((e) => [e.value * (1 - e.error), e.value * (1 + e.error)]);
  const min = Math.floor(Math.min(...values) - 1), max = Math.ceil(Math.max(...values) + 1);
  const x = (v) => ((v - min) / (max - min)) * 100;
  const band = r.confidence.level === "low" ? "" :
    `<div class="zc-band" style="--l:${x(r.low) / 100};--w:${(x(r.high) - x(r.low)) / 100}"></div>`;
  return `<div class="zc-chart" role="img" aria-label="VO2max je Methode">
    ${band}<div class="zc-mark" style="--l:${x(r.value) / 100}"></div>
    ${estimates.map((e) => `<div class="zc-bar-row${e.agrees ? "" : " off"}">
      <span class="zc-bar-label">${escapeHtml(e.name)}<small>${escapeHtml(e.detail)}</small></span>
      <span class="zc-track zc-dots" title="${escapeHtml(e.name)}: ${fmtNum(e.value)} (± ${Math.round(e.error * 100)} %)${e.note ? ` – ${escapeHtml(e.note)}` : ""}">
        <i style="left:${x(e.value * (1 - e.error))}%;width:${x(e.value * (1 + e.error)) - x(e.value * (1 - e.error))}%"></i>
        <b style="left:${x(e.value)}%"></b><em style="left:${x(e.value)}%">${fmtNum(e.value)}</em></span>
    </div>`).join("")}
    <div class="zc-axis"><span>${min}</span><span>ml/kg/min</span><span>${max}</span></div>
  </div>`;
}

const VO2_SPORT = { run: "Laufen", ride: "Rad", row: "Rudern" };

function renderVo2(v) {
  if (!v) return empty("Trag Laufzeiten, einen Rampentest oder deinen Ruhe- und Maximalpuls ein – jede Angabe ist eine weitere Methode.");
  const sports = Object.entries(VO2_SPORT).filter(([k]) => v[k]?.result);
  const summary = `<div class="zc-vo2-sum">${sports.map(([k, label]) => `<div class="zc-hero"><span class="field-label">${label}</span>
      <b>${fmtNum(v[k].result.value)}</b><span class="muted small">${fmtNum(v[k].result.low)}–${fmtNum(v[k].result.high)}</span></div>`).join("")}</div>`;
  const noted = new Set();  // Hinweis je Methode nur einmal (das Herzfrequenz-Verhältnis steht in jeder Sportart)
  const blocks = sports.map(([k, label]) => {
    const s = v[k];
    const notes = s.estimates.filter((e) => e.note && !noted.has(e.key) && noted.add(e.key)).map((e) => `<li><b>${escapeHtml(e.name)}:</b> ${escapeHtml(e.note)}</li>`).join("");
    return `<section class="zc-vo2"><h3>${label}: wahrscheinlich ${fmtNum(s.result.value)} <small>ml/kg/min</small></h3>
      ${vo2Chart(s.estimates, s.result)}${confidence(s.result.confidence)}
      ${s.missing.length ? `<p class="hint">Weitere Methoden mit: ${s.missing.map(escapeHtml).join(", ")}.</p>` : ""}
      ${notes ? `<ul class="zc-notes">${notes}</ul>` : ""}</section>`;
  }).join("");
  const without = Object.entries(VO2_SPORT).filter(([k]) => !v[k]?.result)
    .map(([k, label]) => `${label} (fehlt: ${(v[k]?.missing || []).filter((m) => !m.startsWith("Ruhepuls")).map(escapeHtml).join(", ") || "Angaben"})`);
  const dropped = new Map(Object.keys(VO2_SPORT).flatMap((k) => v[k]?.dropped || []).map((d) => [d.key, d]));
  const droppedText = [...dropped.values()].map((d) => `${escapeHtml(d.name)} (${fmtNum(d.value)})`).join(", ");
  return `<p class="muted small zc-vo2-unit">Maximale Sauerstoffaufnahme in ml/kg/min</p>${summary}${blocks}
    ${droppedText ? `<p class="hint">Nicht mitgerechnet: ${droppedText} – so eine VO2max gibt es praktisch nicht. Bitte die Eingaben prüfen.</p>` : ""}
    ${without.length ? `<p class="hint">Noch ohne Schätzung: ${without.join(" · ")}. Schwimmen: keine geprüfte Feldtest-Formel.</p>` : ""}`
    + details("vo2");
}

function renderOutputs() {
  $("#zc-out-run").innerHTML = renderRun(result.run);
  $("#zc-out-ride").innerHTML = renderRide(result.ride);
  $("#zc-out-swim").innerHTML = renderPaceSport("swim", result.swim, "Trag die Zeiten über 400 m und 200 m ein.");
  $("#zc-out-row").innerHTML = renderPaceSport("row", result.row, "Trag deine Zeit über 2000 m ein.",
    result.row ? `Anstieg ${fmtNum(result.row.k_per_doubling)} s je Verdopplung` : "");
  $("#zc-out-hr").innerHTML = renderHr(result.hr);
  $("#zc-out-vo2").innerHTML = renderVo2(result.vo2);
}

async function calculate() {
  result = await api("/api/zones", { method: "POST", body: collect() });
  renderOutputs();
}

function schedule() {
  clearTimeout(timer);
  timer = setTimeout(() => calculate().catch((e) => toast(e.message, 6000)), 350);
}

// --- Übernehmen in die Einstellungen

async function apply(sport, value) {
  const values = sport === "hr"
    ? Object.fromEntries(HR_KEYS.filter((k) => hr[k] && Number(hr[k]) !== state.settings[k]).map((k) => [k, Math.round(Number(hr[k]))]))
    : { [APPLY[sport]]: Math.round(Number(value)) };
  // aus Wettkampf- und Testergebnissen → Herkunft „Test“ (Garmin überschreibt das nur mit einem neueren Garmin-Wert)
  const body = { ...values, threshold_meta: Object.fromEntries(Object.keys(values).map((k) => [k, { source: sport === "hr" ? "manuell" : "test" }])) };
  state.settings = await api("/api/settings", { method: "PUT", body });
  toast("In die Einstellungen übernommen");
  (state.settings.threshold_hints || []).forEach((h) => toast(h.text, 10000));
  dataChanged();  // rechnet auch hier neu (bindZones)
}

// --- Anzeigen und Verdrahten

// Bei jedem Öffnen der Seite; angefangene Eingaben bleiben stehen
async function load() {
  const say = (html) => page.querySelectorAll(".zc-out").forEach((el) => (el.innerHTML = html));
  if (!rows.run) say(empty("Lade deine Zeiten und Schwellen …"));
  try {
    sources = await api("/api/zones/sources");
    if (!rows.run) initRows(sources.inputs || {});
    renderInputs();
    await calculate();
  } catch (e) {
    say(empty(`Die Zonen ließen sich nicht laden. ${escapeHtml(e.message)}`));
  }
}

function showSection(part) {
  const tabs = [...$("#zones-tabs").children], find = (name) => tabs.find((a) => a.hash === `#zonen/${name}`);
  const tab = find(part) || find(state.settings.main_sport) || tabs[0];
  tabs.forEach((a) => (a === tab ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  tab.scrollIntoView({ block: "nearest", inline: "center" });
  page.querySelectorAll("[data-panel]").forEach((p) => (p.hidden = tab.hash !== `#zonen/${p.dataset.panel}`));
}

export function bindZones() {
  onPage("zonen", (part, changed) => {
    showSection(part);
    if (changed || !rows.run) load();
    else { page.scrollTo(0, 0); scrollTo(0, 0); }  // schmal scrollt das Fenster statt der Seite
  });
  // z. B. Schwellen in den Einstellungen geändert, die sich über dieser Seite öffnen
  onDataChanged(() => { if (rows.run && document.body.dataset.page === "zonen") calculate().catch((e) => toast(e.message, 6000)); });
  page.addEventListener("input", (e) => {
    const t = e.target, d = t.dataset;
    if (d.field) {
      const row = rows[d.sport][d.i];
      if (d.field === "use") {
        row.off = !t.checked;
        t.closest(".zc-row").classList.toggle("off", row.off);
        schedule();
        return;
      }
      if (d.field === "time") row.time = t.value;
      else row.meters = t.value === "" ? null : Number(t.value.replace(",", ".")) * (d.sport === "run" ? 1000 : 1);
      t.closest(".zc-row").classList.toggle("incomplete", Boolean(row.time && !row.meters));
      // letzte freie Zeile benutzt → neue freie Zeile anhängen
      const last = rows[d.sport].at(-1);
      if (!last.preset && (last.meters || last.time)) {
        rows[d.sport].push({ meters: null, label: "", preset: false, time: "" });
        t.closest(".zc-in").innerHTML = rowsHtml(d.sport);
        page.querySelector(`[data-sport="${d.sport}"][data-i="${d.i}"][data-field="${d.field}"]`)?.focus();
      }
    } else if ("test" in d) {
      ftpTest = t.value;
      const box = page.querySelector('[data-zc="ride"]');
      box.innerHTML = rideHtml();
      box.querySelector("[data-test]:checked").focus();
      return;
    } else if ("testDate" in d) {
      testDate = t.value;
      return;
    } else if (d.ride) {
      ride[d.ride] = t.type === "checkbox" ? t.checked : t.value;
    } else if (d.hr) {
      hr[d.hr] = t.value;
      // Maximalpuls steht in „Puls“ und „VO2max“ – das andere Feld mitziehen
      page.querySelectorAll(`[data-hr="${d.hr}"]`).forEach((el) => { if (el !== t) el.value = t.value; });
    } else if (d.vo2) {
      vo2[d.vo2] = d.vo2 === "row_experienced" ? t.value === "true" : t.value;
    } else return;
    schedule();
  });
  page.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.ftpTest) {
      planFtpTest(b.dataset.ftpTest).catch((err) => toast(err.message, 6000));
    } else if (b.dataset.apply) {
      apply(b.dataset.apply, b.dataset.value).catch((err) => toast(err.message, 6000));
    } else if (b.dataset.ownRun) {  // eigenen Wettkampf in die passende oder eine freie Zeile
      const [meters, seconds] = b.dataset.ownRun.split(":").map(Number);
      const target = rows.run.find((r) => r.preset && Math.abs(r.meters - meters) < meters * 0.02)
        || rows.run.find((r) => !r.preset && !r.meters && !r.time);
      Object.assign(target, target.preset ? { time: fmtClock(seconds) } : { meters, time: fmtClock(seconds) });
      if (!target.preset) rows.run.push({ meters: null, label: "", preset: false, time: "" });
      renderInputs();
      schedule();
    } else if (b.id === "zc-garmin-pred") {
      const p = sources.garmin_predictions, keys = { "5K": 5000, "10K": 10000, HalfMarathon: 21097.5, Marathon: 42195 };
      for (const [k, meters] of Object.entries(keys)) {
        const row = rows.run.find((r) => r.preset && r.meters === meters);
        if (row && p[k] && !row.time) row.time = fmtClock(p[k]);
      }
      renderInputs();
      schedule();
    }
  });
}
