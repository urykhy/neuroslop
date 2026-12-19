package app.daybreak.weather;

import android.net.Uri;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneId;

final class WidgetForecast {
    private static final long HOUR = 3600;
    private static final long FRESH_MS = 30 * 60 * 1000;
    static final long DAY_MS = 24 * 60 * 60 * 1000;
    static final int RAIN = 1;
    static final int SNOW = 2;

    static final class Reading {
        String zone;
        double temperature = Double.NaN;
        double feels = Double.NaN;
        double precipitation = Double.NaN;
        double wind = Double.NaN;
        int code = -1;
        boolean daylight = true;
        boolean cached;
        int imminent;
        long start;
    }

    static JSONObject fetch(JSONObject place) throws IOException, JSONException {
        String url = Uri.parse("https://api.open-meteo.com/v1/forecast").buildUpon()
                .appendQueryParameter("latitude", Double.toString(place.optDouble("lat")))
                .appendQueryParameter("longitude", Double.toString(place.optDouble("lon")))
                .appendQueryParameter("current", "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,is_day")
                .appendQueryParameter("hourly", "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,is_day,rain,showers,snowfall")
                .appendQueryParameter("timezone", "auto").appendQueryParameter("timeformat", "unixtime")
                .appendQueryParameter("wind_speed_unit", "ms")
                .appendQueryParameter("forecast_days", "3").build().toString();
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(6000);
        connection.setReadTimeout(6000);
        connection.setInstanceFollowRedirects(false);
        try {
            if (connection.getResponseCode() != 200) throw new IOException("Forecast request failed");
            try (InputStream stream = connection.getInputStream(); ByteArrayOutputStream body = new ByteArrayOutputStream()) {
                byte[] bytes = new byte[4096];
                for (int count; (count = stream.read(bytes)) != -1;) {
                    if (Thread.currentThread().isInterrupted() || body.size() + count > 200000) {
                        throw new IOException("Forecast request interrupted or too large");
                    }
                    body.write(bytes, 0, count);
                }
                JSONObject data = new JSONObject(new String(body.toByteArray(), StandardCharsets.UTF_8));
                JSONObject record = new JSONObject().put("savedAt", System.currentTimeMillis()).put("data", data);
                if (!valid(record)) throw new IOException("Incomplete forecast");
                return record;
            }
        } finally {
            connection.disconnect();
        }
    }

    static boolean hasWind(JSONObject record) {
        return valid(record) && record.optJSONObject("data").optJSONObject("hourly").has("wind_speed_10m");
    }

    static boolean valid(JSONObject record) {
        JSONObject data = record == null ? null : record.optJSONObject("data");
        if (data == null || record.optLong("savedAt") <= 0 || data.optJSONObject("current") == null
                || !data.optJSONObject("current").has("time") || data.optJSONObject("hourly") == null) return false;
        JSONArray times = data.optJSONObject("hourly").optJSONArray("time");
        try {
            ZoneId.of(data.getString("timezone"));
            return times != null && times.length() > 0;
        } catch (RuntimeException | JSONException ignored) {
            return false;
        }
    }

    static Reading reading(JSONObject record, long nowMillis) {
        Reading result = new Reading();
        if (!valid(record)) return result;
        JSONObject data = record.optJSONObject("data");
        result.zone = data.optString("timezone");
        ZoneId zone = ZoneId.of(result.zone);
        long now = nowMillis / 1000;
        JSONObject current = data.optJSONObject("current");
        long observed = current.optLong("time");
        JSONArray times = data.optJSONObject("hourly").optJSONArray("time");
        JSONObject hourly = data.optJSONObject("hourly");
        boolean fresh = nowMillis - record.optLong("savedAt") < FRESH_MS && observed <= now
                && sameDate(observed, now, zone);
        int wet = 0;
        boolean hasCurrent = false;
        if (fresh) {
            result.temperature = current.optDouble("temperature_2m");
            result.feels = current.optDouble("apparent_temperature");
            result.precipitation = current.optDouble("precipitation");
            result.wind = current.optDouble("wind_speed_10m");
            result.code = current.optInt("weather_code", -1);
            result.daylight = current.optInt("is_day", 1) != 0;
            wet = wet(result.code, result.precipitation, 0, 0, 0);
            hasCurrent = true;
        } else {
            for (int i = 0; i < times.length(); i++) {
                long time = times.optLong(i);
                if (time <= now && now < time + HOUR && sameDate(time, now, zone)) {
                    result.temperature = field(hourly, "temperature_2m", i);
                    result.feels = field(hourly, "apparent_temperature", i);
                    result.precipitation = field(hourly, "precipitation", i);
                    result.wind = field(hourly, "wind_speed_10m", i);
                    result.code = codeAt(hourly, i);
                    result.daylight = field(hourly, "is_day", i) != 0;
                    result.cached = nowMillis - record.optLong("savedAt") > DAY_MS;
                    hasCurrent = true;
                    wet = wetAt(hourly, i);
                    break;
                }
            }
        }
        if (hasCurrent && wet == 0) {
            for (int i = 0; i < times.length(); i++) {
                long time = times.optLong(i);
                long start = time - HOUR;
                // Open-Meteo totals describe the preceding hour.
                if (time <= now || start >= now + 6 * HOUR) continue;
                int next = wetAt(hourly, i);
                if (next != 0) {
                    result.imminent = next;
                    result.start = Math.max(start, now);
                    break;
                }
            }
        }
        return result;
    }

    private static boolean sameDate(long a, long b, ZoneId zone) {
        return Instant.ofEpochSecond(a).atZone(zone).toLocalDate().equals(Instant.ofEpochSecond(b).atZone(zone).toLocalDate());
    }

    private static double field(JSONObject series, String name, int i) {
        JSONArray values = series.optJSONArray(name);
        return values == null ? Double.NaN : values.optDouble(i);
    }

    private static int wetAt(JSONObject hourly, int i) {
        return wet(codeAt(hourly, i), field(hourly, "precipitation", i),
                field(hourly, "rain", i), field(hourly, "showers", i), field(hourly, "snowfall", i));
    }

    private static int codeAt(JSONObject hourly, int i) {
        double code = field(hourly, "weather_code", i);
        return Double.isFinite(code) ? (int) code : -1;
    }

    private static int wet(int code, double total, double rain, double showers, double snow) {
        boolean snowy = snow > 0 || code == 71 || code == 73 || code == 75 || code == 77 || code == 85 || code == 86;
        boolean rainy = rain > 0 || showers > 0 || (!snowy && total > 0) || code == 51 || code == 53 || code == 55
                || code == 56 || code == 57 || code == 61 || code == 63 || code == 65 || code == 66 || code == 67
                || code == 80 || code == 81 || code == 82;
        return (snowy ? SNOW : 0) | (rainy ? RAIN : 0);
    }
}
