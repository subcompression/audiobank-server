import { Fragment, useEffect, useState } from "react";
import { GridLoading, Problem, Reserve, Waiting } from "../components/States";
import { api, coverUrl, imageUrl, trackCover } from "../api";
import { AlbumCard, ArtistLinks, artistHref, trackAlbumHref } from "../components/ArtistLink";
import { lmsAlbumMenu, LATER_CHANGED } from "../components/ActionMenu";
import { Cover } from "../components/Cover";
import { ArtistImg } from "../components/ArtistImg";
import { Img } from "../components/Img";
import { Skeleton } from "../components/Editorial";
import { attempt } from "../components/notify";
import { StatsBlock } from "../components/StatsBlock";
import { albumNote } from "../components/VersionBadge";
import { number } from "../format";
import { TileRow } from "../components/TileRow";
import { href, usePageState } from "../router";
import { useAsync, useZone } from "../state";
import { Bookmark } from "../components/icons";
import { Toast } from "../components/Toast";
import { MixCollage } from "./Mix";
import { episodeDate, episodeLength, PODCASTS_CHANGED, useEpisodeActions } from "./Podcasts";
import type { ConcertItem, DiscoverItem, LaterItem, LmsAlbum, Mix, Mixes, NewReleaseItem, RecentPlay, SavedConcert, TidalItem } from "../types";
import { genreHref } from "./Genre";
import { serviceAlbumHref } from "./Service";

const TYPE_NAMES: Record<string, string> = { EP: "EP", Single: "Single", Live: "Live", Soundtrack: "Soundtrack", Remix: "Remix" };
const MONTHS = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sep.", "Okt.", "Nov.", "Dez."];


function ago(iso: string): string {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 1) return "gerade eben";
  if (min < 60) return `vor ${min} Min.`;
  const h = Math.round(min / 60);
  if (h < 24) return `vor ${h} Std.`;
  const d = Math.round(h / 24);
  return d === 1 ? "gestern" : `vor ${d} Tagen`;
}

/** Compact for the narrow date column: 11.12.26 · Dez. 26 · 2026 */
function releaseDate(date: string): string {
  const [y, m, d] = date.split("-");
  if (!m) return y;
  if (!d) return `${MONTHS[Number(m) - 1] ?? m} ${y.slice(2)}`;
  return `${d}.${m}.${y.slice(2)}`;
}

const RECENT_BADGE: Record<string, string> = {
  tidal: "TIDAL", qobuz: "Qobuz", spotify: "Spotify", deezer: "Deezer", radio: "Radio", stream: "Stream",
};

function recentHref(p: RecentPlay): string {
  if (p.lms_album_id) return href(`/album/lms/${p.lms_album_id}`);
  if (p.album_id) return href(`/album/${p.album_id}`);
  return href("/album/by-name", { artist: p.artist ?? "", title: p.album ?? p.title ?? "" });
}

const recentKey = (p: RecentPlay) => `${p.podcast?.episode ?? p.album_id ?? p.album}-${p.played_at}`;

/** Something played lately: an album (or title) or a podcast episode. */
function RecentTile({ p }: { p: RecentPlay }) {
  return p.podcast ? (
    <AlbumCard to={p.podcast.feed_id !== null ? href(`/podcast/${p.podcast.feed_id}`) : href("/podcast", { url: p.podcast.feed_url, img: p.podcast.image_url })}
      cover={<Cover src={p.podcast.image} alt={p.podcast.feed_title} />}
      title={p.podcast.episode}
      artist={p.podcast.feed_title}
      extra={`${ago(p.played_at)} · Podcast`} />
  ) : (
    <AlbumCard to={recentHref(p)}
      cover={<Cover src={imageUrl(p.artwork_url, 300) ?? coverUrl(p.coverid, 300)} alt={p.album ?? ""}
        find={{ artist: p.artist, album: p.album }} />}
      title={p.album ?? p.title ?? ""}
      artist={<ArtistLinks name={p.artist} />}
      extra={[ago(p.played_at), RECENT_BADGE[p.source]].filter(Boolean).join(" · ")}
      menu={{ kind: "album", artist: p.artist ?? "", title: p.album ?? p.title ?? "", href: recentHref(p),
        cover: imageUrl(p.artwork_url, 300) ?? coverUrl(p.coverid, 300), lmsAlbumId: p.lms_album_id }} />
  );
}

function AddedTile({ a }: { a: LmsAlbum }) {
  return (
    <AlbumCard to={href(`/album/lms/${a.id}`)}
      cover={<Cover src={coverUrl(a.artwork_track_id, 300)} alt={a.album} find={{ artist: a.artist, album: a.album }} />}
      title={a.album}
      artist={<ArtistLinks name={a.artist} lmsIds={a.artist_id} />}
      extra={albumNote(a)} menu={lmsAlbumMenu(a)} />
  );
}

const ACTIVITY_LIMIT = 80;

