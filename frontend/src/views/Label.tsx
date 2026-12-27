import { useState } from "react";
import { GridLoading, Problem } from "../components/States";
import type { LabelCatalog, LabelCatalogItem } from "../types";
import { api, coverUrl } from "../api";
import { AlbumCard, ArtistLinks, artistHref } from "../components/ArtistLink";
import { lmsAlbumMenu } from "../components/ActionMenu";
import { Cover } from "../components/Cover";
import { albumNote } from "../components/VersionBadge";
import { href, usePageState } from "../router";
import { useAsync } from "../state";

export const labelHref = (name: string) => href("/label", { name });

/** Everything you own from one record label (label as named by MusicBrainz). */
export function LabelView({ name }: { name: string }) {
  const { data, loading, error, reload } = useAsync((s) => api.labelAlbums(name, s), [name], `label-${name}`);
  const catalog = useAsync((s) => api.labelCatalog(name, s), [name], `label-catalog-${name}`);
  // owned albums whose own edition names another label (reissue, licence) but MusicBrainz lists here
  const shown = new Set((data ?? []).map((a) => norm(a.album)));
  const extra = (catalog.data?.items ?? []).filter((i) => i.owned && !shown.has(norm(i.title)));
  const count = (data?.length ?? 0) + extra.length;
  const artists = new Set([...(data ?? []).map((a) => norm(a.artist)), ...extra.map((i) => norm(i.artist_credit))]).size;
  return (
    <div className="page">
      <div className="kicker">Label</div>
      <h1 className="h-display">{name}</h1>
      {data && (
        <div className="meta">
          <span>{count === 1 ? "1 Album" : `${count} Alben`} in deiner Bibliothek</span>
          <span>{artists === 1 ? "1 Künstler" : `${artists} Künstler`}</span>
        </div>
      )}
      {error && !data && <Problem error={error} retry={reload} />}
      {loading && !data ? <div style={{ marginTop: 24 }}><GridLoading n={6} /></div> : data && (
        <div className="grid" style={{ marginTop: 24 }}>
          {data.map((a) => (
            <AlbumCard key={a.id} to={href(`/album/lms/${a.id}`)}
              cover={<Cover src={coverUrl(a.artwork_track_id, 400)} alt={a.album} />}
              title={a.album}
              artist={<ArtistLinks name={a.artist} lmsIds={a.artist_id} />}
              extra={albumNote(a)} menu={lmsAlbumMenu(a)} />
          ))}
          {extra.map((r) => <CatalogCard key={r.release_group_mbid} r={r} />)}
        </div>
      )}
      {data && count === 0 && <p className="muted">Von diesem Label ist nichts in deiner Bibliothek.</p>}
      <Catalog name={name} data={catalog.data} loading={catalog.loading} error={catalog.error} retry={catalog.reload} />
    </div>
  );
}

const TYPE_NAMES: Record<string, string> = {
  EP: "EP", Live: "Live", Compilation: "Compilation", Soundtrack: "Soundtrack", Remix: "Remix", Demo: "Demo",
};
const CATALOG_LIMIT = 24;

