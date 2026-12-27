import { useEffect, useState } from "react";
import { api } from "../api";
import { connect, disconnect, isBrowserZone, isGonePhone, phoneId, phoneName, setPhoneName, usePhoneState } from "../phone";
import { useZone } from "../state";
import type { Player } from "../types";
import { GroupFader, groupName } from "./GroupVolume";
import { Gear, Link, Lock, NavMute, NavVolume } from "./icons";
import { attempt } from "./notify";
import { useLevel } from "./useLevel";
import { useSheetDrag } from "./useSheetDrag";
import { ZoneIcon, ZoneSettingsDialog } from "./ZoneSettingsDialog";

/** Zone switcher: pick the active zone, power, and group players into the active zone. */
export function ZoneSheet({ onClose }: { onClose: () => void }) {
  const { overview, zoneId, setZoneId } = useZone();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  const [settingsFor, setSettingsFor] = useState<string | null>(null);
  const drag = useSheetDrag(onClose);

  useEffect(() => {
    if (settingsFor) return; // Escape closes the settings dialog first
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, settingsFor]);

  if (!overview) return null;
  const groupOf = (id: string) => overview.sync_groups.find((g) => g.member_ids.includes(id));
  const settingsOf = (id: string) => overview.settings.find((s) => s.player_id === id);
  const active = overview.players.find((p) => p.playerid === zoneId);
  const activeGroup = zoneId ? groupOf(zoneId) : undefined;
  const isHidden = (id: string) => !!settingsOf(id)?.hidden;
  // the selected zone stays visible even when hidden, so it can always be controlled
  const players = overview.players.filter((p) => !isGonePhone(p) || p.playerid === zoneId);
  const shown = players.filter((p) => !isHidden(p.playerid) || p.playerid === zoneId);
  const hidden = players.filter((p) => isHidden(p.playerid) && p.playerid !== zoneId);

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const state = (p: Player) =>
    !p.connected ? "nicht verbunden" : !p.power ? "aus" : p.isplaying ? "spielt" : "bereit";
  // the phone/browser zone has no Lyrion settings worth changing
  const gear = (p: Player) => !isBrowserZone(p.playerid, p.model) && (
    <button type="button" className="icon-btn zone-gear" aria-label={`Einstellungen für ${p.name}`} title="Einstellungen"
      onClick={() => setSettingsFor(p.playerid)}>
      <Gear />
    </button>
  );

  return (
    <>
      <div className="sheet-backdrop" onClick={onClose} />
      <div className="sheet" role="dialog" aria-modal="true" aria-label="Lautsprecher" ref={drag.sheetRef} {...drag.sheetProps}>
        <div className="grab-area" {...drag.handleProps} aria-hidden><div className="grab" /></div>
        <div className="kicker">Lautsprecher</div>
        {error && <div className="notice" style={{ marginTop: 10 }}>{error}</div>}
        <ThisDevice onSelect={(id) => { setZoneId(id); onClose(); }} known={overview.players.some((p) => p.playerid === phoneId() && p.connected)} />
        {shown.map((p) => {
          const group = groupOf(p.playerid);
          if (group && group.member_ids.length > 1) {
            // a group is one card, shown at the place of its first visible member
            const first = shown.find((q) => group.member_ids.includes(q.playerid));
            if (first?.playerid !== p.playerid) return null;
            const members = group.member_ids
              .map((id) => overview.players.find((q) => q.playerid === id))
              .filter((q): q is Player => !!q);
            const selected = !!zoneId && group.member_ids.includes(zoneId);
            const playing = members.some((m) => m.isplaying);
            const allOn = members.every((m) => m.power);
            return (
              <div key={`g-${group.member_ids.join()}`} className={`zone group-card ${selected ? "selected" : ""}`}>
                <div className="head">
                  <span className="dot" style={{ width: 10, height: 10, borderRadius: "50%", background: playing ? "var(--ok)" : "var(--text-3)" }} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="name"><Link style={{ width: 15, height: 15, verticalAlign: -2 }} /> {groupName(group, zoneId)}</div>
                    <div className="model">Gruppe · {members.length} Lautsprecher · {playing ? "spielt" : allOn ? "bereit" : "teilweise aus"}</div>
                  </div>
                  {!selected && (
                    <button className="btn primary" onClick={() => { setZoneId(members[0].playerid); onClose(); }}>
                      Hier hören
                    </button>
                  )}
                </div>
                <GroupFader overview={overview} group={group} />
                <div className="members">
                  {members.map((m) => {
                    const fixed = settingsOf(m.playerid)?.volume_mode === "fixed";
                    return (
                      <div key={m.playerid} className="member">
                        <div className="member-head">
                          <ZoneIcon icon={settingsOf(m.playerid)?.icon} className="zone-icon small-icon" />
                          <span className="member-name">{m.name}</span>
                          {fixed && <span className="small muted"><Lock style={{ width: 11, height: 11, verticalAlign: -1 }} /> fest {settingsOf(m.playerid)?.fixed_volume}</span>}
                          {!m.connected && <span className="small muted">nicht verbunden</span>}
                          <button className="linklike small" disabled={busy !== null}
                            onClick={() => run(`ug-${m.playerid}`, () => api.leaveGroup(m.playerid))}>Aus Gruppe lösen</button>
                          {gear(m)}
                        </div>
                        {m.connected && (
                          <ZoneFader id={m.playerid} browser={false} fixed={fixed}
                            volume={overview.volumes?.[m.playerid]} muted={!!overview.muted?.includes(m.playerid)}
                            max={settingsOf(m.playerid)?.max_volume ?? 100} />
                        )}
                      </div>
                    );
                  })}
                </div>
                <div className="actions">
                  <button className="btn" disabled={busy !== null}
                    onClick={() => run(`gpw-${members[0].playerid}`, () => api.groupPower(members[0].playerid, !allOn))}>
                    {allOn ? "Gruppe ausschalten" : "Gruppe einschalten"}
                  </button>
                </div>
              </div>
            );
          }
          const selected = p.playerid === zoneId;
          const inActiveGroup = !!activeGroup && activeGroup.member_ids.includes(p.playerid);
          const fixed = settingsOf(p.playerid)?.volume_mode === "fixed";
          return (
            <div key={p.playerid} className={`zone ${selected ? "selected" : ""}`}>
              <div className="head">
                <span className={`zone-icon-wrap ${p.isplaying ? "on" : ""}`} title={state(p)}>
                  <ZoneIcon icon={settingsOf(p.playerid)?.icon} className="zone-icon" />
                  <span className="dot" style={{ background: p.isplaying ? "var(--ok)" : p.connected && p.power ? "var(--text-3)" : "var(--line-strong)" }} />
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="name">{p.name}</div>
                  <div className="model">
                    {p.modelname ?? p.model} · {state(p)}
                    {fixed && <> · <Lock style={{ width: 12, height: 12, verticalAlign: -1 }} /> feste Lautstärke</>}
                  </div>
                </div>
                {!selected && (
                  <button className="btn primary" onClick={() => { setZoneId(p.playerid); onClose(); }}>
                    Hier hören
                  </button>
                )}
                {gear(p)}
              </div>
              {p.connected && (
                <ZoneFader id={p.playerid} browser={isBrowserZone(p.playerid, p.model)} fixed={fixed}
                  volume={overview.volumes?.[p.playerid]} muted={!!overview.muted?.includes(p.playerid)}
                  max={settingsOf(p.playerid)?.max_volume ?? 100} />
              )}
              <div className="actions">
                {p.canpoweroff && (
                  <button className="btn" disabled={busy !== null} onClick={() => run(`pw-${p.playerid}`, () => api.power(p.playerid, !p.power))}>
                    {p.power ? "Ausschalten" : "Einschalten"}
                  </button>
                )}
                {!selected && active && !isBrowserZone(p.playerid, p.model) && !isBrowserZone(active.playerid, active.model) && (
                  inActiveGroup ? (
                    <button className="btn" disabled={busy !== null} onClick={() => run(`ug-${p.playerid}`, () => api.leaveGroup(p.playerid))}>
                      Aus Gruppe lösen
                    </button>
                  ) : (
                    <button className="btn" disabled={busy !== null} onClick={() => run(`g-${p.playerid}`, () => api.joinZone(active.playerid, p.playerid))}>
                      {activeGroup && activeGroup.member_ids.length > 1 ? "Zur Gruppe hinzufügen" : <>Mit „{active.name}“ gruppieren</>}
                    </button>
                  )
                )}
                {!selected && (
                  <button className="btn ghost" disabled={busy !== null} title="Nur aus dieser Liste. Du kannst ihn jederzeit wieder einblenden."
                    onClick={() => run(`h-${p.playerid}`, () => api.setHidden(p.playerid, true))}>
                    Ausblenden
                  </button>
                )}
              </div>
            </div>
          );
        })}
        {hidden.length > 0 && (
          <div className="hidden-zones">
            <button className="btn ghost" onClick={() => setShowHidden((v) => !v)} aria-expanded={showHidden}>
              {showHidden ? "Ausgeblendete verbergen" : `Ausgeblendet (${hidden.length})`}
            </button>
            {showHidden && hidden.map((p) => (
              <div key={p.playerid} className="hidden-zone">
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div>{p.name}</div>
                  <div className="small muted">{p.modelname ?? p.model} · {state(p)}</div>
                </div>
                <button className="btn" disabled={busy !== null} onClick={() => run(`s-${p.playerid}`, () => api.setHidden(p.playerid, false))}>
                  Einblenden
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
      {settingsFor && <ZoneSettingsDialog playerId={settingsFor} onClose={() => setSettingsFor(null)} />}
    </>
  );
}

const PHONE_STATES = {
  off: "aus",
  connecting: "verbindet …",
  on: "verbunden",
  "needs-tap": "zum Fortsetzen antippen",
  error: "Verbindung fehlgeschlagen",
};

/** Switch: this phone/browser as a zone (LMS HTTP player). */
function ThisDevice({ onSelect, known }: { onSelect: (id: string) => void; known: boolean }) {
  const state = usePhoneState();
  const [name, setName] = useState(phoneName());
  const [selectWhenReady, setSelectWhenReady] = useState(false);

  // jump to the new zone as soon as LMS lists it
  useEffect(() => {
    if (selectWhenReady && known) {
      setSelectWhenReady(false);
      onSelect(phoneId());
    }
  }, [selectWhenReady, known, onSelect]);

  const on = state !== "off";
  return (
    <div className="zone this-device">
      <div className="head">
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="name">Auf diesem Gerät hören</div>
          <div className="model">{PHONE_STATES[state]}</div>
        </div>
        {on && state !== "needs-tap" && state !== "error" ? (
          <button className="btn" onClick={() => void disconnect()}>Ausschalten</button>
        ) : (
          <button className="btn primary"
            onClick={() => { setSelectWhenReady(true); void connect(); }}>
            {state === "needs-tap" || state === "error" ? "Verbinden" : "Einschalten"}
          </button>
        )}
      </div>
      <label className="small muted device-name">
        Name
        <input value={name} maxLength={40} onChange={(e) => setName(e.target.value)}
          onBlur={() => setPhoneName(name)} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
      </label>
      <p className="small muted" style={{ margin: "6px 0 0" }}>
        Die App muss dafür geöffnet bleiben, gern im Hintergrund. Die Lautstärke regelst du am Gerät.
      </p>
    </div>
  );
}

/** Horizontal volume fader per zone. Fixed zones and browser zones have none. */
function ZoneFader({ id, browser, fixed, volume, muted, max }: {
  id: string; browser: boolean; fixed: boolean; volume: number | undefined; muted: boolean; max: number;
}) {
  const [level, change] = useLevel(volume ?? 0, (v) => api.volume(id, v));

  if (browser) return <div className="zone-fader note small muted">Lautstärke mit den Tasten am Gerät</div>;
  if (fixed || volume === undefined) return null;

  const value = Math.min(level, max);
  return (
    <div className="zone-fader">
      <button className="icon-btn" aria-label={muted ? "Stummschaltung aufheben" : "Stumm schalten"}
        onClick={() => void attempt(() => api.mute(id, !muted))}>
        {muted ? <NavMute /> : <NavVolume />}
      </button>
      <input type="range" min={0} max={max} value={value} aria-label="Lautstärke"
        onChange={(e) => change(Number(e.target.value))} />
      <span className="val">{value}</span>
    </div>
  );
}
