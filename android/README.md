# audiobank für Android

Eine kleine App, die die Weboberfläche des eigenen audiobank-Servers zeigt und die Lautstärketasten mit dem
gewählten Lautsprecher verbindet. Ohne fremde Bibliotheken, ab Android 8. Der Server braucht dafür keine Änderung.

## Installieren

1. `audiobank-<Version>.apk` auf dem Gerät öffnen und die Installation aus dieser Quelle erlauben.
2. Adresse zu Hause eintragen (z. B. `192.168.1.20`), wahlweise eine zweite für unterwegs (Tailscale). Port 8000 wird
   ergänzt, wenn keiner dasteht. Die App nimmt die Adresse, die gerade antwortet.

Ändern: App-Symbol lange drücken › *Serveradresse*.

## Lautstärketasten

| Gewählt ist | Tasten |
|---|---|
| ein Raum | ändern dessen Lautstärke in Zweierschritten, höchstens bis zum eingestellten Maximum |
| eine Gruppe | alle regelbaren Räume gemeinsam; feste bleiben, wie sie sind |
| ein Raum mit fester Lautstärke | in der App: nur ein Hinweis; außerhalb: die Lautstärke des Handys |
| dieses Handy, auch Offline-Musik | die Lautstärke des Handys |
| ein anderes Handy oder ein Browser | nur ein Hinweis |

In der geöffneten App wirken die Tasten immer. Bei ausgeschaltetem Bildschirm oder in anderen Apps wirken sie, solange der
gewählte Raum spielt und bis zehn Minuten danach. Dazu läuft ein Dienst mit Mediensteuerung auf dem Sperrbildschirm. Er endet,
wenn man die App aus der Übersicht wischt. Spielt auf dem Handy selbst gerade eine andere App, regelt Android diese.

## Im Auto (Android Auto)

Ab Version 1.3 erscheint audiobank im Auto-Display mit vier Bereichen (mehr lässt Android Auto nicht zu): *Start* mit zuletzt
gehörter Musik, begonnenen Büchern und Folgen und den Mixen, *Alben*, *Hörbücher* und *Podcasts*. *Alben* zeigt die neuesten zuerst und sortiert auch nach Künstler,
Titel, Jahr und Häufigkeit. Die App muss
dafür nicht geöffnet sein. Abgespielt wird immer auf dem Handy, nie auf einem Lautsprecher zu Hause, auch wenn dort zuletzt einer
gewählt war. Was auf dem Handy liegt, läuft ohne Verbindung; alles andere braucht unterwegs die zweite Adresse. Offline-Alben
speichert die Seite selbst, sie fehlen deshalb im Auto.

Android Auto zeigt Apps, die nicht aus dem Play Store kommen, erst nach einer Freigabe auf dem Handy:

1. Einstellungen › Apps › Android Auto › *Zusätzliche Einstellungen in der App*.
2. Ganz unten zehnmal auf *Version und Berechtigungsinfo* tippen und die Entwicklereinstellungen erlauben.
3. Oben rechts ⋮ › *Entwicklereinstellungen* › *Unbekannte Quellen* einschalten.
4. Handy neu mit dem Auto verbinden. Fehlt das Symbol noch: *Launcher anpassen* in denselben Einstellungen.

## Podcasts ohne Netz

Ab Version 1.2 merkt sich die App die Oberfläche des Servers (`Shell`) und öffnet sie ohne Verbindung unter derselben Adresse.
Dort zeigt sie, was auf dem Handy liegt: Hörbücher, Folgen und die Offline-Alben dieser Adresse. `offline.html` erscheint nur noch,
wenn die Oberfläche noch nie geladen wurde.

Ab Version 1.1: In jeder Folge eines Abos steht „Aufs Handy laden“. Androids Download-Dienst holt die Datei über den Server, auch
wenn die App zu ist. Ohne Verbindung öffnet die App von selbst die Seite „Auf diesem Handy“ mit den gespeicherten Folgen, Kapiteln
und „Vom Handy entfernen“. Bei Verbindung gleicht sie mit dem Server ab, wo du aufgehört hast; das Neuere zählt. Die Dateien
gehören zur App: Wird sie deinstalliert, sind sie weg.

Hörbücher laufen über denselben Weg, ohne neue App-Version: Der Server macht aus dem ganzen Buch eine Datei (AAC, ein Kapitel je
Titel) und gibt ihr eine Nummer ab 1.000.000.000.000, weit über denen der Folgen (`backend/app/services/audiobook_files.py`).

## Bauen

Braucht JDK 17 oder neuer, Gradle 8.14 und das Android-SDK (Plattform 35); `ANDROID_HOME` zeigt darauf.

```bash
cd android
gradle testDebugUnitTest lintDebug
AUDIOBANK_KEYSTORE_PROPERTIES=/pfad/zu/keystore.properties gradle assembleRelease
# → app/build/outputs/apk/release/app-release.apk
```

Vor jeder neuen Fassung `versionCode` und `versionName` in `app/build.gradle` erhöhen.

**Signaturschlüssel:** `audiobank-app.jks` und `keystore.properties` (mit dem Passwort) gehören nicht ins Repository. Android nimmt
ein Update nur an, wenn es mit demselben Schlüssel signiert ist. Geht er verloren, muss die App auf jedem Gerät neu
installiert werden, deshalb eine Kopie außerhalb des PCs aufbewahren.

## Aufbau

- `MainActivity` – Fenster mit der Weboberfläche, Lautstärketasten in der App, Wahl der Adresse
- `PlaybackService` – Android Auto, Sperrbildschirm, Tasten bei ausgeschaltetem Bildschirm, Musik auf dem Handy im Hintergrund
- `Hub` – Verbindung zum Server (`/api/players/events`), sendet Lautstärke und Tastendrücke
- `Episodes`, `Position` – Podcast-Folgen auf dem Handy: laden, abspielen, Hörstelle abgleichen; Oberfläche in `assets/offline.html`
- `CarMenu`, `Covers` – was das Auto-Display auflistet, und die Bilder dazu
- `PhoneStream`, `Mp3Frames` – das Handy als Player des Servers ohne die Seite, für das Auto. Tut dasselbe wie `frontend/src/phone.ts`
  mit derselben Kennung; solange es läuft, hält `assets/page.js` den Player der Seite still
- `Shell` – die Oberfläche des Servers, gespeichert für die Zeit ohne Verbindung
- `Zones`, `KeySteps` – was die Tasten regeln und wie schnell
- `assets/page.js` – meldet der App, welcher Lautsprecher gewählt ist. Verlässt sich auf `linernotes.zone` und
  `linernotes.phone.id` im localStorage der Seite: werden sie im Frontend umbenannt, muss diese Datei mit.
