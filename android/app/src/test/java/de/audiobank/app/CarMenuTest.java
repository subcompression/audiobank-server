package de.audiobank.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

public class CarMenuTest {
    private static final String BOOK = "00000000a0000000"; // number 10 on the phone
    private static final String KEPT = "{'items': ["
            + "{'id': 1000000000010, 'title': 'Mr. Nice', 'feed': 'Howard Marks', 'state': 'ready', 'position': 3600, 'duration': 12600, 'has_cover': true, 'cover_file': '/x/cover'},"
            + "{'id': 7, 'title': 'Folge 7', 'feed': 'Zeitsprung', 'state': 'ready', 'position': 0, 'duration': 1800},"
            + "{'id': 8, 'title': 'Folge 8', 'feed': 'Zeitsprung', 'state': 'loading'}]}";
    private static final String PODCASTS = "{'feeds': [{'id': 3, 'title': 'Zeitsprung', 'image': '/api/podcasts/image?u=z', 'new': 2}],"
            + "'continue': [{'id': 9, 'title': 'Folge 9', 'feed_title': 'Zeitsprung', 'position_s': 600, 'duration_s': 1200, 'played': false, 'image': null}],"
            + "'later': [], 'new': [{'id': 7, 'title': 'Folge 7', 'feed_title': 'Zeitsprung'}, {'id': 9, 'title': 'Folge 9'}, {'id': 10, 'title': 'Folge 10', 'feed_title': 'Zeitsprung', 'position_s': 0, 'duration_s': null}]}";
    private static final String BOOKS = "[{'id': '" + BOOK + "', 'title': 'Mr. Nice', 'elapsed_s': 1, 'duration_s': 12600},"
            + "{'id': '00000000b0000000', 'title': 'Momo', 'author': 'Michael Ende', 'coverid': 'ab12', 'elapsed_s': 0, 'duration_s': 7200, 'finished': false}]";

    private static String get(String path) throws IOException {
        switch (path) {
            case "/api/podcasts": return PODCASTS;
            case "/api/audiobooks": return BOOKS;
            case "/api/home?recent=40&releases=1&discover=1":
                return "{'recent': [{'album': 'Pink Moon', 'artist': 'Nick Drake', 'lms_album_id': 5, 'remote': false, 'coverid': 'c5', 'source': 'local', 'podcast': null},"
                        + "{'album': 'Spiderland', 'artist': 'Slint', 'lms_album_id': null, 'remote': true, 'artwork_url': '/imageproxy/a b/c.jpg', 'source': 'tidal'},"
                        + "{'album': null, 'title': 'Radio', 'remote': true, 'source': 'radio'},"
                        + "{'album': 'Zeitsprung', 'artist': 'x', 'remote': true, 'source': 'podcast', 'podcast': {'feed_id': 3}},"
                        + "{'album': 'Pink Moon', 'artist': 'Nick Drake', 'lms_album_id': 6, 'remote': false, 'source': 'local'}]}";
            case "/api/lms/albums?sort=new&start=2&limit=100": return "[]";
            case "/api/lms/albums?sort=new&start=0&limit=100": return "[{'id': 21, 'album': 'Neu', 'artist': 'Low', 'artwork_track_id': 'n1'}, {'id': 20, 'album': 'Vorher', 'artist': 'Low'}]";
            case "/api/mixes": return "{'mixes': [{'number': 1, 'seed': {'id': 4, 'name': 'Low'}, 'artists': [{'name': 'Low'}, {'name': 'Slint'}]}]}";
            default: throw new IOException(path);
        }
    }

    private static List<String> lines(List<CarMenu.Entry> all) {
        List<String> out = new ArrayList<>();
        for (CarMenu.Entry e : all) out.add(e.group + " | " + e.id + " | " + e.title + " | " + e.text);
        return out;
    }

    @Test
    public void booksPreferThePhone() throws Exception {
        List<CarMenu.Entry> got = CarMenu.load(CarMenu.BOOKS, CarMenuTest::get, KEPT);
        assertEquals(List.of("null | local:1000000000010 | Mr. Nice | Howard Marks · noch 2 Std. 30 Min. · auf dem Handy",
                "null | book:00000000b0000000 | Momo | Michael Ende · 2 Std."), lines(got));
        assertEquals("/x/cover", got.get(0).picture);
        assertEquals("/api/lms/artwork/ab12?size=512", got.get(1).picture);
    }

    @Test
    public void podcastsInGroups() throws Exception {
        List<CarMenu.Entry> got = CarMenu.load(CarMenu.PODCASTS, CarMenuTest::get, KEPT);
        assertEquals(List.of("Weiterhören | episode:9 | Folge 9 | Zeitsprung · noch 10 Min.",
                "Auf diesem Handy | local:7 | Folge 7 | Zeitsprung · 30 Min. · auf dem Handy",
                "Neue Folgen | episode:10 | Folge 10 | Zeitsprung",
                "Alle Podcasts | feed:3 | Zeitsprung | 2 neue Folgen"), lines(got));
        assertTrue(got.get(3).folder);
        assertEquals(0.5, got.get(0).done, 0.001);
    }

