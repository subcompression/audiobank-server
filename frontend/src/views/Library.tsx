import { useCallback, useEffect, useRef, useState } from "react";
import { GridLoading, Problem } from "../components/States";
import { api, coverUrl } from "../api";
import { AlbumCard, ArtistLinks } from "../components/ArtistLink";
import { lmsAlbumMenu } from "../components/ActionMenu";
import { Cover } from "../components/Cover";
import { Search } from "../components/icons";
import { RATED, starsText, type RatedEvent } from "../components/Stars";
import { mergeAlbumPages, albumNote } from "../components/VersionBadge";
import { href } from "../router";
import { useAsync } from "../state";
import { LabelList, labelHref } from "./Label";
import type { LmsAlbum } from "../types";

type Sort = "artistalbum" | "played" | "new" | "yearalbum" | "album" | "random" | "rated" | "unrated" | "labels";
// label, and which way the arrow points in the sort's own order (null: it has no direction)
const SORTS: [Sort, string, "up" | "down" | null][] = [
  ["artistalbum", "Künstler", "up"], ["played", "Am häufigsten gehört", "down"],
  ["rated", "Sterne", "down"], ["unrated", "Noch ohne Sterne", "up"],
  ["new", "Zuletzt hinzugefügt", "down"], ["yearalbum", "Erscheinungsjahr", "up"],
  ["album", "Albumtitel", "up"], ["random", "Zufall", null], ["labels", "Label", null],
];
const isSort = (s: string | null): s is Sort => SORTS.some(([k]) => k === s);
const directionOf = (s: Sort) => SORTS.find(([k]) => k === s)?.[2] ?? null;
/** The arrow for a sort: its own direction, turned around when reversed. */
function arrow(s: Sort, reversed: boolean): string {
  const d = directionOf(s);
  if (!d) return "✓";
  return (d === "up") !== reversed ? "↑" : "↓";
}
const PAGE = 100; // the most the server hands out at once

/** The wall as you left it, order included ("Zufall"), for coming back from an album. */
let kept: { key: string; albums: LmsAlbum[]; fetched: number; done: boolean; at: number } | null = null;
const KEEP_MS = 30 * 60 * 1000;

// stars given on an album page: the album leaves the kept list of unrated ones, the list by stars is stale
window.addEventListener(RATED, (e) => {
  const { lmsAlbumId, stars } = (e as RatedEvent).detail;
  if (kept?.key.startsWith("rated|") || (kept?.key.startsWith("unrated|") && stars == null)) kept = null;
  else if (kept?.key.startsWith("unrated|")) {
    const is = (a: LmsAlbum) => a.id === lmsAlbumId || !!a.versions?.some((v) => v.id === lmsAlbumId);
    const gone = kept.albums.filter(is).reduce((n, a) => n + (a.versions?.length ?? 1), 0);
    kept = { ...kept, albums: kept.albums.filter((a) => !is(a)), fetched: kept.fetched - gone };
  }
});

