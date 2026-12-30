// Everything the page follows on the server, in one event stream (backend: api/live.py).
// One, because Chrome holds back the sound for this device by 15 seconds when several streams are open
// and the connection seems slow to it (Tailscale, a dozing phone).

type LiveEvent = "zones" | "status" | "mode" | "cut";

interface Wanted {
  /** the zone overview */
  zones: boolean;
  /** what this player plays */
  zone: string | null;
  /** commands for this very device as a player */
  phone: string | null;
}

const wanted: Wanted = { zones: false, zone: null, phone: null };
const handlers = new Map<LiveEvent, Set<(data: unknown) => void>>();
const states = new Set<(ok: boolean) => void>();
let source: EventSource | null = null;
let sourceUrl = "";
let planned = false;
let heard = Date.now();

function url(): string {
  const q = new URLSearchParams();
  if (wanted.phone) q.set("phone", wanted.phone);
  if (wanted.zones) q.set("zones", "true");
  if (wanted.zone) q.set("zone", wanted.zone);
  return q.size ? `/api/live?${q}` : "";
}

function close() {
  source?.close();
  source = null;
  sourceUrl = "";
}

function open() {
  planned = false;
  const next = url();
  if (next === sourceUrl) return;
  close();
  if (!next) return;
  const es = new EventSource(next);
  source = es;
  heard = Date.now();
  sourceUrl = next;
  const tell = (ok: boolean) => es === source && states.forEach((fn) => fn(ok));
  for (const name of ["zones", "status", "mode", "cut"] as const) {
    es.addEventListener(name, (e) => {
      if (es !== source) return;
      heard = Date.now();
      tell(true);
      const data: unknown = JSON.parse((e as MessageEvent).data);
      handlers.get(name)?.forEach((fn) => fn(data));
    });
  }
  es.addEventListener("error", () => tell(false)); // the browser reconnects by itself
}

/** What to follow from now on; changes made together open one stream. */
export function follow(change: Partial<Wanted>) {
  Object.assign(wanted, change);
  if (planned) return;
  planned = true;
  queueMicrotask(open);
}

/** How long nothing has come. With `zones` or `zone` the server repeats itself every 10 seconds. */
export function silence(): number {
  return source ? Date.now() - heard : 0;
}

/** The stream may hang without an error, after a change of network: open it anew. */
export function reopen() {
  close();
  open();
}

export function onLive<T>(event: LiveEvent, fn: (data: T) => void): () => void {
  const set = handlers.get(event) ?? new Set();
  handlers.set(event, set.add(fn as (data: unknown) => void));
  return () => void set.delete(fn as (data: unknown) => void);
}

/** true with every message, false when the stream breaks off or the server reports a problem. */
export function onLiveState(fn: (ok: boolean) => void): () => void {
  states.add(fn);
  return () => void states.delete(fn);
}

// the browser may keep a page you left in memory, connections included: let go of them
window.addEventListener("pagehide", close);
window.addEventListener("pageshow", (e) => e.persisted && open());
