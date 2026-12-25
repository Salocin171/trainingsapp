// Große Dialoge mit Bereichen (Einstellungen, Einrichtung): Bereich wechseln, und beim Schließen mit
// ungespeicherten Änderungen nachfragen („Änderungen verwerfen?“). Dazu das kleine Blatt für eine Auswahl oder Erklärung.
import { $ } from "./core.js";

// Auf dem Handy von unten, sonst in der Mitte. bind(Inhalt, schließen) verdrahtet die Bedienelemente darin.
export function openSheet(title, html, bind) {
  const dialog = $("#small-sheet"), body = $("#small-sheet-body");
  $("#small-sheet-title").textContent = title;
  body.innerHTML = html;
  bind?.(body, () => dialog.close());
  if (!dialog.open) dialog.showModal();
}

const discardDialog = $("#discard-dialog");

// → "save" | "discard" | "keep". `changed` = Namen der geänderten Bereiche (für den Text)
export function askDiscard(changed = []) {
  $("#discard-text").textContent = changed.length
    ? `Geändert, aber nicht gespeichert: ${changed.join(", ")}.`
    : "Du hast etwas geändert, aber noch nicht gespeichert.";
  discardDialog.returnValue = "";
  discardDialog.showModal();
  return new Promise((resolve) => {
    discardDialog.addEventListener("close", () => resolve(discardDialog.returnValue || "keep"), { once: true });
  });
}

// Schließen über ✕, „Abbrechen“ (Knöpfe mit data-close) und Esc abfangen.
// changes() → Namen geänderter Bereiche (leer = nichts geändert); save() speichert und schließt mit close().
// → { request: Schließen mit Rückfrage, close: sofort schließen (nach dem Speichern) }
export function guardClose(dialog, { changes, save }) {
  let permitted = false;
  const close = () => { permitted = true; dialog.close(); };
  const request = async () => {
    const changed = changes();
    if (!changed.length) return close();
    const answer = await askDiscard(changed);
    if (answer === "discard") close();
    else if (answer === "save") await save();
  };
  dialog.querySelectorAll("[data-close]").forEach((b) => (b.onclick = request));
  // Esc schon an der Taste abfangen: das cancel-Ereignis lässt sich in Chrome nicht immer verhindern
  dialog.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); request(); }
  });
  dialog.addEventListener("cancel", (e) => e.preventDefault());
  // Sicherheitsnetz: hat der Browser trotzdem geschlossen, obwohl noch etwas ungespeichert ist → wieder öffnen und fragen
  dialog.addEventListener("close", () => {
    const ok = permitted;
    permitted = false;
    if (!ok && changes().length) {
      dialog.showModal();
      request();
    }
  });
  return { request, close };
}

// Bereich `name` zeigen; Navigation: Knöpfe mit data-section bzw. Listeneinträge mit data-step
export function showPanel(dialog, name) {
  dialog.querySelectorAll("[data-panel]").forEach((p) => (p.hidden = p.dataset.panel !== name));
  dialog.querySelectorAll("[data-section]").forEach((b) => {
    if (b.dataset.section === name) {
      b.setAttribute("aria-current", "page");
      // schmale Fenster: Bereiche stehen nebeneinander und scrollen – den aktiven sichtbar machen
      if (dialog.open) b.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    else b.removeAttribute("aria-current");
  });
  const panels = dialog.querySelector(".sheet-panels");
  if (panels) panels.scrollTop = 0;
}
