// Planen wie in TrainingPeaks & Co.: Workout auf andere Tage kopieren, ganze Woche kopieren, eigene Bibliothek.
// Kopien übernehmen nur den Inhalt (app/library.py) – nie die Übertragung an Geräte, den Status oder Feedback.
import { $, api, dataChanged, toast, withBusy } from "./core.js";
import { escapeHtml, fmtDate } from "./format.js";

const dialog = () => $("#copy-dialog");
let source = null;          // Workout, das kopiert wird
export let libraryItems = [];

const addDays = (iso, days) => {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + days);
  return d.toLocaleDateString("sv-SE");
};
const mondayOf = (iso) => addDays(iso, -((new Date(`${iso}T12:00:00`).getDay() + 6) % 7));
const dayLabel = (iso) => fmtDate(iso, { weekday: "short", day: "2-digit", month: "2-digit" });

// --- Bibliothek --------------------------------------------------------------------------------------------

export async function loadLibrary() {
  libraryItems = await api("/api/library").catch(() => []);
  return libraryItems;
}

export const libraryFor = (sport) => libraryItems.filter((x) => x.sport === sport);
export const libraryItem = (id) => libraryItems.find((x) => String(x.id) === String(id));

export async function saveToLibrary(workout) {
  const body = workout.id ? { workout_id: workout.id } : { workout };
  const item = await api("/api/library", { method: "POST", body });
  await loadLibrary();
  toast(`In der Bibliothek: ${item.name} – im Editor unter „Meine Workouts“`);
  return item;
}

export async function deleteFromLibrary(id) {
  await api(`/api/library/${id}`, { method: "DELETE" });
  await loadLibrary();
}

// --- Kopieren ----------------------------------------------------------------------------------------------

const scope = () => $("#copy-form").scope.value;

function dateRow(value = "") {
  const row = document.createElement("div");
  row.className = "copy-date";
  row.innerHTML = `<input type="date" value="${value}" required aria-label="Zieldatum">
    <span class="copy-day muted small"></span>
    <button type="button" class="ghost" title="Entfernen" aria-label="Tag entfernen">✕</button>`;
  const input = row.querySelector("input");
  const showDay = () => (row.querySelector(".copy-day").textContent = input.value
    ? (scope() === "week" ? `Woche ab ${dayLabel(mondayOf(input.value))}` : dayLabel(input.value)) : "");
  row.showDay = showDay;
  row.querySelector("button").onclick = () => { row.remove(); renderCopy(); };
  showDay();
  return row;
}

function targetDates() {
  return [...$("#copy-dates").querySelectorAll("input")].map((i) => i.value).filter(Boolean);
}

function renderCopy() {
  const week = scope() === "week";
  const rows = $("#copy-dates");
  if (week) [...rows.children].slice(1).forEach((r) => r.remove());  // eine Zielwoche
  if (!rows.children.length) rows.append(dateRow(addDays(source.date, 7)));
  rows.querySelectorAll(".copy-date").forEach((r) => {
    r.querySelector("button").hidden = rows.children.length < 2;
    r.showDay();
  });
  $("#copy-add-date").hidden = week;
  const from = mondayOf(source.date);
  $("#copy-what").innerHTML = week
    ? `Alle Workouts der Woche ab <b>${dayLabel(from)}</b> – jeweils auf denselben Wochentag der Zielwoche.`
    : `<b>${escapeHtml(source.name)}</b> vom ${dayLabel(source.date)}`;
  $("#btn-copy").textContent = week ? "Woche kopieren" : targetDates().length > 1 ? `${targetDates().length}× kopieren` : "Kopieren";
}

export function openCopy(workout) {
  source = workout;
  const f = $("#copy-form");
  f.scope.value = "workout";
  $("#copy-dates").innerHTML = "";
  renderCopy();
  dialog().showModal();
}

async function runCopy() {
  const dates = targetDates();
  if (!dates.length) return toast("Wähle mindestens einen Tag");
  const res = scope() === "week"
    ? await api("/api/weeks/copy", { method: "POST", body: { source: source.date, target: dates[0] } })
    : await api(`/api/workouts/${source.id}/copy`, { method: "POST", body: { dates } });
  dialog().close();
  const n = res.workouts.length;
  toast(res.errors.length ? res.errors.join(" | ") : `${n} ${n === 1 ? "Workout" : "Workouts"} kopiert`, res.errors.length ? 8000 : 3500);
  dataChanged();
}

// Im Kalender mit gedrückter ⌥/Alt-Taste ziehen: Kopie statt Verschieben
export async function copyByDrag(workout, day) {
  const res = await api(`/api/workouts/${workout.id}/copy`, { method: "POST", body: { dates: [day] } });
  toast(res.errors.length ? res.errors.join(" | ") : `Kopiert auf ${dayLabel(day)}`);
  dataChanged();
}

export function bindPlanning() {
  const f = $("#copy-form");
  f.addEventListener("change", (e) => { if (e.target.name === "scope") renderCopy(); });
  f.addEventListener("input", (e) => { if (e.target.type === "date") renderCopy(); });
  $("#copy-add-date").onclick = () => {
    const last = targetDates().at(-1) || source.date;
    $("#copy-dates").append(dateRow(addDays(last, 7)));
    renderCopy();
  };
  // Schnellwahl: +1 / +2 / +4 Wochen ab dem Original
  f.querySelectorAll("[data-weeks]").forEach((b) => (b.onclick = () => {
    const day = addDays(source.date, 7 * Number(b.dataset.weeks));
    const empty = [...$("#copy-dates").querySelectorAll("input")].find((i) => !i.value);
    if (scope() === "week" || empty) (empty || $("#copy-dates input")).value = day;
    else if (!targetDates().includes(day)) $("#copy-dates").append(dateRow(day));
    renderCopy();
  }));
  $("#btn-copy").onclick = withBusy($("#btn-copy"), runCopy);
  loadLibrary();
}
