// Aktivitäten in die App holen: von Garmin / intervals.icu laden, FIT-/GPX-/TCX-Dateien hochladen, von Hand eintragen.
import { $, api, dataChanged, state, toast, withBusy } from "./core.js";
import { escapeHtml, fmtMin, todayIso } from "./format.js";
import { FEEL_LABEL, MAIN_SPORT_SPORTS, RPE_LABEL, SPORT_LABEL } from "./labels.js";

const dialog = $("#activities-dialog");
const aform = $("#activities-form");
const SOURCES = { garmin: "Garmin", intervals: "intervals.icu" };

// Aktivitäten von allen verbundenen Quellen holen → {sources, total}
export async function importActivities(days) {
  const st = await api("/api/status");
  const sources = Object.keys(SOURCES).filter((s) => st[s]);
  let total = 0;
  for (const s of sources) total += (await api(`/api/import/${s}?days=${days}`, { method: "POST" })).imported;
  return { sources, total };
}

function showTab(name) {
  aform.querySelectorAll("[data-apanel]").forEach((p) => (p.hidden = p.dataset.apanel !== name));
  aform.querySelectorAll("[data-atab]").forEach((b) => b.classList.toggle("active", b.dataset.atab === name));
}

export function openActivities() {
  const connected = Object.entries(SOURCES).filter(([k]) => state.connected?.[k]).map(([, l]) => l);
  $("#sync-sources").textContent = connected.length
    ? `Holt deine Einheiten von ${connected.join(" und ")}. Schon vorhandene werden aktualisiert, nichts doppelt angelegt.`
    : "Noch keine Uhr verbunden. Garmin oder intervals.icu (für Polar, Suunto, Coros, Wahoo …) richtest du unter "
      + "Einstellungen → Uhr & Geräte ein – oder du lädst Dateien hoch bzw. trägst Einheiten von Hand ein.";
  $("#sync-run").hidden = !connected.length;
  $("#file-results").innerHTML = "";
  resetManual();
  const platform = state.settings.watch_platform;
  showTab(connected.length ? "sync" : platform === "none" ? "manual" : "file");
  dialog.showModal();
}

// --- Dateien

async function upload(files) {
  const sport = $("#file-sport").value;
  const list = $("#file-results");
  let ok = 0;
  for (const file of files) {
    const li = document.createElement("li");
    li.textContent = `${file.name} …`;
    list.prepend(li);
    try {
      const res = await fetch(`/api/activities/file?name=${encodeURIComponent(file.name)}${sport ? `&sport=${sport}` : ""}`,
        { method: "POST", body: file });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || res.statusText);
      const km = data.distance ? ` · ${(data.distance / 1000).toFixed(1).replace(".", ",")} km` : "";
      li.innerHTML = `<b>✓</b> ${escapeHtml(SPORT_LABEL[data.sport] || data.sport)} am ${data.date.split("-").reverse().join(".")}
        · ${fmtMin(data.duration)}${km} · ${Math.round(data.tss)} TSS`;
      li.className = "ok";
      ok++;
    } catch (e) {
      li.textContent = e.message;
      li.className = "error";
    }
  }
  if (ok) {
    toast(`${ok} Aktivität${ok === 1 ? "" : "en"} hochgeladen`);
    dataChanged();
  }
}

// --- Von Hand

const field = (name) => aform.elements[`m_${name}`];

function resetManual() {
  field("date").value = todayIso();
  field("date").max = todayIso();
  const main = MAIN_SPORT_SPORTS[state.settings.main_sport] || ["run"];
  field("sport").value = state.settings.main_sport === "triathlon" ? "run" : main[0];
  for (const name of ["time", "minutes", "km", "avg_hr", "name", "note"]) field(name).value = "";
  field("rpe").value = "";
  field("feel").value = "";
}

async function saveManual() {
  const num = (name) => (field(name).value === "" ? null : Number(field(name).value));
  if (!(num("minutes") > 0)) return toast("Bitte die Dauer in Minuten eintragen.");
  const body = {
    date: field("date").value, sport: field("sport").value, minutes: num("minutes"), time: field("time").value,
    km: num("km"), avg_hr: num("avg_hr"), rpe: num("rpe"), feel: num("feel"),
    name: field("name").value.trim(), note: field("note").value.trim(),
  };
  const a = await api("/api/activities/manual", { method: "POST", body });
  toast(`Eingetragen: ${a.name}, ${fmtMin(a.duration)}, ${Math.round(a.tss)} TSS`);
  resetManual();
  dataChanged();
}

export function bindActivities() {
  const sports = Object.entries(SPORT_LABEL).map(([k, l]) => `<option value="${k}">${escapeHtml(l)}</option>`).join("");
  field("sport").innerHTML = sports;
  $("#file-sport").innerHTML += sports;
  field("rpe").innerHTML = `<option value="">–</option>` + RPE_LABEL.map((l, i) => `<option value="${i}">${i} – ${l}</option>`).join("");
  field("feel").innerHTML = `<option value="">–</option>` + Object.entries(FEEL_LABEL).map(([k, l]) => `<option value="${k}">${l}</option>`).join("");

  $("#btn-import").onclick = openActivities;
  $("#activities-tabs").onclick = (e) => {
    const b = e.target.closest("[data-atab]");
    if (b) showTab(b.dataset.atab);
  };
  $("#btn-sync-now").onclick = withBusy($("#btn-sync-now"), async () => {
    const days = Number($("#sync-days").value);
    const { sources, total } = await importActivities(days);
    if (!sources.length) return toast("Keine Quelle verbunden – siehe Einstellungen → Uhr & Geräte.", 6000);
    toast(`${total} Aktivitäten geladen`);
    dataChanged();
  });
  $("#activity-files").onchange = withBusy($("#activity-files"), async () => {
    await upload([...$("#activity-files").files]);
    $("#activity-files").value = "";
  });
  const zone = $("#dropzone");
  zone.ondragover = (e) => { e.preventDefault(); zone.classList.add("over"); };
  zone.ondragleave = () => zone.classList.remove("over");
  zone.ondrop = (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    upload([...e.dataTransfer.files]).catch((err) => toast(err.message, 8000));
  };
  $("#btn-manual-save").onclick = withBusy($("#btn-manual-save"), saveManual);
  aform.addEventListener("keydown", (e) => {  // Enter im Formular = eintragen, nicht Dialog schließen
    if (e.key === "Enter" && e.target.name?.startsWith("m_")) { e.preventDefault(); $("#btn-manual-save").click(); }
  });
}
