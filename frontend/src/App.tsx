import { useEffect, useRef, useState, type FormEvent } from "react";
import { Search } from "./components/icons";
import { reconnect } from "./components/notify";
import { PlayerBar } from "./components/PlayerBar";
import { ActionMenuProvider } from "./components/ActionMenu";
import { PlaylistPickerProvider } from "./components/PlaylistPicker";
import { FavoritesView } from "./views/Favorites";
import { PlaylistView, PlaylistsView } from "./views/Playlists";
import { NavMenu } from "./components/NavMenu";
import { OfflinePlayerBar, PhonePlayerBar } from "./components/OfflinePlayerBar";
import { useOfflinePlayer } from "./offline/player";
import { usePhonePlayer } from "./phoneEpisodes";
import { OfflineView, PhonePlayerView, type Kept } from "./views/Offline";
import { PhoneSession } from "./components/PhoneSession";
import { ZoneSheet } from "./components/ZoneSheet";
import { closeOnTapOutside, href, useRoute, type Route } from "./router";
import { useZone } from "./state";
import { AlbumById, AlbumByLms, AlbumByName, TidalAlbum } from "./views/Album";
import { ArtistById, ArtistByLms, ArtistByName } from "./views/Artist";
import { GenreView } from "./views/Genre";
import { ActivityView, DiscoverView, HomeView, LaterView } from "./views/Home";
import { LabelView } from "./views/Label";
import { MixView, StreamMixView } from "./views/Mix";
import { ArtistsView } from "./views/Artists";
import { SettingsView } from "./views/Settings";
import { TidalBrowseView, TidalView } from "./views/Tidal";
import { LibraryView } from "./views/Library";
import { NowPlaying } from "./views/NowPlaying";
import { AudiobooksView, AudiobookView } from "./views/Audiobooks";
import { PodcastById, PodcastPreview, PodcastsView } from "./views/Podcasts";
import { RadioView } from "./views/Radio";
import { SearchView, Suggestions } from "./views/Search";
import { Wordmark } from "./components/Wordmark";
import { ServiceAlbum } from "./views/Service";


/** Opened by the magnifier: suggestions while typing (a tap opens the page), Enter shows all results;
 *  Escape or an empty field closes it again. */
function TopbarSearch({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState("");
  const [suggestFor, setSuggestFor] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setSuggestFor(text.trim()), 100);
    return () => clearTimeout(t);
  }, [text]);
  const form = useRef<HTMLFormElement>(null);
  // a tap or click anywhere beside the search box closes it with its suggestions
  useEffect(() => closeOnTapOutside(() => form.current, onClose), [onClose]);
  const go = (e: FormEvent) => {
    e.preventDefault();
    const q = text.trim();
    if (!q) return onClose();
    window.location.hash = href("/search", { q });
    onClose();
  };
  return (
    <form ref={form} className="topbar-form search-box" role="search" onSubmit={go}>
      <input type="search" placeholder="Suchen …" value={text} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => e.key === "Escape" && onClose()} autoFocus autoComplete="off"
        aria-label="Künstler, Album oder Titel suchen" enterKeyHint="search" />
      <button type="submit" className="topbar-search" aria-label="Suchen" title="Suchen"><Search /></button>
      {suggestFor && <Suggestions query={suggestFor} onPick={onClose} />}
    </form>
  );
}

