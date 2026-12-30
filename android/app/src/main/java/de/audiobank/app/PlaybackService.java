package de.audiobank.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.database.Cursor;
import android.graphics.drawable.Icon;
import android.media.AudioAttributes;
import android.media.MediaDescription;
import android.media.MediaMetadata;
import android.media.VolumeProvider;
import android.media.browse.MediaBrowser;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.Process;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.service.media.MediaBrowserService;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.net.URLConnection;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Keeps audiobank at hand while music plays and the app is not in front: title and buttons on the lock
 * screen, and the volume keys for the selected speaker, also with the screen off. Android passes the keys
 * here because the media session says that the music plays somewhere else ("remote playback").
 * It also keeps music on the phone itself running in the background. Ends after a pause of ten minutes
 * or when the app is swiped away.
 *
 * Android Auto connects to it as well: it lists what CarMenu finds and plays it on this phone (PhoneStream or
 * Episodes), with the window closed, too. It may be connected for hours without anything playing; only while
 * something does is there a notification ("started").
 */
public final class PlaybackService extends MediaBrowserService implements Hub.Listener, PhoneStream.Owner {
    private static final String TAG = "audiobank";
    private static final String CHANNEL = "playback";
    private static final int NOTE = 1;
    private static final long PAUSED_MS = 10 * 60_000;
    private static final String ACTION = "de.audiobank.app.ACTION";

    /** Set by the window: runs an action of the page's own player (offline music). */
    static java.util.function.Consumer<String> pageAction;
    /** Set by the window: the page's own player has to be silent, or may play again. */
    static java.util.function.Consumer<Boolean> pageHold;

    /** Android Auto has to reach this service, so others can as well: only our own buttons know this. */
    private static final String KEY = "de.audiobank.app.KEY";
    private static final String OURS = UUID.randomUUID().toString();

    /** What was asked for by voice, for a start with the window. */
    static final String WISH = "de.audiobank.app.WISH";

    private static final String LAST = "car_last"; // what was chosen in the car last
    private static final Uri CAR = Uri.parse("content://androidx.car.app.connection");
    private static final String CAR_CHANGED = "androidx.car.app.connection.action.CAR_CONNECTION_UPDATED";
    private static final int CAR_PROJECTION = 2; // Android Auto
    private static final String ANDROID_AUTO = "com.google.android.projection.gearhead";
    /** Besides Android's own parts: Android Auto and the assistants. */
    private static final Set<String> GUESTS = Set.of(ANDROID_AUTO,
            "com.google.android.googlequicksearchbox", "com.google.android.apps.bard", "com.google.android.carassistant");
    private static final int LIST = 1; // styles of Android Auto
    private static final int GRID = 2;
    private static final long PATIENCE_MS = 25_000;
    private static final long PROBLEM_MS = 8000; // how long it is shown
    private static final long LOOK_AGAIN_MS = 15_000;
    private static final long SKIP_MS = 30_000;
    private static final long SILENT_MS = 1500;
    private static final long RECORDED_MS = 20_000; // by then the server lists what began to play

    private Hub hub;
    private Episodes episodes;
    private MediaSession session;
    private RemoteVolume volume;
    private PowerManager.WakeLock awake;
    private WifiManager.WifiLock wifi;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable giveUp = this::quiet;
    private boolean started;

