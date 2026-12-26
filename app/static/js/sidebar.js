// Seitenleiste: laufende Woche, aktueller Block, Form (CTL/ATL/TSB), Ziele, Konflikte und Vorschläge. Dazu der Kopf (season.js).
import { $, api, dataChanged, reportSync, state, toast, withBusy } from "./core.js";
import { refetchEvents, setBlockColor, setCycleStart, updateCalendarSize } from "./calendar.js";
import { escapeHtml, fmtDate, fmtHours, fmtMin, fmtNum, isoWeek, signed } from "./format.js";
import { renderGoals } from "./goals.js";
import { icon } from "./icons.js";
import { renderIllness } from "./illness.js";
import { SPORT_LABEL, SUGGESTION_LABEL } from "./labels.js";
import { renderSeason } from "./season.js";
import { workoutStats } from "./workout.js";

export function initSidebarToggle() {
  const apply = (hidden) => {
    document.body.classList.toggle("no-aside", hidden);
    $("#btn-sidebar").setAttribute("aria-pressed", String(!hidden));
    updateCalendarSize();
  };
  try { apply(localStorage.getItem("sidebarHidden") === "1"); } catch { /* egal */ }
  $("#btn-sidebar").onclick = () => {
    const hidden = !document.body.classList.contains("no-aside");
    apply(hidden);
    try { localStorage.setItem("sidebarHidden", hidden ? "1" : "0"); } catch { /* egal */ }
  };
}

export async function refreshSidebar() {
  const [rec, series, weeks, goals, clashes, season] = await Promise.all([
    api("/api/recommendations"), api("/api/load?days=90"), api("/api/weeks"), api("/api/goals"), api("/api/conflicts"), api("/api/season"),
  ]);
  renderConflicts(clashes);
  const st = rec.status;
  renderIllness(st.illness);
  renderSeason(season, st);
  $("#m-ctl").textContent = Math.round(st.ctl);
  $("#m-atl").textContent = Math.round(st.atl);
  $("#m-tsb").textContent = signed(st.tsb);
  $("#m-form").innerHTML = `<b>${escapeHtml(st.form)}</b><br>Fitness ${signed(st.ramp, 1)} in den letzten 7 Tagen`;
  $("#warnings").innerHTML = st.warnings.map((w) => `<li class="warn">${icon("warn")}${escapeHtml(w)}</li>`).join("")
    + st.hints.map((h) => `<li>${escapeHtml(h)}</li>`).join("");
  drawLoadChart(series);
  renderBlock(st);
  renderWeeks(weeks);
  renderGoals(goals);
  // Vorschläge abgeschaltet (Einstellungen → Vorschläge): Karte weg, im Kalender erscheint nichts
  $("#suggestions-card").hidden = rec.suggestions === false;
  renderSuggestions(rec.days);
  refetchEvents();
}

// Aktueller Block und Position im Belastungszyklus
function renderBlock(st) {
  const w = st.week;
  const start = w.cycle_week ? new Date(`${w.week_start}T00:00`) : null;
  start?.setDate(start.getDate() - (w.cycle_week - 1) * 7);
  setCycleStart(start?.toLocaleDateString("sv-SE") || null);
  $("#block-title").textContent = w.block_week ? `${w.block_name}, Woche ${w.block_week} von ${w.block_weeks}` : w.block_name;

  let cycle = "";
  if (w.cycle_len && w.cycle_week) {
    cycle = Array.from({ length: w.cycle_len }, (_, i) => {
      const n = i + 1, recovery = n === w.cycle_len && (w.recovery || w.cycle_week !== w.cycle_len);
      return `<span class="${recovery ? "rec" : "load"} ${n === w.cycle_week ? "now" : ""}"
        title="${recovery ? "Entlastungswoche" : `Belastungswoche ${n}`}">${recovery ? "E" : `B${n}`}</span>`;
    }).join("");
    if (w.cycle_no) cycle = `<b class="cyc-name">Block ${w.cycle_no}</b>${cycle}`;
  }
  $("#cycle").innerHTML = cycle;
  setBlockColor($("#cycle"), { ...w, prelude: Boolean(w.cycle_starts) });

  let info = w.recovery ? "Entlastungswoche: Umfang runter, Intensität raus"
    : w.cycle_week === w.cycle_len ? `Belastungswoche ${w.cycle_week}, die letzte vor dem Tapering`
    : w.cycle_week ? `Belastungswoche ${w.cycle_week} von ${w.cycle_len - 1}` : "";
  if (w.block === "taper") info = w.race_week ? "Rennwoche" : `Tapering, noch ${w.weeks_to_race} Wochen`;
  if (w.cycle_starts) info = `Vorlauf, der Belastungsrhythmus startet am ${fmtDate(w.cycle_starts)}`;
  const more = [st.next_recovery && !w.recovery ? `nächste Entlastung ab ${fmtDate(st.next_recovery)}` : "",
    w.heat ? `${w.heat_sessions}× Hitzetraining` : ""].filter(Boolean).join(", ");
  $("#block-week").textContent = [info, more].filter(Boolean).join(", ");
  $("#block-focus").textContent = `Fokus: ${w.focus}`;
  const p = st.ctl_plan;
  const riskLabel = { low: "niedriges Risiko", medium: "mittleres Risiko", high: "hohes Risiko" };
  $("#ctl-plan").innerHTML = !p ? "" : p.weeks
    ? `<b>Ziel-CTL ${p.target}</b> bis ${fmtDate(p.taper_start)}: CTL ${Math.round(p.ctl)} → ${signed(p.ramp, 1)}/Woche
       <span class="risk-${p.risk}">(${riskLabel[p.risk]})</span> · nötig ≈ ${p.weekly_tss} TSS bzw. ${fmtHours(p.weekly_hours)} pro Woche
       (eingestellt: ${fmtHours(state.settings.week_hours)})`
    : `Ziel-CTL ${p.target}: Tapering hat begonnen.`;
}

