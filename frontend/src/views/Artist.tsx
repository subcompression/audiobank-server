import { Fragment, useCallback } from "react";
import { HeroLoading, Problem } from "../components/States";
import { api, coverUrl, imageUrl } from "../api";
import { AlbumCard, ArtistLinks, artistHref } from "../components/ArtistLink";
import { MyListens } from "../components/MyListens";
import { lmsAlbumMenu, tidalAlbumMenu } from "../components/ActionMenu";
import { ArtistRadioButton } from "../components/Autoplay";
import { Cover } from "../components/Cover";
import { LaterButton } from "../components/LaterButton";
import { genreHref } from "./Genre";
import { albumNote } from "../components/VersionBadge";
import { SourceLine } from "../components/Editorial";
import { More } from "../components/More";
import { number, roleName } from "../format";
import { TileRow } from "../components/TileRow";
import { href, usePageState } from "../router";
import { useAsync, useEditorialPolling } from "../state";
import type { Appearance, ArtistView, BioSegment, LmsAlbum, TidalDiscography, TidalItem } from "../types";

export function ArtistById({ id }: { id: number }) {
  const fn = useCallback((s: AbortSignal) => api.artistById(id, s), [id]);
  return <ArtistPage fetcher={fn} deps={[`id:${id}`]} />;
}

export function ArtistByLms({ id }: { id: number }) {
  const fn = useCallback((s: AbortSignal) => api.artistByLms(id, s), [id]);
  return <ArtistPage fetcher={fn} deps={[`lms:${id}`]} />;
}

export function ArtistByName({ name, mbid }: { name: string; mbid?: string | null }) {
  const fn = useCallback((s: AbortSignal) => api.artistByName(name, mbid, s), [name, mbid]);
  return <ArtistPage fetcher={fn} deps={[`name:${name}:${mbid ?? ""}`]} />;
}

/** Wikipedia lead with people and bands linked to their artist pages. */
function BioText({ paragraphs, summary }: { paragraphs: BioSegment[][] | null; summary: string }) {
  if (!paragraphs?.length) return <More name="bio" className="prose"><p>{summary}</p></More>;
  return (
    <More name="bio" className="prose bio">
      {paragraphs.map((p, i) => (
        <p key={i}>
          {p.map((s, j) =>
            s.a ? (
              <a key={j} className="artist-link" href={artistHref({ name: s.a, mbid: s.mbid })}>{s.t}</a>
            ) : (
              <Fragment key={j}>{s.t}</Fragment>
            ),
          )}
        </p>
      ))}
    </More>
  );
}

