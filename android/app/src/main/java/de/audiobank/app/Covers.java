package de.audiobank.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Pictures for the car's display, which takes them only from an app on the phone and not from the network.
 * Other apps can ask here as well, so it answers nothing but the pictures that the menu has named.
 */
public final class Covers extends ContentProvider {
    private static final String AUTHORITY = "de.audiobank.app.covers";
    private static final int KEPT = 400;

    /** The server's current address, see Hub.setBase. */
    static volatile String base;

    private static final Map<String, String> named = new ConcurrentHashMap<>();

    /** The address for a picture of the server ("/api/…") or a file of this app; null stays null. */
    static Uri uri(String source) {
        if (source == null || source.isEmpty()) return null;
        String key = key(source);
        named.put(key, source);
        return new Uri.Builder().scheme("content").authority(AUTHORITY).appendPath(key).build();
    }

    static String key(String source) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(source.getBytes(StandardCharsets.UTF_8));
            StringBuilder s = new StringBuilder();
            for (int i = 0; i < 16; i++) s.append(String.format("%02x", hash[i]));
            return s.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        String key = uri.getLastPathSegment();
        String source = key == null ? null : named.get(key);
        Context c = getContext();
        if (source == null || c == null || !"r".equals(mode)) throw new FileNotFoundException();
        if (!source.startsWith("/api/")) return ParcelFileDescriptor.open(new File(source), ParcelFileDescriptor.MODE_READ_ONLY);
        File dir = new File(c.getCacheDir(), "covers");
        File kept = new File(dir, key);
        if (!kept.exists()) {
            String server = base;
            if (server == null || !(dir.isDirectory() || dir.mkdirs())) throw new FileNotFoundException();
            try {
                load(server + source, kept);
            } catch (IOException e) {
                throw new FileNotFoundException(e.toString());
            }
            tidy(dir);
        }
        return ParcelFileDescriptor.open(kept, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    private static void load(String url, File to) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(5000);
        c.setReadTimeout(15_000);
        File part = File.createTempFile("cover", null, to.getParentFile()); // two may ask at once
        try {
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(part)) {
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            }
            if (!part.renameTo(to)) throw new IOException("not kept");
        } finally {
            part.delete();
            c.disconnect();
        }
    }

    private static void tidy(File dir) {
        File[] all = dir.listFiles();
        if (all == null || all.length <= KEPT) return;
        Arrays.sort(all, Comparator.comparingLong(File::lastModified));
        for (int i = 0; i < all.length - KEPT * 3 / 4; i++) all[i].delete();
    }

    @Override
    public String getType(Uri uri) {
        return "image/*";
    }

    @Override
    public Cursor query(Uri uri, String[] columns, String where, String[] args, String order) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String where, String[] args) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String where, String[] args) {
        return 0;
    }
}
