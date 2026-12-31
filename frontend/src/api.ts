import type { Favorites, RecentPlay,
  AlbumVersions,
  Audiobook,
  AudiobookDetail,
  AlbumView,
  ArtistView,
  BandcampNews,
  HomeView,
  ConcertItem,
  ConcertsView,
  ConcertSearch,
  SavedConcert,
  LabelCatalog,
  AlbumRef,
  GenreView,
  GenreDiscovery,
  LaterItem,
  PodcastChapter,
  PodcastEpisode,
  PodcastOverview,
  PodcastRecs,
  PodcastPage,
  PodcastSearchResult,
  RadioPage,
  RadioSource,
  ServiceSearch,
  LmsAlbum,
  MyStats,
  PlayerStatus,
  TidalDiscography,
  TidalItem,
  Track,
  UnifiedSearch,
  ZoneOverview,
  ZoneSettings,
  ZoneConfig,
  LyrionInfo,
  ListenBrainzView,
  LibraryCleanup,
  LibraryProblems,
  LibraryArtist,
  OwnPlaylist,
  OwnPlaylistDetail,
  PlaylistItemIn,
  MixDetail,
  GenreForYou,
  TidalSection,
  Mixes,
} from "./types";

export class ApiError extends Error {
  /** `status` 0: the server could not be reached at all */
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** What went wrong, in plain words. The server's own German sentences stay; everything technical
 *  (English, addresses, exception names) is replaced. */
function plainMessage(status: number, detail: string): string {
  if (status === 404 && /found|no (cover|image)|LMS|^Not/i.test(detail)) return "Das ist nicht mehr vorhanden.";
  const service = /^(ListenBrainz|MusicBrainz|TIDAL)/.exec(detail)?.[1];
  if (status >= 500) return service ? `${service} antwortet gerade nicht.` : "Der Musikserver antwortet gerade nicht.";
  const technical = status === 422 || !/[a-zäöüß]{3}/i.test(detail) || /LMS|https?:|Error|Exception|[{}[\]]|\b(is|must|not|the|invalid|failed)\b/.test(detail);
  return technical ? "Das hat nicht geklappt." : detail;
}

async function send(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init);
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "Audiobank ist gerade nicht erreichbar.");
  }
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await send(path, {
    method,
    signal,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const data = await res.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, plainMessage(res.status, detail));
  }
  return (await res.json()) as T;
}

const get = <T>(path: string, signal?: AbortSignal) => request<T>("GET", path, undefined, signal);
/** Starting music can take a moment (streams above all): say so when the answer is not there at once. */
const SLOW = /\/(queue|tidal|mix|radio|podcast|playlist|play|album|favorites)[^/]*(\/|$)/;
const say = (text: string) => window.dispatchEvent(new CustomEvent("audiobank:notify", { detail: text }));
const post = async <T = { ok: boolean }>(path: string, body?: unknown): Promise<T> => {
  let told = false;
  const t = path.endsWith("/play") || (path.startsWith("/api/players/") && SLOW.test(path))
    ? window.setTimeout(() => { told = true; say("Einen Moment …"); }, 150) : undefined;
  try {
    return await request<T>("POST", path, body ?? {});
  } finally {
    window.clearTimeout(t);
    if (told) say("");
  }
};
/** After a change of network a request may vanish without an error. For commands that may arrive twice. */
async function twice<T>(ask: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const within = async (ms: number) => {
    const ctrl = new AbortController();
    const t = window.setTimeout(() => ctrl.abort(), ms);
    try {
      return await ask(ctrl.signal);
    } catch (e) {
      throw ctrl.signal.aborted ? new ApiError(0, "Audiobank ist gerade nicht erreichbar.") : e;
    } finally {
      window.clearTimeout(t);
    }
  };
  try {
    return await within(3000);
  } catch (e) {
    if ((e as ApiError).status !== 0) throw e;
    return within(8000);
  }
}
const del = <T = { ok: boolean }>(path: string) => request<T>("DELETE", path);
const q = (params: Record<string, string | number | boolean | undefined | null>) =>
  new URLSearchParams(
    Object.entries(params)
      .filter(([, v]) => v !== undefined && v !== null && v !== "")
      .map(([k, v]) => [k, String(v)]),
  ).toString();
