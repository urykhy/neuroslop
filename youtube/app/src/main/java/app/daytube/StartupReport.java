package app.daytube;

import android.os.SystemClock;
import org.json.JSONArray;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Map;

/** Main-thread, process-local history shared by the activity and playback service. */
final class StartupReport {
    private static final ArrayList<StartupReport> recent = new ArrayList<>();
    private final int request;
    private final long start;
    private final Map<String, Object> data = new LinkedHashMap<>();
    private final ArrayList<Object[]> events = new ArrayList<>();

    StartupReport(int request, long start) {
        this.request = request;
        this.start = start;
        data.put("request", request);
        data.put("time", System.currentTimeMillis());
        data.put("events", events);
        recent.add(0, this);
        if (recent.size() > 10) recent.remove(10);
    }

    static StartupReport find(int request, long start) {
        for (StartupReport report : recent) {
            if (report.request == request && report.start == start) return report;
        }
        return null;
    }

    static JSONArray history() {
        var rows = new ArrayList<Map<String, Object>>();
        for (StartupReport report : recent) rows.add(report.data);
        return new JSONArray(rows);
    }

    void event(long elapsed, String sanitizedLine) {
        events.add(new Object[] {elapsed, sanitizedLine});
    }

    void mark(String key, long ms) { data.put(key, ms); }

    void status(String label) {
        data.put("status", label);
        event(SystemClock.elapsedRealtime() - start, label);
    }
}
