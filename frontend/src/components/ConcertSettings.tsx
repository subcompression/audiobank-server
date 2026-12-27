import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useAsync } from "../state";
import type { ConcertSearch, ConcertVenue } from "../types";
import { Problem } from "./States";

const RADII = [10, 25, 50, 75, 100, 150, 200];
const POLL_MS = 10_000;

/** Settings › Konzerte: place and radius, and the venues whose programmes are read. */
export function ConcertSettings() {
  const { data, error, reload } = useAsync((s) => api.concertSearch(s), [], "concert-search");
  const [saved, setSaved] = useState<ConcertSearch | null>(null);
  const [city, setCity] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const view = saved ?? data;

  useEffect(() => setSaved(null), [data]);
  const working = !!view?.active && !view.problem && (view.phase !== "idle" || !view.updated);
  useEffect(() => {
    if (!working) return;
    const t = window.setInterval(reload, POLL_MS);
    return () => window.clearInterval(t);
  }, [working, reload]);

  if (!view) return error ? <section><h2 className="h-section">Konzerte</h2><Problem error={error} retry={reload} /></section> : null;

  const run = async (action: () => Promise<ConcertSearch>, done?: (v: ConcertSearch) => string): Promise<boolean> => {
    setBusy(true);
    setMsg(null);
    try {
      const v = await action();
      setSaved(v);
      if (done) setMsg(done(v));
      return true;
    } catch (e) {
      setMsg((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const save = (p: Partial<{ city: string; radius_km: number; search_venues: boolean }>) =>
    run(() => api.saveConcertSearch({
      city: view.city ?? "", radius_km: view.radius_km, search_venues: view.search_venues, ...p,
    }));
  const saveCity = async (e: FormEvent) => {
    e.preventDefault();
    if (await save({ city: (city ?? "").trim() })) setCity(null);
  };
  const cityChanged = city != null && city.trim().length > 1 && city.trim() !== view.city;

  return (
    <section>
      <h2 className="h-section">Konzerte</h2>
      <form className="set-row" onSubmit={saveCity}>
        <label className="set-label" htmlFor="concert-city">Deine Stadt</label>
        <input id="concert-city" className="set-input" type="text" maxLength={100} placeholder="z. B. Essen"
          value={city ?? view.city ?? ""} onChange={(e) => setCity(e.target.value)} />
        {cityChanged && <button type="submit" className="btn primary" disabled={busy}>Speichern</button>}
      </form>
      {view.city && (
        <>
          <div className="set-row">
            <label className="set-label" htmlFor="concert-radius">Umkreis</label>
            <select id="concert-radius" className="set-input" value={view.radius_km} disabled={busy}
              onChange={(e) => save({ radius_km: Number(e.target.value) })}>
              {[...new Set([...RADII, view.radius_km])].sort((a, b) => a - b).map((r) => <option key={r} value={r}>{r} km</option>)}
            </select>
          </div>
          <label className="set-row set-switch">
            <span className="set-label">
              Programme der Konzerthäuser lesen
              <span className="small muted">Findet Konzerte aller Künstler deiner Sammlung im Umkreis</span>
            </span>
            <input type="checkbox" role="switch" checked={view.search_venues} disabled={busy}
              onChange={(e) => save({ search_venues: e.target.checked })} />
          </label>
        </>
      )}
      {msg && <p className="small" role="status">{msg}</p>}
      {view.active && (
        <>
          <p className="small muted" role="status">{status(view)}</p>
          <Venues view={view} busy={busy} run={run} />
        </>
      )}
    </section>
  );
}

function status(v: ConcertSearch): string {
  if (!v.located) return `„${v.city}“ wird gerade gesucht.`;
  const found = `${v.found} ${v.found === 1 ? "Termin" : "Termine"} deiner Künstler gefunden`;
  if (v.phase === "list") return "Häuser im Umkreis werden gesucht.";
  if (v.phase === "venues" && v.read < v.known) return `Internetseiten werden gelesen: ${v.read} von ${v.known} Häusern, ${found}.`;
  if (v.problem === "list" && v.known === 0) return "Das Verzeichnis der Häuser war nicht erreichbar. audiobank versucht es in einer Stunde wieder.";
  if (v.problem === "offline") return "Die Seiten der Häuser waren nicht erreichbar. audiobank versucht es später wieder.";
  if (!v.updated) return "Die Suche beginnt in wenigen Minuten.";
  const when = new Date(v.updated * 1000).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" });
  return `${v.venues.length} von ${v.known} Häusern haben ein lesbares Programm, ${found}. Zuletzt gelesen: ${when}.`;
}

type Run = (action: () => Promise<ConcertSearch>, done?: (v: ConcertSearch) => string) => Promise<boolean>;

function Venues({ view, busy, run }: { view: ConcertSearch; busy: boolean; run: Run }) {
  const [filter, setFilter] = useState("");
  const needle = filter.trim().toLowerCase();
  const shown = view.venues.filter((v) => !needle || `${v.name} ${v.city}`.toLowerCase().includes(needle));
  return (
    <>
      <details className="set-tech">
        <summary>Häuser auswählen</summary>
        {view.venues.length > 12 && (
          <input type="search" placeholder="Haus oder Stadt suchen" aria-label="Haus oder Stadt suchen" value={filter}
            onChange={(e) => setFilter(e.target.value)} />
        )}
        <div className="set-venues">
          {shown.map((v) => <VenueRow key={v.id} v={v} busy={busy} run={run} />)}
          {shown.length === 0 && <p className="muted">{needle ? "Kein Haus mit diesem Namen." : "Noch keine Häuser gefunden."}</p>}
        </div>
        <p className="small muted">Verzeichnis der Häuser: © <a className="artist-link" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap-Mitwirkende ↗</a></p>
      </details>
      <AddVenue home={view.city} busy={busy} run={run} />
    </>
  );
}

function VenueRow({ v, busy, run }: { v: ConcertVenue; busy: boolean; run: Run }) {
  const facts = [v.city, v.distance_km != null ? `${v.distance_km} km` : null,
    v.error ?? `${v.days} ${v.days === 1 ? "Tag" : "Tage"} mit Programm`].filter(Boolean).join(" · ");
  return (
    <div className="set-row">
      <span className="set-label">
        <a className="artist-link" href={v.url} target="_blank" rel="noreferrer">{v.name ?? v.url} ↗</a>
        <span className="small muted">{facts}</span>
      </span>
      {v.own && (
        <button type="button" className="btn ghost small-btn" disabled={busy}
          onClick={() => run(() => api.removeConcertVenue(v.id), () => `${v.name} ist entfernt.`)}>Entfernen</button>
      )}
      <span className="set-switch">
        <input type="checkbox" role="switch" aria-label={`Programm von ${v.name} lesen`} checked={v.enabled} disabled={busy}
          onChange={(e) => run(() => api.toggleConcertVenue(v.id, e.target.checked))} />
      </span>
    </div>
  );
}

function AddVenue({ home, busy, run }: { home: string | null; busy: boolean; run: Run }) {
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const add = async (e: FormEvent) => {
    e.preventDefault();
    const ok = await run(
      () => api.addConcertVenue({ url: url.trim(), name: name.trim() || undefined, city: city.trim() || undefined }),
      ({ added: a }) => (!a ? "Gespeichert." : a.error ? `${a.name} ist gespeichert, aber: ${a.error}`
        : `${a.name} ist dabei, ${a.days} ${a.days === 1 ? "Tag" : "Tage"} mit Programm gelesen.`),
    );
    if (ok) { setUrl(""); setName(""); setCity(""); }
  };
  return (
    <details className="set-tech">
      <summary>Haus hinzufügen</summary>
      <form className="set-form" onSubmit={add}>
        <label>Adresse der Programmseite
          <input type="text" inputMode="url" required maxLength={500} placeholder="www.mein-club.de/programm" value={url}
            onChange={(e) => setUrl(e.target.value)} />
        </label>
        <label>Name (freiwillig)
          <input type="text" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>Stadt
          <input type="text" maxLength={100} placeholder={home ?? ""} value={city} onChange={(e) => setCity(e.target.value)} />
        </label>
        <button type="submit" className="btn primary" disabled={busy || url.trim().length < 4}>{busy ? "Wird gelesen …" : "Hinzufügen"}</button>
      </form>
    </details>
  );
}
