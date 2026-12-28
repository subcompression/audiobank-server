import { useEffect, useState } from "react";
import { ChapterList } from "../components/Chapters";
import { Cover } from "../components/Cover";
import { Next, Pause, Play, Prev } from "../components/icons";
import { Position } from "../components/PlayerBar";
import { duration } from "../format";
import { playAlbum, toggle, useOfflinePlayer } from "../offline/player";
import { formatBytes, getQuality, remove, setQuality, useOffline, type SavedAlbum } from "../offline/store";
import {
  isBook, phoneCanKeep, phoneControl, phoneCover, playOnPhone, removeFromPhone, usePhoneEpisodes, usePhonePlayer, type PhoneEpisode,
} from "../phoneEpisodes";
import { useZone } from "../state";
import { minutes } from "./Podcasts";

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

export type Kept = "all" | "albums" | "books" | "episodes";
const HEADLINE: Record<Kept, string> = { all: "Auf diesem Gerät", albums: "Alben", books: "Hörbücher", episodes: "Podcasts" };

/** "Auf diesem Gerät": albums, audiobooks and episodes that play without the server. Without a connection it also
 *  stands in for the start page and the lists of each kind (`only`). */
export function OfflineView({ only = "all" }: { only?: Kept }) {
  const { albums, jobs } = useOffline();
  const phone = usePhoneEpisodes() ?? [];
  const { away } = useZone();
  const newest = (a: PhoneEpisode, b: PhoneEpisode) => String(b.published).localeCompare(String(a.published));
  const list = only === "all" || only === "albums" ? [...albums.values()].sort((a, b) => b.savedAt - a.savedAt) : [];
  const books = only === "all" || only === "books" ? phone.filter(isBook).sort(newest) : [];
  const episodes = only === "all" || only === "episodes" ? phone.filter((e) => !isBook(e)).sort(newest) : [];
  const total = list.reduce((s, a) => s + a.bytes, 0) + [...books, ...episodes].reduce((s, e) => s + e.bytes, 0);
  const count = list.length + books.length + episodes.length;

  return (
    <div className="page">
      <h1 className="h-display">{HEADLINE[only]}</h1>
      {(count > 0 || jobs.size > 0) && (
        <div className="meta">
          <span>{formatBytes(total)}</span>
          {jobs.size > 0 && <span>{jobs.size} lädt</span>}
        </div>
      )}
      {count === 0 && <p className="muted" style={{ marginTop: 28 }}><NothingKept only={only} away={away} /></p>}
      {books.length > 0 && (
        <section>
          {only === "all" && <h2 className="h-section">Hörbücher</h2>}
          <div className="offline-list">{books.map((e) => <PhoneRow key={e.id} item={e} />)}</div>
        </section>
      )}
      {episodes.length > 0 && (
        <section>
          {only === "all" && <h2 className="h-section">Podcasts</h2>}
          <div className="offline-list">{episodes.map((e) => <PhoneRow key={e.id} item={e} />)}</div>
        </section>
      )}
      {list.length > 0 && (
        <section>
          {only === "all" && <h2 className="h-section">Alben</h2>}
          <div className="offline-list">{list.map((a) => <OfflineAlbumRow key={a.album_id} album={a} away={away} />)}</div>
        </section>
      )}
      {!away && <QualityPick />}
    </div>
  );
}

function NothingKept({ only, away }: { only: Kept; away: boolean }) {
  const what = { all: "", albums: " kein Album", books: " kein Hörbuch", episodes: " keine Folge" }[only];
  if (away) return <>Auf diesem Gerät ist noch{what || " nichts"} gespeichert. Das geht, sobald audiobank wieder erreichbar ist.</>;
  return (
    <>
      Noch nichts gespeichert. Tippe auf der Seite eines Albums auf „Offline speichern“
      {phoneCanKeep() && " oder bei einem Hörbuch oder einer Podcast-Folge auf „Aufs Handy laden“"}, dann kannst du es auch
      unterwegs hören. Musik von TIDAL lässt sich nicht speichern.
    </>
  );
}

