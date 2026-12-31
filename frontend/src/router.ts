import { useEffect, useState, type Dispatch, type SetStateAction } from "react";

// Hash routing: works behind any static server and inside an installed PWA without
// server-side fallbacks.  #/album/lms/123  #/artist/5  #/search?q=…

export type Route =
  | { name: "now" }
  | { name: "home" }
  | { name: "library" }
  | { name: "later" }
  | { name: "activity"; tab: "played" | "added" }
  | { name: "favorites" }
  | { name: "settings" }
  | { name: "artists" }
  | { name: "playlists" }
  | { name: "playlist"; id: number }
  | { name: "discover" }
  | { name: "mix"; seedId: number }
  | { name: "stream-mix"; itemId: string; url: string; title: string; subtitle: string; image: string | null; kind: string }
  | { name: "tidal"; tab: string }
  | { name: "tidal-browse"; itemId: string; title: string }
  | { name: "search"; q: string }
  | { name: "album-lms"; id: number }
  | { name: "album"; id: number }
  | { name: "album-name"; artist: string; title: string }
  | { name: "tidal-album"; itemId: string; title: string; artist: string; url: string | null; image: string | null }
  | { name: "service-album"; source: string; service: string; node: string; title: string; artist: string; image: string | null }
  | { name: "artist"; id: number }
  | { name: "artist-lms"; id: number }
  | { name: "artist-name"; artistName: string; mbid: string | null }
  | { name: "label"; label: string }
  | { name: "genre"; tag: string }
  | { name: "offline" }
  | { name: "phone" }
  | { name: "radio"; source: string | null; node: string | null; title: string; q: string }
  | { name: "audiobooks" }
  | { name: "audiobook"; id: string }
  | { name: "podcasts" }
  | { name: "podcast"; id: number }
  | { name: "podcast-preview"; url: string; image: string | null }
  | { name: "notfound" };

