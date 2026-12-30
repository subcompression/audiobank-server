import { notify } from "../components/notify";
import { HeroLoading, ListLoading, Problem } from "../components/States";
import { useEffect, useState } from "react";
import { api, coverUrl, imageUrl } from "../api";
import { ArtistLinks, Row, artistHref } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { ArtistImg } from "../components/ArtistImg";
import { Bookmark, NavPlaylist, NextUp, Play, Plus } from "../components/icons";
import { AddToPlaylistButton, PLAYLISTS_CHANGED, usePlaylistPicker } from "../components/PlaylistPicker";
import { TitleHeart, libraryTitle, streamedTitle, useTitleHearts } from "../components/Hearts";
import { duration } from "../format";
import { href } from "../router";
import { useAsync, useZone } from "../state";
import type { MixArtist } from "../types";

function total(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} Min.`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} Std. ${m % 60} Min.` : `${h} Std.`;
}

/** The 2×2 collage of the mix's artists, also used for the tiles on the start page. */
export function MixCollage({ artists, number, big = false }: { artists: MixArtist[]; number: number | null; big?: boolean }) {
  const faces = artists.filter((a) => a.mbid).slice(0, 4);
  return (
    <div className={`cover mix-cover${big ? " mix-cover-big" : ""}`}>
      {faces.map((a) => <ArtistImg key={a.id} name={a.name} src={`/api/covers/artist/${a.mbid}`} also={`/api/artists/${a.id}/image`} fallback={<span />} />)}
      {number != null && <span className="mix-label">Tagesmix {number}</span>}
    </div>
  );
}

