import { useState } from "react";
import { GridLoading, Problem } from "../components/States";
import { api, imageUrl } from "../api";
import { Row, artistHref } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { Img } from "../components/Img";
import { Toast } from "../components/Toast";
import { TileRow } from "../components/TileRow";
import { href } from "../router";
import { useAsync, useZone } from "../state";
import type { TidalCard, TidalSection } from "../types";

// The TIDAL page of the burger menu: TIDAL's own feed, discovery, playlists and your collection,
// read from the TIDAL plugin in Lyrion (see backend/app/lms/tidal_pages.py).

const TABS: { id: string; label: string }[] = [
  { id: "news", label: "Neuigkeiten" },
  { id: "discover", label: "Entdecken" },
  { id: "playlists", label: "Playlists" },
  { id: "collection", label: "Meine Sammlung" },
];

/** Where tapping a TIDAL item leads: album page, mix/playlist page, artist page or the folder. */
function cardHref(c: TidalCard): string | null {
  switch (c.kind) {
    case "album":
      return href("/album/tidal", { item: c.item_id, title: c.title, artist: c.subtitle ?? "", url: c.url, image: c.image });
    case "playlist":
    case "mix":
      return href("/mix/tidal", { item: c.item_id, url: c.url, title: c.title, artists: c.subtitle, image: c.image, kind: c.kind });
    case "artist":
      return artistHref({ name: c.title });
    case "track":
      return null;
    default:
      return href("/tidal/browse", { item: c.item_id, title: c.title });
  }
}

function usePlay() {
  const { zoneId } = useZone();
  const [msg, setMsg] = useState<string | null>(null);
  const play = async (c: TidalCard) => {
    if (!zoneId) setMsg("Wähle zuerst einen Lautsprecher");
    else {
      try {
        await api.playTidal(zoneId, "play", { url: c.url, item_id: c.item_id });
        setMsg(`${c.title} läuft`);
      } catch (e) {
        setMsg((e as Error).message);
      }
    }
    window.setTimeout(() => setMsg(null), 3000);
  };
  return { play, msg };
}

function Card({ c, onPlay }: { c: TidalCard; onPlay: (c: TidalCard) => void }) {
  const to = cardHref(c);
  const img = imageUrl(c.image, 400);
  const body = (
    <>
      <Cover src={img} alt="" />
      <div className="t">{c.title}</div>
      {c.subtitle && <div className="s">{c.subtitle}</div>}
    </>
  );
  const playable = c.kind === "playlist" || c.kind === "mix" || c.kind === "album" || c.kind === "track";
  return (
    <div className="later-tile">
      {to ? <a className="card mix-card" href={to}>{body}</a>
        : <button type="button" className="card mix-card tidal-track" onClick={() => onPlay(c)}>{body}</button>}
      {playable && <button className="pod-play" onClick={() => onPlay(c)} aria-label={`${c.title} abspielen`}>►</button>}
    </div>
  );
}

function ArtistCircle({ c }: { c: TidalCard }) {
  const img = imageUrl(c.image, 300);
  return (
    <a className="artist-round" href={artistHref({ name: c.title })}>
      <span className="round-photo">
        <Img src={img} />
        <span className="initials" aria-hidden>{c.title.slice(0, 2).toUpperCase()}</span>
      </span>
      <span className="t">{c.title}</span>
    </a>
  );
}

/** Sections shown on a quiet surface, with a short title of their own. Matched on TIDAL's headings;
 * `top` moves the band right under the tabs, the others stay where TIDAL puts them. */
type Highlight = { pick: RegExp; label: string; top?: boolean };
const HIGHLIGHTS: Record<string, Highlight[]> = {
  news: [
    { pick: /neue alben.*für dich|new album/i, label: "Neue Alben", top: true },
    { pick: /lieblingsk(ü|u)nstler|favou?rite artists/i, label: "Deine Lieblingskünstler" },
    { pick: /neue titel|new track/i, label: "Neue Titel" },
  ],
  discover: [{ pick: /^neu: alben|^new: albums/i, label: "Neue Alben", top: true }],
  playlists: [{ pick: /meine playlists|my playlists/i, label: "Meine Playlists", top: true }],
  collection: [{ pick: /lieblingsalben|favou?rite albums/i, label: "Lieblingsalben", top: true }],
};

function Section({ s, onPlay, more, band }: {
  s: TidalSection; onPlay: (c: TidalCard) => void; more?: string; band?: string;
}) {
  const moreHref = more ?? href("/tidal/browse", { item: s.item_id, title: s.title });
  const body = (
    <>
      {s.layout === "tiles" ? (
        <TileRow name={`tidal-${s.item_id}-${s.title}`} className="row-scroll tidal-tiles">
          {s.items.map((c) => (
            <a key={c.item_id} className="tidal-tile" href={href("/tidal/browse", { item: c.item_id, title: c.title })}>{c.title}</a>
          ))}
        </TileRow>
      ) : s.layout === "artists" ? (
        <TileRow name={`tidal-${s.item_id}-${s.title}`} fold={false} className="row-scroll artist-row">{s.items.map((c) => <ArtistCircle key={c.item_id} c={c} />)}</TileRow>
      ) : (
        <TileRow name={`tidal-${s.item_id}-${s.title}`} fold={false} className="row-scroll mix-row">{s.items.map((c) => <Card key={c.item_id} c={c} onPlay={onPlay} />)}</TileRow>
      )}
    </>
  );
  if (band !== undefined) {
    return (
      <aside className="band band-albums tidal-band">
        <div className="band-inner">
          <div className="sec-head">
            <h2 className="h-section">{band || s.title}</h2>
            <a className="artist-link" href={moreHref}>Alle ansehen</a>
          </div>
          {body}
        </div>
      </aside>
    );
  }
  return (
    <section>
      <div className="sec-head">
        <h2 className="h-section">{s.title}</h2>
        {s.layout !== "tiles" && <a className="artist-link" href={moreHref}>Alle ansehen</a>}
      </div>
      {body}
    </section>
  );
}

