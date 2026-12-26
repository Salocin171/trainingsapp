// Einrichtung in fünf Schritten: Sport → Uhr → Werte → Ziel → Zeiten & Autostart. Beim ersten Start automatisch,
// später über Einstellungen → „Einrichtung erneut durchgehen“.
import { $, api, dataChanged, meta, missing, showState, state, toast, withBusy } from "./core.js";
import { escapeHtml, secToPace, todayIso } from "./format.js";
import { NUMBER_THRESHOLDS, PACE_THRESHOLDS, PLATFORMS, RACE_GROUP } from "./labels.js";
import { guardClose, showPanel } from "./sheet.js";
import {
  connectIntervals, fillCalendarSelect, icsLinks, isDefaultPattern, loadYear, raceTypeOptions, refreshStatus, renderOrigins,
  showThresholdHints, showThresholds, thresholdProblem, thresholdValue,
} from "./settings.js";

const setupDialog = $("#setup-dialog");
const suform = $("#setup-form");
const STEPS = ["sport", "watch", "values", "goal", "times"];
const NUMBERS = ["weight", "week_hours", "birth_year"];
const THRESHOLDS = [...NUMBER_THRESHOLDS, ...PACE_THRESHOLDS];
// Tests, die einen geschätzten Wert ersetzen (Vorlagen bzw. Zonenrechner)
const TESTS = { ftp: "FTP-Test (Vorlage „FTP-Test 20 min“ oder Rampentest)", threshold_pace: "30-min-Lauf oder Wettkampfzeit im Zonenrechner",
  lthr_run: "30-min-Lauf (Ø Puls der letzten 20 min)", lthr_ride: "FTP-Test (Ø Puls der 20 min)", css: "CSS-Test 400 m + 200 m",
  row_pace: "2000-m-Test im Zonenrechner", lthr_row: "30 min Rudern (Ø Puls der letzten 20 min)", max_hr: "" };
const INTERVALS_PLATFORMS = ["polar", "suunto", "coros", "wahoo"];
// Wettkampfart, wenn die Sportart wechselt und die bisherige nicht passt
const DEFAULT_RACE = { triathlon: "tri_olympic", run: "run_half", ride: "ride_granfondo", row: "row_2k", swim: "swim_1500", strength: "other" };
let step = 0;
let garminProfile = {};  // von Garmin geholte Werte (beim Verbinden schon gespeichert)
let estimate = {};       // geschätzte Startwerte (Schlüssel → Wert); bleiben sie stehen, gelten sie als „geschätzt“
let baseline = "";       // Werte beim Öffnen, für die Rückfrage beim Schließen
let guard = { close: () => setupDialog.close() };

const radio = (name) => suform.querySelector(`[name="${name}"]:checked`)?.value || "";
const setRadio = (name, value) => suform.querySelectorAll(`[name="${name}"]`).forEach((r) => (r.checked = r.value === value));

function fillValues(values) {
  for (const key of [...NUMBERS, ...NUMBER_THRESHOLDS, "goal_name", "goal_date"]) if (values[key] !== undefined) suform[key].value = values[key] || "";
  for (const key of PACE_THRESHOLDS) if (values[key] !== undefined) suform[key].value = secToPace(values[key]);
  for (const key of ["sex", "level"]) if (values[key] != null) suform[key].value = values[key];
  if (values.race_type) suform.race_type.value = values.race_type;
  if (values.plant_based != null) suform.plant_based.checked = values.plant_based;
  if (values.availability != null) suform.availability.value = values.availability;
  if (values.calendar_ics) suform.calendar_ics.value = values.calendar_ics.join("\n");
}

function collect() {
  const num = (key) => (suform[key].value === "" ? undefined : Number(suform[key].value));
  const race = radio("goal_mode") === "race";
  return {
    main_sport: radio("main_sport") || "triathlon", watch_platform: radio("watch_platform"),
    ...Object.fromEntries(NUMBERS.map((k) => [k, num(k)])),
    ...Object.fromEntries(THRESHOLDS.map((k) => [k, thresholdValue(suform, k)])),  // leer = unbekannt (null)
    sex: suform.sex.value, level: suform.level.value,
    goal_name: race ? suform.goal_name.value.trim() : state.settings.goal_name,
    goal_date: race ? suform.goal_date.value : "", race_type: suform.race_type.value,
    plant_based: suform.plant_based.checked,
    availability: suform.availability.value.trim(), calendar_ics: icsLinks(suform.calendar_ics.value),
    mac_calendar: suform.mac_calendar.value,
    intervals_api_key: suform.intervals_api_key.value.trim(), intervals_athlete_id: suform.intervals_athlete_id.value.trim(),
  };
}

