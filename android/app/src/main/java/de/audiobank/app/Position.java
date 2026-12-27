package de.audiobank.app;

/** Where to go in an episode; separate from the player so it can be tested. */
final class Position {
    private static final int STEP = 30;
    private static final int END_MARGIN = 60;

    private Position() {}

    /** Skip forward: the next chapter, without chapters 30 seconds on. */
    static int next(int[] chapters, int now) {
        for (int c : chapters) if (c > now) return c;
        return now + STEP;
    }

    /** Skip back: the start of this chapter, right after it the one before; without chapters 30 seconds. */
    static int previous(int[] chapters, int now) {
        int to = -1;
        for (int c : chapters) if (c < now - 3) to = c;
        return to >= 0 ? to : chapters.length > 0 ? 0 : Math.max(0, now - STEP);
    }

    /** As on the server: this close to the end an episode was heard. */
    static boolean finished(int position, int duration) {
        return duration > END_MARGIN * 2 && position >= duration - END_MARGIN;
    }
}
