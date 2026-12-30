package de.audiobank.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.ByteBuffer;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * This phone as a player of the server, without the page: for the car, where the window may never have been open.
 * Does the same as frontend/src/phone.ts, with the same player id, so to the server it is the same phone.
 * While it runs, page.js keeps the page's own player silent. Methods are for the main thread.
 */
final class PhoneStream {
    interface Owner {
        /** The server knows this phone as a player now and takes commands for it. */
        void onStreamReady();

    }

    private static final String TAG = "audiobank";
    private static final int START_FRAMES = 20; // half a second
    private static final int MAX_FRAMES = 1200;
    private static final long STALL_MS = 7000;
    private static final int UNHEARD_LOOKS = 6;
    private static final long WAITING_MS = 300; // decoded, but not heard yet
    private static final long LONGEST_WAIT_MS = 15_000; // until a command is sent again

    /** For page.js, which asks from another thread. */
    static volatile boolean active;

    private final Context context;
    private final Hub hub;
    private final Owner owner;
    private final AudioManager audio;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService closer = Executors.newSingleThreadExecutor();
    private final ExecutorService teller = Executors.newSingleThreadExecutor();

    private String base;
    private String id;
    private String name;
    private Hub.Follower follower;
    private Line line;
    private boolean modeKnown;
    private boolean ready;
    private volatile boolean wanted; // sound is to be made
    private long heardOf;
    private double heardSeconds;
    private boolean serverPlays; // what the server said last
    private volatile String untold; // "pause" or "resume" that has not reached the server yet
    private int retries;
    private int rescues;
    private int unheardLooks; // seconds in which the server played and nothing was to be heard here
    private AudioFocusRequest focus;
    private boolean hasFocus;
    private boolean resumeAfterFocus;
    private boolean listensForHeadset;

