import { useEffect, useRef, useState } from "react";
import { GridLoading, Problem } from "../components/States";
import { SEARCH_LIMIT, api, coverUrl, imageUrl } from "../api";
import { AlbumCard, ArtistLinks, Row, artistHref } from "../components/ArtistLink";
import { tidalAlbumMenu } from "../components/ActionMenu";
import { Cover } from "../components/Cover";
import { Img } from "../components/Img";
import { closeOnTapOutside, href, replaceAddress, usePageState } from "../router";
import { usePlayer } from "../components/notify";
import { useAsync } from "../state";
import type { TidalItem, UnifiedSearch } from "../types";
import { tidalAlbumHref } from "./Artist";
import { genreHref } from "./Genre";
import { ServiceResults } from "./Service";

/** Unified search: local library and TIDAL side by side. */
export function SearchView({ q }: { q: string }) {
  const [text, setText] = useState(q);
  const [query, setQuery] = useState(q);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!q) input.current?.focus();
  }, [q]);
  useEffect(() => {
    const t = setTimeout(() => {
      const v = text.trim();
      setQuery(v);
      replaceAddress(href("/search", { q: v }));
    }, 300);
    return () => clearTimeout(t);
  }, [text]);

  const { data, loading, error, reload } = useAsync(
    (s) => (query.length >= 2 ? api.search(query, s) : Promise.resolve(null as UnifiedSearch | null)),
    [query], `search-${query}`,
  );
  // suggestions come from audiobank's own database: fast, so they follow every keystroke
  const [suggestFor, setSuggestFor] = useState(q);
  const [showSuggest, setShowSuggest] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSuggestFor(text.trim()), 100);
    return () => clearTimeout(t);
  }, [text]);
  // a tap beside the box hides the suggestions (a tap on the page doesn't always blur the field on phones)
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!showSuggest || !suggestFor) return;
    return closeOnTapOutside(() => box.current, () => { setShowSuggest(false); input.current?.blur(); });
  }, [showSuggest, suggestFor]);

  return (
    <div className="page">
      <div className="search-box" ref={box}>
        <input ref={input} type="search" placeholder="Künstler, Album, Titel, Genre …" value={text}
          onChange={(e) => { setText(e.target.value); setShowSuggest(true); }}
          onFocus={() => setShowSuggest(true)}
          // a tap on a suggestion blurs the field first: close only after the link had its click
          onBlur={() => window.setTimeout(() => setShowSuggest(false), 250)}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === "Escape") { setShowSuggest(false); input.current?.blur(); } }}
          aria-label="Suche" enterKeyHint="search" autoComplete="off" />
        {showSuggest && suggestFor && <Suggestions query={suggestFor} onPick={() => setShowSuggest(false)} />}
      </div>
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && query.length >= 2 && !data && <div style={{ marginTop: 24 }}><GridLoading n={6} /></div>}
      <GenreResults query={query} />
      {data && <Results data={data} />}
    </div>
  );
}

/** Artists (and albums of the library) matching what has been typed so far – a tap opens the page. */
export function Suggestions({ query, onPick }: { query: string; onPick: () => void }) {
  const { data } = useAsync((s) => api.suggest(query, s), [query]);
  // TIDAL takes a moment (a search through Lyrion): only once typing pauses
  const [tidalFor, setTidalFor] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setTidalFor(query), 300);
    return () => clearTimeout(t);
  }, [query]);
  const tidal = useAsync(
    (s) => (tidalFor.length >= 2 ? api.suggestTidal(tidalFor, s) : Promise.resolve({ status: "short", artists: [] })),
    [tidalFor],
  );
  const artists = data?.artists ?? [];
  const albums = data?.albums ?? [];
  const onTidal = new Map((tidalFor === query ? tidal.data?.artists ?? [] : []).map((a) => [a.name.toLowerCase(), a.image]));
  const known = new Set(artists.map((a) => a.name.toLowerCase()));
  const tidalArtists = (tidalFor === query ? tidal.data?.artists ?? [] : [])
    .filter((a) => !known.has(a.name.toLowerCase()));
  const tidalPending = query.length >= 2 && (tidalFor !== query || tidal.loading);
  if (!artists.length && !albums.length && !tidalArtists.length && !tidalPending) return null;
  return (
    <ul className="suggest" role="listbox" aria-label="Vorschläge">
      {artists.map((a) => (
        <li key={`a${a.id}`} role="option" aria-selected={false}>
          <a href={href(`/artist/${a.id}`)} onClick={onPick}>
            {a.has_image ? <SuggestPhoto id={a.id} name={a.name} />
              : <TidalPhoto name={a.name} image={onTidal.get(a.name.toLowerCase()) ?? null} />}
            <span className="sg-main">
              <Highlight text={a.name} query={query} />
              <span className="sg-sub">{a.in_library ? "Künstler · in deiner Bibliothek" : "Künstler"}</span>
            </span>
          </a>
        </li>
      ))}
      {tidalArtists.map((a) => (
        <li key={`t${a.name}`} role="option" aria-selected={false}>
          <a href={artistHref({ name: a.name })} onClick={onPick}>
            <TidalPhoto name={a.name} image={a.image} />
            <span className="sg-main">
              <Highlight text={a.name} query={query} />
              <span className="sg-sub">Künstler · TIDAL</span>
            </span>
          </a>
        </li>
      ))}
      {tidalPending && !tidalArtists.length && <li className="sg-wait small muted">TIDAL wird durchsucht …</li>}
      {albums.map((a) => {
        const to = a.lms_album_id ? href(`/album/lms/${a.lms_album_id}`) : href(`/album/${a.id}`);
        return (
          <li key={`b${a.id}`} role="option" aria-selected={false}>
            <a href={to} onClick={onPick}>
              <span className="sg-photo sq">
                <Img src={a.mbid_release_group ? `/api/covers/release-group/${a.mbid_release_group}` : null} />
              </span>
              <span className="sg-main">
                <Highlight text={a.title} query={query} />
                <span className="sg-sub">Album · {a.artist_credit}{a.year ? ` · ${a.year}` : ""}</span>
              </span>
            </a>
          </li>
        );
      })}
    </ul>
  );
}

