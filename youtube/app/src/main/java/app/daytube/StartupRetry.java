package app.daytube;

/** Bounded backoff for a newly opened item, never a mid-playback retry loop. */
final class StartupRetry {
    static final long NONE = -1;
    private static final long RETRY_DELAY_MS = 500;
    private int attempts;
    private boolean eligible;

    void opened() {
        attempts = 0;
        eligible = true;
    }

    void clear() {
        eligible = false;
    }

    int attempts() { return attempts; }

    long nextDelayMs(int httpStatus, boolean wantsPlayback) {
        boolean retry = eligible && wantsPlayback && httpStatus == 403;
        clear();
        if (!retry) return NONE;
        attempts++;
        return RETRY_DELAY_MS;
    }
}