    // the car
    private PhoneStream stream;
    private boolean carConnected;
    private boolean unreachable; // the menu shows only what is on the phone
    private Runnable whenReady; // waits for the phone to be a player
    private String wanted; // title of what was chosen and does not play yet
    private String problem;
    private final Runnable tooLong = () -> fail("Das hat nicht geklappt. Ist die Verbindung gut genug?");
    private final Runnable forgive = () -> {
        problem = null;
        onHubChanged();
    };
    private final ExecutorService asking = Executors.newFixedThreadPool(3);
    private final ExecutorService commands = Executors.newSingleThreadExecutor();
    private final BroadcastReceiver carChanged = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            lookForCar();
        }
    };
    private boolean ours; // the phone's music came from PhoneStream last, not from the page
    private boolean suspicious;
    private final Runnable notSilent = () -> {
        suspicious = false;
        if (silent()) onPhone(CarMenu.text(track(), "title"), zone -> {}); // it plays already, only nobody listens
    };
    private String heardAlbum = "";
    private final Runnable refreshRecent = () -> notifyChildrenChanged(CarMenu.RECENT);
    private final Runnable newNetwork = this::reconnect;
    private final ConnectivityManager.NetworkCallback network = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network n) {
            main.removeCallbacks(newNetwork);
            main.postDelayed(newNetwork, 1500); // give the new connection a moment
        }
    };
    private boolean waiting;
    private final ExecutorService loader = Executors.newSingleThreadExecutor();
    private String coverUrl;
    private Bitmap cover;

    private String shownMeta;
    private String shownNote;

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
        setSessionToken(session.getSessionToken());
        stream = new PhoneStream(this, hub, this);

        awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "audiobank:phone");
        awake.setReferenceCounted(false);
        wifi = ((WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE))
                .createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "audiobank:phone");
        wifi.setReferenceCounted(false);

        hub.add(this);
        IntentFilter changed = new IntentFilter(CAR_CHANGED);
        registerReceiver(carChanged, changed, Build.VERSION.SDK_INT >= 33 ? Context.RECEIVER_EXPORTED : 0);
        getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(network);
        lookForCar();
        onHubChanged();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        foreground(note()); // every start asks for it again
        if (intent == null || !OURS.equals(intent.getStringExtra(KEY))) {
            if (!started) quiet();
            return START_NOT_STICKY;
        }
        if (!started) {
            started = true;
            session.setActive(true);
            waiting = false;
            hub.setServiceRuns(true);
            onHubChanged();
        }
        String action = intent.getStringExtra(ACTION);
        if (action != null) run(action);
        if (intent.hasExtra(WISH)) search(intent.getStringExtra(WISH), intent.getExtras());
        return START_NOT_STICKY;
    }

    static Intent start(Context c) {
        return new Intent(c, PlaybackService.class).putExtra(KEY, OURS);
    }

    /** Nothing has played for a while. Android ends the service now, unless the car is still connected to it. */
    private void quiet() {
        main.removeCallbacks(giveUp);
        waiting = false;
        started = false;
        ours = false;
        episodes.stop();
        stream.stop();
        hold(false);
        if (hub.car() && !carConnected) hub.setCar(false, false);
        hub.setServiceRuns(false);
        session.setActive(false);
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        if (hub.car() && hub.playing()) return; // the car does not need the window
        quiet();
    }

    @Override
    public void onDestroy() {
        hub.remove(this);
        episodes.stop();
        stream.close();
        hold(false);
        main.removeCallbacksAndMessages(null);
        hub.setCar(false, false);
        hub.setServiceRuns(false);
        unregisterReceiver(carChanged);
        getSystemService(ConnectivityManager.class).unregisterNetworkCallback(network);
        session.setActive(false);
        session.release();
        awake.release();
        wifi.release();
        loader.shutdownNow();
        asking.shutdownNow();
        commands.shutdownNow();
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
            if (hub.car() && !started) startNow(); // begun from another room or phone
        } else if (started && !waiting) {
            waiting = true;
            main.postDelayed(giveUp, PAUSED_MS);
        }
        if (stream != null && PhoneStream.active && !hub.car()) { // another speaker was chosen by hand
            stream.stop();
            hold(false);
        }
        if (wanted != null && whenReady == null && commandDone && playing) settled(null);

        if (silent() != suspicious) {
            suspicious = !suspicious;
            main.removeCallbacks(notSilent);
            if (suspicious) main.postDelayed(notSilent, SILENT_MS);
        }
        if (playing && hub.car() && track() != null) {
            String now = artist() + '\n' + album();
            if (wanted == null && !now.equals(heardAlbum)) {
                heardAlbum = now;
                main.removeCallbacks(refreshRecent);
                main.postDelayed(refreshRecent, RECORDED_MS);
            }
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

    /** In the car the server plays to this phone, but the phone has no connection for the sound. */
    private boolean silent() {
        Zones.Target t = hub.target();
        return hub.car() && t.playing && t.kind == Zones.Kind.THIS_PHONE && !PhoneStream.active
                && wanted == null && !hub.offlinePlaying && !episodes.owns();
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
        actions |= PlaybackState.ACTION_STOP | PlaybackState.ACTION_PLAY_FROM_MEDIA_ID | PlaybackState.ACTION_PLAY_FROM_SEARCH;
        long position = PlaybackState.PLAYBACK_POSITION_UNKNOWN;
        if (s != null && !s.isNull("time")) {
            position = (long) (s.optDouble("time") * 1000);
            if (canSeek(s)) actions |= PlaybackState.ACTION_SEEK_TO;
        } else if (hub.offlineShown && episodes.owns()) {
            position = episodes.position() * 1000L;
            actions |= PlaybackState.ACTION_SEEK_TO;
        }
        boolean nothing = !playing && (hub.offlineShown ? !episodes.owns() : track() == null);
        int state = problem != null ? PlaybackState.STATE_ERROR
                : wanted != null ? PlaybackState.STATE_BUFFERING
                : playing ? PlaybackState.STATE_PLAYING
                : nothing ? PlaybackState.STATE_NONE : PlaybackState.STATE_PAUSED;
        PlaybackState.Builder b = new PlaybackState.Builder()
                .setActions(actions)
                .setState(state, position, playing ? 1 : 0, s == null ? SystemClock.elapsedRealtime() : hub.statusAt());
        if (problem != null) b.setErrorMessage(problem);
        if ((actions & PlaybackState.ACTION_SEEK_TO) != 0 && duration() >= LONG_MS) { // books and podcasts
            b.addCustomAction("back", "30 Sekunden zurück", R.drawable.ic_car_back);
            b.addCustomAction("forward", "30 Sekunden vor", R.drawable.ic_car_forward);
        }
        session.setPlaybackState(b.build());
    }

    private static final long LONG_MS = 15 * 60_000;

    private static boolean canSeek(JSONObject s) {
        JSONObject track = s.optJSONObject("current");
        return track != null && s.optDouble("duration", 0) > 0
                && (!track.optBoolean("remote") || "tidal".equals(track.optString("source")) || s.optBoolean("can_seek"));
    }

    private void showTitle() {
        String art = wanted != null ? null : hub.offlineShown ? episodeArt() : artUrl();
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
        if (started && !note.equals(shownNote)) {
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
                start(this).putExtra(ACTION, action), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(Icon.createWithResource(this, icon), label, run).build();
    }

    private JSONObject track() {
        JSONObject s = hub.status();
        return s == null ? null : s.optJSONObject("current");
    }

    private String title() {
        String t = wanted != null ? wanted : hub.offlineShown ? hub.offlineTitle : CarMenu.text(track(), "title");
        return t.isEmpty() ? "audiobank" : t;
    }

    private String artist() {
        return wanted != null ? "" : hub.offlineShown ? hub.offlineArtist : CarMenu.text(track(), "artist");
    }

    private String album() {
        return wanted != null ? "" : hub.offlineShown ? hub.offlineAlbum : CarMenu.text(track(), "album");
    }

    private long duration() {
        if (wanted != null) return -1;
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
        String path = t == null || hub.base() == null ? null : CarMenu.trackPicture(t);
        return path == null ? null : hub.base() + path;
    }

    private String episodeArt() {
        java.io.File f = episodes.owns() ? episodes.cover(episodes.current()) : null;
        return f != null && f.exists() ? Uri.fromFile(f).toString() : null;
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

    /**
     * From a session button. Android Auto presses play as soon as the car is back, often before Android says that
     * there is a car: it always means this phone, never the speaker that the page has chosen.
     */
    private void press(String action) {
        boolean byCar = Build.VERSION.SDK_INT >= 28 && ANDROID_AUTO.equals(session.getCurrentControllerInfo().getPackageName());
        if (byCar && !hub.car() && !hub.offlinePlaying) {
            if (action.equals("pause")) { // leave() has done that
                if (hub.onThisPhone()) run(action);
                return;
            }
            hub.setCar(true, carConnected);
            action = "play";
        }
        run(action);
    }

    private void run(String action) {
        problem = null;
        if (action.equals("play") && hub.onThisPhone() && stream.playByHand()) return;
        if (action.equals("play") && (hub.car() || ours && hub.onThisPhone() && !hub.offlineShown)) {
            goOn();
            return;
        }
        if (hub.offlineShown && episodes.owns()) {
            episodes.action(action);
            return;
        }
        if (hub.offlineShown) {
            String page = action.equals("next") ? "nexttrack" : action.equals("previous") ? "previoustrack" : action;
            if (pageAction != null) pageAction.accept(page);
            return;
        }
        if (action.equals("pause") && PhoneStream.active && hub.onThisPhone()) {
            stream.pauseByHand();
            return;
        }
        boolean stopped = hub.status() != null && "stop".equals(hub.status().optString("mode"));
        hub.transport(action.equals("play") && !stopped ? "resume" : action);
    }

    private final class Buttons extends MediaSession.Callback {
        @Override
        public void onPlay() {
            press("play");
        }

        @Override
        public void onStop() {
            press("pause");
        }

        @Override
        public void onPlayFromMediaId(String id, Bundle extras) {
            choose(id, extras == null ? null : extras.getString(MediaStore.EXTRA_MEDIA_TITLE));
        }

        @Override
        public void onPlayFromSearch(String query, Bundle extras) {
            search(query == null ? "" : query, extras == null ? new Bundle() : extras);
        }

        @Override
        public void onCustomAction(String action, Bundle extras) {
            long to = Math.max(0, position() + (action.equals("back") ? -SKIP_MS : SKIP_MS));
            onSeekTo(duration() > 0 ? Math.min(to, duration() - 1000) : to);
        }

        @Override
        public void onPause() {
            press("pause");
        }

        @Override
        public void onSkipToNext() {
            press("next");
        }

        @Override
        public void onSkipToPrevious() {
            press("previous");
        }

        @Override
        public void onSeekTo(long pos) {
            if (!hub.offlineShown) hub.seek(pos);
            else if (episodes.owns()) episodes.seek((int) (pos / 1000));
        }
    }

    private long position() {
        if (hub.offlineShown) return episodes.position() * 1000L;
        JSONObject s = hub.status();
        if (s == null) return 0;
        long at = (long) (s.optDouble("time", 0) * 1000);
        return hub.playing() ? at + SystemClock.elapsedRealtime() - hub.statusAt() : at;
    }

    // ------------------------------------------------------------ the car: menu

    @Override
    public BrowserRoot onGetRoot(String who, int uid, Bundle hints) {
        if (!welcome(who, uid)) return null;
        // Android's offer to go on after a restart: only with something that can be played at once
        if (hints != null && hints.getBoolean(BrowserRoot.EXTRA_RECENT)) return null;
        Bundle style = new Bundle();
        style.putInt("android.media.browse.CONTENT_STYLE_BROWSABLE_HINT", LIST);
        style.putInt("android.media.browse.CONTENT_STYLE_PLAYABLE_HINT", LIST);
        return new BrowserRoot(CarMenu.ROOT, style);
    }

    /** Android has checked that the name belongs to the caller. */
    private boolean welcome(String who, int uid) {
        if (uid == Process.myUid() || uid == Process.SYSTEM_UID || GUESTS.contains(who)) return true;
        try {
            return (getPackageManager().getApplicationInfo(who, 0).flags & ApplicationInfo.FLAG_SYSTEM) != 0;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    @Override
    public void onLoadChildren(String parent, Result<List<MediaBrowser.MediaItem>> result) {
        if (parent.equals(CarMenu.ROOT)) {
            List<MediaBrowser.MediaItem> tabs = new ArrayList<>();
            tabs.add(tab(CarMenu.RECENT, "Start", R.drawable.ic_car_recent, GRID));
            tabs.add(tab(CarMenu.ALBUMS, "Alben", R.drawable.ic_car_albums, GRID));
            tabs.add(tab(CarMenu.BOOKS, "Hörbücher", R.drawable.ic_car_books, LIST));
            tabs.add(tab(CarMenu.PODCASTS, "Podcasts", R.drawable.ic_car_podcasts, LIST));
            result.sendResult(tabs);
            return;
        }
        result.detach();
        asking.execute(() -> {
            String base = hub.reach();
            List<CarMenu.Entry> found = null;
            try {
                found = CarMenu.load(parent, base == null ? null : path -> Server.request("GET", base + path, null, 20_000), episodes.describe());
            } catch (IOException | JSONException | RuntimeException e) {
                Log.w(TAG, "menu " + parent + ": " + e);
            }
            List<MediaBrowser.MediaItem> items = null; // null: an error, the car offers to try again
            if (found != null) {
                items = new ArrayList<>();
                for (CarMenu.Entry e : found) items.add(item(e));
            }
            result.sendResult(items);
            main.post(() -> {
                unreachable = base == null;
                if (unreachable) lookAgain();
                if (base != null) episodes.sync();
            });
        });
    }

    private MediaBrowser.MediaItem tab(String id, String title, int icon, int style) {
        Bundle extras = new Bundle();
        extras.putInt("android.media.browse.CONTENT_STYLE_PLAYABLE_HINT", style);
        return new MediaBrowser.MediaItem(new MediaDescription.Builder().setMediaId(id).setTitle(title)
                .setIconUri(Uri.parse("android.resource://" + getPackageName() + "/" + icon)).setExtras(extras).build(),
                MediaBrowser.MediaItem.FLAG_BROWSABLE);
    }

    private static MediaBrowser.MediaItem item(CarMenu.Entry e) {
        Bundle extras = new Bundle();
        if (e.group != null) extras.putString("android.media.browse.CONTENT_STYLE_GROUP_TITLE_HINT", e.group);
        if (e.done >= 0 && !e.folder) {
            extras.putInt("android.media.extra.PLAYBACK_STATUS", e.done == 0 ? 0 : e.done < 1 ? 1 : 2);
            extras.putDouble("androidx.media.MediaItem.Extras.COMPLETION_PERCENTAGE", e.done);
        }
        if (e.id.startsWith("albums:")) extras.putInt("android.media.browse.CONTENT_STYLE_PLAYABLE_HINT", GRID);
        // comes back with the touch, to be shown until it plays
        extras.putString(MediaStore.EXTRA_MEDIA_TITLE, e.title);
        return new MediaBrowser.MediaItem(new MediaDescription.Builder().setMediaId(e.id).setTitle(e.title)
                .setSubtitle(e.text).setIconUri(Covers.uri(e.picture)).setExtras(extras).build(),
                e.folder ? MediaBrowser.MediaItem.FLAG_BROWSABLE : MediaBrowser.MediaItem.FLAG_PLAYABLE);
    }

    // ------------------------------------------------------------ the car: is it there?

    private void lookForCar() {
        asking.execute(() -> {
            boolean on = false;
            try (Cursor c = getContentResolver().query(CAR, new String[] {"CarConnectionState"}, null, null, null)) {
                on = c != null && c.moveToNext() && c.getInt(0) == CAR_PROJECTION;
            } catch (RuntimeException e) {
                Log.i(TAG, "car: " + e);
            }
            boolean connected = on;
            main.post(() -> {
                if (connected == carConnected) return;
                carConnected = connected;
                if (connected) {
                    hub.setCar(true, true);
                    reconnect();
                    refreshRecent.run();
                } else {
                    leave();
                }
            });
        });
    }

    /** Out of the car: the music stops, and the phone acts on the chosen speaker again. */
    private void leave() {
        if (!hub.car()) return;
        if (episodes.owns()) episodes.pause();
        else if (PhoneStream.active) stream.pauseByHand(); // told until the server has heard it
        else if (hub.playing()) hub.transport("pause");
        settled(null);
        stream.stop();
        hold(false);
        hub.setCar(false, false);
    }

    private void reconnect() {
        if (!hub.car()) return;
        hub.forgetReached();
        asking.execute(() -> {
            String base = hub.reach();
            main.post(() -> {
                if (base == null) {
                    if (unreachable) lookAgain();
                    return;
                }
                if (PhoneStream.active) stream.start(base, hub.phoneId(), hub.phoneName());
                if (!unreachable) return;
                unreachable = false;
                for (String tab : CarMenu.TABS) notifyChildrenChanged(tab);
            });
        });
    }

    private void lookAgain() {
        main.removeCallbacks(newNetwork);
        main.postDelayed(newNetwork, LOOK_AGAIN_MS);
    }

    private void hold(boolean on) {
        if (pageHold != null) pageHold.accept(on);
    }

    // ------------------------------------------------------------ the car: play

    private boolean commandDone;

    /** Something from the menu was touched. */
    private void choose(String id, String title) {
        Server.prefs(this).edit().putString(LAST, id).putString(LAST + "_title", title).apply();
        if (id.startsWith("local:")) {
            settled(null);
            hub.setCar(true, carConnected);
            startNow();
            episodes.play(id.substring(6), -1);
            if (!episodes.owns()) fail(episodes.problem());
            return;
        }
        CarMenu.Command c = CarMenu.command(id);
        if (c == null) fail("Das gibt es nicht mehr.");
        else onPhone(title, zone -> Server.request("POST", zone + c.path, c.body, 30_000));
    }

    private interface Task {
        /** @param zone address of this phone's player at the server */
        void run(String zone) throws IOException, JSONException;
    }

    /** Make the phone a player of the server if it is none yet, then do this. */
    private void onPhone(String title, Task task) {
        episodes.stop();
        hub.offlineShown = false;
        hub.setCar(true, carConnected);
        settled(null);
        wanted = title == null || title.isEmpty() ? "audiobank" : title;
        commandDone = false;
        main.postDelayed(tooLong, PATIENCE_MS);
        startNow();
        whenReady = () -> {
            String zone = hub.base() + "/api/players/" + Hub.encode(hub.phoneId());
            commands.execute(() -> attempt(zone, task));
        };
        onHubChanged();
        asking.execute(() -> {
            String base = hub.reach();
            main.post(() -> {
                if (whenReady == null) return;
                if (base == null) {
                    fail("Der Server ist nicht erreichbar. Was auf dem Handy liegt, geht auch so.");
                    return;
                }
                hold(true);
                ours = true;
                stream.start(base, hub.phoneId(), hub.phoneName());
            });
        });
    }

    private void attempt(String zone, Task task) {
        String trouble = null;
        for (int i = 0; i < 3; i++) {
            try {
                if (i > 0) Thread.sleep(800); // Lyrion may not know the phone yet
                task.run(zone);
                main.post(() -> {
                    commandDone = true;
                    onHubChanged();
                });
                return;
            } catch (InterruptedException e) {
                return;
            } catch (Server.Refused e) {
                trouble = reason(e);
                if (e.status < 500) break;
            } catch (IOException | JSONException e) {
                Log.i(TAG, "car: " + e);
                trouble = "Der Server antwortet nicht.";
            }
        }
        String why = trouble;
        main.post(() -> fail(why));
    }

    private static String reason(Server.Refused e) {
        try {
            return new JSONObject(e.getMessage()).getString("detail");
        } catch (JSONException x) {
            return "Das hat nicht geklappt.";
        }
    }

    @Override
    public void onStreamReady() {
        hold(true); // the page may have come up meanwhile
        Runnable next = whenReady;
        whenReady = null;
        if (next != null) next.run();
    }

    /** Play was pressed in the car, or Android Auto goes on by itself with what was on last time. */
    private void goOn() {
        String last = Server.prefs(this).getString(LAST, null);
        String title = Server.prefs(this).getString(LAST + "_title", null);
        if (hub.offlineShown && episodes.owns()) {
            startNow();
            episodes.resume();
        } else if (last != null && last.startsWith("local:") && !hub.playing() && track() == null) {
            choose(last, title);
        } else {
            onPhone(track() == null ? title : CarMenu.text(track(), "title"), zone -> {
                JSONObject s = new JSONObject(Server.request("GET", zone + "/status", null));
                if (s.isNull("current") && last != null) {
                    main.post(() -> choose(last, title));
                } else if (s.isNull("current")) {
                    main.post(() -> fail("Such dir zuerst etwas aus."));
                } else if (!"play".equals(s.optString("mode"))) {
                    String action = "pause".equals(s.optString("mode")) ? "resume" : "play";
                    Server.request("POST", zone + "/transport", new JSONObject().put("action", action));
                }
            });
        }
    }

    /** Said to the assistant: "Spiel Nick Drake mit audiobank". */
    private void search(String query, Bundle extras) {
        String artist = Objects.toString(extras.getString(MediaStore.EXTRA_MEDIA_ARTIST), "");
        String album = Objects.toString(extras.getString(MediaStore.EXTRA_MEDIA_ALBUM), "");
        if (query.trim().isEmpty()) { // "Spiel Musik"
            hub.setCar(true, carConnected);
            goOn();
            return;
        }
        onPhone(query, zone -> {
            String base = zone.substring(0, zone.indexOf("/api/"));
            JSONObject found = new JSONObject(Server.request("GET", base + "/api/lms/search?q=" + Hub.encode(query), null));
            CarMenu.Command c = CarMenu.wish(query, artist, album, found);
            try {
                Server.request("POST", zone + c.path, c.body, 30_000);
            } catch (Server.Refused e) {
                if (e.status != 404 || !c.path.equals("/collection-radio")) throw e;
                Server.request("POST", zone + "/artist-radio", c.body, 30_000); // not in the collection: TIDAL
            }
        });
    }

    private void startNow() {
        if (started) return;
        try {
            startForegroundService(start(this));
        } catch (IllegalStateException e) {
            Log.w(TAG, "no notification: " + e); // Android Auto keeps this service alive all the same
        }
    }

    private void settled(String trouble) {
        main.removeCallbacks(tooLong);
        whenReady = null;
        wanted = null;
        problem = trouble;
    }

    private void fail(String why) {
        settled(why);
        onHubChanged();
        main.removeCallbacks(forgive);
        main.postDelayed(forgive, PROBLEM_MS);
    }
}
