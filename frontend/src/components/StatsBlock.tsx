import { useState } from "react";
import { api } from "../api";
import { number } from "../format";
import { Problem } from "./States";
import { mergeSame } from "../merge";
import { TileRow } from "./TileRow";
import { href, usePageState } from "../router";
import { useAsync } from "../state";
import type { MyStats, StatsActivity } from "../types";
import { AlbumCard, ArtistLinks, artistHref } from "./ArtistLink";
import { Cover } from "./Cover";
import { Skeleton } from "./Editorial";

const RANGES: [string, string][] = [["this_week", "Woche"], ["this_month", "Monat"], ["this_year", "Jahr"], ["all_time", "Gesamt"]];
const HEADLINE: Record<string, string> = {
  this_week: "diese Woche", this_month: "diesen Monat", this_year: "dieses Jahr", all_time: "insgesamt",
};
const PREVIOUS: Record<string, string> = { this_week: "Vorwoche", this_month: "Vormonat", this_year: "Vorjahr" };
const WEEKDAYS = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
const MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
const MONTHS_LONG = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

/** "Deine Statistik" on the home page, in the spirit of Roon's listening stats. */
export function StatsBlock() {
  const [range, setRange] = usePageState("stats", "this_week");
  const { data, loading, error, reload } = useAsync((s) => api.myStats(range, s), [range], `stats-${range}`);

  return (
    <section className="my-stats">
      <h2 className="h-section">Deine Statistik</h2>
      <div className="seg" role="tablist" style={{ marginTop: 0, marginBottom: 16 }}>
        {RANGES.map(([k, label]) => (
          <button key={k} className={k === range ? "on" : ""} onClick={() => setRange(k)} role="tab" aria-selected={k === range}>{label}</button>
        ))}
      </div>
      {loading && !data ? (
        <Skeleton h={260} />
      ) : error && !data ? (
        <Problem error={error} retry={reload} />
      ) : !data || data.empty ? (
        <p className="muted">Sobald du Musik hörst, entsteht hier deine Statistik. {setupHint}</p>
      ) : (
        <StatsBody data={data} range={range} />
      )}
    </section>
  );
}

const setupHint = (
  <>Deinen früheren Hörverlauf kannst du dazunehmen: <a className="artist-link" href="#/settings">Einstellungen, Technische Angaben</a>.</>
);

