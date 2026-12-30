import { Fragment, type ReactNode } from "react";
import { href } from "../router";
import { useLongPress, type MenuTarget } from "./ActionMenu";
import type { Track } from "../types";

/** Link target for an artist: internal id > LMS contributor id > plain name. */
export function artistHref(a: { id?: number | null; lmsId?: number | string | null; name: string; mbid?: string | null }): string {
  if (a.id != null) return href(`/artist/${a.id}`);
  const lms = a.lmsId != null ? String(a.lmsId).trim() : "";
  if (/^\d+$/.test(lms)) return href(`/artist/lms/${lms}`);
  return href("/artist/by-name", { name: a.name, mbid: a.mbid });
}

/** Album page of a playing track: Lyrion album id, else by name (TIDAL and other streams); null without an album. */
export function trackAlbumHref(t: Track): string | null {
  if (t.album_id != null) return href(`/album/lms/${t.album_id}`);
  return t.album ? href("/album/by-name", { artist: t.albumartist ?? t.artist ?? "", title: t.album }) : null;
}

/**
 * Every artist name in the app is a link.
 * LMS joins several track artists as "A, B" with artist_id "1,2" – when the counts match,
 * each name gets its own link; otherwise the whole string is resolved by name.
 */
export function ArtistLinks({ name, lmsIds, className }: { name: string | null | undefined; lmsIds?: string | number | null; className?: string }) {
  if (!name) return null;
  const ids = lmsIds != null ? String(lmsIds).split(",").map((s) => s.trim()).filter(Boolean) : [];
  const parts = name.split(", ");
  const pairs: { name: string; lmsId: string | null }[] =
    ids.length > 1 && ids.length === parts.length
      ? parts.map((p, i) => ({ name: p, lmsId: ids[i] }))
      : [{ name, lmsId: ids.length === 1 ? ids[0] : null }];
  return (
    <>
      {pairs.map((p, i) => (
        <Fragment key={`${p.name}-${i}`}>
          {i > 0 && ", "}
          <a className={`artist-link ${className ?? ""}`} href={artistHref({ name: p.name, lmsId: p.lmsId })}
            onClick={(e) => e.stopPropagation()}>
            {p.name}
          </a>
        </Fragment>
      ))}
    </>
  );
}

/** Album tile: cover + title link to the album, the artist line links to the artist.
 *  `extra` is a line of its own: year, date, source.
 *  With `menu`, a long press (right click on a computer) opens play / queue / remember. */
export function AlbumCard({ to, cover, title, artist, extra, note, menu }: {
  to: string; cover: ReactNode; title: ReactNode; artist?: ReactNode; extra?: ReactNode;
  /** a third, quieter line – e.g. the roles someone had on the record */
  note?: ReactNode; menu?: MenuTarget;
}) {
  const press = useLongPress(menu);
  return (
    <div className={menu ? "card has-menu" : "card"} {...press}>
      <a className="card-main" href={to}>
        {cover}
        <div className="t">{title}</div>
      </a>
      {artist && <div className="s">{artist}</div>}
      {extra && <div className="s">{extra}</div>}
      {note && <div className="card-note">{note}</div>}
    </div>
  );
}

/** Clickable list row that may contain links (a <button> must not contain <a>). */
export function Row({ onActivate, className, children }: { onActivate: () => void; className?: string; children: ReactNode }) {
  return (
    <div
      className={`item ${className ?? ""}`}
      role="button"
      tabIndex={0}
      onClick={onActivate}
      onKeyDown={(e) => {
        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          onActivate();
        }
      }}
    >
      {children}
    </div>
  );
}
