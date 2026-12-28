import { useEffect, useState } from "react";
import { api } from "../api";
import { useZone } from "../state";
import { Radio } from "./icons";

/** "Danach ähnliche Musik": when the queue of this zone runs out, LMS goes on with TIDAL radio. */
export function AutoplayToggle({ zoneId }: { zoneId: string }) {
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const ctl = new AbortController();
    setOn(null);
    api.autoplay(zoneId, ctl.signal).then((r) => setOn(r.similar), () => setOn(null));
    return () => ctl.abort();
  }, [zoneId]);

  if (on === null) return null;
  const flip = async () => {
    setBusy(true);
    setError(null);
    try {
      setOn((await api.setAutoplay(zoneId, !on)).similar);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="autoplay">
      <label className="switch">
        <input type="checkbox" role="switch" checked={on} disabled={busy} onChange={flip} />
        <span className="track" aria-hidden="true"><span className="knob" /></span>
        <span>
          <span className="label">Danach ähnliche Musik</span>
          <span className="hint">{on ? "Nach der Warteschlange spielt TIDAL passende Musik weiter." : "Nach der Warteschlange ist Schluss."}</span>
        </span>
      </label>
      {error && <div className="notice" style={{ marginTop: 8 }}>{error}</div>}
    </div>
  );
}

/** Artist radio in the current zone: TIDAL's artist mix, or similar artists from the own collection. */
export function ArtistRadioButton({ name }: { name: string }) {
  const { zoneId } = useZone();
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<"tidal" | "own" | null>(null);
  const start = async (from: "tidal" | "own") => {
    if (!zoneId) return setMsg("Wähle zuerst einen Lautsprecher");
    setBusy(from);
    try {
      await (from === "own" ? api.collectionRadio : api.artistRadio)(zoneId, name);
      setMsg(from === "own" ? "Radio aus deiner Sammlung läuft" : "Künstler-Radio läuft");
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(null);
      window.setTimeout(() => setMsg(null), 3000);
    }
  };
  return (
    <>
      <button className="btn" onClick={() => start("tidal")} disabled={!!busy}>
        <Radio />{busy === "tidal" ? "Startet …" : "Künstler-Radio"}
      </button>
      <button className="btn" onClick={() => start("own")} disabled={!!busy}>
        <Radio />{busy === "own" ? "Startet …" : "Radio aus meiner Sammlung"}
      </button>
      {msg && <span className="small muted" style={{ alignSelf: "center" }}>{msg}</span>}
    </>
  );
}