function ArtistPage({ fetcher, deps }: { fetcher: (s: AbortSignal) => Promise<ArtistView>; deps: unknown[] }) {
  const { data: artist, error, loading, reload } = useAsync(fetcher, deps, `artist-${deps.join()}`);
  useEditorialPolling(artist?.sources, reload);
  const artistId = artist?.id;
  const { data: tidal } = useAsync(
    (s) => (artistId != null ? api.artistTidal(artistId, s) : Promise.resolve(null)),
    [artistId], `artist-tidal-${artistId}`,
  );

  if (loading && !artist) return <HeroLoading />;
  if (!artist) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const bio = artist.bio?.summary ?? null;
  // Wikimedia Commons photo, otherwise the artist picture TIDAL shows
  const tidalImage = tidal?.status === "ok" ? imageUrl(tidal.artist?.image, 900) : null;
  const heroSrc = artist.image?.url ?? tidalImage;

  const heroExtras = (
    <>
      <MyListens listens={artist.my_listens} what={artist.name} ofWhat="Künstler" />
      <div className="btn-row">
        <ArtistRadioButton name={artist.name} />
        <LaterButton kind="artist" artist={artist.name}
          cover={artist.image?.url ? `/api/artists/${artist.id}/image` : imageUrl(tidal?.artist?.image, 300)} />
      </div>
    </>
  );

  return (
    <div className="page">
      {heroSrc ? (
        <>
          <div className="artist-hero has-image">
            <img src={heroSrc} alt="" />
          </div>
          <h1 className="h-display">{artist.name}</h1>
          <div className="small muted">
            {artist.image?.credit_url ? (
              <a href={artist.image.credit_url} target="_blank" rel="noreferrer noopener">Foto: Wikimedia Commons ↗</a>
            ) : (
              "Foto: TIDAL"
            )}
          </div>
          <div className="artist-hero-below">{heroExtras}</div>
        </>
      ) : (
        <div className="artist-hero">
          <div className="artist-hero-text">
            <div className="kicker">{artist.in_library ? "Künstler · in deiner Bibliothek" : "Künstler"}</div>
            <h1 className="h-display">{artist.name}</h1>
            {artist.disambiguation && <div className="muted">{artist.disambiguation}</div>}
            {heroExtras}
          </div>
        </div>
      )}

      {artist.tags.length > 0 && (
        <div className="tag-cloud" style={{ marginTop: 14 }}>
          {artist.tags.slice(0, 10).map((t) => <a key={t} className="chip" href={genreHref(t)}>{t}</a>)}
        </div>
      )}
      {artist.stats && (
        <div className="stats">
          <div><b>{number(artist.stats.listeners)}</b><span>Hörer:innen auf ListenBrainz</span></div>
          <div><b>{number(artist.stats.playcount)}</b><span>Wiedergaben</span></div>
        </div>
      )}

      {bio && (
        <section>
          <h2 className="h-section">Biografie</h2>
          <BioText paragraphs={artist.bio?.paragraphs ?? null} summary={bio} />
          <p className="small muted source">
            Quelle: {artist.bio?.source_url
              ? <a className="artist-link" href={artist.bio.source_url} target="_blank" rel="noreferrer noopener">Wikipedia ↗</a>
              : "Wikipedia"}
            {artist.bio?.license && <>, <a className="artist-link" href="https://creativecommons.org/licenses/by-sa/4.0/deed.de" target="_blank" rel="noreferrer noopener">{artist.bio.license}</a></>}
          </p>
        </section>
      )}

      <LibraryAlbums artist={artist} />
      <PopularBand artist={artist} tidal={tidal ?? null} />
      <TidalSection data={tidal ?? null} />
      <CollaborationBand artist={artist} tidal={tidal ?? null} />

      <CreditTiles artist={artist} />

      <Appearances artist={artist} />

      {artist.similar.length > 0 && (
        <section>
          <h2 className="h-section">Ähnliche Künstler</h2>
          <div className="tag-cloud">
            {artist.similar.slice(0, 16).map((s) =>
              s.artist ? (
                <a key={s.name} className={`chip ${s.artist.in_library ? "accent" : ""}`} href={href(`/artist/${s.artist.id}`)}>{s.name}</a>
              ) : (
                <a key={s.name} className="chip" href={artistHref({ name: s.name, mbid: s.mbid })}>{s.name}</a>
              ),
            )}
          </div>
        </section>
      )}

      <SourceLine sources={artist.sources} />
    </div>
  );
}

const TYPE_NAMES: Record<string, string> = {
  EP: "EP", Single: "Single", Live: "Live", Compilation: "Compilation", Soundtrack: "Soundtrack",
  Remix: "Remix", Interview: "Interview", Broadcast: "Radio", Demo: "Demo", "DJ-mix": "DJ-Mix",
};
const SIDE_TYPES = new Set(["Live", "Compilation", "Interview", "Remix", "DJ-mix", "Demo"]);

function appearanceHref(a: Appearance, fallbackArtist: string): string {
  if (a.album) return a.album.lms_album_id ? href(`/album/lms/${a.album.lms_album_id}`) : href(`/album/${a.album.id}`);
  return href("/album/by-name", { artist: a.artist_credit || fallbackArtist, title: a.title });
}

