# Musik per Sprache: Schnittstelle für Home Assistant

Home Assistant versteht den Satz, audiobank stellt die Musik zusammen, Lyrion spielt sie.

```
POST /api/voice/play
Authorization: Bearer <Zugangsschlüssel>
{"artist": "Nick Drake", "room": "Wohnzimmer"}
```

| Feld | |
|---|---|
| `artist` | Künstler, auch ein ganzer Wunsch: „was wie Nick Drake im Wohnzimmer“ |
| `room` | Name des Players in Lyrion oder sein Anfang. Fehlt er, zählt das Ende von `artist` |
| `volume` | 0 bis 100. Fehlt sie, zählt eine Angabe im Wunsch: „… in der Küche auf 20 %“ |
| `play` | `false`: nur antworten, nichts abspielen (zum Ausprobieren) |

Die Antwort hat immer Status 200, `ok` und in `say` einen Satz zum Vorlesen, auch wenn nichts gefunden wurde.
Nur ein falscher Schlüssel (401) und eine unvollständige Anfrage (422) sind Fehler.

```json
{"ok": true, "say": "Ich spiele Musik wie Nick Drake im Wohnzimmer.", "source": "library", "tracks": 50}
{"ok": false, "say": "Kann finde ich nicht. Meintest du Ken?", "reason": "artist_unsure"}
```

## Was gespielt wird

- Bis zu 50 Titel vom Künstler und von ähnlichen aus der Sammlung. Sie ersetzen die Warteschlange im Raum.
- Sind weniger als drei Künstler dafür da: das TIDAL-Radio des Künstlers, ohne TIDAL seine eigenen Titel.
- Namen werden nach Schreibung und Klang verglichen („Splint“ = Slint). Ist das Ergebnis unsicher, kommt eine Rückfrage.
- Nennt der Wunsch eine Lautstärke, wird sie vor dem Start eingestellt, in allen Räumen, die mit dem genannten gruppiert
  sind, höchstens bis zur Grenze der jeweiligen Zone. Sonst bleibt sie, wie sie ist. Hat die Zone eine feste Lautstärke, sagt audiobank das und spielt nichts.
- Ausgeblendete Zonen zählen nicht.

## Rückfrage nach dem Raum

Fehlt der Raum oder passt er nicht, fragt audiobank nach und merkt sich den Wunsch zwei Minuten lang. Die Antwort:

```
POST /api/voice/room
{"room": "Küche"}          oder „in der Küche auf 20 %“
```

Es zählt nur der letzte Wunsch. Ist keiner offen, kommt `"reason": "nothing_open"`.

## Freie Wünsche

„Leg mal was Jazziges aus den Sechzigern in der Küche auf, 20 Prozent“: ein ganzer Satz statt Künstler und Raum.
Ohne `OLLAMA_URL` ist das aus, alles andere verhält sich gleich.

```
POST /api/voice/wish
{"wish": "Leg mal was Jazziges aus den Sechzigern in der Küche auf, 20 Prozent"}
```

`room`, `volume` und `play` gehen wie oben. Die Rückfrage nach dem Raum auch, die Antwort geht ebenfalls an `/api/voice/room`.

| Wunsch | wer ihn liest |
|---|---|
| Raum, Lautstärke, Jahrzehnt | immer fester Code, nie das Modell |
| „was wie Slint“, „in Richtung Slint“, „wie Slint, aber ruhiger“ | fester Code |
| „Radiohead“, „Kind of Blue von Miles Davis“, „das neue Album von Low“ | fester Code, wenn der Name in der Sammlung steht |
| Musikrichtung, Stimmung, Anlass, alles andere | Sprachmodell |

- Was das Modell nennt, zählt nur, wenn es im Satz steht (Künstler, Album, Musikrichtung) und in der Sammlung vorkommt.
  Findet sich nichts, sagt audiobank das und spielt nichts.
- Musikrichtungen sind die Tags der Künstler (ListenBrainz). Für Künstler ohne Tags zählt das Genre in den Dateien.
- Jahrzehnte richten sich nach dem Jahr der ersten Veröffentlichung.
- **Stimmungen sind geschätzt.** Die Sammlung kennt keine. audiobank leitet sie aus den Musikrichtungen der Künstler ab
  (Tabelle `MOODS` in `services/wishes.py`): ruhig, entspannt, fröhlich, melancholisch, energisch, tanzbar, düster.
  Beurteilt wird der Künstler, nicht der einzelne Titel. Künstler ohne Tags kommen dabei nicht vor.
- Bis zu 50 Titel von höchstens zwölf Künstlern, jedes Mal neu gemischt. Sterne zählen wie in den Mixes. Keine Hörbücher.

### Sprachmodell einrichten

