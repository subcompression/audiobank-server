import { Fragment, useState } from "react";
import { ConcertSettings } from "../components/ConcertSettings";
import { ListenBrainzSettings } from "../components/ListenBrainzSettings";
import { LibraryCleanup } from "../components/LibraryCleanup";
import { Problem } from "../components/States";
import { api } from "../api";
import { Gear } from "../components/icons";
import { LightToggle } from "../components/LightToggle";
import { ZoneIcon, ZoneSettingsDialog } from "../components/ZoneSettingsDialog";
import { isBrowserZone } from "../phone";
import { useAsync, useZone } from "../state";
import type { Player } from "../types";

// General settings: all zones and speakers, Lyrion (library, a few library switches, rescan)
// and the app itself. Everything else Lyrion can do stays in its own web interface.

const LIBRARY_PREFS: { id: string; label: string; hint: string }[] = [
  { id: "groupdiscs", label: "Mehr-CD-Alben zusammenfassen", hint: "CD 1, CD 2 … als ein Album" },
  { id: "variousArtistAutoIdentification", label: "Compilations erkennen", hint: "Alben vieler Künstler unter „Verschiedene“" },
  { id: "composerInArtists", label: "Komponisten bei den Künstlern", hint: "z. B. für Klassik" },
  { id: "conductorInArtists", label: "Dirigenten bei den Künstlern", hint: "" },
  { id: "bandInArtists", label: "Orchester & Bands bei den Künstlern", hint: "" },
  { id: "searchSubString", label: "Suche auch innerhalb von Wörtern", hint: "„beat“ findet auch „Beatles“" },
];

const nf = new Intl.NumberFormat("de-DE");

export function SettingsView() {
  return (
    <div className="page settings">
      <h1 className="h-display">Einstellungen</h1>
      <Zones />
      <Lyrion />
      <ConcertSettings />
      <ListenBrainzSettings />
      <section>
        <h2 className="h-section">App</h2>
        <div className="set-row">
          <span className="set-label">Darstellung</span>
          <LightToggle />
        </div>
      </section>
      <Technical />
    </div>
  );
}

function Zones() {
  const { overview, zoneId } = useZone();
  const [settingsFor, setSettingsFor] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  if (!overview) return null;
  const settingsOf = (id: string) => overview.settings.find((s) => s.player_id === id);
  const state = (p: Player) => (!p.connected ? "nicht verbunden" : !p.power ? "aus" : p.isplaying ? "spielt" : "bereit");
  const players = [...overview.players].sort((a, b) =>
    Number(!!settingsOf(a.playerid)?.hidden) - Number(!!settingsOf(b.playerid)?.hidden) || a.name.localeCompare(b.name, "de"));
  const toggleHidden = async (p: Player, hidden: boolean) => {
    setBusy(p.playerid);
    try { await api.setHidden(p.playerid, hidden); } finally { setBusy(null); }
  };
  return (
    <section>
      <h2 className="h-section">Lautsprecher <span className="count">{players.length}</span></h2>
      <ul className="set-zones">
        {players.map((p) => {
          const s = settingsOf(p.playerid);
          const browser = isBrowserZone(p.playerid, p.model);
          return (
            <li key={p.playerid} className={s?.hidden ? "is-hidden" : ""}>
              <ZoneIcon icon={s?.icon} className="set-zone-icon" />
              <div className="set-zone-main">
                <div className="set-zone-name">{p.name}{p.playerid === zoneId && <span className="small muted"> · ausgewählt</span>}</div>
                <div className="small muted">
                  {[p.modelname ?? p.model, state(p), s?.volume_mode === "fixed" ? `feste Lautstärke ${s.fixed_volume}` : null,
                    s?.max_volume != null && s.volume_mode !== "fixed" ? `max. ${s.max_volume}` : null, s?.hidden ? "ausgeblendet" : null]
                    .filter(Boolean).join(" · ")}
                </div>
              </div>
              {p.playerid !== zoneId && (
                <button type="button" className="btn ghost small-btn" disabled={busy === p.playerid}
                  title="Nur aus der Lautsprecherliste"
                  onClick={() => toggleHidden(p, !s?.hidden)}>{s?.hidden ? "Einblenden" : "Ausblenden"}</button>
              )}
              {!browser && (
                <button type="button" className="icon-btn zone-gear" aria-label={`Einstellungen für ${p.name}`}
                  onClick={() => setSettingsFor(p.playerid)}><Gear /></button>
              )}
            </li>
          );
        })}
      </ul>
      {settingsFor && <ZoneSettingsDialog playerId={settingsFor} onClose={() => setSettingsFor(null)} />}
    </section>
  );
}

