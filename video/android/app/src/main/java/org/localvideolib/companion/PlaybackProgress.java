package org.localvideolib.companion;

final class PlaybackProgress {
    record Checkpoint(long millis, boolean finished) {}

    private boolean played;
    private Checkpoint latest;

    void playing() {
        if (completed()) latest = null; // Starting a replay makes it an unfinished viewing again.
        played = true;
    }

    Checkpoint capture(long millis, boolean finished) {
        if (!played || millis < 0 || completed()
                || (!finished && latest != null && latest.millis() == millis)) return null;
        return latest = new Checkpoint(millis, finished);
    }

    boolean completed() {
        return latest != null && latest.finished();
    }

    boolean isLatest(Checkpoint checkpoint) {
        return latest == checkpoint;
    }

    void failed(Checkpoint checkpoint) {
        if (isLatest(checkpoint) && !checkpoint.finished()) latest = null;
    }
}
