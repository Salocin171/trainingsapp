// Kopf der App: die Saison als Bergkette. Vorn die Fitness (CTL), dahinter die Ermüdung (ATL) – bis heute aus den Einheiten,
// danach fortgeschrieben bis zum Wettkampf. Die Sonne steht auf dem heutigen Tag, Fahnen auf den Wettkämpfen, unten die
// Blöcke. Daten: /api/season. Dahinter der Himmel zur Tageszeit oder ein Foto (Einstellung „background“).
import { $, api, state, toast } from "./core.js";
import { crosshair } from "./charts.js";
import { escapeHtml, fmtDate } from "./format.js";

const PHOTOS = { bergsee: "Bergsee", bergketten: "Bergketten", winterstrasse: "Winterstraße", kueste: "Küste", abendsonne: "Abendsonne" };
const FOOT = 48;    // so hoch ist der Fuß der Bergkette: Blöcke, dahinter verschwinden die Karten der Seite
const END = 0.965;  // der letzte Tag liegt etwas vor dem Rand, damit die Fahne Platz hat
let season = null;

const dayIndex = (iso) => Math.round((Date.parse(iso) - Date.parse(season.start)) / 864e5);

function sky() {
  const h = new Date().getHours();
  return h < 5 || h >= 21 ? "night" : h < 9 ? "dawn" : h < 17 ? "day" : "dusk";
}

export function applyBackground() {
  const header = $("header"), photo = state.settings?.background;
  header.dataset.sky = sky();
  if (photo in PHOTOS) header.dataset.photo = photo;
  else delete header.dataset.photo;
}

function headline(st) {
  const days = st.days_to_goal, goal = st.goal_name || "zum Wettkampf";
  if (days != null) {
    const when = fmtDate(state.settings.goal_date, { day: "numeric", month: "long", year: "numeric" });
    if (days === 0) return ["Heute ist Renntag", goal];
    return [days === 1 ? "Noch 1 Tag" : `Noch ${days} Tage`, `${st.goal_name ? `bis ${goal}` : `bis ${goal}`} am ${when}`];
  }
  const past = season.points.slice(0, dayIndex(season.today) + 1);
  if (!past.length) return ["Hier entsteht deine Saison", "Mit den ersten Einheiten wächst deine Fitness als Bergkette."];
  const now = Math.round(st.ctl), before = Math.round(past.at(-29)?.[0] ?? past[0][0]), diff = now - before;
  return [`Fitness ${now}`, diff ? `${Math.abs(diff)} ${diff > 0 ? "mehr" : "weniger"} als vor vier Wochen` : "wie vor vier Wochen"];
}

export function renderSeason(data, status) {
  season = data;
  applyBackground();
  [$("#season-title").textContent, $("#season-sub").textContent] = headline(status);
  draw();
}

// Ohne Einheiten: zwei ruhige Hügelketten statt einer leeren Fläche
const PLACEHOLDER = Array.from({ length: 80 }, (_, i) => [34 + 9 * Math.sin(i / 11) + 5 * Math.sin(i / 4.3), 40 + 13 * Math.sin(i / 7 + 2) + 6 * Math.sin(i / 2.9)]);

