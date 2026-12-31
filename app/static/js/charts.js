// Bausteine für alle Diagramme (SVG ohne Bibliothek): runde Achsen, Rahmen mit Gitter, Linien, gestapelte Säulen, Tooltip.
// Gezeichnet wird 1:1 in Pixeln der Fläche, damit Schrift und Striche überall gleich groß sind.

const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
const L = 44, R = 14, B = 24;  // Rand links (Achse), rechts, unten (Beschriftung)

// Kachel mit Kennzahl
export const tile = (label, value, sub = "") =>
  `<div class="tile"><span class="label">${label}</span><b>${value ?? "–"}</b>${sub ? `<span class="muted small">${sub}</span>` : ""}</div>`;

// Umschalter: options [[Wert, Text]]; der Name der Gruppe wird zu data-seg, damit ein Handler für alle reicht
export const segmented = (name, options, value, label = "") =>
  `<div class="segmented" role="radiogroup" ${label ? `aria-label="${label}"` : ""}>${options.map(([v, text]) =>
    `<label><input type="radio" name="${name}" value="${v}" ${v === value ? "checked" : ""}><span>${text}</span></label>`).join("")}</div>`;

export const legend = (entries) => `<div class="chart-legend">${entries.map(([color, text, cls = ""]) =>
  `<span><i class="${cls}" style="--c:${color}"></i>${text}</span>`).join("")}</div>`;

// Runde Achse: Schrittweite 1/2/2,5/5 × 10^n (pace: glatte Sekunden), Bereich auf ganze Schritte erweitert
export function niceScale(min, max, steps = 4, pace = false) {
  const raw = (max - min) / steps || 1;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = (pace ? [1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600] : [1, 2, 2.5, 5, 10].map((f) => f * mag)).find((v) => v >= raw);
  const flat = min === max ? step : 0;  // lauter gleiche Werte: Linie in der Mitte einer Achse mit Höhe
  const lo = Math.floor(min / step) * step - flat;
  const hi = Math.max(Math.ceil(max / step) * step + flat, lo + step);
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v * 100) / 100);
  return { min: lo, max: hi, ticks };
}

