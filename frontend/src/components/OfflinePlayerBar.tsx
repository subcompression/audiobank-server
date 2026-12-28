import { duration } from "../format";
import { phoneControl, phoneCover, usePhonePlayer } from "../phoneEpisodes";
import { next, previous, stop, toggle, useOfflinePlayer } from "../offline/player";
import { useBlobUrl } from "../views/Offline";
import { Cover } from "./Cover";
import { Next, Pause, Play, Prev } from "./icons";

/** Mini player for music played from this device (offline albums). Replaces the zone mini player while active. */
export function OfflinePlayerBar() {
  const p = useOfflinePlayer();
  const cover = useBlobUrl(p.album?.cover);
  if (!p.album) return null;
  const t = p.album.tracks[p.index];
  const pct = p.duration ? Math.min(100, (p.position / p.duration) * 100) : 0;

  return (
    <div className="mini offline-mini">
      <div className="line" style={{ width: `${pct}%` }} />
      <a href="#/offline" className="thumb"><Cover src={cover} alt={p.album.title} /></a>
      <div className="main">
        <a href="#/offline" className="ti" style={{ display: "block" }}>{t?.title}</a>
        <div className="su">{p.error ?? <>Auf diesem Gerät · {t?.artist ?? p.album.artist}</>}</div>
      </div>
      <div className="offline-mini-ctl">
        <button className="icon-btn" aria-label="Vorheriger Titel" onClick={() => void previous()}><Prev /></button>
        <button className="icon-btn" aria-label={p.playing ? "Pause" : "Abspielen"} onClick={toggle}>{p.playing ? <Pause /> : <Play />}</button>
        <button className="icon-btn" aria-label="Nächster Titel" onClick={() => void next()}><Next /></button>
      </div>
      <button className="icon-btn" aria-label="Offline-Wiedergabe beenden" title="Beenden" onClick={stop}>✕</button>
    </div>
  );
}

/** The same for an audiobook or episode the Android app plays from its files. */
export function PhonePlayerBar() {
  const p = usePhonePlayer();
  if (!p) return null;
  const chapter = p.item.chapters?.filter((c) => c.start <= p.position + 0.5).at(-1);
  return (
    <div className="mini offline-mini">
      <div className="line" style={{ width: `${p.duration ? Math.min(100, (p.position / p.duration) * 100) : 0}%` }} />
      <a href="#/phone" className="thumb"><Cover src={phoneCover(p.item)} alt="" /></a>
      <div className="main">
        <a href="#/phone" className="ti" style={{ display: "block" }}>{p.item.title}</a>
        <div className="su">Auf diesem Gerät · {chapter ? chapter.title : duration(p.position)}</div>
      </div>
      <div className="offline-mini-ctl">
        <button className="icon-btn" aria-label={p.playing ? "Pause" : "Abspielen"} onClick={phoneControl.toggle}>{p.playing ? <Pause /> : <Play />}</button>
      </div>
      <button className="icon-btn" aria-label="Wiedergabe vom Gerät beenden" title="Beenden" onClick={phoneControl.stop}>✕</button>
    </div>
  );
}
