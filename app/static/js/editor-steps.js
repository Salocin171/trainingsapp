// Ablauf im Workout-Editor: Bausteine (Einfahren, Gleichmäßig, Intervalle, Ausfahren) mit Dauer, Intensität und Ziel.
// Eingegeben werden echte Werte (Watt, Puls, Pace), gespeichert bleiben Prozent der Schwelle – so passt ein Workout auch
// nach einer neuen FTP. Fehlt die Schwelle, stehen Prozent in den Feldern.
import { $, meta } from "./core.js";
import { escapeHtml, fmtMin, fmtNum } from "./format.js";
import { icon } from "./icons.js";
import { kindLabel, TARGET_SHORT, TARGETS_FOR, ZONE_COLORS } from "./labels.js";
import { convertPct, fmtMeters, inKm, stepSpeed, stepTarget, targetScale, zoneOf } from "./workout.js";

const KINDS = ["warmup", "steady", "interval", "recovery", "cooldown"];
let w = null, changed = () => {}, onlyFrame = false;

const scaleUnit = (target) => targetScale(w.sport, target)?.unit || "";
const native = (sport) => (sport === "ride" ? "power" : "pace");  // Maß der Trainingsziele im Zonenmodell
export const hasTargets = (sport) => sport in TARGETS_FOR;

// --- Umfang: Zeit („8 min“, „1:30 min“, „30 s“, „1:15 h“) oder Strecke („400 m“, „5 km“). Bei einer Strecke ist die Dauer
// geschätzt (stepSpeed); der Server rechnet sie beim Speichern noch einmal.

export function fmtStep(sec) {
  const [m, s] = [Math.floor(sec / 60), Math.round(sec % 60)];
  if (sec < 60) return `${s} s`;
  if (sec >= 3600 && !s) return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")} h`;
  return s ? `${m}:${String(s).padStart(2, "0")} min` : `${m} min`;
}
export const fmtAmount = (s) => (s.distance ? fmtMeters(s.distance, w.sport) : fmtStep(s.duration));

const TIME = { s: 1, min: 60, h: 3600 }, LENGTH = { m: 1, km: 1000 };
const picked = new WeakMap();  // Schritt → von Hand gewählte Einheit
const unitOf = (s) => {
  const by = picked.get(s), auto = s.distance ? (inKm(s.distance, w.sport) ? "km" : "m") : fmtStep(s.duration).split(" ")[1];
  return by && (by in LENGTH) === Boolean(s.distance) ? by : auto;
};
const fitTime = (s) => { if (s.distance) s.duration = Math.max(1, Math.round(s.distance / stepSpeed(s, w.sport, w.target))); };

function numberIn(s, unit) {
  if (unit in LENGTH) return fmtNum(s.distance / LENGTH[unit]);
  if (unit === "s") return String(s.duration);
  const small = TIME[unit] / 60, all = Math.round(s.duration / small), rest = all % 60;  // „1:30“, glatte Minuten ohne „:00“
  return rest || unit === "h" ? `${Math.floor(all / 60)}:${String(rest).padStart(2, "0")}` : String(all / 60);
}

// Eingabe übernehmen, auch mit Einheit dahinter („400 m“, „90 s“) → true, wenn sie passt
function setAmount(s, text, unit) {
  const m = String(text).trim().toLowerCase().replace(",", ".").match(/^(\d+(?:\.\d+)?)(?::([0-5]?\d))?\s*(km|m|min|sek|s|h|std)?\.?$/);
  if (!m) return false;
  unit = { sek: "s", std: "h" }[m[3]] || m[3] || unit;
  if (unit in LENGTH) {
    const meters = Math.round(Number(m[1]) * LENGTH[unit]);
    if (m[2] || !hasTargets(w.sport) || meters < 10 || meters > 400000) return false;
    s.distance = meters;
    fitTime(s);
  } else {
    const sec = Math.round(Number(m[1]) * TIME[unit] + Number(m[2] || 0) * (TIME[unit] / 60));
    if (sec < 1 || sec > 86400 || (m[2] && unit === "s")) return false;
    delete s.distance;
    s.duration = sec;
  }
  if (m[3]) picked.set(s, unit);
  return true;
}