function Lyrion() {
  const { data, error, reload } = useAsync((s) => api.lyrionInfo(s), [], "lyrion-info");
  const [prefs, setPrefs] = useState<Record<string, boolean> | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [confirmScan, setConfirmScan] = useState(false);
  const shown = prefs ?? data?.prefs ?? {};

  const toggle = async (id: string, on: boolean) => {
    setPrefs({ ...shown, [id]: on });
    try {
      const r = await api.saveLyrionPrefs({ [id]: on });
      setPrefs(r.prefs);
      setMsg("Gespeichert. Wirkt nach dem nächsten Einlesen der Bibliothek.");
    } catch (e) {
      setPrefs(null);
      setMsg((e as Error).message);
    }
  };
  const rescan = async () => {
    setConfirmScan(false);
    try {
      const r = await api.lyrionRescan();
      setMsg(r.started ? "Die Bibliothek wird neu eingelesen." : "Die Bibliothek wird gerade schon eingelesen.");
      window.setTimeout(reload, 1500);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  return (
    <section>
      <h2 className="h-section">Bibliothek</h2>
      {error && !data && <Problem error={error} retry={reload} />}
      {data && !data.connected && <Problem error="Der Musikserver ist gerade nicht erreichbar." retry={reload} />}
      {data?.connected && (
        <>
          <dl className="set-facts">
            <dt>Umfang</dt>
            <dd>{fmt(data.albums)} Alben · {fmt(data.artists)} Künstler · {fmt(data.songs)} Titel · {fmt(data.genres)} Genres
              {data.hours != null && <> · {fmt(data.hours)} Stunden Musik</>}</dd>
            <dt>Zuletzt eingelesen</dt>
            <dd>{data.rescan_running ? "läuft gerade …" : data.lastscan ? new Date(data.lastscan * 1000).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" }) : "–"}</dd>
          </dl>
          <div className="btn-row">
            {confirmScan ? (
              <>
                <button type="button" className="btn primary" onClick={rescan}>Jetzt neu einlesen</button>
                <button type="button" className="btn" onClick={() => setConfirmScan(false)}>Abbrechen</button>
              </>
            ) : (
              <button type="button" className="btn" disabled={data.rescan_running} onClick={() => setConfirmScan(true)}>
                Bibliothek neu einlesen
              </button>
            )}
          </div>
          {confirmScan && <p className="small muted">Liest neue und geänderte Dateien ein. Das kann einige Minuten dauern; die Musik läuft weiter.</p>}

          <h3 className="set-sub">Einlesen und Suche</h3>
          {LIBRARY_PREFS.map((p) => (
            <label key={p.id} className="set-row set-switch">
              <span className="set-label">
                {p.label}
                {p.hint && <span className="small muted">{p.hint}</span>}
              </span>
              <input type="checkbox" role="switch" checked={!!shown[p.id]} onChange={(e) => toggle(p.id, e.target.checked)} />
            </label>
          ))}
          {msg && <p className="small muted">{msg}</p>}
          <LibraryCleanup />
        </>
      )}
    </section>
  );
}

/** Everything technical in one place, folded away. */
function Technical() {
  const { data } = useAsync((s) => api.lyrionInfo(s), [], "lyrion-info");
  const { overview } = useZone();
  const webUi = `${window.location.protocol}//${window.location.hostname}:9000/`;
  return (
    <section>
      <details className="set-tech">
        <summary>Technische Angaben</summary>
        <dl className="set-facts">
          <dt>audiobank</dt><dd>
            Version {data?.app_version ?? "–"}
            {data?.source_url && <> · freie Software (<a className="artist-link" href="https://www.gnu.org/licenses/agpl-3.0.html" target="_blank" rel="noreferrer">AGPL</a>) · <a className="artist-link" href={data.source_url} target="_blank" rel="noreferrer">Quellcode ↗</a></>}
          </dd>
          <dt>Lyrion Music Server</dt>
          <dd>Version {data?.version ?? "–"} · <a className="artist-link" href={webUi} target="_blank" rel="noreferrer">Weboberfläche öffnen ↗</a></dd>
          {!!data?.media_dirs.length && <><dt>Musikordner</dt><dd>{data.media_dirs.join(", ")}</dd></>}
          {overview?.players.map((p) => (
            <Fragment key={p.playerid}>
              <dt>{p.name}</dt><dd>{[p.modelname ?? p.model, p.ip?.split(":")[0]].filter(Boolean).join(" · ")}</dd>
            </Fragment>
          ))}
        </dl>
        <p className="small muted">
          In der Datei <code>backend/.env</code> auf dem Server: <code>CONTACT</code> schaltet Konzerttermine von MusicBrainz ein,{" "}
          <code>LISTENBRAINZ_USER</code> bringt deinen früheren Hörverlauf in die Statistik.
        </p>
      </details>
    </section>
  );
}

function fmt(n: number | null | undefined): string {
  return n == null ? "–" : nf.format(n);
}
