package de.audiobank.app;

import java.util.ArrayList;
import java.util.List;

/**
 * Cuts a running MP3 stream into its frames, for Android's decoder. The server passes on what Lyrion sends: one
 * title after the other without a break, each possibly with tags (and a cover) in front of it.
 */
final class Mp3Frames {
    private static final int[][] KBIT = {
            {0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320}, // MPEG 1
            {0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160}, // MPEG 2 and 2.5
    };
    private static final int[] RATES = {44100, 48000, 32000};

    static final class Frame {
        final byte[] data;
        final int rate;
        final int channels;
        final int samples;

        Frame(byte[] data, int rate, int channels, int samples) {
            this.data = data;
            this.rate = rate;
            this.channels = channels;
            this.samples = samples;
        }
    }

    private byte[] buffer = new byte[64 * 1024];
    private int from;
    private int to;
    private long skip; // rest of a tag
    private boolean insync;

    /** The frames that these bytes complete. */
    List<Frame> feed(byte[] bytes, int length) {
        List<Frame> out = new ArrayList<>();
        append(bytes, length);
        while (true) {
            if (skip > 0) {
                int n = (int) Math.min(skip, to - from);
                from += n;
                skip -= n;
                if (skip > 0) return out;
            }
            if (to - from < 10) return out;
            if (buffer[from] == 'I' && buffer[from + 1] == 'D' && buffer[from + 2] == '3' && tagSize(from) >= 0) {
                skip = tagSize(from);
                insync = false;
                continue;
            }
            int size = size(from);
            if (size == 0) {
                from++;
                insync = false;
                continue;
            }
            if (!insync) { // anything can look like the start of a frame: the next one has to follow
                if (to - from < size + 4) return out;
                if (size(from + size) == 0) {
                    from++;
                    continue;
                }
                insync = true;
            }
            if (to - from < size) return out;
            byte[] data = new byte[size];
            System.arraycopy(buffer, from, data, 0, size);
            out.add(new Frame(data, rate(from), (data[3] >> 6 & 3) == 3 ? 1 : 2, version(from) == 3 ? 1152 : 576));
            from += size;
        }
    }

    private void append(byte[] bytes, int length) {
        if (to + length > buffer.length) {
            int kept = to - from;
            byte[] target = kept + length > buffer.length ? new byte[(kept + length) * 2] : buffer;
            System.arraycopy(buffer, from, target, 0, kept);
            buffer = target;
            from = 0;
            to = kept;
        }
        System.arraycopy(bytes, 0, buffer, to, length);
        to += length;
    }

    private long tagSize(int at) {
        long size = 0;
        for (int i = 6; i < 10; i++) {
            if (buffer[at + i] < 0) return -1; // seven bits each
            size = size << 7 | buffer[at + i];
        }
        return size + ((buffer[at + 5] & 0x10) != 0 ? 20 : 10);
    }

    /** 3: MPEG 1, 2: MPEG 2, 0: MPEG 2.5 */
    private int version(int at) {
        return buffer[at + 1] >> 3 & 3;
    }

    private int rate(int at) {
        int rate = RATES[buffer[at + 2] >> 2 & 3];
        return version(at) == 3 ? rate : version(at) == 2 ? rate / 2 : rate / 4;
    }

    /** Bytes of the Layer III frame that starts here, 0 if none does. */
    private int size(int at) {
        if (buffer[at] != (byte) 0xFF || (buffer[at + 1] & 0xE0) != 0xE0) return 0;
        int bitrate = buffer[at + 2] >> 4 & 15;
        if (version(at) == 1 || (buffer[at + 1] >> 1 & 3) != 1 || bitrate == 0 || bitrate == 15 || (buffer[at + 2] >> 2 & 3) == 3) return 0;
        boolean first = version(at) == 3;
        return (first ? 144 : 72) * KBIT[first ? 0 : 1][bitrate] * 1000 / rate(at) + (buffer[at + 2] >> 1 & 1);
    }
}
