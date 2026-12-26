package org.localvideolib.companion;

import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.webkit.WebMessageCompat;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import java.util.Collections;
import java.util.Objects;
import java.util.function.Consumer;

public final class LibraryActivity extends ComponentActivity {
    static final String EXTRA_VIDEO_ID = "org.localvideolib.companion.VIDEO_ID";
    static final String EXTRA_ORIGIN = "org.localvideolib.companion.ORIGIN";
    private String origin;
    private final Consumer<String> saves = server -> {
        if (server.equals(origin)) refreshCatalog();
    };
    private LinearLayout root;
    private WebView web;
    private boolean resumed;
    private boolean editing;
    private boolean launching;
    private boolean catalogReady;
    private String pendingVideo;
    private final ActivityResultLauncher<Intent> playVideo = registerForActivityResult(
            new ActivityResultContracts.StartActivityForResult(), result -> {
                if (result.getResultCode() == RESULT_OK) queueVideo(result.getData());
            });
    private static final String LOCAL = "https://appassets.androidplatform.net";
    private WebView connection;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 30 && Build.VERSION.SDK_INT < 35) getWindow().setDecorFitsSystemWindows(false);
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() { back(); }
        });

        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(242, 246, 245));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                int keyboard = insets.getInsets(WindowInsets.Type.ime()).bottom;
                view.setPadding(edges.left, edges.top, edges.right, Math.max(edges.bottom, keyboard));
                var controller = view.getWindowInsetsController();
                int lightBars = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                if (controller != null) controller.setSystemBarsAppearance(lightBars, lightBars);
            }
            return insets;
        });
        setContentView(root);
        createConnectionView();
        PlaybackUpdates.add(saves);
        origin = RecentServer.get(this);
        if (state != null && Objects.equals(origin, state.getString(EXTRA_ORIGIN))) {
            pendingVideo = state.getString(EXTRA_VIDEO_ID);
        }
        if (origin == null) showSetup();
        else showLibrary();
        queueVideo(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        queueVideo(intent);
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        state.putString(EXTRA_ORIGIN, origin);
        state.putString(EXTRA_VIDEO_ID, pendingVideo);
        super.onSaveInstanceState(state);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        launching = false;
        String latest = RecentServer.get(this);
        if (!Objects.equals(origin, latest)) {
            useServer(latest);
        }
        if (web != null) web.onResume();
        restoreVideo();
        refreshCatalog();
    }

    @Override protected void onPause() {
        resumed = false;
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override protected void onDestroy() {
        PlaybackUpdates.remove(saves);
        clearPage();
        root.removeView(connection);
        connection.destroy();
        super.onDestroy();
    }

    private void back() {
        if (editing && origin != null) {
            showLibrary();
        } else if (web != null && web.getVisibility() == View.VISIBLE) {
            WebView active = web;
            active.evaluateJavascript("!window.dispatchEvent(new Event('videolib:back', { cancelable: true }))", result -> {
                if (active == web && !"true".equals(result)) finish();
            });
        } else {
            finish();
        }
    }

    private void refreshCatalog() {
        if (resumed && web != null && web.getVisibility() == View.VISIBLE) {
            web.evaluateJavascript("window.dispatchEvent(new Event('videolib:refresh'))", null);
        }
    }

    private void useServer(String server) {
        pendingVideo = null;
        origin = server;
        if (origin == null) showSetup();
        else showLibrary();
    }

    private void queueVideo(Intent intent) {
        if (intent == null) return;
        String server = intent.getStringExtra(EXTRA_ORIGIN);
        String id = intent.getStringExtra(EXTRA_VIDEO_ID);
        if (server == null || !server.equals(RecentServer.get(this)) || !PlaybackLink.validId(id)) return;
        if (!server.equals(origin)) useServer(server);
        if (editing) showLibrary();
        pendingVideo = id;
        restoreVideo();
    }

    private void restoreVideo() {
        if (!resumed || !catalogReady || web == null || web.getVisibility() != View.VISIBLE || pendingVideo == null) return;
        String id = pendingVideo; // The ID has already been validated as lowercase hex.
        pendingVideo = null;
        web.evaluateJavascript("window.dispatchEvent(new CustomEvent('videolib:open', { detail: '" + id + "' }))", null);
    }

    private void clearPage() {
        WebView previous = web;
        web = null;
        catalogReady = false;
        if (previous != null) {
            root.removeView(previous);
            previous.stopLoading();
            previous.destroy();
        }
    }

    // The catalog must never receive the bridge that changes the trusted server.
    private void createConnectionView() {
        connection = new WebView(this);
        root.addView(connection);
        var assets = new WebViewAssetLoader.Builder().addPathHandler("/assets/",
                new WebViewAssetLoader.AssetsPathHandler(this)).build();
        var settings = connection.getSettings();
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        connection.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                WebResourceResponse asset = assets.shouldInterceptRequest(request.getUrl());
                return asset != null ? asset : new WebResourceResponse("text/plain", "UTF-8", null);
            }

            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return true;
            }
        });
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) return;
        settings.setJavaScriptEnabled(true);
        WebViewCompat.addWebMessageListener(connection, "LibraryConnection", Collections.singleton(LOCAL),
                (view, request, source, mainFrame, reply) -> {
                    if (!mainFrame || !PlaybackLink.allowsNavigation(LOCAL, source.toString())
                            || request.getType() != WebMessageCompat.TYPE_STRING) return;
                    String command = request.getData();
                    if (command == null) return;
                    if ("edit".equals(command) && !editing) {
                        showSetup();
                    } else if (origin != null && (editing ? "cancel" : "retry").equals(command)) {
                        showLibrary();
                    } else if (editing && command.startsWith("connect:")) {
                        String next;
                        try {
                            next = PlaybackLink.serverOrigin(command.substring("connect:".length()));
                        } catch (IllegalArgumentException ex) {
                            reply.postMessage("invalid");
                            return;
                        }
                        RecentServer.remember(this, next);
                        useServer(next);
                    }
                });
    }

    private void showConnection(String screen) {
        int height = "bar".equals(screen) ? Math.round(53 * getResources().getDisplayMetrics().density) : -1;
        connection.setLayoutParams(new LinearLayout.LayoutParams(-1, height));
        connection.loadUrl(Uri.parse(LOCAL + "/assets/connection.html").buildUpon()
                .appendQueryParameter("screen", screen).appendQueryParameter("server", origin == null ? "" : origin)
                .build().toString());
    }

    private void showSetup() {
        clearPage();
        editing = true;
        showConnection("setup");
    }

    private void showLibrary() {
        clearPage();
        editing = false;
        String server = origin;

        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(connection.getWindowToken(), 0);
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            showConnection("error");
            return;
        }
        showConnection("bar");

        WebView page = new WebView(this);
        WebViewCompat.addWebMessageListener(page, "LocalVideoLibrary", Collections.singleton(server),
                    (view, request, source, mainFrame, reply) -> {
                        if (mainFrame && PlaybackLink.allowsNavigation(server, source.toString())) {
                            openVideo(view, request, server);
                        }
                    });
        web = page;
        var settings = page.getSettings();
        settings.setJavaScriptEnabled(true); // Required for the configured library frontend.
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        page.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
                if (view == web) catalogReady = false;
            }

            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return request.isForMainFrame() && !PlaybackLink.allowsNavigation(server, request.getUrl().toString());
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) failed(view);
            }

            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
                if (request.isForMainFrame()) failed(view);
            }

            private void failed(WebView view) {
                if (view != web) return;
                view.setVisibility(View.GONE);
                showConnection("error");
            }
        });
        root.addView(page, new LinearLayout.LayoutParams(-1, 0, 1));
        page.loadUrl(server + "/");
    }

    private void openVideo(WebView view, WebMessageCompat request, String server) {
        if (view != web || request.getType() != WebMessageCompat.TYPE_STRING) return;
        String id = request.getData();
        if ("catalog-ready".equals(id)) {
            catalogReady = true;
            restoreVideo();
            return;
        }
        if (!resumed || launching || !PlaybackLink.validId(id)) return;
        Uri link = new Uri.Builder().scheme("videolib").authority("play")
                .appendQueryParameter("server", server).appendQueryParameter("id", id).build();
        launching = true;
        playVideo.launch(new Intent(Intent.ACTION_VIEW, link, this, LibraryPlayerActivity.class));
    }
}
