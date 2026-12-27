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
- Die Lautstärke bleibt, wie sie ist. Ausgeblendete Zonen zählen nicht.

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
```

`automations.yaml`:

```yaml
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
Einrichten Home Assistant neu starten; spätere Änderungen lassen sich unter *Entwicklerwerkzeuge › YAML* neu laden.

Ohne Ton testen: In Assist „Spiel was wie Nick Drake“ eintippen. Die Antwort muss „In welchem Raum soll ich das
spielen?“ heißen.