// Beschriftung der x-Achse für eine Tagesreihe (ISO-Daten): kurze Zeiträume alle 1–2 Wochen,
// lange am Monatsanfang (höchstens ~7 Beschriftungen) → [[Index, Text]]
export function dateTicks(dates) {
  const n = dates.length;
  if (n < 2) return n ? [[0, dates[0].slice(8, 10) + "." + dates[0].slice(5, 7) + "."]] : [];
  if (n <= 120) {
    const every = n <= 14 ? 2 : n <= 45 ? 7 : 14;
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
  const add = (parent, tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    parent.append(el);
    return el;
  };
  add(tip, "div", "tip-title", title);
  for (const [value, name, color] of rows) {
    const row = add(tip, "div", "tip-row");
    const key = add(row, "i");
    if (color) key.style.background = color;
    add(row, "b", "", value);
    add(row, "span", "", name);
  }
  if (note) add(tip, "div", "tip-note", note);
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
// opts: {width, height, count, xAt(i) in viewBox-Einheiten, top, bottom, dots(i) → [[y, Farbe]], tip(i) → Inhalt,
// onShow(i), −1 = ausgeblendet} → {show(i), hide()}
export function crosshair(box, opts) {
  const svg = box.querySelector("svg"), layer = svg.querySelector(".hover"), tip = box.querySelector(".chart-tip");
  let current = -1;
  svg.setAttribute("tabindex", "0");
  const show = (i) => {
    current = Math.max(0, Math.min(opts.count - 1, i));
    const x = opts.xAt(current), dots = opts.dots?.(current) || [];
    layer.innerHTML = `<line class="cross" x1="${x}" x2="${x}" y1="${opts.top}" y2="${opts.bottom}"/>`
      + dots.map(([y, c]) => `<circle cx="${x}" cy="${y}" r="4.5" fill="${c}" class="cross-dot"/>`).join("");
    fillTip(tip, opts.tip(current));
    const scale = svg.clientWidth / opts.width;
    const midY = dots.length ? dots.reduce((sum, [y]) => sum + y, 0) / dots.length : opts.height / 2;
    placeTip(box, tip, x * scale, midY * scale);
    opts.onShow?.(current);
  };
  const hide = () => { layer.innerHTML = ""; tip.hidden = true; current = -1; opts.onShow?.(-1); };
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
  return { show, hide };
}

// Rahmen mit Gitter und Achsen. y: niceScale-Ergebnis + {format, reverse}; x: [erster, letzter Wert]; xTicks: [[Wert, Text,
// Klasse, Breite]] (Breite in x-Einheiten: Text nur, wenn er hineinpasst).
// content({sx, sy, W, bottom, top}) → SVG-Inhalt; hover: {xs, dots(i) → [[y-Wert, Farbe]], tip(i), onShow(i)} → wie crosshair
export function plot(box, { height = 220, top = 14, x: [x0, x1], y, xTicks, label, content, hover }) {
  const W = Math.max(240, box.clientWidth), bottom = height - B;
  const sx = (v) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R);
  const sy = (v) => { const t = (v - y.min) / (y.max - y.min); return top + (y.reverse ? t : 1 - t) * (bottom - top); };
  let out = y.ticks.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${sy(v)}" y2="${sy(v)}"/>
    <text class="tick" x="${L - 8}" y="${sy(v) + 4}" text-anchor="end">${(y.format || String)(v)}</text>`).join("");
  let free = 0;
  for (const [v, text, cls = "", room] of xTicks) {  // Beschriftung nur, wo Platz ist
    const w = String(text).length * 6.4, at = Math.min(Math.max(sx(v), L + w / 2 - 6), W - w / 2);
    if (at - w / 2 < free || (room != null && w > sx(x0 + room) - L)) continue;
    free = at + w / 2 + 8;
    out += `<text class="tick ${cls}" x="${at}" y="${height - 6}" text-anchor="middle">${text}</text>`;
  }
  out += content({ sx, sy, W, top, bottom });
  box.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${height}" width="${W}" height="${height}" role="img" aria-label="${label}">${out}<g class="hover"></g></svg>
    <div class="chart-tip" hidden></div>`;
  if (hover) {
    return crosshair(box, { width: W, height, count: hover.xs.length, xAt: (i) => sx(hover.xs[i]), top, bottom,
      dots: (i) => hover.dots(i).filter(([v]) => v != null).map(([v, c]) => [sy(v), c]), tip: hover.tip, onShow: hover.onShow });
  }
}

export const polyline = (points, { sx, sy }, cls, color = "") =>
  `<polyline class="${cls}" ${color ? `style="stroke:${color}"` : ""} points="${points.map(([x, y]) => `${sx(x).toFixed(1)},${sy(y).toFixed(1)}`).join(" ")}"/>`;

export const dots = (points, { sx, sy }, color, r = 4) => points.map(([x, y]) =>
  `<circle class="point" cx="${sx(x).toFixed(1)}" cy="${sy(y).toFixed(1)}" r="${r}" fill="${color}"/>`).join("");

// Linien über der Zeit. series: [{name, color, points: [{date, value, tip?, gap?}], cls, dots (Radius), line: false}];
// band: [{date, lo, hi}]; refs: waagrechte Bezugslinien [{value, label}]; format(v) für Achse und Tooltip; pace: Sekunden, schnell oben
export function timeline(box, { series, band = [], refs = [], format = String, pace = false, height = 220, label, start, end }) {
  const all = series.flatMap((s) => s.points);
  if (!all.length) return void (box.innerHTML = '<p class="muted">In diesem Zeitraum gibt es noch keine Werte.</p>');
  const day = (iso) => Math.round(Date.parse(iso) / 864e5);
  const known = all.map((p) => p.date).sort(), first = day(start || known[0]), last = Math.max(day(end || known.at(-1)), first + 1);
  const values = [...all.map((p) => p.value), ...band.flatMap((b) => [b.lo, b.hi]), ...refs.map((r) => r.value)];
  const dates = Array.from({ length: last - first + 1 }, (_, i) => new Date((first + i) * 864e5).toISOString().slice(0, 10));
  const xs = [...new Set(known)];
  plot(box, {
    height, label, x: [first, last], xTicks: dateTicks(dates).map(([i, text]) => [first + i, text]),
    y: { ...niceScale(Math.min(...values), Math.max(...values), 4, pace), format, reverse: pace },
    content: (f) => {
      const at = (p) => [day(p.date), p.value];
      let out = band.length > 1 ? `<polygon style="fill:color-mix(in srgb, ${series[0].color} 15%, transparent)" points="${[...band.map((b) => [b.date, b.hi]), ...band.slice().reverse().map((b) => [b.date, b.lo])]
        .map(([d, v]) => `${f.sx(day(d)).toFixed(1)},${f.sy(v).toFixed(1)}`).join(" ")}"/>` : "";
      for (const r of refs) out += `<line class="ref" x1="${f.sx(first)}" x2="${f.sx(last)}" y1="${f.sy(r.value)}" y2="${f.sy(r.value)}"/>
        <text class="ref-label" x="${f.sx(last)}" y="${f.sy(r.value) - 5}" text-anchor="end">${r.label}</text>`;
      for (const s of series) {
        const parts = s.line === false ? [] : s.points.reduce((acc, p) => {  // gap: Datenlücke, neuer Abschnitt
          if (p.gap || !acc.length) acc.push([]);
          acc.at(-1).push(at(p));
          return acc;
        }, []);
        out += parts.filter((q) => q.length > 1).map((q) => polyline(q, f, s.cls || "line", s.color)).join("");
        if (s.dots) out += dots(s.points.map(at), f, s.color, s.dots);
        else out += dots(parts.filter((q) => q.length === 1).flat(), f, s.color);
      }
      return out;
    },
    hover: {
      xs: xs.map(day), dots: (i) => series.flatMap((s) => s.points.filter((p) => p.date === xs[i]).map((p) => [p.value, s.color])),
      tip: (i) => {
        const hits = series.flatMap((s) => s.points.filter((p) => p.date === xs[i]).map((p) => [s, p]));
        return { title: new Date(`${xs[i]}T12:00`).toLocaleDateString("de-DE", { weekday: "short", day: "numeric", month: "long", year: "numeric" }),
          rows: hits.map(([s, p]) => [format(p.value), p.tip || s.name, s.color]) };
      },
    },
  });
}

// Gestapelte Säulen. rows: [{label, values: {key: Zahl}, mark (Vergleichswert als Strich), now, tip}]; keys: feste Reihenfolge
export function bars(box, { rows, keys, color, y, height = 230, label, wide = 46 }) {
  const n = rows.length, W = Math.max(240, box.clientWidth), slot = (W - L - R) / n, bw = Math.min(wide, Math.max(2, slot * 0.68));
  plot(box, {
    height, x: [0, n], y, label, xTicks: rows.map((r, i) => [i + 0.5, r.label, r.now ? "now" : ""]),
    content: ({ sx, sy, top, bottom }) => rows.map((r, i) => {
      const x = sx(i + 0.5) - bw / 2, parts = keys.filter((k) => r.values[k] > 0);
      let at = sy(0), out = "";
      parts.forEach((k, j) => {
        const h = sy(0) - sy(r.values[k]), last = j === parts.length - 1;
        at -= h;
        const gap = !last && h > 3 ? 2 : 0, rx = last ? Math.min(4, bw / 3, h) : 0;  // 2 px Abstand, oben abgerundet
        out += last ? `<path d="M${x} ${at + h}V${at + rx}q0 ${-rx} ${rx} ${-rx}h${bw - 2 * rx}q${rx} 0 ${rx} ${rx}V${at + h}z" fill="${color(k)}"/>`
          : `<rect x="${x}" y="${at + gap}" width="${bw}" height="${Math.max(0.5, h - gap)}" fill="${color(k)}"/>`;
      });
      if (r.mark != null) out += `<line class="mark" x1="${x - 4}" x2="${x + bw + 4}" y1="${sy(r.mark)}" y2="${sy(r.mark)}"/>`;
      return `<g class="bar" data-i="${i}" tabindex="${i === n - 1 ? 0 : -1}" role="img" aria-label="${r.aria || r.label}">${out}<rect class="hit" x="${sx(i)}" y="${top}" width="${slot}" height="${bottom - top}"/></g>`;
    }).join(""),
  });
  barTips(box, rows.map((r) => r.tip));
}

// Tooltip je Säule (g.bar mit data-i und Fläche .hit) für Maus, Finger und Tastatur; tips: Inhalte wie bei fillTip
export function barTips(box, tips) {
  const svg = box.querySelector("svg"), tip = box.querySelector(".chart-tip");
  svg.removeAttribute("role");  // die Säulen darin sind einzeln erreichbar
  const show = (g) => {
    fillTip(tip, tips[Number(g.dataset.i)]);
    const r = g.querySelector(".hit").getBoundingClientRect(), b = box.getBoundingClientRect();
    placeTip(box, tip, r.left - b.left + r.width / 2, r.top - b.top + r.height / 3);
  };
  svg.querySelectorAll("g.bar").forEach((g) => {
    g.addEventListener("pointerenter", () => show(g));
    g.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && (tip.hidden = true));
    g.addEventListener("focus", () => show(g));
  });
  svg.addEventListener("pointercancel", () => (tip.hidden = true));  // der Finger scrollt
  svg.addEventListener("focusout", () => (tip.hidden = true));
  svg.addEventListener("keydown", (e) => {  // ein Tab-Stopp für alle Säulen, weiter mit ← →
    const g = e.target.closest("g.bar"), next = { ArrowLeft: g?.previousElementSibling, ArrowRight: g?.nextElementSibling }[e.key];
    if (!next?.matches(".bar")) return;
    e.preventDefault();
    [g.tabIndex, next.tabIndex] = [-1, 0];
    next.focus();
  });
}
