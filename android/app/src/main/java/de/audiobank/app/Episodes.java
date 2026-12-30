package de.audiobank.app;

import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.net.URLConnection;
import java.util.Iterator;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Podcast episodes and audiobooks kept on this phone: Android's download service fetches them, this class plays them
 * without a server, and tells the server later where you stopped. Shown by assets/offline.html.
 * Everything runs on the main thread, except `describe`, which the page calls from its own.
 */
final class Episodes {
    private static final String TAG = "audiobank";
    private static final String LIST = "episodes";
    private static final int SAVE_EVERY_MS = 5000;
    static final long FIRST_BOOK = 1_000_000_000_000L; // audiobooks have numbers from here on, see audiobook_files.py

    private static Episodes instance;

    static Episodes get(Context c) {
        if (instance == null) instance = new Episodes(c.getApplicationContext());
        return instance;
    }

    private final Context context;
    private final Hub hub;
    private final DownloadManager downloads;
    private final AudioManager audio;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService background = Executors.newSingleThreadExecutor();
    /** id -> what the page told about the episode, plus download, position, played, heard_at; guarded by `this` */
    private final JSONObject list;

    private MediaPlayer player;
    private String current; // the episode in the player
    private boolean prepared;
    private boolean wanted; // should be playing
    private boolean resumeAfterFocus;
    private int startAt;
    private volatile String problem = "";
    private volatile String shown = "null"; // the player as JSON, for the page
    private AudioFocusRequest focus;
    private boolean listensForHeadset;

