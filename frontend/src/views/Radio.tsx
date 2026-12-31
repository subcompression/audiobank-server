import { notify } from "../components/notify";
import { ListLoading, Problem } from "../components/States";
import { useEffect, useRef, useState } from "react";
import { api, imageUrl } from "../api";
import { Row } from "../components/ArtistLink";
import { Cover } from "../components/Cover";
import { Play, Plus } from "../components/icons";
import { href, replaceAddress, usePageState } from "../router";
import { useAsync, useZone } from "../state";
import type { RadioItem } from "../types";

const SOURCE_HINT: Record<string, string> = {
  ardaudiothek: "Livesender der ARD, Podcasts, Hörspiele und Dokus",
  radio: "Sender nach Ort, Genre und Sprache",
  kexp: "Indie und Alternative aus Seattle, live und im Archiv",
  bandcamp: "Bandcamp Daily, Weeklies, Neuerscheinungen, Stilrichtungen und deine Sammlung",
};

type Cmd = "play" | "add" | "insert";

/** Radio & podcasts: the radio/podcast plugins installed in LMS, browsed and played in the active zone. */
export function RadioView({ source, node, title, q }: { source: string | null; node: string | null; title: string; q: string }) {
  return source ? <SourcePage source={source} node={node} title={title} q={q} /> : <Sources />;
}

function Sources() {
  const { data, loading, error, reload } = useAsync((s) => api.radioSources(s), [], "radio-sources");
  return (
    <div className="page">
      <h1 className="h-display">Radio</h1>
      {error && !data ? <Problem error={error} retry={reload} /> : loading && !data ? <ListLoading n={4} /> : data && data.length === 0 ? (
        <p className="muted">Es ist noch kein Radiodienst eingerichtet.</p>
      ) : (
        <div className="radio-sources">
          {data?.map((s) => (
            <a key={s.id} className="radio-source" href={href(`/radio/${s.id}`, { title: s.name })}>
              <span className="rs-name">{s.name}</span>
              <span className="small muted">{SOURCE_HINT[s.id] ?? ""}</span>
            </a>
          ))}
        </div>
      )}
    </div>
  );
}

function SourcePage({ source, node, title, q }: { source: string; node: string | null; title: string; q: string }) {
  const { zoneId } = useZone();
  const [text, setText] = useState(q);
  const [query, setQuery] = useState(q);
  const [pages, setPages] = usePageState("pages", 1);
  const input = useRef<HTMLInputElement>(null);

  // the browse page itself; a search (box at the top level) replaces it
  const { data, loading, error, reload } = useAsync(
    async (s) => {
      const items: RadioItem[] = [];
      let more = true;
      for (let n = 0; n < pages && more; n++) {
        const page = await api.radioItems(source, { node, search: query || undefined, start: items.length || undefined, player_id: zoneId }, s);
        items.push(...page.items);
        more = page.more;
      }
      return { items, more };
    },
    [source, node, query, pages], `radio-${source}-${node}-${query}`,
  );

  const showSearch = !node; // search box on a source's top level; searches inside menus come as "search" items

  useEffect(() => {
    if (!showSearch) return;
    const t = setTimeout(() => {
      const v = text.trim();
      if (v === query) return;
      setPages(1);
      setQuery(v.length >= 2 ? v : "");
      replaceAddress(href(`/radio/${source}`, { title, q: v.length >= 2 ? v : undefined }));
    }, 400);
    return () => clearTimeout(t);
  }, [text, showSearch, query, source, title]);

  const say = notify;

  const play = async (item: RadioItem, cmd: Cmd = "play") => {
    if (!zoneId) return say("Wähle zuerst einen Lautsprecher");
    try {
      await api.playRadio(zoneId, source, item.node, cmd);
      say(cmd === "play" ? `Spielt: ${item.title}` : cmd === "add" ? "Zur Warteschlange hinzugefügt" : "Läuft als Nächstes");
    } catch (e) {
      say((e as Error).message);
    }
  };

  const items = (data?.items ?? []).filter((i) => !(showSearch && i.search));

  return (
    <div className="page">
      <a className="small muted back-link" href="#/radio" onClick={(e) => { if (history.length > 1) { e.preventDefault(); history.back(); } }}>← Zurück</a>
      <h1 className="h-display radio-title">{title || "Radio"}</h1>
      {showSearch && (
        <input ref={input} type="search" value={text} onChange={(e) => setText(e.target.value)}
          placeholder={source === "radio" ? "Sender, Sendung, Stadt …" : "Suchen …"} aria-label="Suchen" enterKeyHint="search"
          style={{ marginBottom: 16 }} />
      )}
      {error && !data ? <Problem error={error} retry={reload} /> : loading && !data ? <ListLoading /> : items.length === 0 ? (
        <p className="muted">{query ? "Nichts gefunden." : "Hier ist nichts."}</p>
      ) : (
        <ul className="list radio-list">
          {items.map((item) => <RadioRow key={item.node} source={source} item={item} onPlay={play} />)}
        </ul>
      )}
      {data?.more && (
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="btn" disabled={loading} onClick={() => setPages((n) => n + 1)}>{loading ? "Lädt …" : "Mehr laden"}</button>
        </div>
      )}
    </div>
  );
}

function RadioRow({ source, item, onPlay }: { source: string; item: RadioItem; onPlay: (i: RadioItem, cmd?: Cmd) => void }) {
  const [q, setQ] = useState("");
  const open = () => { window.location.hash = href(`/radio/${source}`, { node: item.node, title: item.title }); };
  const img = imageUrl(item.image, 120);

  if (item.search) {
    // a search inside a menu (e.g. TuneIn's "Suche" folders): a small inline box
    return (
      <li>
        <form className="item radio-search" onSubmit={(e) => {
          e.preventDefault();
          if (q.trim()) window.location.hash = href(`/radio/${source}`, { node: item.node, title: `${item.title}: ${q.trim()}`, q: q.trim() });
        }}>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={item.title} aria-label={item.title} />
        </form>
      </li>
    );
  }
  if (!item.has_items && !item.playable) {
    return <li><div className="item radio-text"><span className="main"><div className="su">{item.title}</div></span></div></li>;
  }
  return (
    <li>
      <Row onActivate={() => (item.has_items ? open() : onPlay(item))}>
        <span className="thumb">{img ? <Cover src={img} alt="" /> : <span className="radio-thumb-empty" />}</span>
        <span className="main">
          <div className="ti">{item.title}</div>
          {item.playable && item.has_items && !/^\d+\.\s/.test(item.title) && (
            <div className="su">{source === "bandcamp" ? "Album" : "Sendung"}</div>
          )}
        </span>
        <span className="r radio-actions">
          {item.playable && (
            <>
              <button className="icon-btn" aria-label={`${item.title} abspielen`} title="Abspielen"
                onClick={(e) => { e.stopPropagation(); onPlay(item); }}><Play width={18} height={18} /></button>
              <button className="icon-btn" aria-label={`${item.title} in die Warteschlange`} title="In die Warteschlange"
                onClick={(e) => { e.stopPropagation(); onPlay(item, "add"); }}><Plus width={18} height={18} /></button>
            </>
          )}
          {item.has_items && <span className="chev" aria-hidden>›</span>}
        </span>
      </Row>
    </li>
  );
}