/** "Letzte Aktivität" in full: the last 80 played and the last 80 added. */
export function ActivityView({ tab }: { tab: "played" | "added" }) {
  const played = useAsync((s) => api.recentPlays(ACTIVITY_LIMIT, s), [], "activity-played");
  // files and streamed copies of an album come back as one entry: ask for a few more
  const added = useAsync((s) => api.lmsAlbums({ sort: "new", limit: ACTIVITY_LIMIT + 40 }, s), [], "activity-added");
  const { data, loading, error, reload } = tab === "added" ? added : played;
  const open = (t: string) => window.location.replace(href("/activity", { tab: t }));
  return (
    <div className="page">
      <h1 className="h-display">Letzte Aktivität</h1>
      <div className="tabs-line" role="tablist">
        <button role="tab" aria-selected={tab === "played"} className={tab === "played" ? "on" : ""} onClick={() => open("played")}>Wiedergegeben</button>
        <button role="tab" aria-selected={tab === "added"} className={tab === "added" ? "on" : ""} onClick={() => open("added")}>Hinzugefügt</button>
      </div>
      {loading && !data ? <GridLoading /> : !data ? <Problem error={error ?? ""} retry={reload} /> : !data.length ? (
        <p className="muted">{tab === "added" ? "Noch keine Alben in deiner Bibliothek." : "Sobald du Musik hörst, erscheint sie hier."}</p>
      ) : (
        <div className="grid">
          {tab === "added"
            ? (added.data ?? []).slice(0, ACTIVITY_LIMIT).map((a) => <AddedTile key={a.id} a={a} />)
            : (played.data ?? []).map((p) => <RecentTile key={recentKey(p)} p={p} />)}
        </div>
      )}
    </div>
  );
}

export function HomeView() {
  const { data: home, loading, error, reload } = useAsync((s) => api.home(s), [], "home");
  const added = useAsync((s) => api.lmsAlbums({ sort: "new", limit: 18 }, s), [], "home-added");
  const [shuffle, setShuffle] = useState(0);
  const random = useAsync((s) => api.lmsAlbums({ sort: "random", limit: 16 }, s), [shuffle], "home-random");
  const mixes = useAsync((s) => api.mixes(s), [], "mixes");

  // the history grows while music plays
  useEffect(() => {
    const t = window.setInterval(reload, 60000);
    return () => window.clearInterval(t);
  }, [reload]);

  const [activityTab, setActivityTab] = usePageState<"played" | "added">("activity", "played");

  // the "Fortfahren" card already stands for the album that is playing: don't show it a second time
  const { status } = useZone();
  const now = status && status.mode !== "stop" ? status.current : null;
  const same = (a?: string | null, b?: string | null) => !!a && !!b && a.trim().toLowerCase() === b.trim().toLowerCase();
  const recent = (home?.recent ?? []).filter((p) => !(now && !p.podcast && (
    (now.album ? same(p.album, now.album) : same(p.title, now.title)) && (!p.artist || !now.artist || same(p.artist, now.artist)
      || p.artist.toLowerCase().includes(now.artist.toLowerCase()) || now.artist.toLowerCase().includes(p.artist.toLowerCase()))
  )));

  return (
    <div className="page">
      <aside className="band band-albums home-activity">
        <div className="band-inner">
          <div className="sec-head">
            <h2 className="h-section">Letzte Aktivität</h2>
            <a className="artist-link" href={href("/activity", { tab: activityTab })}>Alle ansehen</a>
          </div>
          <div className="band-tabs" role="tablist">
            <button role="tab" aria-selected={activityTab === "played"} className={activityTab === "played" ? "on" : ""}
              onClick={() => setActivityTab("played")}>Wiedergegeben</button>
            <button role="tab" aria-selected={activityTab === "added"} className={activityTab === "added" ? "on" : ""}
              onClick={() => setActivityTab("added")}>Hinzugefügt</button>
          </div>
        {activityTab === "added" ? added.loading && !added.data ? <Skeleton h={224} /> : !added.data ? (
          <Problem error={added.error ?? ""} retry={added.reload} />
        ) : (
          <TileRow key="added" name="added" fold={false}>
            {added.data.map((a) => <AddedTile key={a.id} a={a} />)}
          </TileRow>
        ) : loading && !home ? (
          <Skeleton h={224} />
        ) : !home ? (
          <Problem error={error ?? ""} retry={reload} />
        ) : home.recent.length ? (
          <TileRow key="recent" name="recent" fold={false}>
            <ContinueCard />
            {recent.map((p) => <RecentTile key={recentKey(p)} p={p} />)}
          </TileRow>
        ) : (
          <p>Sobald du Musik hörst, erscheint sie hier.</p>
        )}
        </div>
      </aside>

      <Reserve name="later"><ListenLater /></Reserve>
      <Reserve name="daily">{mixes.loading && !mixes.data ? <Waiting /> : <DailyPick data={mixes.data?.daily ?? null} />}</Reserve>
      <Reserve name="mixes">{mixes.loading && !mixes.data ? <Waiting /> : <DailyMixes mixes={mixes.data?.mixes ?? []} />}</Reserve>
      <Reserve name="stream-mixes"><StreamMixes /></Reserve>
      <Reserve name="genres"><GenresForYou /></Reserve>
      <Reserve name="artists">{loading && !home ? <Waiting /> : <RecommendedArtists items={home?.discover ?? []} />}</Reserve>
      <Reserve name="podcasts"><PodcastBand /></Reserve>

      <Reserve name="releases">{loading && !home ? <Waiting /> : home && <Releases items={home.releases ?? []} tracked={home.releases_info.artists_tracked ?? 0}
        lastRun={home.releases_info.last_run ?? null} />}</Reserve>

      <Reserve name="bandcamp"><BandcampNew /></Reserve>

      <Reserve name="random">{random.loading && !random.data ? <Waiting /> : random.data && random.data.length > 0 && (
        <section>
          <h2 className="h-section">Wiederentdecken</h2>
          <TileRow name="random" className="swipe-grid">
            {random.data.map((a) => (
              <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
                cover={<Cover src={coverUrl(a.artwork_track_id, 400)} alt={a.album}
                  find={{ artist: a.artist, album: a.album }} />}
                title={a.album}
                artist={<ArtistLinks name={a.artist} lmsIds={a.artist_id} />}
                extra={albumNote(a)} menu={lmsAlbumMenu(a)} />
            ))}
          </TileRow>
          <div className="btn-row" style={{ marginTop: 16 }}>
            <button className="btn" onClick={() => setShuffle((n) => n + 1)}>Neu mischen</button>
          </div>
        </section>
      )}</Reserve>

      <Reserve name="concerts"><Concerts /></Reserve>

      <StatsBlock />
    </div>
  );
}

