package de.audiobank.app;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The web interface as the server last delivered it, so that it opens without the server, too. It is shown
 * under the server's own address: there the page finds its settings and its offline albums.
 */
final class Shell {
    private static final String INDEX = "/index.html";
    private static final Pattern IN_HTML = Pattern.compile("(?:src|href)=\"(/[^\"/][^\"]*)\"");
    private static final Pattern IN_CSS = Pattern.compile("url\\(\\s*[\"']?([^\"')]+)[\"']?\\s*\\)");
    private static final int MAX_FILES = 200;

    interface Source {
        byte[] get(String path) throws IOException;
    }

    private final File folder;

    /** `folder` is Shell's own: whatever else is in it goes with the next version. */
    Shell(File folder) {
        this.folder = folder;
    }

    synchronized boolean ready() {
        return new File(folder, INDEX).isFile();
    }

    /** The file for a path of the page, or null. Never one outside the folder. */
    synchronized byte[] read(String path) {
        if (!safe(path)) return null;
        File f = new File(folder, path.equals("/") ? INDEX : path);
        try {
            return f.isFile() ? Files.readAllBytes(f.toPath()) : null;
        } catch (IOException e) {
            return null;
        }
    }

    static boolean safe(String path) {
        return path.startsWith("/") && !path.contains("..") && !path.contains("\\") && path.indexOf('\0') < 0;
    }

    static String type(String path) {
        String end = path.substring(path.lastIndexOf('.') + 1);
        switch (end) {
            case "js": return "text/javascript";
            case "css": return "text/css";
            case "svg": return "image/svg+xml";
            case "png": return "image/png";
            case "ico": return "image/x-icon";
            case "woff2": return "font/woff2";
            case "webmanifest": return "application/manifest+json";
            default: return "text/html";
        }
    }

    /** Fetch the page and the files it names, if it is another one than here. All or nothing. */
    void refresh(Source server) throws IOException {
        byte[] index = server.get("/");
        byte[] old = read("/");
        if (old != null && java.util.Arrays.equals(old, index)) return;
        File fresh = new File(folder.getPath() + "-new");
        delete(fresh);
        try {
            Set<String> seen = new LinkedHashSet<>();
            Deque<String> open = new ArrayDeque<>();
            write(new File(fresh, INDEX), index);
            find(IN_HTML, "/", index, seen, open);
            while (!open.isEmpty()) {
                String path = open.remove();
                if (seen.size() > MAX_FILES) throw new IOException("too many files");
                byte[] data = server.get(path);
                write(new File(fresh, path), data);
                if (path.endsWith(".css")) find(IN_CSS, path, data, seen, open);
            }
            synchronized (this) {
                delete(folder);
                if (!fresh.renameTo(folder)) throw new IOException("cannot rename");
            }
        } finally {
            delete(fresh);
        }
    }

    private static void find(Pattern what, String from, byte[] text, Set<String> seen, Deque<String> open) {
        Matcher m = what.matcher(new String(text, StandardCharsets.UTF_8));
        while (m.find()) {
            String path = m.group(1).replaceAll("[?#].*$", "");
            if (path.isEmpty() || path.startsWith("//") || path.matches("(?i)[a-z][a-z0-9+.-]*:.*")) continue;
            if (!path.startsWith("/")) path = from.substring(0, from.lastIndexOf('/') + 1) + path;
            if (safe(path) && seen.add(path)) open.add(path);
        }
    }

    private static void write(File f, byte[] data) throws IOException {
        Files.createDirectories(f.getParentFile().toPath());
        Files.write(f.toPath(), data);
    }

    private static void delete(File f) {
        File[] all = f.listFiles();
        if (all != null) for (File x : all) delete(x);
        f.delete();
    }

    static byte[] http(String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(5000);
            c.setReadTimeout(20_000);
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode() + " for " + url);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            try (InputStream in = c.getInputStream()) {
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally {
            c.disconnect();
        }
    }
}
