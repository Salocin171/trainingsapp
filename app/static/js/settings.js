// Einstellungen in Bereichen (Sport & Ziel, Schwellen, Periodisierung, Wettkämpfe, Vorschläge, Geräte, Zeiten).
// Speichern bleibt unten immer sichtbar; wer mit Änderungen schließt, wird gefragt, ob sie verworfen werden sollen.
import { $, api, dataChanged, meta, missing, showState, state, toast, withBusy } from "./core.js";
import { escapeHtml, fmtDate, fmtHours, paceToSec, secToPace, sportColor, todayIso } from "./format.js";
import { MAIN_SPORT_SPORTS, PLATFORMS, RACE_GROUP, SLOT_TYPES, SPORT_LABEL, WEEKDAYS } from "./labels.js";
import { guardClose, showPanel } from "./sheet.js";
import { openSetup } from "./setup.js";
import { openZones } from "./zones.js";

const settingsDialog = $("#settings");
const sform = $("#settings-form");
let pattern = {};       // Wochenmuster in Bearbeitung (erst beim Speichern übernommen)
let hoursHistory = [];  // frühere Wochenstunden [{start, hours}] in Bearbeitung; die laufende Woche steht im Feld week_hours
let baseline = {};      // Werte beim Öffnen – Vergleich für „Nicht gespeichert“ und die Rückfrage beim Schließen
let guard = { request: async () => settingsDialog.close(), close: () => settingsDialog.close() };

// In welchem Bereich ein Wert steht (Punkt an der Navigation, Text der Rückfrage)
const SECTION_KEYS = {
  sport: ["main_sport", "goal_name", "goal_date", "race_type", "week_hours"],
  body: ["weight", "sweat_rate", "max_hr", "ftp", "lthr_ride", "lthr_run", "lthr_row", "threshold_pace", "css",
    "row_pace", "plant_based", "garmin_profile"],
  plan: ["recovery_every", "cycle_start", "taper_weeks", "target_ctl", "heat_training", "week_hours_history"],
  suggest: ["suggestions", "own_spacing_rules", "week_pattern"],
  devices: ["watch_platform", "intervals_api_key", "intervals_athlete_id", "auto_sync", "zwift_dir", "mac_calendar"],
  times: ["availability", "calendar_ics"],
};
const sectionLabel = (key) => settingsDialog.querySelector(`[data-section="${key}"]`).textContent;

// Montag der laufenden Woche als JJJJ-MM-TT
const thisMonday = () => {
  const d = new Date(`${todayIso()}T00:00`);
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d.toLocaleDateString("sv-SE");
};

const radio = (form, name) => form.querySelector(`[name="${name}"]:checked`)?.value || "";
const setRadio = (form, name, value) => form.querySelectorAll(`[name="${name}"]`).forEach((r) => (r.checked = r.value === value));

