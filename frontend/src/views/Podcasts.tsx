import { Fragment, useEffect, useRef, useState } from "react";
import { GridLoading, HeroLoading, ListLoading, Problem } from "../components/States";
import { api } from "../api";
import { Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { Skeleton } from "../components/Editorial";
import { More } from "../components/More";
import { Toast, useToast } from "../components/Toast";
import { Bookmark, Check, NextUp, Play, Plus } from "../components/icons";
import { Chapters } from "../components/Chapters";
import { formatBytes } from "../offline/store";
import { openPhoneEpisodes, phoneCanKeep, playOnPhone, removeFromPhone, saveToPhone, usePhoneEpisodes } from "../phoneEpisodes";
import { goBack, href, usePageState } from "../router";
import { useAsync, useZone } from "../state";
import type { PodcastEpisode, PodcastFeedItem, PodcastImport, PodcastOverview, PodcastPage, PodcastRec, PodcastSearchResult } from "../types";

// Podcatcher: subscriptions are RSS feeds kept by the server (checked hourly for new episodes),
// found through the Apple podcast directory or added by feed / Apple link / OPML file.
// Episodes play in the chosen zone; a started episode continues where it was left.

const MONTHS = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sep.", "Okt.", "Nov.", "Dez."];

export const PODCASTS_CHANGED = "audiobank:podcasts-changed";

export function episodeDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const days = Math.floor((new Date(today.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86400000);
  if (days === 0) return "heute";
  if (days === 1) return "gestern";
  if (days > 1 && days < 7) return `vor ${days} Tagen`;
  const day = `${d.getDate()}. ${MONTHS[d.getMonth()]}`;
  return d.getFullYear() === today.getFullYear() ? day : `${day} ${d.getFullYear()}`;
}

export function minutes(seconds: number): string {
  const m = Math.max(1, Math.round(seconds / 60));
  if (m < 60) return `${m} Min.`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} Std. ${m % 60} Min.` : `${h} Std.`;
}

/** "45 Min." · "noch 12 Min." · "gehört" */
export function episodeLength(ep: PodcastEpisode): string {
  if (ep.played) return "gehört";
  if (ep.position_s > 0 && ep.duration_s) return `noch ${minutes(ep.duration_s - ep.position_s)}`;
  if (ep.position_s > 0) return `angefangen`;
  return ep.duration_s ? minutes(ep.duration_s) : "";
}

function clock(s: number): string {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const mm = String(m).padStart(h ? 2 : 1, "0"), ss = String(sec).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function changed() {
  window.dispatchEvent(new Event(PODCASTS_CHANGED));
}

/** Play / queue an episode in the active zone, with a short status line. */
export function useEpisodeActions(after?: () => void) {
  const { zoneId } = useZone();
  const [msg, say] = useToast();
  const play = async (ep: PodcastEpisode, cmd: "play" | "add" | "insert" = "play", start?: number) => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      const res = await api.playEpisode(zoneId, ep, cmd, start);
      if (start !== undefined) say(`Spielt ab ${clock(start)}: ${ep.title}`);
      else if (cmd === "play") say(res.resume_s ? `Spielt: ${ep.title}, weiter bei ${clock(res.resume_s)}` : `Spielt: ${ep.title}`);
      else say(cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
      after?.();
    } catch (e) {
      say((e as Error).message);
    }
  };
  const mark = async (ep: PodcastEpisode, state: { played?: boolean; later?: boolean }) => {
    if (ep.id === null) return;
    try {
      await api.episodeState(ep.id, state);
      changed();
      after?.();
    } catch (e) {
      say((e as Error).message);
    }
  };
  return { play, mark, msg };
}

// ---------------------------------------------------------------- overview

export function PodcastsView() {
  const { data, loading, error, reload } = useAsync((s) => api.podcasts(s), [], "podcasts");
  const [text, setText] = usePageState("search", "");
  const [query, setQuery] = usePageState("query", "");
  const [adding, setAdding] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const actions = useEpisodeActions(reload);
  const isUrl = /^https?:\/\//i.test(text.trim());

  useEffect(() => {
    window.addEventListener(PODCASTS_CHANGED, reload);
    return () => window.removeEventListener(PODCASTS_CHANGED, reload);
  }, [reload]);
  // an OPML import runs in the background: watch it
  useEffect(() => {
    if (!data?.import?.running) return;
    const t = window.setTimeout(reload, 2000);
    return () => window.clearTimeout(t);
  }, [data, reload]);
  // …and say once, briefly, how it went
  const imp = data?.import;
  const [importMsg, sayImport] = useToast(6000);
  useEffect(() => {
    if (!imp || imp.running) return;
    const key = `audiobank:import-shown:${imp.started ?? imp.total}`;
    if (localStorage.getItem(key)) return;
    localStorage.setItem(key, "1");
    const ok = imp.total - imp.failed.length;
    sayImport(`Import fertig: ${ok} von ${imp.total} Podcasts abonniert` + (imp.failed.length ? `, ${imp.failed.length} nicht erreichbar` : ""));
  }, [imp, sayImport]);

  useEffect(() => {
    const t = setTimeout(() => setQuery(isUrl || text.trim().length < 2 ? "" : text.trim()), 400);
    return () => clearTimeout(t);
  }, [text, isUrl]);

  const add = async () => {
    setAdding(true);
    setNote(null);
    try {
      const { id } = await api.subscribe(text.trim());
      window.location.hash = href(`/podcast/${id}`);
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setAdding(false);
    }
  };

  return (
    <div className="page">
      <h1 className="h-display">Podcasts</h1>
      <form className="pod-find" onSubmit={(e) => { e.preventDefault(); if (isUrl) add(); }}>
        <input type="search" value={text} onChange={(e) => setText(e.target.value)} enterKeyHint={isUrl ? "go" : "search"}
          placeholder="Podcast suchen oder Link einfügen" aria-label="Podcast suchen oder Link einfügen" />
        {isUrl && <button className="btn primary" type="submit" disabled={adding}>{adding ? "Wird geladen …" : "Abonnieren"}</button>}
      </form>
      {note && <div className="notice">{note}</div>}

      {query ? <SearchResults query={query} /> : (
        <>
          {error && !data && <Problem error={error} retry={reload} />}
          {loading && !data ? <ListLoading /> : data && <Overview data={data} actions={actions} />}
        </>
      )}
      <Toast msg={actions.msg ?? (imp?.running ? `Abos werden übernommen: ${imp.done} von ${imp.total} …` : importMsg)} />
    </div>
  );
}

function Overview({ data, actions }: { data: PodcastOverview; actions: ReturnType<typeof useEpisodeActions> }) {
  const [allNew, setAllNew] = usePageState("new", false);
  return (
    <>
      {data.feeds.length === 0 ? (
        <p className="muted">
          Noch keine Abos. Such oben nach einem Podcast oder füge seinen Link ein. Abos aus einer anderen App kannst du unten übernehmen.
        </p>
      ) : (
        <>
          {data.continue.length > 0 && (
            <section>
              <h2 className="h-section">Weiterhören</h2>
              <EpisodeList items={data.continue} actions={actions} showFeed />
            </section>
          )}
          {data.later.length > 0 && (
            <section>
              <h2 className="h-section">Später hören <span className="count">{data.later.length}</span></h2>
              <EpisodeList items={data.later} actions={actions} showFeed />
            </section>
          )}
          <section>
            <h2 className="h-section">Neue Folgen {data.new.length > 0 && <span className="count">{data.new.length}</span>}</h2>
            {data.new.length === 0 ? <p className="muted">In den letzten zwei Wochen ist nichts Neues erschienen, das du noch nicht gehört hast.</p> : (
              <>
                <EpisodeList items={allNew ? data.new : data.new.slice(0, 8)} actions={actions} showFeed />
                {data.new.length > 8 && (
                  <div className="btn-row" style={{ marginTop: 12 }}>
                    <button className="btn" onClick={() => setAllNew((v) => !v)}>{allNew ? "Weniger" : `Alle ${data.new.length} zeigen`}</button>
                  </div>
                )}
              </>
            )}
          </section>
          <OnThisPhone />
          <Recommendations />
          <MyFeeds feeds={data.feeds} />
        </>
      )}
      <OpmlBox hasFeeds={data.feeds.length > 0} imp={data.import} />
    </>
  );
}

/** Popular podcasts in the topics of your subscriptions; ✕ hides one for good. */
function Recommendations() {
  const { data, loading } = useAsync((s) => api.podcastRecs(s), [], "podcast-recs");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [all, setAll] = usePageState("recs", false);
  if (loading && !data) return <section><h2 className="h-section">Empfehlungen</h2><Skeleton h={240} /></section>;
  if (!data || data.status !== "ok") return null;
  const items = data.items.filter((r) => !hidden.has(r.feed_url));
  if (!items.length) {
    return data.pending > 0 ? (
      <section>
        <h2 className="h-section">Empfehlungen</h2>
        <p className="muted">In ein paar Minuten gibt es hier Vorschläge.</p>
      </section>
    ) : null;
  }
  const hide = (r: PodcastRec) => {
    setHidden((s) => new Set(s).add(r.feed_url));
    void api.hidePodcastRec(r.feed_url).catch(() => undefined);
  };
  const visible = all ? items : items.slice(0, 12);
  return (
    <section>
      <h2 className="h-section">Empfehlungen <span className="count">{items.length}</span></h2>
      <div className="grid">
        {visible.map((r) => (
          <div className="card pod-rec" key={r.feed_url}>
            <a className="card-main" href={href("/podcast", { url: r.feed_url, img: r.image_url })}>
              <Cover src={r.image} alt={r.title} />
              <div className="t">{r.title}</div>
            </a>
            <div className="s">{r.topics.join(" · ")}</div>
            <button className="pod-rec-hide" onClick={() => hide(r)} aria-label={`${r.title} nicht mehr empfehlen`} title="Nicht mehr empfehlen">✕</button>
          </div>
        ))}
      </div>
      {items.length > 12 && (
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={() => setAll((v) => !v)}>{all ? "Weniger" : `Alle ${items.length} zeigen`}</button>
        </div>
      )}
    </section>
  );
}

/** The subscriptions; "Auswählen" turns the tiles into checkboxes to end several at once. */
function MyFeeds({ feeds }: { feeds: PodcastFeedItem[] }) {
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, say] = useToast(4000);
  useEffect(() => {
    if (!asking) return;
    const t = window.setTimeout(() => setAsking(false), 5000);
    return () => window.clearTimeout(t);
  }, [asking]);
  const toggle = (id: number) => {
    setAsking(false);
    setPicked((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  };
  const stop = () => { setPicking(false); setPicked(new Set()); setAsking(false); };
  const remove = async () => {
    if (!asking) return setAsking(true);
    setBusy(true);
    try {
      const { removed } = await api.unsubscribeMany([...picked]);
      say(`${removed} ${removed === 1 ? "Abo" : "Abos"} beendet`);
      stop();
      changed();
    } catch (e) {
      say((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const n = picked.size;
  return (
    <section>
      <h2 className="h-section">
        Deine Podcasts <span className="count">{feeds.length}</span>
        {!picking && <button className="link-btn h-action" onClick={() => setPicking(true)}>Auswählen</button>}
      </h2>
      {picking && (
        <div className="pod-pickbar">
          <span className="small">{n === 0 ? "Tippe Podcasts an" : `${n} ausgewählt`}</span>
          <button className="link-btn small" onClick={() => setPicked(n === feeds.length ? new Set() : new Set(feeds.flatMap((f) => f.id ?? [])))}>
            {n === feeds.length ? "Keine" : "Alle"}
          </button>
          <span className="spacer" />
          <button className="btn" onClick={stop}>Abbrechen</button>
          <button className={asking ? "btn danger" : "btn"} disabled={n === 0 || busy} onClick={remove}>
            {busy ? "Wird beendet …" : asking ? `Wirklich ${n} beenden?` : "Abos beenden"}
          </button>
        </div>
      )}
      <div className="grid">
        {feeds.map((f) => picking
          ? <PickCard key={f.id} feed={f} on={picked.has(f.id ?? -1)} toggle={() => f.id !== null && toggle(f.id)} />
          : <FeedCard key={f.id} feed={f} />)}
      </div>
      <Toast msg={msg} />
    </section>
  );
}

function PickCard({ feed, on, toggle }: { feed: PodcastFeedItem; on: boolean; toggle: () => void }) {
  return (
    <div className={`card pod-pick${on ? " on" : ""}`}>
      <button className="card-main" onClick={toggle} aria-pressed={on} aria-label={`${feed.title} ${on ? "abwählen" : "auswählen"}`}>
        <Cover src={feed.image} alt={feed.title} badge={<span className="pod-check" aria-hidden>{on ? <Check /> : null}</span>} />
        <div className="t">{feed.title}</div>
      </button>
      <div className="s">{feed.error ? "Nicht erreichbar" : feed.author ?? ""}</div>
    </div>
  );
}

function FeedCard({ feed }: { feed: PodcastFeedItem }) {
  return (
    <div className="card">
      <a className="card-main" href={href(`/podcast/${feed.id}`)}>
        <Cover src={feed.image} alt={feed.title} />
        <div className="t">{feed.title}</div>
      </a>
      <div className="s">{feed.error ? "Nicht erreichbar" : feed.author ?? ""}</div>
      {!!feed.new && <div className="s is-new">{feed.new} neu</div>}
    </div>
  );
}

function OpmlBox({ hasFeeds, imp }: { hasFeeds: boolean; imp: PodcastImport | null }) {
  const [msg, setMsg] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const failed = imp && !imp.running ? imp.failed : [];
  const dismiss = async () => {
    await api.dismissImport().catch(() => undefined);
    changed();
  };
  const upload = async (f: File | undefined) => {
    if (!f) return;
    setMsg(null);
    try {
      await api.importOpml(await f.text());
      changed();
    } catch (e) {
      setMsg((e as Error).message);
    }
    if (file.current) file.current.value = "";
  };
  return (
    <section className="pod-opml">
      <h2 className="h-section">Abos übertragen</h2>
      <div className="btn-row">
        <label className="btn">
          Abos importieren (OPML)
          <input ref={file} type="file" accept=".opml,.xml,text/xml,text/x-opml,application/xml" hidden
            onChange={(e) => upload(e.target.files?.[0])} />
        </label>
        {hasFeeds && <a className="btn" href="/api/podcasts/export.opml" download>Abos exportieren (OPML)</a>}
      </div>
      {msg && <p className="small muted" role="status">{msg}</p>}
      {failed.length > 0 && (
        <details className="pod-failed">
          <summary className="small muted">Beim letzten Import nicht übernommen: {failed.length}</summary>
          <p className="small muted">Meist gibt es diese Podcasts nicht mehr, oder sie sind umgezogen. Wenn du einen davon noch hörst, such ihn oben neu.</p>
          <ul className="small">
            {failed.map((f, i) => <li key={i}>{f.title} <span className="muted">– {f.error}</span></li>)}
          </ul>
          <button className="link-btn small" onClick={dismiss}>Liste ausblenden</button>
        </details>
      )}
    </section>
  );
}

function SearchResults({ query }: { query: string }) {
  const { data, loading, error, reload } = useAsync((s) => api.podcastSearch(query, s), [query], `podcast-search-${query}`);
  if (loading && !data) return <GridLoading n={6} />;
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (data?.status !== "ok") return <Problem error={data?.detail ?? "Die Suche hat nicht geklappt."} retry={reload} />;
  if (!data.results.length) return <p className="muted">Nichts gefunden. Wenn du den Link zum Podcast kennst, füge ihn oben ein.</p>;
  return (
    <section>
      <h2 className="h-section">Gefunden <span className="count">Apple Podcasts</span></h2>
      <div className="grid">
        {data.results.map((r) => <ResultCard key={r.feed_url} r={r} />)}
      </div>
    </section>
  );
}

function ResultCard({ r }: { r: PodcastSearchResult }) {
  const to = r.subscribed_id ? href(`/podcast/${r.subscribed_id}`) : href("/podcast", { url: r.feed_url, img: r.image_url });
  return (
    <div className="card">
      <a className="card-main" href={to}>
        <Cover src={r.image} alt={r.title} />
        <div className="t">{r.title}</div>
      </a>
      <div className="s">{r.author ?? r.genre ?? ""}</div>
      {r.subscribed_id && <div className="s is-new">Abonniert</div>}
    </div>
  );
}

// ---------------------------------------------------------------- episodes

export function EpisodeList({ items, actions, showFeed = false }: {
  items: PodcastEpisode[]; actions: ReturnType<typeof useEpisodeActions>; showFeed?: boolean;
}) {
  const [open, setOpen] = usePageState<string | null>(`open-${showFeed}`, null);
  const key = (e: PodcastEpisode) => String(e.id ?? e.guid);
  return (
    <ul className="list pod-list">
      {items.map((ep) => (
        <EpisodeRow key={key(ep)} ep={ep} actions={actions} showFeed={showFeed}
          open={open === key(ep)} onToggle={() => setOpen((o) => (o === key(ep) ? null : key(ep)))} />
      ))}
    </ul>
  );
}

function EpisodeRow({ ep, actions, showFeed, open, onToggle }: {
  ep: PodcastEpisode; actions: ReturnType<typeof useEpisodeActions>; showFeed: boolean; open: boolean; onToggle: () => void;
}) {
  const progress = ep.position_s > 0 && ep.duration_s ? Math.min(100, (ep.position_s / ep.duration_s) * 100) : 0;
  const sub = [showFeed ? ep.feed_title : null, episodeDate(ep.published), episodeLength(ep)].filter(Boolean).join(" · ");
  return (
    <li className={ep.played ? "pod-played" : undefined}>
      <Row onActivate={onToggle}>
        <span className="thumb"><Cover src={ep.image} alt="" /></span>
        <span className="main">
          <div className="ti">{ep.title}</div>
          <div className="su">{sub}</div>
          {progress > 0 && <div className="pod-progress" aria-hidden><span style={{ width: `${progress}%` }} /></div>}
        </span>
        <span className="r radio-actions">
          <button className="icon-btn" aria-label={`${ep.title} abspielen`} title={ep.position_s > 0 && !ep.played ? "Weiterhören" : "Abspielen"}
            onClick={(e) => { e.stopPropagation(); actions.play(ep); }}><Play width={18} height={18} /></button>
          <button className="icon-btn" aria-label={`${ep.title} in die Warteschlange`} title="In die Warteschlange"
            onClick={(e) => { e.stopPropagation(); actions.play(ep, "add"); }}><Plus width={18} height={18} /></button>
        </span>
      </Row>
      {open && (
        <div className="pod-details">
          <div className="btn-row">
            <button className="btn" onClick={() => actions.play(ep, "insert")}><NextUp /> Als Nächstes spielen</button>
            {ep.id !== null && (
              <>
                <button className="btn" onClick={() => actions.mark(ep, { later: !ep.later })}>
                  <Bookmark filled={!!ep.later} /> {ep.later ? "Nicht mehr merken" : "Später hören"}
                </button>
                <button className="btn" onClick={() => actions.mark(ep, { played: !ep.played })}>
                  <Check /> {ep.played ? "Als ungehört markieren" : "Als gehört markieren"}
                </button>
                <PhoneButtons ep={ep} />
              </>
            )}
            {showFeed && ep.feed_id !== null && <a className="btn" href={href(`/podcast/${ep.feed_id}`)}>Zum Podcast</a>}
          </div>
          <Chapters ep={ep} onPick={(s) => actions.play(ep, "play", s)} />
          {ep.description && (
            <More name={`notes-${ep.id ?? ep.guid}`} lines={6} className="pod-notes">
              <p><Notes text={ep.description} onPick={(s) => actions.play(ep, "play", s)} /></p>
            </More>
          )}
        </div>
      )}
    </li>
  );
}

// no lookbehind here: older iPhones cannot read a page that contains one
const TIME_FIRST = /^([^\p{L}\d]*)((?:\d{1,2}:)?\d{1,3}:[0-5]\d)(?![\d:]| Uhr)(.*)$/u;
const TIME_LAST = /^(.*[([])((?:\d{1,2}:)?\d{1,3}:[0-5]\d)([)\]]\s*)$/;

/** In the Android app: keep the episode on the phone, for listening without a connection. */
function PhoneButtons({ ep }: { ep: PodcastEpisode }) {
  const kept = usePhoneEpisodes()?.find((e) => e.id === ep.id && e.title === ep.title);
  const [msg, say] = useToast();
  if (!phoneCanKeep() || ep.id === null) return null;
  if (!kept) {
    return (
      <>
        <button className="btn" onClick={() => saveToPhone(ep).catch((e: Error) => say(e.message))}>Aufs Handy laden</button>
        <Toast msg={msg} />
      </>
    );
  }
  if (kept.state === "ready") {
    return (
      <>
        <button className="btn" onClick={() => playOnPhone(ep.id!)}><Play /> Vom Handy abspielen</button>
        <button className="btn" onClick={() => removeFromPhone(ep.id!)}>Vom Handy entfernen ({formatBytes(kept.bytes)})</button>
      </>
    );
  }
  if (kept.state === "error") {
    return (
      <>
        <button className="btn" onClick={() => saveToPhone(ep).catch((e: Error) => say(e.message))}>Noch einmal aufs Handy laden</button>
        <button className="btn" onClick={() => removeFromPhone(ep.id!)}>Vom Handy entfernen</button>
        <span className="small muted" role="status">Das Laden hat nicht geklappt.</span>
        <Toast msg={msg} />
      </>
    );
  }
  const done = kept.total > 0 ? ` ${Math.floor((kept.bytes / kept.total) * 100)} %` : "";
  return (
    <button className="btn" onClick={() => removeFromPhone(ep.id!)}>
      {kept.state === "waiting" ? "Wartet auf Netz" : "Lädt aufs Handy"}{done && `:${done}`} · Abbrechen
    </button>
  );
}

function OnThisPhone() {
  const kept = usePhoneEpisodes();
  if (!kept?.length) return null;
  return (
    <section>
      <h2 className="h-section">Auf diesem Handy <span className="count">{kept.length} · {formatBytes(kept.reduce((n, e) => n + e.bytes, 0))}</span></h2>
      <button className="btn" onClick={openPhoneEpisodes}>Gespeicherte Folgen öffnen</button>
    </section>
  );
}

/** Show notes; the timecodes at the start or end of a line jump there. */
function Notes({ text, onPick }: { text: string; onPick: (start: number) => void }) {
  return (
    <>
      {text.split("\n").map((line, i) => {
        const m = TIME_FIRST.exec(line) ?? TIME_LAST.exec(line);
        const end = i ? "\n" : "";
        if (!m) return end + line;
        return (
          <Fragment key={i}>
            {end}{m[1]}
            <button type="button" className="link-btn at" aria-label={`Ab ${m[2]} abspielen`}
              onClick={() => onPick(m[2].split(":").reduce((n, x) => n * 60 + Number(x), 0))}>{m[2]}</button>
            {m[3]}
          </Fragment>
        );
      })}
    </>
  );
}

// ---------------------------------------------------------------- one podcast

export function PodcastById({ id }: { id: number }) {
  const [pages, setPages] = usePageState("pages", 1);
  const { data, loading, error, reload } = useAsync(async (s) => {
    const first = await api.podcast(id, 0, s);
    const episodes = [...first.episodes];
    for (let n = 1; n < pages && episodes.length < first.total; n++) episodes.push(...(await api.podcast(id, episodes.length, s)).episodes);
    return { ...first, episodes };
  }, [id, pages], `podcast-${id}`);
  useEffect(() => {
    window.addEventListener(PODCASTS_CHANGED, reload);
    return () => window.removeEventListener(PODCASTS_CHANGED, reload);
  }, [reload]);
  if (loading && !data) return <HeroLoading />;
  if (!data) return <div className="page"><Problem error={error ?? ""} retry={reload} /></div>;
  const episodes = data.episodes;
  return (
    <PodcastDetail page={data} episodes={episodes} subscribedId={id} reload={reload}
      more={episodes.length < data.total ? () => setPages((n) => n + 1) : undefined} />
  );
}

export function PodcastPreview({ url, image }: { url: string; image: string | null }) {
  const { data, loading, error, reload } = useAsync((s) => api.podcastPreview(url, s), [url], `podcast-${url}`);
  const [shown, setShown] = usePageState("shown", 50);
  useEffect(() => {
    if (data?.subscribed_id) window.location.replace(href(`/podcast/${data.subscribed_id}`));
  }, [data]);
  if (loading && !data) return <HeroLoading />;
  if (error && !data) return <div className="page"><Problem error={error} retry={reload} /></div>;
  if (!data?.feed) return <HeroLoading />; // moving on to the subscribed podcast
  return (
    <PodcastDetail page={data} episodes={data.episodes.slice(0, shown)} subscribedId={null} feedUrl={url} imageUrl={image}
      more={shown < data.episodes.length ? () => setShown((n) => n + 50) : undefined} />
  );
}

function PodcastDetail({ page, episodes, subscribedId, feedUrl, imageUrl, reload, more }: {
  page: PodcastPage; episodes: PodcastEpisode[]; subscribedId: number | null;
  feedUrl?: string; imageUrl?: string | null; reload?: () => void; more?: () => void;
}) {
  const feed = page.feed;
  const actions = useEpisodeActions(reload);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useToast(4000);
  const newest = episodes.find((e) => !e.played) ?? episodes[0];

  const subscribe = async () => {
    setBusy(true);
    try {
      const { id } = await api.subscribe(feedUrl ?? feed.feed_url, imageUrl);
      changed();
      window.location.replace(href(`/podcast/${id}`));
    } catch (e) {
      setNote((e as Error).message);
      setBusy(false);
    }
  };
  // two taps instead of a browser dialog: the button asks, a second tap ends the subscription
  const [asking, setAsking] = useState(false);
  useEffect(() => {
    if (!asking) return;
    const t = window.setTimeout(() => setAsking(false), 5000);
    return () => window.clearTimeout(t);
  }, [asking]);
  const unsubscribe = async () => {
    if (subscribedId === null) return;
    if (!asking) return setAsking(true);
    await api.unsubscribe(subscribedId);
    changed();
    goBack("#/podcasts"); // back to where you were in the list, not to its top
  };
  const refresh = async () => {
    if (subscribedId === null) return;
    setBusy(true);
    const res: { added?: number; error?: string } = await api.refreshPodcast(subscribedId).catch((e: Error) => ({ error: e.message }));
    setNote(res.error ? `Aktualisieren hat nicht geklappt: ${res.error}` : res.added ? `${res.added} neue Folge${res.added > 1 ? "n" : ""}` : "Keine neuen Folgen");
    setBusy(false);
    reload?.();
  };

  const description = feed.description ?? "";
  return (
    <div className="page">
      <a className="small muted back-link" href="#/podcasts" onClick={(e) => { if (history.length > 1) { e.preventDefault(); history.back(); } }}>← Zurück</a>
      <div className="hero">
        <Cover src={feed.image} alt={feed.title} />
        <div>
          <div className="kicker">Podcast{subscribedId === null ? "" : " · abonniert"}</div>
          <h1 className="h-display">{feed.title}</h1>
          <div className="meta" style={{ marginTop: 10 }}>
            {feed.author && <span>{feed.author}</span>}
            <span>{page.total} Folgen</span>
          </div>
          <div className="btn-row">
            {newest && <button className="btn primary" onClick={() => actions.play(newest)}><Play /> {newest.position_s > 0 && !newest.played ? "Weiterhören" : "Neueste Folge abspielen"}</button>}
            {subscribedId === null
              ? <button className="btn" onClick={subscribe} disabled={busy}><Plus /> {busy ? "Wird abonniert …" : "Abonnieren"}</button>
              : <>
                  <button className="btn" onClick={refresh} disabled={busy}>{busy ? "Wird geprüft …" : "Auf neue Folgen prüfen"}</button>
                  <button className={asking ? "btn danger" : "btn"} onClick={unsubscribe}>{asking ? "Wirklich beenden?" : "Abo beenden"}</button>
                </>}
          </div>
          {asking && <p className="small muted">Gemerkte Stellen und „gehört“ gehen dabei verloren.</p>}
          <Toast msg={actions.msg ?? note} />
          {feed.error && <p className="small muted">Der Podcast war beim letzten Prüfen nicht erreichbar.</p>}
        </div>
      </div>
      {description && (
        <More name="about" className="pod-about"><p>{description}</p></More>
      )}
      <section>
        <h2 className="h-section">Folgen</h2>
        <EpisodeList items={episodes} actions={actions} />
        {more && (
          <div className="btn-row" style={{ marginTop: 16 }}>
            <button className="btn" onClick={more}>Ältere Folgen</button>
          </div>
        )}
      </section>
    </div>
  );
}
