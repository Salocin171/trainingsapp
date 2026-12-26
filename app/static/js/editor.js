// Workout-Editor: Sportart, Vorlage oder eigene Bausteine (editor-steps.js), bei Kraft und Dehnen Übungen (circuit.js),
// dazu Tag, Name, Geräte und nach dem Training das Feedback. Name und Vorschau folgen dem Inhalt.
import { $, api, dataChanged, meta, reportSync, state, toast, withBusy } from "./core.js";
import { bindSteps, fmtAmount, fmtStep, goalName, hasTargets, openSteps, retargetAll, switchSport, totalMeters } from "./editor-steps.js";
import { escapeHtml, fmtMin, fmtNum, splitClock, todayIso } from "./format.js";
import { icon } from "./icons.js";
import { DEFAULT_TARGET, SPORT_LABEL, TARGET_SHORT, TARGETS_FOR } from "./labels.js";
import { drawProfile, fmtMeters, isFlat, targetScale, workoutStats } from "./workout.js";
import { bindCircuitEditor, circuitSeconds, finishCircuit, noteOnlyExercises, openCircuitEditor } from "./circuit.js";
import { bindPlanning, deleteFromLibrary, libraryFor, libraryItem, loadLibrary, saveToLibrary } from "./planning.js";
import { guardClose } from "./sheet.js";

const editor = $("#editor"), form = $("#editor-form");
const START_MINUTES = { recovery: 40, long: 120, stabi: 30, mobility: 25 };  // Dauer beim ersten Klick, sonst 60 min
let current = null;    // das Workout im Editor (Schritte und Zirkel werden direkt darin geändert)
let template = null;   // geladene Vorlage {key, minutes}, solange nichts von Hand geändert ist
let named = false;     // Name von Hand vergeben – sonst folgt er dem Inhalt
let wish = "";         // bewusst gewähltes Ziel (Watt, Puls, Pace), gilt auch für die nächste Vorlage
let text = "";         // Beschreibung aus der Vorlage: darf die nächste ersetzen
let circuitTouched = false, before = "", guard;

const exercises = () => (isFlat(current.sport) && current.circuit?.exercises?.length) || 0;
const snapshot = () => JSON.stringify([readForm(), chosenDevices()]);

export async function openEditor(workout) {
  // Neues Workout: Sportart des Schwerpunkts (beim Triathlon Rad)
  const sport = { run: "run", ride: "ride", row: "row" }[state.settings.main_sport] || "ride";
  const w = current = { sport, target: DEFAULT_TARGET[workout?.sport || sport] || "hr", name: "", description: "", steps: [], status: "planned",
    ...structuredClone(workout) };
  template = null;
  [wish, text, named, circuitTouched] = ["", "", Boolean(w.name), !w.id];
  const [clock, name] = splitClock(w.name);
  form.elements.name.value = name;
  form.time.value = clock;
  form.date.value = w.date;
  form.description.value = w.description || "";
  form.done.checked = w.status === "done";
  form.actual_tss.value = w.actual_tss ?? "";
  form.rpe.value = w.rpe ?? "";
  form.feel.value = w.feel ?? "";
  form.note.value = w.note || "";
  $("#ed-text").open = Boolean(w.description);
  $("#ed-done").open = w.status === "done" || w.rpe != null;
  $("#btn-delete").hidden = !w.id;
  const on = new Set([...Object.keys(w.sync || {}), ...(w.paused || [])]);
  for (const cb of $("#sync-box").querySelectorAll("input")) cb.checked = on.has(cb.value) || (!w.id && state.settings.auto_sync.includes(cb.value));
  renderSport();
  if (!editor.open) editor.showModal();
  editor.scrollTop = 0;
  await openCircuit();
  loadLibrary().then(() => current === w && renderTemplates());
  if (current === w) before = snapshot();
}

// Alles, was an der Sportart hängt
function renderSport() {
  $("#ed-sports").innerHTML = Object.entries(SPORT_LABEL).map(([key, label]) => `<label class="chip sport-${key}">
    <input type="radio" name="sport" value="${key}" ${key === current.sport ? "checked" : ""}>${icon(key)}<span>${label}</span></label>`).join("");
  renderTemplates();
  renderTargets();
  renderDevices();
  openSteps(current, stepsChanged, Boolean(exercises()));
  update();
}

