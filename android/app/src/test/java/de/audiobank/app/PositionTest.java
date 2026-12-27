package de.audiobank.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class PositionTest {
    private static final int[] CHAPTERS = {0, 145, 299};
    private static final int[] NONE = {};

    @Test
    public void skipsByChapter() {
        assertEquals(145, Position.next(CHAPTERS, 20));
        assertEquals(330, Position.next(CHAPTERS, 300)); // after the last one
        assertEquals(145, Position.previous(CHAPTERS, 200));
        assertEquals(0, Position.previous(CHAPTERS, 146)); // just begun: the one before
        assertEquals(0, Position.previous(CHAPTERS, 2));
    }

    @Test
    public void skipsBySecondsWithoutChapters() {
        assertEquals(50, Position.next(NONE, 20));
        assertEquals(0, Position.previous(NONE, 20));
        assertEquals(70, Position.previous(NONE, 100));
    }

    @Test
    public void heardNearTheEnd() {
        assertTrue(Position.finished(3541, 3600));
        assertFalse(Position.finished(3000, 3600));
        assertFalse(Position.finished(10, 0)); // length unknown
    }
}
