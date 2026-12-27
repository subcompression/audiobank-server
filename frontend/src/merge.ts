import { plain } from "./lookup";

/** ListenBrainz counts plays it could match with MusicBrainz apart from those it could not, so one
 *  artist or album can be listed twice: with an id and without. Adds such pairs up and sorts again.
 *  Two different ids under one name are different artists or albums: then nothing is merged. */
export function mergeSame<T extends { listen_count: number }>(
  items: T[], name: (item: T) => (string | null | undefined)[], id: (item: T) => string | null | undefined,
): T[] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const key = name(item).map((n) => plain(n ?? "") || (n ?? "")).join("\n");
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  const out = [...groups.values()].flatMap((same) => {
    if (same.length === 1 || new Set(same.map(id).filter(Boolean)).size > 1) return same;
    const main = same.find((i) => id(i)) ?? same[0];
    return [{ ...main, listen_count: same.reduce((n, i) => n + i.listen_count, 0) }];
  });
  return out.sort((a, b) => b.listen_count - a.listen_count);
}
