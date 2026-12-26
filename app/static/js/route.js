// Strecke im Aktivitätsdialog: Linie aus GPS-Punkten (Norden oben, ohne Karte und ohne fremden Server) und Höhenprofil.
// Maus oder Finger auf einem der beiden zeigt dieselbe Stelle im anderen. Daten: GET /api/activities/{id}/route.
import { api } from "./core.js";
import { niceScale, plot, polyline } from "./charts.js";
import { fmtNum } from "./format.js";

const PAD = 18, FLAT = 20;  // Rand um die Linie; Höhenachse mindestens so viele Meter hoch, sonst wirkt Flaches bergig
let token = 0;

const km = (m) => `${fmtNum((m / 1000).toFixed(m < 1e5 ? 1 : 0))} km`;

export async function showRoute(box, activityId, color) {
  const mine = ++token;
  box.hidden = true;
  if (!activityId) return;
  const { points } = await api(`/api/activities/${encodeURIComponent(activityId)}/route`).catch(() => ({ points: [] }));
  if (mine !== token || points.length < 2) return;
  const high = points.filter((p) => p[2] != null);
  box.hidden = false;
  box.classList.toggle("flat", high.length < 2);
  box.innerHTML = `<h3>Strecke</h3><div class="route-line"></div><div class="plot"></div>`;
  const mark = drawLine(box.querySelector(".route-line"), points, color);
  const profile = high.length < 2 ? null : drawProfile(box.querySelector(".plot"), high, color, (i) => mark.at(i < 0 ? null : high[i]));
  mark.onPick((p) => {
    if (!profile) return mark.at(p);
    if (!p) return profile.hide();
    profile.show(high.reduce((best, q, i) => (Math.abs(q[3] - p[3]) < Math.abs(high[best][3] - p[3]) ? i : best), 0));
  });
}

// → { at(Punkt oder null): Markierung setzen, onPick(fn): Stelle unter dem Zeiger }
function drawLine(box, points, color) {
  const W = Math.max(240, box.clientWidth), lats = points.map((p) => p[0]), lons = points.map((p) => p[1]);
  const south = Math.min(...lats), north = Math.max(...lats), west = Math.min(...lons), east = Math.max(...lons);
  const squeeze = Math.cos(((south + north) / 2) * Math.PI / 180);  // Längengrade liegen nach Norden enger
  const wide = Math.max((east - west) * squeeze, 1e-6), tall = Math.max(north - south, 1e-6);
  const H = Math.round(Math.min(300, Math.max(190, (tall / wide) * (W - 2 * PAD) + 2 * PAD + 18)));
  const scale = Math.min((W - 2 * PAD) / wide, (H - 2 * PAD - 18) / tall);  // Pixel je Breitengrad; unten Platz für den Maßstab
  const x = (p) => W / 2 + (p[1] - (west + east) / 2) * squeeze * scale, y = (p) => (H - 18) / 2 - (p[0] - (south + north) / 2) * scale;
  const line = points.map((p) => `${x(p).toFixed(1)},${y(p).toFixed(1)}`).join(" ");
  const [first, last] = [points[0], points.at(-1)], loop = Math.hypot(x(first) - x(last), y(first) - y(last)) < 14;
  const perMeter = scale / 111320, ruler = niceScale(0, W / 6 / perMeter, 1).max, long = ruler * perMeter;
  const spot = (p, cls) => `<circle class="${cls}" cx="${x(p).toFixed(1)}" cy="${y(p).toFixed(1)}" r="5.5"/>`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Strecke als Linie, ${km(last[3])}" style="--line:${color}">
      <polyline class="under" points="${line}"/><polyline class="track" points="${line}"/>
      ${loop ? "" : spot(last, "finish")}${spot(first, "start")}
      <path class="ruler" d="M${PAD} ${H - 12}v5h${long.toFixed(1)}v-5"/><text class="tick" x="${(PAD + long + 6).toFixed(1)}" y="${H - 6}">${ruler < 1000 ? `${ruler} m` : `${fmtNum(ruler / 1000)} km`}</text>
      <circle class="here" r="6" hidden/>
    </svg>
    <p class="chart-legend"><span><i class="start"></i>${loop ? "Start und Ziel" : "Start"}</span>${loop ? "" : '<span><i class="finish"></i>Ziel</span>'}</p>`;
  const svg = box.querySelector("svg"), here = svg.querySelector(".here");
  return {
    at(p) {
      here.toggleAttribute("hidden", !p);
      if (p) { here.setAttribute("cx", x(p)); here.setAttribute("cy", y(p)); }
    },
    onPick(fn) {
      const pick = (e) => {
        const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * W, py = ((e.clientY - r.top) / r.height) * H;
        const far = (p) => Math.hypot(x(p) - px, y(p) - py);
        const near = points.reduce((best, p) => (far(p) < far(best) ? p : best));
        fn(far(near) < 40 ? near : null);
      };
      svg.addEventListener("pointermove", pick);
      svg.addEventListener("pointerdown", pick);
      svg.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && fn(null));
    },
  };
}

function drawProfile(box, points, color, onShow) {
  const heights = points.map((p) => p[2]), low = Math.min(...heights), total = points.at(-1)[3];
  const at = points.map((p) => [p[3], p[2]]);
  return plot(box, {
    height: 210, label: `Höhenprofil, ${Math.round(low)} bis ${Math.round(Math.max(...heights))} m`, x: [0, total],
    y: { ...niceScale(low, Math.max(...heights, low + FLAT), 3), format: (v) => `${fmtNum(v)} m` },
    xTicks: niceScale(0, total / 1000, 5).ticks.filter((v) => v * 1000 <= total).map((v) => [v * 1000, `${fmtNum(v)} km`]),
    content: (f) => `<polygon style="fill:color-mix(in srgb, ${color} 16%, transparent)" points="${[[at[0][0], null], ...at, [at.at(-1)[0], null]]
      .map(([m, v]) => `${f.sx(m).toFixed(1)},${(v == null ? f.bottom : f.sy(v)).toFixed(1)}`).join(" ")}"/>${polyline(at, f, "line", color)}`,
    hover: { xs: at.map(([m]) => m), dots: (i) => [[at[i][1], color]], onShow,
      tip: (i) => ({ title: km(at[i][0]), rows: [[`${Math.round(at[i][1])} m`, "Höhe", color]] }) },
  });
}
