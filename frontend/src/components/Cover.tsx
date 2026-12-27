import { useEffect, useRef, useState, type ReactNode } from "react";
import { searchCoverUrl } from "../api";
import { lookUpPicture } from "../lookup";
import { Img } from "./Img";
import { NavAlbum } from "./icons";

// covers that stay on screen (player bar) recover when the server was briefly unreachable
const RETRY_MS = [15000, 60000, 300000];

/** An album cover. `find` names the album for a last-resort lookup (Apple's artwork), used when
 *  `src` is missing or does not load; `artist` does the same for the picture of an artist, `also` is
 *  tried right after `src`. After that the library and TIDAL are asked by name, once the place is
 *  near the visible part. Without any picture a plain stand-in of the same size. */
export function Cover({ src, also, alt, className, badge, find, artist }: {
  src: string | null; alt: string; className?: string; badge?: ReactNode;
  find?: { artist?: string | null; album?: string | null };
  also?: string | null; artist?: string;
}) {
  const [failed, setFailed] = useState<string[]>([]);
  const [retries, setRetries] = useState(0);
  const fallback = find?.artist && find?.album ? searchCoverUrl(find.artist, find.album) : null;
  const name = artist ?? (find?.album ? find.artist : null);
  const title = artist ? null : find?.album;
  const [found, setFound] = useState<{ key: string; url: string | null } | null>(null);
  const key = `${name ?? ""}\n${title ?? ""}`;
  const box = useRef<HTMLDivElement>(null);
  const candidates = [src, also, fallback, found?.key === key ? found.url : null].filter((c): c is string => !!c);
  const show = candidates.find((c) => !failed.includes(c)) ?? null;
  useEffect(() => {
    if (!failed.length || show || retries >= RETRY_MS.length) return;
    const t = setTimeout(() => { setFailed([]); setRetries((n) => n + 1); }, RETRY_MS[retries]);
    return () => clearTimeout(t);
  }, [failed, show, retries]);
  const lookUp = !show && !!name && found?.key !== key;
  useEffect(() => {
    if (!lookUp || !name || !box.current) return;
    let gone = false;
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.disconnect();
      lookUpPicture(name, title).then((url) => { if (!gone) setFound({ key, url }); }, () => undefined);
    }, { rootMargin: "100px" });
    seen.observe(box.current);
    return () => { gone = true; seen.disconnect(); };
  }, [lookUp, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div ref={box} className={`cover ${className ?? ""}`}>
      {show
        ? <Img src={show} alt={alt} onFail={() => setFailed((f) => (f.includes(show) ? f : [...f, show]))} />
        : <div className="ph" aria-hidden><NavAlbum /></div>}
      {badge && <div className="badge">{badge}</div>}
    </div>
  );
}