/** First card of "Wiedergegeben": what the selected zone is playing or was paused at.
 *  Leads to the album (podcast: its page) like the cards next to it; only radio has none and opens "Läuft gerade". */
function ContinueCard() {
  const { zoneId, status } = useZone();
  const t = status?.current;
  const remote = t?.source === "remote" ? t.url : null;
  const { data: ep } = useAsync((s) => (zoneId && remote ? api.podcastPlaying(zoneId, s) : Promise.resolve(null)), [zoneId, remote]);
  if (!t || !status || status.mode === "stop") return null;
  const left = Math.max(0, status.playlist_tracks - (status.playlist_cur_index ?? 0) - 1);
  const podcast = remote && ep
    ? ep.feed_id !== null ? href(`/podcast/${ep.feed_id}`) : ep.feed_url ? href("/podcast", { url: ep.feed_url }) : null
    : null;
  return (
    <a className="card continue-card" href={podcast ?? trackAlbumHref(t) ?? "#/"}>
      <Cover src={trackCover(t, 300)} alt="" />
      <div className="t">{t.title}</div>
      <div className="s">{t.artist ?? t.album ?? ""}</div>
      <div className="s">{status.mode === "play" ? "Läuft gerade" : "Weiterhören"}{left > 0 ? ` · noch ${left} Titel` : ""}</div>
    </a>
  );
}

/** "Weil du X gehört hast": one of your current artists a day, with its new releases and similar artists. */
function DailyPick({ data }: { data: Mixes["daily"] }) {
  if (!data) return null;
  const a = data.artist;
  return (
    <aside className="band band-albums daily-pick">
      <div className="band-inner">
        <div className="daily-head">
          <span className="daily-photo"><ArtistPhoto id={a.id} name={a.name} /></span>
          <div>
            <div className="muted">Weil du gehört hast</div>
            <a className="daily-artist" href={artistHref({ id: a.id, name: a.name })}>{a.name}</a>
          </div>
        </div>
        <h2 className="h-section">Tägliche Empfehlungen</h2>
        <TileRow name="daily">
          {data.items.map((i) => i.kind === "release" ? (
            <AlbumCard key={`r-${i.mbid}`}
              to={href("/album/by-name", { artist: i.artist, title: i.title })}
              cover={<Cover src={`/api/covers/release-group/${i.mbid}`} alt={i.title} find={{ artist: i.artist, album: i.title }} />}
              title={i.title} artist={i.artist} extra={`Neu · ${releaseDate(i.date)}`} />
          ) : (
            <AlbumCard key={`a-${i.name}`}
              to={i.id != null ? artistHref({ id: i.id, name: i.name }) : artistHref({ name: i.name, mbid: i.mbid })}
              cover={<Cover src={i.mbid ? `/api/covers/artist/${i.mbid}` : null} alt={i.name} artist={i.name} />}
              title={i.name} artist={`wie ${(i.via?.length ? i.via : [a.name])[0]}`}
              extra={i.in_library ? "In Bibliothek" : undefined} />
          ))}
        </TileRow>
      </div>
    </aside>
  );
}

