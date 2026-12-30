package de.audiobank.app;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** What the car's display lists, made from the server's answers and from what is kept on this phone. */
final class CarMenu {
    static final String ROOT = "root";
    static final String RECENT = "recent";
    static final String ALBUMS = "albums";
    static final String BOOKS = "books";
    static final String PODCASTS = "podcasts";
    static final String[] TABS = {RECENT, ALBUMS, BOOKS, PODCASTS}; // Android Auto shows four, not more

    private static final String NO_SERVER = "Keine Verbindung: auf diesem Handy";
    private static final int CONTINUED = 4; // begun books and episodes below what was heard last
    private static final int BEGUN_S = 120; // less was only a try
    private static final int HEARD = 12; // before the mixes
    private static final int NEWEST = 40;
    private static final int LONG = 90; // more in one list and the car cuts it off
    private static final int PAGE = 500;
    private static final Set<String> SAMPLERS = new HashSet<>(Arrays.asList("Diverse Interpreten", "Various Artists", "Verschiedene Interpreten"));
    private static final long KEEP_MS = 30 * 60_000;

    /** One line or tile. The id says what to do with it, see `command`. */
    static final class Entry {
        final String id;
        final String title;
        String text = "";
        String picture;
        String group;
        boolean folder;
        double done = -1; // share already heard, -1: does not matter
        int at; // seconds already heard

        private boolean begun() {
            return !folder && done > 0 && done < 1 && at >= BEGUN_S;
        }

        Entry(String id, String title) {
            this.id = id;
            this.title = title;
        }
    }

    /** A request that makes the phone's player play something. */
    static final class Command {
        final String path;
        final JSONObject body;

        Command(String path, JSONObject body) {
            this.path = path;
            this.body = body;
        }
    }

    interface Get {
        String get(String path) throws IOException;
    }

    private CarMenu() {}

    /**
     * The entries below one of the tabs or a podcast.
     *
     * @param server null without a connection: then only what is on the phone
     * @param kept   Episodes.describe()
     */
    static List<Entry> load(String parent, Get server, String kept) throws IOException, JSONException {
        JSONArray local = new JSONObject(kept).getJSONArray("items");
        if (server == null) return offline(parent, local);
        if (parent.startsWith("feed:")) return feed(new JSONObject(server.get("/api/podcasts/" + number(parent) + "?limit=60")), local);
        if (parent.startsWith("albums:")) return sorted(parent, server);
        switch (parent) {
            case RECENT: {
                List<Entry> begun = new ArrayList<>();
                Set<Long> bookAlbums = new HashSet<>();
                try {
                    JSONArray books = new JSONArray(server.get("/api/audiobooks"));
                    bookAlbums = albumsOf(books);
                    for (Entry e : books(books, local)) if (e.begun()) begun.add(e);
                    for (Entry e : podcasts(new JSONObject(server.get("/api/podcasts")), local)) if (e.begun()) begun.add(e);
                } catch (IOException e) {
                    begun.clear(); // the music matters more
                }
                List<Entry> out = recent(new JSONObject(server.get("/api/home?recent=40&releases=1&discover=1")), begun, bookAlbums);
                try {
                    out.addAll(mixes(new JSONObject(server.get("/api/mixes"))));
                } catch (IOException e) {
                    // then without them
                }
                return out;
            }
            case ALBUMS: return albums(music(server, "new", NEWEST));
            case BOOKS: return books(new JSONArray(server.get("/api/audiobooks")), local);
            case PODCASTS: return podcasts(new JSONObject(server.get("/api/podcasts")), local);
            default: return new ArrayList<>();
        }
    }

    // ------------------------------------------------------------ lists

    static List<Entry> offline(String parent, JSONArray local) {
        List<Entry> out = new ArrayList<>();
        for (int i = 0; i < local.length(); i++) {
            JSONObject e = local.optJSONObject(i);
            boolean book = e.optLong("id") >= Episodes.FIRST_BOOK;
            if (!ready(e) || book && parent.equals(PODCASTS) || !book && parent.equals(BOOKS)) continue;
            Entry x = local(e);
            x.group = NO_SERVER;
            out.add(x);
        }
        out.sort((a, b) -> Boolean.compare(b.done > 0 && b.done < 1, a.done > 0 && a.done < 1)); // begun ones first
        return out;
    }