/** Album wall with infinite scroll. */
export function LibraryView() {
  const [sort, setSort] = useState<Sort>(() => {
    const saved = sessionStorage.getItem("linernotes.sort");
    return isSort(saved) ? saved : "new";
  });
  const [reversed, setReversed] = useState(() => sessionStorage.getItem("audiobank.sortrev") === "1");
  const [sortOpen, setSortOpen] = useState(false);
  // the chosen sort again turns it around (random: shuffles again); another sort starts in its own order
  const pick = (k: Sort) => {
    if (k === sort) {
      if (directionOf(k)) setReversed((r) => !r);
      else if (k === "random") setShuffle((n) => n + 1);
    } else {
      setSort(k);
      setReversed(false);
    }
    setSortOpen(false);
    setText("");
    setSearchOpen(false);
  };
  const [shuffle, setShuffle] = useState(0);
  const total = useAsync((s) => api.lyrionInfo(s), [], "lyrion-info");
  const key = `${sort}|${reversed}`;
  const [back] = useState(() => (kept?.key === key && Date.now() - kept.at < KEEP_MS ? kept : null));
  const [albums, setAlbums] = useState<LmsAlbum[]>(back?.albums ?? []);
  const [done, setDone] = useState(back?.done ?? false);
  const [loading, setLoading] = useState(!back && sort !== "labels");
  const [error, setError] = useState<string | null>(null);
  const sentinel = useRef<HTMLDivElement>(null);
  const gen = useRef(0);
  const [text, setText] = useState(() => sessionStorage.getItem("linernotes.libq") ?? "");
  const [searchOpen, setSearchOpen] = useState(() => text.trim().length > 0);
  const sortRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!sortOpen) return;
    const away = (e: Event) => { if (!sortRef.current?.contains(e.target as Node)) setSortOpen(false); };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setSortOpen(false);
    document.addEventListener("pointerdown", away);
    window.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); window.removeEventListener("keydown", esc); };
  }, [sortOpen]);
  const [query, setQuery] = useState(text.trim());
  useEffect(() => {
    const t = window.setTimeout(() => {
      setQuery(text.trim());
      sessionStorage.setItem("linernotes.libq", text);
    }, 250);
    return () => window.clearTimeout(t);
  }, [text]);
  const fetched = useRef(back?.fetched ?? 0); // LMS albums loaded so far (tiles are fewer: versions are merged)

  const shown = useRef(back ? `${key}|0` : null); // the list on screen; it is loaded once
  useEffect(() => {
    if (albums.length) kept = { key, albums, fetched: fetched.current, done, at: Date.now() };
  }, [key, albums, done]);

  const load = async (start: number, g: number) => {
    setLoading(true);
    setError(null);
    try {
      if (sort === "played") {
        // one list from the play history, not paged
        const played = await api.playedAlbums(!reversed);
        if (g !== gen.current) return;
        setAlbums(played);
        setDone(true);
        return;
      }
      const page = await api.lmsAlbums({ sort, start, limit: PAGE, desc: reversed || undefined });
      if (g !== gen.current) return;
      const rows = page.reduce((n, a) => n + (a.versions?.length ?? 1), 0);
      fetched.current = start + rows;
      setAlbums((prev) => (start === 0 ? page : mergeAlbumPages(prev, page)));
      setDone(rows === 0 || sort === "random"); // pages can be shorter than asked for: only an empty one is the end
    } catch (e) {
      if (g === gen.current) setError((e as Error).message);
    } finally {
      if (g === gen.current) setLoading(false);
    }
  };

  useEffect(() => {
    sessionStorage.setItem("linernotes.sort", sort);
    sessionStorage.setItem("audiobank.sortrev", reversed ? "1" : "0");
    if (shown.current === `${key}|${shuffle}`) return; // came back: already there
    shown.current = `${key}|${shuffle}`;
    gen.current += 1;
    setAlbums([]);
    setError(null);
    fetched.current = 0;
    setDone(false);
    if (sort === "labels") setDone(true);
    else load(0, gen.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sort, reversed, shuffle]);

  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && !loading && !done && !error && albums.length && query.length < 2) load(fetched.current, gen.current);
    }, { rootMargin: "800px" });
    io.observe(el);
    return () => io.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [albums.length, loading, done, error, query]);

  const retry = useCallback(() => void load(fetched.current, gen.current), [key]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="page">
      <h1 className="h-display">Alben</h1>
      <div className="muted library-count">{total.data?.albums != null ? `${total.data.albums.toLocaleString("de-DE")} Alben` : "\u00a0"}</div>
      <div className="library-toolbar">
        <div className="sort-menu" ref={sortRef}>
          <button type="button" className="sort-button" aria-haspopup="menu" aria-expanded={sortOpen}
            onClick={() => setSortOpen((o) => !o)}>
            Sortieren <span className={sortOpen ? "caret up" : "caret"} aria-hidden>▾</span>
          </button>
          {sortOpen && (
            <div className="sort-pop" role="menu">
              <div className="sort-pop-head">Sortieren nach</div>
              {SORTS.map(([k, label]) => (
                <button key={k} type="button" role="menuitemradio" aria-checked={k === sort} className={k === sort ? "on" : ""}
                  title={k === sort && directionOf(k) ? "Nochmal tippen: andersherum" : undefined}
                  onClick={() => pick(k)}>
                  <span className="sort-mark" aria-hidden>{k === sort ? arrow(k, reversed) : ""}</span>{label}
                </button>
              ))}
            </div>
          )}
        </div>
        <span className="small muted">
          {SORTS.find(([k]) => k === sort)?.[1]}{directionOf(sort) && ` ${arrow(sort, reversed)}`}
        </span>
        <button type="button" className={searchOpen ? "icon-btn on" : "icon-btn"} aria-label="In den Alben suchen" aria-expanded={searchOpen}
          onClick={() => { if (searchOpen) setText(""); setSearchOpen(!searchOpen); }}>
          <Search />
        </button>
      </div>
      {searchOpen && (
        <input type="search" className="library-search" placeholder="Album, Künstler oder Label …" value={text} autoFocus
          onChange={(e) => setText(e.target.value)} aria-label="Bibliothek durchsuchen" enterKeyHint="search" />
      )}
      {query.length >= 2 ? <LibrarySearch query={query} /> : <>
      {error && <Problem error={error} retry={retry} />}
      {sort === "labels" ? <LabelList /> : <>
      {sort === "played" && !loading && !error && (
        <p className="small muted" style={{ marginTop: 16 }}>
          {albums.length
            ? `${albums.length} ${albums.length === 1 ? "Album" : "Alben"} gehört.`
            : "Noch nichts gehört."}
        </p>
      )}
      {(sort === "rated" || sort === "unrated") && done && !loading && !error && !albums.length && (
        <p className="small muted" style={{ marginTop: 16 }}>
          {sort === "rated" ? "Noch keine Sterne vergeben. Das geht auf jeder Albumseite." : "Alle Alben haben Sterne."}
        </p>
      )}
      <div className="grid" style={{ marginTop: 24 }}>
        {albums.map((a) => (
          <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
            cover={<Cover src={coverUrl(a.artwork_track_id, 400)} alt={a.album} find={{ artist: a.artist, album: a.album }} />}
            title={a.album}
            artist={<ArtistLinks name={a.artist} lmsIds={a.artist_id} />}
            extra={sort === "played" && a.plays ? `${a.plays}× gehört` : sort === "rated" && a.stars ? starsText(a.stars) : albumNote(a)} menu={lmsAlbumMenu(a)} />
        ))}
      </div>
      {loading && <GridLoading n={albums.length ? 6 : 12} />}
      </>}
      </>}
      <div ref={sentinel} style={{ height: 1 }} />
    </div>
  );
}

