# Funktionen im Detail

Wie die App rechnet und was die einzelnen Teile der Oberfläche tun. Kurzfassung in der [README](../README.md).

## Oberfläche

- **Kopf**: Über dem Kalender steht die Saison als Bergkette ([`season.js`](../app/static/js/season.js), Daten
  `/api/season`): vorn die Fitness, dahinter die Ermüdung, bis heute aus den Einheiten, danach fortgeschrieben bis zum
  Wettkampf – mit den geplanten Workouts, in Wochen ohne Plan mit den Soll-Stunden der Saisonplanung. Die Sonne steht auf
  dem heutigen Tag, Fahnen auf den Wettkämpfen, unten die Blöcke. Ohne Wettkampf reicht der Blick 8 Wochen voraus.
- **Menü Mehr** (oben rechts **…**, auf dem Handy unten): Aktivitäten, Plan importieren, Krankheit, Hintergrund,
  Einstellungen, Hilfe.
- **Hintergrund**: der Himmel zur Tageszeit oder eines von fünf Fotos. Urheber und Lizenzen von Fotos, Schrift und
  Symbolen stehen in [`LIZENZEN.md`](../app/static/LIZENZEN.md).
- **Einführung nach Updates** ([`tour.js`](../app/static/js/tour.js)): führt einmal durch das Neue, direkt an den Stellen in
  der App. Gemerkt wird der Tag der letzten gesehenen Neuerung (`tour_seen`); neue Nutzer beginnen mit dem Tag ihrer
  Einrichtung und sehen nur, was später dazukommt. Neues vorstellen: Schritt mit dem Tag der Veröffentlichung unten an
  `STEPS` anhängen, immer später als der letzte. Noch einmal ansehen: *Hilfe und erste Schritte*, dort *Was ist neu?*

## Sportarten und Einrichtung

Beim ersten Start führt die **Einrichtung** in fünf Schritten durch: Sport, Uhr, Werte, Ziel, Zeiten & Autostart.
Später: *Einstellungen → Einrichtung erneut durchgehen*.

- **Schwerpunkt** (`main_sport`): Triathlon, Laufen, Radfahren, Schwimmen, Rudern oder Kraft & Fitness. Danach richten sich das Standard-Wochenmuster
  (`db.DEFAULT_PATTERNS`), welche Schwellen abgefragt werden, die Wettkampfarten in der Auswahl, der Blockfokus, die
  Hinweise im wettkampfspezifischen Block und der KI-Auftrag (Rolle, Schwellen, Zonen, typische Woche). Ein nie
  angepasstes Wochenmuster wechselt beim Umstellen mit; ein eigenes bleibt. Koppelläufe gibt es nur beim Triathlon,
  die Renntag-Planung (Analyse) ebenso.
- **Rudern** ist eine eigene Sportart: Tempo in % der Schwellengeschwindigkeit (Split pro 500 m, Einstellung
  `row_pace`), Puls in % von `lthr_row`. Weil die Leistung etwa mit der dritten Potenz der Geschwindigkeit steigt,
  liegen die Zonen enger (`templates.ZONES["row"]`) und der TSS rechnet mit (% Tempo)³ als Intensität. An Garmin geht
  Rudern als „Sonstiges“ mit Puls-Zielen, die Splits stehen in der Beschreibung; an intervals.icu als „Rowing“.
- **Ohne Wettkampf**: kein Renndatum – die App plant im Belastungsrhythmus (z. B. 3 Wochen steigern, 1 Woche
  entlasten), ohne Tapering, mit allgemeinem Fokus.