export function openSetup(start = "sport") {
  const s = state.settings;
  fillCalendarSelect(suform.mac_calendar, s.mac_calendar);
  setRadio("main_sport", s.main_sport || "triathlon");
  setRadio("watch_platform", s.watch_platform || (state.connected?.garmin ? "garmin" : ""));
  setRadio("goal_mode", s.goal_date || !s.setup_done ? "race" : "none");
  suform.race_type.innerHTML = raceTypeOptions(s.main_sport);
  fillValues({ ...s, weight: s.weight || "" });
  suform.intervals_api_key.value = s.intervals_api_key || "";
  suform.intervals_athlete_id.value = s.intervals_athlete_id || "";
  garminProfile = {};
  estimate = {};
  showState("#setup-estimate-state", "");
  renderOrigins(suform, s);
  const connected = state.connected?.garmin;
  showState("#setup-garmin-state", connected ? "✓ Garmin ist verbunden" : "", "ok");
  $("#btn-setup-garmin").textContent = connected ? "Neu verbinden" : "Mit Garmin verbinden";
  showState("#setup-intervals-state", state.connected?.intervals ? "✓ intervals.icu ist verbunden" : "", "ok");
  $("#setup-mfa").hidden = true;
  suform.garmin_code.value = suform.garmin_password.value = "";
  $("#setup-autostart").hidden = true;
  refreshAutostart().catch(() => {});
  renderDependent();
  baseline = JSON.stringify(collect());
  goTo(Math.max(0, STEPS.indexOf(start)));
  setupDialog.showModal();
}

// --- Schritte

function goTo(i) {
  step = i;
  showPanel(setupDialog, STEPS[i]);
  $("#setup-steps").querySelectorAll("li").forEach((li, n) => {
    li.classList.toggle("done", n < i);
    if (n === i) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
  });
  $("#btn-setup-back").hidden = i === 0;
  $("#btn-setup-next").hidden = i === STEPS.length - 1;
  $("#btn-setup-save").hidden = i !== STEPS.length - 1;
}

// Prüfen, bevor es weitergeht → Meldung oder ""
function problem(name) {
  if (name === "watch" && !radio("watch_platform")) return "Wähle aus, womit du aufzeichnest – oder „Keine Uhr“.";
  if (name === "values" && !(Number(suform.weight.value) > 0)) return "Bitte dein Gewicht eintragen (für die Ernährungswerte).";
  if (name === "values") return thresholdProblem(suform);
  if (name === "goal" && radio("goal_mode") === "race") {
    if (!suform.goal_date.value) return "Datum des Wettkampfs eintragen – oder „Ohne Wettkampf“ wählen.";
    if (suform.goal_date.value < todayIso()) return "Das Datum liegt in der Vergangenheit.";
  }
  if (name === "goal" && !(Number(suform.week_hours.value) > 0)) return "Wie viele Stunden trainierst du in einer normalen Woche?";
  return "";
}

function next() {
  const msg = problem(STEPS[step]);
  if (msg) return toast(msg, 5000);
  goTo(Math.min(step + 1, STEPS.length - 1));
}

function renderPlatforms() {
  const current = radio("watch_platform");
  $("#setup-platforms").innerHTML = Object.entries(PLATFORMS).map(([key, p]) => `
    <label class="choice compact">
      <input type="radio" name="watch_platform" value="${key}" ${key === current ? "checked" : ""}>
      <span class="choice-text"><b>${escapeHtml(p.label)}</b><small>${escapeHtml(p.via)}</small></span>
    </label>`).join("");
}

function renderDependent() {
  const main = radio("main_sport") || "triathlon";
  showThresholds(suform, main);
  const platform = radio("watch_platform");
  const detail = platform === "garmin" ? "garmin" : INTERVALS_PLATFORMS.includes(platform) ? "intervals" : platform;
  suform.querySelectorAll(".platform-detail").forEach((el) => (el.hidden = el.dataset.platform !== detail));
  suform.querySelectorAll(".platform-name").forEach((el) => (el.textContent = PLATFORMS[platform]?.label || "deine Uhr"));
  const race = radio("goal_mode") === "race";
  suform.querySelectorAll('[data-goal="race"]').forEach((el) => (el.hidden = !race));
  suform.querySelectorAll('[data-goal="none"]').forEach((el) => (el.hidden = race));
}

function onSportChange() {
  const main = radio("main_sport");
  const current = suform.race_type.value;
  suform.race_type.innerHTML = raceTypeOptions(main);
  const fits = state.raceTypes.find((t) => t.key === current)?.group === RACE_GROUP[main];
  suform.race_type.value = fits ? current : DEFAULT_RACE[main];
  if (main === "strength" && !suform.goal_date.value) setRadio("goal_mode", "none");  // Kraft: meist ohne Wettkampf
}