// Laufende Woche groß, darunter die letzten Wochen als kleine Säulen: gefüllt = erledigt, hell = geplant, Strich = Soll
function renderWeeks(weeks) {
  const max = Math.max(1, ...weeks.map((w) => Math.max(w.target_hours, w.done_hours + w.planned_hours)));
  const pct = (h) => (h / max) * 100;
  $("#weeks").innerHTML = weeks.map((w, i) => {
    const text = `KW ${isoWeek(w.week_start)}: ${fmtHours(w.done_hours)} erledigt${w.planned_hours ? `, ${fmtHours(w.planned_hours)} geplant` : ""}, Soll ${fmtHours(w.target_hours)}`
      + ` (${w.cycle_no ? `Block ${w.cycle_no}, ` : ""}${w.block_name}${w.recovery ? ", Entlastung" : ""})`;
    return `<div class="week ${w.current ? "current" : ""} ${i > 0 && w.cycle_week === 1 ? "cycle-start" : ""}" data-blk="${w.block}"
      data-wk="${w.recovery ? "rec" : "load"}" ${w.cycle_color != null ? `data-cyc="${w.cycle_color}"` : ""} role="img" aria-label="${escapeHtml(text)}" title="${escapeHtml(text)}">
      <div class="col"><span class="planned" style="height:${pct(w.planned_hours)}%"></span><span class="done" style="height:${pct(w.done_hours)}%"></span><i style="bottom:${pct(w.target_hours)}%"></i></div>
      <span class="wk">${isoWeek(w.week_start)}</span></div>`;
  }).join("");
  const current = weeks.find((w) => w.current);
  if (!current) return;
  const total = current.done_hours + current.planned_hours, goal = Math.max(current.target_hours, total, 0.1);
  $("#week-now").innerHTML = `<p><b>${fmtNum(Math.round(total * 10) / 10)}</b> von ${fmtHours(current.target_hours)}</p>
    <div class="bar"><span class="done" style="width:${(current.done_hours / goal) * 100}%"></span><span class="planned" style="width:${(current.planned_hours / goal) * 100}%"></span></div>
    <p class="muted small">${fmtHours(current.done_hours)} erledigt${current.planned_hours ? `, ${fmtHours(current.planned_hours)} geplant` : ""}</p>`;
  const order = Object.keys(SPORT_LABEL);
  $("#week-sports").innerHTML = Object.entries(current.by_sport)
    .sort(([a], [b]) => order.indexOf(a) - order.indexOf(b))
    .map(([sport, v]) => `<span class="sport-${sport}" title="${SPORT_LABEL[sport] || escapeHtml(sport)}">${icon(sport, SPORT_LABEL[sport] || escapeHtml(sport))}${fmtHours(v.done + v.planned)}</span>`)
    .join("");
}

