"""Eingabemodelle der API (Pydantic). FastAPI prüft damit jede Anfrage, bevor eine Route sie sieht."""
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from . import plan_import, zones
from .db import MAIN_SPORTS
from .races import DISTANCES
from .sync import TARGETS
from .workouts import SPORTS



def _iso(value: str) -> str:
    date.fromisoformat(value)  # ValueError → 422 mit Feldname
    return value


IsoDate = Annotated[str, AfterValidator(_iso)]  # JJJJ-MM-TT, als Text gespeichert

# --- Workouts ----------------------------------------------------------------


class WorkoutIn(BaseModel):
    id: int | None = None
    date: IsoDate
    sport: str = "ride"
    name: str = "Workout"
    description: str = ""
    target: str = "power"
    template: str = ""
    steps: list[dict] = []
    status: str = "planned"
    actual_tss: float | None = None
    rpe: float | None = None     # Anstrengung 0–10 (nach der Einheit)
    feel: int | None = None      # Befinden 1–5
    note: str = ""
    circuit: dict | None = None  # Zirkel-Timer: work/rest/round_rest (s), rounds, exercises
    targets: list[str] | None = None  # nur für die Anfrage: Geräte, auf denen es stehen soll (None = Auto-Sync)

    @field_validator("steps")
    @classmethod
    def _valid_steps(cls, value: list[dict]) -> list[dict]:
        """Wie beim Plan-Import prüfen – ein Schritt ohne Dauer oder mit low: null legte sonst den Kalender lahm."""
        return plan_import.parse_steps(value, "Workout", strict=False) if value else []


class CopyIn(BaseModel):
    """Workout auf andere Tage kopieren (JJJJ-MM-TT)."""
    dates: Annotated[list[date], Field(min_length=1, max_length=60)]


class CopyWeekIn(BaseModel):
    """Alle Workouts der Woche von `source` in die Woche von `target` kopieren (beliebiger Tag der Woche)."""
    source: date
    target: date


class LibraryIn(BaseModel):
    """Eigene Vorlage: aus einem gespeicherten Workout (workout_id) oder aus dem Editor (workout). id: vorhandene ändern."""
    id: int | None = None
    workout_id: int | None = None
    workout: dict | None = None
    name: str = ""

    @field_validator("workout")
    @classmethod
    def _valid_steps(cls, value):
        if value and value.get("steps"):
            value = {**value, "steps": plan_import.parse_steps(value["steps"], "Workout", strict=False)}
        return value


class ApplyLibraryIn(BaseModel):
    date: date


class FeedbackIn(BaseModel):
    rpe: float | None = None
    feel: int | None = None
    note: str = ""
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None  # None = unverändert, "" = ursprünglicher Name


class PlanLinkIn(BaseModel):
    workout_id: int | None = None  # None = automatisch erkennen, 0 = gehört zu keinem Workout


class SyncIn(BaseModel):
    targets: list[str]


class BulkSyncIn(BaseModel):
    target: str
    days: int = 120       # ab heute
    resend: bool = False  # auch schon übertragene erneut senden (Kalender: fehlende/kaputte Termine reparieren)


# --- Plan-Import -------------------------------------------------------------


class PlanIn(BaseModel):
    plan: dict
    start: str | None = None  # Montag der 1. Woche; überschreibt "start" im Plan
    replace: bool = False     # geplante (nicht erledigte) Workouts im Zeitraum vorher löschen


class PromptIn(BaseModel):
    start: str = ""
    weeks: int = 4
    notes: str = ""


# --- Wettkämpfe, Konflikte, Ziele -------------------------------------------


class ApplyConflictsIn(BaseModel):
    workout_ids: list[int]


class RaceIn(BaseModel):
    id: int | None = None
    name: str
    date: IsoDate
    priority: str = "B"       # B = Mini-Taper + Erholung, C = durchtrainieren
    race_type: str = "other"  # Schlüssel aus races.DISTANCES (z. B. run_marathon, half) → Taper/Erholung


class IllnessIn(BaseModel):
    start: IsoDate
    end: IsoDate | None = None  # letzter Krankheitstag; None = noch krank
    fever: bool = False         # nur mit end: Fieber oder Gliederschmerzen → längerer Wiedereinstieg
    easy: bool = True           # nur mit end: Trainings im Wiedereinstieg anpassen


class RecoveredIn(BaseModel):
    end: IsoDate
    fever: bool = False
    easy: bool = True