// Andere Einheit: min → s bleibt gleich, Zeit ↔ Strecke rechnet mit dem Tempo des Schritts auf glatte Werte um
function changeUnit(s, unit) {
  if (unit in LENGTH && !s.distance) {
    const round = { swim: 50, ride: 1000, row: 500 }[w.sport] || 100;
    s.distance = Math.max(round, Math.round((s.duration * stepSpeed(s, w.sport, w.target)) / round) * round);
    fitTime(s);
  } else if (unit in TIME && s.distance) {
    const round = s.duration < 120 ? 5 : s.duration < 1200 ? 30 : 300;
    s.duration = Math.max(round, Math.round(s.duration / round) * round);
    delete s.distance;
  }
  picked.set(s, unit);
}

// − und + in sinnvollen Schritten: kurze Intervalle fein, lange Fahrten grob
function nudge(s, dir) {
  const now = s.distance || s.duration, at = dir < 0 ? now - 1 : now;
  const step = !s.distance ? (at < 60 ? 5 : at < 300 ? 30 : at < 1200 ? 60 : at < 7200 ? 300 : 900)
    : w.sport === "swim" ? (at < 200 ? 25 : at < 1000 ? 50 : 100) : w.sport === "ride" ? (at < 5000 ? 500 : at < 20000 ? 1000 : 5000)
      : at < 1000 ? 100 : at < 3000 ? 200 : at < 10000 ? 500 : 1000;
  const next = Math.max(s.distance ? 25 : 5, (dir < 0 ? Math.ceil(now / step) - 1 : Math.floor(now / step) + 1) * step);
  if (!s.distance) return void (s.duration = next);
  s.distance = next;
  fitTime(s);
}

// Ganze Strecke in Metern, sobald ein Schritt eine Strecke hat (die übrigen geschätzt, Pausen ohne Ziel nicht); sonst 0
export function totalMeters() {
  const all = w.steps.flatMap((s) => (s.kind === "repeat" ? Array(s.count).fill(s.steps).flat() : [s]));
  if (!all.some((s) => s.distance)) return 0;
  return all.reduce((sum, s) => sum + (s.distance || (Number(s.low) || Number(s.high) ? s.duration * stepSpeed(s, w.sport, w.target) : 0)), 0);
}

// --- Intensität: benannte Ziele der Sportart (Grundlage, Schwelle …) in das Ziel des Schritts umgerechnet

function goals(kind) {
  const all = meta.zone_model[w.sport]?.goals;
  if (!all) return [];
  const ramp = kind === "warmup" ? [["ramp", { name: "Langsam steigern", low: all.rec.low, high: all.endu.high }]]
    : kind === "cooldown" ? [["ramp", { name: "Auslaufen lassen", low: all.rec.low, high: all.endu.low }]] : [];
  return [...ramp, ...Object.entries(all).filter(([, g]) => g.high)];
}

function inTarget(goal, target) {
  const [lo, hi] = [goal.low, goal.high].map((v) => convertPct(w.sport, v, native(w.sport), target));
  if (lo == null) return null;
  const cap = target === "hr" ? targetScale(w.sport, "hr")?.maxPct ?? Infinity : Infinity;
  return [lo, hi].map((v) => Math.round(Math.min(v, cap)));
}

const goalOf = (s) => goals(s.kind).find(([, g]) => {
  const r = inTarget(g, stepTarget(s, w.target));
  return r && Math.abs(r[0] - s.low) < 0.6 && Math.abs(r[1] - s.high) < 0.6;
});
export const goalName = (s) => goalOf(s)?.[1].name || "";

export function setGoal(s, key) {
  const goal = meta.zone_model[w.sport]?.goals[key], r = goal && inTarget(goal, stepTarget(s, w.target));
  if (r) [s.low, s.high] = r;
}

// Ziel aller Schritte wechseln (z. B. Watt → Puls): Prozente über das Zonenmodell umrechnen, Grundlage bleibt Grundlage
const SHORT_FOR_HR = 120;  // s – kürzere Wiederholungen bekommen kein Pulsziel: der Puls kommt nicht hinterher
function setTarget(s, to, workoutTarget = w.target) {
  const from = stepTarget(s, w.target);
  if (from !== to && (Number(s.low) || Number(s.high))) {
    const r = inTargetFrom(s, from, to);
    if (!r) return false;
    [s.low, s.high] = r;
  }
  if (to === workoutTarget) delete s.target;
  else s.target = to;
  return true;
}
function inTargetFrom(s, from, to) {
  const cap = to === "hr" ? targetScale(w.sport, "hr")?.maxPct ?? Infinity : Infinity;
  const r = [s.low, s.high].map((v) => convertPct(w.sport, Number(v), from, to));
  return r[0] == null ? null : r.map((v) => Math.round(Math.min(v, cap)));
}

