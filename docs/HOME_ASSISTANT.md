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
