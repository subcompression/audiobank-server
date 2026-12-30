import { attempt, notify, usePlayer } from "../components/notify";
import { HeroLoading, ListLoading, Problem } from "../components/States";
import { Fragment, useCallback, useState } from "react";
import { api, coverUrl, imageUrl } from "../api";
import { ArtistLinks, Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { CreditPeople, FileCredits, Reviews, SourceLine, Studios } from "../components/Editorial";
import { Check, NavBook, NavNow, NavPlaylist, NextUp, Play, Plus } from "../components/icons";
import { duration } from "../format";
import { href, usePageState } from "../router";
import { useAsync, useEditorialPolling, useZone } from "../state";
import type { AlbumView, PlayerStatus, TidalItem, Track } from "../types";
import { MyListens } from "../components/MyListens";
import { SOURCE_NAMES } from "../components/VersionBadge";
import { AudiobookView } from "./Audiobooks";
import { labelHref } from "./Label";
import { OfflineButton } from "../components/OfflineButton";
import { AlbumHeart, TitleHeart, libraryTitle, streamedTitle, useTitleHearts } from "../components/Hearts";
import { LaterButton } from "../components/LaterButton";
import { AddToPlaylistButton, usePlaylistPicker } from "../components/PlaylistPicker";

// ------------------------------------------------------------------ routes

export function AlbumByLms({ id }: { id: number }) {
  const editorial = useCallback((s: AbortSignal) => api.albumByLms(id, s), [id]);
  return <AlbumPage editorial={editorial} lmsAlbumId={id} deps={[`lms:${id}`]} />;
}

export function AlbumById({ id }: { id: number }) {
  const editorial = useCallback((s: AbortSignal) => api.albumById(id, s), [id]);
  return <AlbumPage editorial={editorial} deps={[`id:${id}`]} />;
}

export function AlbumByName({ artist, title }: { artist: string; title: string }) {
  const editorial = useCallback((s: AbortSignal) => api.albumByName(artist, title, s), [artist, title]);
  return <AlbumPage editorial={editorial} deps={[`name:${artist}|${title}`]} />;
}

export function TidalAlbum(p: { itemId: string; title: string; artist: string; url: string | null; image: string | null }) {
  const editorial = useCallback((s: AbortSignal) => api.albumByName(p.artist, p.title, s), [p.artist, p.title]);
  return <AlbumPage editorial={editorial} deps={[`tidal:${p.itemId}`]} tidal={p} />;
}

/** "In Bibliothek aufnehmen" for a TIDAL album: adds it to the TIDAL collection, which Lyrion imports
 *  into its library on the scan audiobank starts right after. */
function LibraryButton({ url }: { url: string }) {
  const status = useAsync((s) => api.tidalAlbumFavorite(url, s), [url]);
  const [state, setState] = useState<"idle" | "busy" | "added" | "removed" | "error">("idle");
  const favorite = state === "added" ? true : state === "removed" ? false : status.data?.favorite;
  if (status.data?.status && status.data.status !== "ok") return null;
  if (favorite == null && state === "idle") return null;
  const toggle = async () => {
    const on = !favorite;
    setState("busy");
    try {
      await api.setTidalAlbumFavorite(url, on);
      setState(on ? "added" : "removed");
    } catch {
      setState("error");
    }
  };
  return (
    <>
      <button className={`btn${favorite ? " on" : ""}`} disabled={state === "busy"} onClick={toggle}
        title={favorite ? "Aus deiner TIDAL-Sammlung und damit aus der Bibliothek entfernen" : undefined}>
        {favorite ? <><Check /> In Bibliothek</> : <><Plus /> In Bibliothek aufnehmen</>}
      </button>
      {state === "added" && (
        <span className="small muted">Hinzugefügt. Das Album erscheint in ein paar Minuten in deiner Bibliothek.</span>
      )}
      {state === "error" && <span className="small muted">Das hat nicht geklappt. Versuch es bitte noch einmal.</span>}
    </>
  );
}

// ------------------------------------------------------------------ page

interface Props {
  editorial: (s: AbortSignal) => Promise<AlbumView>;
  deps: unknown[];
  lmsAlbumId?: number;
  tidal?: { itemId: string; title: string; artist: string; url: string | null; image: string | null };
}

function AlbumPage({ editorial, deps, lmsAlbumId, tidal: tidalProp }: Props) {
  const { zoneId } = useZone();
  const { data: album, error, loading, reload } = useAsync(editorial, deps, `album-${deps.join()}`);
  useEditorialPolling(album?.sources, reload);

  // an album known only from MusicBrainz (no own files, opened without a TIDAL link): look it up on TIDAL
  const needsLookup = !tidalProp && lmsAlbumId == null && !!album && album.lms_album_id == null;
  const lookup = useAsync(
    (s) => (needsLookup && album ? api.tidalFindAlbum(album.artist_credit ?? "", album.title, s) : Promise.resolve(null)),
    [needsLookup, album?.artist_credit, album?.title],
  );
  const found = lookup.data?.album ?? null;
  const tidal = tidalProp ?? (found
    ? { itemId: found.item_id, title: found.title, artist: found.subtitle ?? album?.artist_credit ?? "", url: found.url, image: found.image }
    : undefined);

  // on a TIDAL page the album's own library version is offered in the version switch, not shown
  const libId = lmsAlbumId ?? (tidal ? null : album?.lms_album_id) ?? null;
  const versionsOf = libId ?? album?.lms_album_id ?? null;
  const book = useAsync((s) => (libId != null ? api.audiobookOfAlbum(libId, s) : Promise.resolve({ id: null })),
    [libId], `album-book-${libId}`);
  const tracks = useAsync(
    (s) => (libId != null ? api.albumTracks(libId, s) : Promise.resolve([] as Track[])),
    [libId], `album-tracks-${libId}`,
  );
  const tidalTracks = useAsync(
    (s) => (tidal && libId == null ? api.tidalBrowse(tidal.itemId, s).then((r) => r.items) : Promise.resolve([] as TidalItem[])),
    [tidal?.itemId, libId], `album-tidal-${libId ?? tidal?.itemId}`,
  );
  const [tab, setTab] = usePageState<Tab>("tab", "tracks");
  const [more, setMore] = usePageState("more", false);
  const pickPlaylist = usePlaylistPicker();

  if (book.data?.id) return <AudiobookView id={book.data.id} />;
  if (loading && !album) return <HeroLoading />;
  if (!album) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const firstTrack = tracks.data?.[0];
  const rgCover = album.mbid_release_group ? `/api/covers/release-group/${album.mbid_release_group}` : null;
  // own files first, then the TIDAL picture; MusicBrainz' cover only once no tracks are coming
  const cover = firstTrack
    ? coverUrl(firstTrack.coverid ?? firstTrack.artwork_track_id, 800)
    : imageUrl(tidal?.image, 800) ?? (libId == null || (tracks.data && tracks.data.length === 0) ? rgCover : null);
  const fromTidal = libId == null && !!tidal;
  const peopleCount = new Set(album.credits.map((c) => c.artist.id)).size;

  const say = notify;
  const act = async (cmd: "load" | "add" | "insert") => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      if (libId != null) await api.queueLoad(zoneId, cmd, { album_id: libId });
      else if (tidal) await api.playTidal(zoneId, cmd === "load" ? "play" : cmd, { url: tidal.url, item_id: tidal.itemId });
      else return;
      say(cmd === "load" ? "Wird abgespielt" : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
    } catch (e) {
      say((e as Error).message);
    }
  };
  const searching = Object.values(album.sources).some((s) => s.status === "pending");
  const tabs = TABS.filter((t) => t.id !== "info" || searching || album.reviews.length > 0 || album.studios.length > 0);
  const shown = tabs.some((t) => t.id === tab) ? tab : "tracks";
  const canPlay = libId != null || !!tidal;
  const heart = (
    <AlbumHeart lmsAlbumId={versionsOf} artist={tidal?.artist || album.artist_credit || ""} title={tidal?.title || album.title}
      tidalItemId={tidal?.itemId} image={imageUrl(tidal?.image, 300) ?? rgCover} />
  );

  return (
    <div className="page">
      <div className="hero">
        <Cover src={cover} alt={album.title} />
        <div>
          <div className="kicker">
            {album.primary_type ?? "Album"}
            {fromTidal ? " · TIDAL" : album.in_library ? " · In deiner Bibliothek" : ""}
          </div>
          <h1 className="h-display">{album.title}</h1>
          <div className="byline">
            {album.artists.length
              ? album.artists.map((a, i) => (
                  <span key={a.id}>{i > 0 && ", "}<a href={href(`/artist/${a.id}`)}>{a.name}</a></span>
                ))
              : <ArtistLinks name={album.artist_credit} />}
          </div>
          <div className="meta" style={{ marginTop: 10 }}>
            {album.year && <span>{album.year}</span>}
            {album.label && <a className="artist-link" href={labelHref(album.label)}>{album.label}</a>}
            {album.catalog_number && <span>{album.catalog_number}</span>}
            {tracks.data?.length ? <span>{tracks.data.length} Titel</span> : null}
          </div>
          <MyListens listens={album.my_listens} what="dieses Album" ofWhat="Alben" />
          {versionsOf != null && <VersionPicker lmsAlbumId={versionsOf} current={fromTidal ? "tidal-search" : libId} />}
          {canPlay && (
            <div className="btn-row">
              <button className="btn primary" onClick={() => act("load")}><Play /> Album abspielen</button>
              <button className="btn" aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Weniger" : "Mehr"}</button>
              {heart}
            </div>
          )}
          {(more || !canPlay) && <div className="btn-row">
            {!canPlay && heart}
            {canPlay && (
              <>
                <button className="btn" onClick={() => act("insert")}><NextUp /> Als Nächstes spielen</button>
                <button className="btn" onClick={() => act("add")}><Plus /> In die Warteschlange</button>
              </>
            )}
            <LaterButton artist={album.artist_credit || album.artists.map((a) => a.name).join(", ")} title={album.title}
              year={album.year}
              cover={(firstTrack ? coverUrl(firstTrack.coverid ?? firstTrack.artwork_track_id, 300) : imageUrl(tidal?.image, 300))
                ?? rgCover} />
            {canPlay && (
              <button type="button" className="btn" onClick={() => pickPlaylist(
                [libId != null ? { lms_album_id: libId } : { tidal_item_id: tidal!.itemId, album: album.title }],
                album.title)}>
                <NavPlaylist /> Zur Playlist
              </button>
            )}
            {libId != null && !fromTidal && (
              <button type="button" className="btn" onClick={async () => {
                if (await attempt(() => api.markAudiobook(libId, true), "Steht jetzt bei den Hörbüchern")) book.reload();
              }}><NavBook /> Als Hörbuch behandeln</button>
            )}
            {libId != null && !fromTidal && <OfflineButton albumId={libId} />}
            {fromTidal && tidal?.url?.startsWith("tidal://album:") && <LibraryButton url={tidal.url} />}
          </div>}
        </div>
      </div>

      <div className="tabs" role="tablist" aria-label="Album">
        {tabs.map((t) => (
          <button key={t.id} role="tab" type="button" aria-selected={shown === t.id}
            className={shown === t.id ? "active" : ""} onClick={() => setTab(t.id)}>
            {t.label}
            {t.id === "info" && album.reviews.length > 0 && <span className="count">{album.reviews.length}</span>}
            {t.id === "people" && peopleCount > 0 && <span className="count">{peopleCount}</span>}
          </button>
        ))}
      </div>

      {shown === "tracks" && (
        <div role="tabpanel">
          {libId != null && (tracks.error && !tracks.data
            ? <Problem error={tracks.error} retry={tracks.reload} />
            : <TrackList tracks={tracks.data} albumId={libId} />)}
          {fromTidal && tidalTracks.error && !tidalTracks.data && <Problem error={tidalTracks.error} retry={tidalTracks.reload} />}
          {lookup.error && <Problem error={lookup.error} retry={lookup.reload} />}
          {fromTidal && <TidalTrackList items={tidalTracks.data} loading={tidalTracks.loading} album={tidal?.title || album.title} />}
          {needsLookup && lookup.loading && !found && <ListLoading />}
          {needsLookup && !lookup.loading && lookup.data && !found && (
            <p className="small muted">Weder in deiner Bibliothek noch bei TIDAL gefunden.</p>
          )}
        </div>
      )}

      {shown === "info" && (
        <div role="tabpanel">
          <Reviews album={album} />
          <Studios album={album} />
          <SourceLine sources={album.sources} />
        </div>
      )}

      {shown === "people" && (
        <div role="tabpanel">
          {album.credits.length > 0 ? (
            <>
              <CreditPeople credits={album.credits} mainArtistIds={album.artists.map((a) => a.id)} albumId={album.id}
              totalTracks={tracks.data?.length || tidalTracks.data?.filter((i) => i.type === "audio").length || null} />
              <p className="small muted source">
                Quelle: {album.mbid_release_group
                  ? <a className="artist-link" href={`https://musicbrainz.org/release-group/${album.mbid_release_group}`} target="_blank" rel="noreferrer noopener">MusicBrainz ↗</a>
                  : "MusicBrainz"}
              </p>
            </>
          ) : (
            <FileCredits tracks={tracks.data} releaseGroup={album.mbid_release_group} />
          )}
        </div>
      )}
    </div>
  );
}

