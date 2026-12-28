import { useEffect, useState } from "react";
import { api, type RatedAlbum } from "../api";
import { notify } from "./notify";

/** Fired on window when an album got or lost its stars. */
export const RATED = "audiobank:rated";
export type RatedEvent = CustomEvent<{ lmsAlbumId: number | null; stars: number | null }>;

const ALL = [1, 2, 3, 4, 5];

export const starsText = (n: number) => "★".repeat(n) + "☆".repeat(5 - n);

/** Your stars for an album. Tapping the current number again takes them away. */
export function Stars({ artist, title, lmsAlbumId }: { artist: string; title: string; lmsAlbumId: number | null }) {
  const [stars, setStars] = useState<number | null | undefined>(undefined); // undefined: not known yet
  const [busy, setBusy] = useState(false);
  const album: RatedAlbum = lmsAlbumId != null ? { lms_album_id: lmsAlbumId } : { artist, title };
  const key = JSON.stringify(album);

  useEffect(() => {
    const ctl = new AbortController();
    setStars(undefined);
    api.stars(JSON.parse(key) as RatedAlbum, ctl.signal).then((r) => setStars(r.stars), () => {});
    return () => ctl.abort();
  }, [key]);

  if (stars === undefined) return <div className="stars" aria-hidden />; // keeps its place
  const rate = async (n: number) => {
    const before = stars;
    const next = n === stars ? null : n;
    setStars(next);
    setBusy(true);
    try {
      await api.setStars(album, next);
      window.dispatchEvent(new CustomEvent(RATED, { detail: { lmsAlbumId, stars: next } }));
    } catch (e) {
      setStars(before);
      notify((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stars" role="group" aria-label={stars ? `Deine Bewertung: ${stars} von 5 Sternen` : "Album bewerten"}>
      {ALL.map((n) => (
        <button key={n} type="button" disabled={busy} aria-pressed={n === stars} className={n <= (stars ?? 0) ? "on" : ""}
          aria-label={n === stars ? "Bewertung entfernen" : n === 1 ? "1 Stern" : `${n} Sterne`} onClick={() => rate(n)}>
          <svg viewBox="0 0 24 24" aria-hidden fill={n <= (stars ?? 0) ? "currentColor" : "none"} stroke="currentColor"
            strokeWidth="1.6" strokeLinejoin="round">
            <path d="M12 2.8l2.8 6 6.5.8-4.8 4.5 1.3 6.5L12 17.4l-5.8 3.2 1.3-6.5L2.7 9.6l6.5-.8z" />
          </svg>
        </button>
      ))}
    </div>
  );
}
