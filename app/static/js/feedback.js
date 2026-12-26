// Feedback zu importierten Aktivitäten: Kennzahlen, Pulszonen, RPE, Befinden, Zuordnung zum Plan.
import { $, api, dataChanged, toast, withBusy } from "./core.js";
import { pace, paceUnit, showActivityLaps } from "./activity-laps.js";
import { openDetail } from "./detail.js";
import { escapeHtml, fmtMin, fmtNum } from "./format.js";
import { FEEL_LABEL, RPE_LABEL, SPORT_LABEL, sportVar } from "./labels.js";
import { showRoute } from "./route.js";
import { efficiency, zoneBar } from "./workout.js";

const feedbackDialog = $("#feedback-dialog");
const fform = $("#feedback-form");
const ENDURANCE = ["swim", "ride", "run", "row"];
let activity = null, shown = "";  // Aktivität im Dialog und der Name, wie er dort stand

// RPE- und Befinden-Auswahl in allen Formularen (Feedback und Workout-Editor)
function fillFeedbackOptions(root) {
  root.querySelectorAll('select[name="rpe"]').forEach((el) => (el.innerHTML = `<option value="">–</option>` +
    RPE_LABEL.map((l, i) => `<option value="${i}">${i} – ${l}</option>`).join("")));
  root.querySelectorAll('select[name="feel"]').forEach((el) => (el.innerHTML = `<option value="">–</option>` +
    Object.entries(FEEL_LABEL).map(([v, l]) => `<option value="${v}">${l}</option>`).join("")));
}

export function openFeedback(a, plan, dayWorkouts = []) {
  activity = a;
  const link = a.feedback?.plan_link;
  $("#feedback-plan-select").innerHTML = [
    `<option value="">Automatisch${link === undefined ? ` (${plan ? escapeHtml(plan.name) : "keins erkannt"})` : ""}</option>`,
    ...dayWorkouts.map((w) => `<option value="${w.id}">${escapeHtml(w.name)} (${fmtMin(w.duration)})</option>`),
    `<option value="0">Gehört zu keinem Plan</option>`,
  ].join("");
  $("#feedback-plan-select").value = link ?? "";
  $("#btn-open-plan").hidden = !plan;
  $("#btn-open-plan").onclick = () => { feedbackDialog.close(); openDetail(plan); };
  const m = a.metrics || {};
  const ef = efficiency(a);
  const facts = [
    [SPORT_LABEL[a.sport] || a.sport, a.date.split("-").reverse().join(".")],
    ["Dauer", fmtMin(a.duration)],
    a.distance ? ["Distanz", `${fmtNum((a.distance / 1000).toFixed(a.sport === "swim" ? 2 : 1))} km`] : null,
    m.speed && ENDURANCE.includes(a.sport) ? ["Ø Tempo", `${pace(m.speed, a.sport)}${paceUnit(a.sport)}`] : null,
    m.elevation_gain ? ["Höhenmeter", `${Math.round(m.elevation_gain)} m`] : null,
    ["TSS", Math.round(a.tss)],
    m.if ? ["IF", fmtNum(m.if.toFixed(2))] : null,
    m.avg_hr ? ["Ø Puls", `${Math.round(m.avg_hr)} bpm`] : null,
    m.max_hr ? ["Max. Puls", `${Math.round(m.max_hr)} bpm`] : null,
    m.avg_power ? ["Ø Leistung", `${Math.round(m.avg_power)} W`] : null,
    m.np ? ["NP", `${Math.round(m.np)} W`] : null,
    m.max_power ? ["Max. Leistung", `${m.max_power} W`] : null,
    m.cadence ? ["Ø Kadenz", m.cadence] : null,
    m.kj ? ["Arbeit", `${fmtNum(m.kj)} kJ`] : null,
    ef ? ["EF", fmtNum(ef.toFixed(2))] : null,
  ].filter(Boolean);
  $("#feedback-facts").innerHTML = facts.map(([k, v]) => `<div><span class="label">${escapeHtml(k)}</span><b>${escapeHtml(v)}</b></div>`).join("");
  // Pulszonen (eigene, sonst die der Uhr), darunter Zonen nach Watt/Tempo und der Abgleich – Schwimmen nach Tempo
  const source = { own: "Pulszonen (deine Schwellen)", device: "Pulszonen der Uhr bzw. von intervals.icu", pace: "Zonen nach Tempo (CSS)" };
  const signalLabel = a.sport === "ride" ? "Zonen nach Watt" : "Zonen nach Tempo";
  const check = m.zone_check;
  $("#feedback-zones").innerHTML = [
    m.hr_zones ? `<span class="muted small">${source[m.zones_source] || "Pulszonen"}</span>${zoneBar(m.hr_zones)}` : "",
    m.signal_zones ? `<span class="muted small">${signalLabel}</span>${zoneBar(m.signal_zones)}` : "",
    check ? `<p class="small ${check.fits ? "ok" : "warn"}">${escapeHtml(check.text)}</p>` : "",
    m.decoupling != null ? `<p class="muted small">Puls-Drift (Pa:HR) ${fmtNum(m.decoupling)} %${m.decoupling > 5 ? " – über 5 %: Ausdauer noch begrenzt, Wärme oder zu wenig getrunken" : ""}</p>` : "",
  ].join("");
  const fb = a.feedback || {};
  fform.elements.name.value = shown = a.feedback?.name || plan?.name || a.name;  // eigener Name vor dem des Plans
  fform.rpe.value = fb.rpe ?? "";
  fform.feel.value = fb.feel ?? "";
  fform.note.value = fb.note || "";
  feedbackDialog.showModal();
  // Runden gibt es bei Garmin und aus Dateien; intervals.icu und von Hand eingetragene Einheiten haben keine
  const recorded = ENDURANCE.includes(a.sport) && /^(garmin|file):/.test(a.id);
  showRoute($("#feedback-route"), recorded && a.id, sportVar(a.sport));
  if (recorded) showActivityLaps($("#feedback-laps"), a.id);
  else $("#feedback-laps").innerHTML = "";
}