- **Uhr**: Garmin ist direkt angebunden. Polar, Suunto, Coros und Wahoo kommen über
  [intervals.icu](https://intervals.icu) (dort die Uhr verbinden, API-Key und Athleten-ID in der App eintragen). Alles
  andere als FIT-, GPX- oder TCX-Datei, oder ohne Uhr von Hand.

## Zonenrechner

Seite **Zonen** oben, auf dem Handy unter *Mehr* (oder *Einstellungen → Körper & Schwellen → Aus Wettkampfzeiten
berechnen*). Je Sportart Ergebnisse eintragen; die App schätzt die Schwelle und zeigt **Zone 2** aus dem Zonenmodell der
App, andere Modelle als Balken zum Vergleich. „Übernehmen“ schreibt den Wert mit Herkunft „Test“ in die Einstellungen –
Garmin ersetzt ihn nur noch durch einen neueren Garmin-Wert. Rechnung in [`app/zones.py`](../app/zones.py), Eingaben
werden gemerkt (`zone_inputs`).

**Ein Zonenmodell je Sportart** (`zones.ZONE_MODEL`): Zone 2 nach Watt bzw. Tempo ist Zone 2 nach Puls. Daraus kommen die
Zonen im Rechner, die Pulszonen, die Einordnung locker/mittel/hart, der Abgleich Watt/Tempo gegen Puls und die Zonen im
KI-Auftrag.

| Sportart | Zonen nach Watt bzw. Tempo (Untergrenzen Z2–Z5) | Puls in % LTHR | Quelle |
|---|---|---|---|
| Rad | 56 / 76 / 91 / 106 % FTP | 69 / 84 / 95 / 106 % | Coggan, Power Training Levels (mit Pulsspalte) |
| Laufen | 72 / 88 / 95 / 101 % der Schwellengeschwindigkeit | 82 / 90 / 95 / 100 % | Friel; Z2-Untergrenzen so, dass die Grundlage der Vorlagen Puls-Zone 2 ist (eigene Ableitung) |
| Rudern | wie Rad, in % der Schwellenleistung (Tempo³) | wie Rad | Coggan-Stufen; Puls eigene Ableitung |
| Schwimmen | 92 / 95 / 99 / 106 % der CSS-Geschwindigkeit | – (nach Tempo) | Coquelin (TrainingPeaks) |

Hart ist ein Schritt ab dem Sweet Spot der Vorlagen, mittel ab Z3 (Tempo).

- **Laufen**: VDOT nach Daniels aus jeder Zeit; mit zwei und mehr Strecken eine persönliche Ausdauerkurve (Riegel-Modell,
  Exponent aus deinen Zeiten statt pauschal 1,06) → Tempo für 60 min = Schwellentempo. Zone 2 = 72–88 % der
  Schwellengeschwindigkeit; Daniels-Easy (59–74 % VDOT) und Friel-Zone 2 (114–129 % des Schwellentempos) zum Vergleich.
  Dazu Prognosen, Daniels-Tempi, Friel-Zonen und das Ausdauerprofil. Zeiten unter 3,5 min oder über 5 h zählen nicht
  (außerhalb der Formeln) und stehen mit Grund da; unter VDOT 30 ein Hinweis, dass die Werte geschätzt sind.
  Vorschläge aus eigenen Daten: als Wettkampf markierte Garmin-Aktivitäten und die Garmin-Prognose.
- **Rad**: FTP aus bekannter FTP, 95 % des 20-min-Tests, 75 % der besten Minute im Rampentest, Critical Power aus zwei
  Ausbelastungen und der eigenen Leistungskurve (90 Tage); bei mehreren der Median. Zone 2 = Coggan-Grundlage
  (56–75 % FTP); alle Coggan-Zonen. Dazu der 12-min-Test nach 1 min Sprint und 20 min sehr locker:
  FTP = Ø 12 min − 5 % der Sprint-Minute.
- **FTP-Tests planen und erkennen**: Im Bereich Rad trägt je ein Knopf einen Test als Workout ein (20-min-Test,
  Rampentest, 3 + 12 min Critical Power, 1 + 12 min; Vorlagen `ftp_*` in `app/templates.py`). Nach dem Import erkennt
  die App einen Test am zugeordneten Test-Workout oder am Namen („FTP …“, „Ramp Test“), rechnet die FTP aus den besten
  Watt des Verlaufs und fragt, ob sie sie übernehmen soll – je Test einmal, ältere als der zuletzt entschiedene nicht mehr.
- **Schwimmen**: CSS = kritische Geschwindigkeit aus zwei oder mehr Strecken bis 30 min (klassisch 400 m und 200 m);
  längere stehen nur zum Vergleich da. Zone 2 nach Coquelin: 92–94 % der CSS-Geschwindigkeit (Grundlage der Vorlagen).
- **Rudern**: Paul's Law (+5 s pro 500 m je Verdopplung der Strecke), mit zwei Strecken der persönliche Anstieg →
  Split für 60 min. Zone 2 = 82–91 % der Schwellengeschwindigkeit (= 56–75 % der Schwellenleistung).
- **Puls**: Zonen je Sportart aus dem Zonenmodell (Rad und Rudern Z2 69–83 %, Laufen Z2 82–89 % LTHR), auch mit eigener
  LTHR fürs Rudern; ohne LTHR die Garmin-Standardzonen (Z2 60–70 % des Maximalpulses). Z5 endet am Maximalpuls.
- **VO2max** je Sportart aus mehreren Formeln: Laufen – Daniels-VDOT (aus den Laufzeiten), Cooper-Test
  ((Strecke in 12 min − 504,9) / 44,73), Garmin; Rad – FRIEND-Gleichung (1,74 · W·6,12/kg + 3,5 aus der Spitzenleistung
  im Rampentest), 5-min-Test (16,6 + 8,87 · W/kg, Sitko et al.; unterschätzt gut Trainierte), Garmin; Rudern –
  Concept2/Hagerman aus der 2000-m-Zeit (zwei Formeln je nach Trainingsstand – ohne Angabe fragt die App nach). Für alle
  Sportarten zusätzlich das Herzfrequenz-Verhältnis (15,3 · HFmax/HFRuhe, Frauen 14,5; Uth et al. 2004, Uth 2005). Für wen
  eine Formel gilt, steht unter dem Ergebnis; Werte unter 10 oder über 97 ml/kg/min zählen nicht mit und werden genannt.
  Jede Schätzung bekommt ihren Schätzfehler (6–8 %); Vorschlag = Mittelwert der Methoden an der
  Stelle, an der sich die meisten Fehlerbereiche überlappen, Ausreißer zählen nicht mit. Das Punktdiagramm zeigt jede
  Methode, das grüne Band die Übereinstimmung. Schwimmen: keine geprüfte Feldtest-Formel, daher kein Wert.

Sicherheit der Schätzung: „gut belegt“, wenn mehrere Ergebnisse gut zusammenpassen (VDOT-Streuung ≤ 1,5 bzw. FTP-Streuung
≤ 3 %), „unsicher“, wenn sie weit auseinanderliegen. Alles sind Schätzungen aus Formeln, kein Laktat- oder Spirometrietest.

## Aktivitäten ohne Garmin

Menü **Mehr** (…) → **Aktivitäten**:

- **Laden** von Garmin und/oder intervals.icu (2 Wochen, 3 Monate oder 1 Jahr).
- **Datei hochladen** (FIT, GPX, TCX; mehrere auf einmal, auch per Drag & Drop) – [`app/activity_files.py`](../app/activity_files.py).
  Sportart, Dauer (Bewegungszeit), Strecke, Puls, Leistung, Kadenz, Höhenmeter, Runden und Verlauf aus der Datei; Normalized Power aus den Messpunkten,
  falls die Datei keine mitbringt. TSS: Wert aus der Datei, sonst aus NP (Rad), sonst aus dem Puls (hrTSS), sonst
  pauschal. Dieselbe Datei zweimal legt nichts doppelt an, sondern aktualisiert die Aktivität. Von einem Triathlon in einer
  Datei kommt nur der erste Teil. Die Sportart lässt sich überschreiben (z. B. GPX ohne Angabe).
- **Von Hand eintragen**: Datum, Sportart, Dauer, optional Strecke, Ø Puls, Anstrengung (RPE), Befinden, Notiz. TSS aus
  dem Puls, sonst geschätzt aus der Anstrengung (RPE 5 ≈ IF 0,75; Tabelle `RPE_IF`). RPE, Befinden und Notiz fließen wie
  bei importierten Aktivitäten in die Vorschläge ein.

Abschnitte (Runden) gibt es für Aktivitäten von Garmin und aus Dateien. **Umbenennen**: Aktivität anklicken und oben auf den Namen. Der
eigene Name bleibt auch beim nächsten Import (gespeichert beim Feedback, `services.save_activity_feedback`); leer gilt wieder
der ursprüngliche.

## Schwellen: Herkunft, unbekannt, Plausibilität

- **Herkunft** je Schwelle (`threshold_meta`): Standardwert, vermutlich Standardwert, geschätzt, Test, Garmin,
  intervals.icu oder eigene Angabe, mit Datum. Steht unter jedem Feld; nicht gemessene Werte mit „Test empfohlen“. Ältere
  Datenbanken: Werte gleich den alten Standardwerten (FTP 250 W, LTHR 170/165, Max-Puls 190, 5:00/km, CSS 1:45, Rudern
  2:05) gelten als „vermutlich Standardwert“ – der Hinweis nach dem Update fragt einmal, ob sie stimmen.
- **Standardwerte** passen zu Freizeitsportlern (FTP 180 W, LTHR 158/153, Max-Puls 180, 5:03/km, CSS 2:00, Rudern 2:15) –
  eher zu locker als zu hart, falls jemand nichts einträgt.
- **Unbekannt**: Feld leer lassen. Fehlt eine Schwelle, rechnet die App mit einer markierten Schätzung (LTHR der
  Sportarten untereinander, sonst aus Geburtsjahr, Geschlecht und Niveau, FTP aus dem Gewicht); ohne Anhaltspunkt gibt
  es Ziele nach Puls bzw. nach Gefühl statt 0 W oder 0:00/km.
- **Plausibilität** (`zones.check_thresholds`): Tippfehler werden nicht gespeichert (z. B. LTHR über dem Maximalpuls,
  Tempo „300“ statt „5:00“ – Tempo nur als Minuten:Sekunden), Auffälliges kommt als Hinweis (LTHR unter 75 % oder über
  95 % des Maximalpulses, LTHR Rad über LTHR Laufen, FTP unter 1 W/kg oder auf Profiniveau, Schwellentempo und FTP
  sehr unterschiedlich, Laufzeiten im Zonenrechner passen nicht zum Schwellentempo).
- **Garmin und intervals.icu**: Der neuere Wert gewinnt. Übernommen wird ein Wert, wenn er sich beim Anbieter seit dem
  letzten Abgleich geändert hat oder der Wert der App nicht gemessen ist; sonst bleibt der eigene (z. B. aus einem Test),
  die Abweichung wird gemeldet. Weichen die Pulszonen der Garmin-Uhr von denen der App ab, nennt die App die bpm zum
  Eintragen.
- **Kraft & Fitness**: Krafttraining, Stabi und Dehnen als Schwerpunkt. Ohne Ausdauer im Wochenmuster füllen sie die
  Wochenstunden (`recommend._fixed_share`), sonst bleiben sie Ergänzung. Harte Krafttage bekommen **Kraft A** und **Kraft B**
  im Wechsel (ganzer Körper, 8–12 Wiederholungen, Runden = Sätze), leichte den Stabi-Zirkel. Alle Vorlagen, auch
  Dehnen / Yoga, bestehen aus Übungen (`templates.CIRCUITS`); die Details zeigen sie als Liste, der Timer führt hindurch.
  Dehnen läuft auf der Garmin-Uhr als „Sonstiges“ mit jeder Übung als Notiz; Wiederholungen beendet die Runden-Taste.
- **Gewichte** ([`strength.py`](../app/strength.py)): Aus erledigten Krafteinheiten merkt sich die App je Übung Gewicht,
  Wiederholungen und Anstrengung. Kraft-Vorlagen und Vorschläge bringen das letzte Gewicht mit, der Editor zeigt „Zuletzt …“
  und übernimmt es auf Klick, der KI-Auftrag nennt es. Nach zwei Einheiten hintereinander mit demselben Gewicht und höchstens
  Anstrengung 7 gibt es eine Stufe mehr (2–10 %, nach ACSM 2009; nicht in der Entlastungswoche). Verlauf: Analyse → Bestwerte.
- **Belastung bei Kraft**: 40 TSS je Stunde bei Anstrengung 6, sonst im Verhältnis zur Anstrengung (`zones.flat_tss`). Sie kommt
  aus dem Feedback der Aktivität oder aus dem erledigten Workout desselben Tages. Ohne Angabe bleibt es bei 40, ein Messwert
  von Garmin oder intervals.icu geht vor, Dehnen zählt immer 10.
- **Einrichtung**: optional Geburtsjahr, Geschlecht und Niveau → „Startwerte schätzen“ (Maximalpuls nach Tanaka bzw.
  bei Frauen nach Gulati, LTHR 85/88/90 % davon, FTP aus W/kg nach der Allen/Coggan-Bewertung, Laufschwelle aus VDOT
  30/40/50; Lauf-, Schwimm- und Rudertempo bei Frauen 7–10 % langsamer, ohne Angabe die Mitte, `zones.SEX_SPEED`).
  Geschätzte Werte stehen als „geschätzt“, die App schlägt passende Tests vor.

## Einstellungen

In Bereichen: Sport & Ziel · Körper & Schwellen · Periodisierung · Weitere Wettkämpfe · Vorschläge · Uhr & Geräte ·
Trainingszeiten. *Speichern* bleibt unten immer sichtbar und ist nur aktiv, wenn sich etwas geändert hat; ein Punkt an
der Navigation zeigt, in welchem Bereich. Wer mit Änderungen schließt (✕, Abbrechen, Esc), wird gefragt: *Verwerfen*,
*Weiter bearbeiten* oder *Speichern*. Weitere Wettkämpfe werden sofort gespeichert.

- **Trainingsvorschläge** lassen sich abschalten (`suggestions`): Seitenleiste und Kalender zeigen dann keine Vorschläge,
  Periodisierung, Wochen-Soll, Warnungen und Wettkampf-Konflikte bleiben.
- **Hitzetraining** (`heat_training`) ist ein Schalter unter Periodisierung – für ein Rennen im Sommer. Datenbanken aus
  älteren Versionen behalten es eingeschaltet, neue starten ohne.

## Workouts

- **+ Workout** oder Klick auf einen Tag → Editor ([`editor.js`](../app/static/js/editor.js)). Sportart wählen, dann eine
  **Vorlage** (Grundlage, Sweet Spot, Schwelle, VO2max, FTP-Test …) mit einstellbarer Dauer oder eigene **Bausteine**
  ([`editor-steps.js`](../app/static/js/editor-steps.js)): Einfahren, Gleichmäßig, Intervalle, Ausfahren. Der Name folgt dem
  Inhalt („Schwelle 4×8 min“), bis man selbst einen schreibt; die Uhrzeit steht vorn im Namen.
- **Ziele**: Je Baustein eine Intensität („Schwelle“) oder eigene Werte in Watt, Puls oder Pace; „Alle Ziele nach“ rechnet das
  ganze Workout über das Zonenmodell um. Gespeichert werden Prozent der Schwelle, deshalb passen die Werte auch nach einer neuen
  FTP. Ohne Schwelle stehen Prozent in den Feldern.
- **Zeit oder Strecke**: Jeder Baustein hat eine Einheit (s, min, h, m, km). Bei einer Strecke schätzt die App die Dauer aus
  Ziel und Schwelle (`zones.step_speed`; Rad: Tempo in der Ebene aus den Watt) und rechnet sie bei jedem Speichern neu. Garmin
  und intervals.icu beenden den Schritt nach der Strecke, Zwift kennt nur Zeiten und nimmt die geschätzte.
- **Kraft und Dehnen** bestehen aus Übungen; die Dauer ergibt sich aus dem Zirkel (`templates.circuit_seconds`). Aufwärmen und
  Ausklang ergänzt die App nirgends von selbst, auch nicht bei Workouts von einer KI. Bis Dezember 2026 kamen bei Kraft immer
  5 + 5 min dazu; kommende Einheiten mit diesem Rahmen bereinigt `db._migrate_circuits`.
- **Geht an**: Die angehakten Geräte bekommen das Workout beim Speichern; Haken weg löscht es dort.
- **Klick auf ein geplantes Workout** → Details: Beschreibung, Uhrzeit (aus dem Namen, z. B. „08:00 · …“), Dauer, TSS,
  IF, Profil, Ablauf mit Watt/Pace und Ernährung (siehe unten). Von dort: Bearbeiten, Als erledigt markieren, bei
  Kraft/Stabi **▶ Workout starten**.
- **Kopieren**: In den Details **Kopieren …** – das Workout auf einen oder mehrere Tage (Schnellwahl +1/+2/+4 Wochen)
  oder die **ganze Woche** (Mo–So) in eine andere Woche, jeweils auf denselben Wochentag. Im Kalender geht es schneller:
  mit gedrückter **⌥/Alt-Taste ziehen** legt eine Kopie an, statt zu verschieben. Kopiert wird nur der Inhalt (Sport,
  Name, Beschreibung, Ziel, Schritte, Zirkel – `library.COPY_KEYS`); Status, Ist-Werte, Feedback und die Übertragung
  an Geräte nicht. Jede Kopie ist ein neues Workout und geht wie jedes neue Workout an die Auto-Sync-Ziele.
- **Eigene Vorlagen**: Im Editor stehen sie in der Reihe **Meine Vorlagen** (je Sportart). **+ Eigene Vorlage** baut eine neue
  im selben Fenster, ohne Tag und Geräte; ist schon etwas gebaut, geht es damit weiter. Ausgewählt lassen sie sich bearbeiten
  und löschen, geplante Workouts bleiben. **Als Vorlage speichern** (Editor und Details) übernimmt ein vorhandenes Workout. Der
  Name kommt ohne Uhrzeit hinein; gleicher Name fragt nach, gleicher Inhalt legt nichts doppelt an (`library.unique`).
- Übertragene Workouts werden bei jeder Änderung (auch
  Verschieben per Drag & Drop) aktualisiert und beim Löschen auch dort entfernt.
- **Beim Öffnen** gleicht die App FTP, LTHR (Rad und Laufen getrennt), Max-Puls und Schwellentempo mit Garmin ab
  (abschaltbar; der neuere Wert gewinnt, siehe Schwellen) und lädt die Aktivitäten der letzten 14 Tage. Eine *neue*
  CSS-Messung von Garmin wird übernommen, ein eigener CSS-Wert sonst nicht überschrieben. Weiter zurück geht es unter
  *Mehr → Aktivitäten* (bis 1 Jahr). Jeder Import lädt auch Körperwerte und Verläufe nach (siehe Analyse).

## Wochenübersicht (Wochenansicht)

Unter der Wochenansicht steht eine Statistik der Woche ([`volume.week_summary`](../app/volume.py)). Erledigtes zählt
mit echten Werten, noch Geplantes geschätzt, verpasste Workouts werden nur gezählt.

- **Tage** (unter den Kalenderspalten): Zeit, TSS und Balken nach Sportart; geplante Tage heller.
- **Je Sport**: Schwimmen und Laufen in km, sonst Stunden; Einheiten, davon erledigt, längste Einheit. Die Strecke
  geplanter Workouts kommt aus dem Namen („8–10 km“ → 9 km), sonst aus den Schritten (Tempo = Schwelle bzw. CSS ÷
  Intensität) – geschätzte Werte stehen mit „≈“.
- **Ausdauer gegen Soll** der Woche (Schwimmen + Rad + Laufen), **Intensität** locker / mittel / hart (erledigt nach Puls
  bzw. Schwimmtempo, geplant aus den Schritten – beides mit den Grenzen des Zonenmodells), **harte Einheiten** als
  „x von y · z %“ (wie geplant ausgeführt zählt der Plan, sonst die Messung; hart = mindestens 10 min über der
  Hart-Grenze bzw. in Puls-Zone 4–5), **Puls passt nicht** (Einheiten, in denen der Puls nicht zu Watt/Tempo passte),
  **Form am Ende der Woche** inklusive der geplanten Workouts.
- **Wochenvorschlag**: Stabi und Dehnen werden unter 8 h/Woche anteilig kürzer; reicht die Zeit nicht für alle Einheiten
  des Wochenmusters in ihrer Mindestdauer, fallen zuerst Regeneration und lockere Einheiten weg (harte höchstens jede
  dritte). Intervalle kürzen bei wenig Zeit erst Ein- und Ausfahren, dann die Wiederholungen. Laufziele unter Gehtempo
  (≈ 2 m/s) gehen nach Puls. Das Wettkampftempo richtet sich nach der Wettkampfart (Laufen nach Daniels, Rudern nach
  Paul's Law, Rad nach Renndauer).

## Krankheit

Menü **Mehr** → **Krankheit**. Ablauf in `services.py` (Abschnitt „Krankheit“), Regeln in [`app/illness.py`](../app/illness.py),
Oberfläche in [`illness.js`](../app/static/js/illness.js).

- **Rennwoche**: Das Wochensoll geht an die Tage bis 4 Tage vor dem Saisonziel (kürzer, mit Intensität); am 3. und letzten Tag
  davor gibt es eine kurze Aktivierung, am 2. Ruhe, nach dem Rennen bis Sonntag nur Dehnen.
- **Krank melden**: Nicht erledigte Trainings seit dem ersten Krankheitstag verschwinden aus dem Plan. Alle späteren bleiben
  blass im Kalender stehen (pausiert) und kommen von Uhr, Zwift, intervals.icu, Kalender-App und Kalender-Abo herunter. Bis zum
  Gesundmelden geht nichts an die Geräte, auch keine neuen Trainings, und die App macht keine Vorschläge.
- **Rückfrage beim Öffnen**, einmal am Tag: „Noch krank“ nimmt auch die Trainings bis heute heraus.
- **Wieder gesund**: mit dem Tag, seit dem es wieder geht. Ab diesem Tag kommen herausgenommene Trainings zurück, und alle
  pausierten gehen wieder an dieselben Geräte.
- **Wiedereinstieg** (abwählbar): am 1. Tag höchstens 20 min, dann jeden Tag 20 min mehr, nichts Hartes. Zu lange oder harte
  Einheiten werden gekürzt, Kraft und was keinen Platz mehr hat, fällt weg, Dehnen bleibt. Dauer: so viele Tage wie die Krankheit
  (2 bis 7), nach Fieber oder Gliederschmerzen 14. Grundlage: Schwellnus et al. 2022 (IOC-Konsens, BJSM: 10–20 min locker, erst
  bei unauffälligem Verlauf steigern, nach Fieber Intensität frühestens nach 2–4 Wochen und ärztlich abgeklärt); Anzahl der
  Tage nach einem leichten Infekt und 20 min je Tag sind eigene Annahmen.
- **Zurücknehmen**: Herausgenommene Trainings liegen in der Krankheit (`illnesses.removed`). Löscht man sie, steht alles wieder
  im Plan wie vorher, auch die gekürzten Einheiten.
- **Geräte abgleichen** (`services.update_devices`): in Schritten von wenigen Sekunden, nächste Termine zuerst. Wird die App
  geschlossen oder ist ein Gerät nicht erreichbar, geht es beim nächsten Öffnen weiter.

Claude sieht den Stand über `get_status` (`illness`); melden lässt sich eine Krankheit nur in der App.

## Abschnitte einer Einheit (Klick auf eine Aktivität)

Zwischenzeiten, Pace bzw. Leistung und Puls je Abschnitt, dazu je Intervall-Gruppe eine Kurzfassung
(„5 × 4:00 · Ø 1,02 km · Ø 3:55/km · Ø HF 183 · 5/5 im Ziel“) und die Gesamtwerte ([`app/laps.py`](../app/laps.py)).
Laufen: Pace/km (steigungsbereinigt, falls vorhanden), Puls, Watt, Kadenz · Rad: Watt, NP, Puls, Kadenz · Rudern: Split/500 m ·
Schwimmen: Pace/100 m, SWOLF, Züge, Lage. Spalte **Puls passt?**: passt der Puls zur Watt- bzw. Tempozone (✓ oder „Z3
statt Z2“) – erst ab 3 min, weil der Puls hinterherhinkt.

Über der Tabelle zeigt ein Diagramm den **Ø Puls je Abschnitt**, mit Pausen, Ein- und Ausfahren: Breite = Dauer, Farbe =
Pulszone nach deinen Schwellen (Schwimmen ohne Zonen). Abschnitte ohne Puls bleiben leer.

- **Workout lief auf der Uhr**: Abschnitte = Workout-Schritte (Auto-Runden innerhalb eines Schritts werden
  zusammengefasst), jeder mit Ziel aus dem Plan; Intervalle und konstante Abschnitte werden grün/orange bewertet
  (2 % Spielraum, Pausen und Ein-/Auslaufen nicht; Pulsziele erst ab 3 min). Ziele in Watt mit der FTP vom Tag der
  Einheit.
- **Rolle ohne Workout auf der Uhr** (z. B. Zwift): der Verlauf wird nach den geplanten Schrittdauern ab Start
  geschnitten; was länger dauert als der Plan, steht als „Danach“ am Ende.
- **Nur eine Runde für die ganze Einheit** (typisch Triathlon): der Verlauf wird nach Strecke geschnitten, Laufen und
  Rudern je 1 km, Rad je 5 km, Schwimmen je 500 m (`laps.SPLIT_METERS`).
- **Sonst** die Runden, wie aufgezeichnet; beim Schwimmen werden gleich lange Serien gruppiert (z. B. 6 × 100 m).

Runden und Verlauf holt die App beim ersten Öffnen von Garmin und speichert sie dauerhaft zwischen.

**Strecke** ([`route.js`](../app/static/js/route.js), [`app/route.py`](../app/route.py)): bei Einheiten mit GPS die Route als
Linie mit Maßstab (Norden oben) und das Höhenprofil; der Zeiger auf einem der beiden zeigt dieselbe Stelle im anderen. Bewusst
ohne Karte: So geht nichts über den Trainingsort an einen Kartendienst. Gespeichert werden höchstens 800 Punkte je Einheit
(Zwischenspeicher `route:<id>`, auch in der Datensicherung), bei Garmin beim ersten Öffnen, bei Dateien beim Hochladen.

## Kraft-Zirkel und Garmin-Übungen

Im Workout-Editor steht bei Stabi/Kraft der **Zirkel**: Belastung, Pause, Runden, Rundenpause und die Übungen. Jede
Übung hat Belastungszeit, eigene Zeit oder Wiederholungen (leer = frei, weiter per „Fertig“) und optional ein Gewicht.
**+ Übung hinzufügen** öffnet den Garmin-Übungskatalog: Suche auf Deutsch oder Englisch (auch Alltagsnamen wie „Bird
Dog“ oder „Wandsitz“), Filter nach Kategorie, Muskelgruppe und „Nur Körpergewicht“; ohne Suche stehen häufige
Übungen für Stabi und Kraft da. Was nicht im Katalog steht, lässt sich als eigene Übung übernehmen.

Mit Garmin zeigt jede Übung, was auf der Uhr ankommt: **fest gewählt** (grüner Punkt), **am Namen erkannt** (heller
Punkt, „Andere wählen“) oder **nur Notiz** (orange) – dann steht auf der Uhr ein Schritt ohne Übung, der Name nur als
Notiz. Vor dem Senden an Garmin fragt die App nach, wenn solche Übungen dabei sind. „neu“ markiert Übungen, die
jünger sind als das FIT-Profil der App – ältere Uhren kennen sie evtl. noch nicht.

- **Katalog**: [`app/static/garmin-exercises.json`](../app/static/garmin-exercises.json), erzeugt von
  [`scripts/garmin_exercises.py`](../scripts/garmin_exercises.py) aus dem Workout-Builder von Garmin Connect
  (`Exercises.json` mit Kategorien, Übungen, Muskelgruppen; deutsche und englische Namen aus Garmins eigenen
  Übersetzungen). Gegengeprüft mit dem FIT-Profil (Paket `fitdecode`).
- **Format** einer Übung: `{"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK", "reps": 12 | "seconds": 45, "weight": 10}`.
  `garmin` = Kategorie/Übung wie im Workout-JSON von Garmin (`category` + `exerciseName`).
- **Was an Garmin geht** ([`app/exercises.py`](../app/exercises.py) `resolve`): die gespeicherte Kennung, wenn es
  sie im Katalog gibt; sonst (auch bei alten Zirkeln, die nur Namen speichern) ein eindeutiger Katalogname, dann die
  Suchmuster `PATTERNS` (z. B. „Wandsitz“ → `SQUAT/BODY_WEIGHT_WALL_SQUAT`); sonst nur die Notiz. Eine Kombination,
  die es nicht gibt (z. B. eine Übung in der falschen Kategorie), geht nie an Garmin.
- **Gewicht** steht auf der Uhr in der Notiz („Goblet-Kniebeuge · 16 kg“). Garmins Feld `weightValue` nutzt die App
  noch nicht: ob es Kilogramm oder Gramm erwartet, ist nicht verlässlich belegt.
- **Warum es früher „komische“ Übungen gab**: Übungen ohne Treffer (z. B. „Bird Dog“ aus der Stabi-Vorlage) gingen
  ohne Garmin-Übung an die Uhr – dort erscheint dann nur ein namenloser Schritt mit Notiz. „Bird Dog“ ist jetzt
  `WARM_UP/OPPOSITE_ARM_AND_LEG_BALANCE`, die Stabi-Vorlage speichert feste Kennungen.

## Zirkel-Timer (Kraft/Stabi)

Im Workout **„▶ Zirkel-Timer“** oder oben **Timer** ohne Workout. Belastung und Pause in Sekunden, Runden (max. 60,
eine Runde = jede Übung einmal), Pause nach jeder Runde, Übungen (eine pro Zeile). Beim Stabi-Workout werden Übungen und
40/20 aus der Beschreibung übernommen.

- `Übung | 12 Wdh` = Wiederholungen: statt Countdown steht „12 Wdh“ da, weiter mit **„✓ Fertig“** (Leertaste/Enter).
  `| Wdh` ohne Zahl z. B. für „bis kurz vor Versagen“; `| 45 s` = eigene Dauer.
- Während des Laufs: aktuelle und nächste Übung groß, Farbe je Phase, Piepton bei 3-2-1, Ansage, Bildschirm bleibt an.
  Leertaste = Pause, ← / → = zurück / überspringen. Am Ende „Als erledigt speichern“ – der Zirkel bleibt am Workout.
- An Garmin geht derselbe Zirkel: je Übung ein Schritt mit Garmin-Übung aus dem Katalog (siehe oben, unbekannte
  nur als Notiz), Wiederholungen als Wdh-Ziel bzw. per Runden-Taste, Pausen, Rundenpause.
- Garmin-Übung und Gewicht stehen nicht in der Textzeile; beim Bearbeiten im Timer bleiben sie über den Namen erhalten.
  Übungen aus dem Katalog wählst du im Workout-Editor.

## Ernährung vor · während · nach

Kohlenhydrate, Flüssigkeit, Eiweiß, Zeitpunkt und Tagesziel je Einheit. Gerechnet mit Gewicht und Schweißrate aus den
Einstellungen, Art der Einheit, Wochen bis zum Wettkampf (Darmtraining) und den anderen Einheiten am Tag (Koppellauf,
Qualität in < 8 h → schnell auffüllen). Steht in der Beschreibung ein Block „KH (… kg): – Vorher: … – Während: … –
Danach: …“, gelten dessen Zahlen. Während der Einheit gibt es höchstens so viele Kohlenhydrate, wie 60 % des geschätzten
Energieverbrauchs entsprechen (aus Watt bzw. Tempo und Gewicht) – wer langsamer oder leichter ist, bekommt weniger. Regeln
und Quellen in [`app/nutrition.py`](../app/nutrition.py).

## Auswertung

- **Compliance** (wie TrainingPeaks): farbiges Zeichen am geplanten Workout – grün 80–120 % der geplanten Dauer, gelb
  50–79 % / 121–150 %, orange darüber/darunter, rotes Kreuz = verpasst. Erledigtes ist farbig gefüllt, Geplantes weiß mit
  farbigem Rand, ungeplante Aktivitäten haben einen gestrichelten Rand.
- **Training erkennen** ([`app/compliance.py`](../app/compliance.py)): Eine importierte Aktivität wird dem Workout
  desselben Tags und Sports zugeordnet, wenn es grob passt: gleicher Name, oder Dauer ungefähr gleich (60–160 %,
  Schwimmen 50–200 %, Stabi/Dehnen 40–200 %) und die Härte stimmt. Geprüft wird zuerst das Ziel des Plans: Watt (beste
  Leistung bzw. IF) oder Tempo aus dem Verlauf; nur ohne diese Daten der Puls. Sonst zeigt das Workout „≠ anders als
  geplant“. Der Puls steht als eigener Hinweis daneben (Tooltip „Puls: …“), ohne die Bewertung zu ändern. Liegt die
  Erkennung daneben: Klick auf die Aktivität → **Geplantes Workout** von Hand wählen.
- **Watt bzw. Tempo gegen Puls** ([`zones.zone_agreement`](../app/zones.py)): je Einheit erwartete gegen gemessene
  Pulszone, nur gleichmäßige Minuten nach 10 min Einwärmen. Steigt der Puls nur in der zweiten Hälfte, heißt es
  Puls-Drift statt falsche Zone; Wärme, Rolle und Koppellauf werden als Grund genannt. Steht im Aktivitätsdialog unter
  den Zonen (dazu Zonen nach Watt/Tempo und die Puls-Drift), im Kalender-Tooltip, in der Wochenübersicht und unter
  Analyse → Intensität. Über 6 Wochen: liegt der Puls in lockeren Einheiten (mindestens 4, über 2 Wochen) dauerhaft
  höher oder niedriger, nennt die App, welche Schwelle vermutlich nicht stimmt, mit Zahlen – die nicht gemessene bzw.
  ältere zuerst.
- **Feedback** ([`app/feedback.py`](../app/feedback.py)): Klick auf eine Aktivität → RPE (0–10), Befinden (1–5), Notiz.
  Lockere Einheit mit RPE ≥ 8 → 2 Tage nichts Hartes; Ø-RPE ≥ 7 bei Ermüdung → 2 Tage reduziert; harte Einheiten mit
  RPE ≤ 3 → Hinweis, die Schwellen zu testen; mindestens 3 lockere Einheiten mit RPE ≥ 7 bei gutem Befinden und
  erholter Form → Schwellen vermutlich zu hoch.
- **Doppelte Aktivität löschen**: Klick auf eine Aktivität → **Aktivität löschen**, z. B. wenn Zwift dieselbe Einheit
  zusätzlich zur Uhr zu Garmin hochgeladen hat. Sie verschwindet aus Kalender, Belastung und Analysen und kommt beim
  nächsten Import nicht wieder; bei Garmin selbst bleibt sie bestehen.
- **TSS erledigter Einheiten**: Wert von Garmin, intervals.icu oder aus der Datei, sonst aus NP (Rad), dem Puls (über
  die Pulsspalte des Zonenmodells), der Anstrengung oder pauschal (Kraft und Dehnen wie geplant). TSS aus NP und Puls
  rechnet die App mit der Schwelle vom Tag der Einheit neu, wenn sich Schwellen ändern (`threshold_history`). Von Hand
  abgehakte Workouts zählen mit, wenn es am selben Tag keine Aktivität dieser Sportart gibt.

## Analyse

Ein Filter gilt für alle Reiter: **Zeitraum** (letzte Woche bis letzte 12 Monate, dieses Jahr, ganze Monate oder einzelne
Tage, höchstens 2 Jahre), **Auflösung** (Tag, Woche, Monat, Quartal; Tage nur bis 100 Tage) und **Sportarten**. Wer ihn
speichert, sieht ihn beim nächsten Öffnen wieder (`analysis_filter`). *Vorperiode* heißt überall: gleich viele Tage
direkt davor. Rechnungen in [`app/insights.py`](../app/insights.py), dazu [`app/reports.py`](../app/reports.py)
(Fitness, Rekorde) und [`app/analysis.py`](../app/analysis.py) (Effizienz, Leistungskurve).

### Übersicht

- **Umfang**: Dauer, Strecke oder TSS je Abschnitt als Balken nach Sportart oder **kumulativ** Tag für Tag, dazu Summe,
  Durchschnitt (angebrochene Wochen zählen anteilig) und Anteil je Sportart. Vergleichen lässt sich mit der Vorperiode
  oder, kumulativ, mit den beiden Vorjahren (dieselben Kalendertage). Es zählen Aktivitäten und von Hand als erledigt
  markierte Workouts ohne Aktivität am selben Tag (mit geplanter Dauer).
- **Trainingstage**: ein Jahr mit einem Feld je Tag, gefärbt nach Sportart oder Dauer, dazu aktive Tage, Trainingstage
  pro Woche, längste Pause (Tage ohne Einheit) und längste Serie (Kalenderwochen in Folge mit mindestens einer Einheit),
  je für das Jahr und den Zeitraum. Vor der allerersten Einheit zählt nichts als Pause. Klick auf einen Tag öffnet ihn im
  Kalender.
- **Fitness-Verlauf**: Fitness (CTL), Ermüdung (ATL) und Form (TSB) wie im Performance Management Chart von
  TrainingPeaks. Ab heute gestrichelt die **Prognose** (höchstens ein Jahr): in Wochen mit geplanten Workouts deren
  geschätzter TSS, soweit noch nicht erledigt, Tage ohne Workout als Ruhetag; in Wochen ohne Plan bis zum letzten
  Wettkampf die Soll-Stunden der Saisonplanung (`periodization.TSS_PER_HOUR`). Vorschläge zählen nicht. Senkrechte
  Linien markieren A-, B- und C-Wettkämpfe, Kachel und Tabelle zeigen Fitness und Form am Wettkampftag. Die Form steht in
  Bereichen nach Joe Friel (`load.FORM_ZONES`), gerechnet in **% der Fitness** (TSB ÷ CTL): über +40 % Übergang, +5 bis
  +40 % frisch, −10 bis +5 % neutral, −30 bis −10 % produktiv, darunter Risiko. Bei CTL 100 sind das Friels feste
  TSB-Werte – bis auf die Obergrenze für „frisch“: Der wirksamste Taper (Bosquet et al. 2007) führt rechnerisch zu +27
  bis +42 %. Wer weniger oder mehr trainiert, bekommt passende Grenzen (unter CTL 60 gelten die von CTL 60). **Anstieg
  pro Woche** = Fitness heute minus vor 7 Tagen, bewertet wie in der Seitenleiste (`periodization.RAMP_RISK`).
- **Als Bild teilen** ([`share.js`](../app/static/js/share.js)): Umfang oder Trainingstage als Hochformat (1080 × 1920)
  mit Himmel, Foto, eigenem Foto oder durchsichtig als Sticker. Zahlen lassen sich einzeln abschalten, der Inhalt
  verschieben und vergrößern. Das Bild entsteht im Browser, auch ein eigenes Foto verlässt ihn nicht.

### Leistung

Für Laufen, Rad und Rudern aus den Verläufen der Einheiten:

- **Schwellenpace bzw. Schwellenleistung**: Jede Einheit mit mindestens 5 gleichmäßigen Minuten (nach 10 min Einwärmen,
  Puls ab Zone 2) ergibt über das Zonenmodell die Schwelle, zu der Tempo bzw. Watt und Puls zusammenpassen. Je näher der
  Puls an der LTHR lag, desto mehr zählt sie; ältere Einheiten verlieren alle 3 Wochen die Hälfte ihres Gewichts, Hitze,
  Rolle und Koppellauf zählen zu einem Viertel. Nötig sind 3 Einheiten in 9 Wochen. Das Band zeigt, wo die Schwelle mit
  etwa 80 % Wahrscheinlichkeit liegt. Wie die Unsicherheit mit dem Abstand zur LTHR wächst, ist eine eigene Festlegung
  der App (`insights.SESSION_SIGMA`), keine veröffentlichte Formel. Die Einstellungen ändert die Schätzung nicht; Tipps
  sagen, was sie genauer macht und ob die eingestellte Schwelle noch passt.
- **Prognostizierte Zeiten** (5 km bis Marathon) aus der geschätzten Schwelle nach Daniels.
- **Pace und Puls** bzw. **Leistung und Puls**: Ø Puls je Tempo- bzw. Wattbereich, gegen die Vorperiode.
- **Effizienz**: Watt bzw. Tempo bei gleichem Puls (Referenzpuls) lockerer Einheiten mit 28-Tage-Trend. Der Filter
  nach NP/FTP greift nur mit gemessener FTP (sonst fielen bei einer falschen Standard-FTP alle Fahrten heraus).
- **Kennzahlen** von Garmin: Trainingsstatus, VO2max, Endurance Score, Hitzeanpassung, Renn-Prognosen und FTP-Verlauf
  (6 h zwischengespeichert; danach stehen erst die letzten Werte da, die neuen kommen nach).

### Intensität

- **Verteilung**: Zeit locker (Zone 1 und 2), mittel (Zone 3) und hart (Zone 4 und 5) nach Puls, Leistung oder Pace, in
  Prozent oder Stunden, gesamt und je Sportart. Daraus die Art (`insights.distribution`): *hochintensiv*, wenn hart den
  größten Teil ausmacht; *schwellenlastig* ab 35 % mittel; *grundlagenbetont* ab 90 % locker; *polarisiert* bei einem
  Polarisierungs-Index über 2 (Treff et al. 2019); sonst *pyramidal*. Die 35 und 90 % sind eigene Grenzen der App.
- **Harte Einheiten**: Anteil an allen Einheiten (80/20 meint meist diesen Anteil, Richtwert etwa 20 %; der Zeitanteil
  fällt lockerer aus) und wie oft der Puls nicht zu Watt/Tempo passte.
- **Zonen**: Schwimmen wird nach dem Runden-Tempo im Verhältnis zur CSS gerechnet (nur Kraul; andere Schwimmarten und
  Technik zählen als locker), weil der Puls am Handgelenk unter Wasser ungenau ist. Die übrigen Zonen rechnet die App
  selbst aus der eigenen LTHR (Zonenmodell). Neue Schwellen gelten damit auch rückwirkend; ohne Verlauf bleiben die Zonen
  der Uhr bzw. von intervals.icu (auf 5 Zonen gebracht).

### Bestwerte

- **Schnellste Zeiten** über Standardstrecken (`zones.BEST_DISTANCES`, z. B. 5 km bis Marathon) und beim Rad die **beste
  Leistung** über 5 s bis 60 min, im Zeitraum und jemals. Mit Verlauf ist das die schnellste echte Teilstrecke, beim
  Schwimmen aus den Kraul-Runden; Pausen zählen mit. Fehlt der Verlauf, steht ≈ davor: Dann zählen Einheiten, die 2 %
  kürzer bis 10 % länger waren, mit ihrem Ø-Tempo auf die Strecke umgerechnet. Das gilt auch für einen Wettkampf, den
  die Uhr etwas zu kurz gemessen hat.
- **Vorbelastung**: Der Bestwert beginnt erst, wenn 100 bis 2000 kJ geleistet sind, und zeigt so, was nach Stunden noch
  geht. Die Arbeit kommt aus den Watt, beim Laufen ohne Leistungsmesser aus Gewicht und Strecke (1 kJ je kg und km).
- **Leistungskurve** 90 gegen 365 Tage mit FTP-Schätzungen (95 % von 20 min, Critical Power, 60 min).
- **Rekorde** im Zeitraum: höchste Fitness, größte Woche (Stunden und TSS), je Sportart längste und weiteste Einheit und
  höchster TSS.

### Körper

Gewicht, Ruhepuls, HRV, Schlaf und Trainingsbereitschaft als Durchschnitt gegen die Vorperiode und im Verlauf; *Anpassen*
blendet Werte aus. Garmin bzw. intervals.icu liefern sie bei jedem Import: die letzten Tage neu, ältere Stück für Stück
zurück bis zu einem Jahr (höchstens 10 s je Import).

### Renntag

Nur beim Schwerpunkt Triathlon: Zielwerte, Zeiten und Verpflegung je Disziplin. Strecken, Rad-IF, Lauf-%,
Schwimmzuschlag, Wechselzeiten und Kohlenhydrate sind passend zur Wettkampfart, zu den Schwellen und zum Gewicht vorbelegt
(`nutrition.race_preset`), alles ist änderbar und wird gespeichert; nach einem Wechsel der Wettkampfart gelten die neuen
Vorgaben. Trinkmenge aus der eigenen Schweißrate (Verlust 1–2 % des Gewichts), sonst grob nach Temperatur. Übrige Annahmen
in `RACE_DEFAULTS` ([`app/static/js/raceday.js`](../app/static/js/raceday.js)).

### Welche Daten nötig sind

Umfang, Trainingstage, Fitness und Rekorde funktionieren mit jeder Quelle (Garmin, intervals.icu, Datei, von Hand). Für
Leistung, Zonen aus der eigenen LTHR, echte Teilstrecken und Vorbelastung braucht die App den **Verlauf** der Einheit:
Beim Garmin-Import lädt sie ihn für jede Einheit einmal (bis 365 Tage zurück, höchstens 20 s je Import, neueste zuerst),
bei Dateien (FIT, GPX, TCX) gleich beim Hochladen. Gespeichert wird nur eine Zusammenfassung: Sekunden je Pulsschlag, Watt
bzw. Tempo, Minutenmittel, Bestwerte und Puls-Drift. Von intervals.icu kommen keine Verläufe.

## Datensicherung und Datenschutz

*Einstellungen → Daten & Datenschutz* ([`app/backup.py`](../app/backup.py)):

- **Sicherung herunterladen**: eine JSON-Datei (`trainingsapp-sicherung-JJJJ-MM-TT.json`) mit allen Tabellen der
  Datenbank, auch solchen, die spätere Versionen ergänzen. Ohne Zugangsdaten (`backup.SECRET_SETTINGS`:
  intervals.icu-Schlüssel und iCal-Links); die Garmin-Anmeldung liegt ohnehin außerhalb der Datenbank.
- **Wiederherstellen**: Die App prüft die Datei (Format, Version, Spalten, JSON-Inhalte) und zeigt in einer Rückfrage,
  was in der Sicherung steht und was jetzt auf dem Computer liegt. Erst nach „Daten ersetzen“ legt sie eine Kopie der
  jetzigen Datenbank unter `data/backups/vor-wiederherstellung-….db` an (die letzten fünf bleiben) und ersetzt in einer
  Transaktion jede Tabelle der Sicherung – schlägt etwas fehl, bleibt alles, wie es war. Zugangsdaten dieses Computers
  bleiben; Tabellen, die die Sicherung nicht kennt, bleiben unverändert; Sicherungen aus einer neueren Version lehnt
  die App mit Hinweis aufs Update ab.
- **Datenschutz**: Der Server hört nur auf `127.0.0.1`, es gibt kein Konto und keine Nutzungsstatistik. Nach außen geht
  nur, was eingerichtet ist (Garmin, intervals.icu, iCal-Links, Kalender-App, Zwift-Ordner), dazu alle 30 Minuten die
  Update-Prüfung bei GitHub (`git fetch`, ohne Trainingsdaten).
  Anders bei der Online-Version mit Konten: dort liegen die Daten auf dem Server, siehe [online.md](online.md).

Die **Hilfe** (*Mehr → Hilfe und erste Schritte*) erklärt die ersten Schritte und die Begriffe TSS, CTL, ATL, TSB und
Schwellen.

## Saisonplanung und Wettkämpfe

**Ziel-CTL** vor dem Tapering (Einstellungen) → nötiger Anstieg pro Woche, Risiko (`periodization.RAMP_RISK`) und nötige
Wochen-TSS/-Stunden in der Blockkarte.

Weitere Wettkämpfe als **B** (Mini-Taper + volle Erholung) oder **C** (durchtrainiert, Erholung ×0,6). Taper, Erholung
und Laufpause hängen von der Distanz ab ([`app/races.py`](../app/races.py)):

| Distanz (B) | Mini-Taper | Erholung (davon nur Regeneration) | Laufpause |
|---|---|---|---|
| Lauf 5 km / 10 km | 2 / 3 Tage | 2 / 3 (0 / 1) Tage | – |
| Halbmarathon | 4 Tage | 7 (1) Tage | 2 Tage |
| Marathon | 7 Tage | 14 (3) Tage | 5 Tage |
| Ultralauf | 7 Tage | 21 (4) Tage | 7 Tage |
| Triathlon Sprint / Olympisch | 2 / 3 Tage | 2 / 4 (0 / 1) Tage | – / 1 Tag |
| 70.3 / Ironman | 4 / 10 Tage | 7 / 21 (2 / 4) Tage | 3 / 7 Tage |
| Radrennen, Zeitfahren / Radmarathon | 2 / 4 Tage | 3 / 5 (1 / 1) Tage | – |
| Rudern 2000 m / Langstrecke | 3 / 3 Tage | 2 / 3 (0 / 1) Tage | – |
| Schwimmen bis 400 m / 1500 m | 3 / 3 Tage | 2 / 2 (0 / 0) Tage | – |
| Freiwasser 5 km / 10 km | 4 / 7 Tage | 4 / 7 (1 / 2) Tage | – |

Als **Saisonziel** (A-Rennen) bestimmt die Wettkampfart auch die Blocklängen (`periodization.RACE_PLANS`), in Wochen
Taper + wettkampfspezifisch + Aufbau 2 + Aufbau 1, davor Grundlage: 5 km, 10 km und Sprint 1 + 4 + 4 + 4; Halbmarathon,
Olympisch, Radrennen, Rudern und „Anderer Wettkampf“ 2 + 4 + 5 + 5; Marathon und Ultra 3 + 6 + 6 + 6; Radmarathon und
70.3 2 + 6 + 6 + 6; Ironman 3 + 8 + 8 + 8.
Darmtraining-Stufen in der Ernährung (90 bis 120 g/h) gibt es nur vor langen Wettkämpfen: Ironman, 70.3, Marathon, Ultra
und Radmarathon immer, alle anderen, wenn die erwartete Dauer mit den eigenen Schwellen über 2,5 h liegt (`races.is_long`,
z. B. ein Halbmarathon in 2:45 h). Sonst gilt die Leitlinie: 30–60 g/h bis 2,5 h, darüber bis 90 g/h. Taper und Erholung
richten sich weiter nach der Distanz.

In der Laufpause schlägt die App lockeres Rad statt Laufen vor; nach der Regenerationsphase steigt der Umfang von 70 %
auf 90 %, harte Einheiten erst nach Ende der Erholung.

**Konflikte** ([`app/conflicts.py`](../app/conflicts.py)): Geplante Workouts werden nie automatisch geändert. Passt
eines nicht zu Taper, Renntag, Regeneration, Erholung oder Laufpause eines Wettkampfs (auch des A-Rennens, dort nur die
letzten 3 Tage und danach), ist es mit ⚠ markiert und erscheint in der Seitenleiste mit Vorschlag („Schwelle →
Grundlage 60 min“, „Laufen → Rad locker“, „entfernen“). „Anpassen“ übernimmt ihn, auch auf den Geräten.

## Wie die Vorschläge entstehen

Bewusst regelbasiert und nachvollziehbar, jeder Vorschlag hat eine Begründung. Bereits geplante Workouts werden nie
überschrieben, sondern fließen in die Simulation ein.

1. **Periodisierung** ([`app/periodization.py`](../app/periodization.py)), rückwärts vom Wettkampf gezählt. Ironman:
   Grundlage → Aufbau 1 (8 Wo) → Aufbau 2 (8 Wo) → Wettkampfspezifisch (8 Wo) → Tapering (3 Wo inkl. Rennwoche) →
   2 Wochen Regeneration. Für 70.3 und andere Wettkämpfe gibt es kürzere Pläne.
   - **Belastung/Entlastung**: z. B. 3 Wochen steigend (90 % → 100 % → 110 %), dann 1 Woche Entlastung (60 %). Der
     Rhythmus ist am Wettkampf ausgerichtet: die letzte Woche vor dem Tapering ist die härteste. Mit **Zyklusstart**
     zählt er stattdessen ab einem festen Montag vorwärts; Wochen davor gelten als Vorlauf. **Taper-Wochen** überschreibt
     die Taper-Länge.
   - **Wochenstunden** (Schwimmen + Rad + Laufen) = eingestellte Stunden × Blockfaktor × Wochenfaktor. Stabi und Dehnen
     kommen obendrauf.
   - **Hitzetraining** (Schalter in den Einstellungen) ab ca. 6 Wochen vor dem Rennen: 3–4 lockere Rad-/Laufeinheiten pro Woche, in der Woche vor dem
     Rennen 2, in der Rennwoche keine.
2. **Wochenmuster**: pro Tag beliebig viele Einheiten (Sport + Typ). Geplante Workouts und heute erledigte Aktivitäten
   belegen passende Einheiten, die freien bekommen Vorschläge. Die Wochenstunden werden nach Gewicht (Typ × Sport)
   verteilt. Verpasste Einheiten werden nicht auf die restlichen Tage gepackt.
3. **Harte Einheiten** rotieren je Block (Grundlage: Sweet Spot/Tempo, Aufbau: Schwelle/VO2max, Wettkampfspezifisch:
   Wettkampftempo/Schwelle). Lange Einheiten wechseln im wettkampfspezifischen Block mit Wettkampftempo-Einheiten.
4. **Regeln** (Tag für Tag mit simulierter Belastung, [`app/recommend.py`](../app/recommend.py)):
   - keine harte Einheit derselben Sportart am Vor- oder Folgetag einer harten Einheit
   - höchstens eine harte Rad-/Laufeinheit pro Tag (beide Abstandsregeln entfallen mit `own_spacing_rules`)
   - Entlastungswoche: Intensität raus
   - keine Intensität bei einer Form unter −25 % der Fitness (TSB ÷ CTL), nur Regeneration unter −35 %
   - heute lockerer bei niedriger Trainingsbereitschaft oder schlechter HRV (Garmin)
   - Koppellauf nach dem langen Rad ab Aufbau 2 (nur Triathlon); vor langen Rennen Verpflegungshinweis mit der
     berechneten Menge bei langen Einheiten ab Aufbau 2
   - Rennwoche: kein Stabi in den letzten 10 Tagen, Aktivierung 3 Tage und 1 Tag vorher, Ruhetag 2 Tage vorher
5. **Warnungen**: zu schnelle Rampe (> 8 CTL/Woche), kein Ruhetag in 7 Tagen, mehr als 25 % intensive Ausdauerzeit.

**Anpassen**: Blocklängen in `RACE_PLANS`, Umfang in `BLOCK_VOLUME`/`TAPER_VOLUME`, Hitzetraining in `HEAT_SESSIONS`
(alle in `periodization.py`); Gewichte, Rotation und Regeln in `recommend.py`; Zonen und Intervalle in `templates.py`.

## Kalender-App (iCloud, Outlook & Co.)

Geplante Workouts landen als ganztägige Termine in einem Kalender deiner Wahl – Titel „Sportart – Programm“, Beschreibung
mit allen Schritten in Watt / Pace / Puls, Dauer und TSS. Die App schreibt in die Kalender-App des Macs; liegt der
Kalender bei iCloud oder einem anderen Konto, synchronisiert macOS ihn selbst weiter (der Mac muss dafür an sein).
Fehlt die Berechtigung („… möchte Kalender steuern“), pausiert die App das Eintragen kurz, statt bei jedem Speichern zu
hängen. Nachträglich erlauben: *Systemeinstellungen → Datenschutz & Sicherheit → Automation*.

Nur auf dem Mac – unter Windows blendet die App das Eintragen aus. Freie Zeiten per iCal-Link (iCloud, Outlook, Google)
liest sie dort genauso.

## Windows

Die Starter `Trainingsapp.bat`, `Update.bat` und `Autostart.bat` rufen `scripts/launcher.py` auf (nur
Standardbibliothek, läuft also schon vor der `.venv`). Er legt die Umgebung unter `.venv\Scripts\` an, installiert
Pakete nur, wenn sich `requirements.txt` geändert hat, und startet den Server mit `--reload`.

Der **Autostart** braucht keine Administratorrechte: `Trainingsapp.vbs` im Autostart-Ordner des Benutzers
(`shell:startup`) startet beim Anmelden `launcher.py serve` ohne Fenster. Der Dienst schreibt ins Log
`%LOCALAPPDATA%\Trainingsapp\trainingsapp.log` und startet den Server nach einem Absturz neu (höchstens fünfmal in
zehn Minuten). Läuft die App gerade in einem Fenster, beendet der Dienst diesen Server und übernimmt. Welcher Prozess
den Server betreibt, steht in `%LOCALAPPDATA%\Trainingsapp\server-<port>.json` – so beendet die App nie ein fremdes
Programm. Code: `app/winservice.py`, Tests: `tests/test_windows.py`; GitHub Actions prüft Start, Übernahme durch den
Dienst und Abschalten auf einem echten Windows.

**Garmin und intervals.icu gleichzeitig:** Überschneidet sich eine Einheit von intervals.icu zeitlich mit einer von Garmin,
ist es dieselbe. Dann bleibt nur die von Garmin (sie hat auch Runden); RPE und Notiz wandern mit. Einheiten, die über Strava
zu intervals.icu kamen, gibt dessen API nicht weiter. Die App überspringt sie und nennt nach dem Verbinden ihre Zahl.

**Triathlon und Koppeltraining** speichert Garmin als eine Einheit „Multisport“ mit Teilen. Die App übernimmt die Teile:
Schwimmen, Rad und Laufen zählen je für ihre Sportart (Umfang, Zonen, Bestwerte), die Wechselzeiten nicht. Ist der Triathlon
bei Garmin als Wettkampf markiert, gilt das für jeden Teil; im Zonenrechner schlägt die App diese Zeiten nicht vor. Früher
als „Sonstiges“ gespeicherte Triathlons ersetzt der erste Import nach dem Update (`duplicates.replace_multisport`).

Warum Wahoo über intervals.icu? Die Wahoo-Cloud-API braucht einen freigeschalteten Entwickler-Account; intervals.icu
ist offiziell angebunden und liefert zusätzlich Aktivitäten mit Trainingslast.
