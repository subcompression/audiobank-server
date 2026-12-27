import { useSyncExternalStore } from "react";
import { api } from "./api";
import type { PodcastEpisode } from "./types";

// Podcast episodes kept on the phone by the Android app (android/…/Episodes.java), from version 1.1 on.
// The app downloads and plays them itself and shows them on a page of its own that needs no server.

export interface PhoneEpisode {
  id: number;
  title: string;
  state: "loading" | "waiting" | "ready" | "error";
  bytes: number;
  total: number;
}

interface AppBridge {
  episodes?: () => string;
  episode?: (json: string) => void;
}
const app = (window as unknown as { AudiobankApp?: AppBridge }).AudiobankApp;

export const phoneCanKeep = () => typeof app?.episodes === "function";

let kept: PhoneEpisode[] | null = null;
let last = "";
let timer: number | undefined;
const listeners = new Set<() => void>();

function look() {
  window.clearTimeout(timer);
  const items = (JSON.parse(app!.episodes!()) as { items: PhoneEpisode[] }).items;
  const now = JSON.stringify(items);
  if (now !== last) {
    last = now;
    kept = items;
    listeners.forEach((l) => l());
  }
  if (listeners.size) timer = window.setTimeout(look, items.some((e) => e.state === "loading") ? 1000 : 4000);
}

export function usePhoneEpisodes(): PhoneEpisode[] | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      if (phoneCanKeep()) {
        window.clearTimeout(timer);
        timer = window.setTimeout(look, 0);
      }
      return () => listeners.delete(l);
    },
    () => kept,
  );
}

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

export const removeFromPhone = (id: number) => tell({ cmd: "remove", id: String(id) });
export const openPhoneEpisodes = () => tell({ cmd: "open" });
export function playOnPhone(id: number) {
  tell({ cmd: "play", id: String(id) });
  openPhoneEpisodes();
}