const TABS = [
  { id: "tracks", label: "Titel" },
  { id: "info", label: "Info" },
  { id: "people", label: "Mitwirkende" },
] as const;
type Tab = (typeof TABS)[number]["id"];

/** The number in tidal://123.flc: the same title may come with another file ending. */
const tidalTrack = (url: string | null | undefined) => /^tidal:\/\/(\d+)\.\w+$/.exec(url ?? "")?.[1];

/** Is this the title the chosen speaker is at? TIDAL titles outside the library are only known by their address. */
function isCurrent(status: PlayerStatus | null, track: { id?: Track["id"]; url: string | null }): boolean {
  const now = status?.current;
  if (!now || status.mode === "stop") return false;
  if (track.id != null && track.id === now.id) return true;
  const tidal = tidalTrack(track.url);
  return tidal != null && tidal === tidalTrack(now.url);
}

/** The number of a title; the running one carries the "Jetzt läuft" sign instead. */
function TrackNumber({ n, current, paused }: { n: number; current: boolean; paused: boolean }) {
  if (!current) return <span className="n">{n}</span>;
  const label = paused ? "Angehalten" : "Läuft gerade";
  return <span className="n" role="img" aria-label={label} title={label}><NavNow /></span>;
}

function TrackList({ tracks, albumId }: { tracks: Track[] | null; albumId: number }) {
  const { status } = useZone();
  const player = usePlayer();
  const hearts = useTitleHearts((tracks ?? []).map(libraryTitle));
  if (!tracks) return <ListLoading />;
  if (!tracks.length) return null;
  const discs = new Set(tracks.map((t) => t.disc ?? 1)).size > 1;
  const paused = status?.mode === "pause";
  const play = (index: number) => player(async (zone) => {
    await api.queueLoad(zone, "load", { album_id: albumId, start: index });
  });
  return (
    <section>
      <ul className="list">
        {tracks.map((t, i) => {
          const current = isCurrent(status, t);
          return (
          <Fragment key={String(t.id)}>
          {discs && (i === 0 || (t.disc ?? 1) !== (tracks[i - 1].disc ?? 1)) && <li className="disc">CD {t.disc ?? 1}</li>}
          <li>
            <Row className={current ? "current" : ""} onActivate={() => play(i)}>
              <TrackNumber n={t.tracknum ?? i + 1} current={current} paused={paused} />
              <span className="main">
                <div className="ti">{t.title}</div>
                {t.artist && t.artist !== t.albumartist && (
                  <div className="su"><ArtistLinks name={t.artist} lmsIds={t.artist_id} /></div>
                )}
              </span>
              <span className="r">{duration(t.duration)}</span>
              <TitleHeart hearts={hearts} i={i} />
              {typeof t.id === "number" && <AddToPlaylistButton item={{ lms_track_id: t.id }} label={t.title ?? ""} />}
            </Row>
          </li>
          </Fragment>
          );
        })}
      </ul>
    </section>
  );
}

