package app.daytube;

public class StartupRetryTest {
    public static void main(String[] args) {
        StartupRetry retry = new StartupRetry();
        assert retry.nextDelayMs(403, true) == StartupRetry.NONE;

        retry.opened();
        assert retry.nextDelayMs(403, true) == 500;
        assert retry.attempts() == 1;
        assert retry.nextDelayMs(403, true) == StartupRetry.NONE;
        assert retry.attempts() == 1;
        assert retry.nextDelayMs(403, true) == StartupRetry.NONE;

        retry.opened(); // A new video gets its own retry budget.
        assert retry.attempts() == 0;
        retry.clear(); // Ready, ended, paused during backoff, or removed.
        assert retry.nextDelayMs(403, true) == StartupRetry.NONE;

        retry.opened();
        assert retry.nextDelayMs(403, false) == StartupRetry.NONE;
        assert retry.nextDelayMs(403, true) == StartupRetry.NONE;

        for (int status : new int[]{0, 401, 404, 429, 500}) {
            retry.opened();
            assert retry.nextDelayMs(status, true) == StartupRetry.NONE;
            assert retry.nextDelayMs(403, true) == StartupRetry.NONE;
            retry.opened();
            assert retry.nextDelayMs(403, true) == 500;
            assert retry.nextDelayMs(status, true) == StartupRetry.NONE;
            assert retry.nextDelayMs(403, true) == StartupRetry.NONE;
        }
    }
}
