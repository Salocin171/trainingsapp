// Zirkel im Workout-Editor (Kraft/Stabi): Übungen aus dem Garmin-Katalog oder eigene, je mit Zeit oder
// Wiederholungen und optional Gewicht. Zeigt bei jeder Übung, was auf der Garmin-Uhr ankommt.
// Format wie app/plan_import.parse_circuit: {work, rest, rounds, round_rest, exercises: [{name, garmin?, reps?, seconds?, weight?}]}
import { $, api, meta, state } from "./core.js";
import { escapeHtml, fmtDate, fmtNum, fmtTime } from "./format.js";
import { bindExercisePicker, categoryName, exerciseByKey, fold, garminFor, loadCatalog, pickExercise } from "./exercises.js";

const CIRCUIT_FIELDS = { work: "Belastung", rest: "Pause", rounds: "Runden", round_rest: "Rundenpause" };
const DEFAULTS = { strength: { work: 40, rest: 20, rounds: 3, round_rest: 60 }, mobility: { work: 60, rest: 10, rounds: 1, round_rest: 0 } };
let workout = null;   // das Workout im Editor (circuit wird direkt darin geändert)
let onChange = () => {};

// --- Gewichte vom letzten Mal (app/strength.py)
let lifts = [];
export async function loadLifts() { lifts = await api("/api/lifts").catch(() => []); }

// Übung → {last: letzter Eintrag vor diesem Workout, next: Vorschlag} oder null, wenn sie noch kein Gewicht hatte
export function liftFor(ex, w) {
  const key = garminFor(ex)?.entry.key || ex.garmin, name = fold(ex.name || "");
  const item = w.sport === "strength" && lifts.find((x) => (key && x.garmin === key) || x.names.includes(name));
  const past = item ? item.entries.filter((e) => e.date < w.date) : [];
  return past.length ? { last: past.at(-1), next: past.length === item.entries.length ? item.next : past.at(-1).weight } : null;
}
export const liftText = (e) => `${fmtNum(e.weight)} kg${e.reps ? ` × ${e.reps}` : ""}`;

function lastLine(ex) {
  const lift = liftFor(ex, workout);
  if (!lift) return "";
  return `<div class="cx-last">Zuletzt ${liftText(lift.last)} am ${fmtDate(lift.last.date, { day: "numeric", month: "numeric" })}${ex.weight === lift.next ? ""
    : ` <button type="button" class="link" data-act="weight">${fmtNum(lift.next)} kg übernehmen</button>`}</div>`;
}

const box = () => $("#circuit-box");
const exerciseOf = (e) => (typeof e === "string" ? { name: e } : e);
const clamp = (v, [lo, hi]) => Math.min(hi, Math.max(lo, v));
// Garmin-Hinweise nur für Leute mit Garmin – für alle anderen ist der Katalog einfach eine Übungsliste
const usesGarmin = () => workout?.sport === "strength" && Boolean(state.connected?.garmin || state.settings?.watch_platform === "garmin");

function circuit() {
  workout.circuit ||= { ...DEFAULTS[workout.sport], exercises: [] };
  workout.circuit.exercises = (workout.circuit.exercises || []).map(exerciseOf);
  return workout.circuit;
}

// Stabi-Workout ohne gespeicherten Zirkel: Standard-Zirkel der Vorlage zeigen (den nutzt auch der Server)
async function defaultCircuit(w) {
  if (w.circuit || w.template !== "stabi") return;
  const t = await api("/api/templates/stabi?sport=strength&minutes=40");
  const rounds = (w.steps || []).find((s) => s.kind === "repeat")?.count;
  if (workout === w && !w.circuit) w.circuit = { ...t.circuit, ...(rounds && { rounds }) };
}

export async function openCircuitEditor(w, changed = () => {}) {
  workout = w;
  onChange = changed;
  box().hidden = !(w.sport in DEFAULTS);
  if (box().hidden) return;
  await Promise.all([loadCatalog(), defaultCircuit(w), w.sport === "strength" && loadLifts()]);
  if (workout === w) render();
}

// Beim Speichern: Zirkel ohne Übungen nicht speichern (Stabi-Vorlage nimmt dann ihren Standard-Zirkel)
export function finishCircuit(w) {
  if (w.circuit && !w.circuit.exercises?.length) delete w.circuit;
}

// Übungen, die die Garmin-Uhr nicht kennt (nur als Notiz) – für die Warnung vor dem Senden
export function noteOnlyExercises(w) {
  if (w.sport !== "strength" || !w.circuit) return [];
  return (w.circuit.exercises || []).map(exerciseOf).filter((e) => e.name && !garminFor(e)).map((e) => e.name);
}