function ArtistPhoto({ id, name }: { id: number; name: string }) {
  return <ArtistImg name={name} src={`/api/artists/${id}/image`} fallback={<span className="initials" aria-hidden>{initialsOf(name)}</span>} />;
}

/** Daily mixes: an artist you play a lot plus the similar ones in your library – your own files. */
function DailyMixes({ mixes }: { mixes: Mix[] }) {
  const { zoneId } = useZone();
  const [msg, setMsg] = useState<string | null>(null);
  if (!mixes.length) return null;
  const play = async (m: Mix) => {
    if (!zoneId) return setMsg("Wähle zuerst einen Lautsprecher");
    try {
      const r = await api.playMix(zoneId, m.seed.id);
      setMsg(`Tagesmix ${m.number} läuft, ${r.tracks} Titel`);
    } catch (e) {
      setMsg((e as Error).message);
    }
    window.setTimeout(() => setMsg(null), 3500);
  };
  return (
    <section>
      <h2 className="h-section">Tagesmixe</h2>
      <TileRow name="mixes" className="row-scroll mix-row">
        {mixes.map((m) => {
          const others = m.artists.slice(1, 4).map((a) => a.name);
          return (
            <div key={m.seed.id} className="later-tile">
              <a className="card mix-card" href={href(`/mix/${m.seed.id}`)}>
                <MixCollage artists={m.artists} number={m.number} />
                <div className="t">{m.seed.name}</div>
                <div className="s">{others.length ? `mit ${others.join(", ")}` : ""}</div>
              </a>
              <button className="pod-play" onClick={() => play(m)} aria-label={`Tagesmix ${m.number} abspielen`}>►</button>
            </div>
          );
        })}
      </TileRow>
      <Toast msg={msg} />
    </section>
  );
}

/** The personal mixes of your streaming service (TIDAL now; others once they offer them). */
function StreamMixes() {
  const { data, loading } = useAsync((s) => api.tidalMixes(s), [], "tidal-mixes");
  const { zoneId } = useZone();
  const [msg, setMsg] = useState<string | null>(null);
  const items = data?.items ?? [];
  if (loading && !data) return <Waiting />;
  if (!items.length) return null;
  const play = async (m: TidalItem) => {
    if (!zoneId) return setMsg("Wähle zuerst einen Lautsprecher");
    try {
      await api.playTidal(zoneId, "play", { url: m.url });
      setMsg(`${m.title} läuft`);
    } catch (e) {
      setMsg((e as Error).message);
    }
    window.setTimeout(() => setMsg(null), 3500);
  };
  return (
    <section>
      <h2 className="h-section">Mixe für dich <span className="count">{data?.service ?? "TIDAL"}</span></h2>
      <TileRow name="stream-mixes" className="row-scroll mix-row">
        {items.map((m) => (
          <div key={m.url} className="later-tile">
            <a className="card mix-card"
              href={href("/mix/tidal", { item: m.item_id, url: m.url, title: m.title, artists: m.subtitle, image: m.image })}>
              <Cover src={imageUrl(m.image, 400)} alt="" />
              <div className="t">{m.title}</div>
              <div className="s">{m.subtitle ?? ""}</div>
            </a>
            <button className="pod-play" onClick={() => play(m)} aria-label={`${m.title} abspielen`}>►</button>
          </div>
        ))}
      </TileRow>
      <Toast msg={msg} />
    </section>
  );
}

/** "Genres für dich": the genres you listen to, each behind a photo of one of its artists. */
function GenresForYou() {
  const { data, loading } = useAsync((s) => api.homeGenres(s), [], "home-genres");
  if (loading && !data) return <Waiting />;
  if (!data?.length) return null;
  return (
    <section>
      <h2 className="h-section">Genres für dich</h2>
      <TileRow name="genres" className="swipe-grid genre-grid">
        {data.map((g) => (
          <a key={g.tag} className="genre-tile" href={genreHref(g.tag)}
            title={g.top.length ? `z. B. ${g.top.map((t) => t.name).join(", ")}` : undefined}>
            {g.image_artist_id != null && <Img src={`/api/artists/${g.image_artist_id}/image`} />}
            <span className="genre-name">{g.tag}</span>
          </a>
        ))}
      </TileRow>
    </section>
  );
}

/** "Empfohlene Künstler": the first recommendations of "Entdecken", as round photos. */
function RecommendedArtists({ items }: { items: DiscoverItem[] }) {
  if (!items.length) return null;
  return (
    <section>
      <div className="sec-head">
        <h2 className="h-section">Empfohlene Künstler</h2>
        <a className="artist-link" href={href("/discover")}>Alle ansehen</a>
      </div>
      <TileRow name="artists" fold={false} className="row-scroll artist-row">
        {items.slice(0, 12).map((d) => (
          <a key={d.mbid ?? d.name} className="artist-round" href={artistHref({ name: d.name, mbid: d.mbid })}>
            <span className="round-photo">
              <ArtistImg name={d.name} src={d.mbid ? `/api/covers/artist/${d.mbid}` : null} />
              <span className="initials" aria-hidden>{initialsOf(d.name)}</span>
            </span>
            <span className="t">{d.name}</span>
            {d.because[0] && <span className="s">wie {d.because[0].name}</span>}
          </a>
        ))}
      </TileRow>
    </section>
  );
}