const openCircuit = () => openCircuitEditor(current, () => { circuitTouched = true; template = null; fitCircuit(); renderTemplates(); update(); }).then(() => {
  openSteps(current, stepsChanged, Boolean(exercises()));
  update();
});

// Kraft und Dehnen mit Übungen: Die Dauer kommt aus dem Zirkel, davor und danach nur, was du hinzufügst
function fitCircuit() {
  if (exercises() && circuitTouched) {
    const only = (kind) => current.steps.filter((s) => s.kind === kind);
    current.steps = [...only("warmup"), { kind: "steady", duration: circuitSeconds(current.circuit), low: 0, high: 0 }, ...only("cooldown")];
  }
  openSteps(current, stepsChanged, Boolean(exercises()));
}

function stepsChanged() {
  if (template) { template = null; renderTemplates(); }
  update();
}

// --- Vorlagen und eigene Workouts

function renderTemplates() {
  const sport = current.sport, fitting = state.templates.filter((t) => t.sports.includes(sport)), own = libraryFor(sport);
  $("#ed-start").hidden = !fitting.length && !own.length;
  const tests = fitting.filter((t) => t.key.startsWith("ftp_")), name = (t) => escapeHtml(t.name.replace(/^FTP-(Test )?/, ""));
  $("#ed-templates").innerHTML = fitting.filter((t) => !tests.includes(t)).map((t) =>
    `<button type="button" class="chip" data-template="${t.key}" aria-pressed="${t.key === template?.key}">${escapeHtml(t.name)}</button>`).join("")
    + (tests.length ? `<select id="ed-tests" aria-label="FTP-Test"><option value="">FTP-Test …</option>${tests.map((t) =>
      `<option value="${t.key}" ${t.key === template?.key ? "selected" : ""}>FTP-Test: ${name(t)}</option>`).join("")}</select>` : "")
    + (own.length ? `<select id="ed-library" aria-label="Meine Workouts"><option value="">Meine Workouts …</option>${own.map((x) =>
      `<option value="${x.id}">${escapeHtml(x.name)}${x.duration ? ` · ${fmtMin(x.duration)}` : ""}</option>`).join("")}</select>` : "");
  const limits = template && state.templates.find((t) => t.key === template.key)?.limits[sport];
  $("#ed-minutes").hidden = !limits || limits[0] === limits[1];
  if (limits) $("#ed-minutes").querySelector("b").textContent = fmtStep(template.minutes * 60);
}

const replaces = () => !template && (current.steps.length || exercises()) && snapshot() !== before
  && !confirm("Die Vorlage ersetzt deine bisherigen Schritte. Weiter?");

async function loadTemplate(key, minutes) {
  const w = current, limits = state.templates.find((t) => t.key === key).limits[w.sport];
  minutes = Math.max(limits[0], Math.min(limits[1], minutes || START_MINUTES[key] || 60));
  const t = await api(`/api/templates/${key}?sport=${w.sport}&minutes=${minutes}`);
  if (w !== current) return;
  Object.assign(w, { steps: t.steps, template: t.template, target: t.target, circuit: t.circuit });
  template = { key, minutes, name: t.name, fixed: limits[0] === limits[1] };
  fill(t.description);
}

function loadOwn(item) {
  Object.assign(current, structuredClone({ steps: item.steps || [], template: item.template || "", target: item.target || current.target,
                                           circuit: item.circuit || null }));
  if (!named) { form.elements.name.value = splitClock(item.name)[1]; named = true; }
  template = null;
  fill(item.description || "");
}

function fill(description) {
  circuitTouched = false;  // die Schritte passen schon zum Zirkel
  if (!form.description.value.trim() || form.description.value === text) form.description.value = text = description;
  openSteps(current, stepsChanged);
  if (wish && wish !== current.target && TARGETS_FOR[current.sport]?.includes(wish)) retargetAll(wish);
  renderTemplates();
  renderTargets();
  update();
  openCircuit();
}

// --- Ziel, Name, Vorschau