    private final BroadcastReceiver headsetGone = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            pause();
        }
    };
    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            keepPosition(false);
            main.postDelayed(this, SAVE_EVERY_MS);
        }
    };

    private Episodes(Context context) {
        this.context = context;
        hub = Hub.get(context);
        downloads = context.getSystemService(DownloadManager.class);
        audio = context.getSystemService(AudioManager.class);
        JSONObject stored = new JSONObject();
        try {
            stored = new JSONObject(prefs().getString(LIST, "{}"));
        } catch (JSONException e) {
            Log.w(TAG, "list of episodes unreadable", e);
        }
        list = stored;
    }

    private SharedPreferences prefs() {
        return context.getSharedPreferences("episodes", Context.MODE_PRIVATE);
    }

    private void store() {
        synchronized (this) {
            prefs().edit().putString(LIST, list.toString()).apply();
        }
    }

    private synchronized JSONObject find(String id) {
        return id == null ? null : list.optJSONObject(id);
    }

    synchronized boolean any() {
        return list.length() > 0;
    }

    private File file(String id) {
        return new File(context.getExternalFilesDir("episodes"), id + ".audio");
    }

    File cover(String id) {
        return new File(context.getFilesDir(), "cover-" + id);
    }

    // ------------------------------------------------------------ what the page asks

    void run(JSONObject o) throws JSONException {
        String id = o.optString("id");
        switch (o.getString("cmd")) {
            case "save": save(o.getJSONObject("episode")); break;
            case "remove": remove(id); break;
            case "play": play(id, o.isNull("start") ? -1 : o.optInt("start", -1)); break;
            case "toggle": if (wanted) pause(); else resume(); break;
            case "stop": stop(); break;
            case "seek": seek(o.getInt("seconds")); break;
            default: action(o.getString("cmd"));
        }
    }

    /** Buttons of the lock screen, too. */
    void action(String name) {
        int[] chapters = chapters();
        switch (name) {
            case "play": case "resume": resume(); break;
            case "pause": pause(); break;
            case "next": seek(Position.next(chapters, position())); break;
            case "previous": seek(Position.previous(chapters, position())); break;
            default: Log.w(TAG, "unknown: " + name);
        }
    }

    /** All episodes and the player, as JSON. */
    String describe() {
        try {
            JSONArray items = new JSONArray();
            synchronized (this) {
                for (Iterator<String> it = list.keys(); it.hasNext(); ) {
                    String id = it.next();
                    JSONObject e = new JSONObject(list.getJSONObject(id).toString());
                    describeDownload(e, id);
                    e.put("has_cover", cover(id).exists()).put("cover_file", cover(id).getPath());
                    items.put(e);
                }
            }
            JSONObject now = "null".equals(shown) ? null : new JSONObject(shown);
            return new JSONObject().put("items", items).put("player", now == null ? JSONObject.NULL : now)
                    .put("problem", problem).toString();
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private void describeDownload(JSONObject e, String id) throws JSONException {
        File f = file(id);
        e.put("state", "error");
        e.put("bytes", 0).put("total", 0);
        try (Cursor c = downloads.query(new DownloadManager.Query().setFilterById(e.optLong("download")))) {
            if (c != null && c.moveToFirst()) {
                int status = c.getInt(c.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS));
                e.put("bytes", c.getLong(c.getColumnIndexOrThrow(DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR)));
                e.put("total", c.getLong(c.getColumnIndexOrThrow(DownloadManager.COLUMN_TOTAL_SIZE_BYTES)));
                if (status == DownloadManager.STATUS_SUCCESSFUL && f.exists()) {
                    e.put("state", "ready");
                    e.put("bytes", f.length());
                    if (!e.optBoolean("complete")) main.post(() -> change(id, "complete", true));
                } else if (status != DownloadManager.STATUS_FAILED && status != DownloadManager.STATUS_SUCCESSFUL) {
                    e.put("state", status == DownloadManager.STATUS_PAUSED ? "waiting" : "loading");
                }
                return;
            }
        }
        // Android forgets old downloads; one that was complete stays usable
        if (e.optBoolean("complete") && f.exists()) e.put("state", "ready").put("bytes", f.length());
    }

    private boolean ready(String id) {
        JSONObject e = find(id);
        if (e == null) return false;
        try {
            JSONObject d = new JSONObject();
            d.put("download", e.optLong("download")).put("complete", e.optBoolean("complete"));
            describeDownload(d, id);
            return "ready".equals(d.getString("state"));
        } catch (JSONException x) {
            return false;
        }
    }

    private void change(String id, Object... pairs) {
        synchronized (this) {
            JSONObject e = list.optJSONObject(id);
            if (e == null) return;
            try {
                for (int i = 0; i < pairs.length; i += 2) e.put((String) pairs[i], pairs[i + 1]);
            } catch (JSONException x) {
                throw new IllegalArgumentException(x);
            }
        }
        store();
    }

    // ------------------------------------------------------------ keep and remove

    private void save(JSONObject episode) throws JSONException {
        long number = episode.getLong("id"); // only digits get into file names
        String id = String.valueOf(number);
        String base = hub.base();
        if (base == null) return;
        if (find(id) != null) remove(id);
        file(id).delete();
        DownloadManager.Request r = new DownloadManager.Request(
                Uri.parse(base + "/api/podcasts/episodes/" + id + "/audio.mp3?relay=true"))
                .setTitle(episode.optString("title"))
                .setDescription(number >= FIRST_BOOK ? "Hörbuch für unterwegs" : "Podcast für unterwegs")
                .setDestinationInExternalFilesDir(context, "episodes", id + ".audio");
        episode.put("download", downloads.enqueue(r));
        synchronized (this) {
            list.put(id, episode);
        }
        store();
        String image = episode.optString("image");
        if (image.startsWith("/")) background.execute(() -> loadCover(base + image, cover(id)));
    }

    private static void loadCover(String url, File to) {
        try {
            URLConnection c = new URL(url).openConnection();
            c.setConnectTimeout(5000);
            c.setReadTimeout(20_000);
            try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(to)) {
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            }
        } catch (IOException e) {
            to.delete(); // no cover then
        }
    }

    private void remove(String id) {
        JSONObject e = find(id);
        if (e == null) return;
        if (id.equals(current)) stop();
        downloads.remove(e.optLong("download")); // with its file, also half of one
        file(id).delete();
        cover(id).delete();
        synchronized (this) {
            list.remove(id);
        }
        store();
    }

    // ------------------------------------------------------------ play

    /** What the lock screen shows is ours, not the page's offline music or a speaker. */
    boolean owns() {
        return current != null;
    }

    /** The episode in the player, or null. */
    String current() {
        return current;
    }

    String problem() {
        return problem;
    }

    int position() {
        return player != null && prepared ? player.getCurrentPosition() / 1000 : startAt;
    }

    int duration() {
        return player != null && prepared ? Math.max(0, player.getDuration() / 1000) : 0;
    }

    private int[] chapters() {
        JSONObject e = find(current);
        JSONArray all = e == null ? null : e.optJSONArray("chapters");
        int[] out = new int[all == null ? 0 : all.length()];
        for (int i = 0; i < out.length; i++) {
            JSONObject c = all.optJSONObject(i);
            out[i] = c == null ? 0 : c.optInt("start");
        }
        return out;
    }

    void play(String id, int start) {
        if (id.equals(current) && player != null) {
            if (start >= 0) seek(start);
            resume();
            return;
        }
        JSONObject e = find(id);
        if (e == null || !ready(id)) {
            fail("Das ist noch nicht fertig geladen.");
            return;
        }
        stop();
        problem = "";
        current = id;
        int left = e.optBoolean("played") ? 0 : e.optInt("position");
        startAt = start >= 0 ? start : left < 30 ? 0 : left;
        player = new MediaPlayer();
        player.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
        player.setWakeMode(context, PowerManager.PARTIAL_WAKE_LOCK);
        player.setOnPreparedListener(p -> {
            prepared = true;
            if (startAt > 0) p.seekTo(startAt * 1000L, MediaPlayer.SEEK_CLOSEST_SYNC);
            if (wanted) begin();
            tell();
        });
        player.setOnSeekCompleteListener(p -> tell());
        player.setOnCompletionListener(p -> {
            keepPosition(true);
            stop();
        });
        player.setOnErrorListener((p, what, extra) -> {
            Log.w(TAG, "episode: " + what + "/" + extra);
            stop();
            fail("Das lässt sich nicht abspielen. Entferne es und lade es neu.");
            return true;
        });
        try {
            player.setDataSource(file(id).getPath());
            player.prepareAsync();
        } catch (IOException | IllegalStateException x) {
            Log.w(TAG, "episode", x);
            stop();
            fail("Das lässt sich nicht abspielen. Entferne es und lade es neu.");
            return;
        }
        resume();
    }

    private void fail(String text) {
        problem = text;
    }

    void resume() {
        if (player == null) return;
        if (focus == null) {
            focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                    .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                    .setWillPauseWhenDucked(true)
                    .setOnAudioFocusChangeListener(this::focusChanged, main)
                    .build();
        }
        if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return;
        wanted = true;
        resumeAfterFocus = false;
        if (prepared) begin();
        tell();
    }

    private void begin() {
        player.start();
        if (!listensForHeadset) {
            context.registerReceiver(headsetGone, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
            listensForHeadset = true;
        }
        main.removeCallbacks(tick);
        main.postDelayed(tick, SAVE_EVERY_MS);
    }

    private void focusChanged(int change) {
        if (change == AudioManager.AUDIOFOCUS_GAIN) {
            if (resumeAfterFocus) resume();
        } else if (wanted) {
            halt();
            resumeAfterFocus = change != AudioManager.AUDIOFOCUS_LOSS; // a call, a navigation voice
        }
    }

    void pause() {
        resumeAfterFocus = false;
        halt();
        if (focus != null) audio.abandonAudioFocusRequest(focus);
        sync();
    }

    private void halt() {
        wanted = false;
        main.removeCallbacks(tick);
        if (player != null && prepared) {
            if (player.isPlaying()) player.pause();
            keepPosition(false);
        }
        if (listensForHeadset) {
            context.unregisterReceiver(headsetGone);
            listensForHeadset = false;
        }
        tell();
    }

    void seek(int seconds) {
        if (player == null) return;
        if (!prepared) {
            startAt = Math.max(0, seconds);
            return;
        }
        int to = Math.max(0, Math.min(seconds, Math.max(0, duration() - 1)));
        player.seekTo(to * 1000L, MediaPlayer.SEEK_CLOSEST_SYNC);
        change(current, "position", to, "played", false, "heard_at", System.currentTimeMillis(), "unsent", true);
        tell();
    }

    /** Ends playing; the episode stays where it is. */
    void stop() {
        if (current == null) return;
        if (wanted || prepared && player.isPlaying()) halt();
        if (player != null) player.release();
        player = null;
        prepared = false;
        wanted = false;
        current = null;
        startAt = 0;
        if (focus != null) audio.abandonAudioFocusRequest(focus);
        shown = "null";
        hub.setOffline(false, "", "", "");
        sync();
    }

    private void keepPosition(boolean ended) {
        if (current == null || !prepared) return;
        int at = position();
        JSONObject e = find(current);
        if (e != null && e.optBoolean("played") && Position.finished(at, duration())) return;
        boolean heard = ended || Position.finished(at, duration());
        change(current, "position", heard ? 0 : at, "played", heard, "heard_at", System.currentTimeMillis(), "unsent", true);
        tell();
    }

    private void tell() {
        JSONObject e = find(current);
        if (e == null) return;
        try {
            shown = new JSONObject().put("id", e.getLong("id")).put("playing", wanted).put("position", position())
                    .put("duration", duration() > 0 ? duration() : e.optInt("duration")).toString();
        } catch (JSONException x) {
            throw new IllegalStateException(x);
        }
        hub.setOffline(wanted, e.optString("title"), e.optString("feed"), "");
    }

    /** The exact place for the page's clock; asked for about once a second. */
    void refresh() {
        if (current != null && prepared) tell();
    }

    // ------------------------------------------------------------ where you stopped, here and on the server

    private boolean syncing;

    /** Tell the server what was heard here and learn what was heard elsewhere. */
    void sync() {
        String base = hub.base();
        if (base == null || syncing || !any()) return;
        JSONArray ask = new JSONArray();
        long now = System.currentTimeMillis();
        try {
            synchronized (this) {
                for (Iterator<String> it = list.keys(); it.hasNext(); ) {
                    JSONObject e = list.getJSONObject(it.next());
                    JSONObject a = new JSONObject().put("id", e.getLong("id")).put("title", e.optString("title"));
                    if (e.optBoolean("unsent")) {
                        a.put("position_s", e.optInt("position")).put("played", e.optBoolean("played"))
                                .put("age_s", Math.max(0, now - e.optLong("heard_at")) / 1000.0);
                    }
                    ask.put(a);
                }
            }
        } catch (JSONException x) {
            throw new IllegalStateException(x);
        }
        syncing = true;
        background.execute(() -> {
            JSONArray answer = null;
            try {
                answer = new JSONObject(Server.request("POST", base + "/api/podcasts/positions", ask)).getJSONArray("episodes");
            } catch (IOException | JSONException e) {
                Log.i(TAG, "positions: " + e); // next time
            }
            JSONArray got = answer;
            main.post(() -> {
                syncing = false;
                for (int i = 0; got != null && i < got.length(); i++) {
                    JSONObject a = got.optJSONObject(i);
                    String id = a == null ? null : a.optString("id");
                    JSONObject e = find(id);
                    // heard here since the question went out: that is newer
                    if (e == null || id.equals(current) || e.optLong("heard_at") > now) continue;
                    change(id, "position", a.optInt("position_s"), "played", a.optBoolean("played"), "unsent", false);
                }
            });
        });
    }
}
