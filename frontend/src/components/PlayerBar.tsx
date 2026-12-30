import { useEffect, useRef, useState } from "react";
import { trackCover } from "../api";
import { duration } from "../format";
import { isBrowserZone, isPhone, phoneName, phoneWanted, usePhoneWaits } from "../phone";
import { usePosition, useZone } from "../state";
import { ArtistLinks } from "./ArtistLink";
import { Cover } from "./Cover";
import { groupLevel, groupOf, zoneLabel } from "./GroupVolume";
import { NavMute, NavSpeaker, NavVolume, Next, Pause, Play, Prev } from "./icons";
import { useDrag, useTransport } from "./transport";
import { VolumeControl } from "./VolumeControl";

/** The bar at the bottom of every page: what is playing, play/next, the speaker and its volume.
 *  On "Jetzt läuft" (full) the page shows cover and title, the bar has position and volume instead. */
export function PlayerBar({ full, onOpenZones }: { full: boolean; onOpenZones: () => void }) {
  const { zoneId, status, overview, connected } = useZone();
  const { playing, waiting, toggle, skip, seek } = useTransport();
  const pos = usePosition();
  const [volOpen, setVolOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  // the volume panel closes on a tap elsewhere and on Escape
  useEffect(() => {
    if (!volOpen) return;
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setVolOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setVolOpen(false);
    document.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [volOpen]);
  useEffect(() => setVolOpen(false), [zoneId, full]);

  const t = status?.current;
  const length = status?.duration ?? 0;
  const returning = isPhone(zoneId) && phoneWanted(); // this device, not listed again yet
  const zoneName = zoneLabel(overview, zoneId) ?? (overview && returning ? `${phoneName()} (verbindet …)` : overview ? "Lautsprecher wählen" : connected ? "Wird geladen …" : "Nicht verbunden");
  const idle = !overview || (zoneId && !status) ? "" : zoneId ? "Die Warteschlange ist leer" : "Kein Lautsprecher gewählt";
  const zone = overview?.players.find((p) => p.playerid === zoneId);
  // this device knows best itself whether its sound arrives; the server learns of it later
  const waits = usePhoneWaits() && returning && playing;
  const trouble = returning ? (zone && waits ? " (verbindet …)" : "") : zone && !zone.connected ? " (nicht verbunden)" : "";
  const group = groupOf(overview, zoneId);
  const level = group && overview ? groupLevel(overview, group)
    : zoneId && !isBrowserZone(zoneId) && status?.volume != null ? Math.abs(status.volume) : null;

  return (
    <div className={full ? "mini full" : "mini"} ref={ref} role="region" aria-label="Wiedergabe">
      {volOpen && zoneId && (
        <div className="mini-volume" role="dialog" aria-label={`Lautstärke ${zoneName}`}>
          <div className="small muted">{zoneName}</div>
          <VolumeControl />
        </div>
      )}
      {!full && t && <div className="line" style={{ width: `${length ? Math.min(100, (pos / length) * 100) : 0}%` }} />}

      {full ? (
        <Position pos={pos} length={length} onSeek={t && (!t.remote || t.source === "tidal" || status?.can_seek) ? seek : undefined} />
      ) : (
        <div className="mini-now">
          {t
            ? <a href="#/" className="thumb" aria-label="Jetzt läuft"><Cover src={trackCover(t, 120)} alt="" /></a>
            : <a href="#/" className="thumb empty" aria-label="Jetzt läuft" />}
          <div className="main">
            <a href="#/" className="ti">{t ? t.title : idle}</a>
            {t && (
              <div className="su">
                <ArtistLinks name={t.artist} lmsIds={t.artist_id} />
                {t.album && <a href="#/">{t.artist && " · "}{t.album}</a>}
              </div>
            )}
          </div>
        </div>
      )}

      <div className="mini-transport">
        <button className="icon-btn prev" aria-label="Vorheriger Titel" title="Vorheriger Titel" disabled={!t}
          aria-busy={waiting === "previous"} onClick={() => skip("previous")}><Prev /></button>
        <button className="icon-btn big" aria-label={playing ? "Pause" : "Abspielen"} title={playing ? "Pause" : "Abspielen"} disabled={!t}
          aria-busy={waits} onClick={toggle}>{playing ? <Pause /> : <Play />}</button>
        <button className="icon-btn" aria-label="Nächster Titel" title="Nächster Titel" disabled={!t}
          aria-busy={waiting === "next"} onClick={() => skip("next")}><Next /></button>
      </div>

      <button className="mini-zone" aria-label={`Lautsprecher wechseln, jetzt: ${zoneName}`} title="Lautsprecher wechseln" onClick={onOpenZones}>
        <NavSpeaker className={playing ? "on" : ""} />
        <span className="name">{zoneName}{trouble}</span>
      </button>

      {full ? <div className="mini-level"><VolumeControl /></div> : zoneId && (
        <button className="mini-vol" aria-label="Lautstärke" title="Lautstärke" aria-expanded={volOpen} onClick={() => setVolOpen((o) => !o)}>
          {status?.muted ? <NavMute /> : <NavVolume />}
          {level !== null && <span className="val">{status?.muted ? "stumm" : level}</span>}
        </button>
      )}
    </div>
  );
}

/** Elapsed time, a slider to drag or move with the arrow keys, total time. */
export function Position({ pos, length, onSeek }: { pos: number; length: number; onSeek?: (s: number) => void }) {
  const [value, change] = useDrag(pos, (v) => onSeek?.(v), 250);
  return (
    <div className="mini-position">
      <span>{duration(value)}</span>
      <input type="range" min={0} max={Math.max(1, Math.floor(length))} step={1} value={Math.min(Math.floor(value), Math.max(1, length))}
        disabled={!onSeek || !length} aria-label="Position im Titel" aria-valuetext={`${duration(value)} von ${duration(length)}`}
        onChange={(e) => change(Number(e.target.value))} />
      <span>{length ? duration(length) : ""}</span>
    </div>
  );
}
