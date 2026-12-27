import { useEffect, useState } from "react";
import { api } from "../api";
import { LATER_CHANGED } from "./ActionMenu";
import { Bookmark } from "./icons";

/** "Später hören" toggle for an album page, or (kind "artist", no title) for an artist page.
 *  The home page lists what is saved; albums drop off once played, artists stay. */
export function LaterButton(p: {
  artist: string; title?: string; cover: string | null; year?: number | null; kind?: "album" | "artist";
}) {
  const kind = p.kind ?? "album";
  const title = p.title ?? "";
  const [saved, setSaved] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const ctl = new AbortController();
    setSaved(null);
    api.laterStatus(p.artist, title, ctl.signal, kind).then((r) => setSaved(r.saved)).catch(() => {});
    return () => ctl.abort();
  }, [p.artist, title, kind]);

  const toggle = async () => {
    setBusy(true);
    try {
      const r = saved
        ? await api.laterRemove(p.artist, title, kind)
        : await api.laterAdd({
            kind, artist: p.artist, title, href: window.location.hash, cover: p.cover,
            year: p.year != null ? String(p.year) : null,
          });
      setSaved(r.saved);
      window.dispatchEvent(new Event(LATER_CHANGED));
    } finally {
      setBusy(false);
    }
  };

  if (saved == null) return null;
  return (
    <button className={`btn ${saved ? "on" : ""}`} onClick={toggle} disabled={busy} aria-pressed={saved}>
      <Bookmark filled={saved} /> {saved ? "Aus „Später hören“ entfernen" : "Später hören"}
    </button>
  );
}