function StatsBody({ data, range }: { data: MyStats; range: string }) {
  const act = data.activity;
  const artists = mergeSame(data.artists ?? [], (a) => [a.name], (a) => a.mbid);
  const albums = mergeSame(data.albums ?? [], (r) => [r.artist_credit, r.title], (r) => r.release_group_mbid);
  const tracks = mergeSame(data.tracks ?? [], (t) => [t.artist, t.title, t.album], (t) => t.release_mbid);
  const genres = data.genres ?? [];
  const nothing = !act?.total && artists.length === 0;

  return (
    <>
      {nothing ? (
        <p className="muted">
          {data.source === "listenbrainz" && !data.live
            ? "Für diesen Zeitraum gibt es noch keine Zahlen. ListenBrainz berechnet sie einmal am Tag."
            : "In diesem Zeitraum hast du noch nichts gehört."}
        </p>
      ) : (
        <>
          <div className="stats-hero">
            <Headline act={act} range={range} totalArtists={data.total_artists} />
            {act && act.buckets.length > 1 && <ActivityChart act={act} />}
          </div>

          {artists.length > 0 && (
            <>
              <h3 className="kicker stats-kicker">Top-Künstler</h3>
              <TileRow name="top-artists">
                {artists.map((a, i) => (
                  <AlbumCard key={a.mbid ?? a.name}
                    to={a.artist ? href(`/artist/${a.artist.id}`) : artistHref({ name: a.name, mbid: a.mbid })}
                    cover={<Cover src={a.cover} alt={a.name} artist={a.name}
                      also={a.artist ? `/api/artists/${a.artist.id}/image` : null} />}
                    title={`${i + 1}. ${a.name}`}
                    extra={plays(a.listen_count)} />
                ))}
              </TileRow>
            </>
          )}

          {albums.length > 0 && (
            <>
              <h3 className="kicker stats-kicker">Top-Alben</h3>
              <TileRow name="top-albums">
                {albums.map((r, i) => (
                  <AlbumCard key={`${r.release_group_mbid ?? r.title}-${i}`}
                    to={r.album?.lms_album_id ? href(`/album/lms/${r.album.lms_album_id}`)
                      : r.album?.id ? href(`/album/${r.album.id}`)
                      : href("/album/by-name", { artist: r.artist_credit, title: r.title })}
                    cover={<Cover src={r.cover} alt={r.title}
                      find={{ artist: r.artist_credit, album: r.title }} />}
                    title={`${i + 1}. ${r.title}`}
                    artist={<ArtistLinks name={r.artist_credit} />}
                    extra={plays(r.listen_count)} />
                ))}
              </TileRow>
            </>
          )}

          <div className="stats-columns">
            {tracks.length > 0 && (
              <div>
                <h3 className="kicker stats-kicker">Top-Titel</h3>
                <ol className="top-tracks">
                  {tracks.map((t, i) => (
                    <li key={`${t.title}-${t.artist}-${i}`}>
                      <span className="rank">{i + 1}</span>
                      <a className="thumb" href={href("/search", { q: `${t.artist} ${t.title}` })}><Cover src={t.cover} alt={t.album ?? t.title} find={{ artist: t.artist, album: t.album }} /></a>
                      <div className="ti-block">
                        <a className="ti" href={href("/search", { q: `${t.artist} ${t.title}` })}>{t.title}</a>
                        <div className="small muted ellipsis">
                          {t.artist_ref
                            ? <a className="artist-link" href={href(`/artist/${t.artist_ref.id}`)}>{t.artist}</a>
                            : <ArtistLinks name={t.artist} />}
                          {t.album && <> · {t.album}</>}
                        </div>
                      </div>
                      <span className="n">{number(t.listen_count)}×</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}
            {genres.length > 0 && (
              <div>
                <h3 className="kicker stats-kicker">Genres</h3>
                <ul className="genre-bars">
                  {genres.map((g) => (
                    <li key={g.tag}>
                      <div className="label"><span>{g.tag}</span><span className="muted">{Math.round(g.share * 100)} %</span></div>
                      <div className="track"><div className="fill" style={{ width: `${Math.max(2, g.share * 100)}%` }} /></div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </>
      )}

    </>
  );
}

function plays(n: number): string {
  return n === 1 ? "1 Wiedergabe" : `${number(n)} Wiedergaben`;
}

function Headline({ act, range, totalArtists }: { act: StatsActivity | null | undefined; range: string; totalArtists?: number | null }) {
  const total = act?.total;
  const prev = act?.previous;
  const delta = total != null && prev ? Math.round(((total - prev) / prev) * 100) : null;
  return (
    <div className="stats-headline">
      {total != null && (
        <>
          <div className="big">{number(total)}</div>
          <div className="label">Wiedergaben {HEADLINE[range]}</div>
        </>
      )}
      <div className="facts">
        {delta != null && (
          <span className={delta >= 0 ? "up" : "down"} title={`gleicher Zeitraum der ${PREVIOUS[range]}: ${number(prev!)}`}>
            {delta >= 0 ? "▲" : "▼"} {Math.abs(delta)} % ggü. {PREVIOUS[range]}
          </span>
        )}
        {prev === 0 && total ? <span className="up">neu ggü. {PREVIOUS[range]}</span> : null}
        {act?.per_day != null && <span>Ø {number(act.per_day)} pro Tag</span>}
        {totalArtists != null && totalArtists > 0 && <span>{number(totalArtists)} Künstler</span>}
      </div>
    </div>
  );
}

function bucketLabel(key: string, unit: StatsActivity["unit"], n: number, monthView: boolean): { short: string | null; long: string } {
  if (unit === "year") return { short: n > 12 && Number(key) % 2 ? null : key, long: key };
  if (unit === "month") {
    const m = Number(key.slice(5, 7)) - 1;
    return { short: MONTHS[m], long: `${MONTHS_LONG[m]} ${key.slice(0, 4)}` };
  }
  const d = new Date(`${key}T12:00:00`);
  const long = `${WEEKDAYS[d.getDay()]}, ${formatDay(key)}`;
  if (!monthView) return { short: WEEKDAYS[d.getDay()], long };
  const day = d.getDate();
  return { short: day === 1 || day % 5 === 0 ? String(day) : null, long };
}

function formatDay(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${Number(d)}. ${MONTHS_LONG[Number(m) - 1]} ${y}`;
}

/** One series of plays per bucket: thin rounded bars, future buckets as outlines, tap/hover for the value. */
function ActivityChart({ act }: { act: StatsActivity }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...act.buckets.map((b) => b.count));
  const monthView = act.unit === "day" && act.buckets.length > 7;
  const labels = act.buckets.map((b) => bucketLabel(b.key, act.unit, act.buckets.length, monthView));
  const shown = hover ?? null;
  const caption = shown !== null
    ? `${labels[shown].long}: ${act.buckets[shown].future ? "noch nicht" : plays(act.buckets[shown].count)}`
    : `Höchster Wert: ${plays(max)}`;

  return (
    <figure className="activity" onMouseLeave={() => setHover(null)}>
      <figcaption className="small muted">{caption}</figcaption>
      <div className="bars" role="list" style={{ gap: act.buckets.length > 20 ? 2 : 6 }}>
        {act.buckets.map((b, i) => (
          <div key={b.key} role="listitem" className={`bar ${b.future ? "future" : ""} ${hover === i ? "hover" : ""}`}
            aria-label={`${labels[i].long}: ${b.future ? "noch nicht" : plays(b.count)}`}
            onMouseEnter={() => setHover(i)} onClick={() => setHover(i)}>
            <div className="fill" style={{ height: b.future ? "100%" : `${b.count ? Math.max(3, (b.count / max) * 100) : 0}%` }} />
          </div>
        ))}
      </div>
      <div className="axis" aria-hidden style={{ gap: act.buckets.length > 20 ? 2 : 6 }}>
        {labels.map((l, i) => <span key={act.buckets[i].key}>{l.short ?? ""}</span>)}
      </div>
    </figure>
  );
}
