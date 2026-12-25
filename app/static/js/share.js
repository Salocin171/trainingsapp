// Bild zum Teilen (1080 × 1920): Trainingstage eines Jahres oder Umfang des Zeitraums, über dem Himmel mit der eigenen Fitness
// als Bergkette, einem Foto oder durchsichtig. Alles entsteht im Browser – auch ein eigenes Foto bleibt auf dem Gerät.
import { $, state, toast } from "./core.js";
import { fmtHours, fmtNum, fmtSpan } from "./format.js";
import { icon } from "./icons.js";
import { HEAT, SPORT_LABEL } from "./labels.js";
import { PHOTOS } from "./season.js";

const W = 1080, H = 1920, GAP = 54, WIDE = 880;
const dialog = $("#share-dialog"), canvas = $("#share-canvas"), c = canvas.getContext("2d");
// Mittlere Helligkeit, damit sie auf hellem und dunklem Grund zu sehen sind (Werte des dunklen Modus aus styles.css)
const COLOR = { swim: "#16a7a5", ride: "#5b86ee", run: "#ef6c2e", row: "#d94b9e", strength: "#9a78e6", mobility: "#73a52a", other: "#8b9bb0" };
const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
const whole = (v) => Math.round(v).toLocaleString("de-DE");

const look = { light: true, motif: true, sports: true, background: null, x: 0, y: 0, scale: 1, off: new Set(["pause", "tss"]) };
const images = {};  // geladene Bilder: Fotos, Logo, „eigenes“
let kind, data, metric;

const ink = (alpha = 1) => `rgb(${look.light ? "255 255 255" : "16 36 62"} / ${alpha})`;
const single = (alpha) => `rgb(${look.light ? "169 205 245" : "18 63 115"} / ${alpha})`;  // ein Ton: nach Dauer, Säulen ohne Sportarten
const heat = (i) => single([0.38, 0.58, 0.8, 1][i]);

function write(text, x, y, size, { weight = 500, color = ink(), align = "center", narrow = false } = {}) {
  c.font = `${narrow ? "condensed " : ""}${weight} ${size}px Archivo, sans-serif`;
  c.textAlign = align;
  c.fillStyle = color;
  c.fillText(text, x, y);
}
const width = (text, size, weight = 500, narrow = false) => {
  c.font = `${narrow ? "condensed " : ""}${weight} ${size}px Archivo, sans-serif`;
  return c.measureText(text).width;
};
function box(x, y, w, h, radius, color) {
  c.fillStyle = color;
  c.beginPath();
  c.roundRect(x, y, w, h, Math.min(radius, h / 2, w / 2));
  c.fill();
}

// --- Inhalt: Überschrift, Zahlen und Motiv je Art

const KINDS = {
  tage: {
    title: "Dein Jahr als Bild", motif: ["calendar", "Kalender"], draw: calendar, file: () => data.consistency.year,
    head: () => [String(data.consistency.year), whole(data.consistency.of_year.active), "Tage"],
    legend: () => (look.sports ? sportLegend(Object.values(data.consistency.days)) : HEAT.map(([, label], i) => [heat(i), label])),
    stats: () => {
      const { sessions, seconds, of_year: y } = data.consistency;
      return { sessions: ["sports", whole(sessions), "", "Einheiten"], week: ["columns", fmtNum(y.per_week), "", "Tage pro Woche"],
        streak: ["flame", y.longest_streak, y.longest_streak === 1 ? "Woche" : "Wochen", "Serie"],
        pause: ["moon", y.longest_pause, y.longest_pause === 1 ? "Tag" : "Tage", "Längste Pause"], hours: ["clock", whole(seconds / 3600), "Std.", "Trainingszeit"] };
    },
  },
  umfang: {
    title: "Dein Training als Bild", motif: ["analysis", "Säulen"], draw: columns, file: () => `${data.window.start}-bis-${data.window.end}`,
    head: () => {
      const { total } = data.duration;
      return [fmtSpan(data.window.start, data.window.end), ...{ seconds: [whole(total.seconds / 3600), "Stunden"], meters: [whole(total.meters / 1000), "Kilometer"], tss: [whole(total.tss), "TSS"] }[metric]];
    },
    legend: () => (look.sports ? sportLegend(data.duration.buckets.map((b) => Object.fromEntries(Object.entries(b.sports).filter(([, v]) => v[metric])))) : []),
    stats: () => {
      const { total, units } = data.duration, per = { day: "Ø pro Tag", week: "Ø pro Woche", month: "Ø pro Monat", quarter: "Ø pro Quartal" }[data.window.unit];
      const all = { sessions: ["sports", whole(total.count), "", "Einheiten"], hours: ["clock", whole(total.seconds / 3600), "Std.", "Trainingszeit"],
        distance: ["distance", whole(total.meters / 1000), "km", "Strecke"], per: ["columns", fmtNum(Math.round(total.seconds / 360 / Math.max(units, 1)) / 10), "Std.", per],
        tss: ["target", whole(total.tss), "", "TSS"] };
      delete all[{ seconds: "hours", meters: "distance", tss: "tss" }[metric]];  // steht schon groß darüber
      return all;
    },
  },
};
const sportLegend = (list) => Object.keys(SPORT_LABEL).filter((s) => list.some((day) => day[s])).map((s) => [COLOR[s], SPORT_LABEL[s]]);

