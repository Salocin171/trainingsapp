// Trainingsapp – Oberfläche. Kein Build-Schritt: Datei ändern, Browser neu laden.
//
// Ein Modul je Bereich; jedes bindet seine Knöpfe selbst (bind…). Gemeinsames steht in core.js (API, Zustand,
// Meldungen), format.js (Datum, Dauer, Tempo), labels.js (Bezeichnungen) und workout.js (TSS, Profil, Zielwerte).
import { $, api, dataChanged, meta, onDataChanged, state, toast, withBusy } from "./core.js";
import { bindActivities, importActivities } from "./activities.js";
import { bindAnalysis } from "./analysis.js";
import { bindBackup } from "./backup.js";
import { initCalendar, updateCalendarSize } from "./calendar.js";
import { bindAccess } from "./access.js";
import { bindEditor } from "./editor.js";
import { bindFeedback } from "./feedback.js";
import { bindGoals } from "./goals.js";
import { askIllness, bindIllness } from "./illness.js";
import { initNav, onPage } from "./nav.js";
import { bindPlanImport } from "./plan-import.js";
import { applyBackground, bindSeason } from "./season.js";
import { bindShare } from "./share.js";
import { bindSettings, openSettings, refreshFromGarmin, refreshStatus } from "./settings.js";
import { bindSetup, openSetup } from "./setup.js";
import { bindSidebar, initSidebarToggle, refreshSidebar } from "./sidebar.js";
import { bindTimer } from "./timer.js";
import { bindTour, showTour } from "./tour.js";
import { initUpdates } from "./update.js";
import { bindZones, checkFtpTest } from "./zones.js";
import { showNotice } from "./notice.js";

async function main() {
  let serverMeta;
  [state.settings, state.templates, state.raceTypes, serverMeta] = await Promise.all([
    api("/api/settings"), api("/api/templates"), api("/api/race-types"), api("/api/meta"),
  ]);
  Object.assign(meta, serverMeta);
  document.body.classList.add(`platform-${meta.platform}`);  // blendet .mac-only / .win-only passend aus
  let loaded;  // Kopf und Seitenleiste mit Daten gefüllt
  onDataChanged(() => { loaded = refreshSidebar().catch((e) => toast(e.message)); });
  applyBackground();

  initCalendar();
  initSidebarToggle();
  // Erst alle Knöpfe und Dialoge verdrahten – die Einrichtung kann gleich danach aufgehen
  bindSidebar();
  bindSeason();
  bindShare();
  bindEditor();
  bindTimer();
  bindFeedback();
  bindGoals();
  bindSettings();
  bindSetup();
  bindAnalysis();
  bindPlanImport();
  bindActivities();
  bindZones();
  bindIllness();
  bindBackup();
  bindAccess();
  bindTour();
  onPage("kalender", (_, changed) => changed && updateCalendarSize());
  const status = state.ready = refreshStatus().catch(() => {});
  dataChanged();  // vor initNav, sonst lüde eine direkt geöffnete Analyse alles doppelt
  initNav();
  $("#btn-logout").onclick = withBusy($("#btn-logout"), async () => {
    await api("/api/logout", { method: "POST" });
    location.href = "/login";
  });

  await status;
  let intro;  // einmalige Hinweise nach einem Update, nacheinander
  if (!state.settings.setup_done) openSetup();
  else intro = showNotice(openSettings).then(() => loaded).then(() => showTour()).then(askIllness).catch(() => {});
  refreshFromGarmin().catch((e) => toast(e.message, 6000));
  // Beim Öffnen die letzten 14 Tage nachladen, damit Wochenstunden und Ziele aktuell sind
  importActivities(14).then(({ sources }) => sources.length && dataChanged()).catch((e) => toast(`Import: ${e.message}`, 6000))
    .then(() => intro).then(() => checkFtpTest()).catch(() => {});  // erkannter FTP-Test → nachfragen
  await intro;  // sonst läge die Meldung nach einem Update unter der Einführung
  initUpdates();
}

main();
