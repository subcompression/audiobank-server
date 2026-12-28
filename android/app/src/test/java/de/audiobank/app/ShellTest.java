package de.audiobank.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

public class ShellTest {
    @Rule
    public TemporaryFolder tmp = new TemporaryFolder();

    private final Map<String, String> server = new HashMap<>();
    private int asked;

    private byte[] get(String path) throws IOException {
        asked++;
        if (!server.containsKey(path)) throw new FileNotFoundException(path);
        return server.get(path).getBytes(StandardCharsets.UTF_8);
    }

    private void page(String version) {
        server.clear();
        server.put("/", "<link rel=\"icon\" href=\"/icon.svg\"><link href=\"/assets/" + version + ".css\">"
                + "<a href=\"https://example.org/x\"></a><script src=\"/assets/" + version + ".js\"></script>");
        server.put("/icon.svg", "<svg/>");
        server.put("/assets/" + version + ".js", "js " + version);
        server.put("/assets/" + version + ".css", "a{src:url(/assets/f.woff2?x=1)}b{background:url('data:image/png;base64,AA')}c{src:url(\"g.woff2\")}");
        server.put("/assets/f.woff2", "font");
        server.put("/assets/g.woff2", "font 2");
    }

    @Test
    public void keepsThePageWithAllItsFiles() throws IOException {
        Shell shell = new Shell(new File(tmp.getRoot(), "shell"));
        assertFalse(shell.ready());
        page("one");
        shell.refresh(this::get);
        assertTrue(shell.ready());
        for (String path : server.keySet()) assertArrayEquals(path, get(path), shell.read(path));
        assertEquals("text/javascript", Shell.type("/assets/one.js"));
        assertEquals("text/html", Shell.type("/"));

        asked = 0;
        shell.refresh(this::get); // nothing new: only the page itself is asked for
        assertEquals(1, asked);

        page("two");
        shell.refresh(this::get);
        assertNull(shell.read("/assets/one.js"));
        assertArrayEquals(get("/assets/two.js"), shell.read("/assets/two.js"));
    }

    @Test
    public void anInterruptedUpdateLeavesTheOldPage() throws IOException {
        Shell shell = new Shell(new File(tmp.getRoot(), "shell"));
        page("one");
        shell.refresh(this::get);
        page("two");
        server.remove("/assets/g.woff2");
        try {
            shell.refresh(this::get);
            throw new AssertionError("should fail");
        } catch (FileNotFoundException expected) {
            assertArrayEquals("js one".getBytes(StandardCharsets.UTF_8), shell.read("/assets/one.js"));
        }
        assertEquals(1, tmp.getRoot().listFiles().length);
    }

    @Test
    public void staysInItsFolder() throws IOException {
        Shell shell = new Shell(new File(tmp.getRoot(), "shell"));
        page("one");
        shell.refresh(this::get);
        tmp.newFile("secret");
        assertNull(shell.read("/../secret"));
        assertNull(shell.read("secret"));
        assertNull(shell.read("/assets"));
    }
}
