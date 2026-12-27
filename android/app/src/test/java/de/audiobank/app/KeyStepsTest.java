package de.audiobank.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class KeyStepsTest {
    @Test
    public void heldKeyIsThinnedOut() {
        KeySteps s = new KeySteps();
        int sum = 0;
        for (long t = 0; t < 1000; t += 50) {
            s.press(1, t);
            sum += s.take();
        }
        assertEquals(7 * KeySteps.STEP, sum);
    }

    @Test
    public void slowNetworkDoesNotPileUp() {
        KeySteps s = new KeySteps();
        for (long t = 0; t < 10_000; t += 200) s.press(1, t);
        assertEquals(KeySteps.MAX_WAITING, s.take());
        assertEquals(0, s.take());
    }

    @Test
    public void turningRoundDropsWhatWaits() {
        KeySteps s = new KeySteps();
        assertTrue(s.press(1, 0));
        assertFalse(s.press(1, 100));
        assertTrue(s.press(1, 200));
        s.press(-1, 400);
        assertEquals(-KeySteps.STEP, s.take());
    }
}