function initialsOf(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}

/** Albums and artists saved with "Später hören"; albums drop off once played, artists stay. */
export function LaterView() {
  return <div className="page"><ListenLater page /></div>;
}

function ListenLater({ page = false }: { page?: boolean }) {
  const { data, loading, error, reload } = useAsync((s) => api.later(s), [], "later");
  useEffect(() => {
    window.addEventListener(LATER_CHANGED, reload);
    return () => window.removeEventListener(LATER_CHANGED, reload);
  }, [reload]);
  const items = data?.items ?? [];
  const remove = async (i: LaterItem) => {
    if (await attempt(() => api.laterRemove(i.artist, i.title, i.kind ?? "album"))) reload();
  };
  const tile = (i: LaterItem) => i.kind === "artist" ? (
      <div key={i.key} className="later-tile">
        <a className="card artist-card" href={i.href}>
          <span className="artist-photo">
            <ArtistImg name={i.artist} src={i.cover} fallback={<span className="initials" aria-hidden>{initialsOf(i.artist)}</span>} />
          </span>
          <div className="t">{i.artist}</div>
          <div className="s">Künstler</div>
        </a>
        <button className="later-remove" aria-label={`${i.artist} aus „Später hören“ entfernen`}
          title="Entfernen" onClick={() => remove(i)}>×</button>
      </div>
    ) : (
      <div key={i.key} className="later-tile">
        <AlbumCard to={i.href}
          cover={<Cover src={i.cover} alt={i.title} />}
          title={i.title}
          artist={<ArtistLinks name={i.artist} />}
          extra={i.year ?? undefined}
          menu={{ kind: "album", artist: i.artist, title: i.title, href: i.href, cover: i.cover, year: i.year }} />
        <button className="later-remove" aria-label={`${i.title} aus „Später hören“ entfernen`}
          title="Entfernen" onClick={() => remove(i)}>×</button>
      </div>
    );
  if (!page && loading && !data) return <Waiting />;
  return (
    <section>
      {page ? <h1 className="h-display">Später hören</h1>
        : <h2 className="h-section">Später hören {items.length > 0 && <span className="count">{items.length}</span>}</h2>}
      {page && loading && !data ? <GridLoading n={6} /> : !data ? <Problem error={error ?? ""} retry={reload} /> : items.length === 0 ? (
        <p className="muted">Noch nichts gemerkt. Tippe auf einer Album- oder Künstlerseite auf „Später hören“. Gehörte Alben verschwinden von selbst.</p>
      ) : (
        page ? <div className="grid">{items.map(tile)}</div> : <TileRow name="later">{items.map(tile)}</TileRow>
      )}
    </section>
  );
}

/** Podcasts on the home page: episodes started (continue) first, then new ones. Nothing without subscriptions. */
function PodcastBand() {
  const { data, loading, reload } = useAsync((s) => api.podcasts(s), [], "podcasts");
  const actions = useEpisodeActions(reload);
  useEffect(() => {
    window.addEventListener(PODCASTS_CHANGED, reload);
    return () => window.removeEventListener(PODCASTS_CHANGED, reload);
  }, [reload]);
  if (loading && !data) return <Waiting />;
  if (!data?.feeds.length) return null;
  const seen = new Set<number | null>();
  const items = [...data.continue, ...data.new].filter((e) => !seen.has(e.id) && seen.add(e.id)).slice(0, 18);
  return (
    <section>
      <h2 className="h-section">
        <a href="#/podcasts" className="h-link">Podcasts</a>
        {data.new.length > 0 && <span className="count">{data.new.length} neu</span>}
      </h2>
      {items.length === 0 ? (
        <p className="muted">Keine neuen Folgen. <a className="artist-link" href="#/podcasts">Alle Podcasts</a></p>
      ) : (
        <TileRow name="podcasts">
          {items.map((ep) => (
            <div key={ep.id} className="later-tile">
              <AlbumCard to={href(`/podcast/${ep.feed_id}`)}
                cover={<Cover src={ep.image} alt={ep.feed_title} />}
                title={ep.title}
                artist={ep.feed_title}
                extra={ep.position_s > 0 ? episodeLength(ep) : episodeDate(ep.published)} />
              <button className="pod-play" aria-label={`${ep.title} abspielen`}
                title={ep.position_s > 0 ? "Weiterhören" : "Abspielen"} onClick={() => actions.play(ep)}>►</button>
            </div>
          ))}
        </TileRow>
      )}
      <Toast msg={actions.msg} />
    </section>
  );
}