    @Test
    public void recentMusicWithWhatWasBegun() throws Exception {
        List<CarMenu.Entry> got = CarMenu.load(CarMenu.RECENT, CarMenuTest::get, KEPT);
        assertEquals(5, got.size());
        assertEquals("mix:4", got.get(4).id);
        assertEquals("local:1000000000010", got.get(0).id);
        assertEquals("episode:9", got.get(1).id);
        assertEquals("album:5", got.get(2).id);
        assertEquals("/api/lms/image?size=512&path=%2Fimageproxy%2Fa%20b%2Fc.jpg", got.get(3).picture);
        CarMenu.Command c = CarMenu.command(got.get(3).id);
        assertEquals("/album", c.path);
        assertEquals("Slint", c.body.getString("artist"));
        assertEquals("Spiderland", c.body.getString("title"));
    }

    @Test
    public void withoutServerOnlyThePhone() throws Exception {
        assertEquals(List.of("Keine Verbindung: auf diesem Handy | local:7 | Folge 7 | Zeitsprung · 30 Min. · auf dem Handy"),
                lines(CarMenu.load(CarMenu.PODCASTS, null, KEPT)));
        assertEquals(2, CarMenu.load(CarMenu.RECENT, null, KEPT).size());
    }

    @Test
    public void mixesAndCommands() throws Exception {
        List<CarMenu.Entry> got = CarMenu.mixes(new JSONObject("{'mixes': [{'number': 1, 'seed': {'id': 4, 'name': 'Low'}, 'artists': [{'name': 'Low'}, {'name': 'Slint'}, {'name': 'Codeine'}]}]}"));
        assertEquals(List.of("Deine Mixe | mix:4 | Mix 1: Low | Slint, Codeine"), lines(got));
        assertEquals(4, CarMenu.command("mix:4").body.getInt("seed_id"));
        assertNull(CarMenu.command("local:4"));
        assertNull(CarMenu.command("rubbish"));
    }

    @Test
    public void newestAlbumsAtOnce() throws Exception {
        List<String> got = lines(CarMenu.load(CarMenu.ALBUMS, CarMenuTest::get, KEPT));
        assertEquals("Sortieren nach | albums:artist | Künstler A–Z | ", got.get(0));
        assertEquals(List.of("Zuletzt hinzugefügt | album:21 | Neu | Low", "Zuletzt hinzugefügt | album:20 | Vorher | Low"), got.subList(5, 7));
    }

    private static String album(int id, String artist, String title, int year, int versions) {
        return "{'id': " + id + ", 'artist': '" + artist + "', 'album': '" + title + "', 'year': " + year + ", 'versions': "
                + (versions == 2 ? "[{}, {}]" : "[{}]") + "}";
    }

    @Test
    public void albumsSorted() throws Exception {
        CarMenu.forgetAlbums();
        StringBuilder many = new StringBuilder("[");
        for (int i = 0; i < 100; i++) many.append(album(100 + i, i < 95 ? "Sade" : "Slint", "S" + i, 1994, 1)).append(i < 99 ? "," : "]");
        List<String> asked = new ArrayList<>();
        CarMenu.Get server = path -> {
            asked.add(path);
            if (path.equals("/api/audiobooks")) return "[{'id': 'x', 'album_ids': [7]}]";
            if (path.contains("start=0&")) return "[" + album(1, "The Beatles", "Help!", 1965, 2) + "," + album(2, "Björk", "Post", 1995, 1) + ","
                    + album(3, "Émilie Simon", "Végétal", 2006, 1) + "," + album(4, "2raumwohnung", "Wir", 0, 1) + ","
                    + album(5, "Diverse Interpreten", "Trainspotting", 1996, 1) + "," + album(7, "Frank Schätzing", "Limit", 2009, 1) + "]";
            return path.contains("start=7&") ? many.toString() : "[]";
        };
        assertEquals(List.of("null | albums:artist:B | B | 2 Alben", "null | albums:artist:E | E | 1 Album",
                "null | albums:artist:S | S | 100 Alben", "null | albums:artist:# | # | 1 Album",
                "null | albums:artist:Diverse Interpreten | Diverse Interpreten | 1 Album"), lines(CarMenu.load("albums:artist", server, KEPT)));
        assertEquals(List.of("null | album:1 | Help! | The Beatles", "null | album:2 | Post | Björk"), lines(CarMenu.load("albums:artist:B", server, KEPT)));
        assertEquals(List.of("null | albums:artist:S:1 | Sade: S0 – S89 | 90 Alben", "null | albums:artist:S:2 | Sade – Slint | 10 Alben"),
                lines(CarMenu.load("albums:artist:S", server, KEPT)));
        List<CarMenu.Entry> rest = CarMenu.load("albums:artist:S:2", server, KEPT);
        assertEquals(10, rest.size());
        assertEquals("album:199", rest.get(9).id);
        List<String> decades = new ArrayList<>();
        for (CarMenu.Entry e : CarMenu.load("albums:year", server, KEPT)) decades.add(e.title);
        assertEquals(List.of("2000er", "1990er", "1960er", "Ohne Jahr"), decades);
        assertEquals("the collection is asked for once", 4, asked.size());
        CarMenu.forgetAlbums();
    }

    @Test
    public void wishes() throws Exception {
        JSONObject found = new JSONObject().put("artists", new JSONArray("[{'id': 1, 'name': 'Low'}]")).put("albums", new JSONArray("[{'id': 2, 'name': 'Pink Moon'}]"));
        assertEquals("/collection-radio", CarMenu.wish("low", "", "", found).path);
        assertEquals(2, CarMenu.wish("Pink Moon", "", "", found).body.getInt("album_id"));
        assertEquals("/album", CarMenu.wish("x", "Low", "Trust", found).path);
        assertEquals("Slowdive", CarMenu.wish("Slowdive", "", "", found).body.getString("name"));
    }
}
