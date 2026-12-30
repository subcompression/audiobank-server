import { useEffect, useState, type ComponentType } from "react";
import { api } from "../api";
import { href, type Route } from "../router";
import { useAsync, useZone } from "../state";
import {
  Bookmark, Close, Gear, Heart, Menu, NavAlbum, NavArtist, NavBook, NavDiscover, NavHome, NavNow, NavOffline, NavPlaylist, NavPodcast, NavRadio,
  NavStream, Plus, Search,
} from "./icons";
import { PLAYLISTS_CHANGED } from "./PlaylistPicker";
import { LightToggle } from "./LightToggle";

type Item = { href: string; label: string; icon: ComponentType<{ className?: string }>; active: (r: Route["name"]) => boolean };

/** Listening: what to play next. The streaming service's own page joins once it is set up in Lyrion. */
function mainItems(stream: boolean): Item[] {
  return [
    { href: "#/home", label: "Start", icon: NavHome, active: (r) => r === "home" },
    { href: "#/", label: "Jetzt läuft", icon: NavNow, active: (r) => r === "now" },
    { href: "#/discover", label: "Entdecken", icon: NavDiscover, active: (r) => r === "discover" },
    ...(stream ? [{ href: "#/tidal", label: "TIDAL", icon: NavStream, active: (r: Route["name"]) => r === "tidal" || r === "tidal-browse" }] : []),
    { href: "#/radio", label: "Radio", icon: NavRadio, active: (r) => r === "radio" },
    { href: "#/podcasts", label: "Podcasts", icon: NavPodcast, active: (r) => r === "podcasts" || r === "podcast" || r === "podcast-preview" },
    { href: "#/later", label: "Später hören", icon: Bookmark, active: (r) => r === "later" },
  ];
}

const LIBRARY: Item[] = [
  { href: "#/favorites", label: "Lieblinge", icon: Heart, active: (r) => r === "favorites" },
  { href: "#/library", label: "Alben", icon: NavAlbum, active: (r) => r === "library" || r === "label" },
  { href: "#/artists", label: "Künstler", icon: NavArtist,
    active: (r) => r === "artists" || r === "artist" || r === "artist-lms" || r === "artist-name" },
  { href: "#/audiobooks", label: "Hörbücher", icon: NavBook, active: (r) => r === "audiobooks" || r === "audiobook" },
  { href: "#/offline", label: "Auf diesem Gerät", icon: NavOffline, active: (r) => r === "offline" },
];

/** Without a server: the pages that show what is kept on this device. */
const AWAY: Item[] = [
  { href: "#/home", label: "Start", icon: NavHome, active: (r) => r === "home" || r === "offline" },
  { href: "#/library", label: "Alben", icon: NavAlbum, active: (r) => r === "library" },
  { href: "#/audiobooks", label: "Hörbücher", icon: NavBook, active: (r) => r === "audiobooks" || r === "audiobook" },
  { href: "#/podcasts", label: "Podcasts", icon: NavPodcast, active: (r) => r === "podcasts" || r === "podcast" },
];

function NavLink({ i, route, close }: { i: Item; route: Route["name"]; close: () => void }) {
  const on = i.active(route);
  const Icon = i.icon;
  return (
    <a href={i.href} className={on ? "nav-item active" : "nav-item"} aria-current={on ? "page" : undefined} onClick={close}>
      <Icon className="nav-icon" />
      <span>{i.label}</span>
    </a>
  );
}

/** Playlists of the user's own, kept by audiobank. */
function OwnPlaylists({ route, close }: { route: Route["name"]; close: () => void }) {
  const { data, reload } = useAsync((s) => api.playlists(s), [], "own-playlists");
  useEffect(() => {
    window.addEventListener(PLAYLISTS_CHANGED, reload);
    return () => window.removeEventListener(PLAYLISTS_CHANGED, reload);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <>
      <div className="nav-head">
        <a href="#/playlists" onClick={close}>Meine Playlists ›</a>
      </div>
      {data?.slice(0, 8).map((p) => (
        <a key={p.id} className="nav-item nav-playlist" onClick={close} href={href(`/playlist/${p.id}`)}>
          <NavPlaylist className="nav-icon" />
          <span>{p.name}</span>
        </a>
      ))}
      {data?.length === 0 && (
        <a href="#/playlists" className={route === "playlists" ? "nav-item active" : "nav-item"} onClick={close}>
          <Plus className="nav-icon" /><span>Neue Playlist</span>
        </a>
      )}
    </>
  );
}

/** The user's own TIDAL playlists, read when the menu opens. */
function StreamPlaylists({ close }: { close: () => void }) {
  const { data } = useAsync((s) => api.tidalPage("collection", s), [], "tidal-page-collection");
  const mine = data?.sections.find((s) => s.layout === "cards" && s.items.some((i) => i.kind === "playlist"));
  if (!mine?.items.length) return null;
  return (
    <>
      <div className="nav-head">
        <a href={href("/tidal/browse", { item: mine.item_id, title: mine.title })} onClick={close}>TIDAL-Playlists ›</a>
      </div>
      {mine.items.slice(0, 8).map((p) => (
        <a key={p.item_id} className="nav-item nav-playlist" onClick={close}
          href={href("/mix/tidal", { item: p.item_id, url: p.url, title: p.title, artists: p.subtitle, image: p.image, kind: "playlist" })}>
          <NavPlaylist className="nav-icon" />
          <span>{p.title}</span>
        </a>
      ))}
    </>
  );
}

/** The burger at the top left: a panel with a row of shortcuts, what to listen to, the library and playlists. */
export function NavMenu({ route }: { route: Route["name"] }) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  const { away } = useZone();
  const { data: tidal } = useAsync((s) => api.tidalMixes(s), [away], "tidal-mixes");
  const stream = tidal?.status === "ok";

  // close on navigation and on Escape
  useEffect(() => setOpen(false), [route]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <>
      <button type="button" className="burger" aria-label={open ? "Menü schließen" : "Menü öffnen"}
        aria-expanded={open} aria-controls="nav-menu" onClick={() => setOpen((o) => !o)}>
        {open ? <Close /> : <Menu />}
      </button>
      {open && (
        <>
          <div className="nav-backdrop" onClick={close} />
          <nav id="nav-menu" className="nav-menu">
            <div className="nav-tools">
              {!away && <a href="#/search" className={route === "search" ? "nav-tool on" : "nav-tool"} onClick={close}
                aria-label="Suche" title="Suche"><Search /></a>}
              <a href="#/settings" className={route === "settings" ? "nav-tool on" : "nav-tool"} onClick={close}
                aria-label="Einstellungen" title="Einstellungen"><Gear /></a>
              <LightToggle />
            </div>
            {away ? AWAY.map((i) => <NavLink key={i.href} i={i} route={route} close={close} />) : <>
            {mainItems(stream).map((i) => <NavLink key={i.href} i={i} route={route} close={close} />)}
            <div className="nav-head">Bibliothek</div>
            {LIBRARY.map((i) => <NavLink key={i.href} i={i} route={route} close={close} />)}
            <OwnPlaylists route={route} close={close} />
            {stream && <StreamPlaylists close={close} />}
            </>}
          </nav>
        </>
      )}
    </>
  );
}
