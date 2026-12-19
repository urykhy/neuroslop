package app.daybreak.weather;

import android.app.job.JobParameters;
import android.app.job.JobService;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.os.Handler;
import android.os.Looper;
import org.json.JSONObject;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.FutureTask;

public final class WidgetWeatherJob extends JobService {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<JobParameters, FutureTask<Void>> active = new ConcurrentHashMap<>();

    @Override public boolean onStartJob(JobParameters params) {
        FutureTask<Void> task = new FutureTask<>(() -> {
            try { refresh(getApplicationContext()); }
            finally { main.post(() -> { if (active.remove(params) != null) jobFinished(params, false); }); }
            return null;
        });
        active.put(params, task);
        worker.execute(task);
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        FutureTask<Void> task = active.remove(params);
        if (task != null) task.cancel(true);
        return false;
    }

    @Override public void onDestroy() {
        active.clear();
        worker.shutdownNow();
        super.onDestroy();
    }

    private static void refresh(Context context) {
        if (!WeatherWidget.interactive(context)) return;
        ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
        NetworkCapabilities capabilities = manager.getNetworkCapabilities(manager.getActiveNetwork());
        boolean online = capabilities != null && capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
        int[] ids = WeatherWidget.ids(context);
        long threshold = System.currentTimeMillis() - WidgetForecast.DAY_MS;
        Map<String, JSONObject> refreshed = new HashMap<>();
        for (int id : ids) {
            JSONObject place = WeatherWidget.config(context, id).optJSONObject("place");
            if (place == null) continue;
            JSONObject cached = WeatherWidget.forecast(context, id);
            if (WidgetForecast.hasWind(cached) && cached.optLong("savedAt") >= threshold) {
                String key = WeatherWidget.locationKey(place);
                JSONObject previous = refreshed.get(key);
                if (previous == null || previous.optLong("savedAt") < cached.optLong("savedAt")) refreshed.put(key, cached);
            }
        }
        for (int id : ids) {
            if (Thread.currentThread().isInterrupted() || !WeatherWidget.interactive(context)) return;
            JSONObject place = WeatherWidget.config(context, id).optJSONObject("place");
            if (place == null) continue;
            String key = WeatherWidget.locationKey(place);
            if (online && !refreshed.containsKey(key) && WeatherWidget.claimRefresh(context, key, System.currentTimeMillis())) {
                JSONObject record = null;
                try { record = WidgetForecast.fetch(place); }
                catch (java.io.IOException | org.json.JSONException ignored) { /* Keep the last good forecast. */ }
                refreshed.put(key, record);
            }
            JSONObject record = refreshed.get(key);
            if (record != null) WeatherWidget.updateForecast(context, id, key, record);
            WeatherWidget.render(context, id);
        }
    }
}
