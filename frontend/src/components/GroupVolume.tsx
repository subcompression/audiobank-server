import { api } from "../api";
import type { SyncGroup, ZoneOverview } from "../types";
import { Lock, NavVolume } from "./icons";
import { useLevel } from "./useLevel";

/** The sync group a player belongs to (only real groups, 2+ players). */
export function groupOf(overview: ZoneOverview | null | undefined, playerId: string | null | undefined): SyncGroup | undefined {
  if (!overview || !playerId) return undefined;
  return overview.sync_groups.find((g) => g.member_ids.length > 1 && g.member_ids.includes(playerId));
}

/** "Küche + Bad + Wohnzimmer" – the selected player first. */
export function groupName(group: SyncGroup, firstId?: string | null): string {
  const names = group.member_ids.map((id, i) => ({ id, name: group.member_names[i] ?? id }));
  names.sort((a, b) => Number(b.id === firstId) - Number(a.id === firstId));
  return names.map((n) => n.name).join(" + ");
}

/** Short label for the top bar: "Küche + 2". */
export function zoneLabel(overview: ZoneOverview | null | undefined, playerId: string | null | undefined): string | null {
  const player = overview?.players.find((p) => p.playerid === playerId);
  if (!player) return null;
  const group = groupOf(overview, playerId);
  return group ? `${player.name} + ${group.member_ids.length - 1}` : player.name;
}

/** The group's loudness: the average of its adjustable members (null: all of them are fixed). */
export function groupLevel(overview: ZoneOverview, group: SyncGroup): number | null {
  const fixed = (id: string) => overview.settings.find((s) => s.player_id === id)?.volume_mode === "fixed";
  const adjustable = group.member_ids.filter((id) => !fixed(id) && overview.volumes?.[id] !== undefined);
  return adjustable.length
    ? Math.round(adjustable.reduce((sum, id) => sum + (overview.volumes?.[id] ?? 0), 0) / adjustable.length)
    : null;
}

/** One fader for the whole group: moves every adjustable member by the same amount (Roon-like);
 *  fixed members stay where they are. */
export function GroupFader({ overview, group }: { overview: ZoneOverview; group: SyncGroup }) {
  const level = groupLevel(overview, group);
  const [value, change] = useLevel(level ?? 0, (v) => api.groupVolume(group.member_ids[0], v));

  if (level === null) {
    return <div className="zone-fader note small muted"><Lock style={{ width: 12, height: 12, verticalAlign: -1 }} /> Alle Lautsprecher mit fester Lautstärke</div>;
  }
  return (
    <div className="zone-fader group-fader">
      <span className="icon-btn" aria-hidden><NavVolume /></span>
      <input type="range" min={0} max={100} value={value} aria-label="Lautstärke der Gruppe"
        onChange={(e) => change(Number(e.target.value))} />
      <span className="val">{value}</span>
    </div>
  );
}