[Ollama](https://ollama.com) auf dem eigenen Rechner, am besten auf demselben wie audiobank. Das Modell `qwen3.5:4b` braucht
rund 3,5 GB Platz und 4 GB Arbeitsspeicher, solange es geladen ist, und es bleibt geladen.

**Neben audiobank in Docker**, von außen nicht erreichbar. Beim fertigen Image in der `docker-compose.yml` unter `services:` ergänzen:

```yaml
  ollama:
    image: ollama/ollama
    restart: unless-stopped
    volumes:
      - ollama:/root/.ollama
```

Ganz unten unter `volumes:` kommt `ollama:` dazu, und bei `audiobank` unter `environment:` die Zeile
`OLLAMA_URL: http://ollama:11434`. Dann:

```bash
docker compose up -d ollama
docker compose exec ollama ollama pull qwen3.5:4b
docker compose up -d
```

**Ollama läuft schon woanders:** dort `ollama pull qwen3.5:4b` und bei audiobank `OLLAMA_URL=http://<Rechner>:11434` eintragen (selbst
gebaut: in der `.env`). Ollama hört ab Werk nur auf den eigenen Rechner. Damit der Container von audiobank es erreicht, muss es mit
`OLLAMA_HOST` für das Netz geöffnet werden.

Beim Start lädt audiobank das Modell und lässt es die immer gleiche
Anweisung einmal lesen; danach dauert ein Wunsch etwa zwei Sekunden (gemessen auf einem Core i7-1260P mit sechs Kernen, ohne
Grafikkarte). Direkt nach einem Neustart von Ollama dauert der erste länger. Ollama hat keinen Zugangsschutz: nicht ins Internet
freigeben.

### Home Assistant

`audiobank.yaml`, zusätzlich:

```yaml
audiobank_wish:
  url: "http://localhost:8000/api/voice/wish"
  method: post
  content_type: "application/json"
  timeout: 25
  headers:
    Authorization: !secret audiobank_key
  payload: "{{ {'wish': wunsch} | tojson }}"
```

`automations.yaml`: **ersetzt** `audiobank_musik_wie`. Beide zusammen würden bei „Spiel was wie …“ zweimal auslösen.
`audiobank_raum` bleibt.

```yaml
- id: audiobank_wunsch
  alias: "audiobank: freier Musikwunsch"
  description: Schickt den ganzen Satz an audiobank und spricht die Antwort.
  mode: parallel
  triggers:
    - trigger: conversation
      command:
        - "(Spiel|Spiele) {wunsch}"
        # „Mach“ und „Leg“ nur mit „was“, „etwas“ oder „Musik“, sonst fängt der Satz „Mach das Licht an“ ab
        - "(Mach|Mache|Leg|Lege) [mir] [bitte] [mal] (was|etwas|irgendwas|Musik) {wunsch}"
        - "(Mach|Mache|Leg|Lege) (im|in der|in dem) {ort} [bitte] [mal] (was|etwas|irgendwas|Musik) {wunsch}"
        - "Ich (möchte|will|würde gerne) {wunsch} hören"
  conditions: []
  actions:
    # „Mach etwas Licht an“ ist kein Musikwunsch. Leiser, aus und weiter versteht audiobank selbst.
    - if:
        - condition: template
          value_template: >-
            {{ trigger.sentence | regex_search('^(mach|leg)e? .*\\b(licht|lampen?)\\b', ignorecase=True) }}
      then:
        - set_conversation_response: "Das habe ich nicht verstanden."
        - stop: "Kein Musikwunsch"
    - action: rest_command.audiobank_wish
      data:
        wunsch: "{{ trigger.sentence }}"
      response_variable: antwort
      continue_on_error: true
    - set_conversation_response: >-
        {{ antwort.content.say if antwort is defined and antwort.status == 200
           else 'audiobank ist gerade nicht erreichbar.' }}
```

## Musik steuern

„Mach die Musik aus“, „Weiter“, „Nächstes Lied“, „Etwas leiser“, „Musik im Bad aus“. Feste Regeln (`services/controls.py`), kein Sprachmodell.

```
POST /api/voice/control
{"command": "Mach die Musik aus"}
```

| Satz | Wirkung |
|---|---|
| „Stopp“, „Musik aus“, „Pause“, „Hör auf“, „Ruhe“ | hält alles an, was in den Räumen läuft; die Stelle bleibt. Ein Handy nur, wenn sonst nichts läuft |
| „Weiter“, „Spiel weiter“, „Musik wieder an“ | setzt fort, was zuletzt per Sprache angehalten wurde, sonst das einzige Angehaltene. Läuft schon Musik, passiert nichts |
| „Nächstes Lied“, „Überspringen“, „Vorheriges Lied“ | dort, wo Musik läuft |
| „Leiser“, „Etwas leiser“, „Viel leiser“ | jeder Raum der Gruppe von seinem Stand aus, höchstens 10, 5, 20 Punkte, nie unter 3 |
| „Lauter“, „Etwas lauter“, „Viel lauter“ | höchstens 5, 2, 10 Punkte, nie über die Grenze der Zone |
| „Musik auf 20 Prozent“ | genau diese Lautstärke |

- Mit Raum gilt es nur dort. Anhalten, Fortsetzen und Titelwechsel betreffen immer die ganze Gruppe, die Antwort nennt alle Räume. Die Lautstärke ändert sich nur im genannten Raum.
- Läuft in mehreren unabhängigen Räumen Musik, fragt audiobank bei Lautstärke und Titelwechsel nach dem Raum (Antwort an `/api/voice/room`).
- Eine feste Lautstärke bleibt fest.
- Dieser Weg startet nie neue Musik. `/api/voice/wish` versteht dieselben Befehle.

`audiobank.yaml`, zusätzlich:

```yaml
audiobank_control:
  url: "http://localhost:8000/api/voice/control"
  method: post
  content_type: "application/json"
  timeout: 10
  headers:
    Authorization: !secret audiobank_key
  payload: "{{ {'command': befehl} | tojson }}"
```

`automations.yaml`, zusätzlich. Räume hier ergänzen wie bei `audiobank_raum`:

```yaml
- id: audiobank_steuern
  alias: "audiobank: Musik steuern"
  description: Stopp, weiter, nächstes Lied, leiser. Nur Sätze, in denen es um Musik geht.
  mode: parallel
  triggers:
    - trigger: conversation
      command:
        - "(Stopp|Stop|Pause|Ruhe|Weiter|Leiser|Lauter) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [bitte]"
        - "[noch] [etwas|ein bisschen|ein wenig|viel|deutlich] (leiser|lauter) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Musik|Wiedergabe) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] (aus|an|wieder an|stopp|stop|stoppen|anhalten|pausieren|pause|weiter|fortsetzen|[noch] [etwas|ein bisschen|ein wenig|viel|deutlich] (leiser|lauter)) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Musikstopp|Musikstoppen|Musikaus)"
        - "(Mach|Mache|Schalt|Schalte|Dreh|Drehe|Stell|Stelle) [bitte] [mal] [jetzt] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] (die Musik|Musik|die Wiedergabe|das Radio) [bitte] [mal] [jetzt] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] (aus|ab|an|ein|wieder an|wieder ein|[noch] [etwas|ein bisschen|ein wenig|viel|deutlich] (leiser|lauter)) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Mach|Mache|Dreh|Drehe|Stell|Stelle) [bitte] [mal] [jetzt] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [es] [bitte] [mal] [jetzt] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [noch] [etwas|ein bisschen|ein wenig|viel|deutlich] (leiser|lauter) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Stopp|Stop|Stoppe|Stoppen|Pausier|Pausiere|Beende) [bitte] [mal] [jetzt] (die Musik|Musik|es|das Lied) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [bitte]"
        - "(Halt|Halte) [bitte] [mal] [jetzt] (die Musik|Musik|die Wiedergabe|das Radio) [bitte] [mal] [jetzt] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] an [bitte]"
        - "(Mach|Mache) [bitte] [mal] [jetzt] [eine] [kurze] (Pause|weiter) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [bitte]"
        - "(Hör|Höre) [bitte] [mal] [jetzt] auf [zu spielen|mit der Musik] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] [bitte]"
        - "Sei [bitte] [mal] [jetzt] (still|leise|ruhig)"
        - "(Keine Musik|Genug Musik|Schluss mit der Musik|Schluss mit Musik) [mehr] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "[Das|Den|Zum] (nächstes|nächste|nächster|nächsten|vorheriges|vorherige|vorheriger|letztes) (Lied|Titel|Song|Stück) [bitte] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Überspringen|Überspring|Überspringe) [bitte] [das Lied|dieses Lied|den Titel|den Song] [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "(Lied|Titel) (überspringen|weiter|zurück) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "Ein (Lied|Titel) (weiter|zurück) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "[Die Musik] [ist] [viel] zu (laut|leise) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)]"
        - "Nicht so (laut|leise)"
        - "(Mach|Mache|Stell|Stelle|Dreh|Drehe|Setz|Setze) [bitte] [mal] [jetzt] (die Musik|die Lautstärke|Musik|es) [(im|in der|in dem|auf dem) (Wohnzimmer|Küche|Bad|Badezimmer|Handy)] auf {prozent}"
        - "(Lautstärke|Musik) [auf] {prozent} (Prozent|%)"
        - "Lautstärke {prozent}"
  conditions: []
  actions:
    - action: rest_command.audiobank_control
      data:
        befehl: "{{ trigger.sentence }}"
      response_variable: antwort
      continue_on_error: true
    - set_conversation_response: >-
        {{ antwort.content.say if antwort is defined and antwort.status == 200
           else 'audiobank ist gerade nicht erreichbar.' }}
```

## Zugangsschlüssel

audiobank legt ihn beim ersten Start an, nur für den eigenen Benutzer lesbar:

```bash
docker compose exec audiobank cat /data/voice_key.txt  # fertiges Image, im Ordner mit der docker-compose.yml
cat /opt/audiobank/data/backend/voice_key.txt          # Live
cat /opt/audiobank-dev/data/dev/backend/voice_key.txt  # Entwicklung
```

Neuer Schlüssel: Datei löschen und audiobank neu starten. Er schützt nur diese Schnittstelle, der Rest von audiobank
ist im Heimnetz offen. Deshalb weiterhin keinen Port im Router freigeben.

## Ausprobieren ohne Home Assistant

```bash
curl -s http://localhost:8000/api/voice/play -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $(cat /opt/audiobank/data/backend/voice_key.txt)" \
  -d '{"artist": "Splint", "room": "Badezimmer", "play": false}'
```

## Home Assistant

Geprüft mit Home Assistant 2026.12.3 im Host-Netz auf demselben Rechner, daher `localhost`. Der Ordner `config` gehört
root; Änderungen gehen über `docker exec homeassistant …`.

`secrets.yaml` (nur für root lesbar): `audiobank_key: "Bearer <Zugangsschlüssel>"`

`configuration.yaml`: `rest_command: !include audiobank.yaml`

`audiobank.yaml`:

```yaml
audiobank_play:
  url: "http://localhost:8000/api/voice/play"
  method: post
  content_type: "application/json"
  timeout: 20
  headers:
    Authorization: !secret audiobank_key
  payload: "{{ {'artist': wunsch} | tojson }}"

# Antwort auf „In welchem Raum soll ich das spielen?“
audiobank_room:
  url: "http://localhost:8000/api/voice/room"
  method: post
  content_type: "application/json"
  timeout: 20
  headers:
    Authorization: !secret audiobank_key
  payload: "{{ {'room': raum} | tojson }}"
```

`automations.yaml`:

```yaml
- id: audiobank_raum
  alias: "audiobank: Antwort auf die Frage nach dem Raum"
  description: >-
    „Küche“ oder „in der Küche auf 20 %“ nach der Rückfrage. Neue Räume hier ergänzen.
    Ohne offenen Wunsch sagt audiobank das.
  mode: parallel
  triggers:
    - trigger: conversation
      command:
        - "[im|ins|in der|in die|in dem|auf dem] (Wohnzimmer|Küche|Bad|Badezimmer|Handy) [bitte]"
        - "[im|ins|in der|in die|in dem|auf dem] (Wohnzimmer|Küche|Bad|Badezimmer|Handy) (auf|bei|mit|Lautstärke) {lautstaerke}"
  conditions: []
  actions:
    - action: rest_command.audiobank_room
      data:
        raum: "{{ trigger.sentence | regex_replace('[ ,]+bitte[.!]*$', '') }}"
      response_variable: antwort
      continue_on_error: true
    - set_conversation_response: >-
        {{ antwort.content.say if antwort is defined and antwort.status == 200
           else 'audiobank ist gerade nicht erreichbar.' }}

- id: audiobank_musik_wie
  alias: "audiobank: Spiel was wie …"
  description: Schickt den Wunsch an audiobank und spricht die Antwort. Der Raum gehört ans Ende des Satzes.
  mode: parallel
  triggers:
    - trigger: conversation
      command:
        - "(Spiel|Spiele) [mir] [bitte] [mal] (was|etwas|irgendwas|sowas|so was|Musik|ähnliche Musik) [ähnliches|Ähnliches] wie {wunsch}"
        - "(Spiel|Spiele) [mir] [bitte] [mal] (ähnliches|Ähnliches) wie {wunsch}"
  conditions: []
  actions:
    - action: rest_command.audiobank_play
      data:
        wunsch: "{{ trigger.slots.wunsch | regex_replace('[ ,]+bitte[.!]*$', '') }}"
      response_variable: antwort
      continue_on_error: true
    - set_conversation_response: >-
        {{ antwort.content.say if antwort is defined and antwort.status == 200
           else 'audiobank ist gerade nicht erreichbar.' }}
```

Der ganze Rest des Satzes geht als `wunsch` an audiobank, das den Raum am Ende selbst erkennt. Nach dem ersten
Einrichten Home Assistant neu starten. Spätere Änderungen lassen sich unter *Entwicklerwerkzeuge › YAML* neu laden.

Die Räume, die als Antwort auf die Rückfrage gelten, stehen in `audiobank_raum`. Neue Räume dort ergänzen.

Ohne Ton testen: In Assist „Spiel was wie Nick Drake“ eintippen. Die Antwort muss „In welchem Raum soll ich das
spielen?“ heißen.
