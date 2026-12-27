package de.audiobank.app;

import android.content.Context;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * What the app knows about the server: the selected speaker, its volume and what it plays. Shared by the
 * window and the background service, and only connected while one of them needs it.
 * Everything except the network threads runs on the main thread.
 */
final class Hub {
    interface Listener {
        void onHubChanged();

        /** Something to tell the user, such as a refused volume change. */
        default void onHubMessage(String text) {}
    }

    private static final String TAG = "audiobank";
    /** How long the asked-for volume is shown before the server's counts again. */
    private static final long HOLD_MS = 1200;

    private static Hub instance;

    static Hub get(Context c) {
        if (instance == null) instance = new Hub(c.getApplicationContext());
        return instance;
    }

    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Set<Listener> listeners = new LinkedHashSet<>();
    private final ExecutorService sender = Executors.newSingleThreadExecutor();
    private final ExecutorService closer = Executors.newSingleThreadExecutor();
    private final PowerManager.WakeLock sending;

    private volatile String base;
    private String zoneId;
    private String phoneId;
    private boolean visible;
    private boolean serviceRuns;

    private JSONObject overview;
    private JSONObject status;
    private long statusAt;
    private Follower zones;
    private Follower player;

    // offline music, played by the page itself
    boolean offlinePlaying;
    /** offline music is what the lock screen shows, also while paused, until a speaker plays */
    boolean offlineShown;
    String offlineTitle = "";
    String offlineArtist = "";
    String offlineAlbum = "";

    // volume changes on their way; guarded by `lock`
    private final Object lock = new Object();
    private final KeySteps steps = new KeySteps();
    private Zones.Target sendTo;
    private Integer sendLevel;
    private Integer asked; // main thread only
    private final Runnable forgetAsked = () -> {
        asked = null;
        changed();
    };