export function retargetAll(to) {
  const each = (steps) => steps.forEach((s) => {
    if (s.kind === "repeat") return each(s.steps);
    const from = stepTarget(s, w.target), short = to === "hr" && s.duration < SHORT_FOR_HR;
    if (from === to) return void delete s.target;
    if (short || !setTarget(s, to, to)) s.target = from;  // behält sein bisheriges Ziel
  });
  each(w.steps);
  w.target = to;
  render();
}

// Andere Sportart: „Schwelle“ bleibt Schwelle, aber mit den Werten der neuen Sportart; eigene Prozente bleiben stehen
export function switchSport(workout, sport, target) {
  w = workout;
  const all = w.steps.flatMap((s) => (s.kind === "repeat" ? s.steps : [s])), keys = all.map((s) => goalOf(s)?.[0]);
  [w.sport, w.target] = [sport, target];
  all.forEach((s, i) => {
    delete s.target;
    const goal = keys[i] && goals(s.kind).find(([k]) => k === keys[i]), r = goal && inTarget(goal[1], target);
    if (r) [s.low, s.high] = r;
  });
}

// --- Zeile eines Schritts

const tools = (moves) => `<span class="st-tools">
  ${moves ? `<button type="button" class="ghost" data-do="up" title="Nach oben" aria-label="Nach oben">↑</button>
  <button type="button" class="ghost" data-do="down" title="Nach unten" aria-label="Nach unten">↓</button>` : ""}
  <button type="button" class="ghost" data-do="remove" title="Entfernen" aria-label="Entfernen">✕</button></span>`;

