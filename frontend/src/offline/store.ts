// Albums kept on this device for offline listening.
// Files live in IndexedDB (works over plain HTTP too, and inside the Android app's WebView):
//   "albums": one record per album (metadata, track list, cover, sizes)
//   "files":  one Blob per track, keyed by the LMS track id
// A download runs track by track; the album record is written only when every track is there,
// so a half-finished download never shows up as "offline".
import { useSyncExternalStore } from "react";
import { coverUrl } from "../api";

export type Quality = "compact" | "original";

export interface OfflineTrack {
  id: number;
  title: string;
  artist: string | null;
  tracknum: number | null;
  disc: number | null;
  duration: number | null;
  type: string | null;
  lossless: boolean;
}

interface Manifest {
  album_id: number;
  title: string;
  artist: string | null;
  year: number | null;
  coverid: string | null;
  compact_available: boolean;
  tracks: OfflineTrack[];
}

export interface SavedAlbum {
  album_id: number;
  title: string;
  artist: string | null;
  year: number | null;
  quality: Quality;
  tracks: (OfflineTrack & { bytes: number })[];
  bytes: number;
  savedAt: number;
  cover: Blob | null;
}

export interface Job {
  done: number;
  total: number;
  bytes: number;
  error?: string;
}

const DB = "crate-offline";
const QUALITY_KEY = "crate.offlineQuality";

// ------------------------------------------------------------------ IndexedDB

let dbPromise: Promise<IDBDatabase> | null = null;
function db(): Promise<IDBDatabase> {
  dbPromise ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore("albums", { keyPath: "album_id" });
      req.result.createObjectStore("files");
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return dbPromise;
}

function done<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function store(name: "albums" | "files", mode: IDBTransactionMode = "readonly") {
  return (await db()).transaction(name, mode).objectStore(name);
}

export async function trackBlob(trackId: number): Promise<Blob | undefined> {
  return done((await store("files")).get(trackId)) as Promise<Blob | undefined>;
}

// ------------------------------------------------------------- reactive state

let albums = new Map<number, SavedAlbum>();
let jobs = new Map<number, Job>();
const aborts = new Map<number, AbortController>();
let snapshot = { albums, jobs };
const listeners = new Set<() => void>();

function emit() {
  snapshot = { albums, jobs };
  listeners.forEach((l) => l());
}
function setJob(id: number, job: Job | null) {
  jobs = new Map(jobs);
  if (job) jobs.set(id, job);
  else jobs.delete(id);
  emit();
}

let loaded = false;
async function load() {
  if (loaded) return;
  loaded = true;
  try {
    const all = (await done((await store("albums")).getAll())) as SavedAlbum[];
    albums = new Map(all.map((a) => [a.album_id, a]));
    emit();
  } catch {
    /* IndexedDB unavailable (private mode): offline albums simply stay empty */
  }
}

export function useOffline() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      void load();
      return () => listeners.delete(l);
    },
    () => snapshot,
  );
}

export function getQuality(): Quality {
  return localStorage.getItem(QUALITY_KEY) === "original" ? "original" : "compact";
}
export function setQuality(q: Quality) {
  localStorage.setItem(QUALITY_KEY, q);
  emit();
}

// ---------------------------------------------------------------- downloads

export async function download(albumId: number, quality: Quality = getQuality()): Promise<void> {
  if (jobs.has(albumId) && !jobs.get(albumId)?.error) return;
  const abort = new AbortController();
  aborts.set(albumId, abort);
  setJob(albumId, { done: 0, total: 0, bytes: 0 });
  // ask the browser not to evict the files when space gets short (needs HTTPS / the app)
  void navigator.storage?.persist?.().catch(() => false);

  const saved: SavedAlbum["tracks"] = [];
  try {
    const res = await fetch(`/api/offline/albums/${albumId}`, { signal: abort.signal });
    if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`);
    const m = (await res.json()) as Manifest;
    let bytes = 0;
    setJob(albumId, { done: 0, total: m.tracks.length, bytes });

    let cover: Blob | null = null;
    const cu = coverUrl(m.coverid, 600);
    if (cu) cover = await fetch(cu, { signal: abort.signal }).then((r) => (r.ok ? r.blob() : null)).catch(() => null);

    for (const t of m.tracks) {
      const r = await fetch(`/api/offline/tracks/${t.id}?quality=${quality}`, { signal: abort.signal });
      if (!r.ok) throw new Error(`Titel „${t.title}“: HTTP ${r.status}`);
      const blob = await r.blob();
      await done((await store("files", "readwrite")).put(blob, t.id));
      saved.push({ ...t, bytes: blob.size });
      bytes += blob.size;
      setJob(albumId, { done: saved.length, total: m.tracks.length, bytes });
    }

    const album: SavedAlbum = {
      album_id: albumId, title: m.title, artist: m.artist, year: m.year, quality,
      tracks: saved, bytes, savedAt: Date.now(), cover,
    };
    await done((await store("albums", "readwrite")).put(album));
    albums = new Map(albums).set(albumId, album);
    setJob(albumId, null);
  } catch (e) {
    await removeFiles(saved.map((t) => t.id));
    const aborted = abort.signal.aborted;
    setJob(albumId, aborted ? null : { done: 0, total: 0, bytes: 0, error: errorText(e) });
  } finally {
    aborts.delete(albumId);
  }
}

function errorText(e: unknown): string {
  const msg = (e as Error)?.message ?? String(e);
  if (/quota/i.test(msg) || (e as DOMException)?.name === "QuotaExceededError") return "Kein Speicherplatz mehr auf dem Gerät";
  if (e instanceof TypeError) return "Keine Verbindung zum Server";
  return msg;
}

export function cancel(albumId: number) {
  aborts.get(albumId)?.abort();
  if (jobs.get(albumId)?.error) setJob(albumId, null);
}

async function removeFiles(ids: number[]) {
  if (!ids.length) return;
  const files = await store("files", "readwrite");
  await Promise.all(ids.map((id) => done(files.delete(id))));
}

export async function remove(albumId: number) {
  const album = albums.get(albumId);
  if (!album) return;
  await removeFiles(album.tracks.map((t) => t.id));
  await done((await store("albums", "readwrite")).delete(albumId));
  albums = new Map(albums);
  albums.delete(albumId);
  emit();
}

export function formatBytes(n: number): string {
  if (n >= 1e9) return `${(n / 1e9).toLocaleString("de-DE", { maximumFractionDigits: 1 })} GB`;
  return `${Math.max(1, Math.round(n / 1e6))} MB`;
}
