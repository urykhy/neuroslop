package app.daytube;

import android.content.SharedPreferences;
import java.util.concurrent.atomic.AtomicReference;

/** Private native channel for response cookies. Never part of the WebView result. */
final class ImportedSession {
    private static long generation;
    private final long revision;
    private final String original;
    private final SharedPreferences settings;
    final AtomicReference<String> updates = new AtomicReference<>();

    private ImportedSession(SharedPreferences settings, String original) {
        this.settings = settings;
        this.original = original;
        revision = generation;
    }

    static synchronized ImportedSession capture(SharedPreferences settings, String session) {
        return YouTubeCookies.scoped(session) && session.equals(settings.getString(YouTubeCookies.KEY, null))
                ? new ImportedSession(settings, session) : null;
    }

    static synchronized void replace(SharedPreferences settings, String saved, boolean enabled) {
        generation++;
        settings.edit().putString(YouTubeCookies.KEY, saved).putBoolean("useSession", enabled).apply();
    }

    void commit() {
        String changes = updates.get();
        if (changes == null) return;
        synchronized (ImportedSession.class) {
            if (revision != generation) return;
            String current = settings.getString(YouTubeCookies.KEY, null);
            if (!YouTubeCookies.scoped(current)) return;
            String next = YouTubeCookies.merge(original, current, changes, System.currentTimeMillis() / 1000);
            if (!next.equals(current)) {
                settings.edit().putString(YouTubeCookies.KEY, next).apply();
                android.util.Log.i("DaytubeRecommend", "event=imported_cookies_updated");
            }
        }
    }
}
