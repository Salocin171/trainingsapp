// Formatierung von Datum, Dauer, Tempo und HTML-sicherer Text.

export const escapeHtml = (text) =>
  String(text ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

export const sportColor = (sport) => getComputedStyle(document.documentElement).getPropertyValue(`--${sport || "other"}`).trim();

// Reines Datum mittags lesen: "2026-11-03" allein gilt als UTC und zeigt westlich davon den Vortag
export const fmtDate = (iso, opts = { day: "2-digit", month: "2-digit" }) =>
  new Date(/^\d{4}-\d\d-\d\d$/.test(iso) ? `${iso}T12:00` : iso).toLocaleDateString("de-DE", opts);
export const fmtNum = (n) => String(n).replace(".", ",");
export const fmtHours = (h) => `${fmtNum(Math.round(h * 10) / 10)} h`;

export const isoWeek = (iso) => {
  const d = new Date(iso);
  d.setUTCDate(d.getUTCDate() + 4 - (d.getUTCDay() || 7));
  return Math.ceil(((d - new Date(Date.UTC(d.getUTCFullYear(), 0, 1))) / 86400000 + 1) / 7);
};

// Dauer als „1:05 h“ bzw. „45 min“
export const fmtMin = (sec) => {
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return h ? `${h}:${String(m).padStart(2, "0")} h` : `${m} min`;
};

// Uhr: „1:02:03“ bzw. „4:05“
export const fmtTime = (seconds) => {
  const sec = Math.round(seconds);  // erst runden, sonst entsteht z. B. "3:60"
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
};

// Dauer der Leistungskurve: „5 s“, „20 min“, „1 h“
export const fmtDuration = (d) => (d < 60 ? `${d} s` : d < 3600 ? `${d / 60} min` : `${d / 3600} h`);

// Tempo nur als m:ss („5:00“) – „300“ wäre sonst 300 min = 5 h/km. Leer → null (unbekannt), ungültig → NaN
export const paceToSec = (txt) => {
  const m = String(txt ?? "").trim().match(/^(\d{1,2}):([0-5]\d)$/);
  if (!String(txt ?? "").trim()) return null;
  return m ? Number(m[1]) * 60 + Number(m[2]) : NaN;
};

export const secToPace = (sec) => {
  if (sec == null || Number.isNaN(sec)) return "";
  const t = Math.round(sec);  // erst runden, sonst entsteht z. B. "3:60"
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};

export const todayIso = () => new Date().toLocaleDateString("sv-SE");  // JJJJ-MM-TT in lokaler Zeit
