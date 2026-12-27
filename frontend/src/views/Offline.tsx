import { useEffect, useState } from "react";
import { Cover } from "../components/Cover";
import { Pause, Play } from "../components/icons";
import { duration } from "../format";
import { playAlbum, toggle, useOfflinePlayer } from "../offline/player";
import { formatBytes, getQuality, remove, setQuality, useOffline, type SavedAlbum } from "../offline/store";

/** Object URL for a stored Blob (cover), released again when it is no longer shown. */
export function useBlobUrl(blob: Blob | null | undefined): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!blob) return setUrl(null);
    const u = URL.createObjectURL(blob);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [blob]);
  return url;
}

/** "Auf diesem Gerät": albums kept for offline listening – plays without the server. */
export function OfflineView() {
  const { albums, jobs } = useOffline();
  const [estimate, setEstimate] = useState<{ usage?: number; quota?: number } | null>(null);
  const list = [...albums.values()].sort((a, b) => b.savedAt - a.savedAt);
  const total = list.reduce((s, a) => s + a.bytes, 0);
  const quality = getQuality();

  useEffect(() => {
    navigator.storage?.estimate?.().then(setEstimate).catch(() => undefined);
  }, [albums]);

  return (
    <div className="page">
      <div className="kicker">Auf diesem Gerät</div>
      <h1 className="h-display">Offline-Alben</h1>
      <div className="meta">
        <span>{list.length} {list.length === 1 ? "Album" : "Alben"}</span>
        <span>{formatBytes(total)}</span>
        {estimate?.quota ? <span>{formatBytes(Math.max(0, estimate.quota - (estimate.usage ?? 0)))} frei</span> : null}
        {jobs.size > 0 && <span>{jobs.size} lädt</span>}
      </div>

      <div className="versions quality-pick" role="radiogroup" aria-label="Qualität für neue Downloads">
        <span className="small muted">Qualität neuer Downloads</span>
        <button role="radio" aria-checked={quality === "compact"} className={`version ${quality === "compact" ? "on" : ""}`}
          onClick={() => setQuality("compact")}><b>Kompakt</b><span>etwa ein Fünftel der Größe</span></button>
        <button role="radio" aria-checked={quality === "original"} className={`version ${quality === "original" ? "on" : ""}`}
          onClick={() => setQuality("original")}><b>Original</b><span>wie in der Bibliothek</span></button>
      </div>

      {list.length === 0 ? (
        <p className="muted" style={{ marginTop: 28 }}>
          Noch nichts gespeichert. Tippe auf der Seite eines Albums auf „Offline speichern“, dann kannst du es auch
          unterwegs hören. Alben von TIDAL lassen sich nicht speichern.
        </p>
      ) : (
        <div className="offline-list">
          {list.map((a) => <OfflineAlbumRow key={a.album_id} album={a} />)}
        </div>
      )}
    </div>
  );
}

function OfflineAlbumRow({ album }: { album: SavedAlbum }) {
  const [open, setOpen] = useState(false);
  const cover = useBlobUrl(album.cover);
  const player = useOfflinePlayer();
  const current = player.album?.album_id === album.album_id;

  return (
    <div className={`offline-album ${current ? "current" : ""}`}>
      <div className="row">
        <button className="thumb" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-label="Titel zeigen">
          <Cover src={cover} alt={album.title} />
        </button>
        <button className="info" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          <div className="ti">{album.title}</div>
          <div className="su">
            {album.artist}{album.year ? ` · ${album.year}` : ""} · {album.tracks.length} Titel · {formatBytes(album.bytes)}
            {album.quality === "compact" ? " · kompakt" : " · Original"}
          </div>
        </button>
        <button className="icon-btn play" aria-label={current && player.playing ? "Pause" : "Abspielen"}
          onClick={() => (current ? toggle() : void playAlbum(album))}>
          {current && player.playing ? <Pause /> : <Play />}
        </button>
      </div>
      {open && (
        <>
          <ol className="offline-tracks">
            {album.tracks.map((t, i) => (
              <li key={t.id} className={current && player.index === i ? "on" : ""}>
                <button onClick={() => void playAlbum(album, i)}>
                  <span className="n">{t.tracknum ?? i + 1}</span>
                  <span className="t">{t.title}</span>
                  <span className="d">{duration(t.duration)}</span>
                </button>
              </li>
            ))}
          </ol>
          <div className="btn-row" style={{ marginTop: 8 }}>
            <a className="btn ghost" href={`#/album/lms/${album.album_id}`}>Zum Album</a>
            <button className="btn ghost" onClick={() => { if (confirm(`„${album.title}“ von diesem Gerät löschen?`)) void remove(album.album_id); }}>
              Vom Gerät löschen
            </button>
          </div>
        </>
      )}
    </div>
  );
}
