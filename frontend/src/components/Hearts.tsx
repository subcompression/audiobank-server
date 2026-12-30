import { useEffect, useState } from "react";
import { api, type HeartAlbum, type TitleRef } from "../api";
import type { TidalItem, Track } from "../types";
import { HEARTS_CHANGED } from "./ActionMenu";
import { Heart } from "./icons";
import { attempt } from "./notify";

const STREAMED = /^tidal:\/\/\d+\.\w+$/;

/** A title as the server gives it, for a heart; null for radio, podcasts and the like. */
export function libraryTitle(t: Track): TitleRef | null {
  if (!t.title) return null;
  const named = { artist: t.artist ?? "", title: t.title };
  if (t.url && STREAMED.test(t.url)) {
    const cover = t.coverid ?? t.artwork_track_id;
    return { ...named, url: t.url, album: t.album, image: t.artwork_url ?? (cover ? `cover:${cover}` : null) };
  }
  return typeof t.id === "number" && t.id > 0 && t.source === "local" ? { ...named, lms_track_id: t.id } : null;
}

/** The running title: with its album, because a player can name another artist than the library. */
export function runningTitle(t: Track): TitleRef | null {
  const title = libraryTitle(t);
  return title && t.album_id ? { ...title, lms_album_id: t.album_id } : title;
}

/** A title from TIDAL's own lists. */
export function streamedTitle(t: TidalItem, album?: string): TitleRef | null {
  if (!t.url || !STREAMED.test(t.url)) return null;
  return { artist: t.subtitle ?? "", title: t.title, url: t.url, album, image: t.image };
}

const changed = () => window.dispatchEvent(new Event(HEARTS_CHANGED));
const said = (on: boolean) => (on ? "Zu den Lieblingen hinzugefügt" : "Aus den Lieblingen entfernt");

export interface TitleHearts {
  /** undefined: not known (yet), or a title that can't have one */
  on: (i: number) => boolean | undefined;
  toggle: (i: number) => Promise<void>;
  name: (i: number) => string;
}

/** The hearts of a list of titles, asked for all at once. */
export function useTitleHearts(titles: (TitleRef | null)[]): TitleHearts {
  const names = titles.map((t) => ({
    artist: t?.artist ?? "", title: t?.title ?? "",
    ...(t?.lms_album_id && { lms_album_id: t.lms_album_id, lms_track_id: t.lms_track_id, url: t.url }),
  }));
  const key = JSON.stringify(names);
  const [state, setState] = useState<{ key: string; on: boolean[] } | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    const again = () => setRound((n) => n + 1);
    window.addEventListener(HEARTS_CHANGED, again);
    return () => window.removeEventListener(HEARTS_CHANGED, again);
  }, []);
  useEffect(() => {
    const asked = (JSON.parse(key) as typeof names).slice(0, 1000).map((n) => ({ ...n, title: n.title || "?" }));
    if (!asked.length) return;
    const ctl = new AbortController();
    api.titleHearts(asked, ctl.signal).then((r) => setState({ key, on: r.on }), () => {});
    return () => ctl.abort();
  }, [key, round]);

  const on = (i: number) => (titles[i] && state?.key === key ? state.on[i] : undefined);
  return {
    on,
    name: (i) => titles[i]?.title ?? "",
    toggle: async (i) => {
      const title = titles[i];
      const next = !on(i);
      if (title && (await attempt(() => api.setTitleHeart(title, next), said(next)))) changed();
    },
  };
}

function HeartButton({ on, name, onToggle }: { on: boolean; name: string; onToggle: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const label = on ? `${name} aus den Lieblingen entfernen` : `${name} zu den Lieblingen`;
  return (
    <button type="button" className={on ? "icon-btn heart on" : "icon-btn heart"} aria-pressed={on} aria-label={label}
      title={on ? "Aus den Lieblingen entfernen" : "Zu den Lieblingen"} disabled={busy}
      onClick={(e) => { e.stopPropagation(); setBusy(true); void onToggle().finally(() => setBusy(false)); }}
      onKeyDown={(e) => e.stopPropagation()}>
      <Heart filled={on} />
    </button>
  );
}

/** The heart of title number `i` of the list `hearts` was asked for. */
export function TitleHeart({ hearts, i }: { hearts: TitleHearts; i: number }) {
  const on = hearts.on(i);
  if (on === undefined) return null;
  return <HeartButton on={on} name={hearts.name(i)} onToggle={() => hearts.toggle(i)} />;
}

export function AlbumHeart(p: {
  lmsAlbumId: number | null; artist: string; title: string; tidalItemId?: string; image: string | null;
}) {
  const [on, setOn] = useState<boolean | null>(null);
  const album: HeartAlbum = p.lmsAlbumId != null ? { lms_album_id: p.lmsAlbumId } : { artist: p.artist, title: p.title };
  const key = JSON.stringify(album);
  useEffect(() => {
    let ctl = new AbortController();
    const ask = () => {
      ctl.abort();
      ctl = new AbortController();
      api.albumHeart(JSON.parse(key) as HeartAlbum, ctl.signal).then((r) => setOn(r.on), () => {});
    };
    setOn(null);
    ask();
    window.addEventListener(HEARTS_CHANGED, ask);
    return () => { ctl.abort(); window.removeEventListener(HEARTS_CHANGED, ask); };
  }, [key]);
  if (on === null) return null;
  const toggle = async () => {
    const more = { href: window.location.hash, image: p.image, tidal_item_id: p.tidalItemId };
    if (await attempt(() => api.setAlbumHeart({ ...album, ...more }, !on), said(!on))) changed();
  };
  return <HeartButton on={on} name={p.title} onToggle={toggle} />;
}