// Geplante Workouts, die nicht zu Taper/Erholung eines Wettkampfs passen
function renderConflicts(list) {
  state.conflicts = list;
  $("#conflicts-card").hidden = !list.length;
  $("#btn-fix-all").hidden = list.length < 2;
  const day = (iso) => fmtDate(iso, { weekday: "short", day: "2-digit", month: "2-digit" });
  $("#conflicts").innerHTML = list.map((c) => {
    const p = c.proposal;
    const change = c.action === "delete" ? "entfernen"
      : `→ ${p.sport !== c.sport ? `${SPORT_LABEL[p.sport]}: ` : ""}${escapeHtml(p.name.replace(/ \(statt .*\)$/, ""))} ${fmtMin(p.duration)}`;
    return `<li>
      <div><div class="sname sport-${c.sport}">${icon(c.sport)}${day(c.date)} · ${escapeHtml(c.name)} (${c.minutes} min)</div>
        <div class="sreason">${c.race.priority}-Wettkampf ${escapeHtml(c.race.name)} · ${escapeHtml(c.phase)}: ${escapeHtml(c.problem)}<br><b>Vorschlag: ${change}</b></div></div>
      <button class="small" data-fix="${c.workout_id}">Anpassen</button>
    </li>`;
  }).join("");
}

async function fixConflicts(ids) {
  const res = await api("/api/conflicts/apply", { method: "POST", body: { workout_ids: ids } });
  toast(`${res.applied.length} Workout(s) angepasst` + (res.errors.length ? ` – Probleme: ${res.errors.join(" | ")}` : ""),
    res.errors.length ? 10000 : 4000);
  dataChanged();
}

function renderSuggestions(days) {
  state.suggestions = days;
  let lastDate = null;
  $("#suggestions").innerHTML = days.length
    ? days.map((s, i) => {
        const w = s.workout;
        const title = w ? w.name : SUGGESTION_LABEL[s.kind] || s.kind;
        const meta = w ? `${SPORT_LABEL[w.sport]} · ${fmtMin(workoutStats(w).duration)} · ${Math.round(s.tss)} TSS` : "";
        const mark = icon(w ? w.sport : s.kind === "race" ? "flag" : "rest");
        const first = s.date !== lastDate;
        lastDate = s.date;
        return `<li class="${first ? "first" : ""}">
          <span class="sday">${first ? s.weekday : ""}</span>
          <div><div class="sname sport-${w?.sport || "other"}">${mark}${escapeHtml(title)}</div>
            <div class="sreason">${meta}${meta ? "<br>" : ""}${s.reasons.map(escapeHtml).join(" · ")}</div></div>
          ${w ? `<button class="small icon" data-accept="${i}" title="In den Kalender übernehmen" aria-label="${escapeHtml(title)} übernehmen">${icon("plus")}</button>` : ""}
        </li>`;
      }).join("")
    : `<li class="muted">${state.illness?.current ? "Solange du krank bist, schlägt die App nichts vor." : "Die nächsten 7 Tage sind bereits verplant."}</li>`;
}

function drawLoadChart(series) {
  const svg = $("#load-chart");
  if (!series.length) return (svg.innerHTML = "");
  const W = 320, H = 90;
  const values = series.flatMap((d) => [d.ctl, d.atl, d.tsb]);
  const max = Math.max(10, ...values), min = Math.min(-10, ...values);
  const y = (v) => H - ((v - min) / (max - min)) * H;
  const x = (i) => (i / Math.max(1, series.length - 1)) * W;
  const line = (key, color) =>
    `<polyline fill="none" stroke="${color}" stroke-width="1.6" points="${series.map((d, i) => `${x(i)},${y(d[key])}`).join(" ")}"/>`;
  svg.innerHTML =
    `<line x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}" stroke="var(--border)"/>` +
    line("tsb", "var(--tsb)") + line("atl", "var(--atl)") + line("ctl", "var(--ctl)");
}

export async function acceptSuggestion(s) {
  reportSync(await api("/api/workouts", { method: "POST", body: { ...s.workout, date: s.date } }));
}

export function bindSidebar() {
  $("#suggestions").onclick = (e) => {
    const b = e.target.closest("[data-accept]");
    if (b) withBusy(b, () => acceptSuggestion(state.suggestions[b.dataset.accept]))();
  };
  $("#btn-accept-all").onclick = withBusy($("#btn-accept-all"), async () => {
    try {
      for (const s of state.suggestions.filter((s) => s.workout)) {
        await api("/api/workouts", { method: "POST", body: { ...s.workout, date: s.date } });
      }
      toast("Vorschläge in den Kalender übernommen");
    } finally {
      dataChanged();  // auch nach einem Fehler: die schon übernommenen erscheinen im Kalender
    }
  });
  $("#conflicts").onclick = (e) => {
    const id = e.target.dataset.fix;
    if (id) withBusy(e.target, () => fixConflicts([Number(id)]))();
  };
  $("#btn-fix-all").onclick = withBusy($("#btn-fix-all"), async () => {
    if (!confirm(`${state.conflicts.length} Workouts wie vorgeschlagen anpassen? Bereits übertragene Workouts werden auch auf den Geräten geändert.`)) return;
    await fixConflicts(state.conflicts.map((c) => c.workout_id));
  });
}
