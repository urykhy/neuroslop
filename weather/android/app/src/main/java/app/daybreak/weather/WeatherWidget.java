package app.daybreak.weather;

import android.app.PendingIntent;
import android.app.AlarmManager;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.PowerManager;
import android.os.SystemClock;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.format.DateFormat;
import android.text.style.ForegroundColorSpan;
import android.text.style.RelativeSizeSpan;
import android.text.style.StyleSpan;
import android.view.View;
import android.widget.RemoteViews;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.text.NumberFormat;
import java.text.SimpleDateFormat;
import java.time.Instant;
import java.time.ZoneId;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

public final class WeatherWidget extends AppWidgetProvider {
    static final String OPEN_FORECAST = "app.daybreak.weather.SHOW_WIDGET_FORECAST";
    private static final String UPDATE_WHILE_AWAKE = "app.daybreak.weather.UPDATE_WIDGET_WHILE_AWAKE";
    private static final int LEGACY_PERIODIC_JOB = 801;
    private static final int REFRESH_JOB = 802;
    private static JSONObject catalog;

    @Override public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        String action = intent.getAction();
        if (AlarmManager.ACTION_NEXT_ALARM_CLOCK_CHANGED.equals(action) || Intent.ACTION_TIMEZONE_CHANGED.equals(action)
                || Intent.ACTION_TIME_CHANGED.equals(action)) {
            for (int id : ids(context)) render(context, id);
        } else if (UPDATE_WHILE_AWAKE.equals(action)) {
            requestRefresh(context);
        } else if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(action) || Intent.ACTION_BOOT_COMPLETED.equals(action)) {
            int[] widgets = ids(context);
            if (widgets.length > 0) onUpdate(context, AppWidgetManager.getInstance(context), widgets);
        }
    }

    @Override public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        for (int id : ids) render(context, id);
        ensureAwakeUpdates(context);
        requestRefresh(context);
    }

    @Override public void onDeleted(Context context, int[] ids) {
        SharedPreferences.Editor editor = prefs(context).edit();
        for (int id : ids) editor.remove("config:" + id).remove("forecast:" + id).remove("labels:" + id);
        editor.apply();
    }

    @Override public void onDisabled(Context context) {
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        scheduler.cancel(LEGACY_PERIODIC_JOB);
        scheduler.cancel(REFRESH_JOB);
        PendingIntent tick = tickIntent(context, PendingIntent.FLAG_NO_CREATE);
        if (tick != null) {
            context.getSystemService(AlarmManager.class).cancel(tick);
            tick.cancel();
        }
    }

    static int[] ids(Context context) {
        return AppWidgetManager.getInstance(context).getAppWidgetIds(new ComponentName(context, WeatherWidget.class));
    }

    static boolean owns(Context context, int id) {
        for (int widget : ids(context)) if (widget == id) return true;
        return false;
    }

    private static PendingIntent tickIntent(Context context, int flags) {
        Intent tick = new Intent(context, WeatherWidget.class).setAction(UPDATE_WHILE_AWAKE);
        return PendingIntent.getBroadcast(context, 0, tick, flags | PendingIntent.FLAG_IMMUTABLE);
    }

    private static void ensureAwakeUpdates(Context context) {
        context.getSystemService(JobScheduler.class).cancel(LEGACY_PERIODIC_JOB);
        if (tickIntent(context, PendingIntent.FLAG_NO_CREATE) == null) {
            // Inexact and non-wakeup: defer delivery if the device is asleep.
            context.getSystemService(AlarmManager.class).setInexactRepeating(AlarmManager.ELAPSED_REALTIME,
                    SystemClock.elapsedRealtime() + AlarmManager.INTERVAL_HOUR, AlarmManager.INTERVAL_HOUR,
                    tickIntent(context, PendingIntent.FLAG_UPDATE_CURRENT));
        }
    }

    static boolean interactive(Context context) {
        return context.getSystemService(PowerManager.class).isInteractive();
    }

    static void requestRefresh(Context context) {
        if (!interactive(context) || ids(context).length == 0) return;
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        if (scheduler.getPendingJob(REFRESH_JOB) == null) {
            ComponentName job = new ComponentName(context, WidgetWeatherJob.class);
            scheduler.schedule(new JobInfo.Builder(REFRESH_JOB, job).setMinimumLatency(0).build());
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("daybreak-widgets", Context.MODE_PRIVATE);
    }

    private static JSONObject read(Context context, String key) {
        try { return new JSONObject(prefs(context).getString(key, "{}")); }
        catch (JSONException ignored) { return new JSONObject(); }
    }

    static JSONObject config(Context context, int id) { return read(context, "config:" + id); }
    static JSONObject forecast(Context context, int id) { return read(context, "forecast:" + id); }

    static synchronized boolean claimRefresh(Context context, String location, long now) {
        SharedPreferences store = context.getSharedPreferences("daybreak-widget-refresh", Context.MODE_PRIVATE);
        long last = store.getLong(location, 0);
        if (last > 0 && last <= now && now - last < WidgetForecast.DAY_MS) return false;
        SharedPreferences.Editor editor = store.edit();
        for (String key : store.getAll().keySet()) {
            long attempted = store.getLong(key, 0);
            if (attempted > now || now - attempted >= WidgetForecast.DAY_MS) editor.remove(key);
        }
        editor.putLong(location, now).apply();
        return true;
    }

    static synchronized boolean configure(Context context, int id, String json) {
        if (!owns(context, id) || json == null || json.length() > 200000) return false;
        try {
            JSONObject message = new JSONObject(json);
            JSONObject place = message.getJSONObject("place");
            double lat = place.getDouble("lat");
            double lon = place.getDouble("lon");
            String name = place.getString("name").trim();
            if (!Double.isFinite(lat) || Math.abs(lat) > 90 || !Double.isFinite(lon) || Math.abs(lon) > 180
                    || name.isEmpty() || name.length() > 120) return false;
            JSONObject clean = new JSONObject().put("name", name).put("lat", lat).put("lon", lon)
                    .put("id", place.optString("id")).put("detail", place.optString("detail"));
            String shade = message.optString("shade");
            if (!"clear".equals(shade) && !"light".equals(shade)) shade = "medium";
            String ink = "black".equals(message.optString("ink")) ? "black" : "white";
            boolean showAlarm = message.optBoolean("showAlarm", true);
            String style = "scenic".equals(message.optString("style")) ? "scenic" : "classic";
            String scenicShade = message.optString("scenicShade");
            if (!"clear".equals(scenicShade) && !"landmark".equals(scenicShade)) scenicShade = "art";
            String scenicInk = "black".equals(message.optString("scenicInk")) ? "black" : "white";
            JSONObject previous = config(context, id).optJSONObject("place");
            boolean changed = !locationKey(clean).equals(locationKey(previous));
            JSONObject record = message.optJSONObject("record");
            SharedPreferences.Editor editor = prefs(context).edit()
                    .putString("config:" + id, new JSONObject().put("place", clean).put("shade", shade)
                            .put("ink", ink).put("showAlarm", showAlarm).put("style", style)
                            .put("scenicShade", scenicShade).put("scenicInk", scenicInk).toString());
            if (changed) editor.remove("forecast:" + id).remove("labels:" + id);
            JSONObject labels = message.optJSONObject("labels");
            if (labels != null) editor.putString("labels:" + id, nameTranslations(changed ? new JSONObject() : read(context, "labels:" + id), labels).toString());
            if (WidgetForecast.valid(record) && (changed || record.optLong("savedAt") > forecast(context, id).optLong("savedAt"))) {
                editor.putString("forecast:" + id, record.toString());
            }
            editor.apply();
            render(context, id);
            ensureAwakeUpdates(context);
            requestRefresh(context);
            return true;
        } catch (JSONException ignored) {
            return false;
        }
    }

    static synchronized void updateForecast(Context context, int id, String key, JSONObject record) {
        JSONObject place = config(context, id).optJSONObject("place");
        if (place != null && locationKey(place).equals(key) && record.optLong("savedAt") > forecast(context, id).optLong("savedAt")) {
            prefs(context).edit().putString("forecast:" + id, record.toString()).apply();
        }
    }

    static String locationKey(JSONObject place) {
        return place == null ? "" : place.optDouble("lat") + ":" + place.optDouble("lon");
    }

    private static JSONObject nameTranslations(JSONObject current, JSONObject localized) throws JSONException {
        for (String code : new String[]{ "en", "ru" }) {
            JSONObject label = localized.optJSONObject(code);
            String name = label == null ? "" : label.optString("name").trim();
            if (!name.isEmpty() && name.length() <= 120) current.put(code, name);
        }
        return current;
    }

    static synchronized void userPreferences(Context context, String language, String units, String translations) {
        String lang = "ru".equals(language) ? "ru" : "en";
        String measure = "imperial".equals(units) ? "imperial" : "metric";
        SharedPreferences prefs = prefs(context);
        boolean changed = !lang.equals(prefs.getString("language", "en")) || !measure.equals(prefs.getString("units", "metric"));
        if (changed) prefs.edit().putString("language", lang).putString("units", measure).apply();
        JSONObject localized = new JSONObject();
        try {
            if (translations != null && translations.length() <= 200000) localized = new JSONObject(translations);
        } catch (JSONException ignored) { /* The widget can still use the name it stored. */ }
        for (int id : ids(context)) {
            JSONObject place = config(context, id).optJSONObject("place");
            JSONObject placeLabels = place == null ? null : localized.optJSONObject(place.optString("id"));
            boolean newLabel = false;
            if (placeLabels != null) {
                try {
                    JSONObject current = read(context, "labels:" + id);
                    String previous = current.optString(lang);
                    String before = current.toString();
                    String after = nameTranslations(current, placeLabels).toString();
                    if (!before.equals(after)) prefs.edit().putString("labels:" + id, after).apply();
                    newLabel = !previous.equals(current.optString(lang));
                } catch (JSONException ignored) { /* Keep the last known labels. */ }
            }
            if (changed || newLabel) render(context, id);
        }
    }

    static void render(Context context, int id) {
        JSONObject config = config(context, id);
        JSONObject place = config.optJSONObject("place");
        long now = System.currentTimeMillis();
        WidgetForecast.Reading reading = WidgetForecast.reading(forecast(context, id), now);
        boolean ru = "ru".equals(prefs(context).getString("language", "en"));
        boolean imperial = "imperial".equals(prefs(context).getString("units", "metric"));
        boolean scenic = "scenic".equals(config.optString("style"));
        String scenicShade = config.optString("scenicShade");
        boolean artwork = scenic && !"clear".equals(scenicShade);
        boolean black = "black".equals(config.optString(scenic ? "scenicInk" : "ink"));
        RemoteViews view = new RemoteViews(context.getPackageName(), scenic ? R.layout.weather_widget_scenic : R.layout.weather_widget);
        int background;
        switch (config.optString("shade")) {
            case "clear": background = android.R.color.transparent; break;
            case "light": background = R.drawable.widget_light; break;
            default: background = R.drawable.widget_medium;
        }
        if (!scenic) view.setInt(R.id.widget_root, "setBackgroundResource", background);
        else view.setInt(R.id.widget_root, "setBackgroundResource", artwork ? R.drawable.widget_scenic : android.R.color.transparent);
        int ink = black ? Color.BLACK : Color.WHITE;
        for (int item : new int[]{ R.id.widget_date, R.id.widget_clock, R.id.widget_meridiem, R.id.widget_place,
                R.id.widget_temperature, R.id.widget_precip, R.id.widget_wind, R.id.widget_notice, R.id.widget_alarm_time }) {
            view.setTextColor(item, ink);
        }
        for (int item : new int[]{ R.id.widget_settings, R.id.widget_icon, R.id.widget_precip_icon, R.id.widget_wind_icon, R.id.widget_alarm_icon }) {
            view.setInt(item, "setColorFilter", ink);
        }
        view.setString(R.id.widget_clock, "setTimeZone", reading.zone);
        view.setString(R.id.widget_date, "setTimeZone", reading.zone);
        view.setString(R.id.widget_meridiem, "setTimeZone", reading.zone);
        view.setViewVisibility(R.id.widget_meridiem, DateFormat.is24HourFormat(context) ? View.GONE : View.VISIBLE);
        if (place == null) {
            view.setViewVisibility(R.id.widget_place, View.GONE);
        } else {
            String name = place.optString("id").startsWith("geo:") ? (ru ? "Моё местоположение" : "My location")
                    : read(context, "labels:" + id).optString(ru ? "ru" : "en", place.optString("name"));
            view.setTextViewText(R.id.widget_place, name);
            view.setViewVisibility(R.id.widget_place, View.VISIBLE);
        }
        boolean available = Double.isFinite(reading.temperature);
        String actual = temperature(reading.temperature, imperial, true);
        String apparent = temperature(reading.feels, imperial, false);
        boolean hasFeels = available && Double.isFinite(reading.feels);
        SpannableString temperatureLine = new SpannableString(hasFeels ? actual + " (" + apparent + ")" : actual);
        temperatureLine.setSpan(new StyleSpan(Typeface.BOLD), 0, actual.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        if (scenic && available) {
            if (artwork && !black) tintTemperature(temperatureLine, actual, 0);
            if (hasFeels) {
                temperatureLine.setSpan(new RelativeSizeSpan(.68f), actual.length(), temperatureLine.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                if (artwork && !black) tintTemperature(temperatureLine, apparent, actual.length() + 2);
            }
        }
        view.setTextViewText(R.id.widget_temperature, temperatureLine);
        view.setContentDescription(R.id.widget_temperature, hasFeels ? actual + (ru ? ", ощущается как " : ", feels like ") + apparent : actual);
        JSONObject condition = condition(context, reading.code);
        String label = place == null ? (ru ? "Выберите место" : "Choose a place")
                : available ? (ru ? "Нет данных" : "Unavailable") : (ru ? "Нет прогноза" : "No forecast yet");
        if (available && condition != null) label = condition.optString(ru ? "ru" : "en", label);
        String kind = condition == null ? "cloud" : condition.optString(reading.daylight ? "day" : "night");
        if (scenic) {
            if (artwork) {
                int art = available && condition != null ? context.getResources().getIdentifier(
                        "widget_art_" + reading.code + (reading.daylight ? "_day" : "_night"), "drawable", context.getPackageName()) : 0;
                view.setImageViewResource(R.id.widget_art, art == 0 ? R.drawable.widget_art_default : art);
            }
            view.setViewVisibility(R.id.widget_art, artwork ? View.VISIBLE : View.GONE);
            view.setViewVisibility(R.id.widget_art_light, artwork && black ? View.VISIBLE : View.GONE);
            int landmark = "landmark".equals(scenicShade) ? landmarkResource(context, place) : 0;
            if (landmark != 0) {
                view.setImageViewResource(R.id.widget_landmark, landmark);
                view.setInt(R.id.widget_landmark, "setColorFilter", black ? 0xff273b37 : 0xffe1ebe6);
            }
            view.setViewVisibility(R.id.widget_landmark, landmark == 0 ? View.GONE : View.VISIBLE);
            view.setTextViewText(R.id.widget_condition, label);
            view.setTextColor(R.id.widget_condition, artwork && !black ? 0xffe1ebe6 : ink);
            view.setInt(R.id.widget_icon, "setColorFilter", artwork && !black ? scenicSymbol(kind) : ink);
        }
        view.setImageViewResource(R.id.widget_icon, icon(kind));
        view.setViewVisibility(R.id.widget_icon, available && condition != null ? View.VISIBLE : View.GONE);
        view.setContentDescription(R.id.widget_icon, label);
        String wind = wind(reading.wind, imperial, ru);
        String rain = precipitation(reading.precipitation, imperial, ru);
        view.setTextViewText(R.id.widget_precip, rain);
        view.setTextViewText(R.id.widget_wind, wind);
        view.setContentDescription(R.id.widget_precip, (ru ? "Осадки: " : "Precipitation: ") + rain);
        view.setContentDescription(R.id.widget_wind, (ru ? "Ветер: " : "Wind: ") + wind);
        view.setViewVisibility(R.id.widget_measurements, available ? View.VISIBLE : View.GONE);
        if (reading.imminent != 0) {
            String type = reading.imminent == (WidgetForecast.RAIN | WidgetForecast.SNOW) ? (ru ? "Дождь и снег" : "Rain and snow")
                    : reading.imminent == WidgetForecast.SNOW ? (ru ? "Снег" : "Snow") : (ru ? "Дождь" : "Rain");
            java.text.DateFormat clock = DateFormat.getTimeFormat(context);
            clock.setTimeZone(TimeZone.getTimeZone(reading.zone));
            String timing = reading.start <= now / 1000 ? (ru ? " скоро" : " soon")
                    : (ru ? " около " : " around ") + clock.format(new Date(reading.start * 1000));
            view.setTextViewText(R.id.widget_notice, type + timing + (reading.cached ? (ru ? " · Из кэша" : " · From cache") : ""));
            view.setViewVisibility(R.id.widget_notice, View.VISIBLE);
        } else if (reading.cached) {
            view.setTextViewText(R.id.widget_notice, ru ? "Из кэша" : "From cache");
            view.setViewVisibility(R.id.widget_notice, View.VISIBLE);
        } else if (!available && !scenic) {
            view.setTextViewText(R.id.widget_notice, label);
            view.setViewVisibility(R.id.widget_notice, View.VISIBLE);
        } else {
            view.setViewVisibility(R.id.widget_notice, View.GONE);
        }
        Intent settings = new Intent(context, WidgetConfigurationActivity.class).setAction(AppWidgetManager.ACTION_APPWIDGET_CONFIGURE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id);
        PendingIntent configure = PendingIntent.getActivity(context, id, settings,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        view.setContentDescription(R.id.widget_settings, ru ? "Настройки виджета" : "Widget settings");
        view.setOnClickPendingIntent(R.id.widget_settings, configure);
        Intent launch = new Intent(context, MainActivity.class).setAction(OPEN_FORECAST)
                .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id);
        PendingIntent openForecast = PendingIntent.getActivity(context, id, launch,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        view.setOnClickPendingIntent(R.id.widget_weather_panel, place == null ? configure : openForecast);
        if (scenic) {
            view.setOnClickPendingIntent(R.id.widget_measurements, openForecast);
            view.setOnClickPendingIntent(R.id.widget_notice, openForecast);
        }
        bindClock(context, view, id, now, ru, config.optBoolean("showAlarm", true));
        AppWidgetManager.getInstance(context).updateAppWidget(id, view);
    }

    private static int landmarkResource(Context context, JSONObject place) {
        String id = place == null ? "" : place.optString("id");
        if (!id.matches("city:[0-9]+")) return 0;
        return context.getResources().getIdentifier("widget_landmark_" + id.substring(5), "drawable", context.getPackageName());
    }

    private static int scenicSymbol(String kind) {
        switch (kind) {
            case "clear": case "partly": return 0xfff7d999;
            case "night": return 0xffe7dffa;
            case "rain": return 0xffc8dff7;
            case "storm": return 0xffffe3b4;
            case "fog": case "snow": return 0xffe0eff5;
            default: return 0xffd8e6d9;
        }
    }

    private static void tintTemperature(SpannableString line, String value, int start) {
        if (value.startsWith("0°")) return;
        int tint = value.startsWith("-") ? 0xffc1e3ff : 0xffffcece;
        line.setSpan(new ForegroundColorSpan(tint), start, start + value.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
    }

    private static void bindClock(Context context, RemoteViews view, int id, long now, boolean ru, boolean showAlarm) {
        AlarmManager alarms = context.getSystemService(AlarmManager.class);
        AlarmManager.AlarmClockInfo next = showAlarm ? alarms.getNextAlarmClock() : null;
        boolean upcoming = next != null && next.getTriggerTime() > now;
        view.setViewVisibility(R.id.widget_alarm, upcoming ? View.VISIBLE : View.GONE);
        if (upcoming) {
            ZoneId zone = ZoneId.systemDefault();
            long display = AlarmDisplay.resolve(next.getTriggerTime(), legacyAlarm(context), zone);
            String text = alarmTime(context, display, now, zone);
            view.setTextViewText(R.id.widget_alarm_time, text);
            view.setContentDescription(R.id.widget_alarm_time, (ru ? "Следующий будильник, время телефона: " : "Next alarm, phone time: ") + text);
        }
        Intent clock = new Intent(context, ClockLaunchActivity.class);
        PendingIntent openClock = PendingIntent.getActivity(context, id, clock,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        for (int target : new int[]{ R.id.widget_clock_panel, R.id.widget_date, R.id.widget_clock, R.id.widget_meridiem,
                R.id.widget_alarm, R.id.widget_alarm_time, R.id.widget_alarm_icon }) {
            view.setOnClickPendingIntent(target, openClock);
        }
    }

    @SuppressWarnings("deprecation")
    private static String legacyAlarm(Context context) {
        try {
            return android.provider.Settings.System.getString(context.getContentResolver(),
                    android.provider.Settings.System.NEXT_ALARM_FORMATTED);
        } catch (SecurityException ignored) {
            return null; // Some Android versions restrict access to legacy settings.
        }
    }

    static JSONObject alarmStatus(Context context) {
        JSONObject status = new JSONObject();
        ZoneId zone = ZoneId.systemDefault();
        long now = System.currentTimeMillis();
        AlarmManager.AlarmClockInfo next = context.getSystemService(AlarmManager.class).getNextAlarmClock();
        try {
            status.put("zone", zone.getId());
            status.put("is24Hour", DateFormat.is24HourFormat(context));
            String legacy = legacyAlarm(context);
            status.put("legacyTime", legacy);
            Instant reference = Instant.ofEpochMilli(next != null && next.getTriggerTime() > now ? next.getTriggerTime() : now);
            status.put("offset", zone.getRules().getOffset(reference).getId());
            status.put("dst", zone.getRules().isDaylightSavings(reference));
            if (next != null && next.getTriggerTime() > now) {
                long display = AlarmDisplay.resolve(next.getTriggerTime(), legacy, zone);
                status.put("managerTime", alarmTime(context, next.getTriggerTime(), now, zone));
                status.put("time", alarmTime(context, display, now, zone));
                status.put("triggerAt", display);
                PendingIntent showIntent = next.getShowIntent();
                String owner = showIntent == null ? null : showIntent.getCreatorPackage();
                if (owner != null) {
                    status.put("sourcePackage", owner);
                    String label = owner;
                    try {
                        PackageManager manager = context.getPackageManager();
                        label = manager.getApplicationLabel(manager.getApplicationInfo(owner, 0)).toString();
                    } catch (PackageManager.NameNotFoundException ignored) { /* Keep the reported package ID. */ }
                    status.put("source", label);
                }
            }
        } catch (JSONException ignored) { /* The configuration can omit unavailable diagnostics. */ }
        return status;
    }

    private static String alarmTime(Context context, long trigger, long now, ZoneId zone) {
        Date alarm = new Date(trigger);
        TimeZone alarmZone = TimeZone.getTimeZone(zone.getId());
        java.text.DateFormat alarmClock = DateFormat.getTimeFormat(context);
        alarmClock.setTimeZone(alarmZone);
        String text = alarmClock.format(alarm);
        if (!alarm.toInstant().atZone(zone).toLocalDate().equals(Instant.ofEpochMilli(now).atZone(zone).toLocalDate())) {
            SimpleDateFormat weekday = new SimpleDateFormat("EEE", Locale.getDefault());
            weekday.setTimeZone(alarmZone);
            text += " " + weekday.format(alarm);
        }
        return text;
    }

    private static synchronized JSONObject condition(Context context, int code) {
        if (catalog == null) {
            try (BufferedReader input = new BufferedReader(new InputStreamReader(context.getAssets().open("widget-conditions.json"), StandardCharsets.UTF_8))) {
                catalog = new JSONObject(input.readLine());
            } catch (IOException | JSONException ignored) {
                catalog = new JSONObject();
            }
        }
        return catalog.optJSONObject(Integer.toString(code));
    }

    private static int icon(String kind) {
        switch (kind) {
            case "clear": return R.drawable.widget_sun;
            case "partly": return R.drawable.widget_partly;
            case "night": return R.drawable.widget_moon;
            case "fog": return R.drawable.widget_fog;
            case "rain": return R.drawable.widget_rain;
            case "snow": return R.drawable.widget_snow;
            case "storm": return R.drawable.widget_storm;
            default: return R.drawable.widget_cloud;
        }
    }

    private static String wind(double value, boolean imperial, boolean ru) {
        if (!Double.isFinite(value)) return "—";
        return Math.round(imperial ? value * 2.23694 : value) + (imperial ? (ru ? " ми/ч" : " mph") : (ru ? " м/с" : " m/s"));
    }

    private static String temperature(double value, boolean imperial, boolean suffix) {
        if (!Double.isFinite(value)) return "—";
        return Math.round(imperial ? value * 1.8 + 32 : value) + "°" + (suffix ? (imperial ? "F" : "C") : "");
    }

    private static String precipitation(double value, boolean imperial, boolean ru) {
        if (!Double.isFinite(value)) return "—";
        NumberFormat format = NumberFormat.getNumberInstance(ru ? Locale.forLanguageTag("ru-RU") : Locale.ENGLISH);
        format.setMaximumFractionDigits(imperial ? 2 : 1);
        return format.format(imperial ? value / 25.4 : value) + (imperial ? (ru ? " дюйм." : " in") : (ru ? " мм" : " mm"));
    }
}