/** "15.01." on a tile badge; month/year-only dates as they are */
function shortDate(date: string): string {
  const [y, m, d] = date.split("-");
  if (d) return `${d}.${m}.`;
  return m ? `${MONTHS[Number(m) - 1] ?? m} ${y}` : y;
}

function useExpandable<T>(items: T[], limit: number) {
  const [expanded, setExpanded] = usePageState(`all-${limit}`, false);
  const more = items.length > limit ? (
    <div className="btn-row" style={{ marginTop: 16 }}>
      <button className="btn" onClick={() => setExpanded((v) => !v)}>{expanded ? "Weniger" : `Alle ${items.length} zeigen`}</button>
    </div>
  ) : null;
  return { visible: expanded ? items : items.slice(0, limit), more };
}

const TILE_LIMIT = 12;

function Releases({ items: all, tracked, lastRun }: { items: NewReleaseItem[]; tracked: number; lastRun: string | null }) {
  const out = all.filter((r) => !r.upcoming);
  const soon = all.filter((r) => r.upcoming);
  const [when, setWhen] = usePageState<"out" | "soon" | null>("releases", null);
  const shown = when ?? (out.length || !soon.length ? "out" : "soon");
  const [kind, setKind] = usePageState<"all" | "albums" | "singles">("kind", "all");
  const base = shown === "out" ? out : soon;
  const isAlbum = (r: NewReleaseItem) => !r.primary_type || r.primary_type === "Album";
  const albums = base.filter(isAlbum).length;
  const items = kind === "all" ? base : base.filter((r) => isAlbum(r) === (kind === "albums"));
  const kinds = [["all", "Alle", base.length], ["albums", "Alben", albums], ["singles", "Singles & EPs", base.length - albums]] as const;
  return (
    <aside className="band band-albums home-releases" aria-label="Neuerscheinungen">
      <div className="band-inner">
      <h2 className="h-section">Neuerscheinungen</h2>
      {all.length > 0 && (
        <>
          <div className="band-tabs" role="tablist">
            <button role="tab" aria-selected={shown === "out"} className={shown === "out" ? "on" : ""}
              onClick={() => setWhen("out")}>Erschienen <span className="n">{out.length}</span></button>
            <button role="tab" aria-selected={shown === "soon"} className={shown === "soon" ? "on" : ""}
              onClick={() => setWhen("soon")}>Demnächst <span className="n">{soon.length}</span></button>
          </div>
          <div className="band-filter">
            {kinds.map(([k, label, n]) => (
              <button key={k} type="button" className={kind === k ? "on" : ""} aria-pressed={kind === k}
                onClick={() => setKind(k)} disabled={n === 0 && k !== "all"}>{label} <span className="n">{n}</span></button>
            ))}
          </div>
        </>
      )}
      {all.length > 0 && items.length === 0 ? (
        <p>{shown === "soon" ? "Gerade ist nichts angekündigt." : "Gerade ist nichts Neues erschienen."}</p>
      ) : items.length === 0 ? (
        <p>
          {tracked === 0
            ? "Hier erscheinen bald neue und angekündigte Alben deiner Künstler. Die Liste wird gerade aufgebaut."
            : !lastRun
              ? "Neue Alben deiner Künstler werden gesucht. Das dauert ein paar Minuten."
              : "In den letzten zwei Monaten ist von deinen Künstlern nichts Neues erschienen oder angekündigt."}
        </p>
      ) : (
        <>
          <TileRow name="releases">
            {items.map((r) => {
              const types = [r.primary_type !== "Album" ? r.primary_type : null, ...r.secondary_types]
                .filter((t): t is string => !!t)
                .map((t) => TYPE_NAMES[t] ?? t);
              return (
                <AlbumCard key={r.release_group_mbid}
                  to={href("/album/by-name", { artist: r.artist_credit || r.artist.name, title: r.title })}
                  cover={<Cover src={`/api/covers/release-group/${r.release_group_mbid}`} alt={r.title}
                    find={{ artist: r.artist_credit, album: r.title }} />}
                  title={r.title}
                  artist={<a className="artist-link" href={artistHref({ id: r.artist.id, name: r.artist.name })}>{r.artist_credit || r.artist.name}</a>}
                  extra={[r.upcoming ? `ab ${shortDate(r.date)}` : releaseDate(r.date), ...types].join(" · ")}
                  menu={{ kind: "album", artist: r.artist_credit || r.artist.name, title: r.title,
                    href: href("/album/by-name", { artist: r.artist_credit || r.artist.name, title: r.title }),
                    cover: `/api/covers/release-group/${r.release_group_mbid}`, year: r.date.slice(0, 4) }} />
              );
            })}
          </TileRow>
        </>
      )}
      </div>
    </aside>
  );
}