/** The rest of the label's catalogue (MusicBrainz): what you don't have yet. */
function Catalog({ name, data, loading, error, retry }: {
  name: string; data: LabelCatalog | null | undefined; loading: boolean; error: Error | null | undefined; retry: () => void;
}) {
  const [all, setAll] = usePageState("all", false);
  const missing = (data?.items ?? []).filter((i) => !i.owned);
  const visible = all ? missing : missing.slice(0, CATALOG_LIMIT);
  const mbUrl = data?.mbid
    ? `https://musicbrainz.org/label/${data.mbid}`
    : `https://musicbrainz.org/search?type=label&query=${encodeURIComponent(name)}`;
  return (
    <section>
      <h2 className="h-section">
        Nicht in deiner Bibliothek {missing.length > 0 && <span className="count">{missing.length}</span>}
      </h2>
      {loading && !data ? (
        <>
          <p className="small muted home-hint">Der Katalog wird geladen. Beim ersten Mal kann das etwas dauern.</p>
          <GridLoading n={6} />
        </>
      ) : error && !data ? (
        <Problem error={error} retry={retry} />
      ) : data && !data.mbid ? (
        <p className="muted">MusicBrainz kennt dieses Label nicht unter genau diesem Namen.</p>
      ) : missing.length === 0 ? (
        <p className="muted">Du hast alles, was von diesem Label bekannt ist.</p>
      ) : (
        <>
          <div className="grid">
            {visible.map((r) => <CatalogCard key={r.release_group_mbid} r={r} />)}
          </div>
          {missing.length > CATALOG_LIMIT && (
            <div className="btn-row" style={{ marginTop: 16 }}>
              <button className="btn" onClick={() => setAll((v) => !v)}>{all ? "Weniger" : `Alle ${missing.length} zeigen`}</button>
            </div>
          )}
        </>
      )}
      <p className="small muted" style={{ marginTop: 24 }}>
        Quelle: MusicBrainz, offizielle Alben und EPs.{" "}
        <a className="artist-link" href={mbUrl} target="_blank" rel="noreferrer">Label dort ansehen ↗</a>
      </p>
    </section>
  );
}

const norm = (s: string | null | undefined) =>
  (s ?? "").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^\p{L}\p{N}]+/gu, "");

function CatalogCard({ r }: { r: LabelCatalogItem }) {
  const types = [r.primary_type !== "Album" ? r.primary_type : null, ...r.secondary_types]
    .filter((t): t is string => !!t)
    .map((t) => TYPE_NAMES[t] ?? t);
  const to = r.lms_album_id
    ? href(`/album/lms/${r.lms_album_id}`)
    : href("/album/by-name", { artist: r.artist_credit || r.artist_name, title: r.title });
  return (
    <AlbumCard to={to}
      cover={<Cover src={`/api/covers/release-group/${r.release_group_mbid}`} alt={r.title} />}
      title={r.title}
      artist={<a className="artist-link"
        href={artistHref({ id: r.artist_id, name: r.artist_name, mbid: r.artist_mbid })}>{r.artist_credit || r.artist_name}</a>}
      extra={[r.date?.slice(0, 4), ...types].filter(Boolean).join(" · ") || undefined}
      menu={{ kind: "album", artist: r.artist_credit || r.artist_name, title: r.title, href: to,
        cover: `/api/covers/release-group/${r.release_group_mbid}`, year: r.date ? r.date.slice(0, 4) : null, lmsAlbumId: r.lms_album_id }} />
  );
}

/** Library tab: all labels you own albums from, by count or alphabetically. */
export function LabelList() {
  const { data, loading, error, reload } = useAsync((s) => api.labels(s), [], "labels");
  const [order, setOrder] = useState<"count" | "name">("count");
  if (loading && !data) return <div style={{ marginTop: 24 }}><GridLoading n={6} /></div>;
  if (!data) return <Problem error={error ?? ""} retry={reload} />;
  const labels = [...(data?.labels ?? [])];
  if (order === "name") labels.sort((a, b) => a.name.localeCompare(b.name, "de"));
  if (!labels.length) return <p className="muted" style={{ marginTop: 24 }}>Noch keine Labels bekannt.</p>;
  return (
    <div style={{ marginTop: 20 }}>
      <div className="small muted label-order">
        Sortiert nach{" "}
        <button className={`linklike ${order === "count" ? "on" : ""}`} onClick={() => setOrder("count")}>Anzahl</button>
        {" · "}
        <button className={`linklike ${order === "name" ? "on" : ""}`} onClick={() => setOrder("name")}>Name</button>
      </div>
      <ul className="label-list">
        {labels.map((l) => (
          <li key={l.name}>
            <a href={labelHref(l.name)}><span>{l.name}</span><span className="muted">{l.albums}</span></a>
          </li>
        ))}
      </ul>
    </div>
  );
}
