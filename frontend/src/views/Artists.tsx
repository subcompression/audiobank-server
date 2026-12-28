import { useMemo, useState } from "react";
import { GridLoading, Problem } from "../components/States";
import { api } from "../api";
import { ArtistImg } from "../components/ArtistImg";
import { href } from "../router";
import { useAsync } from "../state";
import type { LibraryArtist } from "../types";

/** All album artists of the library, A–Z with a letter bar, filterable as you type. */
export function ArtistsView() {
  const { data, error, loading, reload } = useAsync((s) => api.libraryArtists(s), [], "library-artists");
  const [text, setText] = useState(() => sessionStorage.getItem("audiobank.artistq") ?? "");
  const needle = text.trim().toLowerCase();

  const groups = useMemo(() => {
    const out = new Map<string, LibraryArtist[]>();
    for (const a of data ?? []) {
      if (needle && ![a.name, ...a.also].some((n) => n.toLowerCase().includes(needle))) continue;
      const list = out.get(a.letter) ?? [];
      list.push(a);
      out.set(a.letter, list);
    }
    // "#" (digits, symbols) at the end, as in a phone book
    return [...out.entries()].sort(([x], [y]) => (x === "#" ? 1 : y === "#" ? -1 : x.localeCompare(y)));
  }, [data, needle]);
  const count = groups.reduce((n, [, l]) => n + l.length, 0);

  // a straight jump: smooth scrolling across a long list gets cut short by the browser
  const jump = (letter: string) => document.getElementById(`letter-${letter}`)?.scrollIntoView({ block: "start" });

  return (
    <div className="page artists-page">
      <h1 className="h-display">Künstler {data && <span className="count">{count}</span>}</h1>
      <input type="search" className="library-search" placeholder="Künstler filtern …" value={text}
        onChange={(e) => { setText(e.target.value); sessionStorage.setItem("audiobank.artistq", e.target.value); }}
        aria-label="Künstler filtern" enterKeyHint="search" />
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading />}
      {!needle && groups.length > 1 && (
        <nav className="az-bar" aria-label="Zum Buchstaben springen">
          {groups.map(([letter]) => (
            <button key={letter} type="button" onClick={() => jump(letter)}>{letter}</button>
          ))}
        </nav>
      )}
      {data && count === 0 && <p className="muted" style={{ marginTop: 20 }}>Kein Künstler zu „{text.trim()}“.</p>}
      {groups.map(([letter, list]) => (
        <section key={letter} id={`letter-${letter}`} className="az-group">
          <h2 className="az-letter">{letter}</h2>
          <ul className="artist-tiles">
            {list.map((a) => (
              <li key={a.lms_id}>
                <a href={href(`/artist/lms/${a.lms_id}`)}>
                  <Avatar a={a} />
                  <span className="artist-tile-name">{a.name}</span>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function Avatar({ a }: { a: LibraryArtist }) {
  return (
    <span className="artist-avatar" aria-hidden>
      <ArtistImg name={a.name} src={a.image && a.artist_id != null ? `/api/artists/${a.artist_id}/image` : null}
        fallback={a.name.slice(0, 1).toUpperCase()} />
    </span>
  );
}