// iCal-Links aus einem Textfeld (einer pro Zeile); webcal:// wird serverseitig zu https://
export const icsLinks = (text) => text.split(/\s+/).map((l) => l.trim()).filter((l) => /^(https?|webcal):\/\//i.test(l));

// Wettkampfarten als <optgroup>: die Gruppe der eigenen Sportart zuerst, die anderen danach (nichts geht verloren)
const GROUP_LABEL = { tri: "Triathlon", run: "Laufen", ride: "Radfahren", row: "Rudern", other: "Sonstiges" };
export function raceTypeOptions(mainSport) {
  const first = RACE_GROUP[mainSport] || "tri";
  const groups = [first, ...Object.keys(GROUP_LABEL).filter((g) => g !== first)];
  return groups.map((g) => {
    const types = state.raceTypes.filter((t) => (t.group || "other") === g);
    return types.length ? `<optgroup label="${GROUP_LABEL[g]}">${types.map((t) =>
      `<option value="${t.key}">${escapeHtml(t.label)}</option>`).join("")}</optgroup>` : "";
  }).join("");
}

// --- Schwellen: leer = unbekannt (null), Tempo nur als m:ss, Herkunft unter jedem Feld

export const NUMBER_THRESHOLDS = ["max_hr", "ftp", "lthr_ride", "lthr_run", "lthr_row"];
export const PACE_THRESHOLDS = ["threshold_pace", "css", "row_pace"];

export const thresholdValue = (form, key) => (PACE_THRESHOLDS.includes(key) ? paceToSec(form[key].value)
  : form[key].value.trim() === "" ? null : Number(form[key].value));

// Ungültige Eingabe (z. B. Tempo „300“ statt „5:00“) → Meldung, sonst ""
export function thresholdProblem(form) {
  const bad = PACE_THRESHOLDS.filter((k) => Number.isNaN(thresholdValue(form, k)));
  return bad.length ? `Tempo bitte als Minuten:Sekunden eintragen, z. B. 5:00 (${bad.map((k) => meta.threshold_labels[k]).join(", ")}).` : "";
}

// Grenzen und Platzhalter aus /api/meta, darunter die Herkunft: „Standardwert – Test empfohlen“, „Garmin, 03.05.26“ …
export function renderOrigins(form, s, overrides = {}) {
  const fmt = (d) => (d ? fmtDate(d, { day: "2-digit", month: "2-digit", year: "2-digit" }) : "");
  for (const key of [...NUMBER_THRESHOLDS, ...PACE_THRESHOLDS]) {
    const input = form[key];
    if (!input) continue;
    const [lo, hi] = meta.threshold_limits[key];
    if (NUMBER_THRESHOLDS.includes(key)) Object.assign(input, { min: lo, max: hi });
    input.placeholder = "unbekannt";
    let small = input.parentElement.querySelector(".origin");
    if (!small) {
      small = document.createElement("small");
      small.className = "origin muted";
      input.parentElement.append(small);
    }
    const m = overrides[key] || s.threshold_meta?.[key] || { source: "standard" };
    const unconfirmed = meta.threshold_unconfirmed.includes(m.source);
    const estimated = !s[key] && s.effective?.estimated?.includes(key);
    small.textContent = !s[key] && !overrides[key] ? (estimated ? `unbekannt – gerechnet mit ≈ ${PACE_THRESHOLDS.includes(key)
      ? secToPace(s.effective[key]) : s.effective[key]}` : "unbekannt – Ziele nach Puls bzw. Gefühl")
      : `${meta.threshold_sources[m.source]}${m.date ? `, ${fmt(m.date)}` : ""}${unconfirmed ? " – Test empfohlen" : ""}`;
    small.classList.toggle("warn", unconfirmed || !s[key]);
  }
}

// Hinweise der Plausibilitätsprüfung (Wert gespeichert, aber auffällig)
export function showThresholdHints(hints) {
  if (hints?.length) toast(hints.map((h) => h.text).join(" "), 12000);
}

// Schwellenfelder nur für die Sportarten des Schwerpunkts (Werte bleiben erhalten, nur ausgeblendet)
export function showThresholds(form, mainSport, all = false) {
  const sports = MAIN_SPORT_SPORTS[mainSport] || MAIN_SPORT_SPORTS.triathlon;
  form.querySelectorAll("[data-sport]").forEach((el) => (el.hidden = !all && !sports.includes(el.dataset.sport)));
}

// Wochenmuster unverändert = einer der Standards → darf beim Wechsel der Sportart mitwechseln
export const isDefaultPattern = (p) =>
  Object.values(meta.default_patterns || {}).some((d) => JSON.stringify(d) === JSON.stringify(p));

// Kalender der Kalender-App zur Auswahl; beim ersten Mal fragt macOS nach der Berechtigung (nur auf dem Mac)
export async function fillCalendarSelect(select, current) {
  if (!meta.mac_calendar) return;
  select.innerHTML = `<option value="${escapeHtml(current || "")}">${escapeHtml((current || "– keiner –").trim())}</option>`;
  try {
    const list = await api("/api/calendars");
    select.innerHTML = `<option value="">– keiner –</option>` + list.filter((c) => c.writable)
      .map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name.trim())}</option>`).join("");
    select.value = current || "";
  } catch (e) {
    toast(e.message, 10000);
  }
}

// --- Öffnen, Werte sammeln, Änderungen erkennen

function collect() {
  const f = sform;
  return {
    main_sport: radio(f, "main_sport") || "triathlon",
    goal_name: f.goal_name.value.trim(),
    goal_date: radio(f, "goal_mode") === "race" ? f.goal_date.value : "",
    race_type: f.race_type.value,
    week_hours: Number(f.week_hours.value),
    weight: Number(f.weight.value) || 0, sweat_rate: Number(f.sweat_rate.value) || 0,
    ...Object.fromEntries([...NUMBER_THRESHOLDS, ...PACE_THRESHOLDS].map((k) => [k, thresholdValue(f, k)])),
    plant_based: f.plant_based.checked, garmin_profile: f.garmin_profile.checked,
    recovery_every: Number(f.recovery_every.value), cycle_start: f.cycle_start.value,
    taper_weeks: Number(f.taper_weeks.value) || 0, target_ctl: Number(f.target_ctl.value) || 0,
    heat_training: f.heat_training.checked,
    week_hours_history: hoursHistory.filter((e) => e.start < thisMonday()).map((e) => ({ start: e.start, hours: Number(e.hours) || 0 })),
    suggestions: f.suggestions.checked, own_spacing_rules: f.own_spacing_rules.checked, week_pattern: pattern,
    watch_platform: f.watch_platform.value,
    intervals_api_key: f.intervals_api_key.value.trim(), intervals_athlete_id: f.intervals_athlete_id.value.trim(),
    auto_sync: [...f.querySelectorAll('[name="auto_sync"]:checked')].map((cb) => cb.value),
    zwift_dir: f.zwift_dir.value.trim(), mac_calendar: f.mac_calendar.value,
    availability: f.availability.value.trim(), calendar_ics: icsLinks(f.calendar_ics.value),
  };
}

// Bereiche mit Änderungen (Schlüssel aus SECTION_KEYS)
function changedSections() {
  const now = collect();
  return Object.entries(SECTION_KEYS)
    .filter(([, keys]) => keys.some((k) => JSON.stringify(now[k]) !== JSON.stringify(baseline[k])))
    .map(([section]) => section);
}

function updateDirty() {
  const changed = changedSections();
  settingsDialog.querySelectorAll("[data-section]").forEach((b) => b.classList.toggle("changed", changed.includes(b.dataset.section)));
  $("#settings-dirty").hidden = !changed.length;
  $("#btn-save-settings").disabled = !changed.length;
  return changed;
}

function fill(s) {
  const f = sform;
  setRadio(f, "main_sport", s.main_sport || "triathlon");
  setRadio(f, "goal_mode", s.goal_date ? "race" : "none");
  f.race_type.innerHTML = raceTypeOptions(s.main_sport);
  for (const key of ["goal_name", "goal_date", "race_type", "week_hours", "weight", "sweat_rate", "max_hr", "ftp",
    "lthr_ride", "lthr_run", "lthr_row", "recovery_every", "cycle_start", "taper_weeks", "target_ctl", "zwift_dir",
    "intervals_api_key", "intervals_athlete_id"]) {
    f[key].value = s[key] ?? "";
  }
  f.threshold_pace.value = secToPace(s.threshold_pace);
  f.css.value = secToPace(s.css);
  f.row_pace.value = secToPace(s.row_pace);
  for (const key of ["plant_based", "garmin_profile", "heat_training", "suggestions", "own_spacing_rules"]) f[key].checked = Boolean(s[key]);
  f.watch_platform.innerHTML = `<option value="">– nicht gewählt –</option>` +
    Object.entries(PLATFORMS).map(([k, p]) => `<option value="${k}">${escapeHtml(p.label)} (${p.via})</option>`).join("");
  f.watch_platform.value = s.watch_platform || "";
  f.availability.value = s.availability || "";
  f.calendar_ics.value = (s.calendar_ics || []).join("\n");
  f.querySelectorAll('[name="auto_sync"]').forEach((cb) => (cb.checked = s.auto_sync.includes(cb.value)));
  $("#garmin-profile-at").textContent = s.garmin_profile_at
    ? `zuletzt übernommen: ${new Date(s.garmin_profile_at).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" })}`
    : "";
  pattern = structuredClone(s.week_pattern);
  hoursHistory = (s.week_hours_history || []).filter((e) => e.start < thisMonday()).map((e) => ({ ...e }));
  $("#show-all-thresholds").checked = false;
  $("#pattern-hint").hidden = true;
  renderOrigins(f, s);
}

function renderDependent() {
  const main = radio(sform, "main_sport") || "triathlon";
  showThresholds(sform, main, $("#show-all-thresholds").checked);
  const race = radio(sform, "goal_mode") === "race";
  sform.querySelectorAll('[data-goal="race"]').forEach((el) => (el.hidden = !race));
  sform.querySelectorAll('[data-goal="none"]').forEach((el) => (el.hidden = race));
  const garmin = sform.watch_platform.value === "garmin" || state.connected?.garmin;
  sform.querySelectorAll("[data-garmin]").forEach((el) => (el.hidden = !garmin));
  $("#btn-default-pattern").textContent = `Standard für ${meta.main_sports?.[main] || main} laden`;
  $("#garmin-state").textContent = state.connected?.garmin ? "verbunden" : "nicht verbunden";
  $("#btn-garmin-connect").textContent = state.connected?.garmin ? "Neu verbinden …" : "Verbinden …";
  $("#intervals-state").textContent = state.connected?.intervals ? "verbunden" : "nicht eingerichtet";
}

export function openSettings(section = "sport") {
  showState("#intervals-check-state", "");
  const s = state.settings;
  fill(s);
  fillCalendarSelect(sform.mac_calendar, s.mac_calendar);
  $("#race-type").innerHTML = raceTypeOptions(s.main_sport);
  $("#race-type").value = { run: "run_10k", ride: "ride", row: "row_2k" }[s.main_sport] || "run_half";
  renderRaceTypeHint();
  renderRaces();
  renderPattern();
  renderHoursHistory();
  renderDependent();
  showPanel(settingsDialog, section);
  baseline = collect();
  updateDirty();
  settingsDialog.showModal();
}

// Schwerpunkt gewechselt: Wettkampfarten neu sortieren, Wochenmuster mitnehmen, wenn es nie angepasst wurde
function onMainSportChange() {
  const main = radio(sform, "main_sport");
  const current = sform.race_type.value;
  sform.race_type.innerHTML = raceTypeOptions(main);
  sform.race_type.value = current;
  const label = meta.main_sports?.[main] || main;
  const hint = $("#pattern-hint");
  if (isDefaultPattern(pattern)) {
    pattern = structuredClone(meta.default_patterns[main]);
    renderPattern();
    hint.textContent = `Das Wochenmuster wird auf den Standard für ${label} umgestellt (unter „Vorschläge“).`;
  } else {
    hint.textContent = `Dein eigenes Wochenmuster bleibt. Unter „Vorschläge“ kannst du den Standard für ${label} laden.`;
  }
  hint.hidden = false;
}

// --- Weitere Wettkämpfe (B/C) – werden sofort gespeichert

// Kurzbeschreibung von Taper/Erholung, z. B. "7 Tage Mini-Taper · 14 Tage Erholung (3 nur locker) · 5 Tage Laufpause"
function recoveryText(key, priority) {
  const t = state.raceTypes.find((x) => x.key === key);
  if (!t) return "";
  const p = t[priority];
  return [`${p.taper} Tag${p.taper === 1 ? "" : "e"} ${priority === "B" ? "Mini-Taper" : "locker davor"}`,
    `${p.recovery} Tage Erholung${p.rest ? ` (${p.rest} nur Regeneration)` : ""}`,
    p.no_run ? `${p.no_run} Tage Laufpause` : ""].filter(Boolean).join(" · ");
}

function renderRaceTypeHint() {
  $("#race-type-hint").textContent = `${$("#race-priority").value}-Wettkampf: ${recoveryText($("#race-type").value, $("#race-priority").value)}`;
}

async function renderRaces() {
  const races = await api("/api/races");
  const label = (key) => state.raceTypes.find((t) => t.key === key)?.label || key;
  $("#races").innerHTML = races.length ? races.map((r) => `<div class="race-row">
      <b>${r.priority}</b><span>${fmtDate(r.date, { day: "2-digit", month: "2-digit", year: "numeric" })}</span>
      <span>${escapeHtml(r.name)}</span><span class="muted small" title="${recoveryText(r.race_type, r.priority)}">${escapeHtml(label(r.race_type))}</span>
      <button type="button" class="ghost" data-race="${r.id}" title="Entfernen" aria-label="${escapeHtml(r.name)} entfernen">✕</button></div>`).join("")
    : `<p class="muted small">Noch keine. Das Saisonziel steht unter „Sport &amp; Ziel“.</p>`;
}

async function addRace() {
  const name = $("#race-name").value.trim(), date = $("#race-date").value;
  if (!name || !date) return toast("Name und Datum angeben");
  await api("/api/races", { method: "POST", body: { name, date, priority: $("#race-priority").value, race_type: $("#race-type").value } });
  $("#race-name").value = "";
  $("#race-date").value = "";
  renderRaces();
  dataChanged();
}

// --- Verlauf der Wochenstunden: frühere Werte, damit das Soll vergangener Wochen stimmt

function renderHoursHistory() {
  const current = (state.settings.week_hours_history || []).find((e) => e.start >= thisMonday());
  const since = current ? `seit ${fmtDate(current.start, { day: "2-digit", month: "2-digit", year: "numeric" })}` : "aktuell";
  $("#hours-history").innerHTML = hoursHistory.map((e, i) => `<div class="hours-row">
      <span>ab</span><input type="date" data-i="${i}" data-field="start" value="${e.start}" title="leer = von Anfang an">
      <input type="number" data-i="${i}" data-field="hours" value="${e.hours}" min="0" step="0.5"><span>h</span>
      <button type="button" class="ghost" data-remove="${i}" title="Entfernen">✕</button></div>`).join("")
    + `<div class="hours-row now"><span></span><span class="muted small">${since}</span>
      <b>${fmtHours(Number(sform.week_hours.value) || 0)}</b><span class="muted small">(Sport &amp; Ziel)</span></div>`;
}

// --- Wochenmuster: pro Tag beliebig viele Einheiten (Sport + Typ)

function renderPattern() {
  const options = (labels, value) =>
    Object.entries(labels).map(([k, l]) => `<option value="${k}" ${k === value ? "selected" : ""}>${l}</option>`).join("");
  const sports = Object.fromEntries(Object.entries(SPORT_LABEL).filter(([k]) => k !== "other"));
  $("#pattern").innerHTML = WEEKDAYS.map(([day, label]) => `
    <div class="pattern-day">
      <b>${label}</b>
      <div class="slots">
        ${(pattern[day] || []).map((slot, i) => `
          <span class="slot" style="border-color:${sportColor(slot.sport)}">
            <select data-day="${day}" data-i="${i}" data-field="sport" aria-label="Sportart">${options(sports, slot.sport)}</select>
            <select data-day="${day}" data-i="${i}" data-field="type" aria-label="Art"
              ${["strength", "mobility"].includes(slot.sport) ? "hidden" : ""}>${options(SLOT_TYPES, slot.type)}</select>
            <button type="button" class="ghost" data-day="${day}" data-remove="${i}" title="Entfernen" aria-label="Einheit entfernen">✕</button>
          </span>`).join("") || `<span class="muted small">Ruhetag</span>`}
        <button type="button" class="small" data-add="${day}" aria-label="Einheit am ${label} hinzufügen">+</button>
      </div>
    </div>`).join("");
}

async function saveSettings() {
  const problem = thresholdProblem(sform);
  if (problem) {
    showPanel(settingsDialog, "body");
    return toast(problem, 6000);
  }
  // nur Geändertes schicken: ein unveränderter Standardwert soll nicht zur „eigenen Angabe“ werden
  const now = collect();
  const body = Object.fromEntries(Object.entries(now).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(baseline[k])));
  if ("week_hours" in body || "week_hours_history" in body) {  // Verlauf und aktueller Wert gehören zusammen
    Object.assign(body, { week_hours: now.week_hours, week_hours_history: now.week_hours_history });
  }
  state.settings = await api("/api/settings", { method: "PUT", body });
  guard.close();
  toast("Einstellungen gespeichert");
  showThresholdHints(state.settings.threshold_hints);
  dataChanged();
  refreshStatus();
}

