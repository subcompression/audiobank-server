import { attempt, notify } from "../components/notify";
import { GridLoading, HeroLoading, Problem } from "../components/States";
import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { Img } from "../components/Img";
import { NavPlaylist, NextUp, Play, Plus } from "../components/icons";
import { PLAYLISTS_CHANGED, itemCover } from "../components/PlaylistPicker";
import { duration } from "../format";
import { href } from "../router";
import { useAsync, useZone } from "../state";
import type { OwnPlaylist } from "../types";

function total(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} Min.`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} Std. ${m % 60} Min.` : `${h} Std.`;
}

/** Reload when a playlist changed anywhere (picker, another page). */
function useReloadOnChange(reload: () => void) {
  useEffect(() => {
    window.addEventListener(PLAYLISTS_CHANGED, reload);
    return () => window.removeEventListener(PLAYLISTS_CHANGED, reload);
  }, [reload]);
}

/** Up to four covers as a 2×2 collage, one cover alone, or the playlist symbol. */
export function PlaylistCollage({ images, big = false }: { images: string[]; big?: boolean }) {
  const size = big ? 400 : 200;
  const urls = images.map((i) => itemCover(i, size)).filter((u): u is string => !!u);
  if (urls.length === 0) return <div className={`cover playlist-cover empty${big ? " big" : ""}`}><NavPlaylist /></div>;
  if (urls.length < 4) return <div className={`cover playlist-cover${big ? " big" : ""}`}><Img src={urls[0]} fallback={<NavPlaylist />} /></div>;
  return (
    <div className={`cover playlist-cover grid4${big ? " big" : ""}`}>
      {urls.slice(0, 4).map((u) => <Img key={u} src={u} fallback={<span />} />)}
    </div>
  );
}

/** All playlists of the user's own, newest change first, and a field to start a new one. */
export function PlaylistsView() {
  const { data, error, loading, reload } = useAsync((s) => api.playlists(s), [], "own-playlists");
  useReloadOnChange(reload);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      const r = await api.createPlaylist(name.trim());
      window.dispatchEvent(new Event(PLAYLISTS_CHANGED));
      window.location.hash = `#/playlist/${r.id}`;
    } catch (err) {
      setMsg((err as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <h1 className="h-display">Meine Playlists {data && <span className="count">{data.length}</span>}</h1>
      <form className="picker-new playlists-new" onSubmit={create}>
        <input type="text" placeholder="Name der neuen Playlist …" value={name} maxLength={200}
          onChange={(e) => setName(e.target.value)} aria-label="Name der neuen Playlist" enterKeyHint="done" />
        <button type="submit" className="btn primary" disabled={busy || !name.trim()}><Plus /> Neue Playlist</button>
      </form>
      {msg && <p className="small muted">{msg}</p>}
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading n={6} />}
      {data?.length === 0 && (
        <p className="muted" style={{ marginTop: 20 }}>
          Noch keine Playlists. Lege oben eine an, oder tippe bei einem Titel auf „+“.
        </p>
      )}
      <div className="grid" style={{ marginTop: 24 }}>
        {data?.map((p: OwnPlaylist) => (
          <a key={p.id} className="card" href={href(`/playlist/${p.id}`)}>
            <PlaylistCollage images={p.images} />
            <div className="ti">{p.name}</div>
            <div className="su small muted">{p.count} Titel{p.duration > 0 && ` · ${total(p.duration)}`}</div>
          </a>
        ))}
      </div>
    </div>
  );
}

