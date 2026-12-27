import type { LmsAlbum } from "../types";

export const SOURCE_NAMES: Record<string, string> = { local: "Datei", tidal: "TIDAL", qobuz: "Qobuz", spotify: "Spotify" };

/** Last line of an album tile: the year, and where it comes from when that is not simply a file. */
export function albumNote(a: LmsAlbum): string | undefined {
  const n = a.versions?.length ?? 1;
  const from = n > 1 ? `${n} Versionen` : a.source && a.source !== "local" ? SOURCE_NAMES[a.source] ?? a.source : null;
  return [a.year || null, from].filter(Boolean).join(" · ") || undefined;
}

/** Append a page of grouped albums; a group split across two pages is merged into the first. */
export function mergeAlbumPages(prev: LmsAlbum[], page: LmsAlbum[]): LmsAlbum[] {
  const index = new Map(prev.map((a, i) => [a.group_key ?? `id:${a.id}`, i]));
  const out = [...prev];
  for (const a of page) {
    const i = index.get(a.group_key ?? `id:${a.id}`);
    if (i === undefined) {
      index.set(a.group_key ?? `id:${a.id}`, out.length);
      out.push(a);
    } else {
      const known = new Set((out[i].versions ?? []).map((v) => v.id));
      out[i] = { ...out[i], versions: [...(out[i].versions ?? []), ...(a.versions ?? []).filter((v) => !known.has(v.id))] };
    }
  }
  return out;
}
