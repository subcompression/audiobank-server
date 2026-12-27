package de.audiobank.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

public class ZonesTest {
    private static final String ME = "02:4c:4e:00:00:01";

    private static JSONObject overview(String groups) throws Exception {
        return new JSONObject("""
            {"players":[
              {"playerid":"k","name":"Küche","model":"squeezelite","isplaying":true},
              {"playerid":"b","name":"Bad","model":"squeezelite","isplaying":false},
              {"playerid":"w","name":"Wohnzimmer","model":"wiim","isplaying":true},
              {"playerid":"x","name":"Aus","model":"squeezelite","isplaying":false},
              {"playerid":"02:4c:4e:00:00:01","name":"Handy","model":"http","isplaying":true},
              {"playerid":"02:4c:4e:00:00:02","name":"Tablet","model":"http","isplaying":true}],
             "sync_groups":%s,
             "settings":[
              {"player_id":"k","volume_mode":"variable","max_volume":60},
              {"player_id":"b","volume_mode":"variable","max_volume":null},
              {"player_id":"w","volume_mode":"fixed","fixed_volume":100,"max_volume":null}],
             "volumes":{"k":20,"b":31,"w":100,"02:4c:4e:00:00:01":50}}""".formatted(groups));
    }

    private static Zones.Target target(String groups, String zone) throws Exception {
        return Zones.target(overview(groups), zone, ME);
    }

    @Test
    public void singleRoomWithItsLimit() throws Exception {
        Zones.Target t = target("[]", "k");
        assertEquals(Zones.Kind.ROOM, t.kind);
        assertEquals(20, t.level);
        assertEquals(60, t.max);
        assertTrue(t.playing);
        assertEquals(100, target("[]", "b").max);
    }

    @Test
    public void fixedRoomIsNeverAdjustable() throws Exception {
        Zones.Target t = target("[]", "w");
        assertEquals(Zones.Kind.FIXED, t.kind);
        assertFalse(t.adjustable());
    }

    @Test
    public void groupLeavesFixedMembersOut() throws Exception {
        Zones.Target t = target("[{\"member_ids\":[\"w\",\"k\",\"b\"]}]", "w");
        assertEquals(Zones.Kind.GROUP, t.kind);
        assertEquals(26, t.level);
        assertEquals("Wohnzimmer + 2", t.name);
        assertEquals(Zones.Kind.FIXED, target("[{\"member_ids\":[\"w\",\"x\"]}]", "x").kind);
    }

    @Test
    public void phones() throws Exception {
        assertEquals(Zones.Kind.THIS_PHONE, target("[]", ME).kind);
        assertEquals(Zones.Kind.OTHER_DEVICE, target("[]", "02:4c:4e:00:00:02").kind);
    }

    @Test
    public void unknownOrDisconnected() throws Exception {
        assertEquals(Zones.Kind.NONE, target("[]", "x").kind);
        assertEquals(Zones.Kind.NONE, target("[]", "gone").kind);
        assertEquals(Zones.Kind.NONE, Zones.target(null, "k", ME).kind);
    }
}
