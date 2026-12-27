import { useState, type ReactNode } from "react";
import { api } from "../api";
import type { LibraryCleanup as Cleanup, LibraryProblems, ProblemFolder } from "../types";
import { artistHref } from "./ArtistLink";

// Settings > Bibliothek > Aufräumen: one check for misspelled artist names, artists that are no longer in the
// library (shown first, removed after a yes) and broken files. The music files themselves are never touched.

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const files = (list: ProblemFolder[]) => list.reduce((n, f) => n + f.files.length, 0);

export function LibraryCleanup() {
  const [stale, setStale] = useState<Cleanup | null>(null);
  const [problems, setProblems] = useState<LibraryProblems | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const run = async (action: () => Promise<string | null>) => {
    setBusy(true);
    setMsg(null);
    try { setMsg(await action()); } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const check = () => run(async () => {
    setStale(null);
    setProblems(null);
    const s = await api.checkCleanup(); // first: it also brings audiobank up to date with Lyrion
    setStale(s);
    const p = await api.libraryProblems();
    setProblems(p);
    const found = s.stale.length + p.similar_artists.length + p.unfinished.length + p.empty_files.length
      + p.empty_folders.length + p.unreadable.length;
    return [found ? null : "Alles in Ordnung, nichts gefunden.",
      p.files_checked ? null : "Die Musikdateien wurden nicht geprüft: audiobank kann den Musikordner nicht lesen."]
      .filter(Boolean).join(" ") || null;
  });
  const clean = (ids: number[]) => run(async () => {
    const { removed } = await api.runCleanup(ids);
    setStale(null);
    return `${count(removed, "Künstler zählt", "Künstler zählen")} nicht mehr zu deiner Bibliothek.`;
  });

  return (
    <>
      <h3 className="set-sub">Aufräumen</h3>
      <p className="small muted">Findet falsch geschriebene Künstlernamen, Künstler, die nicht mehr in deiner Sammlung sind, und kaputte Dateien. Deine Musikdateien, dein Hörverlauf und deine Playlists bleiben unverändert.</p>
      <div className="btn-row">
        <button type="button" className="btn" disabled={busy} onClick={check}>{busy ? "Einen Moment …" : "Bibliothek prüfen"}</button>
      </div>
      <p className="small muted" role="status">{msg}</p>

      {problems && (
        <Finding n={problems.similar_artists.length} title="Ähnliche Künstlernamen" open
          hint="Vielleicht ein Tippfehler, vielleicht wirklich zwei Künstler. Einen Tippfehler korrigierst du in den Musikdateien.">
          {problems.similar_artists.map((pair) => (
            <li key={pair.map((a) => a.lms_id).join("-")}>
              {pair.map((a) => (
                <span key={a.lms_id}>
                  <a className="artist-link" href={artistHref({ id: a.id, lmsId: a.lms_id, name: a.name })}>{a.name}</a>
                  {a.albums.length > 0 && <span className="small muted"> · {albums(a.albums)}</span>}
                </span>
              ))}
            </li>
          ))}
        </Finding>
      )}
      {stale && (
        <Finding n={stale.stale.length} title="Nicht mehr in der Sammlung" open
          hint="Diese Künstler zählen noch mit, etwa bei Konzerten und Genres, obwohl unter ihrem Namen keine Musik mehr da ist."
          after={(
            <div className="btn-row">
              <button type="button" className="btn primary" disabled={busy} onClick={() => clean(stale.stale.map((a) => a.id))}>
                {count(stale.stale.length, "Künstler", "Künstler")} entfernen
              </button>
            </div>
          )}>
          {stale.suspicious && (
            <li role="alert"><strong>Das sind ungewöhnlich viele. Prüfe zuerst, ob die Musikplatte angeschlossen und TIDAL in Lyrion angemeldet ist.</strong></li>
          )}
          {stale.stale.map((a) => (
            <li key={a.id}>{a.name}{a.albums.length > 0 && <span className="small muted">früher mit {albums(a.albums)}</span>}</li>
          ))}
        </Finding>
      )}
      {problems && (
        <>
          <Finding n={files(problems.unfinished)} title="Dateien mit Endung .tmp" hint="Auch .part und ähnliche, meist von abgebrochenen Kopien. Lyrion erkennt sie nicht, die Titel fehlen in der Bibliothek.">
            {problems.unfinished.map((f) => <Folder key={f.folder} f={f} />)}
          </Finding>
          <Finding n={files(problems.empty_files)} title="Leere Dateien" hint="Sie enthalten keine Musik.">
            {problems.empty_files.map((f) => <Folder key={f.folder} f={f} />)}
          </Finding>
          <Finding n={problems.empty_folders.length} title="Leere Ordner" hint="In ihnen liegt keine Datei.">
            {problems.empty_folders.map((f) => <li key={f}>{f}</li>)}
          </Finding>
          <Finding n={problems.unreadable.length} title="Nicht lesbar" hint="audiobank darf sie nicht öffnen, oder die Platte meldet Fehler.">
            {problems.unreadable.map((f) => <li key={f}>{f}</li>)}
          </Finding>
        </>
      )}
    </>
  );
}

function albums(titles: string[]): string {
  return titles.slice(0, 3).map((t) => `„${t}“`).join(", ") + (titles.length > 3 ? ` und ${titles.length - 3} mehr` : "");
}

function Finding({ n, title, hint, open, after, children }: {
  n: number; title: string; hint: string; open?: boolean; after?: ReactNode; children: ReactNode;
}) {
  if (!n) return null;
  return (
    <details className="set-tech" open={open}>
      <summary>{title} ({n})</summary>
      <p className="small muted">{hint}</p>
      <ul className="set-found">{children}</ul>
      {after}
    </details>
  );
}

function Folder({ f }: { f: ProblemFolder }) {
  return <li>{f.folder || "Direkt im Musikordner"}<span className="small muted">{f.files.join(", ")}</span></li>;
}
