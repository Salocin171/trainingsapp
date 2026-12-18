# Online-Version mit Konten

Die App läuft auf einem eigenen Server, jeder Nutzer meldet sich mit Name und Passwort an. Jeder hat seine eigene
Datenbank und Garmin-Anmeldung (`users/<id>/` im Datenordner). Gedacht für wenige Leute, die du kennst: Es gibt keine
offene Registrierung, die Konten legst du an.

Eingeschaltet wird sie mit `TRAININGSAPP_ONLINE_HOST`. Ohne diese Einstellung bleibt alles lokal und ohne Anmeldung.

**Anders als lokal:** kein Zwift-Ordner, Kalender-Abo statt Mac-Kalender-App, kein Update-Knopf. Es gibt keinen Abgleich
mit einer lokalen Installation; umziehen siehe [Schritt 6](#6-mit-den-eigenen-daten-umziehen).

**Bevor du andere einlädst:** Auf dem Server liegen Gesundheitsdaten und Garmin-Zugänge (das Passwort nicht, aber Tokens,
die vollen Zugriff auf das Garmin-Konto geben). Beides ist unverschlüsselt, du als Betreiber kannst es lesen. Sag das den
Leuten, und lösche Konten auf Wunsch. Für ein kommerzielles Angebot reicht dieser Aufbau nicht.

## 1. Auf dem Mac ausprobieren

[Tailscale](https://tailscale.com/download) installieren und anmelden (kostenlos für private Nutzung). *Funnel* macht die App
unter einer festen HTTPS-Adresse öffentlich; Besucher brauchen kein Tailscale.

Der Gerätename wird Teil dieser Adresse und steht dauerhaft in öffentlichen Zertifikatslisten. Benenne das Gerät deshalb
vorher neutral um: [Tailscale-Verwaltung](https://login.tailscale.com/admin/machines) → *… → Edit machine name*, z. B. `training`.
Die volle Adresse zeigt dieser Befehl (ohne den Punkt am Ende):

```sh
/Applications/Tailscale.app/Contents/MacOS/Tailscale status --json | grep -m1 DNSName
```

Im App-Ordner, mit eigenem Datenordner neben deiner normalen App:

```sh
export TRAININGSAPP_ONLINE_HOST=mein-mac.mein-netz.ts.net
export TRAININGSAPP_DATA_DIR=~/Trainingsapp-Online
.venv/bin/python -m app.accounts link anna        # gibt den Einmal-Link für Anna aus
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8770
```

In einem zweiten Terminal `/Applications/Tailscale.app/Contents/MacOS/Tailscale funnel 8770` (beim ersten Mal führt ein Link
zur Freischaltung). Ctrl+C beendet die Freigabe. Solange der Mac an ist, kannst du die Online-Version auch dauerhaft so betreiben.

## 2. Auf einen Server umziehen

Beispiel: Oracle Cloud *Always Free* (Kreditkarte zur Anmeldung nötig), Heimatregion Frankfurt, Ubuntu 24.04, Form
`VM.Standard.A1.Flex` oder `VM.Standard.E2.1.Micro`. Außer SSH muss kein Port offen sein. Limits ändern sich, siehe
[Oracle-Doku](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm).

> Oracle darf kaum genutzte Gratis-Server stoppen. Diese App lastet einen Server kaum aus – richte deshalb die Sicherung
> (Schritt 7) unbedingt ein.

```sh
sudo apt update && sudo apt install -y git python3-venv sqlite3
sudo git clone https://github.com/Salocin171/trainingsapp.git /opt/trainingsapp
cd /opt/trainingsapp
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
```

### Zuerst prüfen: lässt Garmin den Server zu?

Garmin blockiert Anmeldungen aus Rechenzentren teilweise (Fehler 429). Teste das **vor** allem Weiteren, solange es noch
keine `.env` gibt. Bei 429 nicht sofort wiederholen, das verlängert die Sperre.

```sh
.venv/bin/python -m app.garmin_login
.venv/bin/python -c "from app.db import DEFAULT_SETTINGS; from app.sync import garmin; print(len(garmin.import_activities(DEFAULT_SETTINGS, 14)), 'Aktivitäten')"
rm -r ~/.trainingsapp    # Test-Anmeldung wieder entfernen
```

Klappt das nicht, bleib beim Mac (Schritt 1) oder verbinde die Uhren über intervals.icu.

## 3. Dienst einrichten

```sh
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
tailscale status --json | grep -m1 DNSName    # dein Host-Name, ohne den Punkt am Ende

sudo useradd --system --home-dir /var/lib/trainingsapp --shell /usr/sbin/nologin trainingsapp
sudo tee /opt/trainingsapp/.env >/dev/null <<'ENV'
TRAININGSAPP_ONLINE_HOST=trainingsapp.mein-netz.ts.net
TRAININGSAPP_DATA_DIR=/var/lib/trainingsapp
ENV
sudo cp scripts/trainingsapp.service /etc/systemd/system/
sudo systemctl enable --now trainingsapp
sudo tailscale funnel --bg 8765
```

Schalte in der Tailscale-Verwaltung für diesen Server den Schlüsselablauf ab (*Machines → … → Disable key expiry*), sonst
ist er nach einigen Monaten nicht mehr erreichbar.

Log: `journalctl -u trainingsapp -f`.

## 4. Konten

Immer aus dem App-Ordner und als Nutzer `trainingsapp`, damit die Dateien dem Dienst gehören:

```sh
cd /opt/trainingsapp
sudo -u trainingsapp .venv/bin/python -m app.accounts link anna      # Konto anlegen oder Passwort zurücksetzen
sudo -u trainingsapp .venv/bin/python -m app.accounts list
sudo -u trainingsapp .venv/bin/python -m app.accounts remove anna    # Konto und alle Daten löschen (fragt nach)
```

Der Einmal-Link gilt 7 Tage und nur einmal. Nach fünf falschen Passwörtern ist die Anmeldung für den Namen 15 Minuten
gesperrt; wer schon angemeldet ist, bleibt es (30 Tage).

## 5. Claude verbinden (auch auf dem Handy)

Jeder Nutzer macht das selbst, für sein eigenes Konto:

1. In der App *Einstellungen → Claude → Schlüssel erzeugen* und kopieren. Er ist nur einmal sichtbar.
2. Im Browser [claude.ai → Connectors](https://claude.ai/customize/connectors) → *Add → Add custom connector*, Adresse
   `https://DEIN-HOST-NAME/mcp`.
3. Als Anmeldung *API key* wählen, Schlüssel einfügen, *Send as*: „Authorization: Bearer“.

Der Connector hängt am Claude-Konto und steht damit auch in der Claude-App auf dem Handy bereit. Im Gratis-Tarif von Claude
ist ein eigener Connector erlaubt ([Anthropic-Hilfe](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)).
Die Adresse muss auf Port 443 erreichbar sein; das ist sie mit Tailscale Funnel ohne weitere Angaben.

Nur für Claude Code geht es auch direkt:

```sh
claude mcp add --transport http trainingsapp-online https://DEIN-HOST-NAME/mcp --header "Authorization: Bearer SCHLÜSSEL"
```

Der Schlüssel öffnet nur die Claude-Werkzeuge des eigenen Kontos, keine Zugangsdaten und keine Einstellungen des Kontos.
Ein neuer Schlüssel, *Schlüssel löschen* oder ein zurückgesetztes Passwort trennen Claude sofort.

### Trainings im Kalender

*Einstellungen → Uhr & Geräte → Trainings im Kalender → Link erzeugen*, am besten direkt auf dem iPhone, und dort
*Auf diesem Gerät abonnieren* ([Apple-Anleitung](https://support.apple.com/en-us/102301)). Das Abo ist kostenlos und nur
lesbar. Wie oft der Kalender nachsieht, bestimmt das Kalender-Programm. Enthalten sind die letzten 90 Tage und alles Geplante.
Der Link ist geheim, steht aber wie jede Adresse im Log des Servers; ein neuer Link oder ein zurückgesetztes Passwort macht
den alten ungültig.

## 6. Mit den eigenen Daten umziehen

1. Lokal *Einstellungen → Daten & Datenschutz → Sicherung herunterladen*, online dort *wiederherstellen*.
2. Online Garmin, intervals.icu und iCal-Links neu verbinden; Zugangsdaten stehen nicht in der Sicherung.
3. Danach nur noch **eine** der beiden Versionen benutzen. Beide kennen dieselben Garmin-Workouts und würden sich beim
   Ändern und Löschen in die Quere kommen.
4. Den lokalen Claude-Zugang entfernen, sonst plant Claude in den alten Daten:
   `claude mcp remove trainingsapp --scope user` (Claude Desktop: Eintrag aus der Konfiguration löschen).

Trainings erscheinen online über das Kalender-Abo (siehe oben). Früher in der Kalender-App des Macs eingetragene Termine bleiben
unverändert stehen: künftige dort löschen oder den alten Kalender ausblenden, sonst steht alles doppelt.

## 7. Tägliche Sicherung

Auf dem Server als `/etc/cron.daily/trainingsapp-sicherung` speichern und mit `sudo chmod 755` ausführbar machen. `ubuntu` ist
der SSH-Nutzer:

```sh
#!/bin/sh
set -eu
umask 077
ziel=/home/ubuntu/trainingsapp-sicherung
rm -rf "$ziel.neu"
cd /var/lib/trainingsapp
for db in accounts.db users/*/training.db; do
  [ -f "$db" ] || continue
  mkdir -p "$ziel.neu/$(dirname "$db")"
  sqlite3 "$db" ".backup '$ziel.neu/$db'"
done
chown -R ubuntu: "$ziel.neu"
rm -rf "$ziel"
mv "$ziel.neu" "$ziel"
```

Auf dem Mac abholen, am besten täglich (eine Kopie nur auf dem Server hilft nicht, wenn Oracle ihn löscht):

```sh
rsync -a ubuntu@SERVER:trainingsapp-sicherung/ ~/Trainingsapp-Sicherung/$(date +%F)/
```

**Zurückspielen:** Dienst stoppen, die Dateien nach `/var/lib/trainingsapp/` kopieren,
`sudo chown -R trainingsapp: /var/lib/trainingsapp`, Dienst starten. Garmin-Tokens sind absichtlich nicht dabei; die Nutzer
verbinden Garmin danach neu. Löschst du ein Konto, entferne es auch aus den Sicherungen.

## 8. Aktualisieren

```sh
cd /opt/trainingsapp
sudo git pull --ff-only && sudo .venv/bin/pip install -r requirements.txt && sudo systemctl restart trainingsapp
```