// Jede Zeile des Bildes: {h: Höhe, draw()} – gezeichnet um x = 0, von y = 0 nach unten
function rows() {
  const k = KINDS[kind], [period, value, unit] = k.head();
  const list = [{ h: 262, draw: () => {
    write(period, 0, 40, 46, { weight: 600, color: ink(0.85) });
    const a = width(value, 236, 780, true), b = width(unit, 68, 560), left = -(a + 22 + b) / 2;
    write(value, left, 250, 236, { weight: 780, narrow: true, align: "left" });
    write(unit, left + a + 22, 250, 68, { weight: 560, align: "left" });
  } }];
  if (!images[look.background] && look.background !== "ohne") list.push({ h: 90, draw: () => {} });  // Platz für die Bergkette
  if (look.motif) {
    list.push(k.draw());
    const lines = [[]];
    for (const [color, label] of k.legend()) {
      const entry = { color, label, w: 34 + width(label, 29) };
      if (lines.at(-1).length && lines.at(-1).reduce((sum, e) => sum + e.w + 34, entry.w) > 900) lines.push([]);
      lines.at(-1).push(entry);
    }
    if (lines[0].length) list.push({ h: lines.length * 44 - 14, draw: () => lines.forEach((line, i) => {
      let x = -line.reduce((sum, e) => sum + e.w + 34, -34) / 2;
      for (const e of line) {
        box(x, i * 44, 24, 24, 6, e.color);
        write(e.label, x + 34, i * 44 + 22, 29, { align: "left", color: ink(0.9) });
        x += e.w + 34;
      }
    }) });
  }
  const stats = Object.entries(k.stats()).filter(([key]) => !look.off.has(key)).map(([, s]) => s);
  if (stats.length) list.push({ h: 118, draw: () => {
    const cells = stats.map(([, v, u, label]) => {
      const a = width(String(v), 80, 740, true), b = u ? width(u, 30) + 10 : 0;
      return { v: String(v), u, label, a, inner: a + b, w: Math.max(a + b, width(label, 28)) };
    });
    const sum = cells.reduce((s, x) => s + x.w, 0), between = cells.length - 1;
    const shrink = Math.min(1, WIDE / (sum + 40 * between)), gap = between ? Math.min(72, (WIDE / shrink - sum) / between) : 0;
    let x = -(sum + gap * between) / 2;
    c.save();
    c.scale(shrink, shrink);
    for (const { v, u, label, a, inner, w } of cells) {
      const mid = x + w / 2;
      write(v, mid - inner / 2, 66, 80, { weight: 740, narrow: true, align: "left" });
      if (u) write(u, mid - inner / 2 + a + 10, 66, 30, { align: "left", color: ink(0.9) });
      write(label, mid, 112, 28, { color: ink(0.8) });
      x += w + gap;
    }
    c.restore();
  } });
  list.push({ h: 62, draw: () => {
    const w = width("Trainingsapp", 34, 680), left = -(62 + 16 + w) / 2;
    box(left, 0, 62, 62, 16, "#fff");
    if (images.logo) c.drawImage(images.logo, left + 3, 3, 56, 56);
    write("Trainingsapp", left + 78, 43, 34, { weight: 680, align: "left" });
  } });
  return list;
}

