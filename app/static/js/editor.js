// Workout-Editor: Vorlage, Schritte, Vorschau, Speichern und an Geräte senden.
import { $, api, dataChanged, meta, reportSync, state, toast, withBusy } from "./core.js";
import { escapeHtml, fmtMin, fmtNum, todayIso } from "./format.js";
import { DEFAULT_TARGET, KIND_LABEL, TARGET_SHORT, TARGETS_FOR, TIMER_SPORTS } from "./labels.js";
import { absoluteRange, convertPct, drawProfile, stepTarget, workoutStats } from "./workout.js";
import { bindCircuitEditor, finishCircuit, noteOnlyExercises, openCircuitEditor } from "./circuit.js";
import { bindPlanning, deleteFromLibrary, libraryFor, libraryItem, loadLibrary, saveToLibrary } from "./planning.js";

const editor = $("#editor");
const form = $("#editor-form");
let current = null;  // das Workout im Editor (Schritte werden direkt darin geändert)
let lastTarget = "";  // Ziel vor einem Wechsel in der Auswahl (zum Umrechnen der Prozente)
const SHORT_FOR_HR = 120;  // s – kürzere Wiederholungen bekommen kein Pulsziel: der Puls kommt nicht hinterher

// Ziel des Workouts gewechselt (z. B. Watt → Puls): Prozente über das Zonenmodell umrechnen (Grundlage bleibt
// Grundlage), Puls höchstens bis zum Maximalpuls. Kurze Wiederholungen und Schwimmen (keine Pulsspalte) behalten
// ihr bisheriges Ziel als eigenes Ziel des Schritts.
function retarget(from, to) {
  if (!from || from === to) return;
  const sport = form.sport.value, eff = state.settings.effective || state.settings;
  const lthr = eff[meta.lthr_keys?.[sport] || "lthr_run"];
  const cap = lthr && eff.max_hr ? (eff.max_hr / lthr) * 100 : Infinity;
  const walk = (steps) => steps.forEach((s) => {
    if (s.kind === "repeat") return walk(s.steps);
    if (s.target) {  // eigenes Ziel bleibt
      if (s.target === to) delete s.target;
      return;
    }
    if (!(Number(s.low) || Number(s.high))) return;  // Pause, „so hart wie möglich“
    const lo = convertPct(sport, Number(s.low), from, to), hi = convertPct(sport, Number(s.high), from, to);
    if (lo == null || (to === "hr" && s.duration < SHORT_FOR_HR)) {
      s.target = from;
      return;
    }
    const r = (v) => Math.round(to === "hr" ? Math.min(v, cap) : v);
    Object.assign(s, { low: r(lo), high: r(hi) });
  });
  walk(current.steps);
}

export function openEditor(workout) {
  // Neues Workout: Sportart des Schwerpunkts (beim Triathlon Rad)
  const sport = { run: "run", ride: "ride", row: "row" }[state.settings.main_sport] || "ride";
  current = {
    sport, target: DEFAULT_TARGET[sport], name: "Neues Workout", description: "", steps: [], status: "planned",
    ...structuredClone(workout),
  };
  const w = current;
  $("#editor-title").textContent = w.id ? "Workout bearbeiten" : "Neues Workout";
  form.date.value = w.date;
  form.sport.value = w.sport;
  form.target.value = lastTarget = w.target;
  form.name.value = w.name;
  form.description.value = w.description || "";
  form.done.checked = w.status === "done";
  form.actual_tss.value = w.actual_tss ?? "";
  form.rpe.value = w.rpe ?? "";
  form.feel.value = w.feel ?? "";
  form.note.value = w.note || "";
  for (const cb of $("#sync-box").querySelectorAll("input")) {
    cb.checked = Boolean(w.sync?.[cb.value])
      || (!w.id && state.settings.auto_sync.includes(cb.value) && state.connected?.[cb.value] !== false);
  }
  const synced = Object.keys(w.sync || {});
  $("#sync-state").textContent = synced.length ? `Übertragen: ${synced.join(", ")}` : "";
  $("#btn-delete").hidden = !w.id;
  $("#btn-circuit").hidden = !TIMER_SPORTS.includes(w.sport);
  renderTemplateOptions(w.sport, w.template);
  loadLibrary().then(() => editor.open && current === w && renderTemplateOptions(form.sport.value, $("#tpl-kind").value));
  renderSteps();
  openCircuitEditor(current);
  if (!editor.open) editor.showModal();
}