/** New releases of the artists and labels you follow on Bandcamp. */
function BandcampNew() {
  const { data, loading } = useAsync((s) => api.homeBandcamp(s), [], "home-bandcamp");
  if (loading && !data) return <Waiting />;
  if (!data || (data.status !== "login" && !data.items.length)) return null;
  return (
    <section>
      <h2 className="h-section">Neu auf Bandcamp</h2>
      {data.status === "login" && (
        <p className="muted">Bandcamp nimmt die Anmeldung nicht mehr an. Trag das Identitäts-Cookie in Lyrion bei Band's Campout neu ein.</p>
      )}
      {data.items.length > 0 && (
        <TileRow name="bandcamp">
          {data.items.map((a) => (
            <AlbumCard key={a.url} to={serviceAlbumHref("bandcamp", "Bandcamp", a)}
              cover={<Cover src={imageUrl(a.image, 300)} alt={a.title} />}
              title={a.title} artist={<ArtistLinks name={a.artist} />} />
          ))}
        </TileRow>
      )}
    </section>
  );
}

const WEEKDAYS = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
const SOURCE_LABEL: Record<string, string> = { songkick: "Songkick", musicbrainz: "MusicBrainz", ticketmaster: "Ticketmaster", bandsintown: "Bandsintown", venue: "Programm" };
const CONCERT_LIMIT = 6;

const concertKey = (c: { artist: string; date: string; city: string | null }) =>
  `${c.artist.trim().toLowerCase()}|${c.date}|${(c.city ?? "").trim().toLowerCase()}`;

interface SavedState {
  byKey: Map<string, SavedConcert>;
  toggle: (c: ConcertItem) => void;
}

function ConcertRow({ c, saved }: { c: ConcertItem; saved: SavedState }) {
  const [y, m, d] = c.date.split("-").map(Number);
  const day = new Date(y, m - 1, d);
  const place = [c.venue, c.city].filter(Boolean).join(", ");
  const mine = saved.byKey.get(concertKey(c));
  return (
    <li className={mine ? "concert saved" : "concert"}>
      <div className="concert-date" aria-label={day.toLocaleDateString("de-DE")}>
        <span className="cd-day">{d}</span>
        <span className="cd-month">{MONTHS[m - 1]}</span>
        <span className="cd-wd">{WEEKDAYS[day.getDay()]}{c.time ? ` ${c.time}` : ""}</span>
      </div>
      <div className="concert-main">
        <a className="concert-artist" href={artistHref({ id: c.artist_id, name: c.artist })}>{c.artist}</a>
        <div className="small muted concert-place">
          {place || "Ort folgt"}
          {c.distance_km != null && <> · {c.distance_km} km</>}
        </div>
        <div className="concert-links">
          {mine && (
            <a href={`/api/concerts/saved/${encodeURIComponent(mine.id)}/ics`} download
              title="Termin in den Kalender übernehmen">Kalender ↓</a>
          )}
          {c.sources.filter((s) => s.url).map((s) => (
            <a key={s.source} href={s.url!} target="_blank" rel="noreferrer">
              {SOURCE_LABEL[s.source] ?? s.source} ↗
            </a>
          ))}
        </div>
      </div>
      <button className={mine ? "concert-save on" : "concert-save"} onClick={() => saved.toggle(c)}
        aria-pressed={!!mine}
        aria-label={mine ? `${c.artist} nicht mehr merken` : `${c.artist} am ${day.toLocaleDateString("de-DE")} merken`}
        title={mine ? "Nicht mehr merken" : "Termin merken"}>
        <Bookmark filled={!!mine} />
      </button>
    </li>
  );
}

function ConcertList({ items, saved, limit = CONCERT_LIMIT }: { items: ConcertItem[]; saved: SavedState; limit?: number }) {
  const { visible, more } = useExpandable(items, limit);
  return (
    <>
      <ul className="concerts">{visible.map((c) => <ConcertRow key={concertKey(c)} c={c} saved={saved} />)}</ul>
      {more}
    </>
  );
}

