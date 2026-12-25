// Einmaliger Hinweis nach einem Update: was sich an den Zonen geändert hat (mit den eigenen Werten) und welche Schwellen
// vermutlich noch Standardwerte sind. Daten: GET /api/notice, gelesen: POST /api/notice/seen.
import { $, api, dataChanged, state } from "./core.js";
import { escapeHtml } from "./format.js";

export async function showNotice(openSettings) {
  const notice = await api("/api/notice");
  if (!notice) return;
  const box = $("#notice-dialog");
  $("#notice-items").innerHTML = notice.items.map((t) => `<li>${escapeHtml(t)}</li>`).join("");
  const presumed = notice.presumed || [];
  $("#notice-presumed").hidden = $("#btn-notice-confirm").hidden = $("#btn-notice-settings").hidden = !presumed.length;
  $("#notice-values").textContent = presumed.map((p) => `${p.label} ${p.value}`).join(", ");
  box.returnValue = "";
  box.showModal();
  await new Promise((closed) => box.addEventListener("close", closed, { once: true }));
  if (!box.returnValue) return;  // Escape: beim nächsten Öffnen wieder zeigen
  const confirm = box.returnValue === "confirm" ? presumed.map((p) => p.key) : [];
  state.settings = await api("/api/notice/seen", { method: "POST", body: { confirm } });
  if (box.returnValue === "settings") openSettings("body");
  dataChanged();
}
