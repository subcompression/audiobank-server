import { useCallback } from "react";
import { api, trackCover } from "../api";
import { ArtistLinks, Row, trackAlbumHref } from "../components/ArtistLink";
import { HeroLoading, Problem } from "../components/States";
import { Cover } from "../components/Cover";
import { Credits, Reviews, Skeleton, SourceLine, Studios } from "../components/Editorial";
import { reconnect, usePlayer } from "../components/notify";
import { TitleHeart, runningTitle, useTitleHearts } from "../components/Hearts";
import { Chapters } from "../components/Chapters";
import { useTransport } from "../components/transport";
import { AutoplayToggle } from "../components/Autoplay";
import { REPLAY_GAIN_MODES, duration, replayGain, signalChips } from "../format";
import { href } from "../router";
import { useAsync, useEditorialPolling, usePosition, useZone } from "../state";
import type { AlbumView, Track } from "../types";

export function NowPlaying({ onOpenZones }: { onOpenZones: () => void }) {
  const { zoneId, status, overview, connected, error } = useZone();
  const t = status?.current ?? null;
  const hearts = useTitleHearts(t ? [runningTitle(t)] : []);

  if (!overview || (zoneId && !status)) {
    return connected && !error
      ? <HeroLoading />
      : <div className="page"><Problem error="Audiobank ist gerade nicht erreichbar." retry={reconnect} /></div>;
  }
  if (!zoneId || !status) {
    return (
      <div className="empty-state">
        <div className="h-display">Kein Lautsprecher gewählt</div>
        <button className="btn primary" onClick={onOpenZones}>Lautsprecher wählen</button>
      </div>
    );
  }
  if (!t) {
    return (
      <div className="empty-state">
        <div className="kicker">{status.player_name}</div>
        <div className="h-display">Die Warteschlange ist leer</div>
        <p>Such dir etwas zum Hören aus.</p>
        <div className="btn-row" style={{ justifyContent: "center" }}>
          <a className="btn primary" href="#/search">Musik suchen</a>
          <a className="btn" href="#/library">Alben ansehen</a>
        </div>
      </div>
    );
  }

  const playing = status.mode === "play";
  const artistName = t.albumartist ?? t.artist ?? "";
  const albumHref = trackAlbumHref(t);
  const rg = replayGain(t.replay_gain);
  const rgMode = status.replay_gain_mode != null ? REPLAY_GAIN_MODES[status.replay_gain_mode] : null;

  // the band above the player: album artist (one name, one link); the track artist line below may differ
  const bandIds = !t.albumartist || t.albumartist === t.artist ? t.artist_id : null;
  const showComposer = !!t.composer && t.composer !== t.artist && t.composer !== t.albumartist;

  return (
    <div className="page">
      <header className="np-head">
        <div className="kicker">{playing ? "Läuft gerade" : status.mode === "pause" ? "Pausiert" : "Gestoppt"} · {status.player_name}</div>
        {artistName && (
          <h2 className="np-band"><ArtistLinks name={artistName} lmsIds={bandIds} /></h2>
        )}
      </header>
      <div className="np">
        <Cover className="art" src={trackCover(t, 900)} alt={t.album ?? t.title ?? ""} />
        <div>
          <div className="np-title-row"><h1 className="np-title">{t.title}</h1><TitleHeart hearts={hearts} i={0} /></div>
          <div className="np-sub">
            <ArtistLinks name={t.artist} lmsIds={t.artist_id} />
            {t.album && (
              <>
                {" — "}
                {albumHref ? <a href={albumHref}><i>{t.album}</i></a> : <i>{t.album}</i>}
              </>
            )}
            {t.year ? <span className="muted"> ({t.year})</span> : null}
          </div>
          {showComposer && (
            <div className="np-composer">Komposition: <ArtistLinks name={t.composer} /></div>
          )}

          <AutoplayToggle zoneId={zoneId} />

          <p className="signal small muted">
            {[...signalChips(t.signal, t.source), rgMode && rgMode !== "aus" && `Lautstärke angepasst${rg ? ` (${rg})` : ""}`].filter(Boolean).join(" · ")}
          </p>
        </div>
      </div>

      {t.source === "remote" && status.can_seek && <EpisodeChapters zoneId={zoneId} track={t} />}
      <AlbumEditorial track={t} artist={artistName} />
      <UpNext />
    </div>
  );
}