function rolesText(a: Appearance): string {
  return a.roles
    .map((r) => (r.details.length ? `${roleName(r.role)} (${r.details.join(", ")})` : roleName(r.role)))
    .join(" · ");
}

const CREDIT_SPLIT = /\s*(?:,|&|\/|\+|\bx\b|\band\b|\bund\b|\bfeat\.?|\bfeaturing\b|\bwith\b|\bmit\b)\s*/i;

type Collab = {
  name: string;
  records: { title: string; year: number | string | null; to: string; cover: string | null; credit: string }[];
};

/** People this artist made records together with, from the credits of their TIDAL releases and
 *  their MusicBrainz appearances ("Kevin Morby / Waxahatchee"), most shared records first. */
export function collaborators(artist: ArtistView, tidal: TidalDiscography | null): Collab[] {
  const me = artist.name.trim().toLowerCase();
  const byName = new Map<string, Collab & { seen: Set<string> }>();
  const add = (
    credit: string | null | undefined, title: string, year: number | string | null, to: string,
    cover: string | null, onOwnPage = false,
  ) => {
    if (!credit) return;
    const parts = credit.split(CREDIT_SPLIT).map((p) => p.trim()).filter(Boolean);
    // a joint credit names this artist too; a single or album on the artist's own TIDAL page that is credited
    // to someone else only (Waxahatchee's "Farewell Transmission" on Kevin Morby's page) is a joint record as well
    if (!onOwnPage && !parts.some((p) => p.toLowerCase() === me)) return;
    for (const p of parts) {
      const key = p.toLowerCase();
      if (key === me || key.length < 2 || /^(various artists|verschiedene interpreten)$/i.test(p)) continue;
      const c = byName.get(key) ?? { name: p, records: [], seen: new Set<string>() };
      const t = title.toLowerCase();
      if (!c.seen.has(t)) {
        c.seen.add(t);
        c.records.push({ title, year, to, cover, credit });
      }
      byName.set(key, c);
    }
  };
  if (tidal?.status === "ok") {
    for (const a of [...(tidal.albums ?? []), ...(tidal.eps_singles ?? [])]) {
      add(a.subtitle, a.title, null, tidalAlbumHref(a, artist.name), imageUrl(a.image, 300), true);
    }
    // "Erscheint auf" is mostly compilations and other people's records: only joint credits count
    for (const a of tidal.compilations ?? []) {
      add(a.subtitle, a.title, null, tidalAlbumHref(a, artist.name), imageUrl(a.image, 300));
    }
  }
  for (const a of artist.appearances ?? []) {
    add(a.artist_credit, a.title, a.year, appearanceHref(a, artist.name),
      a.release_group_mbid ? `/api/covers/release-group/${a.release_group_mbid}` : null);
  }
  return [...byName.values()]
    .map(({ name, records }) => ({ name, records }))
    .sort((x, y) => y.records.length - x.records.length || x.name.localeCompare(y.name));
}

/** "Empfohlene Alben": the artist's best-known studio albums (MusicBrainz: most editions and reissues)
 *  as a full-width band with covers, like Roon's. */