async function saveFeedback() {
  const id = encodeURIComponent(activity.id), name = fform.elements.name.value.trim();
  const body = {
    rpe: fform.rpe.value === "" ? null : Number(fform.rpe.value),
    feel: fform.feel.value === "" ? null : Number(fform.feel.value),
    note: fform.note.value.trim(),
    name: name === shown ? null : name,  // unverändert: Namen von Garmin weiter übernehmen
  };
  await api(`/api/activities/${id}/feedback`, { method: "PUT", body });
  const link = $("#feedback-plan-select").value;
  await api(`/api/activities/${id}/plan`, { method: "PUT", body: { workout_id: link === "" ? null : Number(link) } });
  feedbackDialog.close();
  toast("Gespeichert");
  dataChanged();
}

async function deleteActivity() {
  if (!confirm(`„${activity.name}" aus der App löschen?\n\nGedacht für doppelt hochgeladene Einheiten. `
    + "Bei Garmin bleibt sie bestehen, wird aber nicht erneut importiert.")) return;
  await api(`/api/activities/${encodeURIComponent(activity.id)}`, { method: "DELETE" });
  feedbackDialog.close();
  toast("Aktivität gelöscht");
  dataChanged();
}

export function bindFeedback() {
  fillFeedbackOptions(document);
  fform.addEventListener("keydown", (e) => {  // Enter im Namen = speichern, nicht schließen
    if (e.key === "Enter" && e.target.name === "name") { e.preventDefault(); $("#btn-save-feedback").click(); }
  });
  $("#btn-save-feedback").onclick = withBusy($("#btn-save-feedback"), saveFeedback);
  $("#btn-delete-activity").onclick = withBusy($("#btn-delete-activity"), deleteActivity);
}