/** Save a TIDAL playlist under "Meine Playlists" in TIDAL (or take it out again). */
function SavePlaylistButton({ url, say }: { url: string; say: (t: string) => void }) {
  const [saved, setSaved] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    api.tidalPlaylistFavorite(url, ctl.signal).then((r) => setSaved(r.favorite), () => setSaved(null));
    return () => ctl.abort();
  }, [url]);
  if (saved === null) return null; // TIDAL does not say: offer nothing rather than guess
  const toggle = async () => {
    setBusy(true);
    try {
      await api.setTidalPlaylistFavorite(url, !saved);
      setSaved(!saved);
      window.dispatchEvent(new Event(PLAYLISTS_CHANGED));
      say(saved ? "Aus deinen TIDAL-Playlists entfernt" : "In deinen TIDAL-Playlists gespeichert");
    } catch (e) {
      say((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <button type="button" className={saved ? "btn on" : "btn"} disabled={busy} onClick={toggle} aria-pressed={saved}>
      <Bookmark filled={saved} /> {saved ? "Gespeichert" : "Speichern"}
    </button>
  );
}

/** A personal mix of your streaming service (TIDAL: My Mix 1, My Daily Discovery …). */
export function StreamMixView(p: { itemId: string; url: string; title: string; subtitle: string; image: string | null; kind?: string }) {
  const { zoneId } = useZone();
  const pickPlaylist = usePlaylistPicker();
  const { data, error, loading, reload } = useAsync((s) => api.tidalBrowse(p.itemId, s), [p.itemId], `tmix-${p.url}`);
  const say = notify;
  const act = async (cmd: "play" | "add" | "insert", target: { url?: string | null; item_id?: string } = { url: p.url }) => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      await api.playTidal(zoneId, cmd, target);
      say(cmd === "play" ? "Wird abgespielt" : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
    } catch (e) {
      say((e as Error).message);
    }
  };
  const tracks = (data?.items ?? []).filter((i) => i.type === "audio");
  const hearts = useTitleHearts(tracks.map((t) => streamedTitle(t)));
  const names = p.subtitle.split(",").map((s) => s.trim()).filter(Boolean);

  return (
    <div className="page">
      <div className="hero">
        <Cover src={imageUrl(p.image, 800)} alt={p.title} />
        <div>
          <div className="kicker">{p.kind === "playlist" ? "Playlist" : "Mix"} · TIDAL</div>
          <h1 className="h-display">{p.title}</h1>
          {names.length > 0 && (
            <div className="byline">
              Mit{" "}
              {names.slice(0, 3).map((n, i) => (
                <span key={n}>{i > 0 && ", "}<a href={artistHref({ name: n })}>{n}</a></span>
              ))}
              {names.length > 3 && " und weiteren"}
            </div>
          )}
          {tracks.length > 0 && <div className="meta" style={{ marginTop: 10 }}><span>{tracks.length} Titel</span></div>}
          <div className="btn-row">
            <button className="btn primary" onClick={() => act("play")}><Play /> {p.kind === "playlist" ? "Playlist abspielen" : "Mix abspielen"}</button>
            <button className="btn" onClick={() => act("insert")}><NextUp /> Als Nächstes spielen</button>
            <button className="btn" onClick={() => act("add")}><Plus /> In die Warteschlange</button>
          </div>
          <div className="btn-row offline-row">
            {/^tidal:\/\/playlist:/.test(p.url) && <SavePlaylistButton url={p.url} say={say} />}
            {tracks.length > 0 && (
              <button type="button" className="btn" onClick={() => pickPlaylist([{ tidal_item_id: p.itemId }], p.title)}>
                <NavPlaylist /> Zur Playlist
              </button>
            )}
          </div>
        </div>
      </div>

      <section>
        <h2 className="h-section">Titel</h2>
        {error && !data && <Problem error={error} retry={reload} />}
        {loading && !data && <ListLoading />}
        <ul className="list">
          {tracks.map((t, i) => (
            <li key={t.item_id}>
              <Row onActivate={() => act("play", { url: t.url, item_id: t.item_id })}>
                <span className="thumb"><Cover src={imageUrl(t.image, 100)} alt="" /></span>
                <span className="main">
                  <div className="ti">{t.title}</div>
                  {t.subtitle && <div className="su"><ArtistLinks name={t.subtitle} /></div>}
                </span>
                <span className="r" />
                <TitleHeart hearts={hearts} i={i} />
                {t.url && /^tidal:\/\/\d+\.\w+$/.test(t.url) && (
                  <AddToPlaylistButton label={t.title} item={{ url: t.url, title: t.title, artist: t.subtitle, image: t.image }} />
                )}
              </Row>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export function MixView({ seedId }: { seedId: number }) {
  const { zoneId, status } = useZone();
  const { data: mix, error, loading, reload } = useAsync((s) => api.mix(seedId, s), [seedId], `mix-${seedId}`);
  const hearts = useTitleHearts((mix?.tracks ?? []).map(libraryTitle));

  if (loading && !mix) return <HeroLoading />;
  if (!mix) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const say = notify;
  const act = async (cmd: "load" | "add" | "insert", index = 0) => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      await api.playMix(zoneId, mix.seed.id, cmd, index);
      say(cmd === "load" ? "Wird abgespielt" : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
    } catch (e) {
      say((e as Error).message);
    }
  };
  const others = mix.artists.slice(1);
  const playingId = status?.current?.id;

  return (
    <div className="page">
      <div className="hero">
        <MixCollage artists={mix.artists} number={null} big />
        <div>
          <div className="kicker">{mix.number != null ? `Tagesmix ${mix.number}` : "Mix"} · heute</div>
          <h1 className="h-display">{mix.seed.name} Mix</h1>
          {others.length > 0 && (
            <div className="byline">
              Mit{" "}
              {others.slice(0, 3).map((a, i) => (
                <span key={a.id}>{i > 0 && ", "}<a href={href(`/artist/${a.id}`)}>{a.name}</a></span>
              ))}
              {others.length > 3 && " und weiteren"}
            </div>
          )}
          <div className="meta" style={{ marginTop: 10 }}>
            <span>{mix.tracks.length} Titel</span>
            {mix.duration > 0 && <span>{total(mix.duration)}</span>}
            <span>aus deiner Bibliothek</span>
          </div>
          {mix.tracks.length > 0 && (
            <div className="btn-row">
              <button className="btn primary" onClick={() => act("load")}><Play /> Mix abspielen</button>
              <button className="btn" onClick={() => act("insert")}><NextUp /> Als Nächstes spielen</button>
              <button className="btn" onClick={() => act("add")}><Plus /> In die Warteschlange</button>
            </div>
          )}
        </div>
      </div>

      <section>
        <h2 className="h-section">Titel</h2>
        {mix.tracks.length === 0 && <p className="muted">Für diesen Mix sind keine Titel in deiner Bibliothek.</p>}
        <ul className="list">
          {mix.tracks.map((t, i) => (
            <li key={String(t.id)}>
              <Row className={t.id === playingId ? "current" : ""} onActivate={() => act("load", i)}>
                <span className="thumb"><Cover src={coverUrl(t.coverid ?? t.artwork_track_id, 100)} alt="" /></span>
                <span className="main">
                  <div className="ti">{t.title}</div>
                  <div className="su">
                    <ArtistLinks name={t.artist} lmsIds={t.artist_id} />
                    {t.album && <> · {t.album_id != null ? <a href={href(`/album/lms/${t.album_id}`)}>{t.album}</a> : t.album}</>}
                  </div>
                </span>
                <span className="r">{duration(t.duration)}</span>
                <TitleHeart hearts={hearts} i={i} />
                {typeof t.id === "number" && <AddToPlaylistButton item={{ lms_track_id: t.id }} label={t.title ?? ""} />}
              </Row>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