function PopularBand({ artist, tidal }: { artist: ArtistView; tidal: TidalDiscography | null }) {
  const { data, loading } = useAsync((s) => api.artistPopular(artist.id, s), [artist.id], `artist-popular-${artist.id}`);
  const albums = data?.albums ?? [];
  // MusicBrainz knows too little about this artist: TIDAL's albums instead (in TIDAL's order)
  const tidalAlbums = tidal?.status === "ok" ? (tidal.albums ?? []) : [];
  if (albums.length < 2 && (loading || tidalAlbums.length < 2)) return null;
  if (albums.length < 2) {
    return (
      <aside className="band band-albums">
        <div className="band-inner">
          <h2 className="h-section">Empfohlene Alben</h2>
          <TileRow name="popular">
            {tidalAlbums.slice(0, 10).map((a) => {
              const to = tidalAlbumHref(a, artist.name);
              const cover = imageUrl(a.image, 300);
              return (
                <AlbumCard key={a.item_id ?? a.title} to={to}
                  cover={<Cover src={cover} alt={a.title} />}
                  title={a.title}
                  menu={{ kind: "album", artist: a.subtitle || artist.name, title: a.title, href: to, cover }} />
              );
            })}
          </TileRow>
        </div>
      </aside>
    );
  }
  return (
    <aside className="band band-albums">
      <div className="band-inner">
        <h2 className="h-section">Empfohlene Alben</h2>
        <TileRow name="popular">
          {albums.map((a) => {
            const to = a.album
              ? (a.album.lms_album_id ? href(`/album/lms/${a.album.lms_album_id}`) : href(`/album/${a.album.id}`))
              : href("/album/by-name", { artist: a.artist_credit || artist.name, title: a.title });
            const cover = `/api/covers/release-group/${a.mbid}`;
            return (
              <AlbumCard key={a.mbid} to={to}
                cover={<Cover src={cover} alt={a.title} />}
                title={a.title}
                extra={[a.year, a.album?.in_library && "In Bibliothek"].filter(Boolean).join(" · ") || undefined}
                menu={{ kind: "album", artist: a.artist_credit || artist.name, title: a.title, href: to, cover,
                  year: a.year != null ? String(a.year) : null }} />
            );
          })}
        </TileRow>
      </div>
    </aside>
  );
}