function stepRow(s, list, moves) {
  const row = document.createElement("div");
  const flat = !hasTargets(w.sport), choices = TARGETS_FOR[w.sport] || [];
  if (!flat && s.target && !choices.includes(s.target)) delete s.target;  // z. B. nach Wechsel Laufen → Rad
  row.className = `st${flat ? " flat" : ""}`;
  row.innerHTML = `
    <select class="st-kind" aria-label="Art des Schritts">${KINDS.map((k) => `<option value="${k}">${kindLabel(k, w.sport)}</option>`).join("")}</select>
    <span class="st-dur by"><button type="button" data-do="less" aria-label="Kürzer">−</button><input aria-label="Umfang" autocomplete="off">
      <select class="st-by" aria-label="Einheit" title="Zeit oder Strecke">${[...Object.keys(TIME), ...(flat ? [] : Object.keys(LENGTH))].map((u) => `<option>${u}</option>`).join("")}</select>
      <button type="button" data-do="more" aria-label="Länger">+</button></span>
    ${flat ? "" : `<select class="st-goal" aria-label="Intensität"></select>
    <span class="st-range"><input class="lo" aria-label="von" autocomplete="off"><span>–</span><input class="hi" aria-label="bis" autocomplete="off"></span>
    <select class="st-unit" aria-label="Ziel nach">${choices.map((t) => `<option value="${t}">${TARGET_SHORT[t]}</option>`).join("")}</select>
    ${w.sport === "ride" || s.cadence ? `<input class="st-rpm" placeholder="rpm" aria-label="Trittfrequenz" title="Trittfrequenz (optional), z. B. 90 oder 85-95" autocomplete="off">` : ""}`}
    ${tools(moves)}`;
  const el = (sel) => row.querySelector(sel);
  const dur = el(".st-dur input"), by = el(".st-by"), goal = el(".st-goal"), lo = el(".lo"), hi = el(".hi"), unit = el(".st-unit"), rpm = el(".st-rpm");
  const free = () => !(Number(s.low) || Number(s.high));

  const show = () => {
    el(".st-kind").value = s.kind;
    fitTime(s);
    by.value = unitOf(s);
    dur.value = numberIn(s, by.value);
    dur.title = s.distance ? `≈ ${s.duration < 3600 ? fmtStep(s.duration) : fmtMin(s.duration)}` : hasTargets(w.sport) && !free() ? `≈ ${fmtMeters(s.duration * stepSpeed(s, w.sport, w.target), w.sport)}` : "";
    dur.classList.remove("bad");
    if (flat) return row.style.setProperty("--zone", "var(--sport)");
    const target = stepTarget(s, w.target), scale = targetScale(w.sport, target), hit = goalOf(s);
    const zone = free() ? 0 : zoneOf(w.sport, (Number(s.low) + Number(s.high)) / 2, target);
    goal.innerHTML = goals(s.kind).map(([k, g]) => `<option value="${k}">${escapeHtml(g.name)}${g.zone ? ` (Z${g.zone})` : ""}</option>`).join("")
      + `<option value="free">${s.kind === "interval" ? "Vollgas, ohne Ziel" : "Ohne Ziel"}</option>${hit || free() ? "" : `<option value="own">Eigene Werte (Z${zone})</option>`}`;
    goal.value = free() ? "free" : hit ? hit[0] : "own";
    unit.value = target;
    lo.value = free() ? "" : scale ? scale.format(s.low) : Math.round(s.low);
    hi.value = free() ? "" : scale ? scale.format(s.high) : Math.round(s.high);
    [lo, hi].forEach((i) => i.classList.remove("bad"));
    if (rpm) rpm.value = s.cadence ? [...new Set([].concat(s.cadence))].join("-") : "";
    row.style.setProperty("--zone", zone ? ZONE_COLORS[zone - 1] : "var(--border)");
    el(".st-range").title = free() ? "" : `${Math.round(s.low)}–${Math.round(s.high)} % deiner Schwelle`;
    [...unit.options].forEach((o) => (o.textContent = `${TARGET_SHORT[o.value]}${!targetScale(w.sport, o.value) ? " %" : o.value === "pace" ? ` ${scaleUnit(o.value)}` : ""}`));
  };
  const done = () => { show(); changed(); };

  const range = () => {
    const scale = targetScale(w.sport, stepTarget(s, w.target));
    const pct = [lo, hi].map((i) => (scale ? scale.parse(i.value) : Number(i.value.replace(",", ".")) || null));
    [lo, hi].forEach((i, k) => i.classList.toggle("bad", !(pct[k] > 0 && pct[k] <= 300)));
    if (pct.every((v) => v > 0 && v <= 300)) [s.low, s.high] = pct.sort((a, b) => a - b);
    return pct;
  };
  row.addEventListener("input", (e) => {  // beim Tippen schon rechnen, erst danach schön schreiben
    if (e.target === dur) {
      const ok = setAmount(s, dur.value, by.value);
      dur.classList.toggle("bad", !ok);
      if (ok) changed();
    } else if (e.target === lo || e.target === hi) {
      if (lo.value && hi.value) { range(); fitTime(s); changed(); }
    } else if (e.target === rpm) {  // der Server prüft und speichert als [von, bis]
      if (rpm.value.trim()) s.cadence = rpm.value.trim(); else delete s.cadence;
    }
  });
  row.addEventListener("change", (e) => {
    const t = e.target;
    if (t.matches(".st-kind")) s.kind = t.value;
    if (t === by) changeUnit(s, by.value);
    if (t === goal && t.value === "free") [s.low, s.high] = [0, 0];
    else if (t === goal && t.value !== "own") [s.low, s.high] = inTarget(goals(s.kind).find(([k]) => k === t.value)[1], stepTarget(s, w.target)) || [s.low, s.high];
    if (t === unit && !setTarget(s, unit.value)) { s.target = unit.value; [s.low, s.high] = [80, 88]; }  // Schwimmen nach Puls: keine Umrechnung
    if (t === lo && !hi.value) hi.value = lo.value;  // ein einzelner Wert ist auch ein Ziel
    if (t === hi && !lo.value) lo.value = hi.value;
    if ((t === lo || t === hi) && !lo.value && !hi.value) [s.low, s.high] = [0, 0];
    else if (t === lo || t === hi) range();
    if (!row.querySelector(".bad")) done();
  });
  row.addEventListener("click", (e) => {
    const act = e.target.closest("[data-do]")?.dataset.do;
    if (act === "less" || act === "more") { nudge(s, act === "less" ? -1 : 1); done(); }
    else if (act) arrange(list, s, act);
  });
  show();
  return row;
}

function arrange(list, item, act) {
  const i = list.indexOf(item), j = act === "up" ? i - 1 : i + 1;
  if (act === "remove") list.splice(i, 1);
  else if (j >= 0 && j < list.length) [list[i], list[j]] = [list[j], list[i]];
  render();
  changed();
}

