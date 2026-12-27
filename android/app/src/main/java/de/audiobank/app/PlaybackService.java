package de.audiobank.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.drawable.Icon;
import android.media.AudioAttributes;
import android.media.MediaMetadata;
import android.media.VolumeProvider;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

import org.json.JSONObject;

import java.io.InputStream;
import java.net.URL;
import java.net.URLConnection;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Keeps audiobank at hand while music plays and the app is not in front: title and buttons on the lock
 * screen, and the volume keys for the selected speaker, also with the screen off. Android passes the keys
 * here because the media session says that the music plays somewhere else ("remote playback").
 * It also keeps music on the phone itself running in the background. Ends after a pause of ten minutes
 * or when the app is swiped away.
 */
public final class PlaybackService extends Service implements Hub.Listener {
    private static final String CHANNEL = "playback";
    private static final int NOTE = 1;
    private static final long PAUSED_MS = 10 * 60_000;
    private static final String ACTION = "de.audiobank.app.ACTION";

    /** Set by the window: runs an action of the page's own player (offline music). */
    static java.util.function.Consumer<String> pageAction;

    private Hub hub;
    private Episodes episodes;
    private MediaSession session;
    private RemoteVolume volume;
    private PowerManager.WakeLock awake;
    private WifiManager.WifiLock wifi;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable giveUp = this::stopSelf;
    private boolean waiting;
    private final ExecutorService loader = Executors.newSingleThreadExecutor();
    private String coverUrl;
    private Bitmap cover;

    private String shownMeta;
    private String shownNote;

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        hub = Hub.get(this);
        episodes = Episodes.get(this);
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Wiedergabe", NotificationManager.IMPORTANCE_LOW);
        channel.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(channel);

        session = new MediaSession(this, "audiobank");
        session.setCallback(new Buttons(), main);
        session.setSessionActivity(openApp());
        session.setActive(true);

        awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "audiobank:phone");
        awake.setReferenceCounted(false);
        wifi = ((WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE))
                .createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "audiobank:phone");
        wifi.setReferenceCounted(false);

        foreground(note());
        hub.add(this);
        hub.setServiceRuns(true);
        onHubChanged();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        foreground(note()); // every start asks for it again
        String action = intent == null ? null : intent.getStringExtra(ACTION);
        if (action != null) run(action);
        return START_NOT_STICKY;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        stopSelf();
    }

    @Override
    public void onDestroy() {
        episodes.stop();
        main.removeCallbacks(giveUp);
        hub.remove(this);
        hub.setServiceRuns(false);
        session.setActive(false);
        session.release();
        awake.release();
        wifi.release();
        loader.shutdownNow();
        super.onDestroy();
    }

    private void foreground(Notification n) {
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        } else {
            startForeground(NOTE, n);
        }
    }

    private PendingIntent openApp() {
        return PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
    }

    // ------------------------------------------------------------ what is shown

    @Override
    public void onHubChanged() {
        boolean playing = hub.playing();
        if (playing) {
            main.removeCallbacks(giveUp);
            waiting = false;
        } else if (!waiting) {
            waiting = true;
            main.postDelayed(giveUp, PAUSED_MS);
        }

        Zones.Target t = hub.target();
        boolean onPhone = hub.offlinePlaying || t.kind == Zones.Kind.THIS_PHONE;
        if (playing && onPhone) {
            awake.acquire();
            wifi.acquire();
        } else {
            awake.release();
            wifi.release();
        }

        routeVolume(t);
        showState(playing);
        showTitle();
    }

    /** The keys go to the speaker if its volume may be changed; otherwise they stay the phone's own. */
    private void routeVolume(Zones.Target t) {
        if (hub.offlineShown || !t.adjustable()) {
            if (volume != null || shownMeta == null) {
                volume = null;
                session.setPlaybackToLocal(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build());
            }
            return;
        }
        int level = Math.min(hub.level(), t.max);
        if (volume == null || volume.getMaxVolume() != t.max) {
            volume = new RemoteVolume(t.max, level);
            session.setPlaybackToRemote(volume);
        } else if (volume.getCurrentVolume() != level) {
            volume.setCurrentVolume(level);
        }
    }

    private final class RemoteVolume extends VolumeProvider {
        RemoteVolume(int max, int now) {
            super(VOLUME_CONTROL_ABSOLUTE, max, now);
        }

        @Override
        public void onAdjustVolume(int direction) {
            main.post(() -> hub.press(Integer.signum(direction)));
        }

        @Override
        public void onSetVolumeTo(int level) {
            main.post(() -> hub.setLevel(level));
        }
    }

    private void showState(boolean playing) {
        JSONObject s = hub.offlineShown ? null : hub.status();
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_PLAY_PAUSE
                | PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SKIP_TO_PREVIOUS;
        long position = PlaybackState.PLAYBACK_POSITION_UNKNOWN;
        if (s != null && !s.isNull("time")) {
            position = (long) (s.optDouble("time") * 1000);
            if (canSeek(s)) actions |= PlaybackState.ACTION_SEEK_TO;
        } else if (hub.offlineShown && episodes.owns()) {
            position = episodes.position() * 1000L;
            actions |= PlaybackState.ACTION_SEEK_TO;
        }
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(actions)
                .setState(playing ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED, position,
                        playing ? 1 : 0, s == null ? android.os.SystemClock.elapsedRealtime() : hub.statusAt())
                .build());
    }

    private static boolean canSeek(JSONObject s) {
        JSONObject track = s.optJSONObject("current");
        return track != null && s.optDouble("duration", 0) > 0
                && (!track.optBoolean("remote") || "tidal".equals(track.optString("source")) || s.optBoolean("can_seek"));
    }

    private void showTitle() {
        String art = hub.offlineShown ? null : artUrl();
        if (!Objects.equals(art, coverUrl)) {
            coverUrl = art;
            cover = null;
            if (art != null) load(art);
        }
        String meta = title() + '\n' + artist() + '\n' + album() + '\n' + duration() + '\n' + art + '\n' + (cover != null);
        if (!meta.equals(shownMeta)) {
            shownMeta = meta;
            MediaMetadata.Builder b = new MediaMetadata.Builder()
                    .putString(MediaMetadata.METADATA_KEY_TITLE, title())
                    .putString(MediaMetadata.METADATA_KEY_ARTIST, artist())
                    .putString(MediaMetadata.METADATA_KEY_ALBUM, album())
                    .putLong(MediaMetadata.METADATA_KEY_DURATION, duration());
            if (cover != null) b.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, cover);
            session.setMetadata(b.build());
        }
        String note = meta + hub.playing() + where();
        if (!note.equals(shownNote)) {
            shownNote = note;
            getSystemService(NotificationManager.class).notify(NOTE, note());
        }
    }

    private Notification note() {
        boolean playing = hub.playing();
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setLargeIcon(cover)
                .setContentTitle(title())
                .setContentText(artist())
                .setSubText(where())
                .setContentIntent(openApp())
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setOngoing(playing)
                .addAction(button(R.drawable.ic_prev, "Vorheriger Titel", "previous", 1))
                .addAction(playing ? button(R.drawable.ic_pause, "Pause", "pause", 2)
                        : button(R.drawable.ic_play, "Abspielen", "play", 3))
                .addAction(button(R.drawable.ic_next, "Nächster Titel", "next", 4))
                .setStyle(new Notification.MediaStyle().setMediaSession(session.getSessionToken())
                        .setShowActionsInCompactView(0, 1, 2))
                .build();
    }

    private Notification.Action button(int icon, String label, String action, int code) {
        PendingIntent run = PendingIntent.getService(this, code,
                new Intent(this, PlaybackService.class).putExtra(ACTION, action), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(Icon.createWithResource(this, icon), label, run).build();
    }

    private JSONObject track() {
        JSONObject s = hub.status();
        return s == null ? null : s.optJSONObject("current");
    }

    private static String text(JSONObject o, String key) {
        return o == null || o.isNull(key) ? "" : o.optString(key);
    }

    private String title() {
        String t = hub.offlineShown ? hub.offlineTitle : text(track(), "title");
        return t.isEmpty() ? "audiobank" : t;
    }

    private String artist() {
        return hub.offlineShown ? hub.offlineArtist : text(track(), "artist");
    }

    private String album() {
        return hub.offlineShown ? hub.offlineAlbum : text(track(), "album");
    }

    private long duration() {
        if (hub.offlineShown && episodes.owns() && episodes.duration() > 0) return episodes.duration() * 1000L;
        JSONObject s = hub.offlineShown ? null : hub.status();
        double d = s == null ? 0 : s.optDouble("duration", 0);
        return d > 0 ? (long) (d * 1000) : -1;
    }

    private String where() {
        return hub.offlineShown ? "Auf diesem Gerät" : hub.target().name;
    }

    // ------------------------------------------------------------ cover, as in frontend/src/api.ts (trackCover)

    private String artUrl() {
        JSONObject t = track();
        if (t == null || hub.base() == null) return null;
        String path = text(t, "artwork_url");
        if (path.matches("/(imageproxy|music)/.*")) {
            return hub.base() + "/api/lms/image?size=512&path=" + Hub.encode(path);
        }
        String id = text(t, "coverid").isEmpty() ? text(t, "artwork_track_id") : text(t, "coverid");
        return id.matches("[0-9A-Za-z-]{1,64}") ? hub.base() + "/api/lms/artwork/" + id + "?size=512" : null;
    }

    private void load(String url) {
        loader.execute(() -> {
            Bitmap b = null;
            try {
                URLConnection c = new URL(url).openConnection();
                c.setConnectTimeout(5000);
                c.setReadTimeout(10_000);
                try (InputStream in = c.getInputStream()) {
                    b = BitmapFactory.decodeStream(in);
                }
            } catch (Exception ignored) {
                // no cover then
            }
            Bitmap loaded = b;
            main.post(() -> {
                if (loaded == null || !url.equals(coverUrl)) return;
                cover = loaded;
                showTitle();
            });
        });
    }

    // ------------------------------------------------------------ buttons

    private void run(String action) {
        if (hub.offlineShown && episodes.owns()) {
            episodes.action(action);
            return;
        }
        if (hub.offlineShown) {
            String page = action.equals("next") ? "nexttrack" : action.equals("previous") ? "previoustrack" : action;
            if (pageAction != null) pageAction.accept(page);
            return;
        }
        boolean stopped = hub.status() != null && "stop".equals(hub.status().optString("mode"));
        hub.transport(action.equals("play") && !stopped ? "resume" : action);
    }

    private final class Buttons extends MediaSession.Callback {
        @Override
        public void onPlay() {
            run("play");
        }

        @Override
        public void onPause() {
            run("pause");
        }

        @Override
        public void onSkipToNext() {
            run("next");
        }

        @Override
        public void onSkipToPrevious() {
            run("previous");
        }

        @Override
        public void onSeekTo(long pos) {
            if (!hub.offlineShown) hub.seek(pos);
            else if (episodes.owns()) episodes.seek((int) (pos / 1000));
        }
    }
}
