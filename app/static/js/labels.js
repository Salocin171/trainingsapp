// Bezeichnungen und feste Zuordnungen der Oberfläche.

export const SPORT_LABEL = {
  swim: "Schwimmen", ride: "Rad", run: "Laufen", row: "Rudern", strength: "Stabi / Kraft", mobility: "Dehnen / Yoga",
  other: "Sonstiges",
};
export const sportVar = (sport) => `var(--${sport})`;
// Schwerpunkt (Einstellung main_sport) → Sportarten, die die App plant und deren Schwellen sie braucht (Kraft: keine)
export const MAIN_SPORT_SPORTS = { triathlon: ["swim", "ride", "run"], run: ["run"], ride: ["ride"], swim: ["swim"], row: ["row"], strength: ["strength"] };
// Wettkampfarten je Schwerpunkt (Gruppen aus races.DISTANCES)
export const RACE_GROUP = { triathlon: "tri", run: "run", ride: "ride", row: "row", swim: "other", strength: "other" };
// Uhr / Radcomputer → wie die Einheiten in die App kommen
export const PLATFORMS = {
  garmin: { label: "Garmin", via: "direkt verbunden" },
  polar: { label: "Polar", via: "über intervals.icu" },
  suunto: { label: "Suunto", via: "über intervals.icu" },
  coros: { label: "Coros", via: "über intervals.icu" },
  wahoo: { label: "Wahoo", via: "über intervals.icu" },
  other: { label: "Andere Uhr oder App", via: "Datei hochladen" },
  none: { label: "Keine Uhr", via: "von Hand eintragen" },
};
// Schritte eines Workouts, Anfang und Ende heißen je Sportart anders
const KIND_LABEL = { steady: "Gleichmäßig", interval: "Belastung", recovery: "Pause" };
const FRAME_LABEL = { ride: ["Einfahren", "Ausfahren"], run: ["Einlaufen", "Auslaufen"], swim: ["Einschwimmen", "Ausschwimmen"], row: ["Einrudern", "Ausrudern"] };
export const kindLabel = (kind, sport) => KIND_LABEL[kind] || (FRAME_LABEL[sport] || ["Aufwärmen", "Ausklang"])[kind === "warmup" ? 0 : 1];
export const SUGGESTION_LABEL = { rest: "Ruhetag", race: "Wettkampf" };
export const WEEKDAYS = [["mon", "Mo"], ["tue", "Di"], ["wed", "Mi"], ["thu", "Do"], ["fri", "Fr"], ["sat", "Sa"], ["sun", "So"]];
export const SLOT_TYPES = { recovery: "Regeneration", easy: "Locker", hard: "Hart", long: "Lang" };

export const DEFAULT_TARGET = { ride: "power", run: "pace", swim: "pace", row: "pace" };
// Schwellenfelder in Einstellungen und Einrichtung (Zahlen bzw. Tempo als m:ss)
export const NUMBER_THRESHOLDS = ["max_hr", "ftp", "lthr_ride", "lthr_run", "lthr_row"];
export const PACE_THRESHOLDS = ["threshold_pace", "css", "row_pace"];
// Ziel je Schritt (überschreibt das Ziel des Workouts): kurze Namen für die Auswahl im Schritt
export const TARGET_SHORT = { power: "Watt", pace: "Pace", hr: "Puls" };
// Laufen ohne Watt: die App kennt keine Lauf-Schwellenleistung (Rad-FTP passt nicht)
export const TARGETS_FOR = { ride: ["power", "hr"], run: ["pace", "hr"], swim: ["pace", "hr"], row: ["pace", "hr"] };

// Anstrengung (modifizierte Borg-Skala 0–10, wie TrainingPeaks) und Befinden 1–5
export const RPE_LABEL = ["Ruhe", "sehr, sehr leicht", "leicht", "moderat", "etwas schwer", "schwer", "schwer+",
  "sehr schwer", "sehr schwer+", "extrem schwer", "maximal"];
export const FEEL_LABEL = { 1: "😫 sehr schlecht", 2: "🙁 schlecht", 3: "😐 normal", 4: "🙂 gut", 5: "💪 sehr gut" };
export const COMPLIANCE_LABEL = { green: "im Plan", yellow: "etwas daneben", orange: "deutlich daneben", red: "verpasst" };

export const ZONE_COLORS = [1, 2, 3, 4, 5].map((z) => `var(--z${z})`);  // Pulszone 1–5
// Trainingstage nach Dauer: bis zu so vielen Sekunden, Farben --heat-1 bis --heat-4
export const HEAT = [[1800, "bis 30 min"], [3600, "30–60 min"], [7200, "1–2 h"], [Infinity, "über 2 h"]];
export const LEVELS = [["easy", "locker"], ["moderate", "mittel"], ["hard", "hart"]];  // Farbe: var(--easy) usw.
export const TIMER_SPORTS = ["strength", "mobility", "other"];  // Sportarten mit Zirkel-Timer