function garminLine(ex) {
  if (!usesGarmin()) return "";
  const g = garminFor(ex);
  if (!g) {
    return `<div class="cx-garmin note"><span>Garmin kennt diese Übung nicht – auf der Uhr steht sie nur als Notiz.</span>
      <button type="button" class="link" data-act="pick">Garmin-Übung wählen</button></div>`;
  }
  const e = g.entry;
  const cat = categoryName(e.c) === e.de ? "" : ` <span class="cx-cat">${escapeHtml(categoryName(e.c))}</span>`;
  const name = `<b>${escapeHtml(e.de)}</b>${cat}`;
  const newHint = e.fit === false ? ' <span class="ex-new" title="Neu bei Garmin – ältere Uhren kennen diese Übung evtl. noch nicht">neu</span>' : "";
  return `<div class="cx-garmin ${g.auto ? "auto" : "ok"}"><span>Auf der Uhr: ${name}${newHint}${g.auto ? " · am Namen erkannt" : ""}</span>
    <button type="button" class="link" data-act="pick">${g.auto ? "Andere wählen" : "Ändern"}</button></div>`;
}

function modeOf(ex) {
  return "reps" in ex ? "reps" : ex.seconds ? "seconds" : "work";
}

function exerciseRow(ex, i, c) {
  const mode = modeOf(ex);
  const value = mode === "reps" ? (ex.reps || "") : mode === "seconds" ? ex.seconds : c.work;
  return `<li class="cx" data-i="${i}">
    <span class="cx-num" aria-hidden="true">${i + 1}</span>
    <input class="cx-name" value="${escapeHtml(ex.name)}" aria-label="Name der Übung" placeholder="Name">
    <select class="cx-mode" aria-label="Dauer oder Wiederholungen">
      <option value="work" ${mode === "work" ? "selected" : ""}>Belastungszeit</option>
      <option value="seconds" ${mode === "seconds" ? "selected" : ""}>Eigene Zeit</option>
      <option value="reps" ${mode === "reps" ? "selected" : ""}>Wiederholungen</option>
    </select>
    <label class="inline cx-val"><input type="number" class="cx-value" min="0" value="${value}" ${mode === "work" ? "disabled" : ""}
      placeholder="${mode === "reps" ? "frei" : ""}" aria-label="${mode === "reps" ? "Wiederholungen" : "Sekunden"}"><span class="unit">${mode === "reps" ? "Wdh" : "s"}</span></label>
    <label class="inline cx-kg"><input type="number" class="cx-weight" min="0" max="500" step="0.5" value="${ex.weight ?? ""}"
      placeholder="–" aria-label="Gewicht in kg"><span class="unit">kg</span></label>
    <span class="cx-tools">
      <button type="button" class="ghost" data-act="up" title="Nach oben" ${i ? "" : "disabled"}>↑</button>
      <button type="button" class="ghost" data-act="down" title="Nach unten" ${i < c.exercises.length - 1 ? "" : "disabled"}>↓</button>
      <button type="button" class="ghost" data-act="remove" title="Entfernen">✕</button>
    </span>
    ${lastLine(ex)}
    ${garminLine(ex)}
  </li>`;
}

// Dauer mit allen Pausen, ohne die nach der letzten Runde (wie templates.circuit_seconds)
export function circuitSeconds(c) {
  const perRound = c.exercises.reduce((sum, e) => sum + (e.seconds || c.work) + c.rest, 0) - c.rest;
  return c.rounds * perRound + (c.rounds - 1) * (c.round_rest || c.rest);
}

function summary(c) {
  const n = c.exercises.length;
  if (!n) return "Noch keine Übungen. Ohne Übungen zählt nur die Dauer unten.";
  const rounds = c.rounds, total = circuitSeconds(c);
  const reps = c.exercises.some((e) => "reps" in e);
  const notes = usesGarmin() ? noteOnlyExercises(workout).length : 0;
  return `${rounds} ${rounds === 1 ? "Runde" : "Runden"} × ${n} ${n === 1 ? "Übung" : "Übungen"} · ${reps ? "ca. " : ""}${fmtTime(total)} min`
    + (notes ? ` · ${notes === 1 ? "1 Übung" : `${notes} Übungen`} nur als Notiz auf der Uhr` : "");
}

function render() {
  const c = circuit();
  const limits = meta.circuit_limits;
  box().style.setProperty("--sport", `var(--${workout.sport})`);
  box().querySelector(".cx-settings").hidden = !c.exercises.length;
  box().querySelector(".cx-settings").innerHTML = Object.entries(CIRCUIT_FIELDS).map(([key, label]) => `
    <label>${label}${key === "rounds" ? "" : " (s)"}<input type="number" name="cx-${key}" data-key="${key}"
      min="${limits[key]?.[0] ?? 0}" max="${limits[key]?.[1] ?? 900}" step="${key === "rounds" ? 1 : 5}" value="${c[key]}"></label>`).join("");
  $("#btn-circuit").hidden = !c.exercises.length;
  $("#cx-list").innerHTML = c.exercises.map((ex, i) => exerciseRow(ex, i, c)).join("");
  renderSummary();
}