function renderTemplateOptions(sport, selected = null) {
  const fitting = state.templates.filter((t) => t.sports.includes(sport));
  const own = libraryFor(sport);
  const options = (list) => list.map((t) => `<option value="${t.key}">${escapeHtml(t.name)}</option>`).join("");
  $("#tpl-kind").innerHTML = (own.length ? '<optgroup label="Vorlagen">' : "") + options(fitting.length ? fitting : state.templates)
    + (own.length ? `</optgroup><optgroup label="Meine Workouts">${options(own.map((x) => ({ key: `lib:${x.id}`,
      name: x.duration ? `${x.name} · ${fmtMin(x.duration)}` : x.name })))}</optgroup>` : "");
  if (selected && [...$("#tpl-kind").options].some((o) => o.value === selected)) $("#tpl-kind").value = selected;
  showTemplateKind();
}

// Eigenes Workout gewählt: keine Minuten (es bringt seine Schritte mit), dafür „Entfernen“
function showTemplateKind() {
  const own = $("#tpl-kind").value.startsWith("lib:");
  $("#tpl-min").hidden = own;
  $("#tpl-min").nextSibling.textContent = own ? " " : " min ";
  $("#btn-lib-delete").hidden = !own;
}

function loadLibraryWorkout(item) {
  Object.assign(current, structuredClone({ steps: item.steps || [], template: item.template || "", target: item.target,
                                           circuit: item.circuit || null }));
  if (!form.name.value || form.name.value === "Neues Workout") form.name.value = item.name;
  if (!form.description.value) form.description.value = item.description || "";
  form.target.value = lastTarget = item.target || form.target.value;
}

// Formular → Workout (für Speichern und den Zirkel-Timer)
export function readForm() {
  Object.assign(current, {
    date: form.date.value, sport: form.sport.value, target: form.target.value,
    name: form.name.value, description: form.description.value,
    status: form.done.checked ? "done" : "planned",
    actual_tss: form.actual_tss.value === "" ? null : Number(form.actual_tss.value),
    rpe: form.rpe.value === "" ? null : Number(form.rpe.value),
    feel: form.feel.value === "" ? null : Number(form.feel.value),
    note: form.note.value.trim(),
  });
  finishCircuit(current);
  return current;
}

