package lan.receipts.ledger;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import androidx.core.content.FileProvider;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private static final int CAPTURE = 61;
    private final ExecutorService requests = Executors.newFixedThreadPool(3);
    private WebView web;
    private Outbox outbox;
    private String captureId;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        outbox = new Outbox(this);
        captureId = saved == null ? null : saved.getString("capture");
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView()).setAppearanceLightStatusBars(true);
        WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView()).setAppearanceLightNavigationBars(true);
        android.widget.FrameLayout layout = new android.widget.FrameLayout(this);
        layout.setBackgroundColor(Color.rgb(246, 245, 240));
        setContentView(layout);
        ViewCompat.setOnApplyWindowInsetsListener(layout, (view, insets) -> {
            androidx.core.graphics.Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        web = new WebView(this);
        layout.addView(web, new android.widget.FrameLayout.LayoutParams(-1, -1));
        web.setBackgroundColor(Color.rgb(246, 245, 240));
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (!"https".equals(url.getScheme()) || !HOST.equals(url.getHost())) return empty(403, "Forbidden");
                String path = url.getPath();
                if (path == null) return empty(404, "Not Found");
                if (path.matches("/server-photo/" + Outbox.ID)) return photo(path.substring("/server-photo/".length()));
                if (!path.equals("/index.html") && !path.matches("/assets/[a-zA-Z0-9_.-]+\\.(js|css)")) return empty(404, "Not Found");
                String type = path.endsWith(".js") ? "text/javascript" : path.endsWith(".css") ? "text/css" : "text/html";
                try { return new WebResourceResponse(type, "UTF-8", getAssets().open(path.substring(1))); }
                catch (Exception ignored) { return empty(404, "Not Found"); }
            }
        });
        web.addJavascriptInterface(new Bridge(), "LedgerNative");
        web.loadUrl("https://" + HOST + "/index.html");
    }

    private WebResourceResponse photo(String id) {
        HttpURLConnection conn = null;
        try {
            conn = Outbox.connect(outbox.server(), "/api/photo?id=" + id);
            String type = conn.getContentType();
            if (conn.getResponseCode() != 200 || !("image/jpeg".equals(type) || "image/png".equals(type))) {
                conn.disconnect(); return empty(404, "Not Found");
            }
            HttpURLConnection request = conn;
            return new WebResourceResponse(type, null, new FilterInputStream(conn.getInputStream()) {
                @Override public void close() throws java.io.IOException { try { super.close(); } finally { request.disconnect(); } }
            });
        } catch (Exception ignored) {
            if (conn != null) conn.disconnect();
            return empty(503, "Unavailable");
        }
    }

    private WebResourceResponse empty(int status, String reason) {
        return new WebResourceResponse("text/plain", "UTF-8", status, reason, java.util.Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    @Override protected void onResume() { super.onResume(); if (outbox != null) outbox.kick(); notifyQueue(); }
    @Override protected void onSaveInstanceState(Bundle state) { super.onSaveInstanceState(state); state.putString("capture", captureId); }
    @Override protected void onDestroy() { requests.shutdownNow(); if (web != null) web.destroy(); super.onDestroy(); }
    @Override public void onBackPressed() {
        web.evaluateJavascript("!!window.ledgerBack?.()", handled -> {
            if (!"true".equals(handled)) super.onBackPressed();
        });
    }

    private void notifyQueue() { if (web != null) web.evaluateJavascript("window.dispatchEvent(new Event('ledgerQueue'))", null); }

    private void cameraError(String message) {
        String text = message == null ? "Could not save the photo" : message;
        web.evaluateJavascript("window.ledgerCameraError ? (window.ledgerCameraError(" + JSONObject.quote(text) + "), true) : false", handled -> {
            if (!"true".equals(handled) && !isDestroyed()) Toast.makeText(this, R.string.camera_error, Toast.LENGTH_LONG).show();
        });
    }

    private void launchCamera() {
        if (captureId != null) return;
        captureId = UUID.randomUUID().toString();
        try {
            Uri uri = FileProvider.getUriForFile(this, getPackageName() + ".camera", outbox.captureFile(captureId));
            Intent camera = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            camera.putExtra(MediaStore.EXTRA_OUTPUT, uri);
            camera.setClipData(ClipData.newRawUri("receipt", uri));
            camera.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivityForResult(camera, CAPTURE);
        } catch (Exception ignored) { captureId = null; cameraError("Camera unavailable"); }
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != CAPTURE || captureId == null) return;
        String id = captureId;
        captureId = null;
        if (resultCode == RESULT_OK) {
            try { outbox.enqueue(id); }
            catch (Exception error) { cameraError(error.getMessage()); outbox.captureFile(id).delete(); }
        } else outbox.captureFile(id).delete();
        notifyQueue();
    }

    private final class Bridge {
        @JavascriptInterface public String server() { return outbox.server(); }
        @JavascriptInterface public String configure(String url) { return outbox.configure(url); }
        @JavascriptInterface public String queue() { return outbox.list(); }
        @JavascriptInterface public String discard(String id) { return outbox.discard(id); }
        @JavascriptInterface public void retry(String id) { outbox.retry(id); }
        @JavascriptInterface public void capture() { runOnUiThread(MainActivity.this::launchCamera); }

        @JavascriptInterface public void request(String id, String path, String payload) {
            if (!id.matches(Outbox.ID)) return;
            boolean write = path.matches("/api/change\\?id=" + Outbox.ID) || path.equals("/api/budget")
                || path.equals("/api/merge_products");
            boolean read = path.equals("/api/snapshot") || path.matches("/api/receipt\\?id=" + Outbox.ID)
                || path.matches("/api/search\\?q=[A-Za-z0-9%_.!~*'()\\-]{0,3000}");
            if ((!write && !read) || (write && payload.isEmpty()) || (!write && !payload.isEmpty()) || payload.length() > 1000000) {
                reply(id, 400, "Invalid request"); return;
            }
            String base = outbox.server();
            requests.execute(() -> {
                HttpURLConnection conn = null;
                try {
                    conn = Outbox.connect(base, path);
                    if (write) {
                        conn.setRequestMethod("POST");
                        conn.setDoOutput(true);
                        conn.setRequestProperty("Content-Type", "application/json");
                        try (OutputStream out = conn.getOutputStream()) { out.write(payload.getBytes(StandardCharsets.UTF_8)); }
                    }
                    int status = conn.getResponseCode();
                    try (InputStream input = status >= 400 ? conn.getErrorStream() : conn.getInputStream()) {
                        reply(id, status, input == null ? "" : Outbox.readText(input, 32 * 1024 * 1024));
                    }
                } catch (Exception ignored) { reply(id, 0, ""); }
                finally { if (conn != null) conn.disconnect(); }
            });
        }

        private void reply(String id, int status, String body) {
            runOnUiThread(() -> {
                if (!isDestroyed()) web.evaluateJavascript("window.ledgerReply(" + JSONObject.quote(id) + "," + status + "," + JSONObject.quote(body) + ")", null);
            });
        }
    }
}