    private static List<Entry> recent(JSONObject home, List<Entry> begun, Set<Long> books) throws JSONException {
        List<Entry> out = new ArrayList<>();
        JSONArray all = home.getJSONArray("recent");
        Set<String> seen = new HashSet<>();
        for (int i = 0, n = 0; i < all.length() && n < HEARD; i++) {
            JSONObject o = all.getJSONObject(i);
            String album = text(o, "album");
            String artist = text(o, "artist");
            long lms = o.optLong("lms_album_id");
            if (album.isEmpty() || books.contains(lms) || !o.isNull("podcast") || "radio".equals(o.optString("source"))) continue;
            // titles of streamed albums belong to no album of the library: found by name
            boolean own = lms > 0 && !o.optBoolean("remote");
            if (!own && artist.isEmpty()) continue;
            String id = own ? "album:" + lms : "name:" + new JSONObject().put("artist", artist).put("title", album);
            if (!seen.add((artist + '\n' + album).toLowerCase(java.util.Locale.ROOT))) continue;
            Entry e = new Entry(id, album);
            e.text = artist;
            e.picture = trackPicture(o);
            e.group = "Zuletzt gehört";
            out.add(e);
            n++;
        }
        for (Entry e : begun.subList(0, Math.min(CONTINUED, begun.size()))) {
            e.group = "Weiterhören";
            out.add(e);
        }
        return out;
    }

    static List<Entry> books(JSONArray all, JSONArray local) throws JSONException {
        List<Entry> out = new ArrayList<>();
        Map<String, JSONObject> kept = ready(local, true);
        for (int i = 0; i < all.length(); i++) {
            JSONObject o = all.getJSONObject(i);
            // the number of its file on the phone, as in backend/app/services/audiobook_files.py
            String number = String.valueOf(Episodes.FIRST_BOOK + Long.parseLong(o.getString("id").substring(0, 9), 16));
            JSONObject mine = kept.remove(number);
            if (mine != null) {
                out.add(local(mine)); // needs no connection on the way
                continue;
            }
            Entry e = new Entry("book:" + o.getString("id"), text(o, "title"));
            e.picture = cover(text(o, "coverid"));
            heard(e, text(o, "author"), o.optInt("elapsed_s"), o.optInt("duration_s"), o.optBoolean("finished"));
            out.add(e);
        }
        for (JSONObject mine : kept.values()) out.add(local(mine));
        return out;
    }

    static List<Entry> podcasts(JSONObject all, JSONArray local) throws JSONException {
        List<Entry> out = new ArrayList<>();
        Map<String, JSONObject> kept = ready(local, false);
        Set<String> seen = new HashSet<>();
        add(out, seen, all.optJSONArray("continue"), kept, "Weiterhören", 12);
        add(out, seen, all.optJSONArray("later"), kept, "Später hören", 20);
        for (Map.Entry<String, JSONObject> m : kept.entrySet()) {
            if (!seen.add(m.getKey())) continue;
            Entry e = local(m.getValue());
            e.group = "Auf diesem Handy";
            out.add(e);
        }
        add(out, seen, all.optJSONArray("new"), kept, "Neue Folgen", 20);
        JSONArray feeds = all.getJSONArray("feeds");
        for (int i = 0; i < feeds.length(); i++) {
            JSONObject o = feeds.getJSONObject(i);
            Entry e = new Entry("feed:" + o.getLong("id"), text(o, "title"));
            int fresh = o.optInt("new");
            e.text = fresh == 0 ? "" : fresh == 1 ? "1 neue Folge" : fresh + " neue Folgen";
            e.picture = text(o, "image");
            e.group = "Alle Podcasts";
            e.folder = true;
            out.add(e);
        }
        return out;
    }

    private static void add(List<Entry> out, Set<String> seen, JSONArray from, Map<String, JSONObject> kept, String group, int most) {
        for (int i = 0, n = 0; from != null && i < from.length() && n < most; i++) {
            JSONObject o = from.optJSONObject(i);
            if (!seen.add(o.optString("id"))) continue;
            Entry e = episode(o, kept);
            e.group = group;
            out.add(e);
            n++;
        }
    }

    private static List<Entry> feed(JSONObject feed, JSONArray local) throws JSONException {
        List<Entry> out = new ArrayList<>();
        Map<String, JSONObject> kept = ready(local, false);
        JSONArray all = feed.getJSONArray("episodes");
        for (int i = 0; i < all.length(); i++) out.add(episode(all.getJSONObject(i), kept));
        return out;
    }

    private static Entry episode(JSONObject o, Map<String, JSONObject> kept) {
        JSONObject mine = kept.get(o.optString("id"));
        if (mine != null) return local(mine);
        Entry e = new Entry("episode:" + o.optLong("id"), text(o, "title"));
        e.picture = text(o, "image");
        heard(e, text(o, "feed_title"), o.optInt("position_s"), o.optInt("duration_s"), o.optBoolean("played"));
        return e;
    }

