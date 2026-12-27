// Plays offline albums straight from this device – no server, no LMS.
// One <audio> element; lock-screen / headset controls via the Media Session API.
import { useSyncExternalStore } from "react";
import { trackBlob, type SavedAlbum } from "./store";

export interface PlayerState {
  album: SavedAlbum | null;
  index: number;
  playing: boolean;
  position: number;
  duration: number;
  error: string | null;
}

const audio = new Audio();
audio.preload = "auto";
let state: PlayerState = { album: null, index: 0, playing: false, position: 0, duration: 0, error: null };
let objectUrl: string | null = null;
let coverUrl: string | null = null;
const listeners = new Set<() => void>();

function set(patch: Partial<PlayerState>) {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

audio.addEventListener("play", () => set({ playing: true }));
audio.addEventListener("pause", () => set({ playing: false }));
audio.addEventListener("timeupdate", () => set({ position: audio.currentTime, duration: audio.duration || 0 }));
audio.addEventListener("ended", () => void next());
audio.addEventListener("error", () => set({ error: "Titel lässt sich nicht abspielen", playing: false }));

export function useOfflinePlayer(): PlayerState {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
  );
}

export async function playAlbum(album: SavedAlbum, index = 0) {
  if (state.album?.album_id !== album.album_id) {
    if (coverUrl) URL.revokeObjectURL(coverUrl);
    coverUrl = album.cover ? URL.createObjectURL(album.cover) : null;
  }
  set({ album, error: null });
  await load(index, true);
}

async function load(index: number, autoplay: boolean) {
  const album = state.album;
  const track = album?.tracks[index];
  if (!album || !track) return;
  const blob = await trackBlob(track.id);
  if (!blob) {
    set({ error: "Datei fehlt auf dem Gerät – Album bitte neu laden", playing: false });
    return;
  }
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = URL.createObjectURL(blob);
  audio.src = objectUrl;
  set({ index, position: 0, duration: track.duration ?? 0 });
  updateSession();
  if (autoplay) await audio.play().catch(() => set({ playing: false }));
}

export function toggle() {
  if (!state.album) return;
  if (audio.paused) void audio.play();
  else audio.pause();
}

export async function next() {
  if (!state.album) return;
  if (state.index + 1 < state.album.tracks.length) await load(state.index + 1, true);
  else {
    audio.pause();
    audio.currentTime = 0;
  }
}

export async function previous() {
  if (!state.album) return;
  if (audio.currentTime > 3 || state.index === 0) audio.currentTime = 0;
  else await load(state.index - 1, true);
}

export function seek(seconds: number) {
  audio.currentTime = seconds;
}

export function stop() {
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  set({ album: null, index: 0, playing: false, position: 0, duration: 0, error: null });
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = null;
}

function updateSession() {
  if (!("mediaSession" in navigator) || !state.album) return;
  const t = state.album.tracks[state.index];
  navigator.mediaSession.metadata = new MediaMetadata({
    title: t.title,
    artist: t.artist ?? state.album.artist ?? "",
    album: state.album.title,
    artwork: coverUrl ? [{ src: coverUrl, sizes: "600x600", type: state.album.cover?.type || "image/jpeg" }] : [],
  });
  const ms = navigator.mediaSession;
  ms.setActionHandler("play", () => void audio.play());
  ms.setActionHandler("pause", () => audio.pause());
  ms.setActionHandler("nexttrack", () => void next());
  ms.setActionHandler("previoustrack", () => void previous());
  ms.setActionHandler("seekto", (d) => d.seekTime != null && seek(d.seekTime));
}