function renderTargets() {
  const choices = TARGETS_FOR[current.sport] || [];
  $("#ed-target").hidden = !choices.length;
  $("#ed-target .segmented").innerHTML = choices.map((t) =>
    `<label><input type="radio" name="target" value="${t}" ${t === current.target ? "checked" : ""}><span>${TARGET_SHORT[t]}</span></label>`).join("");
  const scale = targetScale(current.sport, current.target), hint = $("#ed-threshold");
  hint.hidden = !choices.length || Boolean(scale && !scale.estimated);
  hint.textContent = scale ? "Diese Werte beruhen auf einer geschätzten Schwelle. Genauer werden sie mit einem Testergebnis unter „Zonen“."
    : "Deine Schwelle dafür fehlt, deshalb stehen hier Prozent. Mit einem Testergebnis unter „Zonen“ zeigt die App echte Werte.";
}

// „Schwelle 4×8 min“, „Grundlage 1:00 h“ – bis jemand selbst einen Namen schreibt
function autoName() {
  const flat = SPORT_LABEL[current.sport];
  const intervals = current.steps.find((s) => s.kind === "repeat");
  const main = intervals?.steps[0] || current.steps.filter((s) => !["warmup", "cooldown"].includes(s.kind)).sort((a, b) => b.duration - a.duration)[0];
  if (!main || !hasTargets(current.sport) || template?.fixed) return template?.name || flat;
  const label = template?.name || (goalName(main) || (intervals ? "Intervalle" : flat));
  if (intervals) return `${label} ${intervals.count}×${fmtAmount(main)}`;
  return `${label} ${main.distance ? fmtMeters(totalMeters(), current.sport) : fmtStep(workoutStats(current).duration)}`;
}

function update() {
  if (!named) form.elements.name.value = current.steps.length ? autoName() : "";
  const st = workoutStats(current), flat = isFlat(current.sport), any = st.duration > 0, meters = hasTargets(current.sport) ? totalMeters() : 0;
  $("#profile").style.display = any && hasTargets(current.sport) ? "" : "none";  // SVG kennt kein .hidden
  if (any && hasTargets(current.sport)) drawProfile($("#profile"), current.steps, current.sport, current.target);
  $("#stats").innerHTML = any ? [[fmtMin(st.duration), "Dauer"], meters ? [fmtMeters(meters, current.sport), "Strecke"] : null, [st.tss, "TSS"], flat || !hasTargets(current.sport) ? null : [fmtNum(st.IF), "IF"]]
    .filter(Boolean).map(([v, k]) => `<span><b>${v}</b> ${k}</span>`).join("") : `<span class="muted">Wähl oben eine Vorlage oder füg unten einen Baustein hinzu.</span>`;
  $("#ed-zwift").hidden = !meters || !chosenDevices().includes("zwift");
  $("#ed-done").hidden = !current.id && form.date.value > todayIso();
}

// --- Geräte

function renderDevices() {
  const w = current, shown = [...$("#sync-box").querySelectorAll("label")].filter((label) => {
    const key = label.querySelector("input").value, on = w.sync?.[key] || w.paused?.includes(key);
    label.hidden = !on && !state.connected?.[key] || (key === "zwift" && w.sport !== "ride");
    label.title = w.sync?.[key] ? "Steht schon dort. Haken weg: beim Speichern dort löschen." : "";
    return !label.hidden;
  });
  $("#sync-box").hidden = !shown.length;
  $("#ed-ill").hidden = !state.illness?.current;
}

const chosenDevices = () => [...$("#sync-box").querySelectorAll("label:not([hidden]) input:checked")].map((cb) => cb.value);

// Kraft-Zirkel mit Übungen, die Garmin nicht kennt: vor dem Senden an Garmin fragen
function confirmGarminNotes() {
  const notes = chosenDevices().includes("garmin") ? noteOnlyExercises(current) : [];
  return !notes.length || confirm(`Garmin kennt ${notes.length === 1 ? "diese Übung" : "diese Übungen"} nicht: `
    + `${notes.join(", ")}.\n\nAuf der Uhr ${notes.length === 1 ? "steht sie" : "stehen sie"} nur als Notiz. Trotzdem speichern?\n`
    + "(Abbrechen und im Zirkel „Garmin-Übung wählen“, damit die Uhr sie kennt.)");
}

// --- Lesen und Speichern

// Formular → Workout (für Speichern und den Zirkel-Timer)
export function readForm() {
  const number = (v) => (v === "" ? null : Number(v));
  const name = form.elements.name.value.trim() || (current.steps.length ? autoName() : SPORT_LABEL[current.sport]);
  Object.assign(current, {
    date: form.date.value, name: form.time.value ? `${form.time.value} · ${name}` : name, description: form.description.value,
    status: form.done.checked ? "done" : "planned",
    actual_tss: number(form.actual_tss.value), rpe: number(form.rpe.value), feel: number(form.feel.value), note: form.note.value.trim(),
  });
  if (hasTargets(current.sport)) delete current.circuit;
  finishCircuit(current);
  return current;
}

