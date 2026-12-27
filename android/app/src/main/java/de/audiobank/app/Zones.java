package de.audiobank.app;

import org.json.JSONArray;
import org.json.JSONObject;

/** What the volume keys act on, worked out from the server's zone overview (GET /api/players). */
final class Zones {
    /** Ids of browser and phone players start like this (see frontend/src/phone.ts). */
    static final String PHONE_PREFIX = "02:4c:4e:";

    enum Kind {
        /** one adjustable speaker */ ROOM,
        /** speakers playing together, at least one of them adjustable */ GROUP,
        /** fixed volume, never touched */ FIXED,
        /** this phone plays: its own volume counts */ THIS_PHONE,
        /** another phone or browser plays: only adjustable over there */ OTHER_DEVICE,
        /** nothing selected, or not known yet */ NONE
    }

    static final class Target {
        final Kind kind;
        final String id;
        final String name;
        final int level;
        final int max;
        final boolean playing;

        Target(Kind kind, String id, String name, int level, int max, boolean playing) {
            this.kind = kind;
            this.id = id;
            this.name = name;
            this.level = level;
            this.max = max;
            this.playing = playing;
        }

        boolean adjustable() {
            return kind == Kind.ROOM || kind == Kind.GROUP;
        }
    }

    static final Target NOTHING = new Target(Kind.NONE, null, "", 0, 100, false);

    private Zones() {}

    static Target target(JSONObject overview, String zoneId, String phoneId) {
        if (overview == null || zoneId == null) return NOTHING;
        JSONObject player = find(overview.optJSONArray("players"), "playerid", zoneId);
        if (player == null) return NOTHING;
        String name = player.optString("name", zoneId);
        boolean playing = player.optBoolean("isplaying");

        if (zoneId.equals(phoneId)) return new Target(Kind.THIS_PHONE, zoneId, name, 0, 100, playing);
        if (zoneId.startsWith(PHONE_PREFIX) || "http".equals(player.optString("model"))) {
            return new Target(Kind.OTHER_DEVICE, zoneId, name, 0, 100, playing);
        }

        JSONArray members = groupOf(overview, zoneId);
        if (members != null) {
            String label = name + " + " + (members.length() - 1);
            int sum = 0;
            int n = 0;
            int max = 0;
            for (int i = 0; i < members.length(); i++) {
                String id = members.optString(i);
                if (fixed(overview, id) || !hasVolume(overview, id)) continue;
                sum += volume(overview, id);
                max = Math.max(max, limit(overview, id));
                n++;
            }
            return n == 0
                    ? new Target(Kind.FIXED, zoneId, label, 0, 100, playing)
                    : new Target(Kind.GROUP, zoneId, label, Math.round((float) sum / n), max, playing);
        }
        if (fixed(overview, zoneId)) return new Target(Kind.FIXED, zoneId, name, 0, 100, playing);
        if (!hasVolume(overview, zoneId)) return new Target(Kind.NONE, zoneId, name, 0, 100, playing);
        return new Target(Kind.ROOM, zoneId, name, volume(overview, zoneId), limit(overview, zoneId), playing);
    }

    private static JSONArray groupOf(JSONObject overview, String id) {
        JSONArray groups = overview.optJSONArray("sync_groups");
        for (int i = 0; groups != null && i < groups.length(); i++) {
            JSONObject group = groups.optJSONObject(i);
            JSONArray members = group == null ? null : group.optJSONArray("member_ids");
            if (members == null || members.length() < 2) continue;
            for (int k = 0; k < members.length(); k++) {
                if (id.equals(members.optString(k))) return members;
            }
        }
        return null;
    }

    private static boolean fixed(JSONObject overview, String id) {
        JSONObject s = find(overview.optJSONArray("settings"), "player_id", id);
        return s != null && "fixed".equals(s.optString("volume_mode"));
    }

    private static int limit(JSONObject overview, String id) {
        JSONObject s = find(overview.optJSONArray("settings"), "player_id", id);
        return s == null || s.isNull("max_volume") ? 100 : s.optInt("max_volume", 100);
    }

    private static boolean hasVolume(JSONObject overview, String id) {
        JSONObject volumes = overview.optJSONObject("volumes");
        return volumes != null && volumes.has(id);
    }

    private static int volume(JSONObject overview, String id) {
        return Math.abs(overview.optJSONObject("volumes").optInt(id));
    }

    private static JSONObject find(JSONArray list, String key, String value) {
        for (int i = 0; list != null && i < list.length(); i++) {
            JSONObject o = list.optJSONObject(i);
            if (o != null && value.equals(o.optString(key))) return o;
        }
        return null;
    }
}
