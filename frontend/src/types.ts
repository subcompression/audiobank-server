// Shapes of the backend responses (see backend/app/api/*.py).

export interface Player {
  playerid: string;
  name: string;
  model: string | null;
  modelname: string | null;
  ip: string | null;
  connected: boolean;
  power: boolean;
  isplaying: boolean;
  canpoweroff: boolean;
}

export interface SyncGroup {
  member_ids: string[];
  member_names: string[];
}

export interface ZoneSettings {
  player_id: string;
  volume_mode: "variable" | "fixed";
  fixed_volume: number;
  max_volume: number | null;
  /** left out of the zone list */
  hidden?: boolean;
  /** zone symbol chosen in the app */
  icon?: string | null;
}

/** One album artist on the artists page. */
export interface LibraryArtist {
  lms_id: number;
  name: string;
  artist_id: number | null;
  image: boolean;
  letter: string;
  /** other spellings and joint credits put together under this entry */
  also: string[];
}

/** The settings page: what Lyrion is and has, and its library switches. */
export interface LyrionInfo {
  app_version: string;
  license: string;
  /** where this version's source code is (AGPL) */
  source_url: string;
  version: string | null;
  connected: boolean;
  albums: number | null;
  artists: number | null;
  songs: number | null;
  genres: number | null;
  hours: number | null;
  lastscan: number | null;
  rescan_running: boolean;
  media_dirs: string[];
  prefs: Record<string, boolean>;
}

/** Artists audiobank still counts as owned although Lyrion no longer has them. */
export interface LibraryCleanup {
  stale: { id: number; name: string; albums: string[] }[];
  /** so many that a missing disk or streaming account is more likely than a changed collection */
  suspicious: boolean;
}

export interface ProblemFolder {
  folder: string;
  files: string[];
}

export interface LibraryProblems {
  /** false: audiobank cannot read the music folder */
  files_checked: boolean;
  unfinished: ProblemFolder[];
  empty_files: ProblemFolder[];
  empty_folders: string[];
  unreadable: string[];
  similar_artists: { id: number | null; lms_id: number; name: string; albums: string[] }[][];
}

/** The zone settings dialog: Lyrion's player prefs plus the app's own zone settings. */
export interface ZoneConfig {
  player_id: string;
  name: string;
  model: string | null;
  ip: string | null;
  connected: boolean;
  icon: string | null;
  crossfade_s: number;
  replay_gain: "off" | "track" | "album" | "smart";
  remote_gain_db: number;
  volume_mode: "variable" | "fixed";
  fixed_volume: number;
  max_volume: number | null;
}

export interface ZoneOverview {
  players: Player[];
  sync_groups: SyncGroup[];
  settings: ZoneSettings[];
  volumes?: Record<string, number>;
  muted?: string[];
}

export interface SignalPath {
  codec: string | null;
  sample_rate: number | null;
  bit_depth: number | null;
  bitrate: string | null;
  lossless: boolean;
  hires: boolean;
}

export interface Track {
  id: number | string | null;
  playlist_index: number | null;
  title: string | null;
  artist: string | null;
  albumartist: string | null;
  composer: string | null;
  album: string | null;
  album_id: number | null;
  artist_id: string | null;
  tracknum: number | null;
  disc: number | null;
  year: number | null;
  duration: number | null;
  type: string | null;
  replay_gain: number | null;
  album_replay_gain: number | null;
  coverid: string | null;
  artwork_url: string | null;
  artwork_track_id: string | null;
  url: string | null;
  remote: boolean;
  source: "local" | "tidal" | "remote";
  signal: SignalPath;
}

export interface PlayerStatus {
  player_name: string | null;
  player_connected: boolean;
  power: boolean;
  mode: "play" | "pause" | "stop" | string;
  time: number | null;
  duration: number | null;
  volume: number | null;
  repeat: number | null;
  shuffle: number | null;
  playlist_cur_index: number | null;
  playlist_tracks: number;
  can_seek: boolean;
  sync_master: string | null;
  sync_slaves: string | null;
  playlist: Track[];
  replay_gain_mode: number | null;
  volume_fixed: boolean;
  volume_max: number | null;
  muted: boolean;
  current: Track | null;
  server_ts?: number;
}

