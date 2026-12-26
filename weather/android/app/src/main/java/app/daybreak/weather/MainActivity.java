package app.daybreak.weather;

import android.Manifest;
import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.GeolocationPermissions;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.HashMap;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONException;

public class MainActivity extends Activity {
    private static final String HOST = "daybreak.local";
    private static final String ORIGIN = "https://" + HOST;
    private static final String RU_CALENDAR = "https://www.calend.ru/work/";
    private static final String BY_CALENDAR = RU_CALENDAR + "belorus/";
    private static final int ASK_LOCATION = 1;
    private WebView web;
    private int widgetId = AppWidgetManager.INVALID_APPWIDGET_ID;
    private int forecastWidgetId = AppWidgetManager.INVALID_APPWIDGET_ID;
    private String locationOrigin;
    private GeolocationPermissions.Callback locationCallback;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (this instanceof WidgetConfigurationActivity) {
            widgetId = getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
            setResult(RESULT_CANCELED, new Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId));
            if (!WeatherWidget.owns(this, widgetId)) { finish(); return; }
        } else if (WeatherWidget.OPEN_FORECAST.equals(getIntent().getAction())) {
            int requested = getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
            if (WeatherWidget.owns(this, requested)) forecastWidgetId = requested;
        }
        int canvas = Color.rgb(246, 247, 243);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(canvas);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
        } else {
            getWindow().setStatusBarColor(canvas);
            getWindow().setNavigationBarColor(canvas);
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        }

        web = new WebView(this);
        web.setBackgroundColor(canvas);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setGeolocationEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        // The WebView only displays the bundled origin, with frames disabled by CSP.
        web.addJavascriptInterface(new WidgetBridge(), "DaybreakAndroid");
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (local(url)) return false;
                if (request.isForMainFrame() && request.hasGesture() && attributionLink(url.toString())) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, url));
                    } catch (ActivityNotFoundException ignored) { /* No browser installed. */ }
                }
                return true;
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (!local(url)) return null;
                String path = url.getPath();
                if (path == null || path.equals("/")) path = "/index.html";
                if (path.equals("/calendar/RU") || path.equals("/calendar/BY")) {
                    return calendarResponse(path.equals("/calendar/RU") ? RU_CALENDAR : BY_CALENDAR);
                }
                if (path.equals("/index.html") || path.matches("/assets/[a-zA-Z0-9._-]+\\.(js|css)")) {
                    String mime = path.endsWith(".js") ? "text/javascript" : path.endsWith(".css") ? "text/css" : "text/html";
                    try {
                        Map<String, String> headers = new HashMap<>();
                        headers.put("Cache-Control", "no-store");
                        headers.put("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                                + "connect-src 'self' https://api.open-meteo.com https://geocoding-api.open-meteo.com; "
                                + "base-uri 'none'; frame-ancestors 'none'");
                        return new WebResourceResponse(mime, "UTF-8", 200, "OK", headers, getAssets().open(path.substring(1)));
                    } catch (IOException ignored) { /* Handle missing local assets below. */ }
                }
                return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", null,
                        new ByteArrayInputStream(new byte[0]));
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
                if (!ORIGIN.equals(origin) && !(ORIGIN + "/").equals(origin)) {
                    callback.invoke(origin, false, false);
                } else if (checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
                    callback.invoke(origin, true, false);
                } else if (locationCallback == null) {
                    locationOrigin = origin;
                    locationCallback = callback;
                    requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION}, ASK_LOCATION);
                } else {
                    callback.invoke(origin, false, false);
                }
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 30) {
            int lightBars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) controller.setSystemBarsAppearance(lightBars, lightBars);
        }
        web.loadUrl(ORIGIN + "/index.html");
    }

    // shouldInterceptRequest runs off the UI thread. Only serve bounded, inert text.
    private static WebResourceResponse calendarResponse(String source) {
        HttpURLConnection connection = null;
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        try {
            connection = (HttpURLConnection) new URL(source).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(5000);
            connection.setReadTimeout(8000);
            if (connection.getResponseCode() != 200) throw new IOException("Calendar unavailable");
            try (InputStream input = connection.getInputStream()) {
                ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                byte[] buffer = new byte[8192];
                int count;
                while ((count = input.read(buffer)) != -1) {
                    if (bytes.size() + count > 512 * 1024) throw new IOException("Oversized calendar");
                    bytes.write(buffer, 0, count);
                }
                return new WebResourceResponse("text/plain", "UTF-8", 200, "OK", headers,
                        new ByteArrayInputStream(bytes.toByteArray()));
            }
        } catch (IOException ignored) {
            return new WebResourceResponse("text/plain", "UTF-8", 502, "Calendar unavailable", headers,
                    new ByteArrayInputStream(new byte[0]));
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private static boolean local(Uri url) {
        return "https".equals(url.getScheme()) && HOST.equals(url.getEncodedAuthority());
    }

    private static boolean attributionLink(String url) {
        return RU_CALENDAR.equals(url) || BY_CALENDAR.equals(url)
                || "https://open-meteo.com/".equals(url) || "https://www.geonames.org/".equals(url)
                || "https://creativecommons.org/licenses/by/4.0/".equals(url);
    }

    private final class WidgetBridge {
        @JavascriptInterface public String widgetConfiguration() {
            if (widgetId == AppWidgetManager.INVALID_APPWIDGET_ID) return "";
            try {
                return WeatherWidget.config(getApplicationContext(), widgetId).put("id", widgetId)
                        .put("record", WeatherWidget.forecast(getApplicationContext(), widgetId)).toString();
            }
            catch (JSONException ignored) { return ""; }
        }

        @JavascriptInterface public boolean saveWidget(String data) {
            if (!WeatherWidget.configure(getApplicationContext(), widgetId, data)) return false;
            runOnUiThread(() -> {
                setResult(RESULT_OK, new Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId));
                finish();
            });
            return true;
        }

        @JavascriptInterface public String widgetForecast() {
            if (forecastWidgetId == AppWidgetManager.INVALID_APPWIDGET_ID) return "";
            try {
                return WeatherWidget.config(getApplicationContext(), forecastWidgetId)
                        .put("record", WeatherWidget.forecast(getApplicationContext(), forecastWidgetId)).toString();
            } catch (JSONException ignored) { return ""; }
        }

        @JavascriptInterface public void cancelWidget() {
            if (widgetId != AppWidgetManager.INVALID_APPWIDGET_ID) runOnUiThread(MainActivity.this::finish);
        }

        @JavascriptInterface public String widgetPlaces() {
            JSONArray places = new JSONArray();
            for (int id : WeatherWidget.ids(getApplicationContext())) {
                JSONObject place = WeatherWidget.config(getApplicationContext(), id).optJSONObject("place");
                if (place != null) places.put(place);
            }
            return places.toString();
        }

        @JavascriptInterface public String widgetAlarm() {
            return widgetId == AppWidgetManager.INVALID_APPWIDGET_ID ? "" : WeatherWidget.alarmStatus(getApplicationContext()).toString();
        }

        @JavascriptInterface public void widgetPreferences(String language, String units, String translations) {
            WeatherWidget.userPreferences(getApplicationContext(), language, units, translations);
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == ASK_LOCATION && locationCallback != null) {
            locationCallback.invoke(locationOrigin, results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED, false);
            locationCallback = null;
            locationOrigin = null;
        }
    }

    @Override protected void onResume() {
        super.onResume();
        if (web == null) return;
        web.onResume();
        web.evaluateJavascript("window.dispatchEvent(new Event('daybreak-resume'))", null);
    }

    @Override protected void onPause() {
        if (web != null) {
            web.evaluateJavascript("window.dispatchEvent(new Event('daybreak-pause'))", null);
            web.onPause();
        }
        super.onPause();
    }

    @Override public void onBackPressed() {
        if (web == null) { super.onBackPressed(); return; }
        web.evaluateJavascript("!window.dispatchEvent(new Event('daybreak-back', {cancelable: true}))", handled -> {
            if (!"true".equals(handled)) super.onBackPressed();
        });
    }
}