function repeatBlock(r) {
  const box = document.createElement("div");
  box.className = "st-repeat";
  box.innerHTML = `<div class="st-head"><span class="st-dur"><button type="button" data-n="-1" aria-label="Weniger">−</button>
      <input inputmode="numeric" aria-label="Wiederholungen" autocomplete="off"><button type="button" data-n="1" aria-label="Mehr">+</button></span>
    <b>× Intervalle</b><span class="muted small"></span>${tools(true)}</div><div class="st-list"></div>
    <button type="button" class="link small" data-add>+ Schritt in jeder Wiederholung</button>`;
  const count = box.querySelector("input"), sum = box.querySelector(".muted");
  const total = () => {
    const sec = r.count * r.steps.reduce((a, s) => a + s.duration, 0);
    sum.textContent = `zusammen ${r.steps.some((s) => s.distance) ? `≈ ${fmtMin(sec)}` : fmtStep(sec)}`;
  };
  const show = () => { count.value = r.count; total(); };
  r.steps.forEach((s) => box.querySelector(".st-list").append(stepRow(s, r.steps, false)));
  box.addEventListener("input", (e) => {
    if (e.target === count && Number(count.value) >= 1) { r.count = Math.min(99, Math.round(Number(count.value))); changed(); }
    total();
  });
  box.addEventListener("change", show);
  box.addEventListener("click", (e) => {
    const n = e.target.closest("[data-n]"), act = e.target.closest(".st-head [data-do]")?.dataset.do;
    if (n) { r.count = Math.max(1, Math.min(99, r.count + Number(n.dataset.n))); changed(); }
    if (act) return arrange(w.steps, r, act);
    if (e.target.closest("[data-add]")) { r.steps.push(make("recovery", 60, "off")); render(); return changed(); }
    show();
  });
  show();
  return box;
}

// --- Liste und Hinzufügen

function make(kind, seconds, goal) {
  const s = { kind, duration: seconds, low: 0, high: 0 };
  if (goal === "ramp") {
    const r = hasTargets(w.sport) && inTarget(goals(kind)[0][1], w.target);
    if (r) [s.low, s.high] = r;
  } else if (hasTargets(w.sport)) setGoal(s, goal);
  return s;
}

const ADD = {
  warmup: () => make("warmup", hasTargets(w.sport) ? 600 : 300, "ramp"),
  steady: () => make("steady", 1200, "endu"),
  repeat: () => ({ kind: "repeat", count: w.sport === "swim" ? 8 : 4, steps: w.sport === "swim"
    ? [make("interval", 90, "thr"), make("recovery", 20, "off")] : [make("interval", 240, "vo2"), make("recovery", 180, "off")] }),
  cooldown: () => make("cooldown", hasTargets(w.sport) ? 600 : 300, "ramp"),
};

function add(kind) {
  const steps = w.steps, last = steps.at(-1);
  if (kind === "warmup") steps.unshift(ADD.warmup());
  else if (kind === "cooldown" || last?.kind !== "cooldown") steps.push(ADD[kind]());
  else steps.splice(-1, 0, ADD[kind]());  // vor dem Ausfahren einfügen
  render();
  changed();
}

export function render() {
  w.steps.flatMap((s) => (s.kind === "repeat" ? s.steps : [s])).forEach((s) => (hasTargets(w.sport) ? fitTime(s) : delete s.distance));
  const box = $("#steps"), flat = !hasTargets(w.sport);
  const shown = onlyFrame ? w.steps.filter((s) => ["warmup", "cooldown"].includes(s.kind)) : w.steps;
  box.replaceChildren(...shown.map((s) => (s.kind === "repeat" ? repeatBlock(s) : stepRow(s, w.steps, !onlyFrame && w.steps.length > 1))));
  const label = (k) => `${icon("plus")}${kindLabel(k, w.sport)}`;
  $("#add-steps").innerHTML = [
    w.steps[0]?.kind === "warmup" ? "" : `<button type="button" class="small" data-add="warmup">${label("warmup")}</button>`,
    onlyFrame ? "" : `<button type="button" class="small" data-add="steady">${flat ? `${icon("plus")}Dauer` : label("steady")}</button>`,
    flat ? "" : `<button type="button" class="small" data-add="repeat">${icon("plus")}Intervalle</button>`,
    w.steps.at(-1)?.kind === "cooldown" ? "" : `<button type="button" class="small" data-add="cooldown">${label("cooldown")}</button>`,
  ].join("");
}

// frame: nur Aufwärmen und Ausklang zeigen, die Dauer kommt aus dem Zirkel
export function openSteps(workout, onChange, frame = false) {
  [w, changed, onlyFrame] = [workout, onChange, frame];
  render();
}

export function bindSteps() {
  $("#add-steps").onclick = (e) => { const b = e.target.closest("[data-add]"); if (b) add(b.dataset.add); };
}