function renderSummary() {
  const c = circuit();
  $("#btn-weights").hidden = !c.exercises.some((ex) => !ex.weight && liftFor(ex, workout));
  const el = $("#cx-summary");
  el.textContent = summary(c);
  el.classList.toggle("warn", usesGarmin() && noteOnlyExercises(workout).length > 0);
}

async function pickFor(index) {
  const c = circuit();
  const ex = index == null ? null : c.exercises[index];
  const result = await pickExercise({ query: ex && !garminFor(ex) ? ex.name : "", allowOwn: index == null,
                                      title: ex ? `Garmin-Übung für „${ex.name || "Übung"}“` : "Übung hinzufügen" });
  if (!result) return;
  if (result.own) {
    c.exercises.push({ name: result.own });
  } else if (ex) {
    const before = garminFor(ex);
    // Eigener Name bleibt; war es nur der Katalogname (oder leer), kommt der neue Katalogname
    if (!ex.name || (before && ex.name === before.entry.de)) ex.name = exerciseByKey(result.key).de;
    ex.garmin = result.key;
  } else {
    c.exercises.push({ name: exerciseByKey(result.key).de, garmin: result.key });
  }
  render();
  onChange();
  if (index == null) $("#cx-list").lastElementChild?.querySelector(".cx-mode")?.focus();
}

export function bindCircuitEditor() {
  bindExercisePicker();
  const el = box();
  el.addEventListener("input", (e) => {
    const c = circuit();
    if (e.target.dataset.key) {
      const key = e.target.dataset.key;
      c[key] = clamp(Math.round(Number(e.target.value) || 0), meta.circuit_limits[key] || [0, 900]);
      if (key === "work") el.querySelectorAll(".cx").forEach((row) => {
        if (row.querySelector(".cx-mode").value === "work") row.querySelector(".cx-value").value = c.work;
      });
      renderSummary();
      return onChange();
    }
    const row = e.target.closest(".cx");
    if (!row) return;
    const ex = c.exercises[Number(row.dataset.i)];
    if (e.target.matches(".cx-name")) {
      ex.name = e.target.value;
      const line = row.querySelector(".cx-garmin");
      if (line) line.outerHTML = garminLine(ex);
    } else if (e.target.matches(".cx-value")) {
      const v = Math.round(Number(e.target.value) || 0);
      if ("reps" in ex) ex.reps = clamp(v, meta.exercise_limits.reps);
      else if (v) ex.seconds = clamp(v, meta.exercise_limits.seconds);
    } else if (e.target.matches(".cx-weight")) {
      const kg = Number(e.target.value);
      if (kg > 0) ex.weight = Math.min(500, Math.round(kg * 10) / 10);
      else delete ex.weight;
      const line = row.querySelector(".cx-last");
      if (line) line.outerHTML = lastLine(ex);
    }
    renderSummary();
    onChange(e.target.matches(".cx-value"));  // Name und Gewicht ändern die Dauer nicht
  });
  el.addEventListener("change", (e) => {
    if (!e.target.matches(".cx-mode")) return;
    const c = circuit(), ex = c.exercises[Number(e.target.closest(".cx").dataset.i)];
    delete ex.reps;
    delete ex.seconds;
    if (e.target.value === "reps") ex.reps = 10;
    if (e.target.value === "seconds") ex.seconds = c.work;
    render();
    onChange();
  });
  el.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-act]");
    if (!button) return;
    const c = circuit(), i = Number(button.closest(".cx")?.dataset.i);
    const act = button.dataset.act;
    if (act === "add") return pickFor(null);
    if (act === "pick") return pickFor(i);
    if (act === "weight" || act === "weights") {
      for (const ex of act === "weight" ? [c.exercises[i]] : c.exercises.filter((x) => !x.weight)) {
        const lift = liftFor(ex, workout);
        if (lift) ex.weight = lift.next;
      }
      render();
      return onChange(false);
    }
    if (act === "remove") c.exercises.splice(i, 1);
    if (act === "up" || act === "down") {
      const j = act === "up" ? i - 1 : i + 1;
      [c.exercises[i], c.exercises[j]] = [c.exercises[j], c.exercises[i]];
    }
    render();
    onChange();
    if (act === "up" || act === "down") $(`#cx-list .cx[data-i="${act === "up" ? i - 1 : i + 1}"] [data-act="${act}"]`)?.focus();
  });
}