function draw() {
  const box = $("#season-map");
  const W = box.clientWidth, H = box.clientHeight;
  if (!season || !W || !H) return;
  const real = season.points.length > 1;
  const pts = real ? season.points : PLACEHOLDER;
  const last = pts.length - 1, today = real ? dayIndex(season.today) : last;
  const top = 20, max = Math.max(...pts.flat(), 20);
  const x = (i) => (i / last) * W * (real ? END : 1);
  const y = (v) => H - FOOT - (v / max) * (H - FOOT - top);
  const line = (k, from, to) => pts.slice(from, to + 1).map((p, i) => `${x(from + i).toFixed(1)},${y(p[k]).toFixed(1)}`).join(" ");
  const hill = (k, from, to, cls) => `<polygon class="${cls}" points="${x(from).toFixed(1)},${H} ${line(k, from, to)} ${to === last ? `${W},${y(pts[last][k])} ${W}` : x(to).toFixed(1)},${H}"/>`;

  let out = hill(1, 0, last, "hill far") + hill(0, 0, last, "hill near");
  if (real) {
    out += `<polyline class="trail" points="${line(0, 0, today)}"/>`;
    if (today < last) out += `<polyline class="trail ahead" points="${line(0, today, last)}"/>`;
    let free = W * 0.36;  // links steht die Überschrift; Namen nur, wo noch Platz ist
    for (const r of [...season.races].sort((a, b) => (a.date < b.date ? -1 : 1))) {
      const i = dayIndex(r.date), fx = x(i), fy = y(pts[i][0]), main = r.priority === "A";
      const name = r.name.length > 24 ? `${r.name.slice(0, 23)}…` : r.name, w = name.length * 6.4 + 12;
      const left = fx + w > W - 8;  // am rechten Rand steht der Name links der Fahne
      const from = left ? fx - w : fx + 14;
      out += `<g class="race-mark${main ? " main" : ""}"><path d="M${fx} ${fy}v-26l11 4.5l-11 4.5"/>`
        + (from > free ? `<text x="${left ? fx - 6 : fx + 15}" y="${fy - 17}" text-anchor="${left ? "end" : "start"}">${escapeHtml(name)}</text>` : "") + "</g>";
      if (from > free) free = from + w;
    }
    out += `<circle class="glow" cx="${x(today)}" cy="${y(pts[today][0])}" r="34"/><circle class="sun" cx="${x(today)}" cy="${y(pts[today][0])}" r="6.5"/>`;
  }
  const blocks = real ? season.blocks.map((b) => {
    const from = x(dayIndex(b.start)), to = x(Math.min(last, dayIndex(b.end) + 1));
    const now = b.start <= season.today && season.today <= b.end;
    return `<span class="season-block${now ? " now" : ""}" style="left:${from}px;width:${to - from}px"
      title="${escapeHtml(b.name)}: ${fmtDate(b.start)} – ${fmtDate(b.end)}"><b>${escapeHtml(b.name)}</b></span>`;
  }).join("") : "";
  const now = real ? Math.round(pts[today][0]) : 0;
  box.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" ${real
    ? `role="img" aria-label="Fitness heute ${now}, am ${fmtDate(season.end)} voraussichtlich ${Math.round(pts[last][0])}"` : 'aria-hidden="true"'}>
    <defs><radialGradient id="glow"><stop offset="0" stop-color="var(--sun)" stop-opacity=".75"/><stop offset="1" stop-color="var(--sun)" stop-opacity="0"/></radialGradient></defs>
    ${out}<g class="hover"></g></svg>${blocks}<div class="chart-tip" hidden></div>`;
  if (!real) return;
  crosshair(box, {
    width: W, height: H, count: pts.length, xAt: x, top: 0, bottom: H - FOOT,
    dots: (i) => [[y(pts[i][0]), "var(--sun)"], [y(pts[i][1]), "#fff"]],
    tip: (i) => {
      const iso = new Date(Date.parse(season.start) + i * 864e5).toISOString().slice(0, 10);
      const race = season.races.find((r) => r.date === iso);
      return {
        title: fmtDate(iso, { weekday: "short", day: "numeric", month: "long", year: "numeric" }),
        rows: [[Math.round(pts[i][0]), "Fitness", "var(--sun)"], [Math.round(pts[i][1]), "Ermüdung", "var(--muted)"]],
        note: race?.name || (iso > season.planned_until ? "geschätzt aus der Saisonplanung" : iso > season.today ? "mit den geplanten Workouts" : ""),
      };
    },
  });
}

export function bindSeason() {
  new ResizeObserver(draw).observe($("#season-map"));
  const dialog = $("#background-dialog"), choices = $("#background-choices");
  $("#btn-background").onclick = () => {
    const now = state.settings.background || "";
    choices.innerHTML = [["", "Himmel zur Tageszeit"], ...Object.entries(PHOTOS)].map(([key, label]) =>
      `<label><input type="radio" name="background" value="${key}" ${key === now ? "checked" : ""}>
        <span class="thumb" ${key ? `style="background-image:url(/static/bg/${key}.webp)"` : ""}></span>${label}</label>`).join("");
    dialog.showModal();
  };
  choices.onchange = async (e) => {
    state.settings.background = e.target.value;
    applyBackground();
    try { state.settings = await api("/api/settings", { method: "PUT", body: { background: e.target.value } }); } catch (err) { toast(err.message); }
  };
}