export type SourceStatus = {
  status: "ok" | "not_found" | "error" | "rate_limited" | "pending" | "disabled" | "skipped" | string;
  fetched_at?: string;
  stale?: boolean;
};

export interface ArtistRef {
  id: number;
  name: string;
  mbid: string | null;
  in_library: boolean;
}

export interface Review {
  source: string;
  url: string;
  headline: string | null;
  author: string | null;
  published_at: string | null;
  score: number | null;
  score_max: number | null;
  score_normalized: number | null;
  accolade: string | null;
  excerpt: string | null;
  /** other outlets' scores quoted by the source (Wikipedia ratings box) */
  ratings?: { source: string; score?: number; max?: number; text?: string }[] | null;
}

export interface CreditEntry {
  artist: ArtistRef;
  role: string;
  role_detail: string | null;
  release_wide: boolean;
  tracks: { disc: number; track: number }[];
}

export interface MyListens {
  count: number;
  rank: number | null;
  of?: number | null;
}

export interface AlbumView {
  my_listens?: MyListens | null;
  id: number;
  title: string;
  artist_credit: string;
  artists: ArtistRef[];
  year: number | null;
  primary_type: string | null;
  label: string | null;
  catalog_number: string | null;
  mbid_release_group: string | null;
  lms_album_id: number | null;
  in_library: boolean;
  reviews: Review[];
  credits: CreditEntry[];
  studios: { name: string; role: string | null; begin: string | null; end: string | null; mbid: string | null }[];
  sources: Record<string, SourceStatus>;
}

export interface AlbumRef {
  id: number;
  title: string;
  artist_credit: string;
  year: number | null;
  lms_album_id: number | null;
  in_library: boolean;
  mbid_release_group?: string | null;
}

export interface ArtistView {
  my_listens?: MyListens | null;
  id: number;
  name: string;
  mbid: string | null;
  disambiguation: string | null;
  in_library: boolean;
  lms_contributor_id: number | null;
  bio: {
    lang: string;
    title: string | null;
    summary: string | null;
    source_url: string | null;
    license: string | null;
    paragraphs: BioSegment[][] | null;
  } | null;
  image: { url: string; credit_url: string | null } | null;
  tags: string[];
  similar: { name: string; mbid: string | null; match: number | null; artist: ArtistRef | null }[];
  stats: { listeners: number | null; playcount: number | null } | null;
  albums_in_library: AlbumRef[];
  albums_other: AlbumRef[];
  credits: { role: string; albums: (AlbumRef & { details: string[] })[] }[];
  appearances: Appearance[];
  sources: Record<string, SourceStatus>;
}

/** Text piece of a Wikipedia lead; `a` = artist name when the link points to a person or band. */
export interface BioSegment {
  t: string;
  a?: string;
  mbid?: string;
}

export interface RecentPlay {
  album: string | null;
  artist: string | null;
  title: string | null;
  played_at: string;
  player_id: string;
  album_id: number | null;
  lms_album_id: number | null;
  coverid: string | null;
  artwork_url: string | null;
  remote: boolean;
  /** local, tidal, qobuz, spotify, deezer, podcast, radio or stream (other) */
  source: string;
  /** feed_id is null for a podcast played from its preview (not subscribed) */
  podcast: { feed_id: number | null; feed_url: string; feed_title: string; episode: string; image: string | null; image_url: string | null } | null;
}

export interface NewReleaseItem {
  release_group_mbid: string;
  title: string;
  artist_credit: string;
  artist: { id: number; name: string };
  date: string;
  primary_type: string | null;
  secondary_types: string[];
  upcoming: boolean;
}

export interface HomeView {
  recent: RecentPlay[];
  releases: NewReleaseItem[];
  releases_info: { artists_tracked: number; last_run: string | null };
  discover: DiscoverItem[];
  discover_info: { artists_analysed: number };
}

/** An artist you don't have yet, suggested by several of yours (ListenBrainz). */
export interface DiscoverItem {
  name: string;
  mbid: string | null;
  score: number;
  listeners: number | null;
  links: number;
  because: { id: number; name: string }[];
}