// --- Verbindungen (Punkte oben rechts) und Leistungswerte von Garmin

export async function refreshStatus() {
  const s = state.connected = await api("/api/status");
  const names = { garmin: "Garmin", intervals: "intervals.icu", zwift: "Zwift", calendar: "Kalender" };
  if (!meta.mac_calendar) delete names.calendar;
  if (meta.platform === "online") delete names.zwift;
  $("#status").innerHTML = Object.entries(names)
    .map(([k, l]) => `<span class="pill ${s[k] ? "on" : ""}" title="${l}: ${s[k] ? "verbunden" : "nicht eingerichtet – siehe Einstellungen → Uhr & Geräte"}">${s[k] ? "●" : "○"}<span class="pill-label"> ${l}</span></span>`)
    .join("");
}

// Schwelle mit Einheit, z. B. „FTP 250 W“, „Schwellentempo Laufen 5:00/km“
const thresholdText = (key, v) => `${meta.threshold_labels[key]} ${PACE_THRESHOLDS.includes(key)
  ? `${secToPace(v)}${{ threshold_pace: "/km", css: "/100 m", row_pace: "/500 m" }[key]}` : `${v}${key === "ftp" ? " W" : ""}`}`;

// Garmin-Profil: der neuere Wert gewinnt – Übernommenes und abweichende eigene Werte (Test, eigene Angabe) melden
export async function refreshFromGarmin() {
  const { changed, kept, watch, settings } = await api("/api/settings/garmin", { method: "POST" });
  state.settings = settings;
  const parts = Object.entries(changed).filter(([k]) => k in meta.threshold_labels).map(([k, v]) => thresholdText(k, v));
  const differ = (kept || []).map((d) => `${thresholdText(d.key, d.provider)} (App: ${PACE_THRESHOLDS.includes(d.key)
    ? secToPace(d.app) : d.app}, ${d.source}${d.date ? ` vom ${fmtDate(d.date, { day: "2-digit", month: "2-digit" })}` : ""})`);
  if (parts.length) dataChanged();
  // Pulszonen der Uhr weichen von denen der App ab → bpm zum Eintragen (Garmin Connect → Einstellungen → Pulszonen)
  const name = { run: "Laufen", ride: "Rad" };
  const zonesText = (watch || []).map((w) => `${name[w.sport]}: ${w.app.map((b, i) => `Z${i + 2} ab ${b}`).join(", ")} bpm`
    + ` (Uhr: ${w.watch.join("/")})`);
  if (parts.length || differ.length || zonesText.length) {
    toast([parts.length ? `Von Garmin übernommen: ${parts.join(", ")}.` : "",
      differ.length ? `Garmin meldet abweichend: ${differ.join(", ")} – dein Wert bleibt, er ist neuer.` : "",
      zonesText.length ? `Die Pulszonen deiner Uhr passen nicht zu denen der App. In Garmin Connect eintragen – ${zonesText.join("; ")}.` : ""]
      .join(" "), 15000);
  }
}

