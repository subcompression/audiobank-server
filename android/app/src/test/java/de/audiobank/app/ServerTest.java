package de.audiobank.app;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

import java.io.BufferedReader;
import java.io.StringReader;
import java.util.ArrayList;
import java.util.List;

public class ServerTest {
    @Test
    public void typedAddresses() {
        assertEquals(List.of("http://10.0.0.5:8000", "https://10.0.0.5", "http://10.0.0.5"), Server.candidates(" 10.0.0.5 "));
        assertEquals(List.of("http://10.0.0.5:8001", "https://10.0.0.5:8001"), Server.candidates("10.0.0.5:8001"));
        assertEquals(List.of("http://10.0.0.5:8000"), Server.candidates("http://10.0.0.5:8000/#/home"));
        assertEquals("http://nuc.tail1.ts.net:8000", Server.candidates("nuc.tail1.ts.net").get(0));
        assertEquals(List.of(), Server.candidates(""));
        assertEquals(List.of(), Server.candidates("http://"));
        assertEquals(List.of(), Server.candidates("mein server"));
    }

    @Test
    public void eventStream() throws Exception {
        List<String> got = new ArrayList<>();
        Server.readEvents(new BufferedReader(new StringReader(": keep-alive\n\nevent: zones\ndata: {\"a\":1}\n\nevent: x\ndata: 1\ndata: 2\n\n")),
                () -> true, (n, d) -> got.add(n + "=" + d));
        assertEquals(List.of("zones={\"a\":1}", "x=1\n2"), got);
    }
}
