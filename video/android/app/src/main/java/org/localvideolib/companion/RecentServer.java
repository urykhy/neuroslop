package org.localvideolib.companion;

import android.content.Context;

/** Shared by the launcher and the separate browser playback activity. */
final class RecentServer {
    private RecentServer() {}

    static String get(Context context) {
        return context.getSharedPreferences("lan_library", Context.MODE_PRIVATE).getString("origin", null);
    }

    static void remember(Context context, String origin) {
        context.getSharedPreferences("lan_library", Context.MODE_PRIVATE).edit().putString("origin", origin).apply();
    }
}
