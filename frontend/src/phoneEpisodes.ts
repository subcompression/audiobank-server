import { useSyncExternalStore } from "react";
import { api, coverUrl } from "./api";
import { notify } from "./components/notify";
import { stop as stopOfflineAlbum } from "./offline/player";
import type { AudiobookDetail, PodcastEpisode } from "./types";

// Podcast episodes kept on the phone by the Android app (android/…/Episodes.java), from version 1.1 on.
// The app downloads and plays them itself, also without a server.
// Audiobooks are kept the same way: the server makes one file of a book and gives it a number above all episodes.

const FIRST_BOOK = 1e12; // as in backend/app/services/audiobook_files.py
export const isBook = (e: { id: number }) => e.id >= FIRST_BOOK;

export interface PhoneEpisode {
  id: number;
  title: string;
  state: "loading" | "waiting" | "ready" | "error";
  bytes: number;
  total: number;
  feed?: string;
  published?: string | null;
  duration: number;
  position: number;
  played: boolean;
  chapters?: { start: number; title: string }[];
  has_cover: boolean;
}

/** What the app plays from its own files. */
export interface PhonePlayer {
  id: number;
  playing: boolean;
  position: number;
  duration: number;
}

interface AppBridge {
  /** from version 1.2 on: the page shows and controls what the app plays; before, the app had a page of its own */
  inPage?: () => boolean;
  episodes?: () => string;
  episode?: (json: string) => void;
}
const app = (window as unknown as { AudiobankApp?: AppBridge }).AudiobankApp;

export const phoneInPage = typeof app?.inPage === "function";
export const phoneCanKeep = () => typeof app?.episodes === "function";

let kept: PhoneEpisode[] | null = null;
let player: PhonePlayer | null = null;
let problem = "";
let last = "";
let timer: number | undefined;
const listeners = new Set<() => void>();

function look() {
  window.clearTimeout(timer);
  const now = app!.episodes!();
  if (now !== last) {
    last = now;
    const all = JSON.parse(now) as { items: PhoneEpisode[]; player: PhonePlayer | null; problem: string };
    kept = all.items;
    player = phoneInPage ? all.player : null;
    if (phoneInPage && all.problem && all.problem !== problem) notify(all.problem);
    problem = all.problem;
    listeners.forEach((l) => l());
  }
  if (listeners.size) timer = window.setTimeout(look, player?.playing || kept?.some((e) => e.state === "loading") ? 1000 : 4000);
}

function watch(l: () => void) {
  listeners.add(l);
  if (phoneCanKeep()) {
    window.clearTimeout(timer);
    timer = window.setTimeout(look, 0);
  }
  return () => void listeners.delete(l);
}

export const usePhoneEpisodes = (): PhoneEpisode[] | null => useSyncExternalStore(watch, () => kept);

/** What plays from the app's files, with its title, chapters and so on; null if nothing does. */
export function usePhonePlayer(): (PhonePlayer & { item: PhoneEpisode }) | null {
  const now = useSyncExternalStore(watch, () => player);
  const item = now && kept?.find((e) => e.id === now.id);
  return item ? { ...now, item } : null;
}

/** The app answers this address itself, with and without a server. */
export const phoneCover = (e: PhoneEpisode) => (e.has_cover ? `https://audiobank.invalid/cover/${e.id}` : null);

function tell(what: object) {
  app?.episode?.(JSON.stringify(what));
  window.clearTimeout(timer);
  timer = window.setTimeout(look, 300);
}

export async function saveToPhone(ep: PodcastEpisode) {
  const chapters = ep.has_chapters ? await api.podcastChapters(ep) : [];
  tell({
    cmd: "save",
    episode: {
      id: ep.id, title: ep.title, feed: ep.feed_title, image: ep.image, published: ep.published, duration: ep.duration_s ?? 0,
      position: ep.position_s, played: ep.played, chapters,
    },
  });
}

// Books the server is making a file of: kept here, so that leaving the page does not lose them.
export interface Preparing {
  done: number;
  total: number;
  error?: string;
}
const ASK_MS = 1500;
let preparing: ReadonlyMap<string, Preparing> = new Map();
const watchers = new Set<() => void>();
const cancelled = new Set<string>();

function setPreparing(id: string, p: Preparing | null) {
  const next = new Map(preparing);
  if (p) next.set(id, p);
  else next.delete(id);
  preparing = next;
  watchers.forEach((w) => w());
}

export function usePreparing(id: string): Preparing | undefined {
  return useSyncExternalStore(
    (w) => {
      watchers.add(w);
      return () => watchers.delete(w);
    },
    () => preparing,
  ).get(id);
}

export async function saveBookToPhone(book: AudiobookDetail) {
  cancelled.delete(book.id);
  const running = preparing.get(book.id);
  if (running && !running.error) return;
  setPreparing(book.id, { done: 0, total: book.duration_s });
  try {
    for (;;) {
      const r = await api.audiobookForPhone(book.id);
      if (cancelled.delete(book.id)) return setPreparing(book.id, null);
      if (r.ready) {
        tell({ cmd: "save", episode: { ...r.episode, image: coverUrl(book.coverid, 400) ?? "", published: new Date().toISOString() } });
        window.setTimeout(() => setPreparing(book.id, null), 1000); // until the app reports it
        return;
      }
      setPreparing(book.id, { done: r.done, total: r.total });
      await new Promise((ok) => window.setTimeout(ok, ASK_MS));
    }
  } catch (e) {
    setPreparing(book.id, cancelled.delete(book.id) ? null : { done: 0, total: 0, error: (e as Error).message });
  }
}

export const cancelBook = (id: string) => void cancelled.add(id);

export const removeFromPhone = (id: number) => tell({ cmd: "remove", id: String(id) });
export const openPhoneEpisodes = () => tell({ cmd: "open" });
export function playOnPhone(id: number, start?: number) {
  stopOfflineAlbum();
  tell({ cmd: "play", id: String(id), start: start ?? null });
  if (!phoneInPage) openPhoneEpisodes();
}
export const phoneControl = {
  toggle: () => tell({ cmd: "toggle" }),
  next: () => tell({ cmd: "next" }),
  previous: () => tell({ cmd: "previous" }),
  seek: (seconds: number) => tell({ cmd: "seek", seconds: Math.floor(seconds) }),
  stop: () => tell({ cmd: "stop" }),
};