export interface Appearance {
  release_group_mbid: string;
  title: string;
  artist_credit: string;
  year: number | null;
  primary_type: string | null;
  secondary_types: string[];
  roles: { role: string; details: string[] }[];
  track_count: number;
  release_wide: boolean;
  album: AlbumRef | null;
}

/** An audiobook: all its CDs as one, with the place where it was left. */
export interface Audiobook {
  id: string;
  title: string;
  author: string | null;
  source: string;
  artist_id: string | null;
  year: number | null;
  coverid: string | null;
  album_ids: number[];
  track_count: number;
  duration_s: number;
  elapsed_s: number;
  finished: boolean;
  track_index: number;
  position_s: number;
  listened_at: string | null;
}

export interface AudiobookDetail extends Audiobook {
  /** its number in the Android app; null for streams, which cannot be kept */
  phone_id: number | null;
  tracks: { id: number | string; title: string | null; disc: number; tracknum: number | null; duration: number | null }[];
}

export interface LmsAlbum {
  /** only in "Am häufigsten wiedergegeben": titles played from it */
  plays?: number;
  id: number;
  album: string;
  artist: string | null;
  artist_id: string | null;
  year: number | null;
  artwork_track_id: string | null;
  /** "local" (files) or the streaming service ("tidal") */
  source?: string;
  group_key?: string;
  /** all versions of this album in the library (files, TIDAL collection …), this one first */
  versions?: AlbumVersionRef[];
}

export interface AlbumVersionRef {
  id: number;
  source: string;
  title: string;
  year: number | null;
  artwork_track_id: string | null;
  /** only from /versions: "FLAC 24/96", "MP3 320" … */
  format?: string | null;
  tracks?: number;
}

export interface AlbumVersions {
  versions: AlbumVersionRef[];
  /** the album on TIDAL when no version of the library is from TIDAL */
  tidal: TidalItem | null;
}

export interface SearchHit {
  id: number | string;
  name: string;
  kind: "artist" | "album" | "track";
  artist: string | null;
  coverid: string | null;
}

export interface TidalItem {
  item_id: string;
  title: string;
  subtitle: string | null;
  type: string | null;
  url: string | null;
  tidal_id: string | null;
  image: string | null;
  playable: boolean;
  has_items: boolean;
  in_library: boolean | null;
  explicit: boolean;
}

/** An item on the TIDAL page, with what tapping it opens. */
export interface TidalCard extends TidalItem {
  kind: "album" | "playlist" | "mix" | "artist" | "track" | "folder";
}

export interface TidalSection {
  title: string;
  item_id: string;
  layout: "cards" | "artists" | "tiles";
  items: TidalCard[];
}

export type TidalBlock =
  | ({ status: "ok" } & Record<"artists" | "albums" | "tracks" | "playlists", TidalItem[]>)
  | { status: string; detail?: string };

export interface UnifiedSearch {
  query: string;
  local: { artists: SearchHit[]; albums: SearchHit[]; tracks: SearchHit[] };
  tidal: TidalBlock;
}

export interface TidalDiscography {
  status: string;
  detail?: string;
  artist: TidalItem | null;
  albums?: TidalItem[];
  eps_singles?: TidalItem[];
  compilations?: TidalItem[];
}

export interface StatsActivity {
  unit: "day" | "month" | "year";
  buckets: { key: string; count: number; future: boolean }[];
  total: number;
  /** the same span of the previous range (null for all time) */
  previous: number | null;
  per_day: number | null;
}

type LibraryArtistRef = { id: number; in_library: boolean } | null;

/** Listening statistics for one range ("this_week" … "all_time"): ListenBrainz or the app's own history. */
export interface MyStats {
  configured: boolean;
  source: "listenbrainz" | "local";
  range: string;
  empty?: boolean;
  user?: string;
  profile_url?: string;
  since?: string;
  listen_count_all?: number | null;
  /** counted from the single listens just now, not by ListenBrainz once a day */
  live?: boolean;
  total_artists?: number | null;
  last_updated?: number | null;
  activity?: StatsActivity | null;
  artists?: { name: string; mbid: string | null; listen_count: number; cover: string | null; artist: LibraryArtistRef }[];
  albums?: {
    title: string; artist_credit: string; release_group_mbid: string | null; listen_count: number; cover: string | null;
    album: { id: number | null; lms_album_id: number | null } | null;
  }[];
  tracks?: { title: string; artist: string; album: string | null; release_mbid?: string | null; listen_count: number; cover: string | null; artist_ref: LibraryArtistRef }[];
  genres?: { tag: string; share: number }[];
}
export interface ConcertItem {
  artist: string;
  artist_id: number | null;
  date: string;
  time: string | null;
  venue: string | null;
  city: string | null;
  country: string | null;
  title: string | null;
  distance_km: number | null;
  sources: { source: string; url: string | null }[];
}

