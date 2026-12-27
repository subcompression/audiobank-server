import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import type { ZoneConfig } from "../types";
import { ZONE_ICONS } from "./icons";
import { useDialogFocus } from "./useDialogFocus";

// Zone settings: name and symbol, playback (crossfade, loudness) and volume limits of one player.
// Name, crossfade and loudness are Lyrion's own player settings; symbol and volume limits are audiobank's.

const CROSSFADE = [0, 1, 2, 3, 5, 8, 10, 15];
const REPLAY_GAIN: { id: ZoneConfig["replay_gain"]; label: string }[] = [
  { id: "off", label: "Aus" },
  { id: "track", label: "Titel" },
  { id: "album", label: "Album" },
  { id: "smart", label: "Auto" },
];
const REMOTE_GAIN = [0, -3, -5, -8, -10, -12, -15, -20];
const MAX_VOLUME = [null, 100, 90, 80, 70, 60, 50, 40, 30];

export function ZoneIcon({ icon, className }: { icon: string | null | undefined; className?: string }) {
  const Icon = ZONE_ICONS[icon ?? "streamer"]?.icon ?? ZONE_ICONS.streamer.icon;
  return <Icon className={className} />;
}

export function ZoneSettingsDialog({ playerId, onClose }: { playerId: string; onClose: () => void }) {
  const [saved, setSaved] = useState<ZoneConfig | null>(null);
  const [draft, setDraft] = useState<ZoneConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const dialog = useRef<HTMLDivElement>(null);
  useDialogFocus(dialog);

  useEffect(() => {
    const ctl = new AbortController();
    api.zoneConfig(playerId, ctl.signal)
      .then((c) => { setSaved(c); setDraft(c); })
      .catch((e: Error) => e.name !== "AbortError" && setError(e.message));
    return () => ctl.abort();
  }, [playerId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const set = <K extends keyof ZoneConfig>(key: K, value: ZoneConfig[K]) => setDraft((d) => d && { ...d, [key]: value });

  const save = async () => {
    if (!draft || !saved) return;
    setBusy(true);
    setError(null);
    try {
      const changes: Parameters<typeof api.saveZoneConfig>[1] = {};
      const name = draft.name.trim();
      if (name && name !== saved.name) changes.name = name;
      if (draft.icon !== saved.icon) changes.icon = draft.icon;
      if (draft.crossfade_s !== saved.crossfade_s) changes.crossfade_s = draft.crossfade_s;
      if (draft.replay_gain !== saved.replay_gain) changes.replay_gain = draft.replay_gain;
      if (draft.remote_gain_db !== saved.remote_gain_db) changes.remote_gain_db = draft.remote_gain_db;
      if (Object.keys(changes).length) await api.saveZoneConfig(playerId, changes);
      if (draft.volume_mode !== saved.volume_mode || draft.fixed_volume !== saved.fixed_volume || draft.max_volume !== saved.max_volume) {
        await api.saveVolumeSettings(playerId, {
          volume_mode: draft.volume_mode, fixed_volume: draft.fixed_volume, max_volume: draft.max_volume,
        });
      }
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const fixedNow = draft?.volume_mode === "fixed" && (saved?.volume_mode !== "fixed" || draft.fixed_volume !== saved.fixed_volume);

  return (
    <>
      <div className="zs-backdrop" onClick={onClose} />
      <div ref={dialog} className="zs-dialog" role="dialog" aria-modal="true" aria-label="Lautsprecher einstellen">
        <h2 className="zs-title">Lautsprecher einstellen</h2>
        {error && <div className="notice">{error}</div>}
        {!draft ? (!error && <p className="muted">Lädt …</p>) : (
          <>
            <div className="zs-top">
              <label className="zs-field zs-name">
                <span className="zs-label">Name</span>
                <input value={draft.name} maxLength={60} onChange={(e) => set("name", e.target.value)} />
                <span className="small muted">{draft.model}</span>
              </label>
              <div className="zs-field zs-symbol">
                <span className="zs-label">Symbol</span>
                <button type="button" className="zs-icon-btn" onClick={() => setPicking((p) => !p)} aria-expanded={picking}
                  aria-label="Symbol ändern">
                  <ZoneIcon icon={draft.icon} />
                </button>
                <button type="button" className="linklike small" onClick={() => setPicking((p) => !p)}>Symbol ändern</button>
              </div>
            </div>
            {picking && (
              <div className="zs-icons" role="radiogroup" aria-label="Symbol">
                {Object.entries(ZONE_ICONS).map(([id, z]) => (
                  <button key={id} type="button" role="radio" aria-checked={(draft.icon ?? "streamer") === id}
                    className={(draft.icon ?? "streamer") === id ? "on" : ""}
                    onClick={() => { set("icon", id); setPicking(false); }}>
                    <z.icon />
                    <span>{z.label}</span>
                  </button>
                ))}
              </div>
            )}

            <h3 className="zs-head">Wiedergabe</h3>
            <Row label="Überblendzeit" hint="Lässt Titel ineinander übergehen">
              <select value={draft.crossfade_s} onChange={(e) => set("crossfade_s", Number(e.target.value))}>
                {CROSSFADE.map((s) => <option key={s} value={s}>{s === 0 ? "Aus" : `${s} Sekunden`}</option>)}
              </select>
            </Row>
            <Row label="Lautstärkeanpassung" hint="Gleicht laute und leise Aufnahmen an">
              <select value={draft.replay_gain} onChange={(e) => set("replay_gain", e.target.value as ZoneConfig["replay_gain"])}>
                {REPLAY_GAIN.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
              </select>
            </Row>
            <Row label="Anpassung bei Streams" hint="Wenn ein Stream keine Angabe zur Lautheit hat">
              <select value={draft.remote_gain_db} onChange={(e) => set("remote_gain_db", Number(e.target.value))}>
                {REMOTE_GAIN.map((db) => <option key={db} value={db}>{db === 0 ? "0 dB" : `${db} dB`}</option>)}
              </select>
            </Row>

            <h3 className="zs-head">Lautstärke</h3>
            <Row label="Lautstärkeregelung" hint="Fest, wenn du am Verstärker regelst">
              <select value={draft.volume_mode} onChange={(e) => set("volume_mode", e.target.value as ZoneConfig["volume_mode"])}>
                <option value="variable">Variabel</option>
                <option value="fixed">Fest</option>
              </select>
            </Row>
            {draft.volume_mode === "fixed" ? (
              <Row label="Feste Lautstärke">
                <select value={draft.fixed_volume} onChange={(e) => set("fixed_volume", Number(e.target.value))}>
                  {[100, 90, 80, 70, 60, 50].map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Row>
            ) : (
              <Row label="Höchstlautstärke">
                <select value={draft.max_volume ?? ""} onChange={(e) => set("max_volume", e.target.value ? Number(e.target.value) : null)}>
                  {MAX_VOLUME.map((v) => <option key={v ?? "none"} value={v ?? ""}>{v == null ? "Kein Limit" : v}</option>)}
                </select>
              </Row>
            )}
            {fixedNow && <p className="small zs-warn">Beim Speichern wird die Lautstärke sofort auf {draft.fixed_volume} gesetzt.</p>}

          </>
        )}
        <div className="zs-actions">
          <button type="button" className="btn" onClick={onClose}>Abbrechen</button>
          <button type="button" className="btn primary" disabled={!draft || busy} onClick={save}>
            {busy ? "Speichert …" : "Speichern"}
          </button>
        </div>
      </div>
    </>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="zs-row">
      <span className="zs-row-label">
        {label}
        {hint && <span className="small muted">{hint}</span>}
      </span>
      {children}
    </label>
  );
}