const pid = (id: string) => encodeURIComponent(id);

/** An album for a heart: one of the library by its Lyrion id, any other by name. */
export type HeartAlbum = { lms_album_id: number } | { artist: string; title: string };
/** A title for a heart: a library track by its id, a streamed one by its address. */
export type TitleRef = {
  artist: string; title: string; lms_track_id?: number; lms_album_id?: number; url?: string; album?: string | null; image?: string | null;
};

/** What this device has heard: seconds of the stream it has open (named by when it was asked for). */
export type Heard = { stream: number; played: number };

/** Hits per kind the search asks for (the server allows no more). */
export const SEARCH_LIMIT = 100;

export const api = {
  // zones
  zones: () => get<ZoneOverview>("/api/players"),
  status: (id: string) => get<PlayerStatus>(`/api/players/${pid(id)}/status?queue=true`),
  transport: (id: string, action: "play" | "pause" | "resume" | "toggle" | "stop" | "next" | "previous", heard?: Heard) =>
    action === "next" || action === "previous" || action === "toggle"
      ? post(`/api/players/${pid(id)}/transport`, { action })
      : twice((signal) => request<{ ok: boolean }>("POST", `/api/players/${pid(id)}/transport`, { action, ...heard }, signal)),
  seek: (id: string, seconds: number) => post(`/api/players/${pid(id)}/seek`, { seconds }),
  volume: (id: string, volume: number) => post<{ ok: boolean; volume: number }>(`/api/players/${pid(id)}/volume`, { volume }),
  groupVolume: (id: string, volume: number) => post<{ ok: boolean; volume: number }>(`/api/players/${pid(id)}/group/volume`, { volume }),
  groupPower: (id: string, on: boolean) => post(`/api/players/${pid(id)}/group/power`, { on }),
  mute: (id: string, muted?: boolean) => post(`/api/players/${pid(id)}/mute`, { muted: muted ?? null }),
  power: (id: string, on: boolean) => post(`/api/players/${pid(id)}/power`, { on }),
  audiobooks: (signal?: AbortSignal) => get<Audiobook[]>("/api/audiobooks", signal),
  audiobook: (id: string, signal?: AbortSignal) => get<AudiobookDetail>(`/api/audiobooks/${encodeURIComponent(id)}`, signal),
  audiobookOfAlbum: (lmsAlbumId: number, signal?: AbortSignal) => get<{ id: string | null }>(`/api/audiobooks/album/${lmsAlbumId}`, signal),
  markAudiobook: (lmsAlbumId: number, audiobook: boolean) =>
    request<{ id: string | null }>("PUT", `/api/audiobooks/album/${lmsAlbumId}`, { audiobook }),
  setAudiobookFinished: (id: string, finished: boolean) => post(`/api/audiobooks/${encodeURIComponent(id)}/state`, { finished }),
  /** Makes the book's file for the Android app; ask again until it is ready. */
  audiobookForPhone: (id: string) =>
    post<{ ready: false; done: number; total: number } | { ready: true; episode: Record<string, unknown> & { id: number } }>(
      `/api/audiobooks/${encodeURIComponent(id)}/phone`),
  playAudiobook: (zone: string, id: string, index?: number) =>
    post<{ ok: boolean; track_index: number; position_s: number }>(`/api/players/${pid(zone)}/audiobook`, { id, index: index ?? null }),
  playlists: (signal?: AbortSignal) => get<OwnPlaylist[]>("/api/playlists", signal),
  playlist: (id: number, signal?: AbortSignal) => get<OwnPlaylistDetail>(`/api/playlists/${id}`, signal),
  createPlaylist: (name: string, items: PlaylistItemIn[] = []) =>
    request<{ id: number; name: string; added: number }>("POST", "/api/playlists", { name, items }),
  renamePlaylist: (id: number, name: string) => request<{ id: number; name: string }>("PATCH", `/api/playlists/${id}`, { name }),
  deletePlaylist: (id: number) => request<{ ok: boolean }>("DELETE", `/api/playlists/${id}`),
  addToPlaylist: (id: number, items: PlaylistItemIn[]) =>
    post<{ ok: boolean; added: number; count: number }>(`/api/playlists/${id}/items`, { items }),
  removeFromPlaylist: (id: number, itemId: number) => request<{ ok: boolean }>("DELETE", `/api/playlists/${id}/items/${itemId}`),
  movePlaylistItem: (id: number, itemId: number, to: number) => post(`/api/playlists/${id}/items/move`, { item_id: itemId, to }),
  playPlaylist: (id: number, playerId: string, cmd: "load" | "insert" | "add", start = 0) =>
    post(`/api/playlists/${id}/play`, { player_id: playerId, cmd, start }),
  tidalPlaylistFavorite: (url: string, signal?: AbortSignal) =>
    get<{ status: string; favorite: boolean | null }>(`/api/tidal/playlist-favorite?${q({ url })}`, signal),
  setTidalPlaylistFavorite: (url: string, on: boolean) => post<{ ok: boolean; favorite: boolean }>("/api/tidal/playlist-favorite", { url, on }),
  libraryArtists: (signal?: AbortSignal) => get<LibraryArtist[]>("/api/library/artists", signal),
  lyrionInfo: (signal?: AbortSignal) => get<LyrionInfo>("/api/settings/lyrion", signal),
  saveLyrionPrefs: (prefs: Record<string, boolean>) => request<LyrionInfo>("PATCH", "/api/settings/lyrion", { prefs }),
  lyrionRescan: () => post<{ ok: boolean; started: boolean }>("/api/settings/lyrion/rescan"),
  checkCleanup: () => post<LibraryCleanup>("/api/settings/cleanup/check"),
  runCleanup: (artist_ids: number[]) => post<{ removed: number }>("/api/settings/cleanup", { artist_ids }),
  libraryProblems: () => get<LibraryProblems>("/api/settings/problems"),
  zoneConfig: (id: string, signal?: AbortSignal) => get<ZoneConfig>(`/api/players/${pid(id)}/config`, signal),
  saveZoneConfig: (id: string, changes: Partial<Pick<ZoneConfig, "name" | "icon" | "crossfade_s" | "replay_gain" | "remote_gain_db">>) =>
    request<ZoneConfig>("PATCH", `/api/players/${pid(id)}/config`, changes),
  saveVolumeSettings: (id: string, s: { volume_mode: "variable" | "fixed"; fixed_volume: number; max_volume: number | null }) =>
    request<ZoneSettings>("PUT", `/api/players/${pid(id)}/settings`, s),
  setHidden: (id: string, hidden: boolean) => request<ZoneSettings>("PUT", `/api/players/${pid(id)}/hidden`, { hidden }),
  joinZone: (zoneId: string, playerId: string) => post(`/api/players/${pid(zoneId)}/sync`, { player_id: playerId }),
  leaveGroup: (playerId: string) => del(`/api/players/${pid(playerId)}/sync`),
  queueLoad: (id: string, cmd: "load" | "add" | "insert", ids: { album_id?: number; track_id?: number; start?: number }) =>
    post(`/api/players/${pid(id)}/queue`, { cmd, ...ids }),
  queueJump: (id: string, index: number) => post(`/api/players/${pid(id)}/queue/jump`, { index }),
  playTidal: (id: string, cmd: "play" | "add" | "insert", target: { url?: string | null; item_id?: string }) =>
    post(`/api/players/${pid(id)}/tidal`, { cmd, ...(target.url ? { url: target.url } : { item_id: target.item_id }) }),
  playAlbumByName: (id: string, artist: string, title: string, cmd: "load" | "add" | "insert" = "load") =>
    post<{ ok: boolean; source: string }>(`/api/players/${pid(id)}/album`, { artist, title, cmd }),
  mixes: (signal?: AbortSignal) => get<Mixes>("/api/mixes", signal),
  mix: (seedId: number, signal?: AbortSignal) => get<MixDetail>(`/api/mixes/${seedId}`, signal),
  playMix: (id: string, seedId: number, cmd: "load" | "add" | "insert" = "load", index = 0) =>
    post<{ ok: boolean; tracks: number }>(`/api/players/${pid(id)}/mix`, { seed_id: seedId, cmd, index }),
  artistRadio: (id: string, name: string) => post<{ ok: boolean; url: string }>(`/api/players/${pid(id)}/artist-radio`, { name }),
  collectionRadio: (id: string, name: string) =>
    post<{ ok: boolean; tracks: number }>(`/api/players/${pid(id)}/collection-radio`, { name }),
  favorites: (signal?: AbortSignal) => get<Favorites>("/api/favorites", signal),
  albumHeart: (album: HeartAlbum, signal?: AbortSignal) => request<{ on: boolean }>("POST", "/api/favorites/album/check", album, signal),
  setAlbumHeart: (album: HeartAlbum & { href?: string; image?: string | null; tidal_item_id?: string }, on: boolean) =>
    request<{ on: boolean }>("PUT", "/api/favorites/album", { ...album, on }),
  titleHearts: (titles: Pick<TitleRef, "artist" | "title" | "lms_track_id" | "lms_album_id" | "url">[], signal?: AbortSignal) =>
    request<{ on: boolean[] }>("POST", "/api/favorites/titles/check", { titles }, signal),
  setTitleHeart: (title: TitleRef, on: boolean) => request<{ on: boolean }>("PUT", "/api/favorites/title", { ...title, on }),
  /** start: the titles in their order from this one; null: everything with a heart, shuffled */
  playFavorites: (id: string, start: number | null) =>
    post<{ ok: boolean; tracks: number }>(`/api/players/${pid(id)}/favorites`, { start }),
  autoplay: (id: string, signal?: AbortSignal) =>
    get<{ enabled: boolean; similar: boolean; provider: string | null }>(`/api/players/${pid(id)}/autoplay`, signal),
  setAutoplay: (id: string, enabled: boolean) =>
    request<{ enabled: boolean; similar: boolean; provider: string | null }>("PUT", `/api/players/${pid(id)}/autoplay`, { enabled }),

  // library / editorial
  albumByLms: (lmsId: number, signal?: AbortSignal) => get<AlbumView>(`/api/albums/lms/${lmsId}`, signal),
  albumById: (id: number, signal?: AbortSignal) => get<AlbumView>(`/api/albums/${id}`, signal),
  albumPeople: (id: number) => post<{ with_image: number[]; pending: number[] }>(`/api/albums/${id}/people`, {}),
  albumByName: (artist: string, title: string, signal?: AbortSignal) =>
    get<AlbumView>(`/api/albums/by-name?${q({ artist, title })}`, signal),
  albumTracks: (lmsId: number, signal?: AbortSignal) => get<Track[]>(`/api/lms/albums/${lmsId}/tracks`, signal),
  artistById: (id: number, signal?: AbortSignal) => get<ArtistView>(`/api/artists/${id}`, signal),
  artistByLms: (cid: number, signal?: AbortSignal) => get<ArtistView>(`/api/artists/lms/${cid}`, signal),
  artistByName: (name: string, mbid?: string | null, signal?: AbortSignal) =>
    get<ArtistView>(`/api/artists/by-name?${q({ name, mbid })}`, signal),
  home: (signal?: AbortSignal) => get<HomeView>("/api/home", signal),
  recentPlays: (limit: number, signal?: AbortSignal) => get<RecentPlay[]>(`/api/home/recent?limit=${limit}`, signal),
  concerts: (signal?: AbortSignal) => get<ConcertsView>("/api/home/concerts", signal),
  homeBandcamp: (signal?: AbortSignal) => get<BandcampNews>("/api/home/bandcamp", signal),
  homeGenres: (signal?: AbortSignal) => get<GenreForYou[]>("/api/home/genres", signal),
  tidalPage: (tab: string, signal?: AbortSignal) =>
    get<{ status: string; tab: string; sections: TidalSection[] }>(`/api/tidal/page/${encodeURIComponent(tab)}`, signal),
  tidalMixes: (signal?: AbortSignal) =>
    get<{ status: string; service?: string; items: TidalItem[] }>("/api/tidal/mixes", signal),
  savedConcerts: (signal?: AbortSignal) => get<{ items: SavedConcert[] }>("/api/concerts/saved", signal),
  saveConcert: (c: ConcertItem) => post<{ saved: boolean; id: string }>("/api/concerts/saved", c),
  unsaveConcert: (id: string) => del<{ saved: boolean }>(`/api/concerts/saved/${encodeURIComponent(id)}`),
  listenBrainz: (signal?: AbortSignal) => get<ListenBrainzView>("/api/listenbrainz", signal),
  connectListenBrainz: (token: string) => request<ListenBrainzView>("PUT", "/api/listenbrainz/token", { token }),
  disconnectListenBrainz: () => del<ListenBrainzView>("/api/listenbrainz/token"),
  switchListenBrainz: (enabled: boolean) => request<ListenBrainzView>("PUT", "/api/listenbrainz", { enabled }),
  switchListenBrainzPlayer: (id: string, enabled: boolean) =>
    request<ListenBrainzView>("PUT", "/api/listenbrainz/players", { id, enabled }),
  concertSearch: (signal?: AbortSignal) => get<ConcertSearch>("/api/concerts/search", signal),
  saveConcertSearch: (p: { city: string; radius_km: number; search_venues: boolean }) =>
    request<ConcertSearch>("PUT", "/api/concerts/search", p),
  addConcertVenue: (v: { url: string; name?: string; city?: string }) =>
    post<ConcertSearch>("/api/concerts/search/venues", v),
  toggleConcertVenue: (id: string, enabled: boolean) =>
    request<ConcertSearch>("PUT", "/api/concerts/search/venues", { id, enabled }),
  removeConcertVenue: (id: string) => del<ConcertSearch>(`/api/concerts/search/venues/${encodeURIComponent(id)}`),
  radioSources: (signal?: AbortSignal) => get<RadioSource[]>("/api/radio/sources", signal),
  radioItems: (source: string, p: { node?: string | null; search?: string; start?: number; player_id?: string | null }, signal?: AbortSignal) =>
    get<RadioPage>(`/api/radio/${encodeURIComponent(source)}/items?${q({ node: p.node, search: p.search, start: p.start, player_id: p.player_id })}`, signal),
  playRadio: (playerId: string, source: string, node: string, cmd: "play" | "add" | "insert" = "play") =>
    post(`/api/players/${pid(playerId)}/radio`, { source, node, cmd }),
  /** streaming services besides TIDAL whose Lyrion plugin is installed */
  musicServices: (signal?: AbortSignal) => get<{ id: string; name: string }[]>("/api/services", signal),
  serviceSearch: (source: string, query: string, signal?: AbortSignal) =>
    get<ServiceSearch>(`/api/services/${encodeURIComponent(source)}/search?${q({ q: query })}`, signal),
  myStats: (range: string, signal?: AbortSignal) => get<MyStats>(`/api/me/stats?${q({ range })}`, signal),
  artistTidal: (id: number, signal?: AbortSignal) => get<TidalDiscography>(`/api/artists/${id}/tidal`, signal),
  albumVersions: (lmsAlbumId: number, signal?: AbortSignal) => get<AlbumVersions>(`/api/lms/albums/${lmsAlbumId}/versions`, signal),
  lmsArtists: (query: string, signal?: AbortSignal) => get<{ id: number; artist: string }[]>(`/api/lms/artists?${q({ q: query, limit: 30 })}`, signal),
  lmsAlbums: (params: { artist_id?: number; q?: string; sort?: string; start?: number; limit?: number; desc?: boolean }, signal?: AbortSignal) =>
    get<LmsAlbum[]>(`/api/lms/albums?${q(params)}`, signal),
  playedAlbums: (mostFirst: boolean, signal?: AbortSignal) =>
    get<LmsAlbum[]>(`/api/lms/albums/played?desc=${mostFirst}`, signal),
  labels: (signal?: AbortSignal) => get<{ labels: { name: string; albums: number }[] }>("/api/labels", signal),
  labelAlbums: (name: string, signal?: AbortSignal) => get<LmsAlbum[]>(`/api/labels/albums?${q({ name })}`, signal),
  labelCatalog: (name: string, signal?: AbortSignal) => get<LabelCatalog>(`/api/labels/catalog?${q({ name })}`, signal),
  suggest: (query: string, signal?: AbortSignal) =>
    get<{
      artists: { id: number; name: string; in_library: boolean; has_image: boolean }[];
      albums: { id: number; title: string; artist_credit: string | null; year: number | null; lms_album_id: number | null; mbid_release_group: string | null }[];
    }>(`/api/suggest?${q({ q: query })}`, signal),
  suggestTidal: (query: string, signal?: AbortSignal) =>
    get<{ status: string; artists: { name: string; image: string | null }[] }>(`/api/suggest/tidal?${q({ q: query })}`, signal),
  tidalAlbumFavorite: (url: string, signal?: AbortSignal) =>
    get<{ status: string; favorite: boolean | null }>(`/api/tidal/album-favorite?${q({ url })}`, signal),
  setTidalAlbumFavorite: (url: string, on: boolean) =>
    post<{ ok: boolean; favorite: boolean }>("/api/tidal/album-favorite", { url, on }),
  artistPopular: (id: number, signal?: AbortSignal) =>
    get<{
      status: string;
      source?: "listenbrainz" | "musicbrainz";
      albums: { mbid: string; title: string; year: number | null; artist_credit: string; editions: number; album: AlbumRef | null }[];
    }>(`/api/artists/${id}/popular`, signal),
  genreDiscover: (tag: string, signal?: AbortSignal) => get<GenreDiscovery>(`/api/genres/discover?${q({ tag })}`, signal),
  genre: (tag: string, signal?: AbortSignal) => get<GenreView>(`/api/genres?${q({ tag })}`, signal),
  genreSearch: (query: string, signal?: AbortSignal) =>
    get<{ genres: { tag: string; artists: number }[] }>(`/api/genres/search?${q({ q: query })}`, signal),
  later: (signal?: AbortSignal) => get<{ items: LaterItem[] }>("/api/later", signal),
  laterStatus: (artist: string, title: string, signal?: AbortSignal, kind: "album" | "artist" = "album") =>
    get<{ saved: boolean }>(`/api/later/status?${q({ artist, title, kind })}`, signal),
  laterAdd: (item: { kind?: "album" | "artist"; artist: string; title: string; href: string; cover: string | null; year: string | null }) =>
    post<{ saved: boolean }>("/api/later", item),
  laterRemove: (artist: string, title: string, kind: "album" | "artist" = "album") =>
    del<{ saved: boolean }>(`/api/later?${q({ artist, title, kind })}`),
  // podcasts
  podcasts: (signal?: AbortSignal) => get<PodcastOverview>("/api/podcasts", signal),
  podcastRecs: (signal?: AbortSignal) => get<PodcastRecs>("/api/podcasts/recommendations", signal),
  hidePodcastRec: (feedUrl: string) => post<{ ok: boolean }>("/api/podcasts/recommendations/hide", { feed_url: feedUrl }),
  podcastSearch: (query: string, signal?: AbortSignal) =>
    get<{ status: string; detail?: string; results: PodcastSearchResult[] }>(`/api/podcasts/search?${q({ q: query })}`, signal),
  podcast: (id: number, offset = 0, signal?: AbortSignal) => get<PodcastPage>(`/api/podcasts/${id}?${q({ offset })}`, signal),
  podcastPreview: (url: string, signal?: AbortSignal) =>
    get<PodcastPage & { subscribed_id: number | null }>(`/api/podcasts/preview?${q({ url })}`, signal),
  subscribe: (url: string, imageUrl?: string | null) => post<{ id: number }>("/api/podcasts", { url, image_url: imageUrl ?? null }),
  unsubscribe: (id: number) => del(`/api/podcasts/${id}`),
  refreshPodcast: (id: number) => post<{ added?: number; unchanged?: boolean; error?: string }>(`/api/podcasts/${id}/refresh`),
  importOpml: (opml: string) => post<{ total: number }>("/api/podcasts/import", { opml }),
  unsubscribeMany: (ids: number[]) => post<{ removed: number }>("/api/podcasts/unsubscribe", { ids }),
  dismissImport: () => request<{ ok: boolean }>("DELETE", "/api/podcasts/import"),
  episodeState: (id: number, state: { played?: boolean; later?: boolean }) =>
    request<{ ok: boolean }>("PATCH", `/api/podcasts/episodes/${id}`, state),
  podcastChapters: (ep: PodcastEpisode, signal?: AbortSignal) =>
    get<{ chapters: PodcastChapter[] }>(`/api/podcasts/chapters?${ep.id !== null ? q({ episode_id: ep.id }) : q({ feed_url: ep.feed_url, guid: ep.guid })}`, signal)
      .then((r) => r.chapters),
  podcastPlaying: (playerId: string, signal?: AbortSignal) =>
    get<{ episode: PodcastEpisode | null }>(`/api/players/${pid(playerId)}/podcast`, signal).then((r) => r.episode),
  playEpisode: (playerId: string, ep: PodcastEpisode, cmd: "play" | "add" | "insert" = "play", start?: number) =>
    post<{ ok: boolean; resume_s: number }>(`/api/players/${pid(playerId)}/podcast`,
      { cmd, start_s: start ?? null, ...(ep.id !== null ? { episode_id: ep.id } : { feed_url: ep.feed_url, guid: ep.guid }) }),

  search: (query: string, signal?: AbortSignal) => get<UnifiedSearch>(`/api/search?${q({ q: query, limit: SEARCH_LIMIT })}`, signal),
  tidalFindAlbum: (artist: string, title: string, signal?: AbortSignal) =>
    get<{ status: string; album: TidalItem | null }>(`/api/tidal/find-album?${q({ artist, title })}`, signal),
  tidalBrowse: (itemId: string, signal?: AbortSignal) =>
    get<{ player: string; items: TidalItem[] }>(`/api/tidal/browse?${q({ item_id: itemId })}`, signal),
};

// ---------------------------------------------------------------- images

/** Cover for a LMS track/album (coverid = artwork_track_id). */
export function coverUrl(coverid: string | null | undefined, size = 600): string | null {
  if (!coverid || !/^[0-9A-Za-z-]{1,64}$/.test(coverid)) return null;
  return `/api/lms/artwork/${coverid}?size=${size}`;
}

/** Last-resort cover of an album, looked up by artist and title (server side, cached). */
export function searchCoverUrl(artist: string, album: string): string {
  return `/api/covers/search?${q({ artist, album })}`;
}

/** LMS-relative image path, e.g. TIDAL covers (/imageproxy/…). */
export function imageUrl(path: string | null | undefined, size = 600): string | null {
  if (!path) return null;
  if (/^https?:\/\//.test(path)) return null; // never hotlink from the client
  if (!/^\/(imageproxy|music)\//.test(path)) return null;
  return `/api/lms/image?${q({ path, size })}`;
}

export function trackCover(t: Track | null | undefined, size = 600): string | null {
  if (!t) return null;
  // LMS caches stream artwork (TIDAL) under the track's coverid as well
  return imageUrl(t.artwork_url, size) ?? coverUrl(t.coverid ?? t.artwork_track_id, size);
}