class GoalIn(BaseModel):
    id: int | None = None
    name: str = ""
    sport: str = "all"     # all | swim | ride | run | row | strength | mobility
    metric: str = "hours"  # hours | km
    period: str = "week"   # week | month | year | custom
    target: float
    start: str = ""        # nur bei period = custom
    end: str = ""


# --- Einrichtung & Einstellungen --------------------------------------------


class ManualActivityIn(BaseModel):
    """Einheit von Hand eintragen (ohne Uhr). TSS aus Puls, sonst aus der Anstrengung."""
    date: IsoDate
    sport: Literal[SPORTS]
    minutes: Annotated[float, Field(gt=0, le=24 * 60)]
    name: str = ""
    time: Annotated[str, Field(pattern=r"^$|^([01]\d|2[0-3]):[0-5]\d$")] = ""  # HH:MM, optional
    km: Annotated[float, Field(ge=0, le=1000)] | None = None
    avg_hr: Annotated[float, Field(ge=30, le=250)] | None = None
    rpe: Annotated[float, Field(ge=0, le=10)] | None = None
    feel: Annotated[int, Field(ge=1, le=5)] | None = None
    note: str = ""


Positive = Annotated[float, Field(gt=0)]


class ZoneResult(BaseModel):
    """Ein Ergebnis über eine Strecke (Wettkampf oder Test)."""
    meters: Annotated[float, Field(gt=0, le=1_000_000)]
    seconds: Annotated[float, Field(gt=0, le=7 * 24 * 3600)]
    label: str = ""
    off: bool = False  # abgewählt: wird gemerkt, rechnet aber nicht mit


class ZoneResults(BaseModel):
    results: list[ZoneResult] = []


class RideZoneIn(BaseModel):
    ftp: Positive | None = None         # bekannte FTP
    p20: Positive | None = None         # Ø Watt im 20-min-Test
    ramp: Positive | None = None        # beste Minute im Rampentest
    p12: Positive | None = None         # 12-min-Test nach 1 min Sprint und 20 min locker: Ø Watt der 12 min …
    p1: Positive | None = None          # … und der Sprint-Minute
    cp_short: Positive | None = None    # zwei Ausbelastungen für Critical Power
    cp_short_min: Positive | None = None
    cp_long: Positive | None = None
    cp_long_min: Positive | None = None
    use_own: bool = True                # Schätzungen aus der eigenen Leistungskurve einbeziehen


def _limits(key: str):
    lo, hi = zones.THRESHOLD_LIMITS[key]
    return Field(ge=lo, le=hi)


class HeartZoneIn(BaseModel):
    max_hr: Annotated[float, _limits("max_hr")] | None = None
    lthr_run: Annotated[float, _limits("lthr_run")] | None = None
    lthr_ride: Annotated[float, _limits("lthr_ride")] | None = None
    lthr_row: Annotated[float, _limits("lthr_row")] | None = None


class Vo2In(BaseModel):
    sex: Literal["m", "f"] | None = None          # für Concept2-Formel (Rudern) und Herzfrequenz-Verhältnis
    weight: Annotated[float, Field(ge=25, le=250)] | None = None
    rest_hr: Annotated[float, Field(ge=25, le=120)] | None = None
    cooper_m: Annotated[float, Field(ge=500, le=6000)] | None = None  # Strecke im 12-min-Lauf
    p5: Positive | None = None                     # 5-min-Leistung (W)
    # seit Jahren mind. 4-mal pro Woche Rudern (Concept2), None = unbekannt. Hieß row_trained und war mit „ja“ vorbelegt –
    # gespeicherte alte Werte sind deshalb keine Antwort und zählen nicht
    row_experienced: bool | None = None


class FtpTestDecisionIn(BaseModel):
    accept: bool


class NoticeSeenIn(BaseModel):
    confirm: list[str] = []  # vermutete Standardwerte, die als eigene Werte gelten sollen


class ZonesIn(BaseModel):
    run: ZoneResults = ZoneResults()
    ride: RideZoneIn = RideZoneIn()
    swim: ZoneResults = ZoneResults()
    row: ZoneResults = ZoneResults()
    hr: HeartZoneIn = HeartZoneIn()
    vo2: Vo2In = Vo2In()
    save: bool = True  # Eingaben merken (Einstellung zone_inputs)


class IntervalsSetupIn(BaseModel):
    api_key: str
    athlete_id: str


class SetupEstimateIn(BaseModel):
    """Einrichtung: Startwerte aus Alter, Geschlecht und Niveau – alles optional."""
    birth_year: Annotated[int, Field(ge=1900, le=2100)] | None = None
    sex: Literal["", "m", "f"] = ""
    level: Literal[("", *zones.LEVELS)] = ""
    weight: Annotated[float, Field(ge=25, le=250)] | None = None