    static List<Entry> mixes(JSONObject all) throws JSONException {
        List<Entry> out = new ArrayList<>();
        JSONArray mixes = all.getJSONArray("mixes");
        for (int i = 0; i < mixes.length(); i++) {
            JSONObject o = mixes.getJSONObject(i);
            JSONObject seed = o.getJSONObject("seed");
            Entry e = new Entry("mix:" + seed.getLong("id"), "Mix " + o.getInt("number") + ": " + seed.getString("name"));
            StringBuilder names = new StringBuilder();
            JSONArray artists = o.getJSONArray("artists");
            for (int k = 1; k < artists.length() && k < 5; k++) names.append(k > 1 ? ", " : "").append(artists.getJSONObject(k).getString("name"));
            e.text = names.toString();
            e.picture = "/api/artists/" + seed.getLong("id") + "/image";
            e.group = "Deine Mixe";
            out.add(e);
        }
        return out;
    }

    // ------------------------------------------------------------ albums

    /** The orders to choose from, then the newest albums at once: nothing to touch for the most common wish. */
    static List<Entry> albums(List<JSONObject> newest) {
        List<Entry> out = new ArrayList<>();
        String[][] orders = {{"artist", "Künstler A–Z"}, {"title", "Albumtitel A–Z"}, {"year", "Erscheinungsjahr"},
                {"played", "Am häufigsten gehört"}, {"random", "Zufällige Auswahl"}};
        for (String[] o : orders) {
            Entry e = folder("albums:" + o[0], o[1], "");
            e.group = "Sortieren nach";
            out.add(e);
        }
        for (JSONObject o : newest) {
            Entry e = tile(o);
            e.group = "Zuletzt hinzugefügt";
            out.add(e);
        }
        return out;
    }

    private static Entry folder(String id, String title, String text) {
        Entry e = new Entry(id, title);
        e.text = text;
        e.folder = true;
        return e;
    }

    private static List<Entry> tiles(JSONArray albums) {
        List<Entry> out = new ArrayList<>();
        for (int i = 0; i < albums.length(); i++) out.add(tile(albums.optJSONObject(i)));
        return out;
    }

    private static Entry tile(JSONObject o) {
        Entry e = new Entry("album:" + o.optLong("id"), text(o, "album"));
        e.text = text(o, "artist");
        e.picture = cover(text(o, "artwork_track_id"));
        return e;
    }

    /** "albums:artist", then "albums:artist:S" and for a long letter "albums:artist:S:2". */
    private static List<Entry> sorted(String id, Get server) throws IOException, JSONException {
        String[] parts = id.split(":");
        String order = parts[1];
        if (order.equals("played")) return tiles(new JSONArray(server.get("/api/lms/albums/played?limit=60")));
        if (order.equals("random")) return tiles(new JSONArray(server.get("/api/lms/albums?sort=random&limit=" + NEWEST)));
        Map<String, List<JSONObject>> shelves = shelves(order, all(server));
        List<Entry> out = new ArrayList<>();
        if (parts.length == 2) {
            for (Map.Entry<String, List<JSONObject>> s : shelves.entrySet()) {
                int n = s.getValue().size();
                out.add(folder(id + ":" + s.getKey(), s.getKey(), n == 1 ? "1 Album" : n + " Alben"));
            }
            return out;
        }
        List<JSONObject> shelf = shelves.get(parts[2]);
        if (shelf == null) return out;
        if (parts.length == 3 && shelf.size() > LONG) {
            for (int at = 0, n = 1; at < shelf.size(); at += LONG, n++) {
                int end = Math.min(shelf.size(), at + LONG);
                out.add(folder(id + ":" + n, range(order, shelf.get(at), shelf.get(end - 1)), (end - at) + " Alben"));
            }
            return out;
        }
        int at = parts.length == 3 ? 0 : (Integer.parseInt(parts[3]) - 1) * LONG;
        for (JSONObject o : shelf.subList(Math.min(at, shelf.size()), Math.min(at + LONG, shelf.size()))) out.add(tile(o));
        return out;
    }

    /** "Sade – Slint"; within one name or year what the server sorts by next. */
    private static String range(String order, JSONObject first, JSONObject last) {
        String from = label(order, first);
        String to = label(order, last);
        if (!from.equals(to)) return from + " – " + to;
        String next = order.equals("artist") ? "title" : "artist";
        String start = label(next, first);
        String end = label(next, last);
        String within = start.equals(end) ? start : start + " – " + end;
        return SAMPLERS.contains(from) ? within : from + ": " + within;
    }