// Zwölf kleine Monate, Montag links
function calendar() {
  const { year, days } = data.consistency, today = data.fitness.today, P = 37, cell = 32, across = 312, down = 290;
  return { h: 4 * down - 30, draw: () => MONTHS.forEach((name, m) => {
    const x0 = -(2 * across + 7 * P - 5) / 2 + (m % 3) * across, y0 = Math.floor(m / 3) * down;
    write(name, x0, y0 + 24, 29, { weight: 600, align: "left", color: ink(0.85) });
    const offset = (new Date(year, m, 1).getDay() + 6) % 7;
    for (let d = 1; d <= new Date(year, m + 1, 0).getDate(); d++) {
      const iso = `${year}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`, day = days[iso];
      const x = x0 + ((offset + d - 1) % 7) * P, y = y0 + 38 + Math.floor((offset + d - 1) / 7) * P;
      if (!day) box(x, y, cell, cell, 8, ink(iso > today ? 0.08 : 0.2));
      else if (!look.sports) box(x, y, cell, cell, 8, heat(HEAT.findIndex(([max]) => Object.values(day).reduce((a, b) => a + b, 0) <= max)));
      else {
        const parts = Object.entries(day).sort(([, a], [, b]) => b - a).slice(0, 3);
        c.save();
        c.beginPath();
        c.roundRect(x, y, cell, cell, 8);
        c.clip();
        parts.forEach(([s], i) => { c.fillStyle = COLOR[s]; c.fillRect(x, y + (cell * i) / parts.length, cell, cell / parts.length + 1); });
        c.restore();
      }
    }
  }) };
}

// Säulen je Tag, Woche, Monat oder Quartal
function columns() {
  const list = data.duration.buckets, height = 560, pitch = WIDE / list.length, w = Math.min(96, pitch * 0.8);
  const max = Math.max(...list.map((b) => b.total[metric])) || 1, best = list.findIndex((b) => b.total[metric] === max);
  const value = { seconds: () => fmtHours(max / 3600), meters: () => `${whole(max / 1000)} km`, tss: () => `${whole(max)} TSS` }[metric]();
  return { h: height + 100, draw: () => {
    let free = -Infinity;
    list.forEach((b, i) => {
      const mid = -WIDE / 2 + (i + 0.5) * pitch;
      let y = 50 + height;
      box(mid - w / 2, y + 4, w, 4, 2, ink(0.3));
      for (const s of look.sports ? Object.keys(SPORT_LABEL) : ["total"]) {
        const h = ((s === "total" ? b.total : b.sports[s] || {})[metric] || 0) / max * height;
        if (h > 0) box(mid - w / 2, y - h, w, Math.max(2, h - (look.sports ? 3 : 0)), 7, look.sports ? COLOR[s] : single(1));
        y -= h;
      }
      const label = width(b.label, 26);
      if (mid - label / 2 > free) {
        write(b.label, mid, height + 96, 26, { color: ink(0.8) });
        free = mid + label / 2 + 22;
      }
    });
    if (best < 0) return;  // nichts trainiert
    const edge = WIDE / 2 - width(value, 32, 660) / 2;  // Höchstwert über seiner Säule
    write(value, Math.min(edge, Math.max(-edge, -WIDE / 2 + (best + 0.5) * pitch)), 32, 32, { weight: 660 });
  } };
}

// --- Hintergrund

function backdrop(horizon) {
  const photo = images[look.background];
  if (look.background === "ohne") return;
  if (!photo) return sky(horizon);
  const s = Math.max(W / photo.width, H / photo.height);
  c.drawImage(photo, (W - photo.width * s) / 2, (H - photo.height * s) / 2, photo.width * s, photo.height * s);
  c.globalCompositeOperation = look.light ? "multiply" : "screen";  // abdunkeln bzw. aufhellen, damit die Schrift lesbar bleibt
  c.fillStyle = look.light ? "#7a7f98" : "#a9a9a9";
  c.fillRect(0, 0, W, H);
  c.globalCompositeOperation = "source-over";
}

