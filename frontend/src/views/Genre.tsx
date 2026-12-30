import { useEffect, useRef } from "react";
import { api } from "../api";
import { GridLoading, Problem } from "../components/States";
import { artistHref } from "../components/ArtistLink";
import { Skeleton } from "../components/Editorial";
import { ArtistImg } from "../components/ArtistImg";
import { href, usePageState } from "../router";
import { useAsync } from "../state";

export function genreHref(tag: string): string {
  return href("/genre", { tag: tag.toLowerCase() });
}

function initialsOf(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}

/** A genre: artists you don't have yet first, then the ones in your library. */
export function GenreView({ tag }: { tag: string }) {
  const { data, error, loading, reload } = useAsync((s) => api.genre(tag, s), [tag], `genre-${tag}`);
  const fresh = useAsync((s) => api.genreDiscover(tag, s), [tag], `genre-new-${tag}`);
  const more = fresh.data?.searching === true;
  const { reload: askAgain } = fresh;
  useEffect(() => {
    if (!more || fresh.loading) return;
    const t = setTimeout(askAgain, 1200);
    return () => clearTimeout(t);
  }, [more, fresh.loading, askAgain]);
  // what is already on the page keeps its place while more arrives
  const seen = useRef<{ tag: string; tiles: Tile[] }>({ tag, tiles: [] });
  const [all, setAll] = usePageState("all", false);

  if (loading && !data) return <div className="page"><Skeleton h={24} w="40%" /><GridLoading /></div>;
  if (!data) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const mine: Tile[] = data.artists.filter((a) => a.in_library).map((a) => ({ ...a, key: String(a.id) }));
  // artists audiobank already knows but you don't own stand in when the wider search finds nothing
  const known: Tile[] = data.artists.filter((a) => !a.in_library).map((a) => ({ ...a, key: String(a.id) }));
  if (seen.current.tag !== tag) seen.current = { tag, tiles: [] };
  const latest = fresh.data?.tag === data.tag ? fresh.data.artists : [];
  const placed = new Set(seen.current.tiles.map((t) => t.key));
  seen.current.tiles = [...seen.current.tiles, ...latest.filter((a) => !placed.has(a.mbid)).map((a) => ({ ...a, key: a.mbid }))];
  const found = seen.current.tiles;
  const searching = !found.length && (more || (fresh.loading && !fresh.data));
  const others = found.length ? found : known;
  const shown = all ? others : others.slice(0, 12);

  return (
    <div className="page">
      <div className="kicker">Genre</div>
      <h1 className="h-display">{data.tag}</h1>

      {(searching || others.length > 0) && (
        <section>
          <h2 className="h-section">Neu für dich</h2>
          {searching ? (
            <><p className="small muted" role="status">Künstler werden gesucht …</p><GridLoading n={6} /></>
          ) : <PeopleGrid artists={shown} />}
          {more && !searching && <p className="small muted" role="status">Weitere Künstler werden gesucht …</p>}
          {!searching && others.length > shown.length && (
            <div className="btn-row" style={{ marginTop: 16 }}>
              <button className="btn" onClick={() => setAll(true)}>Alle {others.length} zeigen</button>
            </div>
          )}
        </section>
      )}
      {mine.length > 0 && (
        <section>
          <h2 className="h-section">In deiner Bibliothek <span className="count">{mine.length}</span></h2>
          <PeopleGrid artists={mine} />
        </section>
      )}
      {!searching && !others.length && (fresh.error || fresh.data?.complete === false) && (
        <Problem error="Neue Künstler lassen sich gerade nicht laden." retry={fresh.reload} />
      )}
      {!searching && !others.length && !mine.length && <p className="muted">Kein Künstler mit diesem Genre bekannt.</p>}
      {data.related.length > 0 && (
        <section>
          <h2 className="h-section">Verwandte Genres</h2>
          <div className="tag-cloud">
            {data.related.map((t) => <a key={t} className="chip" href={genreHref(t)}>{t}</a>)}
          </div>
        </section>
      )}
      <p className="small muted">Quelle: Genre-Angaben von ListenBrainz und MusicBrainz.</p>
    </div>
  );
}

type Tile = { key: string; id?: number; mbid?: string; name: string; has_image?: boolean; like?: string | null };

function PeopleGrid({ artists }: { artists: Tile[] }) {
  return (
    <div className="people">
      {artists.map((a) => (
        <a key={a.key} className="person" href={artistHref({ id: a.id, name: a.name, mbid: a.mbid })}>
          <Photo name={a.name}
            src={a.mbid ? `/api/covers/artist/${a.mbid}?name=${encodeURIComponent(a.name)}` : a.has_image ? `/api/artists/${a.id}/image` : null} />
          <span className="name">{a.name}</span>
          {a.like && <span className="on">wie {a.like}</span>}
        </a>
      ))}
    </div>
  );
}

function Photo({ name, src }: { name: string; src: string | null }) {
  return (
    <span className="photo">
      <span className="initials" aria-hidden>{initialsOf(name)}</span>
      <ArtistImg name={name} src={src} />
    </span>
  );
}
