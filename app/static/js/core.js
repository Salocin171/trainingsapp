// Grundlagen für alle Module: DOM-Kurzform, API-Aufrufe, Meldungen, gemeinsamer Zustand.

export const $ = (sel, root = document) => root.querySelector(sel);

// Daten, die mehrere Teile der Oberfläche brauchen (beim Start bzw. von der Seitenleiste geladen)
export const state = {
  settings: null, templates: [], raceTypes: [], connected: null, ready: null,  // ready: erledigt, sobald connected bekannt ist
  suggestions: [], goals: [], conflicts: [], cycleStart: null, illness: null,
};

// Konstanten vom Server (GET /api/meta), damit sie nicht doppelt gepflegt werden – beim Start gefüllt
export const meta = { flat_tss_per_hour: {}, circuit_limits: {}, exercise_limits: {}, race_types: {} };

export const OFFLINE = "Die App antwortet nicht. Läuft sie noch? Sonst die Trainingsapp neu starten und die Seite neu laden.";

export async function api(path, options = {}) {
  const raw = options.body instanceof Blob || options.body instanceof ArrayBuffer;  // Datei-Upload: unverändert senden
  let res;
  try {
    res = await fetch(path, {
      headers: raw ? {} : { "Content-Type": "application/json" },
      ...options,
      body: raw ? options.body : options.body ? JSON.stringify(options.body) : undefined,
    });
  } catch {  // Server beendet, Computer im Ruhezustand o. Ä. – statt „Failed to fetch“
    throw new Error(OFFLINE);
  }
  if (res.status === 401) location.href = "/login";  // Online-Version: Sitzung abgelaufen
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errorText(data.detail) || res.statusText);
  return data;
}

// FastAPI liefert Prüffehler (422) als Liste: [{loc: ["body", "ftp"], msg: "..."}]
function errorText(detail) {
  if (!Array.isArray(detail)) return detail;
  return detail.map((d) => `${d.loc?.slice(1).join(".") || ""}: ${d.msg}`).join(" · ");
}

export function toast(msg, ms = 3500) {
  const el = $("#toast");
  el.textContent = msg;
  // Als Popover neu öffnen: nur so liegt die Meldung über einem offenen Dialog statt unsichtbar dahinter
  if (el.matches(":popover-open")) el.hidePopover();
  el.showPopover();
  el.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove("show"), ms);
}

// Stand einer Verbindung neben dem Knopf (.connect-state). kind: busy (Kreisel) | error | ok | "" (Hinweis)
export function showState(id, text, kind = "") {
  $(id).textContent = text;
  $(id).dataset.kind = kind;
}

// Pflichtfelder prüfen: fehlt eins, Hinweis zeigen und hineinspringen. fields: [[Feld, "Bezeichnung"], …]
export function missing(id, fields) {
  const empty = fields.filter(([input]) => !input.value.trim());
  if (!empty.length) return false;
  showState(id, `Bitte noch eingeben: ${empty.map(([, label]) => label).join(" und ")}.`, "error");
  empty[0][0].focus();
  return true;
}

// Knopf während der Aktion sperren, Fehler als Meldung zeigen
export function withBusy(button, fn) {
  return async () => {
    button.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, 8000); } finally { button.disabled = false; }
  };
}

// Nach jeder Änderung Seitenleiste und Kalender neu laden. main.js meldet dafür refreshSidebar an –
// so müssen Dialoge die Seitenleiste nicht kennen.
const changeListeners = [];
export const onDataChanged = (fn) => changeListeners.push(fn);
export const dataChanged = () => changeListeners.forEach((fn) => fn());

// Antwort von POST /api/workouts bzw. …/sync melden
export function reportSync(res) {
  const errors = Object.entries(res.errors || {});
  const synced = Object.keys(res.workout?.sync || {});
  if (errors.length) toast(errors.map(([k, v]) => `${k}: ${v}`).join(" | "), 8000);
  else if (res.workout?.paused?.length) toast("Gespeichert. An deine Geräte geht es, sobald du wieder gesund bist.", 5000);
  else toast(synced.length ? `Gespeichert und übertragen an ${synced.join(", ")}` : "Gespeichert");
  dataChanged();
}