// Letztes Jahr laden (Fitness/Form brauchen ca. 6 Wochen, besser ein Jahr) und den Stand neben dem Knopf zeigen –
// dazu als Meldung, falls der Dialog inzwischen zu ist
export async function loadYear(source, id, text) {
  showState(id, `${text} Dein letztes Jahr wird geladen, du kannst schon weitermachen …`, "busy");
  try {
    const { imported, withheld } = await api(`/api/import/${source}?days=365`, { method: "POST" });
    const result = `${imported} ${imported === 1 ? "Einheit" : "Einheiten"} geladen.` + (withheld
      ? ` ${withheld} weitere kamen über Strava zu intervals.icu und dürfen dort nicht abgerufen werden – verbinde deine Uhr direkt mit intervals.icu.` : "");
    showState(id, `${text} ${result}`, "ok");
    toast(result, withheld ? 10000 : 3500);
    dataChanged();
  } catch (e) {
    showState(id, `${text} Einheiten laden hat nicht geklappt: ${e.message}`, "error");
    toast(e.message, 8000);
  }
}

// intervals.icu-Zugang prüfen und speichern, danach das letzte Jahr laden. → true, wenn verbunden
export async function connectIntervals(id, key, athlete) {
  if (missing(id, [[key, "API-Key"], [athlete, "Athleten-ID"]])) return false;
  showState(id, "Verbinde mit intervals.icu …", "busy");
  try {
    const saved = await api("/api/setup/intervals", { method: "POST", body: { api_key: key.value, athlete_id: athlete.value } });
    state.settings = { ...state.settings, intervals_api_key: saved.intervals_api_key, intervals_athlete_id: saved.intervals_athlete_id };
    await refreshStatus();
  } catch (e) {
    showState(id, e.message, "error");
    return false;
  }
  loadYear("intervals", id, "✓ Verbunden.");
  return true;
}

