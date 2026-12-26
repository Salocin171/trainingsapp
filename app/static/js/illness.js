// Krankheit: krank melden, beim Öffnen nachfragen („Noch krank?“), gesund melden. Danach gleicht die App die Geräte in kleinen
// Schritten ab (krank: abräumen, gesund: wieder senden), auch über mehrere Besuche hinweg. Regeln: app/illness.py.
import { $, api, dataChanged, state, toast, withBusy } from "./core.js";
import { escapeHtml, fmtDate, todayIso } from "./format.js";
import { icon } from "./icons.js";

const dialog = $("#illness-dialog"), form = $("#illness-form");
const save = $("#btn-illness-save"), other = $("#btn-illness-other"), undo = $("#btn-illness-undo");
const day = (iso) => fmtDate(iso, { weekday: "short", day: "2-digit", month: "2-digit" });
const trainings = (n) => (n === 1 ? "1 Training" : `${n} Trainings`);
let view = "report";

export function dayAfter(iso, days = 1) {
  const d = new Date(`${iso}T12:00`);
  d.setDate(d.getDate() + days);
  return d.toLocaleDateString("sv-SE");
}

// --- Seitenleiste

export function renderIllness(status) {
  state.illness = status;
  const card = $("#illness-card"), { current, easy, jobs } = status;
  card.hidden = !current && !easy;
  card.classList.toggle("easy", !current);
  const devices = jobs ? `<p class="muted small">${current ? `Auf deinen Geräten stehen noch ${trainings(jobs)}.` : `Noch ${trainings(jobs)} auf dem Weg zu deinen Geräten.`}</p>` : "";
  if (current) {
    card.innerHTML = `<h2>${icon("ill")}Krank seit ${day(current.start)}</h2>
      <p>Heute ist Tag ${current.days}. Deine Trainings sind pausiert, erhol dich gut.</p>${devices}
      <div class="row"><button class="small primary" data-view="well">Wieder gesund</button>
        <button class="small" data-view="ask">Ändern</button></div>`;
  } else if (easy) {
    card.innerHTML = `<h2>${icon("ill")}Wiedereinstieg bis ${day(easy.easy_until)}</h2>
      <p>Heute höchstens ${easy.minutes} Minuten und nur locker. Kommen die Beschwerden zurück, melde dich wieder krank.</p>${devices}
      <div class="row"><button class="small" data-view="report">Wieder krank</button></div>`;
  }
}

// --- Dialog: je eine Ansicht

function show(name) {
  view = name;
  const ill = state.illness?.current, today = todayIso();
  form.querySelectorAll("[data-view]").forEach((el) => (el.hidden = el.dataset.view !== name));
  $("#illness-title").textContent = { report: "Krankheit eintragen", ask: "Bist du noch krank?", well: "Schön, dass es dir besser geht" }[name];
  save.textContent = { report: "Krank melden", ask: "Noch krank", well: "Gesund melden" }[name];
  other.textContent = { report: "Abbrechen", ask: "Wieder gesund", well: "Zurück" }[name];
  undo.hidden = name !== "ask";
  if (name === "report") {
    form.state.value = "ill";
    form.start.max = form.end.max = form.start.value = form.end.value = today;
  }
  if (name === "ask") $("#illness-since").textContent = `Krank gemeldet seit ${day(ill.start)}, heute ist Tag ${ill.days}.`;
  if (name === "well") Object.assign(form.well, { min: dayAfter(ill.start), max: dayAfter(today), value: ill.start < today ? today : dayAfter(today) });
  form.start.required = name === "report";
  form.well.required = name === "well";
  form.fever.checked = false;
  form.easy.checked = true;
  update();
  if (!dialog.open) dialog.showModal();
  save.focus();
}

function update() {
  const past = view === "report" && form.state.value === "past";
  $("#illness-end").hidden = !past;
  form.end.min = past ? form.start.value : "";
  $("#illness-return").hidden = !past && view !== "well";
  $("#illness-doctor").hidden = !form.fever.checked;
  if (view === "report") save.textContent = past ? "Eintragen" : "Krank melden";
  $("#illness-effect").textContent = view === "ask" ? "Bei „Noch krank“ fällt auch das heutige Training weg. Morgen fragt die App wieder."
    : view === "well" ? "Danach gehen deine Trainings wieder an alle Geräte."
    : past ? "Nicht erledigte Trainings dieser Tage werden gelöscht, auch auf den Geräten."
    : "Nicht erledigte Trainings seit diesem Tag werden gelöscht. Alle späteren sind pausiert und verschwinden von Uhr, Zwift und "
      + "Kalender, bis du wieder gesund bist. Die App fragt jeden Tag nach.";
}