export function TidalView({ tab }: { tab: string }) {
  const current = TABS.some((t) => t.id === tab) ? tab : "news";
  const { data, error, loading, reload } = useAsync((s) => api.tidalPage(current, s), [current], `tidal-page-${current}`);
  const { play, msg } = usePlay();
  const sections = data?.status === "ok" ? data.sections : [];
  // each highlight takes the first matching section with something in it
  const bands = new Map<TidalSection, Highlight>();
  for (const h of HIGHLIGHTS[current]) {
    const s = sections.find((x) => !bands.has(x) && x.items.length > 0 && x.layout !== "tiles" && h.pick.test(x.title));
    if (s) bands.set(s, h);
  }
  const top = sections.filter((s) => bands.get(s)?.top);
  const ordered = [...top, ...sections.filter((s) => !top.includes(s))];
  return (
    <div className="page">
      <h1 className="h-display">TIDAL</h1>
      <div className="tabs-line tidal-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={current === t.id} className={current === t.id ? "on" : ""}
            onClick={() => window.location.replace(href("/tidal", { tab: t.id }))}>{t.label}</button>
        ))}
      </div>
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading />}
      {data && data.status !== "ok" && <p className="muted">TIDAL ist noch nicht eingerichtet.</p>}
      {ordered.map((s) => <Section key={s.item_id + s.title} s={s} onPlay={play} band={bands.get(s)?.label} />)}
      <Toast msg={msg} />
    </div>
  );
}

/** One TIDAL folder in full ("Mehr", a genre, a mood …). */
export function TidalBrowseView({ itemId, title }: { itemId: string; title: string }) {
  const { data, error, loading, reload } = useAsync((s) => api.tidalBrowse(itemId, s), [itemId], `tidal-browse-${itemId}`);
  const { play, msg } = usePlay();
  const artists = /interpret|künstler|kunstler|artist/i.test(title);
  const items: TidalCard[] = (data?.items ?? []).map((i) => ({ ...i, kind: kindOf(i, artists) }));
  const tracks = items.filter((c) => c.kind === "track");
  const rest = items.filter((c) => c.kind !== "track");
  const folders = rest.length > 0 && rest.every((c) => c.kind === "folder" && !c.image);
  return (
    <div className="page">
      <div className="kicker">TIDAL</div>
      <h1 className="h-display">{title}</h1>
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data && <GridLoading />}
      {folders ? (
        // a genre or mood: Wiedergabelisten / Alben / Titel shown as rows right away
        rest.map((c) => <FolderRow key={c.item_id} folder={c} title={`${title}: ${c.title}`} label={c.title} onPlay={play} />)
      ) : rest.length > 0 && (
        <div className="grid tidal-grid">
          {rest.map((c) => c.kind === "artist" ? <ArtistCircle key={c.item_id} c={c} /> : <Card key={c.item_id} c={c} onPlay={play} />)}
        </div>
      )}
      {tracks.length > 0 && (
        <ul className="list">
          {tracks.map((t) => (
            <li key={t.item_id}>
              <Row onActivate={() => play(t)}>
                <span className="thumb"><Cover src={imageUrl(t.image, 100)} alt="" /></span>
                <span className="main">
                  <div className="ti">{t.title}</div>
                  {t.subtitle && <div className="su">{t.subtitle}</div>}
                </span>
                <span className="r" />
              </Row>
            </li>
          ))}
        </ul>
      )}
      <Toast msg={msg} />
    </div>
  );
}

/** One sub-folder as a row of its first items, with "Mehr" for all of them. */
function FolderRow({ folder, title, label, onPlay }: { folder: TidalCard; title: string; label: string; onPlay: (c: TidalCard) => void }) {
  const { data } = useAsync((s) => api.tidalBrowse(folder.item_id, s), [folder.item_id], `tidal-browse-${folder.item_id}`);
  const artists = /interpret|künstler|kunstler|artist/i.test(label);
  const items = (data?.items ?? []).slice(0, 15).map((i) => ({ ...i, kind: kindOf(i, artists) }));
  if (data && !items.length) return null;
  return (
    <Section s={{ title: label, item_id: folder.item_id, layout: artists ? "artists" : "cards", items }} onPlay={onPlay}
      more={href("/tidal/browse", { item: folder.item_id, title })} />
  );
}

function kindOf(i: { url: string | null; type: string | null; image: string | null }, artists: boolean): TidalCard["kind"] {
  const url = i.url ?? "";
  for (const k of ["album", "playlist", "mix", "artist"] as const) if (url.startsWith(`tidal://${k}:`)) return k;
  if (i.type === "audio") return "track";
  if (i.type === "outline" && (artists || i.image)) return artists ? "artist" : "folder";
  return "folder";
}