/** Search inside the library as you type: matching artists, then albums (title or artist). */
function LibrarySearch({ query }: { query: string }) {
  const artists = useAsync((s) => api.lmsArtists(query, s), [query], `lib-artists-${query}`);
  const albums = useAsync(async (s) => {
    const byTitle = await api.lmsAlbums({ q: query, sort: "artistalbum", limit: 200 }, s);
    // albums of the best matching artists too ("radio" -> everything by Radiohead)
    const found = (await api.lmsArtists(query, s)).slice(0, 3);
    const byArtist = await Promise.all(found.map((a) => api.lmsAlbums({ artist_id: a.id, sort: "yearalbum", limit: 200 }, s)));
    return mergeAlbumPages(byTitle, byArtist.flat());
  }, [query], `lib-albums-${query}`);

  const labels = useAsync((s) => api.labels(s), [], "labels");
  const needle = query.toLowerCase();
  const labelHits = (labels.data?.labels ?? []).filter((l) => l.name.toLowerCase().includes(needle)).slice(0, 8);
  const nothing = !albums.error && !artists.error && !artists.loading && !albums.loading && !artists.data?.length && !albums.data?.length && !labelHits.length;
  return (
    <div style={{ marginTop: 20 }}>
      {labelHits.length > 0 && (
        <div className="tag-cloud" style={{ marginBottom: 12 }}>
          {labelHits.map((l) => (
            <a key={l.name} className="chip" href={labelHref(l.name)}>Label: {l.name}</a>
          ))}
        </div>
      )}
      {artists.data && artists.data.length > 0 && (
        <div className="tag-cloud" style={{ marginBottom: 20 }}>
          {artists.data.map((a) => (
            <a key={a.id} className="chip accent" href={href(`/artist/lms/${a.id}`)}>{a.artist}</a>
          ))}
        </div>
      )}
      {albums.error && !albums.data ? <Problem error={albums.error} retry={albums.reload} /> : albums.loading && !albums.data ? <GridLoading n={6} /> : albums.data && albums.data.length > 0 && (
        <div className="grid">
          {albums.data.map((a) => (
            <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
              cover={<Cover src={coverUrl(a.artwork_track_id, 400)} alt={a.album} find={{ artist: a.artist, album: a.album }} />}
              title={a.album}
              artist={<ArtistLinks name={a.artist} lmsIds={a.artist_id} />}
              extra={albumNote(a)} menu={lmsAlbumMenu(a)} />
          ))}
        </div>
      )}
      {nothing && <p className="muted">In deiner Bibliothek gibt es nichts zu „{query}“.</p>}
      <p className="small muted" style={{ marginTop: 18 }}>
        <a className="artist-link" href={href("/search", { q: query })}>Auch bei TIDAL suchen</a>
      </p>
    </div>
  );
}
