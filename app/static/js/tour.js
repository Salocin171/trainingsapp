// Einführung nach einem Update: zeigt das Neue einmal an Ort und Stelle, Schritt für Schritt (dialog #tour).
// Neues vorstellen: Schritt mit dem Tag der Änderung unten anhängen. Gezeigt wird, was jünger ist als settings.tour_seen;
// neue Nutzer beginnen mit dem Tag ihrer Einrichtung (db.py) und sehen nur, was danach dazukommt.
import { $, api, state } from "./core.js";

const STEPS = [
  { since: "2026-12-25", page: "kalender", at: "#season", trim: 28, title: "Deine Saison auf einen Blick",  // unten ragen die Karten hinein
    text: "Vorn siehst du deine Fitness, dahinter die Ermüdung. Die Sonne steht auf heute, danach folgt die Prognose aus deinem Plan. Fährst du später mit Maus oder Finger darüber, siehst du die Werte jedes Tages." },
  { since: "2026-12-25", page: "kalender", at: "#form-card", title: "Fitness rechnet genauer",
    text: "Von Hand abgehakte Einheiten zählen jetzt genau einmal, und Wochen ohne Plan gehen mit den Stunden deiner Saisonplanung in die Prognose ein. Deine Werte können sich dadurch leicht geändert haben." },
  { since: "2026-12-25", page: "kalender", at: '[popovertarget="more-menu"]', title: "Alles Weitere steckt im Menü",
    text: "Aktivitäten, Plan importieren, Einstellungen und Hilfe findest du jetzt hier. Neu ist der Hintergrund: der Himmel zur Tageszeit oder eines von fünf Fotos." },
  { since: "2026-12-25", page: "analyse", at: "#an-tabs", title: "Die Analyse hat eine eigene Seite",
    text: "Hier oben wechselst du zwischen Umfang und Trainingstagen, deiner geschätzten Schwelle, Intensität, Bestwerten und Körperwerten." },
  { since: "2026-12-25", page: "analyse", at: "#an-chips", title: "Ein Filter für alle Bereiche",
    text: "Zeitraum, Auflösung und Sportarten gelten überall auf dieser Seite. Speicherst du deine Auswahl, ist sie beim nächsten Öffnen wieder da." },
  { since: "2026-12-25", page: "analyse", at: '#card-volume [data-act="share"]', title: "Dein Training als Bild",
    text: "Umfang und Trainingstage kannst du als Bild teilen: mit Himmel, Foto oder durchsichtig als Sticker. Auch ein eigenes Foto bleibt dabei auf deinem Gerät." },
];
const PAD = 8, GAP = 16, EDGE = 12;  // Rand um die gezeigte Stelle, Abstand der Karte davon und vom Fensterrand

const dialog = $("#tour"), spot = $(".tour-spot"), card = $(".tour-card"), next = $("#tour-next"), back = $("#tour-back");
let steps = [], index = 0;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));

// Läuft bei jedem Bild, solange die Einführung offen ist: Karten laden nach, zeichnen sich neu und verschieben die Stelle
function follow() {
  if (!dialog.open) return;
  const { at, trim = 0 } = steps[index];
  const el = [...document.querySelectorAll(at)].find((e) => e.getClientRects().length);  // das Menü gibt es z. B. zweimal
  el?.scrollIntoView({ block: el.offsetHeight > innerHeight / 3 ? "start" : "center" });  // hohe Stellen nach oben: Platz für die Karte
  const mid = { left: innerWidth / 2, right: innerWidth / 2, top: innerHeight / 3, bottom: innerHeight / 3 };
  const r = el?.getBoundingClientRect() || mid;  // Stelle nicht zu sehen (z. B. Seitenleiste zu): nur die Karte
  const x0 = clamp(r.left - PAD, 4, innerWidth), x1 = clamp(r.right + PAD, 0, innerWidth - 4);
  const y0 = clamp(r.top - PAD, 4, innerHeight), y1 = clamp(r.bottom + PAD - trim, 0, innerHeight - 4);
  spot.classList.toggle("none", !el);
  Object.assign(spot.style, { left: `${x0}px`, top: `${y0}px`, width: `${Math.max(0, x1 - x0)}px`, height: `${Math.max(0, y1 - y0)}px` });
  // Karte darunter, sonst darüber, daneben oder (Stelle füllt das Fenster) am unteren Rand
  const w = card.offsetWidth, h = card.offsetHeight, right = innerWidth - w - EDGE, low = innerHeight - h - EDGE;
  const middle = clamp((x0 + x1 - w) / 2, EDGE, right), beside = clamp(y0, EDGE, low);
  const [left, top] = y1 + GAP <= low ? [middle, y1 + GAP] : y0 - GAP - h >= EDGE ? [middle, y0 - GAP - h]
    : x1 + GAP <= right ? [x1 + GAP, beside] : x0 - GAP - w >= EDGE ? [x0 - GAP - w, beside] : [middle, Math.max(EDGE, low)];
  Object.assign(card.style, { left: `${left}px`, top: `${top}px` });
  requestAnimationFrame(follow);
}

// Fortschritt als kleine Bergkette: Die Sonne wandert von Schritt zu Schritt bis zum Gipfel
function drawWay() {
  const way = $("#tour-way"), last = steps.length - 1;
  const points = steps.map((_, i) => [6 + i * 16, i === last ? 7 : [21, 14, 18, 11, 15][i % 5]]);
  const line = (list) => list.map((p) => p.join()).join(" ");
  way.setAttribute("width", 12 + last * 16);
  way.setAttribute("aria-label", `Schritt ${index + 1} von ${steps.length}`);
  way.querySelector(".all").setAttribute("points", line(points));
  way.querySelector(".done").setAttribute("points", line(points.slice(0, index + 1)));
  way.querySelector("circle").style.transform = `translate(${points[index][0]}px, ${points[index][1]}px)`;
}

function show(i) {
  index = i;
  const { page, title, text } = steps[i];
  if (document.body.dataset.page !== page) location.replace(`#${page}`);  // ohne Eintrag im Verlauf
  $("#tour-title").textContent = title;
  $("#tour-text").textContent = text;
  if ((back.hidden = !i)) next.focus();  // sonst ginge der Fokus mit „Zurück“ verloren
  next.textContent = i < steps.length - 1 ? "Weiter" : "Fertig";
  drawWay();
}

// Endet mit dem Schließen, auch über ✕ oder Esc: Dann gilt alles als gesehen. all: noch einmal zeigen (Hilfe)
export async function showTour(all = false) {
  steps = STEPS.filter((s) => all || s.since > (state.settings.tour_seen || ""));
  if (!steps.length || $("dialog[open]")) return;
  const start = location.hash;
  dialog.showModal();
  show(0);
  follow();
  await new Promise((closed) => dialog.addEventListener("close", closed, { once: true }));
  if (location.hash !== start) location.replace(start || "#kalender");
  state.settings = await api("/api/settings", { method: "PUT", body: { tour_seen: STEPS.at(-1).since } });
}

export function bindTour() {
  next.onclick = () => (index < steps.length - 1 ? show(index + 1) : dialog.close());
  back.onclick = () => show(index - 1);
}