function SuggestPhoto({ id, name }: { id: number; name: string }) {
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <span className="sg-photo">
      <Img src={`/api/artists/${id}/image`} fallback={initials} />
    </span>
  );
}

function TidalPhoto({ name, image }: { name: string; image: string | null }) {
  const src = imageUrl(image, 120);
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <span className="sg-photo">
      <Img src={src} fallback={initials} />
    </span>
  );
}

/** The typed part of a suggestion in bold. */
function Highlight({ text, query }: { text: string; query: string }) {
  const i = text.toLowerCase().indexOf(query.toLowerCase());
  if (i < 0 || !query) return <span className="sg-title">{text}</span>;
  return (
    <span className="sg-title">
      {text.slice(0, i)}<b>{text.slice(i, i + query.length)}</b>{text.slice(i + query.length)}
    </span>
  );
}

/** Genres whose name contains the search text – a tap shows everyone with that genre. */
function GenreResults({ query }: { query: string }) {
  const { data } = useAsync(
    (s) => (query.length >= 2 ? api.genreSearch(query, s) : Promise.resolve({ genres: [] })),
    [query],
  );
  const genres = data?.genres ?? [];
  if (!genres.length) return null;
  return (
    <>
      <h2 className="h-section">Genres</h2>
      <div className="tag-cloud">
        {genres.map((g) => (
          <a key={g.tag} className="chip" href={genreHref(g.tag)}>{g.tag} <span className="n">{g.artists}</span></a>
        ))}
      </div>
    </>
  );
}

const ALBUMS_SHOWN = 12;

function Results({ data }: { data: UnifiedSearch }) {
  const { local, tidal } = data;
  const t = tidal.status === "ok" ? (tidal as Extract<typeof tidal, { status: "ok" }>) : null;
  const nothing = !local.artists.length && !local.albums.length && !local.tracks.length && !t;
  return (
    <>
      {nothing && <p className="muted" style={{ marginTop: 24 }}>Nichts gefunden.</p>}

      {(local.artists.length > 0 || local.albums.length > 0 || local.tracks.length > 0) && (
        <>
          <h2 className="h-section">Bibliothek</h2>
          {local.artists.length > 0 && (
            <div className="tag-cloud" style={{ marginBottom: 20 }}>
              {dedupe(local.artists, (a) => a.name).slice(0, ALBUMS_SHOWN).map((a) => (
                <a key={a.id} className="chip accent" href={href(`/artist/lms/${a.id}`)}>{a.name}</a>
              ))}
            </div>
          )}
          {local.albums.length > 0 && (
            <div className="grid small">
              {local.albums.slice(0, ALBUMS_SHOWN).map((a) => (
                <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
                  cover={<Cover src={coverUrl(a.coverid, 300)} alt={a.name} />}
                  title={a.name} artist={<ArtistLinks name={a.artist} />}
                  menu={{ kind: "album", artist: a.artist ?? "", title: a.name, href: href(`/album/lms/${a.id}`),
                    cover: coverUrl(a.coverid, 300), lmsAlbumId: Number(a.id) }} />
              ))}
            </div>
          )}
          {local.tracks.length > 0 && <LocalTracks tracks={local.tracks} />}
        </>
      )}

      {t ? (
        <>
          <h2 className="h-section">TIDAL</h2>
          {t.artists.length > 0 && (
            <div className="tag-cloud" style={{ marginBottom: 20 }}>
              {t.artists.slice(0, 8).map((a) => (
                <a key={a.item_id} className="chip" href={artistHref({ name: a.title })}>{a.title}</a>
              ))}
            </div>
          )}
          {t.albums.length > 0 && <TidalAlbums key={data.query} query={data.query} albums={t.albums} />}
          {t.tracks.length > 0 && <TidalTracks tracks={t.tracks} />}
          {t.playlists.length > 0 && (
            <section className="search-sec">
              <h3 className="kicker">Playlists</h3>
              <TidalList items={t.playlists.slice(0, 6)} />
            </section>
          )}
        </>
      ) : (
        // no plugin or no TIDAL account: TIDAL simply isn't there
        !["disabled", "not_installed", "not_configured"].includes(tidal.status) && (
          <p className="small muted" style={{ marginTop: 32 }}>TIDAL: {"detail" in tidal && tidal.detail ? tidal.detail : tidal.status}</p>
        )
      )}

      <ServiceResults query={data.query} />
    </>
  );
}

