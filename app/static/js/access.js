// Geheime Zugänge der Online-Version, beide nur beim Erzeugen sichtbar: Schlüssel für Claude (Einstellungen → Claude)
// und Link fürs Kalender-Abo (Einstellungen → Uhr & Geräte).
import { $, api, toast, withBusy } from "./core.js";
import { fmtDate } from "./format.js";

// id: Anfang der Element-IDs; secret/show: was aus der Antwort geheim ist bzw. zusätzlich angezeigt wird
function bindSecret({ id, section, path, label, secret, show, replaceText, deleteText }) {
  let exists = false;
  const el = (name) => $(`#${id}-${name}`);

  function render(info) {
    exists = Boolean(info.created);
    el("state").textContent = exists
      ? `${label} vorhanden, erzeugt am ${fmtDate(info.created, { day: "2-digit", month: "2-digit", year: "numeric" })}.` : `Noch kein ${label}.`;
    el("new").hidden = !secret(info);
    el("value").textContent = secret(info) || "";
    el("create").textContent = exists ? `Neuen ${label} erzeugen` : `${label} erzeugen`;
    el("delete").hidden = !exists;
    show(info);
  }

  $("#settings").querySelector(`[data-section="${section}"]`).addEventListener("click", () => {
    if (document.body.classList.contains("platform-online")) api(path).then(render).catch((e) => toast(e.message));
  });
  el("create").onclick = withBusy(el("create"), async () => {
    if (!exists || confirm(replaceText)) render(await api(path, { method: "POST" }));
  });
  el("delete").onclick = withBusy(el("delete"), async () => {
    if (confirm(deleteText)) render(await api(path, { method: "DELETE" }));
  });
  el("copy").onclick = withBusy(el("copy"), async () => {
    await navigator.clipboard.writeText(el("value").textContent);
    toast(`${label} kopiert`);
  });
}

export function bindAccess() {
  bindSecret({
    id: "key", section: "claude", path: "/api/key", label: "Schlüssel",
    secret: (info) => info.key,
    show: (info) => { $("#key-url").textContent = info.url; },
    replaceText: "Der bisherige Schlüssel gilt dann nicht mehr, und du musst Claude neu verbinden. Fortfahren?",
    deleteText: "Schlüssel löschen und Claude trennen?",
  });
  bindSecret({
    id: "feed", section: "devices", path: "/api/calendar-link", label: "Link",
    secret: (info) => info.url,
    show: (info) => { $("#feed-open").href = (info.url || "").replace(/^https:/, "webcal:"); },
    replaceText: "Der bisherige Link gilt dann nicht mehr, und du musst den Kalender neu abonnieren. Fortfahren?",
    deleteText: "Link löschen? Abonnierte Kalender werden dann nicht mehr aktualisiert.",
  });
}