class GarminLoginIn(BaseModel):
    email: str = ""
    password: str = ""
    code: str = ""  # MFA-Code im zweiten Schritt


class LoginIn(BaseModel):
    name: str = Field(max_length=100)
    password: str = Field(max_length=200)


class NewPasswordIn(BaseModel):
    token: str = Field(max_length=200)  # aus dem Einmal-Link
    password: str = Field(max_length=200)


Number = Annotated[int | float, Field(ge=0)]  # int bleibt int (FTP 250, nicht 250.0)


class PatternSlot(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["recovery", "easy", "hard", "long"]
    sport: Literal[SPORTS]


class HoursEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: str  # Montag, ab dem der Wert gilt; "" = von Anfang an
    hours: Number

    @field_validator("start")
    @classmethod
    def _iso_or_empty(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)
        return value


class ThresholdMetaIn(BaseModel):
    """Herkunft einer Schwelle; das Datum setzt der Server."""
    model_config = ConfigDict(extra="ignore")
    source: Literal[tuple(zones.SOURCES)]


class SettingsIn(BaseModel):
    """Teil-Update der Einstellungen: nur mitgeschickte Felder werden gespeichert (model_dump(exclude_unset=True)).

    Der Vorgabewert None wird nicht geprüft und steht nur für „nicht mitgeschickt“ – ein ausdrückliches null wird
    abgelehnt, außer bei den Schwellen: dort heißt null „unbekannt“. Schwellen außerhalb der harten Grenzen
    (zones.THRESHOLD_LIMITS) sind Tippfehler → 422. Felder müssen zu db.DEFAULT_SETTINGS passen (Test:
    test_settings_model_matches_defaults)."""
    model_config = ConfigDict(extra="forbid")

    ftp: Annotated[int | float, _limits("ftp")] | None = None
    lthr_run: Annotated[int | float, _limits("lthr_run")] | None = None
    lthr_ride: Annotated[int | float, _limits("lthr_ride")] | None = None
    max_hr: Annotated[int | float, _limits("max_hr")] | None = None
    threshold_pace: Annotated[int | float, _limits("threshold_pace")] | None = None
    css: Annotated[int | float, _limits("css")] | None = None
    row_pace: Annotated[int | float, _limits("row_pace")] | None = None
    lthr_row: Annotated[int | float, _limits("lthr_row")] | None = None
    threshold_meta: dict[Literal[zones.THRESHOLD_KEYS], ThresholdMetaIn] = None
    threshold_history: dict = None  # setzt der Server (db.save_settings); Wiederherstellen aus einer Sicherung
    birth_year: Annotated[int, Field(ge=0, le=2100)] = None
    sex: Literal["", "m", "f"] = None
    level: Literal[("", *zones.LEVELS)] = None
    main_sport: Literal[tuple(MAIN_SPORTS)] = None
    watch_platform: Literal["", "garmin", "polar", "suunto", "coros", "wahoo", "other", "none"] = None
    intervals_api_key: str = None
    intervals_athlete_id: str = None
    suggestions: bool = None
    heat_training: bool = None
    zwift_dir: str = None
    race_type: Literal[tuple(DISTANCES)] = None
    goal_name: str = None
    goal_date: str = None
    week_hours: Number = None
    week_hours_history: list[HoursEntry] = None
    recovery_every: Annotated[int, Field(ge=0)] = None
    cycle_start: str = None
    taper_weeks: Annotated[int, Field(ge=0)] = None
    auto_sync: list[Literal[tuple(TARGETS)]] = None
    mac_calendar: str = None
    garmin_profile: bool = None
    garmin_profile_at: str = None
    css_garmin_seen: str = None
    garmin_seen: dict = None
    intervals_seen: dict = None
    notice_seen: str = None
    tour_seen: str = None
    target_ctl: Number = None
    weight: Number = None
    sweat_rate: Number = None
    plant_based: bool = None
    own_spacing_rules: bool = None
    setup_done: bool = None
    calendar_ics: list[str] = None
    availability: str = None
    race_plan: dict = None
    zone_inputs: dict = None
    analysis_filter: dict = None
    background: Literal["", "bergsee", "bergketten", "winterstrasse", "kueste", "abendsonne"] = None
    week_pattern: dict[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"], list[PatternSlot]] = None

    @field_validator("goal_date", "cycle_start", "tour_seen")
    @classmethod
    def _iso_date_or_empty(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)  # ValueError → 422 mit Feldname
        return value
