import { useEffect, useState } from "react";
import { api } from "../api";
import { ACCOLADES, SOURCE_NAMES, dateRange, reviewScore, roleName } from "../format";
import { href } from "../router";
import { ArtistImg } from "./ArtistImg";
import { More } from "./More";
import type { AlbumView, CreditEntry, Review, SourceStatus } from "../types";

export function ReviewCard({ r }: { r: Review }) {
  const score = reviewScore(r);
  const year = r.published_at ? new Date(r.published_at).getFullYear() : null;
  return (
    <article className="review">
      <div className="top">
        <span className="src">{SOURCE_NAMES[r.source] ?? r.source}</span>
        {r.accolade && <b>{ACCOLADES[r.accolade] ?? r.accolade}</b>}
      </div>
      {score && (
        <div>
          <span className="score">{score.value}<small>{score.scale}</small></span>
          {score.stars != null && <div className="stars" aria-hidden>{stars(score.stars)}</div>}
        </div>
      )}
      {r.ratings && r.ratings.length > 0 && (
        <ul className="press-ratings" aria-label="Bewertungen der Fachpresse">
          {r.ratings.map((x) => (
            <li key={x.source}>
              <span className="who">{x.source}</span>
              <span className="what">{ratingText(x)}</span>
            </li>
          ))}
        </ul>
      )}
      {r.excerpt && (r.source === "wikipedia"
        ? <More name={r.source} className="wiki-reception">{r.excerpt.split("\n\n").map((p, i) => <p key={i}>{p}</p>)}</More>
        : <More name={r.source}><blockquote>{r.excerpt}</blockquote></More>)}
      <div className="by">
        {[r.author, year].filter(Boolean).join(", ")}
        {r.url && (
          <>
            {(r.author || year) && " · "}
            <a href={r.url} target="_blank" rel="noreferrer noopener">
              {r.source === "wikipedia" ? "Artikel lesen ↗" : "Rezension lesen ↗"}
            </a>
            {r.source === "wikipedia" && <span className="muted"> · Text gekürzt, <a href="https://creativecommons.org/licenses/by-sa/4.0/deed.de" target="_blank" rel="noreferrer noopener">CC BY-SA 4.0</a></span>}
          </>
        )}
      </div>
    </article>
  );
}

function ratingText(x: { score?: number; max?: number; text?: string }): string {
  if (x.score == null || x.max == null) return x.text ?? "";
  if (x.max === 5) return stars(x.score);
  return `${String(x.score).replace(".", ",")} / ${x.max}`;
}

function stars(n: number): string {
  const full = Math.floor(n);
  const half = n - full >= 0.5;
  return "★".repeat(full) + (half ? "½" : "") + "☆".repeat(Math.max(0, 5 - full - (half ? 1 : 0)));
}

export function Reviews({ album }: { album: AlbumView }) {
  if (!album.reviews.length) return null;
  return (
    <section>
      <h2 className="h-section">Rezensionen</h2>
      <div className="reviews">
        {album.reviews.map((r) => <ReviewCard key={r.source} r={r} />)}
      </div>
    </section>
  );
}

