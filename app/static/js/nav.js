// Seiten (Kalender, Analyse) über die Adresse #kalender bzw. #analyse/<Reiter>: So funktionieren Zurück und Lesezeichen.
// Dazu das Menü „Mehr“ und Knöpfe, die auf einen anderen verweisen (data-click): untere Leiste auf dem Handy, leere Seiten.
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
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-click]"); if (b) $(`#${b.dataset.click}`).click(); });
  addEventListener("hashchange", showPage);
  showPage();
}
