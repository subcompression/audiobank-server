import { api } from "../api";
import { isBrowserZone } from "../phone";
import { useZone } from "../state";
import { GroupFader, groupName, groupOf } from "./GroupVolume";
import { Lock, NavMute, NavVolume } from "./icons";
import { notify } from "./notify";
import { useLevel } from "./useLevel";

/** Volume slider – or, for fixed zones, a lock notice instead of a control. */
export function VolumeControl() {
  const { zoneId, status, overview } = useZone();
  if (!zoneId || !status) return null;

  const group = groupOf(overview, zoneId);
  if (group && overview) {
    return (
      <div className="group-volume">
        <div className="small muted">Gruppe: {groupName(group, zoneId)}</div>
        <GroupFader key={group.member_ids.join()} overview={overview} group={group} />
      </div>
    );
  }

  if (isBrowserZone(zoneId)) {
    return <div className="fixed-vol">Lautstärke mit den Tasten am Gerät</div>;
  }
  if (status.volume_fixed) {
    return (
      <div className="fixed-vol" title="In den Einstellungen des Lautsprechers festgelegt">
        <Lock /> Feste Lautstärke {status.volume_max ?? Math.abs(status.volume ?? 0)}
      </div>
    );
  }

  return <Fader key={zoneId} id={zoneId} volume={Math.abs(status.volume ?? 0)} max={status.volume_max ?? 100} muted={status.muted} />;
}

function Fader({ id, volume, max, muted }: { id: string; volume: number; max: number; muted: boolean }) {
  const { patchStatus } = useZone();
  const [value, change] = useLevel(volume, (v) => api.volume(id, v));
  return (
    <div className="volume">
      <button
        className="icon-btn"
        aria-label={muted ? "Stummschaltung aufheben" : "Stumm schalten"}
        onClick={() => {
          patchStatus({ muted: !muted });
          api.mute(id, !muted).catch((e: Error) => { patchStatus({ muted }); notify(e.message); });
        }}
      >
        {muted ? <NavMute /> : <NavVolume />}
      </button>
      <input
        type="range"
        min={0}
        max={max}
        value={Math.min(value, max)}
        aria-label="Lautstärke" title="Lautstärke"
        onChange={(e) => change(Number(e.target.value))}
      />
      <span className="val">{value}</span>
    </div>
  );
}
