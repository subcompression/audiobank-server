package de.audiobank.app;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public class Mp3FramesTest {
    /** 128 kbit/s, 44.1 kHz, stereo: 417 bytes */
    private static byte[] frame(int second, int third, int fourth, int size) {
        byte[] b = new byte[size];
        Arrays.fill(b, (byte) 7);
        b[0] = (byte) 0xFF;
        b[1] = (byte) second;
        b[2] = (byte) third;
        b[3] = (byte) fourth;
        return b;
    }

    private static List<Mp3Frames.Frame> cut(byte[] all, int piece) {
        Mp3Frames f = new Mp3Frames();
        List<Mp3Frames.Frame> out = new ArrayList<>();
        for (int i = 0; i < all.length; i += piece) {
            byte[] p = Arrays.copyOfRange(all, i, Math.min(all.length, i + piece));
            out.addAll(f.feed(p, p.length));
        }
        return out;
    }

    @Test
    public void titlesWithTagsInAnyPieces() throws Exception {
        ByteArrayOutputStream s = new ByteArrayOutputStream();
        for (int i = 0; i < 5; i++) s.write(frame(0xFB, 0x90, 0x00, 417));
        byte[] tag = new byte[10 + 300]; // its content looks like a frame
        tag[0] = 'I';
        tag[1] = 'D';
        tag[2] = '3';
        tag[3] = 3;
        tag[8] = 2;
        tag[9] = 44;
        System.arraycopy(frame(0xFB, 0x90, 0, 200), 0, tag, 20, 200);
        s.write(tag);
        for (int i = 0; i < 4; i++) s.write(frame(0xF3, 0x80, 0xC0, 208)); // MPEG 2, 64 kbit/s, 22.05 kHz, mono
        for (int piece : new int[] {1, 7, 1000, 100_000}) {
            List<Mp3Frames.Frame> got = cut(s.toByteArray(), piece);
            assertEquals("pieces of " + piece, 9, got.size());
            assertEquals(44100, got.get(0).rate);
            assertEquals(2, got.get(0).channels);
            assertEquals(1152, got.get(4).samples);
            assertEquals(22050, got.get(5).rate);
            assertEquals(1, got.get(8).channels);
            assertEquals(576, got.get(8).samples);
        }
    }

    @Test
    public void rubbishIsSkipped() throws Exception {
        ByteArrayOutputStream s = new ByteArrayOutputStream();
        s.write(new byte[] {1, 2, (byte) 0xFF, (byte) 0xFB, (byte) 0x90, 0, 5});
        for (int i = 0; i < 3; i++) s.write(frame(0xFB, 0x92, 0x40, 418));
        assertEquals(3, cut(s.toByteArray(), 100).size());
    }
}
