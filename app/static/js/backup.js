// Einstellungen → Daten & Datenschutz: Speicherort, Sicherung herunterladen und wiederherstellen (mit Prüfung und
// Rückfrage), dazu die Hilfe „Erste Schritte“ im Kopf der App.
import { $, api, meta, toast, withBusy } from "./core.js";
import { escapeHtml, fmtDate } from "./format.js";
import { showTour } from "./tour.js";

const settingsDialog = $("#settings");
const restoreDialog = $("#restore-dialog");
const helpDialog = $("#help-dialog");

const fmtSize = (bytes) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1).replace(".", ",")} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
const fmtWhen = (iso) => new Date(iso).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
const longDate = (iso) => fmtDate(iso, { day: "2-digit", month: "2-digit", year: "numeric" });

// „120 Workouts · 734 Aktivitäten (02.03.2024–04.12.2026) · …“
function contents(s) {
  const parts = Object.entries(s.counts).filter(([, n]) => n).map(([k, n]) => {
    const range = k === "activities" && s.first_activity ? ` (${longDate(s.first_activity)}–${longDate(s.last_activity)})` : "";
    return `${n} ${s.labels[k]}${range}`;
  });
  return parts.length ? parts.join(", ") : "keine Einheiten";
}

async function showInfo() {
  const box = $("#data-info");
  try {
    const i = await api("/api/backup/info");
    const path = i.db_path && `<div><span class="label">Gespeichert in</span><code>${escapeHtml(i.db_path)}</code></div>`;
    box.innerHTML = `${path}
      <div><span class="label">Inhalt</span>${escapeHtml(contents(i))} · ${fmtSize(i.size)}</div>`;
  } catch (e) {
    box.innerHTML = `<p class="data-error">${escapeHtml(e.message)}</p>`;
  }
}

function download() {
  const a = document.createElement("a");
  a.href = "/api/backup";
  a.download = "";
  document.body.append(a);
  a.click();
  a.remove();
  toast("Sicherung wird heruntergeladen – sie landet in deinem Download-Ordner.");
}

// Datei prüfen → Rückfrage mit Inhalt beider Stände → erst dann ersetzen
async function restoreFrom(file) {
  const error = $("#restore-error");
  error.hidden = true;
  const raw = await file.arrayBuffer();
  const post = (path) => api(path, { method: "POST", body: raw });
  let check;
  try {
    check = await post("/api/backup/check");
  } catch (e) {
    error.textContent = `${file.name}: ${e.message}`;
    error.hidden = false;
    return;
  }
  const b = check.backup, c = check.current;
  const online = meta.platform === "online", place = online ? "auf dem Server" : "auf diesem Computer";
  $("#restore-text").innerHTML = `
    <p>Die Daten ${place} werden durch die Sicherung ersetzt.</p>
    <dl class="restore-compare">
      <dt>Sicherung${b.created ? ` vom ${fmtWhen(b.created)}` : ""}</dt><dd>${escapeHtml(contents(b))}${b.goal_name ? ` · Ziel: ${escapeHtml(b.goal_name)}` : ""}</dd>
      <dt>Jetzt ${place}</dt><dd>${escapeHtml(contents(c))}${c.goal_name ? ` · Ziel: ${escapeHtml(c.goal_name)}` : ""}</dd>
    </dl>
    <p class="muted small">Vorher legt die App eine Kopie der jetzigen Daten ${online ? "auf dem Server an (zurückholen kann sie der Betreiber)"
    : "im Ordner <code>backups</code> neben der Datenbank an"}. Zugangsdaten (intervals.icu, iCal-Links, Garmin) bleiben, wie sie sind.</p>`;
  restoreDialog.returnValue = "";
  restoreDialog.showModal();
  const answer = await new Promise((resolve) =>
    restoreDialog.addEventListener("close", () => resolve(restoreDialog.returnValue), { once: true }));
  if (answer !== "restore") return;
  try {
    const res = await post("/api/backup/restore");
    sessionStorage.setItem("updateNote", `Sicherung wiederhergestellt: ${contents(res.summary)}. `
      + `Die vorherigen Daten liegen in ${res.safety_copy}.`);
    location.reload();  // Einstellungen, Kalender und Seitenleiste frisch laden
  } catch (e) {
    error.textContent = e.message;
    error.hidden = false;
  }
}

export function bindBackup() {
  settingsDialog.querySelector('[data-section="data"]').addEventListener("click", showInfo);
  $("#btn-backup").onclick = download;
  const input = $("#restore-file");
  $("#btn-restore").onclick = () => input.click();
  input.onchange = withBusy($("#btn-restore"), async () => {
    const file = input.files[0];
    input.value = "";  // dieselbe Datei später erneut wählbar
    if (file) await restoreFrom(file);
  });

  $("#btn-help").onclick = () => helpDialog.showModal();
  $("#btn-help-tour").onclick = () => { helpDialog.close(); showTour(true).catch(() => {}); };
  $("#btn-help-privacy").onclick = () => {
    helpDialog.close();
    $("#btn-settings").click();
    settingsDialog.querySelector('[data-section="data"]').click();
  };
}