/** A full-width coloured band in the middle of the page, like Roon's "In Kooperation". */
function CollaborationBand({ artist, tidal }: { artist: ArtistView; tidal: TidalDiscography | null }) {
  const list = collaborators(artist, tidal);
  if (!list.length) return null;
  const [top, ...rest] = list;
  return (
    <aside className="band">
      <div className="band-inner">
        <h2 className="h-section">Gemeinsam mit <a className="artist-link" href={artistHref({ name: top.name })}>{top.name}</a></h2>
        <TileRow name="together">
          {top.records.slice(0, 10).map((r) => (
            <AlbumCard key={r.title} to={r.to}
              cover={<Cover src={r.cover} alt={r.title} />}
              title={r.title}
              extra={r.year ?? r.credit}
              menu={{ kind: "album", artist: r.credit || artist.name, title: r.title, href: r.to, cover: r.cover,
                year: r.year != null ? String(r.year) : null }} />
          ))}
        </TileRow>
        {rest.length > 0 && (
          <div className="band-more">
            auch mit{" "}
            {rest.slice(0, 6).map((c, i) => (
              <Fragment key={c.name}>
                {i > 0 && ", "}
                <a href={artistHref({ name: c.name })}>{c.name}</a>
              </Fragment>
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}

/** "Wirkte mit an": albums in the database the artist is credited on (producer, musician …),
 *  one tile per album with all roles under it. */
function CreditTiles({ artist }: { artist: ArtistView }) {
  const [expanded, setExpanded] = usePageState("credits", false);
  type Entry = { album: ArtistView["credits"][number]["albums"][number]; roles: string[] };
  // one tile per record: two versions of the same album (same release group, or same title + year) merge
  const byAlbum = new Map<string, Entry>();
  for (const group of artist.credits) {
    for (const a of group.albums) {
      const key = a.mbid_release_group ?? `${a.title.toLowerCase()}|${a.year ?? ""}`;
      const e = byAlbum.get(key) ?? { album: a, roles: [] };
      if (!e.album.in_library && a.in_library) e.album = a;
      const role = a.details.length ? `${roleName(group.role)} (${a.details.join(", ")})` : roleName(group.role);
      if (!e.roles.includes(role)) e.roles.push(role);
      byAlbum.set(key, e);
    }
  }
  const all = [...byAlbum.values()].sort((x, y) => (x.album.year ?? 0) - (y.album.year ?? 0));
  if (!all.length) return null;
  const limit = 24;
  const visible = expanded ? all : all.slice(0, limit);
  return (
    <section>
      <h2 className="h-section">Wirkte mit an <span className="count">{all.length}</span></h2>
      <div className="grid credit-grid">
        {visible.map(({ album: a, roles }) => {
          const to = a.lms_album_id ? href(`/album/lms/${a.lms_album_id}`) : href(`/album/${a.id}`);
          const cover = a.mbid_release_group ? `/api/covers/release-group/${a.mbid_release_group}` : null;
          return (
            <AlbumCard key={a.id} to={to}
              cover={<Cover src={cover} alt={a.title} />}
              title={a.title}
              artist={<ArtistLinks name={a.artist_credit} />}
              extra={[a.year, a.in_library && "In Bibliothek"].filter(Boolean).join(" · ") || undefined}
              note={roles.join(" · ")}
              menu={{ kind: "album", artist: a.artist_credit || artist.name, title: a.title, href: to, cover,
                year: a.year != null ? String(a.year) : null }} />
          );
        })}
      </div>
      {all.length > limit && (
        <div className="btn-row" style={{ marginTop: 8 }}>
          <button className="btn" onClick={() => setExpanded((v) => !v)}>{expanded ? "Weniger" : `Alle ${all.length} zeigen`}</button>
        </div>
      )}
    </section>
  );
}

/** Everything the person contributed to according to MusicBrainz – not limited to the own library. */
function Appearances({ artist }: { artist: ArtistView }) {
  const [role, setRole] = usePageState<string | null>("role", null);
  const [all, setAll] = usePageState("sides", false);
  const [expanded, setExpanded] = usePageState("appearances", false);
  const status = artist.sources.musicbrainz_appearances?.status;
  const items = artist.appearances ?? [];

  if (!items.length) {
    if (status === "pending" || status === "queued") {
      return (
        <section>
          <h2 className="h-section">Mitwirkungen</h2>
          <p className="muted small">Wird bei MusicBrainz nachgeschlagen …</p>
        </section>
      );
    }
    return null;
  }

  const roleCounts = new Map<string, number>();
  for (const a of items) for (const r of a.roles) roleCounts.set(r.role, (roleCounts.get(r.role) ?? 0) + 1);
  const sideCount = items.filter((a) => a.secondary_types.some((t) => SIDE_TYPES.has(t))).length;

  const shown = items.filter(
    (a) => (!role || a.roles.some((r) => r.role === role)) && (all || !a.secondary_types.some((t) => SIDE_TYPES.has(t))),
  );
  const limit = 40;
  const visible = expanded ? shown : shown.slice(0, limit);

  return (
    <section>
      <h2 className="h-section">Mitwirkungen <span className="count">{shown.length}</span></h2>
      <div className="chips appear-filters">
        <button className={`chip ${role === null ? "solid" : ""}`} onClick={() => setRole(null)}>Alle</button>
        {[...roleCounts.entries()].map(([r, n]) => (
          <button key={r} className={`chip ${role === r ? "solid" : ""}`} onClick={() => setRole(role === r ? null : r)}>
            {roleName(r)} <span className="n">{n}</span>
          </button>
        ))}
        {sideCount > 0 && (
          <button className={`chip ${all ? "accent" : ""}`} onClick={() => setAll((v) => !v)}>
            {all ? "Live & Compilations ausblenden" : `+ Live & Compilations (${sideCount})`}
          </button>
        )}
      </div>
      <div className="grid credit-grid">
        {visible.map((a) => {
          const types = [a.primary_type !== "Album" ? a.primary_type : null, ...a.secondary_types]
            .filter((t): t is string => !!t)
            .map((t) => TYPE_NAMES[t] ?? t);
          const to = appearanceHref(a, artist.name);
          const cover = `/api/covers/release-group/${a.release_group_mbid}`;
          return (
            <AlbumCard key={a.release_group_mbid} to={to}
              cover={<Cover src={cover} alt={a.title} />}
              title={a.title}
              artist={<ArtistLinks name={a.artist_credit} />}
              extra={[a.year, ...types, a.album?.in_library && "In Bibliothek"].filter(Boolean).join(" · ") || undefined}
              note={<>{rolesText(a)}{a.track_count > 1 ? ` · ${a.track_count} Titel` : ""}</>}
              menu={{ kind: "album", artist: a.artist_credit || artist.name, title: a.title, href: to, cover,
                year: a.year != null ? String(a.year) : null }} />
          );
        })}
      </div>
      {shown.length > limit && (
        <div className="btn-row" style={{ marginTop: 8 }}>
          <button className="btn" onClick={() => setExpanded((v) => !v)}>
            {expanded ? "Weniger" : `Alle ${shown.length} zeigen`}
          </button>
        </div>
      )}
      <p className="small muted">Quelle: MusicBrainz (CC0)</p>
    </section>
  );
}

/** Own albums with covers: LMS album list for the contributor (has artwork ids). */
function LibraryAlbums({ artist }: { artist: ArtistView }) {
  const cid = artist.lms_contributor_id;
  const { data } = useAsync(
    (s) => (cid != null ? api.lmsAlbums({ artist_id: cid, sort: "yearalbum", limit: 200 }, s) : Promise.resolve([] as LmsAlbum[])),
    [cid], `artist-albums-${cid}`,
  );
  const albums = data ?? [];
  if (!albums.length && !artist.albums_in_library.length) return null;
  return (
    <section>
      <h2 className="h-section">In deiner Bibliothek <span className="count">{albums.length || artist.albums_in_library.length}</span></h2>
      <div className="grid">
        {albums.length
          ? albums.map((a) => (
              <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
                cover={<Cover src={coverUrl(a.artwork_track_id, 400)} alt={a.album} />}
                title={a.album} extra={albumNote(a)}
                menu={lmsAlbumMenu({ ...a, artist: a.artist || artist.name })} />
            ))
          : artist.albums_in_library.map((a) => (
              <a key={a.id} className="card" href={a.lms_album_id ? href(`/album/lms/${a.lms_album_id}`) : href(`/album/${a.id}`)}>
                <Cover src={null} alt={a.title} />
                <div className="t">{a.title}</div>
                <div className="s">{a.year ?? ""}</div>
              </a>
            ))}
      </div>
    </section>
  );
}

function TidalSection({ data }: { data: TidalDiscography | null }) {
  if (!data || data.status !== "ok") return null;
  return (
    <>
      <TidalRow title="Alben auf TIDAL" items={data.albums ?? []} artistName={data.artist?.title ?? ""} />
      <TidalRow title="EPs & Singles" items={data.eps_singles ?? []} artistName={data.artist?.title ?? ""} />
      <TidalRow title="Erscheint auf" items={data.compilations ?? []} max={20} />
    </>
  );
}

export function tidalAlbumHref(a: TidalItem, fallbackArtist = ""): string {
  return href("/album/tidal", { item: a.item_id, title: a.title, artist: a.subtitle ?? fallbackArtist, url: a.url, image: a.image });
}

function TidalRow({ title, items, max = 40, artistName = "" }: { title: string; items: TidalItem[]; max?: number; artistName?: string }) {
  if (!items.length) return null;
  return (
    <section>
      <h2 className="h-section">{title} <span className="count">{items.length}</span></h2>
      <TileRow name={`tidal-${title}`} max={max}>
        {items.map((a) => (
          <AlbumCard key={a.item_id} to={tidalAlbumHref(a)}
            cover={<Cover src={imageUrl(a.image, 300)} alt={a.title} />}
            title={<>{a.title}</>}
            artist={a.subtitle ? <ArtistLinks name={a.subtitle} /> : undefined}
            extra={[a.in_library && "In Bibliothek", a.explicit && "Explicit"].filter(Boolean).join(" · ") || undefined}
            menu={tidalAlbumMenu(a, tidalAlbumHref(a, artistName), artistName)} />
        ))}
      </TileRow>
    </section>
  );
}