// --- Autostart: autostart.command für genau diesen Ordner ausführen (startet den Server als Hintergrunddienst neu)

function renderAutostart(a, text = "") {
  $("#setup-autostart").hidden = !a.supported;
  $("#autostart-folder").textContent = a.folder;
  const ok = a.installed && a.this_folder && a.active;
  $("#btn-autostart").textContent = ok ? "Neu einrichten" : "Autostart einrichten";
  $("#autostart-state").textContent = text || (ok ? "✓ Läuft als Hintergrunddienst für diesen Ordner"
    : a.installed && !a.this_folder ? "Eingerichtet, aber für einen anderen Ordner – hier neu einrichten"
      : a.installed ? "Eingerichtet, läuft gerade aber nicht – neu einrichten" : "");
}

async function refreshAutostart() {
  renderAutostart(await api("/api/setup/autostart"));
}

async function installAutostart() {
  const before = await api("/api/setup/autostart");
  const res = await api("/api/setup/autostart", { method: "POST" });
  if (res.restart === false) return renderAutostart(await api("/api/setup/autostart"), "✓ Eingerichtet.");
  renderAutostart(before, "Wird eingerichtet … die App startet dabei kurz neu.");
  // Warten, bis der Server als Dienst neu gestartet ist (andere Startzeit); beim ersten Mal kann das dauern (Pakete)
  for (let i = 0; i < 180; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    const now = await api("/api/setup/autostart").catch(() => null);
    if (now && now.started !== before.started && now.active) {
      renderAutostart(now, "✓ Eingerichtet – die App startet ab jetzt automatisch im Hintergrund.");
      refreshStatus();
      return;
    }
  }
  renderAutostart(before, `Hat nicht geklappt – Details im Log: ${res.log}`);
}

// --- Verbinden

async function connectGarmin() {
  const id = "#setup-garmin-state";
  const mfa = !$("#setup-mfa").hidden;
  if (missing(id, mfa ? [[suform.garmin_code, "Code"]]
    : [[suform.garmin_email, "E-Mail"], [suform.garmin_password, "Passwort"]])) return;
  const body = mfa ? { code: suform.garmin_code.value }
    : { email: suform.garmin_email.value, password: suform.garmin_password.value };
  showState(id, mfa ? "Code wird geprüft …" : "Verbinde mit Garmin … das kann einen Moment dauern.", "busy");
  let res;
  try {
    res = await api("/api/setup/garmin", { method: "POST", body });
  } catch (e) {
    return showState(id, e.message, "error");
  }
  if (res.mfa) {
    $("#setup-mfa").hidden = false;
    suform.garmin_code.focus();
    return showState(id, "Garmin hat dir einen Code geschickt – eintragen und nochmal klicken.");
  }
  suform.garmin_password.value = suform.garmin_code.value = "";
  $("#setup-mfa").hidden = true;
  garminProfile = res.profile || {};
  fillValues(garminProfile);
  state.settings = await api("/api/settings");  // Garmin-Werte sind schon gespeichert (Import rechnet damit)
  renderOrigins(suform, state.settings);
  const found = Object.keys(garminProfile).filter((k) => !k.endsWith("_seen")).length;
  const text = `✓ Verbunden${res.name ? ` als ${res.name}` : ""}` +
    (found ? ` – ${found} Werte übernommen, im nächsten Schritt prüfen.` : " – keine Leistungswerte gefunden, im nächsten Schritt selbst eintragen.");
  refreshStatus();
  loadYear("garmin", id, text);  // ohne await: die Einrichtung geht inzwischen weiter
}

const setupIntervals = () => connectIntervals("#setup-intervals-state", suform.intervals_api_key, suform.intervals_athlete_id);

// Startwerte aus Geburtsjahr, Geschlecht, Niveau und Gewicht: nur in Felder, die leer sind, noch den Standardwert
// tragen oder schon geschätzt waren – nie über Garmin-Werte oder eigene Eingaben
async function estimateValues() {
  const num = (key) => (suform[key].value ? Number(suform[key].value) : null);
  const res = await api("/api/setup/estimate", { method: "POST", body: {
    birth_year: num("birth_year"), sex: suform.sex.value, level: suform.level.value, weight: num("weight") } });
  const s = state.settings, filled = {};
  for (const key of THRESHOLDS) {
    const current = thresholdValue(suform, key);
    const replaceable = current == null || current === estimate[key]
      || (current === s[key] && meta.threshold_unconfirmed.includes(s.threshold_meta?.[key]?.source || "standard"));
    if (replaceable && !(key in garminProfile)) filled[key] = res[key];
  }
  fillValues(filled);
  estimate = { ...estimate, ...filled };
  renderOrigins(suform, { ...s, ...filled }, Object.fromEntries(Object.keys(filled).map((k) => [k, { source: "geschätzt" }])));
  const shown = (key) => !suform[key].closest("[data-sport]")?.hidden;  // nur, was zur gewählten Sportart gehört
  const tests = [...new Set(Object.keys(filled).filter(shown).map((k) => TESTS[k]).filter(Boolean))];
  showState("#setup-estimate-state", `Geschätzt: ${res.basis.filter((b) => b.keys.some(shown)).map((b) => b.text).join("; ")}. ${tests.length ? `Genauer wird es mit: ${tests.join(", ")}.` : ""}`, "ok");
}

