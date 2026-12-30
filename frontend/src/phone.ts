// This device as a zone: an <audio> element plays LMS' HTTP player stream (relayed by the backend).
// LMS then lists the device as a player; the app controls it like every other zone.
// Browsers only start audio after a user gesture: after a reload the first tap anywhere reconnects.

import { useEffect, useState, useSyncExternalStore } from "react";
import { api, type Heard } from "./api";
import { follow, onLive, reopen } from "./live";

const ID_KEY = "linernotes.phone.id";
const NAME_KEY = "linernotes.phone.name";
const ON_KEY = "linernotes.phone.on";
export const PHONE_PREFIX = "02:4c:4e:";

export type PhoneState = "off" | "connecting" | "on" | "needs-tap" | "error";

let state: PhoneState = "off";
let audio: HTMLAudioElement | null = null;
let retry = 0;
let retryTimer: number | undefined;
let attempt = 0; // counts connections, so a replaced one cannot report its end as a failure
let wantsSound = false; // LMS plays this zone, so the stream has to move
let hushed = false; // paused here by a tap, whether or not the server has heard of it
let movedAt = 0;
let lastTime = 0;
let stream = 0; // the one that is open, named by when it was asked for
let heardBefore: Heard | undefined; // of the last one that made a sound
let watchdog: number | undefined;
const listeners = new Set<() => void>();

function set(s: PhoneState) {
  state = s;
  if (s === "needs-tap") reconnectOnFirstTap();
  listeners.forEach((l) => l());
}

// The browser blocked audio (e.g. after a reload): any tap or key anywhere on the page counts as
// the needed gesture, so the zone comes back without a special button.
const GESTURES = ["pointerup", "keydown"] as const;
let waitingForTap = false;
function onFirstTap() {
  waitingForTap = false;
  GESTURES.forEach((ev) => document.removeEventListener(ev, onFirstTap, true));
  if (state === "needs-tap") void connect();
}
function reconnectOnFirstTap() {
  if (waitingForTap) return;
  waitingForTap = true;
  GESTURES.forEach((ev) => document.addEventListener(ev, onFirstTap, true));
}

/** This device plays (or is about to play) music from the server. */
export function phoneActive(): boolean {
  return state === "on" || state === "connecting";
}

export function phoneId(): string {
  let id = localStorage.getItem(ID_KEY);
  if (!id || !id.startsWith(PHONE_PREFIX)) {
    const b = crypto.getRandomValues(new Uint8Array(3));
    id = PHONE_PREFIX + Array.from(b, (x) => x.toString(16).padStart(2, "0")).join(":");
    localStorage.setItem(ID_KEY, id);
  }
  return id;
}

export function phoneName(): string {
  return localStorage.getItem(NAME_KEY) || (/Android|iPhone|iPad/i.test(navigator.userAgent) ? "Handy" : "Dieser Browser");
}

export function setPhoneName(name: string) {
  localStorage.setItem(NAME_KEY, name.trim().slice(0, 40) || phoneName());
  if (state === "on" || state === "connecting") void connect(); // LMS takes the new name on reconnect
}

/** A phone/browser zone nobody listens on any more, e.g. the same phone under its other address.
 *  This very device counts as gone only when it is switched off, not while it reconnects. */
export function isGonePhone(p: { playerid: string; connected: boolean }): boolean {
  return p.playerid.startsWith(PHONE_PREFIX) && !p.connected && !(isPhone(p.playerid) && phoneWanted());
}

export function isPhone(playerId: string | null | undefined): boolean {
  return !!playerId && playerId === localStorage.getItem(ID_KEY);
}

/** Any app-created browser zone (this or another device): no volume control, no grouping. */
export function isBrowserZone(playerId: string | null | undefined, model?: string | null): boolean {
  return !!playerId && (playerId.startsWith(PHONE_PREFIX) || model === "http");
}

/** What has been heard of the open stream. The server cannot know: some of it may be stuck on the way. */
export function heard(): Heard | undefined {
  if (stream && audio?.currentTime) heardBefore = { stream, played: Math.round(audio.currentTime * 100) / 100 };
  return heardBefore;
}

function streamUrl(): string {
  const before = heard();
  stream = Math.max(Date.now(), stream + 1);
  const q = new URLSearchParams({ name: phoneName(), t: String(stream) });
  if (before) {
    q.set("after", String(before.stream));
    q.set("played", String(before.played));
  }
  return `/api/phone/${encodeURIComponent(phoneId())}/stream?${q}`;
}

function scheduleReconnect() {
  if (localStorage.getItem(ON_KEY) !== "1") return;
  window.clearTimeout(retryTimer);
  if (hushed) return set("connecting"); // no sound wanted: the next tap on play connects
  const delay = Math.min(30000, 1000 * 2 ** retry++);
  set("connecting");
  retryTimer = window.setTimeout(() => void connect(), delay);
}

