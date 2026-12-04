// Garmin-Übungskatalog (Kraft): laden, suchen, Namen zuordnen und die Auswahl „Übung wählen“.
// Katalog: /static/garmin-exercises.json (aus dem Garmin-Connect-Workout-Builder, siehe scripts/garmin_exercises.py).
// Zuordnung freier Namen wie beim Senden (app/exercises.py): feste Kennung → eindeutiger Katalogname → Suchmuster.
import { $, meta } from "./core.js";
import { escapeHtml } from "./format.js";

let catalog = null;   // {categories, muscles, exercises: [{c, e, de, en, m, m2, bw?, fit?}], byKey, names}
let loading = null;

export function loadCatalog() {
  loading ||= fetch("/static/garmin-exercises.json").then((r) => r.json()).then((data) => {
    const byKey = new Map(), seen = new Map();
    for (const e of data.exercises) {
      e.key = `${e.c}/${e.e}`;
      e.text = fold([e.de, e.en, data.categories[e.c].de, data.categories[e.c].en, e.key,
                     meta.exercise_aliases?.[e.key] || ""].join(" "));
      byKey.set(e.key, e);
      if (e.c === e.e) continue;  // allgemeiner Eintrag der Kategorie – nicht über den Namen zuordnen
      for (const n of [fold(e.de), fold(e.en)]) seen.set(n, seen.has(n) && seen.get(n) !== e.key ? null : e.key);
    }
    catalog = { ...data, byKey, names: seen, patterns: (meta.exercise_patterns || []).map(([p, k]) => [new RegExp(p), k]) };
    return catalog;
  });
  return loading;
}

// Wie _fold in app/exercises.py: klein, ß → ss, Satzzeichen als Leerzeichen
export function fold(text) {
  return String(text).normalize("NFKC").toLowerCase().replace(/ß/g, "ss").replace(/[^\p{L}\p{N}_]+/gu, " ").trim();
}

export const exerciseByKey = (key) => catalog?.byKey.get(String(key || "").toUpperCase()) || null;
export const categoryName = (c) => catalog?.categories[c]?.de || c;
const muscleName = (m) => catalog?.muscles[m]?.de || m;

// Was an die Uhr geht: {entry, auto} oder null (= nur Notiz). auto = über den Namen gefunden, nicht fest gewählt.
export function garminFor(ex) {
  if (!catalog) return null;
  const fixed = exerciseByKey(ex.garmin);
  if (fixed) return { entry: fixed, auto: false };
  const name = fold(ex.name || "");
  if (!name) return null;
  const key = catalog.names.get(name) || catalog.patterns.find(([re]) => re.test(String(ex.name).toLowerCase()))?.[1];
  const entry = key && exerciseByKey(key);
  return entry ? { entry, auto: true } : null;
}

export function searchExercises(query, { category = "", muscle = "", bodyweight = false } = {}, limit = 80) {
  const words = fold(query).split(" ").filter(Boolean), wanted = words.join(" ");
  const hits = [];
  for (const e of catalog.exercises) {
    if ((category && e.c !== category) || (muscle && !e.m.includes(muscle) && !e.m2.includes(muscle)) || (bodyweight && !e.bw)) continue;
    if (!words.every((w) => e.text.includes(w))) continue;
    const names = [fold(e.de), fold(e.en)];
    const rank = names.includes(wanted) ? 0 : names.some((n) => n.startsWith(wanted)) ? 1
      : names.some((n) => n.split(" ").some((part) => part.startsWith(words[0] || ""))) ? 2 : 3;
    hits.push([rank, e.fit === false, e.de.length, e]);
  }
  hits.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  return { total: hits.length, items: hits.slice(0, limit).map((h) => h[3]) };
}

// --- Auswahl-Dialog ------------------------------------------------------------------------------------------

const picker = () => $("#exercise-picker");
let resolvePick = null;

function resultRow(e) {
  const muscles = e.m.map(muscleName).join(", ");
  const sub = [e.en !== e.de ? e.en : "", muscles].filter(Boolean).join(" – ");
  return `<li><button type="button" class="ex-hit" data-key="${e.key}">
    <span class="ex-hit-name">${escapeHtml(e.de)}${e.fit === false
      ? ' <span class="ex-new" title="Neu bei Garmin – ältere Uhren kennen diese Übung evtl. noch nicht">neu</span>' : ""}</span>
    <span class="ex-hit-cat">${escapeHtml(categoryName(e.c))}</span>
    ${sub ? `<span class="ex-hit-sub">${escapeHtml(sub)}</span>` : ""}</button></li>`;
}