export interface SavedConcert extends ConcertItem {
  id: string;
  saved_at: string;
}

export interface ConcertsView {
  configured: boolean;
  sources?: string[];
  city?: string | null;
  located?: boolean;
  radius_km?: number;
  near: ConcertItem[];
  germany: ConcertItem[];
  checked_artists?: number;
  songkick_shows?: number | null;
}
export interface ConcertVenue {
  id: string;
  name: string | null;
  city: string | null;
  /** added by hand, with the address of its programme page */
  own: boolean;
  distance_km: number | null;
  enabled: boolean;
  /** days with something on */
  days: number;
  url: string;
  error: string | null;
}

/** Reporting what was heard to ListenBrainz */
export interface ListenBrainzView {
  connected: boolean;
  user: string | null;
  enabled: boolean;
  players: { id: string; name: string; enabled: boolean }[];
  /** heard, but not reported yet */
  pending: number;
  sent: number;
  last: { title: string; artist: string; at: number } | null;
  problem: "token" | "offline" | null;
}

export interface ConcertSearch {
  city: string | null;
  radius_km: number;
  located: boolean;
  search_venues: boolean;
  active: boolean;
  phase: "idle" | "list" | "venues";
  /** venues with a website within the radius, and how many of them were looked at */
  known: number;
  read: number;
  found: number;
  updated: number | null;
  /** OpenStreetMap gave no list, or no venue at all could be reached */
  problem: "list" | "offline" | null;
  venues: ConcertVenue[];
  added?: ConcertVenue;
}

export interface RadioSource {
  id: string;
  name: string;
  search: boolean;
}

export interface RadioItem {
  node: string;
  title: string;
  type: string | null;
  image: string | null;
  playable: boolean;
  has_items: boolean;
  search: boolean;
}

/** New releases of the artists and labels followed on Bandcamp. */
export interface BandcampNews {
  /** off: no account in Lyrion · login: Bandcamp no longer takes the cookie */
  status: "off" | "ok" | "login";
  items: { node: string; url: string; artist: string; title: string; image: string | null }[];
}

export interface RadioPage {
  items: RadioItem[];
  start: number;
  more: boolean;
}

/** One streaming service's search (Qobuz, Spotify, Bandcamp … via their Lyrion plugin). */
export type ServiceSearch =
  | ({ status: "ok" } & Record<"albums" | "artists" | "tracks" | "playlists", RadioItem[]>)
  | { status: "error" | "timeout"; detail: string };
export interface LabelCatalogItem {
  release_group_mbid: string;
  title: string;
  artist_credit: string;
  artist_mbid: string | null;
  artist_name: string;
  artist_id: number | null;
  date: string;
  primary_type: string | null;
  secondary_types: string[];
  owned: boolean;
  lms_album_id: number | null;
}
export interface LabelCatalog {
  mbid: string | null;
  items: LabelCatalogItem[];
}
export interface GenreView {
  tag: string;
  count: number;
  in_library: number;
  artists: { id: number; name: string; in_library: boolean; has_image: boolean }[];
  related: string[];
}

/** Artists of a genre who are not in the library; `like`: the artist of yours they resemble most. */
export interface GenreDiscovery {
  tag: string;
  complete: boolean;
  /** more is on its way: ask again */
  searching?: boolean;
  artists: { name: string; mbid: string; like: string | null }[];
}

export interface LaterItem {
  key: string;
  /** missing on items saved before artists could be remembered */
  kind?: "album" | "artist";
  artist: string;
  title: string;
  href: string;
  cover: string | null;
  year: string | null;
  added_at: string;
}