    private static String label(String order, JSONObject album) {
        return order.equals("artist") ? text(album, "artist") : order.equals("title") ? text(album, "album") : text(album, "year");
    }

    /** Letters, or decades with the newest first. */
    static Map<String, List<JSONObject>> shelves(String order, List<JSONObject> all) {
        List<JSONObject> albums = new ArrayList<>(all);
        boolean years = order.equals("year");
        Map<JSONObject, String> names = new java.util.IdentityHashMap<>();
        for (JSONObject o : albums) names.put(o, years ? "" : plain(label(order, o)));
        java.util.Comparator<JSONObject> by = years
                ? java.util.Comparator.comparingInt(o -> -o.optInt("year"))
                : java.util.Comparator.comparing((JSONObject o) -> rank(order, o, names.get(o))).thenComparing(names::get);
        // the server lists them by artist and title: that order stays among equals
        albums.sort(by);
        Map<String, List<JSONObject>> out = new LinkedHashMap<>();
        for (JSONObject o : albums) {
            int year = o.optInt("year");
            String shelf = rank(order, o, names.get(o)) == 2 ? "Diverse Interpreten" : !years ? letter(names.get(o)) : year < 1000 ? "Ohne Jahr" : year / 10 * 10 + "er";
            out.computeIfAbsent(shelf, k -> new ArrayList<>()).add(o);
        }
        return out;
    }

    /** Letters, then "#", then the samplers, which would crowd the D. */
    private static int rank(String order, JSONObject album, String plain) {
        if (order.equals("artist") && SAMPLERS.contains(text(album, "artist"))) return 2;
        return letter(plain).equals("#") ? 1 : 0;
    }

    /** For sorting: without accents and without the article in front, as Lyrion does it. */
    static String plain(String name) {
        String s = java.text.Normalizer.normalize(name, java.text.Normalizer.Form.NFD).replaceAll("\\p{M}", "")
                .toLowerCase(java.util.Locale.ROOT).replaceAll("^[^\\p{L}\\p{N}]+", "");
        return s.replaceFirst("^(the|el|la|los|las|le|les) (?=.)", "");
    }

    private static String letter(String plain) {
        return !plain.isEmpty() && plain.charAt(0) >= 'a' && plain.charAt(0) <= 'z' ? plain.substring(0, 1).toUpperCase(java.util.Locale.ROOT) : "#";
    }

    private static List<JSONObject> kept = new ArrayList<>();
    private static long keptAt;

    /** The whole collection, asked for once per drive or so. */
    private static synchronized List<JSONObject> all(Get server) throws IOException, JSONException {
        if (!kept.isEmpty() && System.nanoTime() / 1_000_000 - keptAt < KEEP_MS) return kept;
        List<JSONObject> out = music(server, "artistalbum", Integer.MAX_VALUE);
        kept = out;
        keptAt = System.nanoTime() / 1_000_000;
        return out;
    }

    private static Set<Long> albumsOf(JSONArray books) throws JSONException {
        Set<Long> out = new HashSet<>();
        for (int i = 0; i < books.length(); i++) {
            JSONArray ids = books.getJSONObject(i).optJSONArray("album_ids");
            for (int j = 0; ids != null && j < ids.length(); j++) out.add(ids.getLong(j));
        }
        return out;
    }

    /** The first albums in the server's order, without audiobooks: they have their own tab. */
    private static List<JSONObject> music(Get server, String sort, int most) throws IOException, JSONException {
        Set<Long> books = albumsOf(new JSONArray(server.get("/api/audiobooks")));
        int size = Math.min(PAGE, Math.max(most, 100)); // Lyrion hands out at most 100 of the newest at once
        List<JSONObject> out = new ArrayList<>();
        for (int start = 0; out.size() < most; ) {
            JSONArray page = new JSONArray(server.get("/api/lms/albums?sort=" + sort + "&start=" + start + "&limit=" + size));
            if (page.length() == 0) break;
            for (int i = 0; i < page.length(); i++) {
                JSONObject o = page.getJSONObject(i);
                JSONArray versions = o.optJSONArray("versions"); // a file and its streamed copy are one entry
                start += versions == null ? 1 : Math.max(1, versions.length());
                if (!books.contains(o.optLong("id")) && out.size() < most) out.add(o);
            }
        }
        return out;
    }

    static synchronized void forgetAlbums() {
        kept = new ArrayList<>();
    }

    // ------------------------------------------------------------ what is on this phone