// --- Abschließen

async function saveSetup(done = true) {
  if (done) {
    for (const name of STEPS) {
      const msg = problem(name);
      if (msg) {
        goTo(STEPS.indexOf(name));
        return toast(msg, 5000);
      }
    }
  }
  const values = collect();
  // stehen gebliebene Schätzungen als „geschätzt“ speichern (die App schlägt dafür Tests vor)
  const estimated = Object.fromEntries(THRESHOLDS.filter((k) => k in estimate && values[k] === estimate[k]).map((k) => [k, { source: "geschätzt" }]));
  // unverändert gelassene Werte nicht schicken: ein Standardwert bleibt „Standardwert“, ein Garmin-Wert „Garmin“
  for (const key of THRESHOLDS) if (values[key] === state.settings[key] && !(key in estimated)) delete values[key];
  const body = done ? {
    ...Object.fromEntries(Object.entries(garminProfile).filter(([k]) => k === "css_garmin_seen")),
    ...values, setup_done: true, ...(Object.keys(estimated).length ? { threshold_meta: estimated } : {}),
    // Wochenmuster nie angepasst → Standard der gewählten Sportart
    ...(isDefaultPattern(state.settings.week_pattern) ? { week_pattern: meta.default_patterns[values.main_sport] } : {}),
    ...(values.mac_calendar && !state.settings.auto_sync.includes("calendar")
      ? { auto_sync: [...state.settings.auto_sync, "calendar"] } : {}),  // gewählter Kalender = Trainings automatisch eintragen
  } : { setup_done: true };
  state.settings = await api("/api/settings", {
    method: "PUT", body: Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined && !Number.isNaN(v))),
  });
  guard.close();
  toast(done ? "Eingerichtet – viel Spaß beim Training!" : "Die Einrichtung findest du jederzeit unter Einstellungen.");
  showThresholdHints(state.settings.threshold_hints);
  dataChanged();
}

export function bindSetup() {
  renderPlatforms();
  guard = guardClose(setupDialog, {
    changes: () => (JSON.stringify(collect()) !== baseline ? ["Einrichtung"] : []),
    save: () => saveSetup(true),
  });
  $("#btn-setup-next").onclick = next;
  $("#btn-setup-back").onclick = () => goTo(Math.max(0, step - 1));
  $("#setup-steps").onclick = (e) => {  // zurück zu einem erledigten Schritt
    const li = e.target.closest("li.done");
    if (li) goTo(STEPS.indexOf(li.dataset.step));
  };
  suform.addEventListener("change", (e) => {
    if (e.target.name === "main_sport") onSportChange();
    if (["main_sport", "watch_platform", "goal_mode"].includes(e.target.name)) renderDependent();
  });
  $("#btn-setup-garmin").onclick = withBusy($("#btn-setup-garmin"), connectGarmin);
  $("#btn-setup-intervals").onclick = withBusy($("#btn-setup-intervals"), setupIntervals);
  $("#btn-setup-estimate").onclick = withBusy($("#btn-setup-estimate"), estimateValues);
  $("#btn-autostart").onclick = withBusy($("#btn-autostart"), installAutostart);
  $("#btn-setup-save").onclick = withBusy($("#btn-setup-save"), () => saveSetup(true));
  $("#btn-setup-skip").onclick = withBusy($("#btn-setup-skip"), () => saveSetup(false));
  for (const id of ["#setup-garmin-login", "#setup-intervals-login"]) {
    $(id).onkeydown = (e) => {  // Enter in den Anmeldefeldern = verbinden (nicht Dialog absenden)
      if (e.key === "Enter") { e.preventDefault(); $(id === "#setup-garmin-login" ? "#btn-setup-garmin" : "#btn-setup-intervals").click(); }
    };
  }
  suform.addEventListener("keydown", (e) => {  // Enter in einem Feld = Weiter statt Dialog schließen
    if (e.key === "Enter" && e.target.tagName === "INPUT" && !e.defaultPrevented) { e.preventDefault(); next(); }
  });
}