/** Upcoming shows of your most-played artists: the ones you saved, near you, then elsewhere in Germany. */
function Concerts() {
  const { data, loading } = useAsync((s) => api.concerts(s), [], "concerts");
  const { data: savedData, reload } = useAsync((s) => api.savedConcerts(s), [], "concerts-saved");
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = usePageState<"near" | "germany" | "saved" | null>("concerts", null);
  const items = savedData?.items ?? [];
  const byKey = new Map(items.map((i) => [concertKey(i), i]));
  const saved: SavedState = {
    byKey,
    toggle: async (c) => {
      setError(null);
      try {
        const mine = byKey.get(concertKey(c));
        if (mine) await api.unsaveConcert(mine.id);
        else await api.saveConcert(c);
        reload();
      } catch (e) {
        setError((e as Error).message);
      }
    },
  };
  if (loading && !data) return <Waiting />;
  if (!data) return null;
  // a saved show is listed only under "Gemerkt"
  const notSaved = (c: ConcertItem) => !byKey.has(concertKey(c));
  const near = data.near.filter(notSaved);
  const germany = data.germany.filter(notSaved);
  const total = near.length + germany.length;
  const checked = data.checked_artists ?? 0;
  // one list at a time: near you, elsewhere in Germany, or the ones you saved
  const tabs = ([
    ["near", "In der Nähe", near.length],
    ["germany", near.length > 0 ? "Weitere" : "Deutschland", germany.length],
    ["saved", "Gemerkt", items.length],
  ] as const).filter(([, , n]) => n > 0);
  const shown = tabs.find(([k]) => k === tab)?.[0] ?? tabs[0]?.[0] ?? null;
  const list = shown === "near" ? near : shown === "germany" ? germany : items;
  return (
    <section>
      <h2 className="h-section">Konzerte {total + items.length > 0 && <span className="count">{total + items.length}</span>}</h2>
      {error && <div className="notice" role="alert">{error}</div>}
      {tabs.length > 0 && data.configured && (
        <>
          <div className="tabs-line concert-tabs" role="tablist">
            {tabs.map(([k, label, n]) => (
              <button key={k} role="tab" aria-selected={shown === k} className={shown === k ? "on" : ""}
                onClick={() => setTab(k)}>{label} <span className="n">{n}</span></button>
            ))}
          </div>
          {shown === "near" && <p className="small muted concert-note">bis {data.radius_km} km um {data.city}</p>}
          <ConcertList key={shown} items={list} saved={saved} />
        </>
      )}
      {!data.configured ? (
        <p className="muted">
          Konzerttermine sind noch nicht eingerichtet. Trag dafür in den <a className="artist-link" href="#/settings">Einstellungen unter „Konzerte“</a> deine Stadt ein.
        </p>
      ) : total === 0 && items.length > 0 ? null : total === 0 ? (
        <p className="muted">
          {checked === 0
            ? "Termine deiner meistgehörten Künstler werden gesucht. Das dauert eine Weile."
            : "Für deine meistgehörten Künstler sind gerade keine Konzerte in Deutschland bekannt."}
        </p>
      ) : (
        <>
          {data.city && !data.located && (
            <p className="small muted home-hint">„{data.city}“ wurde nicht gefunden, deshalb fehlt die Entfernung.</p>
          )}
          {!data.city && (
            <p className="small muted home-hint">Mit deiner Stadt stehen Konzerte in deiner Nähe oben. Eintragen kannst du sie in den <a className="artist-link" href="#/settings">Einstellungen unter „Konzerte“</a>.</p>
          )}
        </>
      )}
    </section>
  );
}


/** "Entdecken" (menu): artists several of yours have in common, which you don't have yet. */
export function DiscoverView() {
  const { data: home, loading, error, reload } = useAsync((s) => api.home(s), [], "home");
  return (
    <div className="page">
      <h1 className="h-display">Entdecken</h1>
      <p className="muted">Künstler, die zu mehreren deiner Künstler passen und die du noch nicht hast.</p>
      {error && !home ? <Problem error={error} retry={reload} /> : <Discover items={home?.discover ?? []} analysed={home?.discover_info.artists_analysed ?? 0}
        loading={loading && !home} limit={48} />}
    </div>
  );
}

function Discover({ items, analysed, loading, limit = TILE_LIMIT }: { items: DiscoverItem[]; analysed: number; loading: boolean; limit?: number }) {
  const { visible, more } = useExpandable(items, limit);
  return (
    <section>
      {loading ? (
        <GridLoading />
      ) : items.length === 0 ? (
        <p className="muted">
          {analysed < 5
            ? "Die Empfehlungen werden gerade aufgebaut."
            : "Gerade gibt es keine Empfehlungen."}
        </p>
      ) : (
        <>
          <div className="grid">
            {visible.map((d) => {
              const shown = d.because.slice(0, 2);
              const rest = d.links - shown.length;
              return (
                <AlbumCard key={d.mbid ?? d.name}
                  to={artistHref({ name: d.name, mbid: d.mbid })}
                  cover={<Cover src={d.mbid ? `/api/covers/artist/${d.mbid}` : null} alt={d.name} artist={d.name} />}
                  title={d.name}
                  artist={
                    <span className="because" title={d.listeners != null ? `${number(d.listeners)} Hörer:innen auf ListenBrainz` : undefined}>
                      wie {shown.map((b, i) => (
                        <Fragment key={b.id}>
                          {i > 0 && (rest > 0 ? ", " : " & ")}
                          <a className="artist-link" href={artistHref({ id: b.id, name: b.name })}>{b.name}</a>
                        </Fragment>
                      ))}
                      {rest > 0 && ` +${rest}`}
                    </span>
                  } />
              );
            })}
          </div>
          {more}
        </>
      )}
    </section>
  );
}
