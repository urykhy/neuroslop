package app.daytube;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.regex.Pattern;

/** Local Media3 checkpoints. Legacy positions have no timestamp and rank below dated saves. */
final class PlaybackPositions {
    private static final Pattern ID = Pattern.compile("[A-Za-z0-9_-]{11}");
    private static final String TIME = "at:";
    static final String SYNC_REVISION = "sync:revision";
    private final SharedPreferences prefs;

    PlaybackPositions(Context context) {
        prefs = context.getSharedPreferences("progress", Context.MODE_PRIVATE);
    }

    void save(String id, long positionMs, boolean requestSync) {
        if (!ID.matcher(id).matches() || positionMs < 0) return;
        long at = Math.max(System.currentTimeMillis(), prefs.getLong(TIME + id, 0) + 1);
        var edit = prefs.edit().putLong(id, positionMs).putLong(TIME + id, at);
        if (requestSync) edit.putLong(SYNC_REVISION, prefs.getLong(SYNC_REVISION, 0) + 1);
        edit.apply();
    }

    long resume(String id, JSONObject synced) {
        long local = prefs.getLong(id, 0);
        if (synced == null) return local;
        long localTime = prefs.getLong(TIME + id, prefs.contains(id) ? 1 : 0);
        long at = synced.optLong("at", 0), position = synced.optLong("positionMs", -1);
        if (position < 0 || at <= 0 || at < localTime) return local;
        return at == localTime ? Math.min(position, local) : position;
    }

    JSONObject snapshot() throws JSONException {
        JSONObject result = new JSONObject();
        var saved = prefs.getAll();
        for (String id : saved.keySet()) {
            if (!ID.matcher(id).matches() || !(saved.get(id) instanceof Long position)) continue;
            long at = saved.get(TIME + id) instanceof Long timestamp ? timestamp : 1;
            result.put(id, new JSONObject().put("at", at).put("positionMs", position));
        }
        return result;
    }

    void listen(SharedPreferences.OnSharedPreferenceChangeListener listener) {
        prefs.registerOnSharedPreferenceChangeListener(listener);
    }

    void stopListening(SharedPreferences.OnSharedPreferenceChangeListener listener) {
        prefs.unregisterOnSharedPreferenceChangeListener(listener);
    }
}
