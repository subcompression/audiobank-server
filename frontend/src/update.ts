/**
 * Picks up a new app build without a manual reload.
 *
 * index.html is served with no-cache and names the current bundle (/assets/index-<hash>.js and .css). Now and
 * then (every CHECK_MS, when the app comes back to the foreground, on navigation) it is fetched and
 * compared with the bundle this page runs. Any other build, newer or rolled back, is loaded at a quiet moment: when the app
 * returns to the foreground or the user moves to another page – never while offline audio plays
 * in this page, so the phone's offline playback is not cut off.
 */

const CHECK_MS = 4 * 60_000;
const MIN_GAP_MS = 60_000;
const BUNDLE = /\/assets\/index-[\w-]+\.(?:js|css)/g; // script and styles: a build may change only one of them

let lastCheck = 0;
let pending = false;

function bundleOf(text: string): string {
  return [...new Set(text.match(BUNDLE) ?? [])].sort().join(" ");
}

function currentBundle(): string {
  const files = Array.from(document.querySelectorAll<HTMLScriptElement | HTMLLinkElement>("script[src], link[rel=stylesheet]"));
  return bundleOf(files.map((f) => ("src" in f ? f.src : f.href)).join(" "));
}

async function check(): Promise<void> {
  if (pending || Date.now() - lastCheck < MIN_GAP_MS) return;
  lastCheck = Date.now();
  const mine = currentBundle();
  if (!mine) return; // dev server: no bundle names
  try {
    const res = await fetch("/", { cache: "no-store" });
    if (!res.ok) return;
    const live = bundleOf(await res.text());
    if (live && live !== mine) pending = true;
  } catch {
    // offline or server restarting: try again later
  }
}

function audioPlaying(): boolean {
  return Array.from(document.querySelectorAll("audio, video")).some((m) => !(m as HTMLMediaElement).paused);
}

function reloadIfPending(): void {
  if (pending && !audioPlaying()) window.location.reload();
}

export function watchForUpdates(): void {
  if (!import.meta.env.PROD) return;
  window.setInterval(check, CHECK_MS);
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible") return;
    await check();
    reloadIfPending();
  });
  window.addEventListener("hashchange", () => {
    reloadIfPending();
    void check();
  });
}