    private final BroadcastReceiver headsetGone = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            pauseAtOnce();
        }
    };
    private final Runnable reopen = this::open;
    private final Runnable watch = this::watch;

    PhoneStream(Context context, Hub hub, Owner owner) {
        this.context = context;
        this.hub = hub;
        this.owner = owner;
        audio = context.getSystemService(AudioManager.class);
    }

    /** Be this player at this address; nothing happens if it already is. */
    void start(String base, String id, String name) {
        if (active && base.equals(this.base) && id.equals(this.id)) {
            if (ready) owner.onStreamReady();
            return;
        }
        halt();
        untold = null; // a pause from before must not stop what begins now
        this.base = base;
        this.id = id;
        this.name = name;
        active = true;
        follow();
        open();
        main.postDelayed(watch, 1000);
    }

    void stop() {
        if (!active) return;
        active = false;
        halt();
        if ("resume".equals(untold)) untold = null; // a pause is still told: the server must not play to nobody
        base = null;
        dropFocus();
    }

    /** For good, with its thread. */
    void close() {
        stop();
        closer.shutdown();
        teller.shutdownNow();
    }

    private void halt() {
        main.removeCallbacks(reopen);
        main.removeCallbacks(watch);
        if (follower != null) follower.stop();
        follower = null;
        if (line != null) line.close();
        line = null;
        ready = false;
        modeKnown = false;
        wanted = false;
        serverPlays = false;
        heardOf = 0;
        unheardLooks = 0;
        retries = 0;
        rescues = 0;
        listenForHeadset(false);
    }

    private void follow() {
        if (follower != null) follower.stop();
        follower = hub.follow(base + "/api/phone/" + Hub.encode(id) + "/events", (event, data) -> {
            if (event.equals("cut")) {
                retries = 0;
                untold = null; // somebody chose music
                open(); // seek, skip or other music: what is still buffered is not wanted any more
            } else if (event.equals("mode")) {
                modeKnown = true;
                serverPlays = "play".equals(data.optString("mode"));
                // paused here, and the server does not know yet: the music must not start again by itself
                if (!(serverPlays && "pause".equals(untold))) mode(serverPlays);
                checkReady();
            }
        });
    }

    private void open() {
        main.removeCallbacks(reopen);
        if (!active) return;
        noteHeard();
        String before = heardOf == 0 ? "" : "&after=" + heardOf + "&played=" + heardSeconds;
        long t = System.currentTimeMillis();
        if (line != null) {
            t = Math.max(t, line.name + 1);
            line.close();
        }
        line = new Line(base + "/api/phone/" + Hub.encode(id) + "/stream?name=" + Hub.encode(name) + "&t=" + t + before, t);
    }

    /** What was heard of the last stream that made a sound; those after it may have come to nothing. */
    private void noteHeard() {
        if (line == null || !line.heard) return;
        heardOf = line.name;
        heardSeconds = line.played();
    }

    private void checkReady() {
        if (ready || !modeKnown || line == null || !line.connected) return;
        ready = true;
        owner.onStreamReady();
    }

    private void lost(Line which) {
        if (which != line || !active) return;
        if (wanted && !which.empty()) { // no network, but still music in stock
            main.postDelayed(() -> lost(which), 300);
            return;
        }
        main.removeCallbacks(reopen);
        main.postDelayed(reopen, Math.min(30_000, 1000L << Math.min(5, retries++)));
    }

    /**
     * A change of network can leave a connection hanging without any error. A mere gap ends by itself, and over
     * Tailscale even the change does: so nothing is given up while there is music in stock.
     */
    private void watch() {
        main.postDelayed(watch, 1000);
        // the word to play can get lost in a hanging connection, too: then ask again
        if (!wanted && untold == null && !resumeAfterFocus && hub.onThisPhone() && hub.playing()) {
            if (++unheardLooks % UNHEARD_LOOKS == 0) follow();
        } else {
            unheardLooks = 0;
        }
        if (!wanted || line == null || !line.empty()) return;
        if (line.heard) {
            rescues = 0;
            retries = 0;
        }
        if (SystemClock.elapsedRealtime() - line.lastByte < Math.min(30_000, STALL_MS * (rescues + 1))) return;
        rescues++;
        follow();
        open();
    }

    // ------------------------------------------------------------ play, pause, and who else makes sound

    private void mode(boolean play) {
        wanted = play;
        if (play) {
            resumeAfterFocus = false;
            if (!takeFocus()) {
                pauseAtOnce();
                return;
            }
            if (line != null) line.lastByte = SystemClock.elapsedRealtime();
        } else if (!resumeAfterFocus) {
            dropFocus();
        }
        listenForHeadset(play);
    }

    /** The user pressed pause: silent at once, and a call that ends does not start the music again. */
    void pauseByHand() {
        resumeAfterFocus = false;
        wanted = false;
        listenForHeadset(false);
        dropFocus();
        tell("pause");
    }

    /** The user pressed play. If the pause never reached the server, it has nothing to resume: then it goes on here, and that was all. */
    boolean playByHand() {
        if (!active || !serverPlays || wanted) return false;
        untold = null;
        mode(true);
        return true;
    }

    /** To the server, again and again until it has heard it or something else is wanted. */
    private void tell(String action) {
        if (base == null) return;
        String url = base + "/api/players/" + Hub.encode(id) + "/transport";
        JSONObject body = new JSONObject();
        try {
            body.put("action", action);
            noteHeard();
            if (action.equals("pause") && heardOf != 0) body.put("stream", heardOf).put("played", heardSeconds);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        String told = new String(action); // its own object: an older one of the same name gives up
        untold = told;
        teller.execute(() -> {
            for (long wait = 1000; untold == told; wait = Math.min(LONGEST_WAIT_MS, wait * 2)) {
                try {
                    Server.request("POST", url, body);
                    break;
                } catch (Server.Refused e) {
                    Log.w(TAG, told + ": " + e);
                    break;
                } catch (IOException e) {
                    Log.i(TAG, told + ": " + e);
                }
                try {
                    Thread.sleep(wait);
                } catch (InterruptedException e) {
                    return;
                }
            }
            main.post(() -> {
                if (untold == told) untold = null;
            });
        });
    }

    private void pauseAtOnce() {
        if (!wanted) return;
        wanted = false;
        listenForHeadset(false);
        tell("pause");
    }

    private boolean takeFocus() {
        if (hasFocus) return true;
        if (focus == null) {
            focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                    .setAudioAttributes(attributes()).setOnAudioFocusChangeListener(this::focusChanged, main).build();
        }
        hasFocus = audio.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
        return hasFocus;
    }

    private void dropFocus() {
        resumeAfterFocus = false;
        hasFocus = false;
        if (focus != null) audio.abandonAudioFocusRequest(focus);
    }

    private void focusChanged(int change) {
        if (change == AudioManager.AUDIOFOCUS_GAIN) {
            hasFocus = true;
            if (!resumeAfterFocus) return;
            resumeAfterFocus = false;
            boolean unheard = serverPlays && "pause".equals(untold);
            tell("resume");
            if (unheard) mode(true);
        } else if (change != AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) { // Android turns it down by itself
            hasFocus = false;
            resumeAfterFocus = wanted && change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT;
            pauseAtOnce();
        }
    }

    private void listenForHeadset(boolean on) {
        if (on == listensForHeadset) return;
        listensForHeadset = on;
        if (on) context.registerReceiver(headsetGone, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        else context.unregisterReceiver(headsetGone);
    }

    private static AudioAttributes attributes() {
        return new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();
    }

    // ------------------------------------------------------------ one connection

    /** Reads the stream on one thread and plays it on another, until it is closed. */
    private final class Line {
        private final BlockingQueue<Mp3Frames.Frame> frames = new ArrayBlockingQueue<>(MAX_FRAMES);
        private volatile boolean closed;
        private volatile boolean connected;
        private volatile boolean heard;
        private volatile long lastByte = SystemClock.elapsedRealtime();
        private volatile HttpURLConnection connection;
        private final Thread reader;

        // only used by the thread that plays
        private MediaCodec codec;
        private int rate;
        private int channels;
        private AudioTrack track;
        private volatile long fed; // microseconds
        private final long name; // the server's word for this stream: when it was asked for
        private byte[] pcm = new byte[0];

        Line(String url, long name) {
            this.name = name;
            reader = new Thread(() -> read(url), "phone-read");
            reader.start();
            new Thread(this::play, "phone-play").start();
        }

        /** Seconds heard of it, without what still waits in decoder and AudioTrack. */
        double played() {
            return Math.max(0, fed / 1000 - WAITING_MS) / 1000.0;
        }

        /** Nothing left to play. */
        boolean empty() {
            return frames.isEmpty();
        }

        void close() {
            closed = true;
            reader.interrupt();
            HttpURLConnection c = connection;
            if (c != null) closer.execute(c::disconnect); // ends the blocked read
        }

        private void read(String url) {
            try {
                HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                connection = c;
                c.setConnectTimeout(6000);
                c.setReadTimeout(0); // silent while paused; `watch` notices when it should not be
                try {
                    if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
                    connected = true;
                    lastByte = SystemClock.elapsedRealtime();
                    main.post(PhoneStream.this::checkReady);
                    Mp3Frames cutter = new Mp3Frames();
                    byte[] buf = new byte[8192];
                    try (InputStream in = c.getInputStream()) {
                        for (int n; !closed && (n = in.read(buf)) >= 0; ) {
                            lastByte = SystemClock.elapsedRealtime();
                            for (Mp3Frames.Frame f : cutter.feed(buf, n)) frames.put(f);
                        }
                    }
                } finally {
                    c.disconnect();
                }
            } catch (InterruptedException e) {
                return;
            } catch (Exception e) {
                if (!closed) Log.i(TAG, "phone stream: " + e);
            }
            if (!closed) main.post(() -> lost(this));
        }

        private void play() {
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO);
            try {
                boolean filling = true;
                long some = 0; // since when a few frames wait
                while (!closed) {
                    if (!wanted) {
                        if (track != null && track.getPlayState() == AudioTrack.PLAYSTATE_PLAYING) track.pause();
                        Thread.sleep(20);
                        continue;
                    }
                    if (filling) {
                        long now = SystemClock.elapsedRealtime();
                        if (frames.isEmpty()) some = now;
                        if (frames.size() < START_FRAMES && now - some < 1000) {
                            Thread.sleep(10);
                            continue;
                        }
                        filling = false;
                    }
                    if (track != null && track.getPlayState() != AudioTrack.PLAYSTATE_PLAYING) track.play();
                    Mp3Frames.Frame f = frames.poll(200, TimeUnit.MILLISECONDS);
                    if (f == null) {
                        filling = true;
                        some = SystemClock.elapsedRealtime();
                    } else {
                        decode(f);
                    }
                }
            } catch (InterruptedException e) {
                // closed
            } catch (IOException | RuntimeException e) {
                Log.w(TAG, "phone stream cannot be played", e);
                if (!closed) main.post(() -> lost(this));
            } finally {
                if (track != null) {
                    track.pause();
                    track.flush();
                    track.release();
                }
                if (codec != null) codec.release();
            }
        }

        private void decode(Mp3Frames.Frame f) throws IOException {
            if (codec == null || f.rate != rate || f.channels != channels) {
                if (codec != null) codec.release();
                codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_MPEG);
                codec.configure(MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_MPEG, f.rate, f.channels), null, null, 0);
                codec.start();
                rate = f.rate;
                channels = f.channels;
            }
            while (!closed) {
                int in = codec.dequeueInputBuffer(5000);
                if (in >= 0) {
                    codec.getInputBuffer(in).put(f.data);
                    codec.queueInputBuffer(in, 0, f.data.length, fed, 0);
                    fed += f.samples * 1_000_000L / f.rate;
                    write();
                    return;
                }
                write();
            }
        }

        private void write() {
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            while (!closed) {
                int out = codec.dequeueOutputBuffer(info, 0);
                if (out == MediaCodec.INFO_TRY_AGAIN_LATER) return;
                if (out < 0) continue; // the format is read below
                MediaFormat format = codec.getOutputFormat(out);
                ByteBuffer data = codec.getOutputBuffer(out);
                if (pcm.length < info.size) pcm = new byte[info.size];
                data.position(info.offset);
                data.get(pcm, 0, info.size);
                codec.releaseOutputBuffer(out, false);
                if (info.size > 0) sound(format.getInteger(MediaFormat.KEY_SAMPLE_RATE), format.getInteger(MediaFormat.KEY_CHANNEL_COUNT), info.size);
            }
        }

        private void sound(int hertz, int count, int size) {
            if (track == null || track.getSampleRate() != hertz || track.getChannelCount() != count) {
                if (track != null) {
                    track.stop(); // plays out what it has
                    track.release();
                }
                int mask = count == 1 ? AudioFormat.CHANNEL_OUT_MONO : AudioFormat.CHANNEL_OUT_STEREO;
                int least = AudioTrack.getMinBufferSize(hertz, mask, AudioFormat.ENCODING_PCM_16BIT);
                track = new AudioTrack.Builder().setAudioAttributes(attributes())
                        .setAudioFormat(new AudioFormat.Builder().setSampleRate(hertz).setChannelMask(mask)
                                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                        .setBufferSizeInBytes(Math.max(least, hertz / 4 * 2 * count)).build();
                track.play();
            }
            for (int at = 0; at < size && !closed; ) {
                if (!wanted) { // paused in the middle of it: the server starts anew from there
                    return;
                }
                int n = track.write(pcm, at, size - at);
                if (n < 0) throw new IllegalStateException("AudioTrack: " + n);
                at += n;
            }
            heard = true;
        }
    }
}