function QualityPick() {
  useOffline(); // tells when the choice changed
  const quality = getQuality();
  return (
    <div className="versions quality-pick" role="radiogroup" aria-label="Qualität für neue Album-Downloads">
      <span className="small muted">Qualität neuer Alben</span>
      <button role="radio" aria-checked={quality === "compact"} className={`version ${quality === "compact" ? "on" : ""}`}
        onClick={() => setQuality("compact")}><b>Kompakt</b><span>etwa ein Fünftel der Größe</span></button>
      <button role="radio" aria-checked={quality === "original"} className={`version ${quality === "original" ? "on" : ""}`}
        onClick={() => setQuality("original")}><b>Original</b><span>wie in der Bibliothek</span></button>
    </div>
  );
}

function stateOf(e: PhoneEpisode, position: number): string {
  if (e.state === "error") return "Laden hat nicht geklappt";
  if (e.state !== "ready") return (e.state === "waiting" ? "Wartet auf Netz" : "Lädt") + (e.total > 0 ? ` ${Math.floor((e.bytes / e.total) * 100)} %` : " …");
  if (e.played) return "gehört";
  if (position > 0) return e.duration ? `noch ${minutes(e.duration - position)}` : "angefangen";
  return e.duration ? minutes(e.duration) : "";
}

/** An audiobook or episode kept by the Android app; a tap on the title opens chapters and "remove". */
function PhoneRow({ item }: { item: PhoneEpisode }) {
  const [open, setOpen] = useState(false);
  const player = usePhonePlayer();
  const on = player?.id === item.id;
  const pos = on ? player.position : item.position;
  return (
    <div className={`offline-album ${on ? "current" : ""}`}>
      <div className="row">
        <button className="thumb" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-label="Einzelheiten zeigen">
          <Cover src={phoneCover(item)} alt="" />
        </button>
        <button className="info" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          <div className="ti">{item.title}</div>
          <div className="su">{[item.feed, stateOf(item, pos)].filter(Boolean).join(" · ")}</div>
        </button>
        {item.state === "ready" && (
          <button className="icon-btn play" aria-label={on && player.playing ? "Pause" : "Abspielen"}
            onClick={() => (on ? phoneControl.toggle() : playOnPhone(item.id))}>
            {on && player.playing ? <Pause /> : <Play />}
          </button>
        )}
      </div>
      {open && (
        <>
          {item.state === "ready" && <ChapterList chapters={item.chapters ?? []} pos={pos} onPick={(s) => playOnPhone(item.id, s)} />}
          <div className="btn-row" style={{ marginTop: 8 }}>
            <button className="btn ghost" onClick={() => { if (confirm(`„${item.title}“ von diesem Gerät löschen?`)) removeFromPhone(item.id); }}>
              {item.state === "loading" || item.state === "waiting" ? "Abbrechen" : `Vom Gerät löschen (${formatBytes(item.bytes)})`}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

/** The whole player for what the app plays from its files. */
export function PhonePlayerView() {
  const p = usePhonePlayer();
  if (!p) return <OfflineView />;
  const { item } = p;
  return (
    <div className="page">
      <div className="hero">
        <Cover src={phoneCover(item)} alt={item.title} />
        <div>
          <div className="kicker"><a href="#/offline">Auf diesem Gerät</a></div>
          <h1 className="h-display">{item.title}</h1>
          {item.feed && <div className="byline">{item.feed}</div>}
          <Position pos={p.position} length={p.duration} onSeek={phoneControl.seek} />
          <div className="btn-row">
            {!!item.chapters?.length && <button className="icon-btn" aria-label="Voriges Kapitel" title="Voriges Kapitel" onClick={phoneControl.previous}><Prev /></button>}
            <button className="btn primary" onClick={phoneControl.toggle}>{p.playing ? <><Pause /> Pause</> : <><Play /> Abspielen</>}</button>
            {!!item.chapters?.length && <button className="icon-btn" aria-label="Nächstes Kapitel" title="Nächstes Kapitel" onClick={phoneControl.next}><Next /></button>}
          </div>
        </div>
      </div>
      <ChapterList chapters={item.chapters ?? []} pos={p.position} onPick={phoneControl.seek} />
    </div>
  );
}

function OfflineAlbumRow({ album, away }: { album: SavedAlbum; away: boolean }) {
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
            {!away && <a className="btn ghost" href={`#/album/lms/${album.album_id}`}>Zum Album</a>}
            <button className="btn ghost" onClick={() => { if (confirm(`„${album.title}“ von diesem Gerät löschen?`)) void remove(album.album_id); }}>
              Vom Gerät löschen
            </button>
          </div>
        </>
      )}
    </div>
  );
}