/** This device is meant to be a zone, even while its connection is being restored. */
export function phoneWanted(): boolean {
  return localStorage.getItem(ON_KEY) === "1";
}

// A change of network (WLAN to mobile data) leaves the old connection hanging without any error:
// the audio just stops moving. Open a new stream then.
const STALL_MS = 4000;
const CONNECT_MS = 6000; // the first try may land on an equally dead kept-alive connection; later ones wait longer
let rescues = 0;
function watch() {
  if (!audio || audio.paused || audio.currentTime !== lastTime) {
    lastTime = audio?.currentTime ?? 0;
    movedAt = Date.now();
    return;
  }
  const limit = state === "on" ? STALL_MS : state === "connecting" ? Math.min(30000, CONNECT_MS * Math.max(1, rescues)) : Infinity;
  if (!wantsSound || Date.now() - movedAt <= limit) return;
  rescues++;
  reopen(); // hangs just the same
  void connect();
}

/** Start (from a tap) or restart the stream. */
export async function connect(): Promise<void> {
  const mine = ++attempt;
  localStorage.setItem(ON_KEY, "1");
  window.clearTimeout(retryTimer);
  retryTimer = undefined;
  if (!audio) {
    audio = new Audio();
    audio.preload = "none";
    audio.addEventListener("playing", () => { retry = 0; rescues = 0; set("on"); });
    // the stream never ends on its own: an end or error means the connection dropped
    audio.addEventListener("error", scheduleReconnect);
    audio.addEventListener("ended", scheduleReconnect);
  }
  set("connecting");
  follow({ phone: phoneId() });
  audio.src = streamUrl();
  lastTime = 0;
  movedAt = Date.now();
  watchdog ??= window.setInterval(watch, 1000);
  try {
    await audio.play();
  } catch (e) {
    if (mine !== attempt || state === "off") return; // replaced by a newer stream, or switched off
    if ((e as Error).name === "AbortError") return; // paused while connecting: LMS stopped this zone
    set((e as Error).name === "NotAllowedError" ? "needs-tap" : "error");
  }
}

export async function disconnect(): Promise<void> {
  localStorage.removeItem(ON_KEY);
  attempt++;
  window.clearTimeout(retryTimer);
  retryTimer = undefined;
  window.clearInterval(watchdog);
  watchdog = undefined;
  follow({ phone: null });
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    stream = 0;
    heardBefore = undefined;
  }
  set("off");
  await fetch(`/api/phone/${encodeURIComponent(phoneId())}/forget`, { method: "POST" }).catch(() => undefined);
}

// Follow LMS at once (whoever gave the command) instead of playing out what is still buffered:
// pause and resume the audio, and open the stream anew after a seek, a skip or another album.
onLive("cut", () => {
  if (!phoneActive()) return;
  hushed = false; // somebody chose music
  retry = 0;
  void connect();
});
onLive<{ mode?: string }>("mode", ({ mode }) => {
  wantsSound = mode === "play";
  if (mode !== "play") hushed = false; // it has arrived
  if (!audio || !audio.src || state === "off") return;
  if (hushed) { // the pause got lost on its way: the music must not start again by itself
    void api.transport(phoneId(), "pause", heard()).catch(() => undefined);
    return;
  }
  if ((mode === "pause" || mode === "stop") && !audio.paused) audio.pause();
  else if (mode === "play" && retryTimer !== undefined) {
    retry = 0; // the connection was lost meanwhile: do not wait for the next attempt
    void connect();
  } else if (mode === "play" && audio.paused && phoneActive()) {
    audio.play().catch((err: Error) => {
      if (err.name !== "AbortError") set(err.name === "NotAllowedError" ? "needs-tap" : "error");
    });
  }
});

/** A tap on pause silences this device at once; the server hears of it on its own way, if need be later. */
export function hush() {
  if (!phoneActive() || !audio) return;
  hushed = true;
  audio.pause();
}

/** A tap on play. If the pause never reached the server, it has nothing to resume: go on from here. */
export function unhush() {
  if (!hushed) return;
  hushed = false;
  if (wantsSound) void connect();
}

/** On app start: if the zone was on, try to resume (works when the browser allows it, else needs a tap). */
export function resumeIfWanted() {
  if (localStorage.getItem(ON_KEY) === "1" && state === "off") void connect();
}

export function usePhoneState(): PhoneState {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => state,
  );
}

/** The sound for this device is on its way for longer than a moment. */
export function usePhoneWaits(): boolean {
  const connecting = usePhoneState() === "connecting";
  const [waits, setWaits] = useState(false);
  useEffect(() => {
    if (!connecting) return;
    const t = window.setTimeout(() => setWaits(true), 700); // every skip connects anew, usually at once
    return () => {
      window.clearTimeout(t);
      setWaits(false);
    };
  }, [connecting]);
  return connecting && waits;
}
