package org.localvideolib.companion;

import static org.junit.Assert.*;

import org.junit.Test;

public class PlaybackProgressTest {
    @Test public void openingWithoutPlayingDoesNotChangeResume() {
        var playback = new PlaybackProgress();
        assertNull(playback.capture(20_000, false));
        assertNull(playback.capture(20_000, true));
    }

    @Test public void savesOnceAtSamePositionAndCanRetryFailedSave() {
        var playback = new PlaybackProgress();
        playback.playing();
        var first = playback.capture(8_250, false);
        assertEquals(new PlaybackProgress.Checkpoint(8_250, false), first);
        assertNull(playback.capture(8_250, false));
        playback.failed(first);
        assertEquals(first, playback.capture(8_250, false));
    }

    @Test public void completionSuppressesPauseSaveUntilReplay() {
        var playback = new PlaybackProgress();
        playback.playing();
        var position = playback.capture(20_000, false);
        var finished = playback.capture(20_000, true);
        assertTrue(playback.completed());
        assertEquals(new PlaybackProgress.Checkpoint(20_000, true), finished);
        playback.failed(position);
        playback.failed(finished);
        assertTrue(playback.isLatest(finished));
        assertNull(playback.capture(20_000, false));
        assertNull(playback.capture(20_000, true));
        playback.playing();
        assertFalse(playback.isLatest(finished));
        assertEquals(new PlaybackProgress.Checkpoint(1_000, false), playback.capture(1_000, false));
    }
}
