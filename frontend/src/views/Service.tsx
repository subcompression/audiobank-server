import { api, imageUrl } from "../api";
import { ListLoading, Problem } from "../components/States";
import { AlbumCard, ArtistLinks, Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { NextUp, Play, Plus } from "../components/icons";
import { href } from "../router";
import { usePlayer } from "../components/notify";
import { useAsync } from "../state";
import type { RadioItem } from "../types";

// Streaming services besides TIDAL (Qobuz, Spotify, Deezer, Bandcamp …): they come as Lyrion plugins
// and appear here only when installed. Browsing and playing go through the same plugin commands as
// radio & podcasts; what a plugin offers differs, so these pages stay simple.

export function serviceAlbumHref(source: string, service: string, a: Pick<RadioItem, "node" | "title" | "image"> & { artist?: string }): string {
  return href("/album/service", { source, service, node: a.node, title: a.title, artist: a.artist ?? "", image: a.image ?? "" });
}

/** Search results of every installed service, each loading on its own (some plugins are slow). */
export function ServiceResults({ query }: { query: string }) {
  const { data: services } = useAsync((s) => api.musicServices(s), []);
  if (!services?.length || query.length < 2) return null;
  return <>{services.map((s) => <ServiceBlock key={s.id} source={s.id} name={s.name} query={query} />)}</>;
}

function ServiceBlock({ source, name, query }: { source: string; name: string; query: string }) {
  const { data, loading } = useAsync((s) => api.serviceSearch(source, query, s), [source, query]);
  const ok = data?.status === "ok" ? data : null;
  const empty = ok && !ok.albums.length && !ok.artists.length && !ok.tracks.length && !ok.playlists.length;
  if (empty) return null;
  return (
    <>
      <h2 className="h-section">{name}</h2>
      {loading && !data && <p className="small muted">{name} wird durchsucht …</p>}
      {data && data.status !== "ok" && <p className="small muted">{name}: {data.detail}</p>}
      {ok && (
        <>
          {ok.artists.length > 0 && (
            <div className="tag-cloud" style={{ marginBottom: 20 }}>
              {ok.artists.slice(0, 8).map((a) => (
                <a key={a.node} className="chip" href={href(`/radio/${source}`, { node: a.node, title: a.title })}>{a.title}</a>
              ))}
            </div>
          )}
          {ok.albums.length > 0 && (
            <div className="grid small">
              {ok.albums.map((a) => (
                <AlbumCard key={a.node} to={serviceAlbumHref(source, name, a)}
                  cover={<Cover src={imageUrl(a.image, 300)} alt={a.title} />} title={a.title} />
              ))}
            </div>
          )}
          {ok.tracks.length > 0 && (
            <section className="search-sec">
              <h3 className="kicker">Titel</h3>
              <ServiceList source={source} items={ok.tracks.slice(0, 8)} />
            </section>
          )}
          {ok.playlists.length > 0 && (
            <section className="search-sec">
              <h3 className="kicker">Playlists</h3>
              <ServiceList source={source} items={ok.playlists.slice(0, 6)} />
            </section>
          )}
        </>
      )}
    </>
  );
}

function ServiceList({ source, items }: { source: string; items: RadioItem[] }) {
  const play = usePlayer();
  return (
    <ul className="list">
      {items.map((t) => (
        <li key={t.node}>
          <Row onActivate={() => play((zone) => api.playRadio(zone, source, t.node))}>
            <span className="thumb"><Cover src={imageUrl(t.image, 120)} alt="" /></span>
            <span className="main"><div className="ti">{t.title}</div></span>
            <span className="r" />
          </Row>
        </li>
      ))}
    </ul>
  );
}

/** An album of a streaming service: its tracks, play / next / append. */
export function ServiceAlbum({ source, service, node, title, artist, image }: {
  source: string; service: string; node: string; title: string; artist: string; image: string | null;
}) {
  const player = usePlayer();
  const { data, loading, error, reload } = useAsync((s) => api.radioItems(source, { node }, s), [source, node], `service-${source}-${node}`);
  const tracks = (data?.items ?? []).filter((i) => i.playable);
  // Bandcamp numbers its titles itself ("1. So What"): one number is enough
  const numbered = tracks.every((t) => /^\d+\. /.test(t.title));
  // plugins answer problems with a plain text entry ("couldn't recognise the URL" …): show it
  const notes = (data?.items ?? []).filter((i) => i.type === "text").map((i) => i.title).slice(0, 2);
  const act = (cmd: "play" | "add" | "insert", target = node) =>
    player((zone) => api.playRadio(zone, source, target, cmd),
      cmd === "play" ? undefined : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
  return (
    <div className="page">
      <div className="hero">
        <Cover src={imageUrl(image, 800)} alt={title} />
        <div>
          <div className="kicker">Album · {service}</div>
          <h1 className="h-display">{title}</h1>
          {(artist || tracks.length > 0) && (
            <div className="meta" style={{ marginTop: 10 }}>
              {artist && <span><ArtistLinks name={artist} /></span>}
              {tracks.length > 0 && <span>{tracks.length} Titel</span>}
            </div>
          )}
          <div className="btn-row">
            <button className="btn primary" onClick={() => act("play")}><Play /> Album abspielen</button>
            <button className="btn" onClick={() => act("insert")}><NextUp /> Als Nächstes spielen</button>
            <button className="btn" onClick={() => act("add")}><Plus /> In die Warteschlange</button>
          </div>
        </div>
      </div>
      {error && !data && <Problem error={`${service} antwortet gerade nicht.`} retry={reload} />}
      {loading && !data && <ListLoading />}
      {data && !tracks.length && (
        <p className="small muted">
          {notes.length ? `${service} meldet: ${notes.join(" ")}` : `${service} zeigt zu diesem Album keine einzelnen Titel.`}
        </p>
      )}
      {tracks.length > 0 && (
        <section>
          <h2 className="h-section">Titel</h2>
          <ul className="list">
            {tracks.map((t, i) => (
              <li key={t.node}>
                <Row onActivate={() => act("play", t.node)}>
                  <span className="n">{i + 1}</span>
                  <span className="main"><div className="ti">{numbered ? t.title.replace(/^\d+\. /, "") : t.title}</div></span>
                  <span className="r" />
                </Row>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