/** One playlist: play it, rename or delete it, reorder or take out titles. */
export function PlaylistView({ id }: { id: number }) {
  const { zoneId, status } = useZone();
  const { data: p, error, loading, reload } = useAsync((s) => api.playlist(id, s), [id], `own-playlist-${id}`);
  useReloadOnChange(reload);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [editing, setEditing] = useState(false);

  if (loading && !p) return <HeroLoading />;
  if (!p) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;

  const say = notify;
  const act = async (cmd: "load" | "insert" | "add", start = 0) => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      await api.playPlaylist(p.id, zoneId, cmd, start);
      say(cmd === "load" ? "Wird abgespielt" : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
    } catch (e) {
      say((e as Error).message);
    }
  };
  const changed = () => {
    window.dispatchEvent(new Event(PLAYLISTS_CHANGED));
  };
  const rename = async (e: FormEvent) => {
    e.preventDefault();
    if (!renaming?.trim()) return;
    try {
      await api.renamePlaylist(p.id, renaming.trim());
      setRenaming(null);
      changed();
    } catch (err) {
      say((err as Error).message);
    }
  };
  const remove = async () => {
    if (!(await attempt(() => api.deletePlaylist(p.id)))) return;
    changed();
    window.location.hash = "#/playlists";
  };
  const removeItem = async (itemId: number) => {
    if (await attempt(() => api.removeFromPlaylist(p.id, itemId))) changed();
  };
  const move = async (itemId: number, to: number) => {
    if (await attempt(() => api.movePlaylistItem(p.id, itemId, to))) changed();
  };
  const playing = status?.current?.title;

  return (
    <div className="page">
      <div className="hero">
        <PlaylistCollage images={p.images} big />
        <div>
          <div className="kicker">Playlist</div>
          {renaming === null ? (
            <h1 className="h-display">{p.name}</h1>
          ) : (
            <form className="picker-new" onSubmit={rename}>
              <input type="text" value={renaming} maxLength={200} autoFocus aria-label="Neuer Name"
                onChange={(e) => setRenaming(e.target.value)} />
              <button type="submit" className="btn primary" disabled={!renaming.trim()}>Speichern</button>
              <button type="button" className="btn" onClick={() => setRenaming(null)}>Abbrechen</button>
            </form>
          )}
          <div className="meta" style={{ marginTop: 10 }}>
            <span>{p.count} Titel</span>
            {p.duration > 0 && <span>{total(p.duration)}</span>}
          </div>
          {p.count > 0 && (
            <div className="btn-row">
              <button className="btn primary" onClick={() => act("load")}><Play /> Playlist abspielen</button>
              <button className="btn" onClick={() => act("insert")}><NextUp /> Als Nächstes spielen</button>
              <button className="btn" onClick={() => act("add")}><Plus /> In die Warteschlange</button>
            </div>
          )}
          <div className="btn-row offline-row">
            {renaming === null && <button type="button" className="btn" onClick={() => setRenaming(p.name)}>Umbenennen</button>}
            {p.count > 0 && (
              <button type="button" className={editing ? "btn on" : "btn"} aria-pressed={editing} onClick={() => setEditing(!editing)}>
                {editing ? "Fertig" : "Bearbeiten"}
              </button>
            )}
            {confirmDelete ? (
              <>
                <button type="button" className="btn danger" onClick={remove}>Playlist löschen</button>
                <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>Abbrechen</button>
              </>
            ) : (
              <button type="button" className="btn ghost" onClick={() => setConfirmDelete(true)}>Löschen</button>
            )}
          </div>
          {confirmDelete && <p className="small muted">„{p.name}“ wird gelöscht. Die Musik selbst bleibt erhalten.</p>}
        </div>
      </div>

      <section>
        <h2 className="h-section">Titel</h2>
        {p.count === 0 && (
          <p className="muted">
            Noch leer. Tippe bei einem Titel auf „+“, um ihn hinzuzufügen.
          </p>
        )}
        <ul className="list">
          {p.items.map((t, i) => (
            <li key={t.id}>
              <Row className={!editing && playing && playing === t.title ? "current" : ""} onActivate={() => !editing && act("load", i)}>
                <span className="thumb"><Cover src={itemCover(t.image, 100)} alt="" /></span>
                <span className="main">
                  <div className="ti">{t.title}</div>
                  <div className="su">
                    {[t.artist, t.album, t.streamed && "TIDAL"].filter(Boolean).join(" · ")}
                  </div>
                </span>
                {editing ? (
                  <span className="row-edit" onClick={(e) => e.stopPropagation()}>
                    <button type="button" className="icon-btn" aria-label="Nach oben" disabled={i === 0} onClick={() => move(t.id, i - 1)}>↑</button>
                    <button type="button" className="icon-btn" aria-label="Nach unten" disabled={i === p.items.length - 1}
                      onClick={() => move(t.id, i + 1)}>↓</button>
                    <button type="button" className="icon-btn" aria-label={`${t.title} aus der Playlist nehmen`} onClick={() => removeItem(t.id)}>×</button>
                  </span>
                ) : (
                  <span className="r">{duration(t.duration ?? undefined)}</span>
                )}
              </Row>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
