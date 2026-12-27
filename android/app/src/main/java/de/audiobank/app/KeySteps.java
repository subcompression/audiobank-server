package de.audiobank.app;

/**
 * Turns presses of a volume key into volume steps. A held key repeats up to 20 times a second and the
 * network may be slow, so repeats are thinned out and only little may wait to be sent: letting go of
 * the key stops the change at once and nothing is made up for later.
 */
final class KeySteps {
    static final int STEP = 2;
    static final long REPEAT_MS = 150;
    static final int MAX_WAITING = 3 * STEP;

    private long lastStep = -REPEAT_MS;
    private int waiting;

    /** @return whether this press counts */
    synchronized boolean press(int direction, long now) {
        if (direction == 0 || now - lastStep < REPEAT_MS) return false;
        lastStep = now;
        if (Integer.signum(waiting) == -Integer.signum(direction)) waiting = 0; // turned round
        waiting = Math.max(-MAX_WAITING, Math.min(MAX_WAITING, waiting + Integer.signum(direction) * STEP));
        return true;
    }

    /** What is to be sent now. */
    synchronized int take() {
        int d = waiting;
        waiting = 0;
        return d;
    }
}