/** The chapters of the podcast episode that is playing. */
function EpisodeChapters({ zoneId, track }: { zoneId: string; track: Track }) {
  const { seek } = useTransport();
  const pos = usePosition();
  const { data: ep } = useAsync((s) => api.podcastPlaying(zoneId, s), [zoneId, track.url]);
  if (!ep?.has_chapters) return null;
  return (
    <section>
      <h2 className="h-section">Kapitel</h2>
      <Chapters ep={ep} pos={pos} onPick={seek} />
    </section>
  );
}

/** Reviews and key credits of the playing album (library or stream). */
function AlbumEditorial({ track, artist }: { track: Track; artist: string }) {
  const key = track.album_id != null ? `lms:${track.album_id}` : `name:${artist}|${track.album ?? ""}`;
  const fetcher = useCallback(
    (signal: AbortSignal): Promise<AlbumView | null> =>
      track.album_id != null
        ? api.albumByLms(track.album_id, signal)
        : track.album && artist
          ? api.albumByName(artist, track.album, signal)
          : Promise.resolve(null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  );
  const { data: album, loading, reload } = useAsync(fetcher, [key]);
  useEditorialPolling(album?.sources, reload);

  if (loading && !album) return <div style={{ marginTop: 48 }}><Skeleton h={160} /></div>;
  if (!album) return null;
  const hasAnything = !!album.reviews.length || !!album.credits.length || !!album.studios.length;
  const pending = Object.values(album.sources).some((s) => s.status === "pending");
  const albumLink = href(`/album/${album.id}`);

  return (
    <div style={{ marginTop: 24 }}>
      <Reviews album={album} />
      {album.credits.length > 0 && (
        <section>
          <h2 className="h-section">Mitwirkende <a className="count" href={albumLink}>Alle ansehen</a></h2>
          <Credits credits={album.credits} limitRoles={["producer", "engineer", "mix", "mastering", "composer", "arranger"]} />
        </section>
      )}
      <Studios album={album} />
      {hasAnything ? <SourceLine sources={album.sources} /> : pending && (
        <p className="muted small" role="status">Rezensionen und Mitwirkende werden gesucht …</p>
      )}
    </div>
  );
}

function UpNext() {
  const { zoneId, status } = useZone();
  const play = usePlayer();
  const idx = status?.playlist_cur_index ?? 0;
  const { data } = useAsync(
    (signal) => (zoneId ? fetch(`/api/players/${encodeURIComponent(zoneId)}/status?queue=true`, { signal }).then((r) => r.json()) : Promise.resolve(null)),
    [zoneId, idx, status?.playlist_tracks],
  );
  const next = ((data?.playlist ?? []) as Track[]).filter((t) => (t.playlist_index ?? 0) > idx).slice(0, 5);
  if (!zoneId || !next.length) return null;
  return (
    <section>
      <h2 className="h-section">Als Nächstes <span className="count">{status!.playlist_tracks - idx - 1} Titel</span></h2>
      <ul className="list">
        {next.map((t) => (
          <li key={`${t.playlist_index}-${t.id}`}>
            <Row onActivate={() => play((zone) => api.queueJump(zone, t.playlist_index ?? 0), `Spielt: ${t.title}`)}>
              <span className="thumb"><Cover src={trackCover(t, 120)} alt="" /></span>
              <span className="main"><div className="ti">{t.title}</div><div className="su"><ArtistLinks name={t.artist} lmsIds={t.artist_id} /></div></span>
              <span className="r">{duration(t.duration)}</span>
            </Row>
          </li>
        ))}
      </ul>
    </section>
  );
}
