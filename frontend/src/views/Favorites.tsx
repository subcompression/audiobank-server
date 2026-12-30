import { useEffect } from "react";
import { api, coverUrl } from "../api";
import { lmsAlbumMenu, HEARTS_CHANGED } from "../components/ActionMenu";
import { AlbumCard, ArtistLinks, Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { TitleHeart, useTitleHearts } from "../components/Hearts";
import { Play } from "../components/icons";
import { usePlayer } from "../components/notify";
import { itemCover } from "../components/PlaylistPicker";
import { GridLoading, Problem } from "../components/States";
import { duration } from "../format";
import { href } from "../router";
import { useAsync } from "../state";

/** Everything with a heart: play it shuffled, or start at one of the titles. */
export function FavoritesView() {
  const { data, error, loading, reload } = useAsync((s) => api.favorites(s), [], "favorites");
  useEffect(() => {
    window.addEventListener(HEARTS_CHANGED, reload);
    return () => window.removeEventListener(HEARTS_CHANGED, reload);
  }, [reload]);
  const play = usePlayer();
  const titles = data?.titles ?? [];
  const albums = data?.albums ?? [];
  const hearts = useTitleHearts(titles);

  return (
    <div className="page">
      <h1 className="h-display">Lieblinge</h1>
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading n={6} />}
      {data && !titles.length && !albums.length && (
        <p className="muted">
          Noch nichts markiert. Tippe bei einem Album oder Titel auf das Herz. Mixe, das Radio aus deiner Sammlung und
          Musikwünsche per Sprache spielen es dann öfter.
        </p>
      )}
      {(titles.length > 0 || albums.length > 0) && (
        <div className="btn-row">
          <button type="button" className="btn primary" onClick={() => play((zone) => api.playFavorites(zone, null))}>
            <Play /> Gemischt abspielen
          </button>
        </div>
      )}
      {albums.length > 0 && (
        <section>
          <h2 className="h-section">Alben <span className="count">{albums.length}</span></h2>
          <div className="grid">
            {albums.map((a) => (
              <AlbumCard key={`${a.artist}|${a.title}`}
                to={a.library ? href(`/album/lms/${a.library.id}`) : a.href ?? href("/album/by-name", { artist: a.artist, title: a.title })}
                cover={<Cover src={a.library ? coverUrl(a.library.artwork_track_id, 400) : a.image} alt={a.title}
                  find={{ artist: a.artist, album: a.title }} />}
                title={a.title} artist={<ArtistLinks name={a.artist} lmsIds={a.library?.artist_id} />}
                menu={a.library ? lmsAlbumMenu(a.library) : undefined} />
            ))}
          </div>
        </section>
      )}
      {titles.length > 0 && (
        <section>
          <h2 className="h-section">Titel <span className="count">{titles.length}</span></h2>
          <ul className="list">
            {titles.map((t, i) => (
              <li key={`${t.artist}|${t.title}`}>
                <Row onActivate={() => play((zone) => api.playFavorites(zone, i))}>
                  <span className="thumb"><Cover src={itemCover(t.image, 100)} alt="" /></span>
                  <span className="main">
                    <div className="ti">{t.title}</div>
                    <div className="su"><ArtistLinks name={t.artist} />{t.album && ` · ${t.album}`}{t.streamed && " · TIDAL"}</div>
                  </span>
                  <span className="r">{duration(t.duration)}</span>
                  <TitleHeart hearts={hearts} i={i} />
                </Row>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
