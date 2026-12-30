package de.audiobank.app;

import android.app.Activity;
import android.app.SearchManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** The window: audiobank's web interface, plus the volume keys for the selected speaker. */
public final class MainActivity extends Activity implements Hub.Listener {
    private static final String TAG = "audiobank";
    private static final String ACTION_SERVER = "de.audiobank.app.SERVER";
    static final String SETTINGS = "page_settings";
    private static final int PICK_FILE = 1;
    private static final int ASK_SERVER = 2;

    private static long lastCrash; // of the web view's own process

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService background = Executors.newSingleThreadExecutor();
    private final Runnable lookAgain = this::findServer;
    private final Runnable hideVolume = () -> this.volumeBox.setVisibility(View.GONE);

    private static final String OFFLINE = "file:///android_asset/offline.html";
    private static final String COVERS = "https://audiobank.invalid/cover/"; // for offline.html, answered by this app

    private Hub hub;
    private Episodes episodes;
    private Shell shell;
    private volatile String address; // of the page; the hub may have moved on in the car
    private volatile boolean fromShell; // the page comes from this phone, the server was not there
    private Button stored;
    private volatile boolean offlineOpen; // offline.html instead of the server's page
    private FrameLayout root;
    private WebView web;
    private View problem;
    private LinearLayout volumeBox;
    private TextView volumeText;
    private ProgressBar volumeBar;
    private boolean loaded; // the page is there
    private boolean loading;
    private boolean failed; // the current attempt to load it failed
    private boolean resumed;
    private volatile boolean reachable; // while offlineOpen: the server answers
    private boolean clearHistory;
    private boolean offlineByHand; // asked for, not a stand-in for the missing server
    private String pageScript;
    private ValueCallback<Uri[]> fileCallback;
    private ConnectivityManager.NetworkCallback network;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        hub = Hub.get(this);
        episodes = Episodes.get(this);
        shell = new Shell(new java.io.File(getFilesDir(), "shell"));
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.back));
        setContentView(root);
        keepClearOfSystemBars();
        addWebView();
        addProblem();
        addVolumeBox();
        hub.add(this);
        PlaybackService.pageHold = on -> web.evaluateJavascript("window.__audiobankApp?.hold?.(" + on + ")", null);
        PlaybackService.pageAction = action ->
                web.evaluateJavascript("window.__audiobankApp?.action?.(" + JSONObject.quote(action) + ")", null);

        network = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network n) {
                // from home to mobile network and back: give the new connection a moment
                main.removeCallbacks(lookAgain);
                main.postDelayed(lookAgain, 1500);
            }
        };
        getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(network);

        if (state == null) playWish(getIntent());
        if (Server.addresses(this).isEmpty() || ACTION_SERVER.equals(getIntent().getAction())) askServer();
        else findServer();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        playWish(intent);
        if (ACTION_SERVER.equals(intent.getAction())) askServer();
    }

    private void playWish(Intent intent) {
        if (!MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH.equals(intent.getAction()) || Server.addresses(this).isEmpty()) return;
        if ((intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return;
        Intent wish = PlaybackService.start(this).putExtra(PlaybackService.WISH, Objects.toString(intent.getStringExtra(SearchManager.QUERY), ""));
        for (String key : new String[] {MediaStore.EXTRA_MEDIA_ARTIST, MediaStore.EXTRA_MEDIA_ALBUM}) {
            wish.putExtra(key, intent.getStringExtra(key));
        }
        startForegroundService(wish);
    }

    @Override
    protected void onStart() {
        super.onStart();
        hub.setVisible(true);
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        web.requestFocus();
        findServer();
    }

    @Override
    protected void onPause() {
        resumed = false;
        super.onPause();
    }

    @Override
    protected void onStop() {
        hub.setVisible(false);
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        getSystemService(ConnectivityManager.class).unregisterNetworkCallback(network);
        PlaybackService.pageAction = null;
        PlaybackService.pageHold = null;
        pageSilent();
        hub.remove(this);
        main.removeCallbacksAndMessages(null);
        background.shutdownNow();
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (offlineOpen) closeOffline();
        else if (loaded && web.canGoBack()) web.goBack();
        else moveTaskToBack(true); // closing the window would stop music on this phone
    }

    // ------------------------------------------------------------ volume keys

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        int code = event.getKeyCode();
        if (code != KeyEvent.KEYCODE_VOLUME_UP && code != KeyEvent.KEYCODE_VOLUME_DOWN) return super.dispatchKeyEvent(event);
        Zones.Target t = hub.target();
        boolean phonesOwn = hub.offlinePlaying || !hub.connected() || t.id == null || t.kind == Zones.Kind.THIS_PHONE
                || getSystemService(AudioManager.class).getMode() != AudioManager.MODE_NORMAL; // on the phone
        if (phonesOwn) return super.dispatchKeyEvent(event);
        if (event.getAction() == KeyEvent.ACTION_DOWN) {
            if (t.adjustable()) {
                hub.press(code == KeyEvent.KEYCODE_VOLUME_UP ? 1 : -1);
                showVolume(t.name + "   " + hub.level(), hub.level(), t.max);
            } else if (t.kind == Zones.Kind.FIXED) {
                showVolume(t.name + ": feste Lautstärke", -1, 0);
            } else if (t.kind == Zones.Kind.OTHER_DEVICE) {
                showVolume(t.name + ": Lautstärke am Gerät selbst", -1, 0);
            } else {
                showVolume(t.name + ": nicht verbunden", -1, 0);
            }
        }
        return true;
    }

    private void showVolume(String text, int level, int max) {
        volumeText.setText(text);
        volumeBar.setVisibility(level < 0 ? View.GONE : View.VISIBLE);
        if (level >= 0) {
            volumeBar.setMax(max);
            volumeBar.setProgress(level);
        }
        volumeBox.setVisibility(View.VISIBLE);
        volumeBox.bringToFront();
        main.removeCallbacks(hideVolume);
        main.postDelayed(hideVolume, 1500);
    }

    @Override
    public void onHubChanged() {}

    @Override
    public void onHubMessage(String text) {
        if (resumed) showVolume(text, -1, 0);
    }

    // ------------------------------------------------------------ server

    private void askServer() {
        startActivityForResult(new Intent(this, ServerActivity.class), ASK_SERVER);
    }

    /** Stay with the current address while it answers, else take the first of the saved ones that does. */
    private void findServer() {
        List<String> all = Server.addresses(this);
        if (all.isEmpty()) return;
        String current = address;
        if (loaded && all.remove(current)) all.add(0, current);
        background.execute(() -> {
            String found = Server.firstReachable(new ArrayList<>(all));
            main.post(() -> {
                if (isDestroyed()) return;
                if (found != null && !offlineOpen) episodes.sync();
                if (found != null && (offlineOpen || found.equals(address))) hub.setBase(found);
                if (offlineOpen) {
                    if (found != null) episodes.sync();
                    reachable = found != null;
                    if (reachable && !offlineByHand && !episodes.owns()) closeOffline();
                } else if (found == null) {
                    if (!loaded && !(loading && fromShell)) unreachable();
                } else if (loading && found.equals(address)) {
                    showProblem(false); // already on its way
                } else if (loaded && hub.offlinePlaying && !episodes.owns()) {
                    // the page plays an album from this phone: another address can wait
                } else if (!loaded || !found.equals(address)) {
                    open(found, false);
                }
            });
        });
    }

    /** No server: the page as it was last, else the episodes on this phone, if there are any. */
    private void unreachable() {
        if (shell.ready() && !fromShell) openShell();
        else if (episodes.any()) openOffline(false);
        else showProblem(true);
    }

    /** The page keeps settings and albums per address: the one used last has them. It finds back to the server by itself. */
    private void openShell() {
        List<String> all = Server.addresses(this);
        String last = Server.prefs(this).getString("page_address", null);
        open(all.contains(last) ? last : all.get(0), true);
    }

    /** What the server shows now is kept for later. */
    private void keepShell() {
        String base = address;
        background.execute(() -> {
            try {
                shell.refresh(path -> Shell.http(base + path));
            } catch (IOException e) {
                Log.i(TAG, "page not kept: " + e); // next time
            }
        });
    }

    private void openOffline(boolean byHand) {
        if (offlineOpen) return;
        offlineOpen = true;
        offlineByHand = byHand;
        reachable = loaded;
        loading = false;
        loaded = false;
        pageSilent();
        web.loadUrl(OFFLINE);
        showProblem(false);
    }

    /** Back to the server's page, or out of the app without one. */
    private void closeOffline() {
        if (!reachable) {
            moveTaskToBack(true);
            return;
        }
        offlineOpen = false;
        open(hub.base(), false);
    }

    /** The page's own player is gone with it; an episode plays on. */
    private void pageSilent() {
        if (!episodes.owns()) hub.setOffline(false, "", "", "");
    }

    private void open(String address, boolean stored) {
        this.address = address;
        if (!stored || !hub.car()) hub.setBase(address); // in the car it knows better than an address that did not answer
        fromShell = stored;
        failed = false;
        loaded = false;
        loading = true;
        clearHistory = true;
        web.loadUrl(address + "/#/home");
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == PICK_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            fileCallback = null;
        } else if (request == ASK_SERVER) {
            if (Server.addresses(this).isEmpty()) {
                finish();
            } else if (result == RESULT_OK) {
                loaded = false; // the saved order counts again
                findServer();
            }
        }
    }

    private void showProblem(boolean on) {
        problem.setVisibility(on ? View.VISIBLE : View.GONE);
        web.setVisibility(on ? View.INVISIBLE : View.VISIBLE);
        stored.setVisibility(episodes.any() ? View.VISIBLE : View.GONE);
    }

    // ------------------------------------------------------------ page

    private void addWebView() {
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.back));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false); // music on this phone comes back by itself
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false); // plays in the background too
        web.addJavascriptInterface(new Bridge(), "AudiobankApp");
        web.setWebViewClient(new Page());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
                try {
                    startActivityForResult(pick, PICK_FILE);
                } catch (ActivityNotFoundException e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });
        // calendar entries and exports: the browser knows what to do with them
        web.setDownloadListener((url, agent, disposition, type, length) -> openOutside(Uri.parse(url)));
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
    }

    private void openOutside(Uri uri) {
        String scheme = uri.getScheme();
        if (!"http".equals(scheme) && !"https".equals(scheme) && !"mailto".equals(scheme)) return;
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, uri));
        } catch (ActivityNotFoundException e) {
            Log.i(TAG, "nothing opens " + scheme);
        }
    }

    private boolean ours(Uri uri) {
        String base = address;
        if (base == null) return false;
        Uri b = Uri.parse(base);
        return b.getScheme().equals(uri.getScheme()) && b.getEncodedAuthority().equalsIgnoreCase(uri.getEncodedAuthority());
    }

    private final class Page extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
            String url = r.getUrl().toString();
            if (fromShell && !offlineOpen && ours(r.getUrl())) return stored(r.getUrl().getPath());
            if (!url.startsWith(COVERS)) return null;
            String id = url.substring(COVERS.length());
            try {
                if (id.matches("\\d+")) return new WebResourceResponse("image/*", null, new java.io.FileInputStream(episodes.cover(id)));
            } catch (IOException e) {
                Log.i(TAG, "no cover " + id);
            }
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", null, new java.io.ByteArrayInputStream(new byte[0]));
        }

        /** Null: ask the server. It may be back. */
        private WebResourceResponse stored(String path) {
            if (path == null || path.startsWith("/api/")) return null;
            byte[] data = shell.read(path);
            return data == null ? null : new WebResourceResponse(Shell.type(path), "utf-8", new java.io.ByteArrayInputStream(data));
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            if (ours(r.getUrl())) return false;
            openOutside(r.getUrl()); // everything else belongs in the browser
            return true;
        }

        @Override
        public void onPageStarted(WebView v, String url, Bitmap icon) {
            inject(url);
        }

        @Override
        public void onPageFinished(WebView v, String url) {
            if (url.startsWith(OFFLINE)) {
                web.clearHistory();
                return;
            }
            if (failed || !ours(Uri.parse(url))) return;
            if (clearHistory) web.clearHistory();
            clearHistory = false;
            inject(url);
            loading = false;
            loaded = true;
            showProblem(false);
            if (!fromShell) keepShell();
        }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame()) fail();
        }

        @Override
        public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
            if (r.isForMainFrame() && e.getStatusCode() >= 500) fail();
        }

        private void fail() {
            if (offlineOpen) return; // the page that was left
            failed = true;
            loading = false;
            loaded = false;
            boolean storedFailed = fromShell;
            unreachable();
            if (storedFailed) fromShell = false; // try it again another time
        }

        @Override
        public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
            pageSilent();
            long now = SystemClock.elapsedRealtime();
            boolean again = lastCrash > 0 && now - lastCrash < 60_000;
            lastCrash = now;
            if (again) finishAndRemoveTask(); // no endless restarting
            else recreate();
            return true;
        }
    }

    private void inject(String url) {
        if (!ours(Uri.parse(url))) return;
        if (pageScript == null) {
            try (InputStream in = getAssets().open("page.js")) {
                byte[] all = new byte[in.available()];
                int n = in.read(all);
                pageScript = new String(all, 0, n, StandardCharsets.UTF_8);
            } catch (IOException e) {
                throw new IllegalStateException(e);
            }
        }
        // only another address needs the settings of the last one
        SharedPreferences p = Server.prefs(this);
        boolean other = !address.equals(p.getString("page_address", address));
        web.evaluateJavascript(pageScript.replace("__CARRY__", other ? p.getString(SETTINGS, "null") : "null"), null);
    }

    /** What page.js reports. Only our own page is ever shown in this window. */
    private final class Bridge {
        @JavascriptInterface
        public void carried() {
            main.post(() -> Server.prefs(MainActivity.this).edit().putString("page_address", address).apply());
        }

        /** This version leaves showing what plays from this phone to the page (offline.html is for the time before it has one). */
        @JavascriptInterface
        public boolean inPage() {
            return true;
        }

        /** The car plays through this app itself: the page's own player keeps quiet. */
        @JavascriptInterface
        public boolean streams() {
            return PhoneStream.active;
        }

        /** This phone's id as a player, if the car needed one before the page. */
        @JavascriptInterface
        public String phoneId() {
            return Server.prefs(MainActivity.this).getString("phone_id", "");
        }

        /** The page is this phone's copy, because no server answered. */
        @JavascriptInterface
        public boolean stored() {
            return fromShell;
        }

        /** Podcast episodes on this phone; also tells the page that this app can keep them. */
        @JavascriptInterface
        public String episodes() {
            main.post(episodes::refresh);
            return episodes.describe();
        }

        @JavascriptInterface
        public void episode(String json) {
            main.post(() -> {
                if (isDestroyed()) return;
                try {
                    JSONObject o = new JSONObject(json);
                    if ("open".equals(o.getString("cmd"))) openOffline(true);
                    else episodes.run(o);
                } catch (JSONException | IllegalStateException e) {
                    Log.w(TAG, "episode: " + e);
                }
            });
        }

        /** offline.html: is the server there? */
        @JavascriptInterface
        public boolean reachable() {
            return reachable;
        }

        /** offline.html: back to the server's page, or look for it once more. */
        @JavascriptInterface
        public void connect() {
            main.post(() -> {
                if (isDestroyed()) return;
                if (reachable && offlineOpen) closeOffline();
                else findServer();
            });
        }

        @JavascriptInterface
        public void post(String json) {
            main.post(() -> {
                if (isDestroyed()) return;
                try {
                    heard(new JSONObject(json));
                } catch (JSONException | IllegalArgumentException e) {
                    Log.w(TAG, "page: " + e);
                }
            });
        }
    }

    private void heard(JSONObject o) throws JSONException {
        if (o.has("settings")) {
            JSONObject s = o.getJSONObject("settings");
            for (Iterator<String> it = s.keys(); it.hasNext(); ) if (s.isNull(it.next())) it.remove();
            Server.prefs(this).edit().putString(SETTINGS, s.toString()).putString("page_address", address).apply();
            hub.setZone(s.has("linernotes.zone") ? s.getString("linernotes.zone") : null,
                    s.has("linernotes.phone.id") ? s.getString("linernotes.phone.id") : null);
        }
        if (o.has("offline")) {
            JSONObject f = o.getJSONObject("offline");
            boolean pagePlays = f.getBoolean("playing");
            if (pagePlays) episodes.stop();
            if (pagePlays || !episodes.owns()) hub.setOffline(pagePlays, f.getString("title"), f.getString("artist"), f.getString("album"));
        }
        if (o.has("colour")) {
            int colour = Color.parseColor(o.getString("colour"));
            root.setBackgroundColor(colour);
            boolean light = Color.luminance(colour) > 0.5;
            if (Build.VERSION.SDK_INT >= 30) {
                int both = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                getWindow().getInsetsController().setSystemBarsAppearance(light ? both : 0, both);
            } else {
                int both = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                root.setSystemUiVisibility(light ? both : 0);
            }
            if (Build.VERSION.SDK_INT < 35) {
                getWindow().setStatusBarColor(colour);
                getWindow().setNavigationBarColor(colour);
            }
        }
    }

    // ------------------------------------------------------------ views

    /** Newer Android versions draw apps behind the system bars; the page stays between them. */
    private void keepClearOfSystemBars() {
        if (Build.VERSION.SDK_INT < 30) return;
        getWindow().setDecorFitsSystemWindows(false);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return WindowInsets.CONSUMED;
        });
    }

    private void addProblem() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(dp(32), dp(32), dp(32), dp(32));
        TextView title = new TextView(this);
        title.setText("audiobank ist nicht erreichbar");
        title.setTextSize(20);
        title.setTextColor(getColor(R.color.text));
        title.setGravity(Gravity.CENTER);
        TextView text = new TextView(this);
        text.setText("Läuft der Server, und ist dieses Gerät im selben Netz oder mit Tailscale verbunden?");
        text.setTextColor(getColor(R.color.text2));
        text.setGravity(Gravity.CENTER);
        text.setPadding(0, dp(8), 0, dp(20));
        Button retry = new Button(this);
        retry.setText("Erneut versuchen");
        retry.setAllCaps(false);
        retry.setOnClickListener(v -> findServer());
        Button change = new Button(this);
        change.setText("Serveradresse ändern");
        change.setAllCaps(false);
        change.setOnClickListener(v -> askServer());
        stored = new Button(this);
        stored.setText("Auf diesem Handy");
        stored.setAllCaps(false);
        stored.setOnClickListener(v -> openOffline(true));
        box.addView(title);
        box.addView(text);
        box.addView(retry, new LinearLayout.LayoutParams(-2, -2));
        box.addView(stored, new LinearLayout.LayoutParams(-2, -2));
        box.addView(change, new LinearLayout.LayoutParams(-2, -2));
        box.setVisibility(View.GONE);
        problem = box;
        root.addView(box, new FrameLayout.LayoutParams(-1, -1));
    }

    private void addVolumeBox() {
        volumeBox = new LinearLayout(this);
        volumeBox.setOrientation(LinearLayout.VERTICAL);
        volumeBox.setPadding(dp(20), dp(14), dp(20), dp(14));
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(0xE6222222);
        shape.setCornerRadius(dp(16));
        volumeBox.setBackground(shape);
        volumeText = new TextView(this);
        volumeText.setTextColor(Color.WHITE);
        volumeText.setTextSize(16);
        volumeText.setGravity(Gravity.CENTER);
        volumeBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        volumeBar.setProgressTintList(android.content.res.ColorStateList.valueOf(Color.WHITE));
        volumeBox.addView(volumeText, new LinearLayout.LayoutParams(-1, -2));
        LinearLayout.LayoutParams bar = new LinearLayout.LayoutParams(-1, -2);
        bar.topMargin = dp(8);
        volumeBox.addView(volumeBar, bar);
        volumeBox.setVisibility(View.GONE);
        FrameLayout.LayoutParams place = new FrameLayout.LayoutParams(dp(280), ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        place.topMargin = dp(24);
        root.addView(volumeBox, place);
    }

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }
}