// ---------------------------------------------------------------- podcasts

export type PodcastFeedItem = {
  id: number | null;
  title: string;
  author: string | null;
  image: string | null;
  feed_url: string;
  link: string | null;
  error: string | null;
  new?: number;
  latest?: string | null;
  description?: string | null;
  checked_at?: string | null;
};

export type PodcastEpisode = {
  id: number | null;
  /** only for episodes of a podcast that is looked at, not subscribed */
  guid?: string;
  feed_url?: string;
  feed_id: number | null;
  feed_title: string;
  title: string;
  published: string | null;
  duration_s: number | null;
  position_s: number;
  played: boolean;
  later: boolean;
  image: string | null;
  description?: string | null;
  has_chapters: boolean;
};

export type PodcastChapter = { start: number; title: string };

export type PodcastImport = { running: boolean; total: number; done: number; failed: { title: string; error: string }[]; started?: number };

export type PodcastRec = {
  title: string; author: string | null; feed_url: string; image_url: string | null; image: string | null; topics: string[];
};

export type PodcastRecs = {
  status: string; detail?: string; topics: { name: string; count: number }[]; pending: number; items: PodcastRec[];
};

export type PodcastOverview = {
  feeds: PodcastFeedItem[];
  continue: PodcastEpisode[];
  later: PodcastEpisode[];
  new: PodcastEpisode[];
  import: PodcastImport | null;
};

export type PodcastSearchResult = {
  title: string;
  author: string | null;
  feed_url: string;
  image_url: string | null;
  image: string | null;
  genre: string | null;
  episodes: number | null;
  subscribed_id: number | null;
};

export type PodcastPage = {
  subscribed_id?: number | null;
  feed: PodcastFeedItem;
  episodes: PodcastEpisode[];
  total: number;
  offset?: number;
};
export interface MixArtist { id: number; name: string; mbid: string | null }
export interface Mix { number: number; seed: MixArtist; artists: MixArtist[] }
export type DailyPickItem =
  | { kind: "release"; title: string; artist: string; mbid: string; date: string; type: string | null }
  | { kind: "artist"; id: number | null; name: string; mbid: string | null; in_library: boolean; via?: string[] };
export interface Mixes {
  date: string;
  mixes: Mix[];
  daily: { artist: MixArtist; items: DailyPickItem[] } | null;
}
/** "Genres für dich": a genre you listen to, with the photo of one of its artists. */
export interface GenreForYou {
  tag: string;
  artists: number;
  image_artist_id: number | null;
  top: { id: number; name: string }[];
}

export interface MixDetail {
  date: string;
  number: number | null;
  seed: MixArtist;
  artists: MixArtist[];
  tracks: Track[];
  duration: number;
}
/** A playlist of the user's own (kept by audiobank, played through Lyrion). */
export interface OwnPlaylist {
  id: number;
  name: string;
  count: number;
  duration: number;
  /** up to 4 different covers: "cover:<id>" or an LMS-relative path */
  images: string[];
  updated_at: string | null;
}

export interface OwnPlaylistItem {
  id: number;
  position: number;
  title: string;
  artist: string | null;
  album: string | null;
  image: string | null;
  duration: number | null;
  lms_track_id: number | null;
  lms_album_id: number | null;
  streamed: boolean;
}

export interface OwnPlaylistDetail extends OwnPlaylist {
  items: OwnPlaylistItem[];
}

/** Everything with a heart, newest first. */
export interface Favorites {
  /** library: the album as Lyrion has it now; null when it is not in the library (then href leads to it) */
  albums: { artist: string; title: string; href: string | null; image: string | null; library: LmsAlbum | null }[];
  titles: { artist: string; title: string; album: string | null; image: string | null; duration: number | null; url: string; streamed: boolean }[];
}

/** What can be put into a playlist: a library track or album, a streamed title, or a TIDAL album/playlist/mix. */
export type PlaylistItemIn =
  | { lms_track_id: number }
  | { lms_album_id: number }
  | { url: string; title: string; artist?: string | null; album?: string | null; image?: string | null; duration?: number | null }
  | { tidal_item_id: string; album?: string | null };