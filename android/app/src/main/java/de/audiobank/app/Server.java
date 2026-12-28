package de.audiobank.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.function.BooleanSupplier;

/** The addresses the user entered, and plain HTTP to the server behind them. */
final class Server {
    private static final String HOME = "address";
    private static final String AWAY = "address_away";
    private static final int CONNECT_MS = 4000;
    private static final int READ_MS = 8000;

    private Server() {}

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("audiobank", Context.MODE_PRIVATE);
    }

    static String home(Context c) {
        return prefs(c).getString(HOME, "");
    }

    static String away(Context c) {
        return prefs(c).getString(AWAY, "");
    }

    static void save(Context c, String home, String away) {
        prefs(c).edit().putString(HOME, home).putString(AWAY, away).apply();
    }

    /** The addresses in the order they are tried. */
    static List<String> addresses(Context c) {
        List<String> all = new ArrayList<>();
        if (!home(c).isEmpty()) all.add(home(c));
        if (!away(c).isEmpty()) all.add(away(c));
        return all;
    }

    /**
     * What a typed address can mean. "192.168.1.5" is tried on audiobank's port 8000 first, then as
     * https and http without a port; a full address is taken as it is.
     */
    static List<String> candidates(String typed) {
        List<String> out = new ArrayList<>();
        String s = typed.trim();
        boolean scheme = s.matches("(?i)https?://.*");
        String prefix = scheme ? s.substring(0, s.indexOf("://") + 3).toLowerCase(java.util.Locale.ROOT) : "";
        String host = s.substring(prefix.length()).replaceAll("[/?#].*$", "");
        if (host.isEmpty() || host.matches(".*[\\s@\\\\].*")) return out;
        if (scheme) {
            out.add(prefix + host);
        } else if (host.matches(".*[^:]:\\d+$|^\\[.*\\]:\\d+$")) {
            out.add("http://" + host);
            out.add("https://" + host);
        } else {
            out.add("http://" + host + ":8000");
            out.add("https://" + host);
            out.add("http://" + host);
        }
        return out;
    }

    /** The first address in the list with an audiobank behind it, or null. All are asked at once. */
    static String firstReachable(List<String> addresses) {
        if (addresses.isEmpty()) return null;
        ExecutorService pool = Executors.newFixedThreadPool(addresses.size());
        try {
            List<Future<Boolean>> answers = new ArrayList<>();
            for (String a : addresses) answers.add(pool.submit(() -> isAudiobank(a)));
            for (int i = 0; i < answers.size(); i++) {
                try {
                    if (answers.get(i).get()) return addresses.get(i);
                } catch (ExecutionException ignored) {
                    // not this one
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return null;
                }
            }
            return null;
        } finally {
            pool.shutdownNow();
        }
    }

    static boolean isAudiobank(String base) {
        try {
            return "ok".equals(new JSONObject(request("GET", base + "/api/health/live", null, CONNECT_MS)).optString("status"));
        } catch (Exception e) {
            return false;
        }
    }

    static final class Refused extends IOException {
        final int status;

        Refused(int status, String detail) {
            super(detail);
            this.status = status;
        }
    }

    static String request(String method, String url, Object body) throws IOException {
        return request(method, url, body, READ_MS);
    }

    private static String request(String method, String url, Object body, int readMs) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(CONNECT_MS);
            c.setReadTimeout(readMs);
            c.setRequestMethod(method);
            if (body != null) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                c.getOutputStream().write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = c.getResponseCode();
            String text = read(status < 400 ? c.getInputStream() : c.getErrorStream());
            if (status >= 400) throw new Refused(status, text);
            return text;
        } finally {
            c.disconnect();
        }
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            StringBuilder sb = new StringBuilder();
            char[] buf = new char[4096];
            for (int n; (n = r.read(buf)) > 0; ) sb.append(buf, 0, n);
            return sb.toString();
        }
    }

    interface OnEvent {
        void event(String name, String data);
    }

    /** Follow a Server-Sent Events stream until it ends, fails or `wanted` turns false. */
    static void follow(HttpURLConnection c, BooleanSupplier wanted, OnEvent on) throws IOException {
        c.setConnectTimeout(CONNECT_MS);
        c.setReadTimeout(60_000); // the server sends a sign of life far more often
        c.setRequestProperty("Accept", "text/event-stream");
        if (c.getResponseCode() != 200) throw new Refused(c.getResponseCode(), "");
        try (BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
            readEvents(r, wanted, on);
        }
    }

    static void readEvents(BufferedReader r, BooleanSupplier wanted, OnEvent on) throws IOException {
        String event = "message";
        StringBuilder data = new StringBuilder();
        for (String line; wanted.getAsBoolean() && (line = r.readLine()) != null; ) {
            if (line.isEmpty()) {
                if (data.length() > 0) on.event(event, data.toString());
                event = "message";
                data.setLength(0);
            } else if (line.startsWith("event:")) {
                event = line.substring(6).trim();
            } else if (line.startsWith("data:")) {
                if (data.length() > 0) data.append('\n');
                data.append(line.substring(5).trim());
            }
        }
    }
}
