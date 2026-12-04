// Bausteine für die Langzeit-Diagramme der Analyse (Fitness, Umfang, Jahresvergleich): runde Achsen,
// Monatsbeschriftung, Fadenkreuz mit Tooltip. Ohne Bibliothek, wie charts.js.

const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];

// Runde Achse: Schrittweite 1/2/2,5/5 × 10^n, Bereich auf ganze Schritte erweitert
export function niceScale(min, max, steps = 4) {
  const raw = (max - min) / steps || 1;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((v) => v >= raw);
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v * 100) / 100);
  return { min: lo, max: hi, ticks };
}

// Beschriftung der x-Achse für eine Tagesreihe (ISO-Daten): kurze Zeiträume alle 1–2 Wochen,
// lange am Monatsanfang (höchstens ~7 Beschriftungen) → [[Index, Text]]
export function monthTicks(dates) {
  const n = dates.length;
  if (n < 2) return n ? [[0, dates[0].slice(8, 10) + "." + dates[0].slice(5, 7) + "."]] : [];
  if (n <= 120) {
    const every = n <= 45 ? 7 : 14;
    const out = [];
    for (let i = 0; i < n; i += every) out.push([i, `${dates[i].slice(8, 10)}.${dates[i].slice(5, 7)}.`]);
    return out;
  }
  const starts = dates.map((d, i) => [i, d]).filter(([i, d]) => i > 0 && d.endsWith("-01"));
  const every = Math.max(1, Math.ceil(starts.length / 7));
  const multiYear = dates[0].slice(0, 4) !== dates[n - 1].slice(0, 4);
  return starts.filter((_, k) => k % every === 0).map(([i, d]) => {
    const m = Number(d.slice(5, 7));
    return [i, m === 1 && multiYear ? d.slice(0, 4) : MONTHS[m - 1]];
  });
}

// Tooltip füllen – Texte nur über textContent (Namen von Einheiten/Wettkämpfen sind Nutzereingaben).
// content: {title, rows: [[Wert, Name, Farbe?]], note}
export function fillTip(tip, { title, rows = [], note = "" }) {
  tip.replaceChildren();
  const head = document.createElement("div");
  head.className = "tip-title";
  head.textContent = title;
  tip.append(head);
  for (const [value, name, color] of rows) {
    const row = document.createElement("div");
    row.className = "tip-row";
    const key = document.createElement("i");
    if (color) key.style.background = color;
    const b = document.createElement("b");
    b.textContent = value;
    const span = document.createElement("span");
    span.textContent = name;
    row.append(key, b, span);
    tip.append(row);
  }
  if (note) {
    const p = document.createElement("div");
    p.className = "tip-note";
    p.textContent = note;
    tip.append(p);
  }
}

// Tooltip neben dem Zeiger (bzw. der Markierung) halten, ohne aus dem Rahmen zu laufen
export function placeTip(box, tip, x, y) {
  tip.hidden = false;
  const bw = box.clientWidth, tw = tip.offsetWidth, th = tip.offsetHeight;
  let left = x + 14;
  if (left + tw > bw) left = Math.max(0, x - tw - 14);
  tip.style.left = `${left}px`;
  tip.style.top = `${Math.max(0, Math.min(y - th / 2, box.clientHeight - th))}px`;
}

// Fadenkreuz: senkrechte Linie rastet auf dem nächsten Datenpunkt ein, ein Tooltip zeigt alle Reihen.
// Bedienbar mit Maus, Finger und Tastatur (← → nach dem Fokussieren des Diagramms).
// opts: {width, height, count, xAt(i) in viewBox-Einheiten, top, bottom, dots(i) → [[y, Farbe]], tip(i) → Inhalt}
export function crosshair(box, opts) {
  const svg = box.querySelector("svg"), layer = svg.querySelector(".hover"), tip = box.querySelector(".chart-tip");
  let current = -1;
  svg.setAttribute("tabindex", "0");
  const show = (i) => {
    current = Math.max(0, Math.min(opts.count - 1, i));
    const x = opts.xAt(current);
    layer.innerHTML = `<line class="cross" x1="${x}" x2="${x}" y1="${opts.top}" y2="${opts.bottom}"/>`
      + (opts.dots?.(current) || []).map(([y, c]) => `<circle cx="${x}" cy="${y}" r="4" fill="${c}" class="cross-dot"/>`).join("");
    fillTip(tip, opts.tip(current));
    const scale = svg.clientWidth / opts.width;
    const ys = (opts.dots?.(current) || []).map(([y]) => y);
    const midY = ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : opts.height / 2;
    placeTip(box, tip, x * scale, midY * scale);
  };
  const hide = () => { layer.innerHTML = ""; tip.hidden = true; current = -1; };
  const fromPointer = (e) => {
    const rect = svg.getBoundingClientRect();
    const vx = ((e.clientX - rect.left) / rect.width) * opts.width;
    let best = 0, dist = Infinity;
    for (let i = 0; i < opts.count; i++) {
      const d = Math.abs(opts.xAt(i) - vx);
      if (d < dist) { dist = d; best = i; }
    }
    show(best);
  };
  svg.addEventListener("pointermove", fromPointer);
  svg.addEventListener("pointerdown", fromPointer);
  svg.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && hide());
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1, Home: -1e9, End: 1e9 }[e.key];
    if (step === undefined) return;
    e.preventDefault();
    show(current < 0 ? opts.count - 1 : current + step);
  });
}
