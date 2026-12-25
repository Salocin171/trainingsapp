// Seiten (Kalender, Analyse) über die Adresse #kalender bzw. #analyse/<Reiter>: So funktionieren Zurück und Lesezeichen.
// Dazu das Menü „Mehr“ und die untere Leiste auf dem Handy, deren Knöpfe auf die im Kopf verweisen (data-click).
import { $ } from "./core.js";

const pages = {};  // Seite → Funktion, die beim Anzeigen läuft (bekommt den Teil hinter dem Schrägstrich)
export const onPage = (name, show) => (pages[name] = show);

function showPage() {
  const [wanted, part = ""] = location.hash.slice(1).split("/");
  const name = wanted in pages ? wanted : "kalender";
  const changed = document.body.dataset.page !== name;
  document.body.dataset.page = name;
  for (const key of Object.keys(pages)) $(`#page-${key}`).hidden = key !== name;
  document.querySelectorAll("[data-nav]").forEach((a) =>
    (a.dataset.nav === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  if (changed) scrollTo(0, 0);
  pages[name](part, changed);
}

export function initNav() {
  const menu = $("#more-menu");
  menu.addEventListener("click", (e) => e.target.closest("button") && menu.hidePopover());
  document.querySelectorAll("[data-click]").forEach((b) => (b.onclick = () => $(`#${b.dataset.click}`).click()));
  addEventListener("hashchange", showPage);
  showPage();
}