export function App() {
  const route = useRoute();
  const [zonesOpen, setZonesOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  useEffect(() => setSearchOpen(false), [route.name]);
  const { connected, away } = useZone();
  const albumPlaying = !!useOfflinePlayer().album;
  const phonePlaying = !!usePhonePlayer();
  const offlinePlaying = albumPlaying || phonePlaying;
  const local = away ? withoutServer(route, phonePlaying) : null;

  return (
    <PlaylistPickerProvider>
    <ActionMenuProvider>
    <div className={`app${route.name === "now" && !local ? " now" : ""}${offlinePlaying ? " offline-on" : local ? " no-bar" : ""}`}>
      <header className="topbar">
        <NavMenu route={route.name} />
        <a href="#/home" className="brand" aria-label="audiobank – Start"><Wordmark /></a>
        {searchOpen && route.name !== "search" ? (
          <TopbarSearch onClose={() => setSearchOpen(false)} />
        ) : (
          <>
            <div className="spacer" />
            {route.name !== "search" && !away && (
              <button type="button" className="topbar-search" aria-label="Suche öffnen" title="Suchen"
                onClick={() => setSearchOpen(true)}><Search /></button>
            )}
          </>
        )}
      </header>
      {!connected && (
        <div className={local ? "offline calm" : "offline"}>
          {local ? "Ohne Verbindung" : "Audiobank ist nicht erreichbar."}{" "}
          <button type="button" className="link-btn" onClick={reconnect}>{local ? "Neu verbinden" : "Erneut versuchen"}</button>
        </div>
      )}
      <PhoneSession />

      <main key={JSON.stringify(route)}>{local ?? view(route, () => setZonesOpen(true))}</main>

      {albumPlaying && <OfflinePlayerBar />}
      {phonePlaying && <PhonePlayerBar />}
      {!local && (!offlinePlaying || route.name === "now") && <PlayerBar full={route.name === "now"} onOpenZones={() => setZonesOpen(true)} />}
      {zonesOpen && <ZoneSheet onClose={() => setZonesOpen(false)} />}
    </div>
    </ActionMenuProvider>
    </PlaylistPickerProvider>
  );
}

/** Pages that go on without a server, with what is kept on this device. */
const KEPT: Partial<Record<Route["name"], Kept>> = {
  home: "all", offline: "all", library: "albums", "album-lms": "albums", audiobooks: "books", audiobook: "books", podcasts: "episodes", podcast: "episodes",
};
function withoutServer(route: Route, phonePlaying: boolean) {
  if (route.name === "now") return phonePlaying ? <PhonePlayerView /> : <OfflineView only="all" />;
  if (route.name === "phone") return <PhonePlayerView />;
  const only = KEPT[route.name];
  return only ? <OfflineView only={only} /> : null;
}

function view(route: Route, openZones: () => void) {
  switch (route.name) {
    case "now":
      return <NowPlaying onOpenZones={openZones} />;
    case "home":
      return <HomeView />;
    case "library":
      return <LibraryView />;
    case "discover":
      return <DiscoverView />;
    case "mix":
      return <MixView key={route.seedId} seedId={route.seedId} />;
    case "stream-mix":
      return <StreamMixView key={route.url} itemId={route.itemId} url={route.url} title={route.title}
        subtitle={route.subtitle} image={route.image} kind={route.kind} />;
    case "activity":
      return <ActivityView tab={route.tab} />;
    case "later":
      return <LaterView />;
    case "favorites":
      return <FavoritesView />;
    case "settings":
      return <SettingsView />;
    case "artists":
      return <ArtistsView />;
    case "playlists":
      return <PlaylistsView />;
    case "playlist":
      return <PlaylistView key={route.id} id={route.id} />;
    case "tidal":
      return <TidalView key={route.tab} tab={route.tab} />;
    case "tidal-browse":
      return <TidalBrowseView key={route.itemId} itemId={route.itemId} title={route.title} />;
    case "search":
      return <SearchView key={route.q} q={route.q} />;
    case "album-lms":
      return <AlbumByLms key={route.id} id={route.id} />;
    case "album":
      return <AlbumById key={route.id} id={route.id} />;
    case "album-name":
      return <AlbumByName key={`${route.artist}|${route.title}`} artist={route.artist} title={route.title} />;
    case "tidal-album":
      return <TidalAlbum key={route.itemId} {...route} />;
    case "service-album":
      return <ServiceAlbum key={route.node} {...route} />;
    case "artist":
      return <ArtistById key={route.id} id={route.id} />;
    case "artist-lms":
      return <ArtistByLms key={route.id} id={route.id} />;
    case "artist-name":
      return <ArtistByName key={`${route.artistName}|${route.mbid ?? ""}`} name={route.artistName} mbid={route.mbid} />;
    case "radio":
      return <RadioView key={`${route.source}|${route.node}`} source={route.source} node={route.node} title={route.title} q={route.q} />;
    case "phone":
      return <PhonePlayerView />;
    case "offline":
      return <OfflineView />;
    case "audiobooks":
      return <AudiobooksView />;
    case "audiobook":
      return <AudiobookView key={route.id} id={route.id} />;
    case "podcasts":
      return <PodcastsView />;
    case "podcast":
      return <PodcastById key={route.id} id={route.id} />;
    case "podcast-preview":
      return <PodcastPreview key={route.url} url={route.url} image={route.image} />;
    case "label":
      return <LabelView key={route.label} name={route.label} />;
    case "genre":
      return <GenreView key={route.tag} tag={route.tag} />;
    default:
      return <div className="page"><div className="h-display">Nicht gefunden</div><a className="btn" href="#/">Zurück</a></div>;
  }
}