/** Credits grouped by role. Each person links to their artist page (other albums, "appears on"). */
export function Credits({ credits, limitRoles }: { credits: CreditEntry[]; limitRoles?: string[] }) {
  const list = limitRoles ? credits.filter((c) => limitRoles.includes(c.role)) : credits;
  if (!list.length) return null;
  const groups = new Map<string, CreditEntry[]>();
  for (const c of list) groups.set(c.role, [...(groups.get(c.role) ?? []), c]);

  return (
    <div className="credits">
      {[...groups.entries()].map(([role, entries]) => (
        <div key={role} className="credit-group">
          <h4>{roleName(role)}</h4>
          {mergePeople(entries).map((c) => (
            <div key={`${c.artist.id}-${c.role}`} className="credit">
              <a href={href(`/artist/${c.artist.id}`)}>{c.artist.name}</a>
              <span className="det">{c.detail}</span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

const INSTRUMENTS: Record<string, string> = {
  guitar: "Gitarre", "electric guitar": "E-Gitarre", "acoustic guitar": "Akustikgitarre", "bass guitar": "Bass",
  "electric bass guitar": "E-Bass", bass: "Bass", "double bass": "Kontrabass", drums: "Schlagzeug",
  "drums (drum set)": "Schlagzeug", "drum machine": "Drumcomputer", percussion: "Perkussion", piano: "Klavier",
  "electric piano": "E-Piano", keyboard: "Keyboard", keyboards: "Keyboards", organ: "Orgel", "hammond organ": "Hammondorgel",
  synthesizer: "Synthesizer", "bass synthesizer": "Bass-Synthesizer", violin: "Violine", viola: "Bratsche", cello: "Cello",
  strings: "Streicher", trumpet: "Trompete", trombone: "Posaune", saxophone: "Saxophon", "tenor saxophone": "Tenorsaxophon",
  "alto saxophone": "Altsaxophon", clarinet: "Klarinette", flute: "Flöte", harmonica: "Mundharmonika", harp: "Harfe",
  banjo: "Banjo", mandolin: "Mandoline", "pedal steel guitar": "Pedal Steel", glockenspiel: "Glockenspiel",
  vibraphone: "Vibraphon", "horn": "Horn", "french horn": "Waldhorn", ukulele: "Ukulele", accordion: "Akkordeon",
  "background vocals": "Hintergrundgesang", "lead vocals": "Gesang", vocals: "Gesang", "spoken vocals": "Sprechstimme",
  "choir vocals": "Chor", writer: "", strings_arr: "Streicher",
};

function creditLabel(c: CreditEntry): string {
  const d = c.role_detail?.toLowerCase().trim();
  if (c.role === "instrument") return d ? INSTRUMENTS[d] ?? c.role_detail! : roleName(c.role);
  if (c.role === "vocal") return d ? INSTRUMENTS[d] ?? c.role_detail! : "Gesang";
  if (c.role === "arranger" && d) return `Arrangement (${INSTRUMENTS[d] ?? c.role_detail})`;
  return roleName(c.role);
}

/** Roon-style "Mitwirkende": one card per person with photo, all their roles, and on which tracks. */
function onAll(tracks: Map<number, Set<number>>, total: number | null | undefined): boolean {
  if (!total) return false;
  let n = 0;
  for (const s of tracks.values()) n += s.size;
  return n >= total;
}

/** Asks the server to look up everyone's Wikipedia photo, then asks again while some are pending. */
function usePeoplePhotos(albumId: number | null | undefined): { withImage: Set<number>; pending: Set<number> } {
  const [state, setState] = useState<{ withImage: Set<number>; pending: Set<number> }>(
    { withImage: new Set(), pending: new Set() });
  useEffect(() => {
    if (albumId == null) return;
    let stop = false;
    let timer: number | undefined;
    let round = 0;
    const ask = async () => {
      try {
        const r = await api.albumPeople(albumId);
        if (stop) return;
        setState({ withImage: new Set(r.with_image), pending: new Set(r.pending) });
        if (r.pending.length && ++round < 30) timer = window.setTimeout(ask, 5000);
      } catch {
        /* photos are a nicety: initials stay */
      }
    };
    ask();
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [albumId]);
  return state;
}

export function CreditPeople({ credits, mainArtistIds = [], totalTracks, albumId }: {
  credits: CreditEntry[]; mainArtistIds?: number[]; totalTracks?: number | null; albumId?: number | null;
}) {
  const photos = usePeoplePhotos(credits.length ? albumId : null);
  if (!credits.length) return <p className="muted">Keine Mitwirkenden bekannt.</p>;
  type Person = { artist: CreditEntry["artist"]; roles: string[]; tracks: Map<number, Set<number>>; wide: boolean };
  const people = new Map<number, Person>();
  for (const c of credits) {
    const p: Person = people.get(c.artist.id) ?? { artist: c.artist, roles: [], tracks: new Map(), wide: false };
    const label = creditLabel(c);
    if (label && !p.roles.includes(label)) p.roles.push(label);
    if (c.release_wide || !c.tracks.length) p.wide = true;
    for (const t of c.tracks) {
      const disc = t.disc ?? 1;
      if (!p.tracks.has(disc)) p.tracks.set(disc, new Set());
      p.tracks.get(disc)!.add(t.track);
    }
    people.set(c.artist.id, p);
  }
  const list = [...people.values()].sort((a, b) =>
    Number(mainArtistIds.includes(b.artist.id)) - Number(mainArtistIds.includes(a.artist.id)) || b.roles.length - a.roles.length);

  return (
    <div className="people">
      {list.map((p) => (
        <a key={p.artist.id} className="person" href={href(`/artist/${p.artist.id}`)}>
          <PersonPhoto id={p.artist.id} name={p.artist.name}
            has={photos.withImage.has(p.artist.id)} loading={photos.pending.has(p.artist.id)} />
          <span className="name">{p.artist.name}</span>
          <span className="roles">{p.roles.join(", ")}</span>
          {!p.wide && p.tracks.size > 0 && !onAll(p.tracks, totalTracks) && (
            <span className="on">Titel {formatTracks(p.tracks)}</span>
          )}
        </a>
      ))}
    </div>
  );
}

/** When MusicBrainz knows no credits: the composers from the user's own file tags, and a word on why
 *  there is not more. */
export function FileCredits({ tracks, releaseGroup }: {
  tracks: { composer: string | null; tracknum: number | null; disc: number | null }[] | null;
  releaseGroup: string | null;
}) {
  const people = new Map<string, Map<number, Set<number>>>();
  for (const t of tracks ?? []) {
    for (const name of (t.composer ?? "").split(/\s*(?:,|;|\/|&| and | und )\s*/).map((s) => s.trim()).filter(Boolean)) {
      const byDisc = people.get(name) ?? new Map<number, Set<number>>();
      const disc = t.disc ?? 1;
      if (!byDisc.has(disc)) byDisc.set(disc, new Set());
      if (t.tracknum != null) byDisc.get(disc)!.add(t.tracknum);
      people.set(name, byDisc);
    }
  }
  const total = tracks?.length ?? 0;
  const mbLink = releaseGroup ? `https://musicbrainz.org/release-group/${releaseGroup}` : null;
  return (
    <>
      {people.size > 0 && (
        <div className="people">
          {[...people.entries()].map(([name, byDisc]) => (
            <a key={name} className="person" href={href("/artist/by-name", { name })}>
              <PersonPhoto id={0} name={name} has={false} loading={false} />
              <span className="name">{name}</span>
              <span className="roles">Komposition</span>
              {!onAll(byDisc, total) && <span className="on">Titel {formatTracks(byDisc)}</span>}
            </a>
          ))}
        </div>
      )}
      <p className="muted small" style={{ marginTop: 16 }}>
        {people.size > 0 ? "Quelle: Angaben in deinen Dateien." : "Zu diesem Album sind keine Mitwirkenden bekannt."}
        {mbLink && <> <a className="artist-link" href={mbLink} target="_blank" rel="noreferrer noopener">Bei MusicBrainz ergänzen ↗</a></>}
      </p>
    </>
  );
}

/** the artist's Wikimedia photo (cached by the server); initials when there is none */
function PersonPhoto({ id, name, has, loading }: { id: number; name: string; has: boolean; loading: boolean }) {
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <span className={`photo${loading ? " loading" : ""}`}>
      {loading ? <span className="initials" aria-hidden>{initials}</span>
        : <ArtistImg name={name} src={has ? `/api/artists/${id}/image` : null} fallback={<span className="initials" aria-hidden>{initials}</span>} />}
    </span>
  );
}

/** one line per person and role: "Gitarre, Bass · 1–3, 7" */
function mergePeople(entries: CreditEntry[]) {
  const byPerson = new Map<number, { artist: CreditEntry["artist"]; role: string; details: Set<string>; tracks: Map<number, Set<number>>; wide: boolean }>();
  for (const e of entries) {
    const p = byPerson.get(e.artist.id) ?? { artist: e.artist, role: e.role, details: new Set(), tracks: new Map(), wide: false };
    if (e.role_detail) p.details.add(e.role_detail);
    if (e.release_wide) p.wide = true;
    for (const t of e.tracks) {
      const disc = t.disc ?? 1;
      if (!p.tracks.has(disc)) p.tracks.set(disc, new Set());
      p.tracks.get(disc)!.add(t.track);
    }
    byPerson.set(e.artist.id, p);
  }
  return [...byPerson.values()].map((p) => ({
    artist: p.artist,
    role: p.role,
    detail: [
      [...p.details].join(", "),
      p.wide || !p.tracks.size ? "" : `Titel ${formatTracks(p.tracks)}`,
    ].filter(Boolean).join(" · "),
  }));
}

/** {1: [1,2,3,5]} → "1–3, 5"; several discs → "CD 1: 1–3 · CD 2: 4" */
function formatTracks(byDisc: Map<number, Set<number>>): string {
  const discs = [...byDisc.keys()].sort((a, b) => a - b);
  if (discs.length === 1) return ranges([...byDisc.get(discs[0])!]);
  return discs.map((d) => `CD ${d}: ${ranges([...byDisc.get(d)!])}`).join(" · ");
}

function ranges(tracks: number[]): string {
  const nums = [...tracks].sort((a, b) => a - b);
  const parts: string[] = [];
  for (let i = 0; i < nums.length; ) {
    let j = i;
    while (j + 1 < nums.length && nums[j + 1] === nums[j] + 1) j++;
    parts.push(j - i >= 2 ? `${nums[i]}–${nums[j]}` : nums.slice(i, j + 1).join(", "));
    i = j + 1;
  }
  return parts.join(", ");
}

export function Studios({ album }: { album: AlbumView }) {
  if (!album.studios.length) return null;
  return (
    <section>
      <h2 className="h-section">Aufnahmeorte</h2>
      <ul className="studios">
        {album.studios.map((s, i) => (
          <li key={`${s.name}-${i}`}>
            <span>{s.name}{s.role && <span className="muted small"> · {studioRole(s.role)}</span>}</span>
            <span className="d">{dateRange(s.begin, s.end)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function studioRole(role: string): string {
  return ({ "recorded at": "Aufnahme", "mixed at": "Mischung", "mastered at": "Mastering", "recording location": "Aufnahme" } as Record<string, string>)[role] ?? role;
}

/** Where the texts and credits of a page come from; what is still being looked up or did not answer. */
export function SourceLine({ sources }: { sources: Record<string, SourceStatus> }) {
  const names = (wanted: (s: string) => boolean) =>
    [...new Set(Object.entries(sources).filter(([, s]) => wanted(s.status)).map(([k]) => SOURCE_NAMES[k] ?? k))].join(", ");
  const ok = names((s) => s === "ok");
  const failed = names((s) => s === "error" || s === "rate_limited");
  const pending = names((s) => s === "pending");
  if (!ok && !failed && !pending) return null;
  return (
    <div className="sources small">
      {ok && <span>Quellen: {ok}</span>}
      {pending && <span role="status">Wird noch geladen: {pending}</span>}
      {failed && <span>Gerade nicht erreichbar: {failed}</span>}
    </div>
  );
}

export function Skeleton({ h = 18, w = "100%" }: { h?: number; w?: number | string }) {
  return <div className="skeleton" style={{ height: h, width: w, margin: "8px 0" }} />;
}
