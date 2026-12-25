package app.daytube;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewCompat;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;

public final class SessionActivity extends Activity {
    static final String YOUTUBE = "https://www.youtube.com/";
    private static final Set<String> HOSTS = new HashSet<>(Arrays.asList("www.youtube.com", "m.youtube.com", "accounts.google.com"));
    private WebView browser, toolbar;

    @SuppressLint("SetJavaScriptEnabled")
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        ViewCompat.setOnApplyWindowInsetsListener(page, (view, insets) -> {
            var safe = insets.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.ime());
            view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            return insets;
        });
        toolbar = newWebView();
        toolbar.setBackgroundColor(0xfff6f7f3);
        WebViewAssetLoader assets = new WebViewAssetLoader.Builder().addPathHandler("/assets/",
                new WebViewAssetLoader.AssetsPathHandler(this)).build();
        toolbar.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return assets.shouldInterceptRequest(request.getUrl());
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
        });
        WebViewCompat.addWebMessageListener(toolbar, "DaytubeSession", Collections.singleton(MainActivity.ORIGIN),
                (view, message, source, mainFrame, reply) -> {
            if (!mainFrame || !MainActivity.isLocalOrigin(source)) return;
            String command = message.getData();
            if ("close".equals(command)) finish();
            else if ("use".equals(command)) {
                CookieManager jar = CookieManager.getInstance();
                String header = jar.getCookie(YOUTUBE);
                if (header == null || !YouTubeCookies.SESSION.matcher(header).find()) {
                    reply.postMessage("No signed-in YouTube session was found. Google may block sign-in in this WebView.");
                    return;
                }
                jar.flush();
                ImportedSession.replace(getSharedPreferences("settings", MODE_PRIVATE), null, true);
                finish();
            }
        });
        int toolbarHeight = Math.round(146 * getResources().getDisplayMetrics().density);
        page.addView(toolbar, new LinearLayout.LayoutParams(-1, toolbarHeight));
        page.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            int height = Math.min(toolbarHeight, Math.max(1, (b - t - page.getPaddingTop() - page.getPaddingBottom()) / 2));
            if (toolbar.getLayoutParams().height != height) toolbar.setLayoutParams(new LinearLayout.LayoutParams(-1, height));
        });
        browser = newWebView();
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                var url = request.getUrl();
                return request.isForMainFrame() && !("https".equals(url.getScheme())
                        && HOSTS.contains(url.getHost() == null ? "" : url.getHost())
                        && url.getHost().equals(url.getEncodedAuthority()));
            }
        });
        page.addView(browser, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(page);
        toolbar.loadUrl(MainActivity.ORIGIN + "/assets/session.html");
        browser.loadUrl(YOUTUBE);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private WebView newWebView() {
        WebView view = new WebView(this);
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setDomStorageEnabled(true);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setAllowContentAccess(false);
        return view;
    }

    @Override protected void onDestroy() {
        if (browser != null) {
            ((LinearLayout) browser.getParent()).removeView(browser);
            browser.destroy();
        }
        if (toolbar != null) {
            ((LinearLayout) toolbar.getParent()).removeView(toolbar);
            toolbar.destroy();
        }
        super.onDestroy();
    }
}