export function parse(hash: string): Route {
  const [rawPath, rawQuery = ""] = hash.replace(/^#/, "").split("?");
  const path = rawPath || "/";
  const params = new URLSearchParams(rawQuery);
  const parts = path.split("/").filter(Boolean);
  const num = (s: string | undefined) => (s && /^\d+$/.test(s) ? Number(s) : null);

  switch (parts[0]) {
    case undefined:
      return { name: "now" };
    case "home":
      return { name: "home" };
    case "library":
      return { name: "library" };
    case "later":
      return { name: "later" };
    case "activity":
      return { name: "activity", tab: params.get("tab") === "added" ? "added" : "played" };
    case "favorites":
      return { name: "favorites" };
    case "settings":
      return { name: "settings" };
    case "artists":
      return { name: "artists" };
    case "playlists":
      return { name: "playlists" };
    case "playlist":
      return num(parts[1]) !== null ? { name: "playlist", id: num(parts[1])! } : { name: "playlists" };
    case "discover":
      return { name: "discover" };
    case "mix":
      if (num(parts[1]) !== null) return { name: "mix", seedId: num(parts[1])! };
      if (parts[1] === "tidal" && params.get("item") && params.get("url"))
        return {
          name: "stream-mix", itemId: params.get("item")!, url: params.get("url")!,
          title: params.get("title") ?? "", subtitle: params.get("artists") ?? "", image: params.get("image"),
          kind: params.get("kind") ?? "mix",
        };
      break;
    case "tidal":
      if (parts[1] === "browse" && params.get("item"))
        return { name: "tidal-browse", itemId: params.get("item")!, title: params.get("title") ?? "" };
      return { name: "tidal", tab: params.get("tab") ?? "news" };
    case "search":
      return { name: "search", q: params.get("q") ?? "" };
    case "phone":
      return { name: "phone" };
    case "offline":
      return { name: "offline" };
    case "audiobooks":
      return { name: "audiobooks" };
    case "audiobook":
      return parts[1] ? { name: "audiobook", id: parts[1] } : { name: "audiobooks" };
    case "podcasts":
      return { name: "podcasts" };
    case "podcast":
      if (num(parts[1]) !== null) return { name: "podcast", id: num(parts[1])! };
      if (params.get("url")) return { name: "podcast-preview", url: params.get("url")!, image: params.get("img") };
      break;
    case "radio":
      return { name: "radio", source: parts[1] ?? null, node: params.get("node"), title: params.get("title") ?? "", q: params.get("q") ?? "" };
    case "label":
      if (params.get("name")) return { name: "label", label: params.get("name")! };
      break;
    case "genre":
      if (params.get("tag")) return { name: "genre", tag: params.get("tag")! };
      break;
    case "album": {
      if (parts[1] === "lms" && num(parts[2]) !== null) return { name: "album-lms", id: num(parts[2])! };
      if (parts[1] === "by-name") return { name: "album-name", artist: params.get("artist") ?? "", title: params.get("title") ?? "" };
      if (parts[1] === "tidal")
        return {
          name: "tidal-album",
          itemId: params.get("item") ?? "",
          title: params.get("title") ?? "",
          artist: params.get("artist") ?? "",
          url: params.get("url"),
          image: params.get("image"),
        };
      if (parts[1] === "service" && params.get("source") && params.get("node"))
        return {
          name: "service-album",
          source: params.get("source")!,
          service: params.get("service") ?? params.get("source")!,
          node: params.get("node")!,
          title: params.get("title") ?? "",
          artist: params.get("artist") ?? "",
          image: params.get("image"),
        };
      if (num(parts[1]) !== null) return { name: "album", id: num(parts[1])! };
      break;
    }
    case "artist": {
      if (parts[1] === "lms" && num(parts[2]) !== null) return { name: "artist-lms", id: num(parts[2])! };
      if (parts[1] === "by-name" && params.get("name"))
        return { name: "artist-name", artistName: params.get("name")!, mbid: params.get("mbid") };
      if (num(parts[1]) !== null) return { name: "artist", id: num(parts[1])! };
      break;
    }
  }
  return { name: "notfound" };
}

export function href(path: string, params?: Record<string, string | number | null | undefined>): string {
  const query = params
    ? new URLSearchParams(
        Object.entries(params)
          .filter(([, v]) => v !== undefined && v !== null && v !== "")
          .map(([k, v]) => [k, String(v)]),
      ).toString()
    : "";
  return `#${path}${query ? `?${query}` : ""}`;
}

// Scroll position per history entry: a new page starts at the top, going back (button, gesture,
// "Zurück") lands where you were. Each entry gets a key in history.state; positions are kept in
// sessionStorage so they survive an update reload.
const POS_KEY = "audiobank:scroll";
let positions: Record<string, number> = {};
try {
  positions = JSON.parse(sessionStorage.getItem(POS_KEY) ?? "{}") as Record<string, number>;
} catch {
  positions = {};
}
// what stood near the top of the window: list heights are estimated until shown, the link is exact
interface Anchor { href: string; top: number }
const anchors: Record<string, Anchor> = {};
function anchorNow(): Anchor | null {
  const a = document.elementFromPoint(Math.min(100, window.innerWidth / 4), 140)?.closest<HTMLAnchorElement>("main a[href]");
  return a ? { href: a.getAttribute("href")!, top: a.getBoundingClientRect().top } : null;
}
let restoring = 0; // frame handle while a restore waits for the page to grow

function entryKey(): string | null {
  const s = history.state as { k?: string } | null;
  return s?.k ?? null;
}

function stampEntry(): string {
  const k = entryKey();
  if (k) return k;
  const fresh = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  history.replaceState({ ...(history.state as object | null), k: fresh }, "");
  return fresh;
}

function savePositions(): void {
  const keys = Object.keys(positions);
  if (keys.length > 200) for (const k of keys.slice(0, keys.length - 200)) delete positions[k];
  try {
    sessionStorage.setItem(POS_KEY, JSON.stringify(positions));
  } catch {
    /* private mode: positions only live in memory */
  }
}

function stopRestore(): void {
  if (restoring) cancelAnimationFrame(restoring);
  restoring = 0;
}

/** Scroll to y once the page is tall enough (its data loads after the route changes). Until then
 * the page stays where it is, never at the end of a half-loaded page; gives up after 10 s or as
 * soon as you scroll yourself. */
function restore(y: number, anchor?: Anchor): void {
  stopRestore();
  let settle = 12; // frames in which the anchor is put back exactly
  const align = () => {
    const near = [...document.querySelectorAll<HTMLAnchorElement>("main a[href]")]
      .filter((a) => a.getAttribute("href") === anchor!.href)
      .map((a) => a.getBoundingClientRect().top - anchor!.top)
      .sort((a, b) => Math.abs(a) - Math.abs(b))[0];
    if (near && Math.abs(near) > 1) window.scrollBy({ top: near });
    restoring = --settle > 0 ? requestAnimationFrame(align) : 0;
  };
  const until = performance.now() + 10000;
  const step = () => {
    const max = document.documentElement.scrollHeight - window.innerHeight;
    if (max >= y) {
      window.scrollTo({ top: y });
      restoring = anchor ? requestAnimationFrame(align) : 0;
    } else {
      restoring = performance.now() > until ? 0 : requestAnimationFrame(step);
    }
  };
  step();
}

let scrollSetup = false;
function setupScroll(): void {
  if (scrollSetup) return;
  scrollSetup = true;
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  stampEntry();
  let queued = false;
  window.addEventListener("scroll", () => {
    if (restoring || queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      const k = entryKey();
      if (k && !restoring) {
        positions[k] = Math.round(window.scrollY);
        const a = anchorNow();
        if (a) anchors[k] = a;
        else delete anchors[k];
        savePositions();
      }
    });
  }, { passive: true });
  for (const ev of ["wheel", "touchstart", "keydown", "mousedown"]) window.addEventListener(ev, stopRestore, { passive: true });
  const y = positions[entryKey() ?? ""];
  if (y) restore(y); // after a reload
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash));
  useEffect(() => {
    setupScroll();
    const onChange = () => {
      setRoute(parse(window.location.hash));
      const k = entryKey();
      if (k && positions[k]) {
        restore(positions[k], anchors[k]); // back or forward to a page you had scrolled
      } else {
        stopRestore();
        stampEntry();
        window.scrollTo({ top: 0 });
      }
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

// State of a page (open tab, filter, "Alle zeigen") that is still there when you come back to it.
const pageState = new Map<string, unknown>();
export function usePageState<T>(name: string, initial: T | (() => T)): [T, Dispatch<SetStateAction<T>>] {
  const [key] = useState(() => `${entryKey() ?? stampEntry()}|${name}`);
  const [value, setValue] = useState<T>(() =>
    pageState.has(key) ? (pageState.get(key) as T) : typeof initial === "function" ? (initial as () => T)() : initial);
  useEffect(() => {
    pageState.set(key, value);
    if (pageState.size > 400) pageState.delete(pageState.keys().next().value!);
  }, [key, value]);
  return [value, setValue];
}

/** Rewrites the address of the current page (search text) and keeps its place in the history. */
export function replaceAddress(to: string): void {
  history.replaceState(history.state, "", to);
}

/** Close something (search, suggestions) on a tap beside `el`: that tap only closes it, it does not
 * also open what lies underneath. Returns the cleanup for useEffect. */
export function closeOnTapOutside(el: () => HTMLElement | null, close: () => void): () => void {
  const swallow = (e: MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
  };
  const outside = (e: PointerEvent) => {
    const box = el();
    if (!box || box.contains(e.target as Node)) return;
    document.addEventListener("click", swallow, { capture: true, once: true });
    window.setTimeout(() => document.removeEventListener("click", swallow, true), 600); // no click came (scroll)
    close();
  };
  document.addEventListener("pointerdown", outside, true);
  return () => document.removeEventListener("pointerdown", outside, true);
}

/** Leave a page that no longer exists (e.g. an ended subscription): back to where you came from. */
export function goBack(fallback: string): void {
  if (history.length > 1 && entryKey()) history.back();
  else window.location.hash = fallback;
}
