// Kopf der App: die Saison als Bergkette. Vorn die Fitness (CTL), dahinter die Ermüdung (ATL) – bis heute aus den Einheiten,
// danach fortgeschrieben bis zum Wettkampf. Die Sonne steht auf dem heutigen Tag, Fahnen auf den Wettkämpfen, unten die
// Blöcke. Daten: /api/season. Dahinter der Himmel zur Tageszeit oder ein Foto (Einstellung „background“).
import { $, api, state, toast } from "./core.js";
import { crosshair } from "./charts.js";
import { escapeHtml, fmtDate } from "./format.js";

export const PHOTOS = { bergsee: "Bergsee", bergketten: "Bergketten", winterstrasse: "Winterstraße", kueste: "Küste", abendsonne: "Abendsonne" };
const FOOT = 48;    // so hoch ist der Fuß der Bergkette: Blöcke, dahinter verschwinden die Karten der Seite
const END = 0.965;  // der letzte Tag liegt etwas vor dem Rand, damit die Fahne Platz hat
let season = null;

const dayIndex = (iso) => Math.round((Date.parse(iso) - Date.parse(season.start)) / 864e5);

function sky() {
  const h = new Date().getHours();
  return h < 5 || h >= 21 ? "night" : h < 9 ? "dawn" : h < 17 ? "day" : "dusk";
}

export function applyBackground() {
  const body = document.body, photo = state.settings?.background;
  body.dataset.sky = sky();
  if (photo in PHOTOS) body.dataset.photo = photo;
  else delete body.dataset.photo;
}

function headline(st) {
  const days = st.days_to_goal, goal = st.goal_name || "zum Wettkampf";
  if (days === 0) return ["Heute ist Renntag", st.goal_name || ""];
  if (days != null) {
    return [days === 1 ? "Noch 1 Tag" : `Noch ${days} Tage`,
      `bis ${goal} am ${fmtDate(state.settings.goal_date, { day: "numeric", month: "long", year: "numeric" })}`];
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
  const box = $("#season-map"), head = $(".season-head");
  const W = box.clientWidth, H = box.clientHeight;
  if (!season || !W || !H) return;
  const real = season.points.length > 1;
  const pts = real ? season.points : PLACEHOLDER;
  const last = pts.length - 1, today = real ? dayIndex(season.today) : last;
  // Breit: links steht die Überschrift, die Saison beginnt über dem Kalender. Schmal: Überschrift darüber
  const beside = W > 900, x0 = beside ? head.offsetLeft + head.offsetWidth + 14 : 0;
  const top = beside ? 34 : head.offsetTop + head.offsetHeight + 34, x1 = W * END;
  const all = pts.flat(), max = Math.max(...all, 20), min = Math.min(...all) * 0.55;  // nicht ab 0, sonst werden aus Bergen Hügel
  const x = (i) => x0 + (i / last) * (x1 - x0);
  const y = (v) => H - FOOT - 10 - ((v - min) / (max - min)) * (H - FOOT - 10 - top);
  const line = (k, from, to) => pts.slice(from, to + 1).map((p, i) => `${x(from + i).toFixed(1)},${y(p[k]).toFixed(1)}`).join(" ");
  // Links läuft der Hang unter der Überschrift aus, rechts bis zum Rand
  const hill = (k, cls) => {
    const start = y(pts[0][k]), low = H - FOOT + 6, slope = beside ? `M0 ${low}C${x0 * 0.55} ${low} ${x0 * 0.7} ${start} ${x0} ${start}` : `M0 ${start}`;
    return `<path class="${cls}" d="${slope}L${line(k, 0, last)} ${W},${y(pts[last][k]).toFixed(1)} ${W},${H} 0,${H}z"/>`;
  };

  let out = hill(1, "far") + hill(0, "near");
  if (real) {
    out += `<polyline class="trail" points="${line(0, 0, today)}"/>`;
    if (today < last) out += `<polyline class="trail ahead" points="${line(0, today, last)}"/>`;
    const races = [...season.races].sort((a, b) => (a.date < b.date ? -1 : 1)).map((r) => ({ ...r, i: dayIndex(r.date) }));
    let free = x0;  // Namen nur, wo sie weder den vorigen Namen noch die nächste Fahne berühren
    races.forEach((r, k) => {
      const fx = x(r.i), fy = y(pts[r.i][0]), name = r.name.length > 24 ? `${r.name.slice(0, 23)}…` : r.name, w = name.length * 6.8 + 16;
      const left = fx + w > W - 8, from = left ? fx - w : fx, to = left ? fx : fx + w;  // am rechten Rand steht der Name links der Fahne
      const fits = from >= free && to < (races[k + 1] ? x(races[k + 1].i) : W);
      out += `<g class="race-mark${r.priority === "A" ? " main" : ""}"><path d="M${fx} ${fy}v-26l11 4.5l-11 4.5"/>`
        + (fits ? `<text x="${left ? fx - 6 : fx + 15}" y="${fy - 17}" text-anchor="${left ? "end" : "start"}">${escapeHtml(name)}</text>` : "") + "</g>";
      free = Math.max(free, fits ? to : 0, fx + 14);
    });
    out += `<circle class="glow" cx="${x(today)}" cy="${y(pts[today][0])}" r="46"/><circle class="sun" cx="${x(today)}" cy="${y(pts[today][0])}" r="7"/>`;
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
    <defs><radialGradient id="glow"><stop offset="0" stop-color="var(--sun)" stop-opacity=".8"/><stop offset=".35" stop-color="var(--sun)" stop-opacity=".28"/><stop offset="1" stop-color="var(--sun)" stop-opacity="0"/></radialGradient></defs>
    ${out}<g class="hover"></g></svg>${blocks}<div class="chart-tip" hidden></div>`;
  if (!real) return;
  crosshair(box, {
    width: W, height: H, count: pts.length, xAt: x, top: top - 20, bottom: H - FOOT,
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