    private Hub(Context context) {
        this.context = context;
        PowerManager power = context.getSystemService(PowerManager.class);
        sending = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "audiobank:volume");
        sending.setReferenceCounted(false);
    }

    // ------------------------------------------------------------ who listens

    void add(Listener l) {
        listeners.add(l);
    }

    void remove(Listener l) {
        listeners.remove(l);
    }

    private void changed() {
        if (offlinePlaying) offlineShown = true;
        else if (target().playing) offlineShown = false;
        startServiceIfNeeded();
        for (Listener l : listeners.toArray(new Listener[0])) l.onHubChanged();
    }

    private void message(String text) {
        for (Listener l : listeners.toArray(new Listener[0])) l.onHubMessage(text);
    }

    void setVisible(boolean on) {
        visible = on;
        connect();
        if (on) changed();
    }

    void setServiceRuns(boolean on) {
        serviceRuns = on;
        connect();
    }

    // ------------------------------------------------------------ server and speaker

    String base() {
        return base;
    }

    void setBase(String address) {
        if (java.util.Objects.equals(base, address)) return;
        base = address;
        overview = null;
        status = null;
        dropVolume();
        stop();
        connect();
        changed();
    }

    void setZone(String zone, String phone) {
        boolean other = !java.util.Objects.equals(zoneId, zone);
        if (!other && java.util.Objects.equals(phoneId, phone)) return;
        zoneId = zone;
        phoneId = phone;
        if (other) {
            status = null;
            dropVolume();
            if (player != null) player.stop();
            player = null;
        }
        connect();
        changed();
    }

    void setOffline(boolean playing, String title, String artist, String album) {
        offlinePlaying = playing;
        if (playing) {
            offlineTitle = title;
            offlineArtist = artist;
            offlineAlbum = album;
        }
        changed();
    }

    boolean connected() {
        return overview != null;
    }

    Zones.Target target() {
        return Zones.target(overview, zoneId, phoneId);
    }

    /** The volume to show: what was just asked for, else what the server says. */
    int level() {
        return asked != null ? asked : target().level;
    }

    /** What the selected speaker plays (GET /api/players/{id}/status), or null. */
    JSONObject status() {
        return status;
    }

    long statusAt() {
        return statusAt;
    }

    /** Music that the lock screen and the volume keys outside the app should follow. */
    boolean playing() {
        if (offlinePlaying) return true;
        Zones.Target t = target();
        return t.playing && t.kind != Zones.Kind.NONE && t.kind != Zones.Kind.OTHER_DEVICE;
    }

    private void startServiceIfNeeded() {
        if (serviceRuns || !visible || !playing()) return;
        try {
            context.startForegroundService(new Intent(context, PlaybackService.class));
        } catch (IllegalStateException e) {
            Log.i(TAG, "service not started, the app is no longer in front"); // comes again with the next look
        }
    }

    // ------------------------------------------------------------ live connection

    private void connect() {
        if (base == null || !(visible || serviceRuns)) {
            stop();
            return;
        }
        if (zones == null) {
            zones = new Follower(base + "/api/players/events", "zones", data -> {
                overview = data;
                changed();
            });
        }
        if (player == null && zoneId != null) {
            player = new Follower(base + "/api/players/" + encode(zoneId) + "/events", "status", data -> {
                status = data;
                statusAt = SystemClock.elapsedRealtime();
                changed();
            });
        }
    }

    private void stop() {
        if (zones != null) zones.stop();
        if (player != null) player.stop();
        zones = null;
        player = null;
    }

    private interface OnData {
        void data(JSONObject o);
    }

    /** One event stream on its own thread; comes back by itself after an interruption. */
    private final class Follower implements Runnable {
        private final String url;
        private final String event;
        private final OnData on;
        private volatile boolean stopped;
        private volatile HttpURLConnection connection;
        private final Thread thread;

        Follower(String url, String event, OnData on) {
            this.url = url;
            this.event = event;
            this.on = on;
            thread = new Thread(this, "follow-" + event);
            thread.start();
        }

        void stop() {
            stopped = true;
            thread.interrupt();
            HttpURLConnection c = connection;
            if (c != null) closer.execute(c::disconnect); // ends the blocked read
        }

        @Override
        public void run() {
            long wait = 1000;
            while (!stopped) {
                long began = SystemClock.elapsedRealtime();
                try {
                    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                    connection = c;
                    try {
                        Server.follow(c, () -> !stopped, (name, data) -> {
                            if (!event.equals(name)) return;
                            try {
                                JSONObject o = new JSONObject(data);
                                main.post(() -> {
                                    if (!stopped) on.data(o);
                                });
                            } catch (JSONException e) {
                                Log.w(TAG, "unreadable event", e);
                            }
                        });
                    } finally {
                        c.disconnect();
                    }
                } catch (Exception e) {
                    if (!stopped) Log.i(TAG, event + ": " + e);
                }
                if (stopped) return;
                wait = SystemClock.elapsedRealtime() - began > 30_000 ? 1000 : Math.min(15_000, wait * 2);
                try {
                    Thread.sleep(wait);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }
    }

    static String encode(String s) {
        return android.net.Uri.encode(s);
    }

    // ------------------------------------------------------------ volume

    /** A press (or repeat) of a volume key: +1 louder, -1 quieter. */
    void press(int direction) {
        Zones.Target t = target();
        if (!t.adjustable()) return;
        synchronized (lock) {
            if (!steps.press(direction, SystemClock.elapsedRealtime())) return;
            sendTo = t;
        }
        show(Math.max(0, Math.min(t.max, level() + direction * KeySteps.STEP)));
    }

    /** The slider in Android's own volume panel. */
    void setLevel(int level) {
        Zones.Target t = target();
        if (!t.adjustable()) return;
        synchronized (lock) {
            steps.take();
            sendTo = t;
            sendLevel = level;
        }
        show(level);
    }

    private void show(int level) {
        asked = level;
        main.removeCallbacks(forgetAsked);
        main.postDelayed(forgetAsked, HOLD_MS);
        sending.acquire(10_000); // the screen may be off
        sender.execute(this::send);
        changed();
    }

    private void dropVolume() {
        synchronized (lock) {
            steps.take();
            sendLevel = null;
            sendTo = null;
        }
        asked = null;
    }

    private void send() {
        String server;
        Zones.Target t;
        JSONObject body = new JSONObject();
        synchronized (lock) {
            t = sendTo;
            server = base;
            Integer absolute = sendLevel;
            sendLevel = null;
            int delta = steps.take();
            if (t == null || server == null || (absolute == null && delta == 0)) return;
            try {
                if (absolute != null) {
                    body.put("volume", (int) absolute);
                } else {
                    body.put("delta", delta);
                }
            } catch (JSONException e) {
                throw new IllegalStateException(e);
            }
        }
        String path = "/api/players/" + encode(t.id) + (t.kind == Zones.Kind.GROUP ? "/group/volume" : "/volume");
        try {
            int now = new JSONObject(Server.request("POST", server + path, body)).getInt("volume");
            main.post(() -> {
                // a newer press is already ahead of this answer
                synchronized (lock) {
                    if (sendTo != t || sendLevel != null) return;
                }
                if (asked == null || Math.abs(asked - now) <= KeySteps.MAX_WAITING) return;
                asked = now; // somebody else turned it too
                changed();
            });
        } catch (Server.Refused e) {
            fail(e.status == 409 ? "Feste Lautstärke" : "Das hat nicht geklappt");
        } catch (Exception e) {
            Log.i(TAG, "volume: " + e);
            fail("Server nicht erreichbar");
        }
    }

    private void fail(String text) {
        main.post(() -> {
            dropVolume();
            message(text);
            changed();
        });
    }

    // ------------------------------------------------------------ play, pause, skip

    void transport(String action) {
        Zones.Target t = target();
        if (t.id == null) return;
        post("/transport", "action", action);
    }

    void seek(long ms) {
        post("/seek", "seconds", ms / 1000.0);
    }

    private void post(String path, String key, Object value) {
        String server = base;
        String zone = zoneId;
        if (server == null || zone == null) return;
        sending.acquire(10_000);
        sender.execute(() -> {
            try {
                Server.request("POST", server + "/api/players/" + encode(zone) + path, new JSONObject().put(key, value));
            } catch (Exception e) {
                Log.i(TAG, path + ": " + e);
            }
        });
    }
}