// Himmel und Berge wie im Kopf der App: vorn die Fitness, dahinter die Ermüdung im Zeitraum des Bildes. Die Überschrift
// steht im Himmel, alles darunter auf dem Berg (horizon = Fuß der Berge).
function sky(horizon) {
  const g = c.createLinearGradient(0, look.light ? 0 : -1.5 * horizon, 0, 1.5 * horizon), { year } = data.consistency, { start, end } = data.window, { series, today } = data.fitness;
  for (const [, color, at] of getComputedStyle(document.body).getPropertyValue("--sky").matchAll(/(#\w{6}) (\d+)%/g)) g.addColorStop(at / 100, color);
  c.fillStyle = g;
  c.fillRect(0, 0, W, H);
  if (!look.light) box(0, 0, W, H, 0, "rgb(255 255 255 / .6)");
  const all = series.filter((p) => p.date <= today && (kind === "tage" ? p.date.startsWith(String(year)) : p.date >= start && p.date <= end));
  const some = all.filter((_, i) => (all.length - 1 - i) % Math.ceil(all.length / 60) === 0);  // sonst sehen Berge wie Rauschen aus
  const pts = some.length > 1 ? some : [{ ctl: 0, atl: 0 }, { ctl: 0, atl: 0 }];  // noch keine Fitness: flaches Land
  const min = Math.min(...pts.map((p) => p.ctl)) * 0.85, max = Math.max(...pts.flatMap((p) => [p.ctl, p.atl]), min + 10);
  const line = (key) => pts.map((p, i) => [(i / (pts.length - 1)) * W * 0.96, horizon - ((p[key] - min) / (max - min)) * 170]);
  const trace = (points) => { c.beginPath(); points.forEach(([x, y]) => c.lineTo(x, y)); };
  for (const [key, alpha] of [["atl", 0.45], ["ctl", 0.94]]) {
    c.fillStyle = `rgb(${look.light ? "11 28 50" : "250 252 255"} / ${alpha})`;
    const points = line(key);
    trace([...points, [W, points.at(-1)[1]], [W, H], [0, H]]);
    c.fill();
  }
  const ridge = line("ctl"), [x, y] = ridge.at(-1);
  trace(ridge);
  Object.assign(c, { strokeStyle: "#ffc53d", lineWidth: 5, lineJoin: "round" });
  c.stroke();
  const glow = c.createRadialGradient(x, y, 0, x, y, 130);
  [[0, 0.8], [0.35, 0.28], [1, 0]].forEach(([at, alpha]) => glow.addColorStop(at, `rgb(255 197 61 / ${alpha})`));
  box(x - 130, y - 130, 260, 260, 130, glow);
  box(x - 15, y - 15, 30, 30, 15, "#ffc53d");
}

function draw() {
  const list = rows(), total = list.reduce((sum, r) => sum + r.h + GAP, -GAP), fit = Math.min(1, (H - 260) / total);
  c.clearRect(0, 0, W, H);
  backdrop(H / 2 + (450 - total / 2) * fit);  // unter der Überschrift, auch wenn der Inhalt verschoben ist
  c.save();
  c.translate(W / 2 + look.x, H / 2 + look.y);
  c.scale(fit * look.scale, fit * look.scale);
  c.translate(0, -total / 2);
  for (const r of list) {
    r.draw();
    c.translate(0, r.h + GAP);
  }
  c.restore();
}

// --- Bedienung

const canShare = Boolean(navigator.canShare?.({ files: [new File([""], "bild.png", { type: "image/png" })] }));
const pressed = (on) => `type="button" aria-pressed="${on}"`;

function controls() {
  const k = KINDS[kind], tool = (key, name, label, on) => `<button ${pressed(on)} data-tool="${key}" title="${label}">${icon(name)}<span>${label}</span></button>`;
  $("#share-title").textContent = k.title;
  $("#share-tools").innerHTML = tool("light", "sun", "Helle Schrift", look.light) + tool("motif", ...k.motif, look.motif)
    + tool("sports", "palette", "Farben nach Sportart", look.sports)
    + `<button type="button" class="phone-only" data-tool="stats" aria-expanded="false" title="Zahlen">${icon("stats")}<span>Zahlen</span></button>`;
  $("#share-stats").innerHTML = Object.entries(k.stats()).map(([key, [name, , , label]]) =>
    `<button ${pressed(!look.off.has(key))} data-stat="${key}" title="${label}">${icon(name)}<span>${label}</span></button>`).join("");
  $("#share-backgrounds").innerHTML = [["ohne", "Durchsichtig"], ["himmel", "Himmel"], ...Object.entries(PHOTOS)].map(([key, label]) =>
    `<label title="${label}"><input type="radio" name="share-background" value="${key}" ${key === look.background ? "checked" : ""}>
      <span class="thumb ${key}" ${key in PHOTOS ? `style="background-image:url(/static/bg/${key}.webp)"` : ""}></span><span>${label}</span></label>`).join("")
    + `<button ${pressed(look.background === "eigenes")} id="share-own" title="Eigenes Foto"><span class="thumb">${icon("photo_add")}</span><span>Eigenes Foto</span></button>`;
  canvas.setAttribute("aria-label", `Vorschau: ${k.head().join(" ")}. Pfeiltasten verschieben, Plus und Minus ändern die Größe.`);
}

const load = async (key) => { images[key] ||= await createImageBitmap(await (await fetch(key === "logo" ? "/static/logo.png" : `/static/bg/${key}.webp`)).blob()); };

export async function openShare(art, ctx, { metric: chosen = "seconds", sports = true } = {}) {
  [kind, data, metric] = [art, ctx.data, chosen];
  look.sports = sports;
  look.background ||= state.settings.background || "himmel";
  controls();
  $("#share-hint").classList.remove("done");
  await Promise.allSettled([load("logo"), look.background in PHOTOS && load(look.background), document.fonts.load("500 40px Archivo")]);
  draw();
  dialog.showModal();
}

async function finish(save) {
  const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
  const file = new File([blob], `training-${KINDS[kind].file()}.png`, { type: "image/png" });
  if (!save) {
    try { return await navigator.share({ files: [file] }); } catch (e) { if (e.name === "AbortError") return; }  // abgebrochen; sonst speichern
  }
  const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(file), download: file.name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  toast(`Gespeichert als ${file.name}`);
}

function zoom(factor) { look.scale = Math.min(1.8, Math.max(0.35, look.scale * factor)); }
function move(dx, dy) {
  look.x = Math.min(W / 2, Math.max(-W / 2, look.x + dx));
  look.y = Math.min(H / 2, Math.max(-H / 2, look.y + dy));
}

export function bindShare() {
  $("#share-send").textContent = canShare ? "Bild teilen" : "Bild speichern";
  $("#share-send").onclick = () => finish(!canShare);
  $("#share-save").hidden = !canShare;
  $("#share-save").onclick = () => finish(true);
  $("#share-tools").onclick = (e) => {
    const b = e.target.closest("button"), key = b?.dataset.tool;
    if (!key) return;
    if (key === "stats") return b.setAttribute("aria-expanded", $("#share-stats").classList.toggle("open"));
    b.setAttribute("aria-pressed", look[key] = !look[key]);
    draw();
  };
  $("#share-stats").onclick = (e) => {
    const b = e.target.closest("button"), key = b?.dataset.stat;
    if (!key) return;
    if (!look.off.delete(key)) look.off.add(key);
    b.setAttribute("aria-pressed", !look.off.has(key));
    draw();
  };
  const file = $("#share-file");
  $("#share-backgrounds").onclick = (e) => e.target.closest("#share-own") && file.click();
  $("#share-backgrounds").onchange = async (e) => {
    look.background = e.target.value;
    $("#share-own").setAttribute("aria-pressed", "false");
    if (look.background in PHOTOS) await load(look.background).catch(() => {});  // nicht erreichbar: Himmel
    draw();
  };
  file.onchange = async () => {
    const [photo] = file.files;
    if (!photo) return;
    file.value = "";  // damit dasselbe Foto noch einmal gewählt werden kann
    try {
      images.eigenes = await createImageBitmap(photo);
      look.background = "eigenes";
    } catch {
      toast("Dieses Bild kann der Browser nicht lesen. Ein JPG oder PNG geht immer.", 6000);
    }
    controls();
    draw();
  };

  // Verschieben mit Maus oder Finger, Größe mit zwei Fingern oder Mausrad, alles auch mit der Tastatur
  const fingers = new Map(), spread = () => { const [a, b] = [...fingers.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]) || 1; };
  canvas.onpointerdown = (e) => {
    canvas.setPointerCapture(e.pointerId);
    fingers.set(e.pointerId, [e.clientX, e.clientY]);
    $("#share-hint").classList.add("done");  // auf dem Handy liegt der Hinweis über dem Bild
  };
  canvas.onpointermove = (e) => {
    const old = fingers.get(e.pointerId), k = W / canvas.clientWidth / fingers.size;
    if (!old) return;
    const before = fingers.size === 2 && spread();
    fingers.set(e.pointerId, [e.clientX, e.clientY]);
    move((e.clientX - old[0]) * k, (e.clientY - old[1]) * k);
    if (before) zoom(spread() / before);
    draw();
  };
  canvas.onpointerup = canvas.onpointercancel = (e) => fingers.delete(e.pointerId);
  canvas.onwheel = (e) => { e.preventDefault(); zoom(Math.exp(-e.deltaY / 900)); draw(); };
  canvas.ondblclick = () => { Object.assign(look, { x: 0, y: 0, scale: 1 }); draw(); };
  canvas.onkeydown = (e) => {
    const step = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[e.key];
    const factor = { "+": 1.06, "-": 1 / 1.06 }[e.key];
    if (!step && !factor) return;
    e.preventDefault();
    if (step) move(...step);
    else zoom(factor);
    draw();
  };
}