// Einstellungen verlassen, um einen anderen Dialog zu öffnen – mit Rückfrage, falls etwas geändert wurde
async function leaveFor(open) {
  const before = settingsDialog.open;
  await guard.request();
  if (before && !settingsDialog.open) open();
}
const leaveForSetup = (step) => leaveFor(() => openSetup(step));

export function bindSettings() {
  $("#btn-settings").onclick = () => openSettings();
  guard = guardClose(settingsDialog, {
    changes: () => changedSections().map(sectionLabel),
    save: saveSettings,
  });
  $("#settings-nav").onclick = (e) => {
    const b = e.target.closest("[data-section]");
    if (b) showPanel(settingsDialog, b.dataset.section);
  };
  sform.addEventListener("input", updateDirty);
  sform.addEventListener("keydown", (e) => {  // Enter in einem Feld schickt das Formular nicht ab (würde schließen)
    if (e.key === "Enter" && e.target.tagName === "INPUT") e.preventDefault();
  });
  sform.addEventListener("change", (e) => {
    if (e.target.name === "main_sport") onMainSportChange();
    if (["main_sport", "goal_mode", "watch_platform"].includes(e.target.name) || e.target.id === "show-all-thresholds") renderDependent();
    updateDirty();
  });
  $("#btn-open-setup").onclick = () => leaveForSetup("sport");
  $("#btn-garmin-connect").onclick = () => leaveForSetup("watch");
  $("#btn-open-zones").onclick = () => leaveFor(() => openZones().catch((e) => toast(e.message, 6000)));
  $("#btn-save-settings").onclick = withBusy($("#btn-save-settings"), saveSettings);
  $("#btn-intervals-check").onclick = withBusy($("#btn-intervals-check"), async () => {
    if (!await connectIntervals("#intervals-check-state", sform.intervals_api_key, sform.intervals_athlete_id)) return;
    // gespeichert: zählt nicht mehr als ungespeicherte Änderung
    baseline = { ...baseline, intervals_api_key: sform.intervals_api_key.value.trim(), intervals_athlete_id: sform.intervals_athlete_id.value.trim() };
    renderDependent();
    updateDirty();
  });
  $("#btn-add-race").onclick = withBusy($("#btn-add-race"), addRace);
  $("#btn-bulk-calendar").onclick = withBusy($("#btn-bulk-calendar"), async () => {
    if (sform.mac_calendar.value !== state.settings.mac_calendar) {  // gewählten Kalender erst speichern
      state.settings = await api("/api/settings", { method: "PUT", body: { mac_calendar: sform.mac_calendar.value } });
      baseline = { ...baseline, mac_calendar: sform.mac_calendar.value };
      updateDirty();
    }
    const res = await api("/api/sync/bulk", { method: "POST", body: { target: "calendar", resend: true } });
    toast(`${res.sent} Workouts im Kalender eingetragen bzw. aktualisiert` + (res.errors.length ? ` – Probleme: ${res.errors.join(" | ")}` : ""),
      res.errors.length ? 10000 : 4000);
    dataChanged();
  });
  $("#race-type").onchange = $("#race-priority").onchange = renderRaceTypeHint;
  $("#races").onclick = async (e) => {
    const b = e.target.closest("[data-race]");
    if (!b) return;
    await api(`/api/races/${b.dataset.race}`, { method: "DELETE" });
    renderRaces();
    dataChanged();
  };
  sform.week_hours.addEventListener("input", renderHoursHistory);
  $("#btn-add-hours").onclick = () => {
    hoursHistory.unshift({ start: "", hours: Number(sform.week_hours.value) || 0 });
    hoursHistory.sort((a, b) => a.start.localeCompare(b.start));
    renderHoursHistory();
    updateDirty();
  };
  $("#hours-history").onchange = (e) => {
    const { i, field } = e.target.dataset;
    if (!field) return;
    hoursHistory[i][field] = field === "hours" ? Number(e.target.value) : e.target.value;
    if (field === "start" && e.target.value >= thisMonday()) {
      toast("Frühere Werte müssen vor dieser Woche beginnen – den aktuellen Wert unter „Sport & Ziel“ eintragen");
      hoursHistory[i].start = "";
    }
    hoursHistory.sort((a, b) => a.start.localeCompare(b.start));
    renderHoursHistory();
  };
  $("#hours-history").onclick = (e) => {
    const b = e.target.closest("[data-remove]");
    if (!b) return;
    hoursHistory.splice(Number(b.dataset.remove), 1);
    renderHoursHistory();
    updateDirty();
  };
  $("#pattern").onchange = (e) => {
    const { day, i, field } = e.target.dataset;
    if (!field) return;
    pattern[day][i][field] = e.target.value;
    if (field === "sport") renderPattern();
  };
  $("#pattern").onclick = (e) => {
    const b = e.target.closest("[data-add], [data-remove]");
    if (!b) return;
    const { add, day, remove } = b.dataset;
    const main = radio(sform, "main_sport");
    if (add) (pattern[add] ||= []).push({ type: "easy", sport: main === "triathlon" ? "ride" : MAIN_SPORT_SPORTS[main]?.[0] || "ride" });
    else pattern[day].splice(Number(remove), 1);
    renderPattern();
    updateDirty();
  };
  $("#btn-default-pattern").onclick = () => {
    pattern = structuredClone(meta.default_patterns[radio(sform, "main_sport") || "triathlon"]);
    renderPattern();
    updateDirty();
  };
}