function renderResults() {
  const f = $("#exercise-picker-form");
  const query = f.q.value.trim();
  const filters = { category: f.category.value, muscle: f.muscle.value, bodyweight: f.bodyweight.checked };
  const list = $("#ex-results"), info = $("#ex-count");
  if (!query && !filters.category && !filters.muscle && !filters.bodyweight) {
    // Ohne Suche: häufige Übungen für Stabi und Kraft zu Hause
    const common = (meta.exercise_common || []).map(exerciseByKey).filter(Boolean);
    info.textContent = "Häufig für Stabi und Kraft – oder oben suchen, auf Deutsch oder Englisch.";
    list.innerHTML = common.map(resultRow).join("");
  } else {
    const { total, items } = searchExercises(query, filters);
    info.textContent = total ? (total > items.length ? `${total} Treffer, die ersten ${items.length}` : `${total} Treffer`)
      : "Keine Garmin-Übung gefunden. Andere Schreibweise oder englischen Namen probieren.";
    list.innerHTML = items.map(resultRow).join("");
  }
  const own = $("#ex-own");
  own.hidden = !query || !f.dataset.allowOwn;
  own.innerHTML = `„${escapeHtml(query)}“ als eigene Übung übernehmen <span class="ex-note">nur Notiz auf der Uhr</span>`;
}

// Übung wählen → Promise mit {key} (Garmin-Übung), {own: name} (eigene Übung) oder null (abgebrochen)
export async function pickExercise({ query = "", allowOwn = true, title = "Übung wählen" } = {}) {
  await loadCatalog();
  const dialog = picker(), f = $("#exercise-picker-form");
  $("#exercise-picker-title").textContent = title;
  if (!f.category.options.length) {
    f.category.innerHTML = '<option value="">Alle Kategorien</option>' + Object.entries(catalog.categories)
      .sort((a, b) => a[1].de.localeCompare(b[1].de, "de"))
      .map(([k, c]) => `<option value="${k}">${escapeHtml(c.de)}</option>`).join("");
    f.muscle.innerHTML = '<option value="">Alle Muskelgruppen</option>' + Object.entries(catalog.muscles)
      .sort((a, b) => a[1].de.localeCompare(b[1].de, "de"))
      .map(([k, m]) => `<option value="${k}">${escapeHtml(m.de)}</option>`).join("");
  }
  f.q.value = query;
  f.dataset.allowOwn = allowOwn ? "1" : "";
  renderResults();
  dialog.showModal();
  f.q.focus();
  f.q.select();
  return new Promise((resolve) => { resolvePick = resolve; });
}

function finish(result) {
  const resolve = resolvePick;
  resolvePick = null;
  picker().close();
  resolve?.(result);
}

export function bindExercisePicker() {
  const f = $("#exercise-picker-form");
  f.addEventListener("input", renderResults);
  f.addEventListener("submit", (e) => { if (e.submitter?.value !== "cancel") e.preventDefault(); });
  $("#ex-results").addEventListener("click", (e) => {
    const hit = e.target.closest(".ex-hit");
    if (hit) finish({ key: hit.dataset.key });
  });
  // Enter im Suchfeld: ersten Treffer nehmen; Pfeil runter springt in die Liste
  f.q.addEventListener("keydown", (e) => {
    const first = $("#ex-results .ex-hit");
    if (e.key === "Enter") { e.preventDefault(); if (first) finish({ key: first.dataset.key }); }
    if (e.key === "ArrowDown" && first) { e.preventDefault(); first.focus(); }
  });
  $("#ex-results").addEventListener("keydown", (e) => {
    const items = [...$("#ex-results").querySelectorAll(".ex-hit")], i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" && i < items.length - 1) { e.preventDefault(); items[i + 1].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); (i > 0 ? items[i - 1] : f.q).focus(); }
  });
  $("#ex-own").onclick = () => finish({ own: f.q.value.trim() });
  picker().addEventListener("close", () => { if (resolvePick) finish(null); });
}