    private static boolean ready(JSONObject e) {
        return "ready".equals(e.optString("state"));
    }

    private static Map<String, JSONObject> ready(JSONArray local, boolean books) {
        Map<String, JSONObject> out = new LinkedHashMap<>();
        for (int i = 0; i < local.length(); i++) {
            JSONObject e = local.optJSONObject(i);
            if (ready(e) && e.optLong("id") >= Episodes.FIRST_BOOK == books) out.put(e.optString("id"), e);
        }
        return out;
    }

    private static Entry local(JSONObject o) {
        Entry e = new Entry("local:" + o.optLong("id"), text(o, "title"));
        if (o.optBoolean("has_cover")) e.picture = o.optString("cover_file");
        heard(e, text(o, "feed"), o.optInt("position"), o.optInt("duration"), o.optBoolean("played"));
        e.text += (e.text.isEmpty() ? "" : " · ") + "auf dem Handy";
        return e;
    }

    // ------------------------------------------------------------ small things

    private static void heard(Entry e, String by, int at, int length, boolean finished) {
        e.at = at;
        e.done = finished ? 1 : length > 0 ? Math.min(0.99, (double) at / length) : at > 0 ? 0.01 : 0;
        String left = finished ? "gehört" : length <= 0 ? "" : at > 0 ? "noch " + time(length - at) : time(length);
        e.text = by.isEmpty() || left.isEmpty() ? by + left : by + " · " + left;
    }

    static String time(int seconds) {
        int minutes = Math.max(1, Math.round(seconds / 60f));
        return minutes < 60 ? minutes + " Min." : minutes / 60 + " Std." + (minutes % 60 == 0 ? "" : " " + minutes % 60 + " Min.");
    }

    static String text(JSONObject o, String key) {
        return o == null || o.isNull(key) ? "" : o.optString(key);
    }

    private static String cover(String id) {
        return id.matches("[0-9A-Za-z-]{1,64}") ? "/api/lms/artwork/" + id + "?size=512" : null;
    }

    /** As in frontend/src/api.ts (trackCover). */
    static String trackPicture(JSONObject t) {
        String path = text(t, "artwork_url");
        if (path.matches("/(imageproxy|music)/.*")) {
            try {
                return "/api/lms/image?size=512&path=" + java.net.URLEncoder.encode(path, "UTF-8").replace("+", "%20");
            } catch (java.io.UnsupportedEncodingException e) {
                throw new IllegalStateException(e);
            }
        }
        return cover(text(t, "coverid").isEmpty() ? text(t, "artwork_track_id") : text(t, "coverid"));
    }

    static long number(String id) {
        return Long.parseLong(id.substring(id.indexOf(':') + 1));
    }

    // ------------------------------------------------------------ what a touch does

    /** Null: not something the server plays. */
    static Command command(String id) {
        String kind = id.substring(0, Math.max(0, id.indexOf(':')));
        String value = id.substring(id.indexOf(':') + 1);
        try {
            switch (kind) {
                case "album": return new Command("/queue", new JSONObject().put("album_id", Long.parseLong(value)));
                case "name": return new Command("/album", new JSONObject(value));
                case "book": return new Command("/audiobook", new JSONObject().put("id", value));
                case "episode": return new Command("/podcast", new JSONObject().put("episode_id", Long.parseLong(value)));
                case "mix": return new Command("/mix", new JSONObject().put("seed_id", Long.parseLong(value)));
                default: return null;
            }
        } catch (JSONException | NumberFormatException e) {
            return null;
        }
    }

    /**
     * "Spiel … mit audiobank": an album whose title was said, else music like the artist.
     *
     * @param found GET /api/lms/search
     */
    static Command wish(String said, String artist, String album, JSONObject found) throws JSONException {
        if (!album.isEmpty() && !artist.isEmpty()) return new Command("/album", new JSONObject().put("artist", artist).put("title", album));
        JSONObject first = hit(found.optJSONArray("artists"), said);
        if (first == null && artist.isEmpty()) {
            JSONObject title = hit(found.optJSONArray("albums"), said);
            if (title != null) return new Command("/queue", new JSONObject().put("album_id", title.getLong("id")));
        }
        String name = first != null ? first.getString("name") : artist.isEmpty() ? said : artist;
        return new Command("/collection-radio", new JSONObject().put("name", name));
    }

    private static JSONObject hit(JSONArray all, String said) {
        for (int i = 0; all != null && i < all.length(); i++) {
            JSONObject o = all.optJSONObject(i);
            if (o != null && text(o, "name").equalsIgnoreCase(said.trim())) return o;
        }
        return null;
    }
}