async function save() {
  const wrong = form.querySelector("#steps .bad");
  if (wrong) { wrong.focus(); return toast("Dieses Feld ist noch nicht richtig ausgefüllt."); }
  if (!form.date.value) { form.date.focus(); return toast("Wähl noch einen Tag."); }
  if (!confirmGarminNotes()) return;
  const res = await api("/api/workouts", { method: "POST", body: { ...readForm(), targets: chosenDevices() } });
  guard.close();
  reportSync(res);
}

export function bindEditor() {
  bindCircuitEditor();
  bindPlanning();
  bindSteps();
  guard = guardClose(editor, { changes: () => (current && snapshot() !== before ? ["dieses Workout"] : []), save: () => save().catch((e) => toast(e.message, 8000)) });
  $("#btn-new").onclick = () => openEditor({ date: todayIso() });
  const step = (dir) => {
    const at = template.minutes, by = at < 60 || (at === 60 && dir < 0) ? 5 : at < 180 || (at === 180 && dir < 0) ? 10 : 30;
    return loadTemplate(template.key, at + dir * by);
  };
  $("#ed-start").onclick = (e) => {
    const chip = e.target.closest("[data-template]"), minutes = e.target.closest("[data-min]");
    if (chip && !replaces()) loadTemplate(chip.dataset.template).catch((err) => toast(err.message, 6000));
    if (minutes) step(Number(minutes.dataset.min)).catch((err) => toast(err.message, 6000));
  };
  $("#ed-start").onchange = (e) => {
    if (e.target.id === "ed-tests") {
      if (e.target.value && !replaces()) loadTemplate(e.target.value).catch((err) => toast(err.message, 6000));
      else renderTemplates();
      return;
    }
    const item = e.target.id === "ed-library" && libraryItem(e.target.value);
    if (item && !replaces()) { loadOwn(item); $("#ed-library").value = item.id; $("#btn-lib-delete").hidden = false; } else $("#btn-lib-delete").hidden = true;
  };
  $("#btn-lib-save").onclick = withBusy($("#btn-lib-save"), async () => {
    await saveToLibrary({ ...readForm(), id: undefined });
    renderTemplates();
  });
  $("#btn-lib-delete").onclick = withBusy($("#btn-lib-delete"), async () => {
    const item = libraryItem($("#ed-library")?.value);
    if (!item || !confirm(`„${item.name}“ aus „Meine Workouts“ löschen? Geplante Workouts bleiben.`)) return;
    await deleteFromLibrary(item.id);
    $("#btn-lib-delete").hidden = true;
    renderTemplates();
    toast("Aus „Meine Workouts“ gelöscht");
  });
  $("#ed-sports").onchange = async (e) => {
    const sport = e.target.value, keep = template;
    switchSport(current, sport, DEFAULT_TARGET[sport] || "hr");
    wish = "";
    if (keep && state.templates.find((t) => t.key === keep.key).sports.includes(sport)) await loadTemplate(keep.key, keep.minutes);
    else if (keep) Object.assign(current, { steps: [], template: "", circuit: null });
    template = keep && current.steps.length ? template : null;
    renderSport();
    openCircuit();
  };
  $("#ed-target").onchange = (e) => {
    wish = e.target.value;
    retargetAll(wish);
    renderTargets();
    update();
  };
  form.addEventListener("input", (e) => { if (e.target === form.elements.name) named = Boolean(e.target.value.trim()); });
  form.date.onchange = $("#sync-box").onchange = update;
  form.addEventListener("keydown", (e) => {  // Enter im Feld übernimmt den Wert und schließt nicht
    if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); e.target.blur(); }
  });
  $("#btn-save").onclick = withBusy($("#btn-save"), save);
  $("#btn-delete").onclick = withBusy($("#btn-delete"), async () => {
    if (!confirm("Workout löschen? Es wird auch auf den Geräten entfernt.")) return;
    await api(`/api/workouts/${current.id}`, { method: "DELETE" });
    guard.close();
    toast("Gelöscht");
    dataChanged();
  });
}