export async function openIllness(name) {
  const past = (await api("/api/illness")).filter((i) => i.end);
  $("#illness-past").hidden = !past.length;
  $("#illness-past ul").innerHTML = past.map((i) => `<li><span>${escapeHtml(day(i.start))} bis ${escapeHtml(day(i.end))} (${i.days === 1 ? "1 Tag" : `${i.days} Tage`})</span>
    <button type="button" class="small ghost danger" data-delete="${i.id}" data-back="${i.removed}">Löschen</button></li>`).join("");
  show(state.illness?.current ? name || "ask" : "report");
}

// --- Aktionen

async function act(path, options, done) {
  const res = await api(path, options);
  dialog.close();
  toast(done(res), 5000);
  dataChanged();
  if (res.jobs) updateDevices().catch((e) => toast(e.message, 8000));  // läuft im Hintergrund weiter
}

const post = (body) => ({ method: "POST", body });

async function submit() {
  const ill = state.illness?.current;
  if (view !== "ask" && !form.reportValidity()) return;
  if (view === "ask") {
    return act(`/api/illness/${ill.id}/still`, post({}), (r) => `Gute Besserung!${r.removed ? ` ${trainings(r.removed)} gelöscht.` : ""}`);
  }
  const eased = (r) => (r.eased ? ` ${trainings(r.eased)} für den Wiedereinstieg angepasst.` : "");
  const back = { fever: form.fever.checked, easy: form.easy.checked };
  if (view === "well") {
    return act(`/api/illness/${ill.id}/recovered`, post({ end: dayAfter(form.well.value, -1), ...back }), (r) => `Willkommen zurück!${eased(r)}`);
  }
  const past = form.state.value === "past";
  return act("/api/illness", post({ start: form.start.value, ...(past ? { end: form.end.value, ...back } : {}) }),
    (r) => `${past ? "Eingetragen." : "Gute Besserung!"}${r.removed ? ` ${trainings(r.removed)} gelöscht.` : ""}${eased(r)}`);
}

async function remove(id, count) {
  if (count && !confirm(`Krankheit löschen? ${trainings(count)} aus dieser Zeit ${count === 1 ? "kommt" : "kommen"} dann wieder in den Plan.`)) return;
  await act(`/api/illness/${id}`, { method: "DELETE" }, (r) => `Zurückgenommen.${r.back ? ` ${trainings(r.back)} wieder im Plan.` : ""}`);
}

let running = false;
async function updateDevices() {
  if (running) return;  // der laufende Abgleich sieht den neuen Stand beim nächsten Schritt selbst
  running = true;
  const errors = [];
  try {
    for (let skip = 0, left = 1; left;) {
      const res = await api(`/api/illness/devices?skip=${skip}`, { method: "POST" });
      ({ left, failed: skip } = res);
      errors.push(...res.errors);
      if (left) toast(`Deine Geräte werden aktualisiert, noch ${trainings(left)} …`, 30000);
    }
    toast(errors.length ? `Nicht alles hat geklappt, beim nächsten Öffnen geht es weiter: ${errors.slice(0, 3).join(" | ")}` : "Deine Geräte sind auf dem neuesten Stand.",
      errors.length ? 10000 : 4000);
  } finally {
    running = false;
    dataChanged();
  }
}

// Beim Öffnen der App: offenen Abgleich fortsetzen und einmal am Tag fragen
export async function askIllness() {
  if (state.illness?.jobs) updateDevices().catch((e) => toast(e.message, 8000));
  if (!state.illness?.ask) return;
  await openIllness("ask");
  await new Promise((closed) => dialog.addEventListener("close", closed, { once: true }));
}

export function bindIllness() {
  const open = (name) => openIllness(name).catch((e) => toast(e.message, 6000));
  $("#btn-illness").onclick = () => open();
  $("#illness-card").onclick = (e) => { const b = e.target.closest("[data-view]"); if (b) open(b.dataset.view); };
  save.onclick = withBusy(save, submit);
  other.onclick = () => (view === "report" ? dialog.close() : show(view === "ask" ? "well" : "ask"));
  undo.onclick = withBusy(undo, () => remove(state.illness.current.id, state.illness.current.removed));
  form.addEventListener("input", update);
  form.addEventListener("keydown", (e) => {  // Enter im Feld = speichern, nicht schließen
    if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); save.click(); }
  });
  $("#illness-past").onclick = (e) => {
    const b = e.target.closest("[data-delete]");
    if (b) withBusy(b, () => remove(b.dataset.delete, Number(b.dataset.back)))();
  };
}