function stepRow(s, list, index) {
  const row = document.createElement("div");
  row.className = "step";
  row.innerHTML = `
    <select>${Object.entries(KIND_LABEL).map(([k, l]) => `<option value="${k}" ${k === s.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
    <label class="inline"><input type="number" min="0.25" step="0.25" value="${s.duration / 60}"><span class="unit">min</span></label>
    <label class="inline"><input type="number" min="0" max="200" value="${s.low}"><span class="unit">%</span></label>
    <label class="inline"><input type="number" min="0" max="200" value="${s.high}"><span class="unit">%</span></label>
    <select class="step-target" title="Woran sich dieser Schritt orientiert – unabhängig von den anderen Schritten"></select>
    <input class="step-cadence" placeholder="rpm" value="${s.cadence ? [...new Set(s.cadence)].join("-") : ""}"
      title="Trittfrequenz (optional), z. B. 90 oder 85-95">
    <span class="abs" title="Zielbereich aus deinen Schwellenwerten"></span>
    <button type="button" class="ghost" title="Entfernen">✕</button>`;
  const [kind, dur, low, high, target, cadence] = row.querySelectorAll("select, input");
  const abs = row.querySelector(".abs");
  const showAbs = () => (abs.textContent = absoluteRange(s, form.sport.value, form.target.value));
  // Ziel je Schritt: z. B. Einlaufen nach Puls, Intervalle nach Pace – leer heißt „wie das Workout“
  const sportChoices = TARGETS_FOR[form.sport.value] || [];
  const choices = sportChoices.length ? [...new Set([form.target.value, ...sportChoices])] : [];
  if (s.target && !choices.includes(s.target)) delete s.target;  // z. B. nach Wechsel Laufen → Rad
  target.style.visibility = cadence.style.visibility = choices.length ? "" : "hidden";  // Platz in der Zeile behalten
  target.innerHTML = choices.map((k) => `<option value="${k}">${TARGET_SHORT[k]}</option>`).join("");
  target.value = stepTarget(s, form.target.value);
  const update = () => {
    Object.assign(s, { kind: kind.value, duration: Math.round(Number(dur.value) * 60), low: Number(low.value), high: Number(high.value) });
    if (choices.length && target.value !== form.target.value) s.target = target.value;
    else delete s.target;
    // Trittfrequenz als Text ("90", "85-95"); der Server prüft und speichert sie als [von, bis]
    if (cadence.value.trim() && choices.length) s.cadence = cadence.value.trim();
    else delete s.cadence;
    showAbs();
    updatePreview();
  };
  showAbs();
  [kind, dur, low, high, target, cadence].forEach((el) => el.addEventListener("input", update));
  row.querySelector("button").onclick = () => { list.splice(index, 1); renderSteps(); };
  return row;
}

function renderSteps() {
  const box = $("#steps");
  box.innerHTML = "";
  const steps = current.steps;
  steps.forEach((s, i) => {
    if (s.kind !== "repeat") return box.append(stepRow(s, steps, i));
    const block = document.createElement("div");
    block.className = "repeat";
    block.innerHTML = `<div class="head">Wiederholung <input type="number" min="1" step="1" value="${s.count}"> ×
      <button type="button" class="small">+ Schritt</button><button type="button" class="ghost" title="Entfernen">✕</button></div>`;
    const [count] = block.querySelectorAll("input");
    count.oninput = () => { s.count = Math.max(1, Math.round(Number(count.value)) || 1); updatePreview(); };
    const [add, remove] = block.querySelectorAll("button");
    add.onclick = () => { s.steps.push({ kind: "interval", duration: 300, low: 95, high: 100 }); renderSteps(); };
    remove.onclick = () => { steps.splice(i, 1); renderSteps(); };
    s.steps.forEach((c, j) => block.append(stepRow(c, s.steps, j)));
    box.append(block);
  });
  updatePreview();
}

function updatePreview() {
  drawProfile($("#profile"), current.steps, form.sport.value, form.target.value);
  const st = workoutStats(current);
  $("#stats").textContent = `Dauer ${fmtMin(st.duration)}, geschätzt ${st.tss} TSS, IF ${fmtNum(st.IF)}`;
}

// Kraft-Zirkel mit Übungen, die Garmin nicht kennt: vor dem Senden an Garmin fragen
function confirmGarminNotes() {
  const garmin = $("#sync-box").querySelector('input[value="garmin"]');
  const notes = garmin?.checked ? noteOnlyExercises(current) : [];
  return !notes.length || confirm(`Garmin kennt ${notes.length === 1 ? "diese Übung" : "diese Übungen"} nicht: `
    + `${notes.join(", ")}.\n\nAuf der Uhr ${notes.length === 1 ? "steht sie" : "stehen sie"} nur als Notiz. Trotzdem speichern?\n`
    + "(Abbrechen und im Zirkel „Garmin-Übung wählen“, damit die Uhr sie kennt.)");
}

async function saveCurrent(syncTargets = null) {
  if (!confirmGarminNotes()) return;
  let res = await api("/api/workouts", { method: "POST", body: readForm() });
  // Beim Speichern wurden bereits übertragene Ziele aktualisiert – nur neue noch senden.
  const missing = (syncTargets || []).filter((t) => !res.workout.sync?.[t]);
  if (missing.length) {
    const sent = await api(`/api/workouts/${res.workout.id}/sync`, { method: "POST", body: { targets: missing } });
    res = { workout: sent.workout, errors: { ...res.errors, ...sent.errors } };
  }
  editor.close();
  reportSync(res);
}

export function bindEditor() {
  bindCircuitEditor();
  bindPlanning();
  $("#btn-new").onclick = () => openEditor({ date: todayIso() });
  $("#tpl-kind").onchange = showTemplateKind;
  $("#btn-lib-save").onclick = withBusy($("#btn-lib-save"), async () => {
    await saveToLibrary({ ...readForm(), id: undefined });
    renderTemplateOptions(form.sport.value, $("#tpl-kind").value);
  });
  $("#btn-lib-delete").onclick = withBusy($("#btn-lib-delete"), async () => {
    const item = libraryItem($("#tpl-kind").value.slice(4));
    if (!item || !confirm(`„${item.name}“ aus der Bibliothek entfernen? Geplante Workouts bleiben.`)) return;
    await deleteFromLibrary(item.id);
    renderTemplateOptions(form.sport.value);
    toast("Aus der Bibliothek entfernt");
  });
  $("#btn-template").onclick = async () => {
    const own = libraryItem($("#tpl-kind").value.startsWith("lib:") && $("#tpl-kind").value.slice(4));
    if (own) {
      loadLibraryWorkout(own);
      renderSteps();
      current.sport = form.sport.value;
      openCircuitEditor(current);
      return;
    }
    const t = await api(`/api/templates/${$("#tpl-kind").value}?sport=${form.sport.value}&minutes=${$("#tpl-min").value}`);
    Object.assign(current, { steps: t.steps, template: t.template, target: t.target, circuit: t.circuit });
    current.sport = form.sport.value;
    openCircuitEditor(current);
    if (!form.name.value || form.name.value === "Neues Workout") form.name.value = t.name;
    if (!form.description.value) form.description.value = t.description;
    form.target.value = lastTarget = t.target;
    renderSteps();
  };
  // neue Schritte mit den Zielen der Sportart (Grundlage, VO2max-Intervall, Pause) statt der Rad-Werte für alle
  const goal = (key) => meta.zone_model[form.sport.value]?.goals[key] || meta.zone_model.ride.goals[key];
  const pct = (key) => ({ low: goal(key).low, high: goal(key).high });
  $("#btn-add-step").onclick = () => { current.steps.push({ kind: "steady", duration: 600, ...pct("endu") }); renderSteps(); };
  $("#btn-add-repeat").onclick = () => {
    current.steps.push({ kind: "repeat", count: 4, steps: [
      { kind: "interval", duration: 240, ...pct("vo2") }, { kind: "recovery", duration: 240, ...pct("off") },
    ] });
    renderSteps();
  };
  form.sport.onchange = () => {
    form.target.value = lastTarget = DEFAULT_TARGET[form.sport.value] || "hr";
    $("#btn-circuit").hidden = !TIMER_SPORTS.includes(form.sport.value);
    renderTemplateOptions(form.sport.value);
    renderSteps();
    current.sport = form.sport.value;
    openCircuitEditor(current);
  };
  form.target.onchange = () => { retarget(lastTarget, form.target.value); lastTarget = form.target.value; renderSteps(); };
  $("#btn-save").onclick = withBusy($("#btn-save"), () => saveCurrent());
  $("#btn-send").onclick = withBusy($("#btn-send"), () =>
    saveCurrent([...$("#sync-box").querySelectorAll("input:checked")].map((cb) => cb.value)));
  $("#btn-delete").onclick = withBusy($("#btn-delete"), async () => {
    if (!confirm("Workout löschen? Es wird auch auf den Geräten entfernt.")) return;
    await api(`/api/workouts/${current.id}`, { method: "DELETE" });
    editor.close();
    toast("Gelöscht");
    dataChanged();
  });
}
