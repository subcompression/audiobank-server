import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useAsync } from "../state";
import type { ListenBrainzView } from "../types";
import { Problem } from "./States";

/** Settings › ListenBrainz: report what was heard to one's own account. */
export function ListenBrainzSettings() {
  const { data, error, reload } = useAsync((s) => api.listenBrainz(s), [], "listenbrainz");
  const [saved, setSaved] = useState<ListenBrainzView | null>(null);
  const [token, setToken] = useState("");
  const [confirmOff, setConfirmOff] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const view = saved ?? data;
  useEffect(() => setSaved(null), [data]);

  const run = async (action: () => Promise<ListenBrainzView>): Promise<boolean> => {
    setBusy(true);
    setMsg(null);
    try {
      setSaved(await action());
      return true;
    } catch (e) {
      setMsg((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const connect = async (e: FormEvent) => {
    e.preventDefault();
    if (await run(() => api.connectListenBrainz(token.trim()))) setToken("");
  };
  const disconnect = async () => {
    setConfirmOff(false);
    await run(() => api.disconnectListenBrainz());
  };

  if (!view) return error ? <section><h2 className="h-section">ListenBrainz</h2><Problem error={error} retry={reload} /></section> : null;

  return (
    <section>
      <h2 className="h-section">ListenBrainz</h2>
      {(!view.connected || view.problem === "token") && (
        <form className="set-form" onSubmit={connect}>
          {view.problem === "token" && <p className="small" role="status">ListenBrainz nimmt den Token nicht mehr an. Bitte trage den neuen ein.</p>}
          <label>Dein User Token
            <input type="password" autoComplete="off" required maxLength={200} value={token} onChange={(e) => setToken(e.target.value)} />
          </label>
          <p className="small muted">
            audiobank meldet dann, welche Musik du hörst. Den Token findest du bei ListenBrainz in den{" "}
            <a className="artist-link" href="https://listenbrainz.org/settings/" target="_blank" rel="noreferrer">Einstellungen ↗</a>
          </p>
          <button type="submit" className="btn primary" disabled={busy || token.trim().length < 8}>{busy ? "Wird geprüft …" : "Verbinden"}</button>
        </form>
      )}
      {view.connected && (
        <>
          <label className="set-row set-switch">
            <span className="set-label">
              Gehörte Musik melden
              <span className="small muted">An das Konto {view.user}, ohne Hörbücher, Podcasts und Radio</span>
            </span>
            <input type="checkbox" role="switch" checked={view.enabled} disabled={busy}
              onChange={(e) => run(() => api.switchListenBrainz(e.target.checked))} />
          </label>
          <p className="small muted" role="status">{status(view)}</p>
          {view.enabled && view.players.length > 0 && (
            <details className="set-tech">
              <summary>Lautsprecher auswählen</summary>
              {view.players.map((p) => (
                <label key={p.id} className="set-row set-switch">
                  <span className="set-label">{p.name}</span>
                  <input type="checkbox" role="switch" checked={p.enabled} disabled={busy}
                    onChange={(e) => run(() => api.switchListenBrainzPlayer(p.id, e.target.checked))} />
                </label>
              ))}
              <p className="small muted">In einer Gruppe zählt der Lautsprecher, der sie anführt.</p>
            </details>
          )}
          <div className="btn-row">
            {confirmOff ? (
              <>
                <button type="button" className="btn primary" disabled={busy} onClick={disconnect}>Konto trennen</button>
                <button type="button" className="btn" onClick={() => setConfirmOff(false)}>Abbrechen</button>
              </>
            ) : (
              <button type="button" className="btn" disabled={busy} onClick={() => setConfirmOff(true)}>Konto trennen</button>
            )}
          </div>
          {confirmOff && <p className="small muted">Was schon gemeldet ist, bleibt bei ListenBrainz.</p>}
        </>
      )}
      {msg && <p className="small" role="status">{msg}</p>}
    </section>
  );
}

function status(v: ListenBrainzView): string {
  const waiting = v.pending ? `${v.pending} ${v.pending === 1 ? "Titel wartet" : "Titel warten"}` : null;
  if (v.problem === "offline") return `ListenBrainz ist nicht erreichbar, ${waiting ?? "nichts wartet"}. audiobank versucht es weiter.`;
  if (!v.last) return waiting ? `${waiting}.` : "Noch nichts gemeldet. Ein Titel zählt, wenn du ihn zur Hälfte oder vier Minuten gehört hast.";
  const when = new Date(v.last.at * 1000).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" });
  return [`Zuletzt gemeldet: „${v.last.title}“ von ${v.last.artist}, ${when}`, waiting].filter(Boolean).join(" · ") + ".";
}
