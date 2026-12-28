import { api, coverUrl, imageUrl } from "./api";

// Pictures for entries that only have a name: statistics and recommendations list artists and albums
// without an id when MusicBrainz does not know them (yet). First the own library, then TIDAL.

const STORE = "audiobank.pictures";
const DAY = 86400000;
const KEEP = 1000;
const NOBODY = /^(various( artists)?|unknown artist|verschiedene interpreten|diverse|va)$/i;

/** TIDAL's answers, kept on this device: a search there takes seconds. "" = nothing found. */
type Stored = Record<string, [path: string, at: number]>;

const asked = new Map<string, Promise<string | null>>();
let queue: Promise<unknown> = Promise.resolve();

/** Lyrion answers one request at a time: leave it room for playback. */
function inTurn<T>(job: () => Promise<T>): Promise<T> {
  const next = queue.then(job, job);
  queue = next.catch(() => undefined);
  return next;
}

function read(): Stored {
  try {
    return JSON.parse(localStorage.getItem(STORE) ?? "{}") as Stored;
  } catch {
    return {};
  }
}
function keep(key: string, path: string) {
  const all = Object.entries({ ...read(), [key]: [path, Date.now()] as [string, number] });
  try {
    localStorage.setItem(STORE, JSON.stringify(Object.fromEntries(all.sort((a, b) => b[1][1] - a[1][1]).slice(0, KEEP))));
  } catch { /* private mode or full: ask again next time */ }
}

/** A name without case, accents, spaces and punctuation, to compare spellings. */
export const plain = (s: string) => s.normalize("NFKD").toLowerCase().replace(/&/g, " and ").replace(/[^\p{L}\p{N}]+/gu, "");

/** "RAYE w/ The Heritage Orchestra" is known everywhere as RAYE. */
function names(credit: string): string[] {
  const lead = credit.split(/\s+(?:w\/|with|feat\.?|ft\.?|featuring)\s+/i)[0].trim();
  return lead && lead !== credit ? [credit, lead] : [credit];
}

async function fromTidal(key: string, ask: () => Promise<string | null>): Promise<string | null> {
  const known = read()[key];
  if (known && Date.now() - known[1] < (known[0] ? 30 : 1) * DAY) return imageUrl(known[0], 300);
  const path = await inTurn(ask);
  keep(key, path ?? "");
  return imageUrl(path, 300);
}

function answered<T extends { status: string }>(r: T): T {
  if (r.status !== "ok") throw new Error(r.status); // not a "no": ask again another time
  return r;
}

async function album(artist: string, title: string): Promise<string | null> {
  const credits = names(artist);
  const own = (await api.lmsAlbums({ q: title, limit: 20 }).catch(() => [])).find((a) =>
    a.artwork_track_id && plain(a.album) === plain(title) && credits.some((c) => plain(c) === plain(a.artist ?? "")));
  if (own) return coverUrl(own.artwork_track_id, 300);
  return fromTidal(`album ${plain(artist)} ${plain(title)}`, async () => {
    for (const c of credits) {
      const found = answered(await api.tidalFindAlbum(c, title)).album?.image;
      if (imageUrl(found)) return found ?? null;
    }
    return null;
  });
}

async function artist(name: string): Promise<string | null> {
  if (NOBODY.test(name.trim())) return null;
  return fromTidal(`artist ${plain(name)}`, async () => {
    for (const n of names(name)) {
      const same = answered(await api.suggestTidal(n.slice(0, 64))).artists.filter((a) => plain(a.name) === plain(n) && imageUrl(a.image));
      const hit = same.find((a) => a.name === n) ?? same[0];
      if (hit) return hit.image;
    }
    return null;
  });
}

/** A picture for this album, or for this artist when no album is given; null when there is none. */
export function lookUpPicture(name: string, title?: string | null): Promise<string | null> {
  const key = `${name}\n${title ?? ""}`;
  let answer = asked.get(key);
  if (!answer) {
    answer = title ? album(name, title) : artist(name);
    asked.set(key, answer);
    answer.catch(() => asked.delete(key));
  }
  return answer;
}