/** TIDAL albums in TIDAL's order: the best matches first, the rest behind a button. */
function TidalAlbums({ query, albums }: { query: string; albums: TidalItem[] }) {
  const [expanded, setExpanded] = usePageState(`tidal-albums-${query}`, false);
  const visible = expanded ? albums : albums.slice(0, ALBUMS_SHOWN);
  // at the limit TIDAL may have more, so the button doesn't promise "all"
  const label = albums.length >= SEARCH_LIMIT ? `Erste ${albums.length} zeigen` : `Alle ${albums.length} anzeigen`;
  return (
    <>
      <div className="grid small">
        {visible.map((a) => (
          <AlbumCard key={a.item_id} to={tidalAlbumHref(a)}
            cover={<Cover src={imageUrl(a.image, 300)} alt={a.title} />}
            title={a.title}
            artist={<ArtistLinks name={a.subtitle} />}
            extra={[a.in_library && "In Bibliothek", a.explicit && "Explicit"].filter(Boolean).join(" · ") || undefined}
            menu={tidalAlbumMenu(a, tidalAlbumHref(a))} />
        ))}
      </div>
      {albums.length > ALBUMS_SHOWN && (
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>{expanded ? "Weniger" : label}</button>
        </div>
      )}
    </>
  );
}

function dedupe<T>(items: T[], key: (t: T) => string): T[] {
  const seen = new Set<string>();
  return items.filter((i) => (seen.has(key(i)) ? false : (seen.add(key(i)), true)));
}

function LocalTracks({ tracks }: { tracks: UnifiedSearch["local"]["tracks"] }) {
  const play = usePlayer();
  return (
    <section className="search-sec">
      <h3 className="kicker">Titel</h3>
      <ul className="list">
        {tracks.slice(0, 8).map((t) => (
          <li key={t.id}>
            <Row onActivate={() => play((zone) => api.queueLoad(zone, "load", { track_id: Number(t.id) }))}>
              <span className="thumb"><Cover src={coverUrl(t.coverid, 120)} alt="" /></span>
              <span className="main"><div className="ti">{t.name}</div><div className="su"><ArtistLinks name={t.artist} /></div></span>
              <span className="r" />
            </Row>
          </li>
        ))}
      </ul>
    </section>
  );
}

function TidalTracks({ tracks }: { tracks: TidalItem[] }) {
  return (
    <section className="search-sec">
      <h3 className="kicker">Titel</h3>
      <TidalList items={tracks.slice(0, 8)} linkArtists />
    </section>
  );
}

function TidalList({ items, linkArtists = false }: { items: TidalItem[]; linkArtists?: boolean }) {
  const play = usePlayer();
  return (
    <ul className="list">
      {items.map((t) => (
        <li key={t.item_id}>
          <Row onActivate={() => play((zone) => api.playTidal(zone, "play", { url: t.url, item_id: t.item_id }))}>
            <span className="thumb"><Cover src={imageUrl(t.image, 120)} alt="" /></span>
            <span className="main">
              <div className="ti">{t.title}{t.explicit && <span className="muted"> · Explicit</span>}</div>
              <div className="su">{linkArtists ? <ArtistLinks name={t.subtitle} /> : shortList(t.subtitle)}</div>
            </span>
            <span className="r" />
          </Row>
        </li>
      ))}
    </ul>
  );
}

/** Playlist subtitles list every artist – keep the first few. */
function shortList(s: string | null): string {
  if (!s) return "";
  const parts = s.split(", ");
  return parts.length > 4 ? `${parts.slice(0, 4).join(", ")} …` : s;
}