function TidalTrackList({ items, loading, album }: { items: TidalItem[] | null; loading: boolean; album: string }) {
  const { status } = useZone();
  const player = usePlayer();
  const tracks = (items ?? []).filter((i) => i.type === "audio");
  const hearts = useTitleHearts(tracks.map((t) => streamedTitle(t, album)));
  if (loading && !items) return <ListLoading />;
  if (!tracks.length) return null;
  return (
    <section>
      <ul className="list">
        {tracks.map((t, i) => {
          const current = isCurrent(status, t);
          return (
          <li key={t.item_id}>
            <Row className={current ? "current" : ""} onActivate={() => player((zone) => api.playTidal(zone, "play", { url: t.url, item_id: t.item_id }))}>
              <TrackNumber n={i + 1} current={current} paused={status?.mode === "pause"} />
              <span className="main">
                <div className="ti">{t.title}{t.explicit && <span className="muted"> · Explicit</span>}</div>
                {t.subtitle && <div className="su"><ArtistLinks name={t.subtitle} /></div>}
              </span>
              <span className="r" />
              <TitleHeart hearts={hearts} i={i} />
              {t.url && /^tidal:\/\/\d+\.\w+$/.test(t.url) && (
                <AddToPlaylistButton label={t.title}
                  item={{ url: t.url, title: t.title, artist: t.subtitle, image: t.image }} />
              )}
            </Row>
          </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Switch between versions of one album: files, TIDAL collection – or TIDAL outside the collection. */
function VersionPicker({ lmsAlbumId, current }: { lmsAlbumId: number; current: number | "tidal-search" | null }) {
  const { data } = useAsync((s) => api.albumVersions(lmsAlbumId, s), [lmsAlbumId]);
  if (!data) return null;
  const options = data.versions.map((v) => ({
    key: `v${v.id}`,
    on: current === v.id,
    label: SOURCE_NAMES[v.source] ?? v.source,
    detail: [v.format, v.year && data.versions.some((o) => o.year !== v.year) ? String(v.year) : null].filter(Boolean).join(" · "),
    to: href(`/album/lms/${v.id}`),
  }));
  if (data.tidal) {
    const t = data.tidal;
    options.push({
      key: "tidal", on: current === "tidal-search", label: "TIDAL", detail: "nicht in deiner Bibliothek",
      to: href("/album/tidal", { item: t.item_id, title: t.title, artist: t.subtitle ?? "", url: t.url ?? "", image: t.image ?? "" }),
    });
  }
  if (options.length < 2) return null;
  return (
    <div className="versions" role="radiogroup" aria-label="Version">
      <span className="small muted">Version</span>
      {options.map((o) => (
        <a key={o.key} className={`version ${o.on ? "on" : ""}`} role="radio" aria-checked={o.on}
          href={o.to} onClick={(e) => { if (o.on) e.preventDefault(); else { e.preventDefault(); window.location.replace(o.to); } }}>
          <b>{o.label}</b>{o.detail && <span>{o.detail}</span>}
        </a>
      ))}
    </div>
  );
}
